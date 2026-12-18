"""Watchman-Anbindung des Vault-Waechters: JSON-Verbindung, Ereignisse, Bestandsvergleich,
Umbenennungen und Bereitschaftsprobe.

Nur Standardbibliothek, Watchman ueber den installierten Client (`/opt/homebrew/bin/watchman`):
- Einzelbefehle (`version` mit Pflichtfaehigkeiten, `watch-project`, `query`) je ein Aufruf
  `watchman -j` mit JSON auf stdin und stdout.
- Die Subscription laeuft dauerhaft in `watchman -j -p`; der Client liest nur einen Befehl von
  stdin (geprueft mit 2026.10.26.00) und gibt danach jede Antwort als JSON-Zeile aus.

Uhr-Fortsetzung: `start` fragt per `query` ab der gespeicherten Uhr ab (Erststart: ohne `since`,
vollstaendige Liste) und abonniert ab der Uhr dieser Antwort. Was waehrend der Einrichtung geschieht,
liefert damit das erste Subscription-Paket nach. Abfrage und Subscription nutzen dieselbe Feld- und
Pfadauswahl (`_abfrage`).

Bestand: Vault-relativer NFC-Pfad -> {"dev", "ino", "mtime_ns", "size"}, nur Graph-Notizen
(`vk.is_graph_note`). Ein gemeldeter, unveraenderter Stand erzeugt kein Ereignis. Eine Umbenennung
erfordert eindeutige Identitaet (dev, ino), bei frischer Instanz (ino, mtime_ns, size). iCloud-Platzhalter
(dataless) sind normale .md-Dateien mit ihrem Namen; `.Name.md.icloud` wird wie jede Nicht-.md-Datei
ignoriert (Festlegung Lead P5).
"""
import collections
import json
import os
import re
import secrets
import select
import subprocess
import sys
import time
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verknuepfen as vk  # noqa: E402

PROGRAMM = "/opt/homebrew/bin/watchman"
NAME = "verknuepfen-waechter"
FELDER = ["name", "exists", "new", "type", "dev", "ino", "mtime_ns", "size"]
STANDFELDER = ("dev", "ino", "mtime_ns", "size")
FAEHIGKEITEN = ["relative_root", "term-suffix", "cmd-watch-project", "cmd-query", "cmd-subscribe"] + [
    "field-" + f for f in FELDER]
AUSDRUCK = ["suffix", "md"]
PROBE_PRAEFIX = "_verknuepfen-probe-"
JSON_OPTIONEN = ["--no-pretty", "--server-encoding=json", "--output-encoding=json", "-j"]


class WatchmanFehler(Exception):
    """Verbindungs-, Protokoll- oder Startfehler der Watchman-Anbindung."""


class _UhrFehler(WatchmanFehler):
    """Die Fortsetzungsuhr wurde abgelehnt oder die Antwortuhr ist unbrauchbar."""


@dataclass
class Ereignis:
    art: str           # aenderung | loeschung | umbenennung
    rel: str
    alt: str = None    # nur bei umbenennung: bisheriger Pfad


@dataclass
class Paket:
    uhr: str
    bestand: dict
    ereignisse: list
    # Vormerkung bis zur naechsten synchronisierten Abfrage: geloeschter Pfad -> Stand der alten Identitaet,
    # bei hartem Link mit "mehrdeutig": True (sperrt nur, ist nie Quelle)
    offen: dict = field(default_factory=dict)
    # Nur bei frischer Instanz mit nicht leerem Bestand (Task 13a): Zaehlung des Vergleichs mit dem
    # gespeicherten Bestand {"verglichen", "dev", "ino", "mtime_ns", "size"}; sonst None
    frisch: dict = None


# --- Auswertung -------------------------------------------------------------------------------------

def _ganzzahl(wert):
    return isinstance(wert, int) and not isinstance(wert, bool)


def _stand(f):
    if not isinstance(f.get("name"), str) or not isinstance(f.get("exists"), bool):
        raise WatchmanFehler("Watchman-Dateieintrag ohne gueltigen Namen oder Existenzangabe")
    if not f["exists"]:
        return None
    typ = f.get("type")
    if not isinstance(typ, str) or not typ:
        raise WatchmanFehler("mangelhafter Watchman-Dateieintrag: Typ ungueltig")
    if typ != "f":
        return None   # Der Suffixfilter liefert auch Ordner und Links.
    if not all(_ganzzahl(f.get(k)) for k in STANDFELDER):
        raise WatchmanFehler("mangelhafter Watchman-Dateieintrag: Stand ungueltig")
    return {k: f[k] for k in STANDFELDER}


def _gleich(a, b):
    return (isinstance(a, dict) and isinstance(b, dict)
            and all(_ganzzahl(a.get(k)) and a.get(k) == b.get(k) for k in STANDFELDER))


def _eindeutige_tripel(bestand):
    """Nach Neustart kann dev wechseln. Mehrfach belegte Tripel sind keine Identitaet."""
    pfade = {}
    for pfad, s in bestand.items():
        if isinstance(s, dict) and all(_ganzzahl(s.get(k)) for k in ("ino", "mtime_ns", "size")):
            tripel = s["ino"], s["mtime_ns"], s["size"]
            pfade[tripel] = pfad if tripel not in pfade else None
    return pfade


def _frisch_ereignisse(alt, neu):
    """Nur verschwundene und neue Pfade paaren, sonst pfadweise vergleichen. Keine Vormerkungen."""
    gemeinsam = [p for p in alt if p in neu and isinstance(alt[p], dict) and isinstance(neu[p], dict)]
    zaehlung = {"verglichen": len(gemeinsam)}
    for k in STANDFELDER:
        zaehlung[k] = sum(1 for p in gemeinsam if alt[p].get(k) != neu[p].get(k))
    vorher = _eindeutige_tripel(alt)
    paare = {}
    for tripel, q in _eindeutige_tripel(neu).items():
        p = vorher.get(tripel)
        if p is not None and p not in neu and q is not None and q not in alt:
            paare[p] = q
    ziele = set(paare.values())
    ereignisse = [Ereignis("umbenennung", paare[p], p) for p in sorted(paare)]
    ereignisse.extend(Ereignis("loeschung", p) for p in sorted(alt) if p not in neu and p not in paare)
    for q in sorted(neu):
        if q in ziele:
            continue
        a = alt.get(q)
        if (q not in alt or not isinstance(a, dict) or not _ganzzahl(a.get("mtime_ns"))
                or any(a.get(k) != neu[q].get(k) for k in ("mtime_ns", "size"))):
            ereignisse.append(Ereignis("aenderung", q))
    return ereignisse, zaehlung


def _identitaet(stand):
    if not isinstance(stand, dict) or not (_ganzzahl(stand.get("dev")) and _ganzzahl(stand.get("ino"))):
        return None
    return stand["dev"], stand["ino"]


def _uhr_nicht_neuer(uhr, grenze):
    """True, wenn uhr derselben Watchman-Instanz angehoert und nicht nach grenze liegt
    (Form c:<start>:<pid>:<wurzel>:<ticks>). Nicht vergleichbar: False."""
    if not isinstance(uhr, str) or not isinstance(grenze, str):
        return False
    a, _, ta = uhr.rpartition(":")
    b, _, tb = grenze.rpartition(":")
    if a != b or not ta.isdigit() or not tb.isdigit():
        return False
    return int(ta) <= int(tb)


def _meldet(pdu, name):
    """Meldet das Paket den Vault-relativen Namen name als vorhanden?"""
    files = pdu.get("files")
    return isinstance(files, list) and any(
        isinstance(f, dict) and isinstance(f.get("name"), str) and vk.vl.nfc(f["name"]) == name
        and _stand(f) is not None for f in files)


def _rel(name):
    """Vault-relativer NFC-Pfad einer Graph-Notiz oder None (absolut, .., leer, keine Graph-Notiz)."""
    if not isinstance(name, str) or "\x00" in name:
        return None
    rel = vk.kanonisch(name)
    if rel is None or not vk.is_graph_note(rel):
        return None
    return rel


def _folgebestand(antwort, bestand, erststart, *, paketbestand=None, eigene=()):
    """Prueft eine Watchman-Antwort (query oder Subscription-Paket) und wendet sie auf eine Kopie von bestand
    an. Liefert (uhr, folgebestand). Die Leerpruefung gilt fuer jede vollstaendige Antwort."""
    if not isinstance(antwort, dict):
        raise WatchmanFehler("Watchman-Antwort ist kein Objekt")
    uhr = antwort.get("clock")
    files = antwort.get("files")
    if not isinstance(files, list):
        raise WatchmanFehler("Watchman-Antwort ohne Dateiliste")
    gemeldet = {}
    md_da = False
    for f in files:
        if not isinstance(f, dict):
            raise WatchmanFehler("Watchman-Dateieintrag ist kein Objekt")
        stand = _stand(f)
        name = f["name"]
        pfad = vk.kanonisch(name) if "\x00" not in name else None
        if pfad in eigene:
            continue   # Probedateien ebenfalls pruefen, aber weder zaehlen noch uebernehmen
        if pfad is not None and stand is not None and pfad.endswith(".md"):
            md_da = True   # gezaehlt nach der Pfadpruefung, vor dem Graph-Filter (Fix-Runde 3, H)
        rel = _rel(name)
        if rel is not None:
            gemeldet[rel] = stand

    # Watchman c:start:pid:wurzel:ticks, im Ersatztransport auch c:ticks.
    if not isinstance(uhr, str) or not re.fullmatch(r"c:(?:[0-9]+:[0-9]+:[0-9]+:)?[0-9]+", uhr):
        raise _UhrFehler("Watchman-Antwort ohne gueltige Uhr")
    vollstaendig = erststart or antwort.get("is_fresh_instance") is True
    if vollstaendig and (bestand or paketbestand) and not md_da:
        # Festlegung Lead: vollstaendige Antwort ohne jede .md-Datei (vor dem Graph-Filter gezaehlt) bei
        # nicht leerem Bestand ist ein Fehler, keine Massenloeschung
        raise WatchmanFehler("vollstaendige Watchman-Antwort ohne .md-Datei bei vorhandenem Bestand")
    if vollstaendig:
        return uhr, {r: s for r, s in gemeldet.items() if s is not None}
    neu = {r: dict(s) if isinstance(s, dict) else s for r, s in bestand.items()}
    for r, s in gemeldet.items():
        if s is None:
            neu.pop(r, None)
        else:
            neu[r] = s
    return uhr, neu


def _komponenten(kanten):
    """Starke Zusammenhangskomponenten (Tarjan, iterativ) des Graphen kanten: Knoten -> Liste der
    Nachfolger. Liefert Knoten -> Komponentenwurzel. Eine Kante liegt genau dann auf einem Zyklus, wenn
    beide Enden dieselbe Komponente haben."""
    knoten = sorted(set(kanten) | {q for qs in kanten.values() for q in qs})
    index, tief, komp = {}, {}, {}
    stapel, auf_stapel = [], set()
    for wurzel in knoten:
        if wurzel in index:
            continue
        index[wurzel] = tief[wurzel] = len(index)
        stapel.append(wurzel)
        auf_stapel.add(wurzel)
        arbeit = [(wurzel, iter(kanten.get(wurzel, ())))]
        while arbeit:
            v, nachfolger = arbeit[-1]
            for w in nachfolger:
                if w not in index:
                    index[w] = tief[w] = len(index)
                    stapel.append(w)
                    auf_stapel.add(w)
                    arbeit.append((w, iter(kanten.get(w, ()))))
                    break
                if w in auf_stapel:
                    tief[v] = min(tief[v], index[w])
            else:
                arbeit.pop()
                if arbeit:
                    u = arbeit[-1][0]
                    tief[u] = min(tief[u], tief[v])
                if tief[v] == index[v]:
                    while True:
                        w = stapel.pop()
                        auf_stapel.discard(w)
                        komp[w] = v
                        if w == v:
                            break
    return komp


def _unveraendert(vorher, nachher):
    return vorher == nachher or _gleich(vorher, nachher)


def _netto(alt, vorgemerkt, neu):
    """Nettounterschied zwischen altem Bestand alt und Endbestand neu als Ereignisliste in Anwendungsfolge
    (Festlegung Lead, Fix-Runde 4). Regeln und Folge siehe `auswerten`."""
    alte = {p: s for p, s in (vorgemerkt or {}).items() if p not in alt}
    alte.update(alt)
    alt_je_id, neu_je_id = collections.defaultdict(list), collections.defaultdict(list)
    zahl = _zahl_alt(alt, vorgemerkt)
    for p in sorted(alte):
        if _identitaet(alte[p]) is not None:
            alt_je_id[_identitaet(alte[p])].append(p)
    for q in sorted(neu):
        if _identitaet(neu[q]) is not None:
            neu_je_id[_identitaet(neu[q])].append(q)
    # Zuordnungsgraph mit allen Kandidaten, auch mehrdeutigen: alter Pfad -> neuer Pfad gleicher Identitaet
    kanten = collections.defaultdict(list)
    for i, ps in alt_je_id.items():
        for p in ps:
            kanten[p] += [q for q in neu_je_id.get(i, ()) if q != p]
    komp = _komponenten(kanten)
    umbenannt = {}   # Quelle -> Ziel
    for i, ps in alt_je_id.items():
        qs = neu_je_id.get(i, [])
        if zahl[i] == 1 and len(qs) == 1 and ps[0] != qs[0] and komp[ps[0]] != komp[qs[0]]:
            umbenannt[ps[0]] = qs[0]
    quelle_von = {q: p for p, q in umbenannt.items()}

    ereignisse = []
    # (1) Umbenennungen: jede Kette vom Ende her, damit jedes Ziel frei ist. Die behaltenen Paare sind
    # zyklenfrei und haben je Pfad hoechstens einen Ein- und einen Ausgang
    for start in sorted(p for p in umbenannt if p not in quelle_von):
        kette, p = [], start
        while p in umbenannt and len(kette) <= len(umbenannt):
            kette.append(Ereignis("umbenennung", umbenannt[p], p))
            p = umbenannt[p]
        ereignisse += reversed(kette)
    # (2) Loeschungen: im alten Bestand, im Endbestand nicht, keine Umbenennungsquelle
    ereignisse += [Ereignis("loeschung", p) for p in sorted(alt) if p not in neu and p not in umbenannt]
    # (3) Aenderungen: neue oder geaenderte Pfade, darunter neu belegte Umbenennungsquellen; ein Ziel nur
    # bei abweichender mtime_ns oder size gegenueber der alten Identitaet
    for q in sorted(neu):
        if q in quelle_von:
            vorher = alte[quelle_von[q]]
            if any(vorher.get(k) != neu[q].get(k) for k in ("mtime_ns", "size")):
                ereignisse.append(Ereignis("aenderung", q))
        elif q not in alt or not _unveraendert(alt[q], neu[q]):
            ereignisse.append(Ereignis("aenderung", q))
    return ereignisse


def _zahl_alt(alt, vorgemerkt):
    """Vorkommen jeder Identitaet unter den alten Identitaeten (Bestand plus Vormerkung). Eine gesperrte
    Vormerkung (harter Link) zaehlt doppelt und ist damit nie eindeutig."""
    zahl = collections.Counter()
    alte = {p: s for p, s in (vorgemerkt or {}).items() if p not in alt}
    alte.update(alt)
    for s in alte.values():
        if _identitaet(s) is not None:
            zahl[_identitaet(s)] += 2 if isinstance(s, dict) and s.get("mehrdeutig") is True else 1
    return zahl


def _vormerken(ereignisse, alt, vorgemerkt, beobachtet=None):
    """Vormerkung der Nettoloeschungen eines Pakets (Festlegung Lead, Fix-Runde 5): immer mit der Identitaet
    aus dem alten Bestand, nie aus einem Zwischenstand, auch wenn die Identitaet noch an einem anderen Pfad
    steht. Kommt sie unter den alten Identitaeten mehrfach vor (harter Link, auch ueber eine fruehere
    Vormerkung), wird sie nur gesperrt vorgemerkt: sie zaehlt fuer die Mehrdeutigkeit, ist nie Quelle.
    beobachtet: Identitaeten des Zwischenstands vor der Folgeabfrage; nur deren Verschwinden hat noch keine
    synchronisierte Abfrage gesehen. None: alle (Startabfrage, Einzelantwort)."""
    zahl = _zahl_alt(alt, vorgemerkt)
    offen = {}
    for e in ereignisse:
        s = alt.get(e.rel) if e.art == "loeschung" else None
        i = _identitaet(s)
        if i is None or (beobachtet is not None and i not in beobachtet):
            continue
        offen[e.rel] = {k: s[k] for k in STANDFELDER}
        if zahl[i] > 1:
            offen[e.rel]["mehrdeutig"] = True
    return offen


def auswerten(antwort, bestand, erststart, vorgemerkt=None):
    """Watchman-Antwort (query oder Subscription-Paket) gegen eine Kopie des Bestands auswerten.

    erststart: Liste gilt als Ausgangsbestand, keine Ereignisse. is_fresh_instance: Liste ist der
    vollstaendige Endbestand. Sonst Differenzen zum Bestand.

    Festlegung Lead (Fix-Runde 4): Die Ereignisliste beschreibt den Nettounterschied zwischen altem Bestand
    und Endbestand, nicht die Geschichte dazwischen. Watchman bildet sie fuer ein Paket aus Subscription und
    Folgeabfrage einmal ueber den Endbestand nach beiden Teilantworten.
    - Bei frischer Instanz gilt _frisch_ereignisse ohne Vormerkungen. Sonst gilt:
    - Umbenennung alt->neu nur, wenn die Identitaet (dev, ino) unter den alten Identitaeten (Bestand plus
      vorgemerkt) genau einmal vorkommt, im Endbestand genau einmal und dort an einem anderen Pfad. Eine
      gesperrte Vormerkung ("mehrdeutig") macht ihre Identitaet immer mehrdeutig (Fix-Runde 5).
    - Liegt ein solches Paar auf einem Zyklus des Zuordnungsgraphen aus allen Kandidaten (auch
      mehrdeutigen), gibt es keine Uebertragung; die betroffenen Pfade bekommen eine aenderung.
    - Unveraenderte Pfade bekommen kein Ereignis.

    Ausgabefolge, der Aufrufer wendet die Liste in dieser Folge an:
    1. umbenennung in topologischer Folge, jedes Ziel ist frei, bevor etwas darauf umbenannt wird
       (A->B, B->C als B->C, dann A->B).
    2. loeschung fuer Pfade des alten Bestands, die im Endbestand fehlen und keine Umbenennungsquelle sind.
    3. aenderung fuer neue oder geaenderte Pfade des Endbestands, auch fuer eine neu belegte
       Umbenennungsquelle. Ein Umbenennungsziel nur, wenn mtime_ns oder size von der alten Identitaet
       abweichen.

    vorgemerkt: Loeschungen frueherer Pakete (Pfad -> Stand), bereits als Loeschung gemeldet; sie zaehlen
    nur bei der Zuordnung als alte Identitaeten. Paket.offen: alle Loeschungen dieser Antwort mit der
    Identitaet aus dem alten Bestand, bei hartem Link gesperrt (`_vormerken`), als Vormerkung bis zur
    naechsten synchronisierten Abfrage.
    """
    uhr, neu = _folgebestand(antwort, bestand, erststart)
    if erststart:
        return Paket(uhr, neu, [])
    if antwort.get("is_fresh_instance") is True:
        # auch bei leerem Bestand pfadweise (Fix-Runde 3, N1): sonst entsteht aus Vormerkungen eine Umbenennung
        ereignisse, frisch = _frisch_ereignisse(bestand, neu)
        return Paket(uhr, neu, ereignisse, {}, frisch if bestand else None)   # keine Vormerkung aus einer frischen Instanz
    ereignisse = _netto(bestand, vorgemerkt, neu)
    return Paket(uhr, neu, ereignisse, _vormerken(ereignisse, bestand, vorgemerkt))


# --- Transport ----------------------------------------------------------------------------------------

def _json_objekt(roh):
    try:
        wert = json.loads(roh.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise WatchmanFehler("ungueltiges JSON von Watchman") from None
    if not isinstance(wert, dict):
        raise WatchmanFehler("Watchman-Antwort ist kein Objekt")
    return wert


class _Strom:
    """Dauerhafter Client `watchman -j -p`: ein Befehl auf stdin, danach JSON-Zeilen auf stdout."""

    def __init__(self, programm, cmd):
        try:
            self._proc = subprocess.Popen([programm] + JSON_OPTIONEN + ["-p"], stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as e:
            raise WatchmanFehler("Watchman nicht startbar: %s" % e.__class__.__name__) from None
        self._puffer = b""
        try:
            self._proc.stdin.write(json.dumps(cmd).encode("utf-8") + b"\n")
            self._proc.stdin.flush()
        except OSError:
            self.schliessen()
            raise WatchmanFehler("Watchman-Verbindung beim Senden beendet") from None

    def empfangen(self, frist):
        ende = time.monotonic() + max(0.0, frist)
        fd = self._proc.stdout.fileno()
        while True:
            zeile, trenner, rest = self._puffer.partition(b"\n")
            if trenner:
                self._puffer = rest
                if zeile.strip():
                    return _json_objekt(zeile)
                continue
            # Frist abgelaufen oder 0: select mit 0 fragt trotzdem ab, ob schon Daten anliegen (Task 11)
            warten = max(0.0, ende - time.monotonic())
            bereit, _, _ = select.select([fd], [], [], warten)
            if not bereit:
                return None
            stueck = os.read(fd, 65536)
            if not stueck:
                raise WatchmanFehler("Watchman-Verbindung beendet (EOF)")
            self._puffer += stueck

    def schliessen(self):
        proc, self._proc = getattr(self, "_proc", None), None
        if proc is None:
            return
        for strom in (proc.stdin, proc.stdout):
            try:
                strom.close()
            except OSError:
                pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


class _Transport:
    def __init__(self, programm):
        self.programm = programm

    def befehl(self, cmd, frist):
        try:
            r = subprocess.run([self.programm] + JSON_OPTIONEN, input=json.dumps(cmd).encode("utf-8"),
                               capture_output=True, timeout=frist)
        except subprocess.TimeoutExpired:
            raise WatchmanFehler("Watchman-Befehl %s nach %s s ohne Antwort" % (cmd[0], frist)) from None
        except OSError as e:
            raise WatchmanFehler("Watchman nicht startbar: %s" % e.__class__.__name__) from None
        antwort = _json_objekt(r.stdout)
        if r.returncode != 0 and "error" not in antwort:
            raise WatchmanFehler("Watchman-Befehl %s endete mit Code %d" % (cmd[0], r.returncode))
        return antwort

    def abonnieren(self, cmd):
        return _Strom(self.programm, cmd)


# --- Verbindung --------------------------------------------------------------------------------------

def _pruefen(antwort, was):
    if not isinstance(antwort, dict):
        raise WatchmanFehler("Watchman-Antwort auf %s ist kein Objekt" % was)
    if "error" in antwort:
        fehler = str(antwort["error"])[:200]
        meldung = "Watchman-Fehler bei %s: %s" % (was, fehler)
        # Nur ausdrueckliche Ablehnung der Uhr, nicht z. B. "invalid field: clock".
        if was == "query" and re.search(
                r"\b(?:invalid|bad|stale|expired|unknown|rejected|failed to parse|unable to parse) "
                r"['\"]?(?:since|clock(?:spec)?)\b|\b(?:since|clock(?:spec)?)['\"]? "
                r"(?:(?:value|field) )?(?:is )?(?:invalid|rejected|expired|stale|must be)\b", fehler, re.I):
            raise _UhrFehler(meldung)
        raise WatchmanFehler(meldung)
    return antwort


class Watchman:
    bestaetigung_frist = 10.0
    befehl_frist = 90.0

    def __init__(self, vault, programm=PROGRAMM, transport=None):
        self.vault = os.path.abspath(vault)
        self.programm = programm
        self._transport = transport if transport is not None else _Transport(programm)
        self._strom = None
        self._wurzel = None
        self._relativ = None
        self._bestand = {}
        self._uhr = None
        self._warteschlange = collections.deque()
        self._eigene = set()   # Namen eigener Probedateien
        self._offen = {}       # ungeklaerte Loeschungen bis zur naechsten synchronisierten Abfrage
        self._grenze = None    # Uhr der letzten Folgeabfrage; aeltere Subscription-Pakete sind abgedeckt
        self._probe_name = None
        self._probe_gesehen = False

    def _befehl(self, cmd, frist=None):
        return _pruefen(self._transport.befehl(cmd, self.befehl_frist if frist is None else frist), cmd[0])

    def _abfrage(self, since):
        a = {"expression": AUSDRUCK, "fields": list(FELDER)}
        if self._relativ:
            a["relative_root"] = self._relativ
        if since is not None:
            a["since"] = since
        return a

    def start(self, uhr, bestand):
        """Verbindung herstellen. uhr None: Erststart (Ausgangsliste ohne Ereignisse). Sonst Fortsetzung
        ab uhr; bei frischer Instanz Vergleich mit bestand. Paket gibt Folgebestand und Uhr."""
        self.schliessen()
        self._offen, self._grenze = {}, None
        try:
            self._befehl(["version", {"required": FAEHIGKEITEN}])
            w = self._befehl(["watch-project", self.vault])
            wurzel, relativ = w.get("watch"), w.get("relative_path")
            if not isinstance(wurzel, str) or not wurzel or not isinstance(relativ, (str, type(None))):
                raise WatchmanFehler("watch-project ohne gueltige Wurzel")
            beobachtet = os.path.join(wurzel, relativ) if relativ else wurzel
            if vk.vl.nfc(os.path.normpath(beobachtet)) != vk.vl.nfc(os.path.realpath(self.vault)):
                raise WatchmanFehler("watch-project beobachtet nicht den Vault")
            self._wurzel, self._relativ = wurzel, relativ or None
            try:
                q = self._befehl(["query", wurzel, self._abfrage(uhr)])
                paket = auswerten(q, bestand, uhr is None)
            except _UhrFehler:
                if uhr is None:
                    raise
                # Genau ein Vollabgleich, auch wenn Watchman das Frisch-Flag nicht setzt.
                q = self._befehl(["query", wurzel, self._abfrage(None)])
                paket = auswerten(dict(q, is_fresh_instance=True), bestand, False)
            self._bestand, self._uhr, self._offen = paket.bestand, paket.uhr, dict(paket.offen)
            self._strom = self._transport.abonnieren(["subscribe", wurzel, NAME, self._abfrage(paket.uhr)])
            self._bestaetigung()
        except BaseException:
            self.schliessen()
            raise
        return Paket(paket.uhr, paket.bestand, paket.ereignisse, frisch=paket.frisch)

    def _bestaetigung(self):
        ende = time.monotonic() + self.bestaetigung_frist
        while True:
            rest = ende - time.monotonic()
            pdu = self._strom.empfangen(rest) if rest > 0 else None
            if pdu is None:
                raise WatchmanFehler("Watchman hat die Subscription nicht bestaetigt")
            _pruefen(pdu, "subscribe")
            if pdu.get("subscribe") == NAME:
                return
            self._warteschlange.append(pdu)

    def _naechste(self, frist):
        if self._warteschlange:
            return self._warteschlange.popleft()
        if self._strom is None:
            raise WatchmanFehler("Watchman-Verbindung nicht hergestellt")
        return self._strom.empfangen(frist)

    def _lesen(self, frist, begrenzt=False):
        """(Roh-PDU, Paket) des naechsten Subscription-Pakets oder (None, None) bei Fristablauf.
        begrenzt: die Frist gilt auch fuer eine Folgeabfrage (Probe)."""
        ende = time.monotonic() + max(0.0, frist)
        while True:
            pdu = self._naechste(max(0.0, ende - time.monotonic()))
            if pdu is None:
                return None, None
            _pruefen(pdu, "subscription")
            if pdu.get("canceled"):
                raise WatchmanFehler("Watchman hat die Subscription beendet")
            if pdu.get("subscription") != NAME or "files" not in pdu:
                continue   # Log-Zeilen, state-enter/leave ohne Dateien
            if self._probe_name is not None and _meldet(pdu, self._probe_name):
                self._probe_gesehen = True
            if self._grenze is not None and _uhr_nicht_neuer(pdu.get("clock"), self._grenze):
                # Befund 3: von der Folgeabfrage schon abgedeckt, Uhr und Bestand nie zurueck; eine darin
                # enthaltene Probebestaetigung zaehlt trotzdem (Fix-Runde 2, C)
                if self._probe_gesehen:
                    return pdu, None
                continue
            return pdu, self._auswerten(pdu, ende if begrenzt else None)

    def _auswerten(self, pdu, ende=None):
        """Ein Paket: Subscription-Antwort, bei ungeklaerter Loeschung plus synchronisierte Folgeabfrage.
        Die Ereignisse sind der Nettounterschied zwischen dem Bestand vor dem Paket und dem Endbestand nach
        allen Teilantworten (Festlegung Lead, Fix-Runde 4)."""
        vor = self._offen
        alt = self._bestand
        uhr, end = _folgebestand(pdu, alt, False, eigene=self._eigene)
        if pdu.get("is_fresh_instance") is True:
            # frische Instanz: keine Vormerkung, keine Folgeabfrage; auch bei
            # leerem Bestand (Fix-Runde 3, N1), Diagnose nur bei nicht leerem Bestand
            ereignisse, frisch = _frisch_ereignisse(alt, end)
            self._offen = {}
            self._bestand, self._uhr = end, uhr
            return Paket(uhr, end, ereignisse, frisch=frisch if alt else None)
        mitte = end
        zwischen = _netto(alt, vor, mitte)
        quellen = {e.alt for e in zwischen if e.art == "umbenennung"}
        # Fix-Runde 5: jede nicht zugeordnete Vormerkung und jede Loeschung zaehlt, auch wenn die Identitaet
        # noch an einem anderen Pfad steht (harter Link)
        folgeabfrage = (any(p not in alt and p not in quellen and _identitaet(s) is not None
                            for p, s in vor.items())
                        or any(e.art == "loeschung" and _identitaet(alt.get(e.rel)) is not None for e in zwischen))
        if folgeabfrage:
            # Loeschung ohne Gegenstueck: die synchronisierte Abfrage holt ein spaeteres Auftauchen ins Paket
            frist = None
            if ende is not None:
                frist = min(self.befehl_frist, ende - time.monotonic())
                if frist <= 0:
                    raise WatchmanFehler("Frist vor der synchronisierten Abfrage abgelaufen")
            q = self._befehl(["query", self._wurzel, self._abfrage(uhr)], frist)
            uhr, end = _folgebestand(q, mitte, False, paketbestand=alt, eigene=self._eigene)
            self._grenze = uhr
            if q.get("is_fresh_instance") is True:
                ereignisse, frisch = _frisch_ereignisse(alt, end)
                self._offen = {}
                self._bestand, self._uhr = end, uhr
                return Paket(uhr, end, ereignisse, frisch=frisch if alt else None)
        ereignisse = _netto(alt, vor, end)
        self._offen = {}
        if folgeabfrage:
            # vorgemerkt bleibt, was erst die Folgeabfrage verschwinden sah: Identitaet des alten Bestands, die
            # im Zwischenstand noch stand; aeltere Vormerkungen hatten ihre Abfrage und verfallen
            self._offen = _vormerken(ereignisse, alt, vor, {_identitaet(s) for s in mitte.values()})
        self._bestand, self._uhr = end, uhr
        return Paket(uhr, end, ereignisse)

    def lesen(self, timeout):
        """Naechstes Paket oder None, wenn innerhalb von timeout Sekunden keines kam."""
        return self._lesen(timeout)[1]

    def probe(self, timeout=10.0):
        """Leere Probedatei exklusiv im Vault anlegen, auf ihr Ereignis warten und sie immer entfernen.
        Gibt die dabei empfangenen Pakete ohne die Probe zurueck; ohne Bestaetigung WatchmanFehler."""
        name = PROBE_PRAEFIX + secrets.token_hex(8) + ".md"
        pfad = os.path.join(self.vault, name)
        eigen = None
        try:
            fd = os.open(pfad, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except OSError as e:
            raise WatchmanFehler("Probedatei nicht anlegbar: %s" % e.__class__.__name__) from None
        ursprung = None
        try:
            try:
                st = os.fstat(fd)
                eigen = (st.st_dev, st.st_ino)
            except BaseException:
                # Zum sicheren Aufraeumen nochmals ueber den offenen Deskriptor pruefen.
                st = os.stat(fd)
                eigen = (st.st_dev, st.st_ino)
                raise
            finally:
                os.close(fd)
            self._eigene.add(name)
            pakete = []
            self._probe_name, self._probe_gesehen = name, False
            ende = time.monotonic() + timeout
            while True:
                rest = ende - time.monotonic()
                if rest <= 0:
                    raise WatchmanFehler("Bereitschaftsprobe nach %s s nicht bestaetigt" % timeout)
                pdu, paket = self._lesen(rest, begrenzt=True)
                if paket is not None:
                    pakete.append(paket)
                if self._probe_gesehen:
                    return pakete
        except OSError as e:
            ursprung = WatchmanFehler("Fehler bei Probedatei: %s" % type(e).__name__)
            raise ursprung from None
        except BaseException as e:
            ursprung = e
            raise
        finally:
            self._probe_name, self._probe_gesehen = None, False
            try:
                self._probe_entfernen(pfad, eigen)
            except WatchmanFehler as e:
                meldung = "%s (%s)" % (e, name)
                if ursprung is None:
                    raise WatchmanFehler(meldung) from None
                # Der Dienst protokolliert nur str(ex). Die laufende Ausnahme bleibt erhalten.
                if isinstance(ursprung, Exception):
                    ursprung.args = ("%s. Aufraeumen: %s" % (ursprung, meldung),)
                else:
                    print("Fehler beim Aufraeumen: %s" % meldung, file=sys.stderr)

    @staticmethod
    def _probe_entfernen(pfad, eigen):
        """Nur die selbst angelegte Datei entfernen (dev/ino). Ersetzt ein anderer Schreiber sie, bleibt
        die fremde Datei liegen. Restrisiko: Austausch zwischen lstat und unlink."""
        try:
            st = os.lstat(pfad)
        except FileNotFoundError:
            return
        except OSError as e:
            raise WatchmanFehler("Probedatei nicht pruefbar: %s" % e.__class__.__name__) from None
        if eigen is None:
            raise WatchmanFehler("Probedatei nicht entfernbar: eigene Identitaet nicht pruefbar")
        if (st.st_dev, st.st_ino) != eigen:
            raise WatchmanFehler("Probedatei wurde ersetzt, fremde Datei bleibt liegen")
        try:
            os.unlink(pfad)
        except FileNotFoundError:
            pass
        except OSError as e:
            raise WatchmanFehler("Probedatei nicht entfernbar: %s" % type(e).__name__) from None

    def schliessen(self):
        strom, self._strom = self._strom, None
        self._warteschlange.clear()
        if strom is not None:
            strom.schliessen()
