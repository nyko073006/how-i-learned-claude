#!/opt/homebrew/bin/python3 -I
"""Kontrollierte Abloesung der zwei Link-Hooks durch den Vault-Waechter (Task 12) und Rueckfallweg.

Unterbefehle:
  sichern     die zwei Hook-Eintraege (Claude: auto-link-entities.py, Codex: auto-link-notes.py) samt Matcher,
              Matcher-Position und Hook-Position nach hooks-vor-waechter.json sichern (Rechte 0600)
  pruefen     nur lesen: Treffer je Datei, Sicherung vorhanden und wiederherstellbar, Plist, Dienst geladen
  umschalten  beide Eintraege atomar entfernen (leere Matcher-Gruppe faellt weg); scheitert die zweite
              Datei, wird die erste sofort zurueckgesetzt; mit --laden danach `launchctl bootstrap`
  rueckfall   `launchctl bootout` (nicht geladen ist kein Fehler), Plist in den Zustandsordner verschieben,
              Eintraege an ihre urspruengliche Position zuruecklegen; fremde Aenderungen bleiben, keine
              Duplikate, ein zweiter Aufruf aendert nichts

Nur Standardbibliothek. Ausgaben nennen nie Konfigurationsinhalte, nur Dateinamen, Positionen und Zaehler.
Alle Pfade und das launchctl-Programm sind per Argument ueberschreibbar (Tests im Wegwerfordner); die
Vorgaben sind die echten Pfade. Exit 0 bei Erfolg, 1 bei Abbruch oder Fehler.
pruefen meldet Parallelbetrieb mit Exit 3 und vollstaendigen Ausfall mit Exit 4.
"""
import argparse
import copy
import errno
import json
import os
import plistlib
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from functools import wraps
from pathlib import Path

LABEL = "local.verknuepfen.vault-waechter"
MUSTER = {"claude": "auto-link-entities.py", "codex": "auto-link-notes.py"}
VERSION = 1


GELADEN, NICHT_GELADEN, UNBEKANNT = "ja", "nein", "unbekannt"
LAUNCHCTL_ZEITLIMIT = 60
ENTLADEN_WARTEN = 0.25   # Abstand der 20 Nachpruefungen nach bootout
NICHT_GEFUNDEN_RC = 113   # launchctl print: "Could not find service \"<label>\" in domain for ..."


class Abbruch(Exception):
    """Geordneter Abbruch mit Meldung; nichts (weiter) geschrieben."""


class KeineSicherung(Abbruch):
    """Am Sicherungspfad liegt nichts (zulaessiger Ausgangsstand vor `sichern`)."""


# --- Struktur ---------------------------------------------------------------------------------------------

def _trifft(hook, name):
    """Strukturelle Auswahl, bewusst weit (Ruling A): Treffer, sobald irgendein shlex-Wort des Befehls als
    Basisname `name` traegt, auch `echo name`. Zu viel zaehlen scheitert sicher (genau ein Treffer wird
    verlangt), zu wenig zaehlen fuehrte zu Parallelbetrieb. Ist der Befehl per shlex nicht lesbar, zaehlt
    er als Treffer, wenn `name` im Rohtext steht, sonst Abbruch."""
    if not isinstance(hook, dict):
        return False
    befehl = hook.get("command")
    if not isinstance(befehl, str):
        return False
    try:
        woerter = shlex.split(befehl)
    except ValueError:
        if name in befehl:
            return True
        raise Abbruch("Hook-Befehl per shlex nicht lesbar, Auswahl fuer %s nicht eindeutig" % name)
    return any(os.path.basename(w) == name for w in woerter)


def _ptu(daten):
    hooks = daten.get("hooks") if isinstance(daten, dict) else None
    ptu = hooks.get("PostToolUse") if isinstance(hooks, dict) else None
    return ptu if isinstance(ptu, list) else []


def treffer(daten, name):
    """Alle (Gruppenposition, Hookposition) in hooks.PostToolUse, deren Befehl `name` aufruft."""
    aus = []
    for i, gruppe in enumerate(_ptu(daten)):
        if isinstance(gruppe, dict) and isinstance(gruppe.get("hooks"), list):
            aus.extend((i, j) for j, hook in enumerate(gruppe["hooks"]) if _trifft(hook, name))
    return aus


def eintrag_bilden(daten, name):
    """Sicherungseintrag fuer genau einen Treffer; sonst Abbruch."""
    t = treffer(daten, name)
    if len(t) != 1:
        raise Abbruch("%s: %d Treffer statt genau 1" % (name, len(t)))
    i, j = t[0]
    gruppe = _ptu(daten)[i]
    return {"muster": name, "matcher_position": i, "hook_position": j,
            "gruppe": {k: v for k, v in gruppe.items() if k != "hooks"},
            "gruppe_hookzahl": len(gruppe["hooks"]), "hook": gruppe["hooks"][j]}


def entfernen(daten, eintrag):
    """Kopie ohne den gesicherten Hook; die dadurch leere Gruppe faellt weg. Prueft, dass der Treffer noch
    genau an der gesicherten Stelle steht und unveraendert ist."""
    t = treffer(daten, eintrag["muster"])
    stelle = (eintrag["matcher_position"], eintrag["hook_position"])
    if t != [stelle]:
        raise Abbruch("%s: Treffer %s statt an gesicherter Stelle %s, erst neu sichern"
                      % (eintrag["muster"], t, list(stelle)))
    neu = copy.deepcopy(daten)
    ptu = neu["hooks"]["PostToolUse"]
    gruppe = ptu[stelle[0]]
    if gruppe["hooks"][stelle[1]] != eintrag["hook"]:
        raise Abbruch("%s: Hook seit der Sicherung geaendert, erst neu sichern" % eintrag["muster"])
    if {k: v for k, v in gruppe.items() if k != "hooks"} != eintrag["gruppe"]:
        raise Abbruch("%s: Matcher seit der Sicherung geaendert, erst neu sichern" % eintrag["muster"])
    del gruppe["hooks"][stelle[1]]
    if not gruppe["hooks"]:
        del ptu[stelle[0]]
    return neu


def wiederherstellen(daten, eintrag):
    """Kopie mit dem gesicherten Hook. Nur sein eigener Befehl gilt als bereits vorhanden.
    Fremde Aenderungen bleiben erhalten."""
    if not isinstance(daten, dict):
        raise Abbruch("%s: Konfiguration ist kein Objekt, nichts geschrieben" % eintrag["muster"])
    if "hooks" in daten and not isinstance(daten["hooks"], dict):
        raise Abbruch("%s: hooks hat unerwarteten Typ, nichts geschrieben" % eintrag["muster"])
    if "PostToolUse" in daten.get("hooks", {}) and not isinstance(daten["hooks"]["PostToolUse"], list):
        raise Abbruch("%s: hooks.PostToolUse hat unerwarteten Typ, nichts geschrieben" % eintrag["muster"])
    stellen = treffer(daten, eintrag["muster"])
    if stellen:
        i, j = stellen[0]
        vorhanden = _ptu(daten)[i]["hooks"][j]
        if len(stellen) != 1 or any(vorhanden.get(k) != eintrag["hook"].get(k) for k in ("type", "command")):
            raise Abbruch("%s: fremder oder mehrfacher Namenstreffer, nichts geschrieben" % eintrag["muster"])
        return daten
    neu = copy.deepcopy(daten)
    neu.setdefault("hooks", {}).setdefault("PostToolUse", [])
    ptu = neu["hooks"]["PostToolUse"]
    hook = copy.deepcopy(eintrag["hook"])
    i, j = eintrag["matcher_position"], eintrag["hook_position"]

    def gleiche_gruppe(g):
        return (isinstance(g, dict) and isinstance(g.get("hooks"), list)
                and {k: v for k, v in g.items() if k != "hooks"} == eintrag["gruppe"])

    if eintrag["gruppe_hookzahl"] > 1:
        # Die Gruppe blieb beim Umschalten bestehen: zuerst an alter Stelle, sonst gleicher Matcher woanders
        kandidaten = ([i] if i < len(ptu) and gleiche_gruppe(ptu[i]) else []) + \
                     [k for k, g in enumerate(ptu) if k != i and gleiche_gruppe(g)]
        if kandidaten:
            ziel = ptu[kandidaten[0]]["hooks"]
            ziel.insert(min(j, len(ziel)), hook)
            return neu
    gruppe = copy.deepcopy(eintrag["gruppe"])
    gruppe["hooks"] = [hook]
    ptu.insert(min(i, len(ptu)), gruppe)
    return neu


# --- Dateien ----------------------------------------------------------------------------------------------

def _text(daten):
    return json.dumps(daten, indent=2, ensure_ascii=False) + "\n"


def laden(pfad):
    with open(pfad, "rb") as fh:
        roh = fh.read()
    try:
        return json.loads(roh.decode("utf-8")), roh
    except (UnicodeDecodeError, json.JSONDecodeError) as ex:
        raise Abbruch("%s: kein gueltiges JSON (%s)" % (Path(pfad).name, type(ex).__name__))


def atomar_schreiben(pfad, inhalt, modus=None, erwartet=None, neu_ohne_ueberschreiben=False):
    """Temp-Datei im selben Ordner, fsync, dann rename. Rechte der bisherigen Datei bleiben (oder `modus`).
    `erwartet`: bisherige Bytes; weicht die Datei unmittelbar vor dem Ersetzen ab, Abbruch ohne Schreiben.
    `neu_ohne_ueberschreiben`: Pfad wird nicht als Symlink verfolgt, veroeffentlicht wird per os.link, das an
    jedem vorhandenen Eintrag scheitert (auch an einem defekten Symlink)."""
    ziel = os.path.abspath(pfad) if neu_ohne_ueberschreiben else os.path.realpath(pfad)  # Symlink bleibt
    if modus is None:
        modus = os.stat(ziel).st_mode & 0o7777
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ziel), prefix=".%s." % os.path.basename(ziel),
                               suffix=".tmp")
    try:
        os.fchmod(fd, modus)
        with os.fdopen(fd, "wb") as fh:
            fh.write(inhalt.encode("utf-8") if isinstance(inhalt, str) else inhalt)
            fh.flush()
            os.fsync(fh.fileno())
        if erwartet is not None:
            with open(ziel, "rb") as fh:
                if fh.read() != erwartet:
                    raise Abbruch("%s: waehrenddessen von anderer Seite geaendert" % Path(pfad).name)
        if neu_ohne_ueberschreiben:
            os.link(tmp, ziel, follow_symlinks=False)
            os.unlink(tmp)
        else:
            os.replace(tmp, ziel)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def _sicherung_lesen(a):
    """Bytes der Sicherung oder None, wenn am Pfad nichts liegt. Geoeffnet wird mit O_NOFOLLOW (Symlink, auch
    defekt: Abbruch); Dateityp, Besitzer und Rechte 0600 prueft fstat am offenen Deskriptor, gelesen wird
    von genau diesem Deskriptor (keine Luecke zwischen Pruefung und Lesen)."""
    try:
        fd = os.open(a.sicherung, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as ex:
        if ex.errno == errno.ELOOP:
            raise Abbruch("Sicherungspfad ist ein Symlink")
        raise
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise Abbruch("Sicherungspfad ist keine Datei")
        if st.st_uid != os.getuid():
            raise Abbruch("Sicherung gehoert nicht dem eigenen Nutzer")
        if stat.S_IMODE(st.st_mode) != 0o600:
            raise Abbruch("Sicherung hat Rechte %o statt 600" % stat.S_IMODE(st.st_mode))
        return fh.read()


def sicherung_laden(a):
    roh = _sicherung_lesen(a)
    if roh is None:
        raise KeineSicherung("keine Sicherung (%s), erst `sichern`" % a.sicherung)
    try:
        daten = json.loads(roh.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as ex:
        raise Abbruch("Sicherung ist kein gueltiges JSON (%s)" % type(ex).__name__)
    if not isinstance(daten, dict) or daten.get("version") != VERSION:
        raise Abbruch("Sicherung hat unbekanntes Format")
    eintraege = daten.get("eintraege")
    if not isinstance(eintraege, dict) or set(eintraege) != set(MUSTER):
        raise Abbruch("Sicherung unvollstaendig")
    for art, e in eintraege.items():
        if not isinstance(e, dict):
            raise Abbruch("Sicherung %s unbrauchbar" % art)
        if e.get("muster") != MUSTER[art] or e.get("datei") != os.path.abspath(_pfad(a, art)):
            raise Abbruch("Sicherung %s passt nicht zu %s" % (art, _pfad(a, art)))
        for feld, typ in (("matcher_position", int), ("hook_position", int), ("gruppe_hookzahl", int),
                          ("gruppe", dict), ("hook", dict)):
            if not isinstance(e.get(feld), typ):
                raise Abbruch("Sicherung %s: Feld %s fehlt" % (art, feld))
        if not _trifft(e["hook"], MUSTER[art]):
            raise Abbruch("Sicherung %s: Hook ruft %s nicht auf" % (art, MUSTER[art]))
    return eintraege


def _pfad(a, art):
    return a.claude if art == "claude" else a.codex


# --- launchctl --------------------------------------------------------------------------------------------

def _domaene():
    return "gui/%d" % os.getuid()


def _launchctl(a, *argumente):
    """(Exitcode, stdout+stderr). Nicht ausfuehrbar oder Zeitlimit: Abbruch."""
    try:
        r = subprocess.run([a.launchctl, *argumente], stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=LAUNCHCTL_ZEITLIMIT)
    except (OSError, subprocess.TimeoutExpired) as ex:
        raise Abbruch("launchctl %s nicht abgeschlossen (%s)" % (argumente[0], type(ex).__name__))
    ausgabe = (r.stdout or b"") + (r.stderr or b"")
    return r.returncode, ausgabe.decode("utf-8", errors="replace")


def ladezustand(a):
    """GELADEN bei Exit 0 von `launchctl print`; NICHT_GELADEN nur bei Exit 113 zusammen mit
    `Could not find service "<label>"`; alles andere (anderer Code, anderer Text, Zeitlimit) UNBEKANNT."""
    try:
        rc, text = _launchctl(a, "print", "%s/%s" % (_domaene(), a.label))
    except Exception:   # jeder unerwartete Fehler: Zustand unbekannt (fail closed)
        return UNBEKANNT
    if rc == 0:
        return GELADEN
    if rc == NICHT_GEFUNDEN_RC and ('Could not find service "%s"' % a.label) in text:
        return NICHT_GELADEN
    return UNBEKANNT


def _dienst_entladen(a, aus):
    """Fail closed: kehrt nur zurueck, wenn der Dienst nachweislich nicht geladen ist."""
    zustand = ladezustand(a)
    if zustand == UNBEKANNT:
        raise Abbruch("Ladezustand des Dienstes unbekannt, keine Hooks wiederhergestellt")
    if zustand == GELADEN:
        # Massgeblich ist der nachgepruefte Zustand (Ruling F): scheitert bootout, ist der Dienst danach aber
        # nachweislich weg, laeuft der Rueckfall weiter; sonst Abbruch ohne Hooks.
        try:
            rc, _ = _launchctl(a, "bootout", "%s/%s" % (_domaene(), a.label))
            bootout = "rc=%d" % rc
        except Exception as ex:
            bootout = _grund(ex)
        for _ in range(20):
            zustand = ladezustand(a)
            if zustand != GELADEN:
                break
            time.sleep(ENTLADEN_WARTEN)
        if zustand != NICHT_GELADEN:
            raise Abbruch("Dienst nach bootout (%s) %s, keine Hooks wiederhergestellt"
                          % (bootout, "noch geladen" if zustand == GELADEN else "in unbekanntem Zustand"))
        if bootout != "rc=0":
            aus("bootout meldete %s, Dienst aber nachweislich nicht geladen" % bootout)
    aus("Dienst nicht geladen")


def _plist_quelle(a, aus):
    """Die installierte Plist hat Vorrang, sonst die eindeutig neueste Ablage mit passendem Label."""
    if os.path.lexists(a.plist):
        return Path(a.plist)
    ablage = Path(a.zustand) / Path(a.plist).name
    muster = re.escape(ablage.name) + r"(?:\.[0-9]{8}-[0-9]{6})?"
    kandidaten = []
    for pfad in ablage.parent.iterdir():
        if not re.fullmatch(muster, pfad.name) or pfad.is_symlink() or not pfad.is_file():
            continue
        with pfad.open("rb") as fh:
            try:
                daten = plistlib.load(fh)
            except OSError:
                raise
            except Exception:
                aus("Warnung: Defekte Plist uebersprungen: %s" % pfad.name)
                continue
            if isinstance(daten, dict) and daten.get("Label") == a.label:
                kandidaten.append((os.fstat(fh.fileno()).st_mtime_ns, pfad))
    if not kandidaten:
        raise Abbruch("Keine regulaere Plist mit passendem Label in der Ablage")
    neueste = max(zeit for zeit, _ in kandidaten)
    treffer = [pfad for zeit, pfad in kandidaten if zeit == neueste]
    if len(treffer) > 1:
        raise Abbruch("Plist-Ablage mehrdeutig: " + ", ".join(sorted(p.name for p in treffer)))
    return treffer[0]


def _eigene_plist(pfad, stand, inhalt):
    """Ein Austausch und eine Aenderung am selben Inode sind beide Fremdeingriffe."""
    try:
        return os.path.samestat(os.lstat(pfad), stand) and Path(pfad).read_bytes() == inhalt
    except FileNotFoundError:
        return False


def _plist_wegraeumen(a, aus):
    """Plist aus dem automatisch geladenen Ordner in den Zustandsordner verschieben (nie ueberschreiben)."""
    if not os.path.lexists(a.plist):
        return
    os.makedirs(a.zustand, exist_ok=True)
    ziel = os.path.join(a.zustand, os.path.basename(a.plist))
    if os.path.lexists(ziel):
        ziel += ".%s" % time.strftime("%Y%m%d-%H%M%S")
    shutil.move(a.plist, ziel)
    aus("Plist verschoben nach %s" % ziel)


def _zuruecklegen(a, eintraege, aus):
    """Gesicherte Hooks strukturell in den aktuellen Stand zuruecklegen (fremde Aenderungen bleiben). Erst
    alle Dateien lesen und Typen und Struktur pruefen, dann schreiben (Ruling C)."""
    plan = []
    for art, e in eintraege.items():
        daten, roh = laden(_pfad(a, art))
        plan.append((art, roh, daten, wiederherstellen(daten, e)))
    for art, roh, daten, zurueck in plan:
        if zurueck is daten:
            aus("%s: Eintrag vorhanden, unveraendert" % art)
            continue
        atomar_schreiben(_pfad(a, art), _text(zurueck), erwartet=roh)
        aus("%s: Eintrag wiederhergestellt" % art)


def _grund(ex, pfad=None):
    if isinstance(ex, Abbruch):
        return str(ex)
    return "%s (%s)" % (type(ex).__name__, Path(pfad or getattr(ex, "filename", None) or "-").name)


# --- Unterbefehle -----------------------------------------------------------------------------------------

def sichern(a, aus):
    eintraege = {}
    staende = {}
    for art, name in MUSTER.items():
        daten, _ = laden(_pfad(a, art))
        e = eintrag_bilden(daten, name)
        e["datei"] = os.path.abspath(_pfad(a, art))
        eintraege[art] = e
        staende[art] = daten
    # Wiederherstellbarkeit vor dem Schreiben: entfernen und zuruecklegen ergibt exakt den Stand
    for art, e in eintraege.items():
        if wiederherstellen(entfernen(staende[art], e), e) != staende[art]:
            raise Abbruch("%s: Rundweg nicht verlustfrei, nichts gesichert" % art)
    neu = {"version": VERSION, "erstellt": datetime.now().astimezone().isoformat(timespec="seconds"),
           "eintraege": eintraege}
    try:
        alt = sicherung_laden(a)
    except KeineSicherung:
        alt = None
    except Abbruch as ex:
        raise Abbruch("vorhandene Sicherung unbrauchbar (%s), erst zuordnen" % ex)
    if alt is not None:
        if alt == eintraege:
            aus("Sicherung unveraendert vorhanden: %s" % a.sicherung)
            return 0
        raise Abbruch("abweichende Sicherung vorhanden (%s), erst zuordnen" % a.sicherung)
    os.makedirs(os.path.dirname(os.path.abspath(a.sicherung)), exist_ok=True)
    try:
        atomar_schreiben(a.sicherung, _text(neu), modus=0o600, neu_ohne_ueberschreiben=True)
    except FileExistsError:
        raise Abbruch("Sicherungspfad waehrenddessen belegt, nichts geschrieben")
    if sicherung_laden(a) != eintraege:
        raise Abbruch("Sicherung nach dem Schreiben nicht identisch lesbar")
    for art, e in eintraege.items():
        aus("gesichert %s: Gruppe %d, Hook %d (Gruppe mit %d Hooks)"
            % (art, e["matcher_position"], e["hook_position"], e["gruppe_hookzahl"]))
    aus("Sicherung: %s (0600)" % a.sicherung)
    return 0


def pruefen(a, aus):
    ok = True
    anzahl = set()
    try:
        eintraege = sicherung_laden(a)
        aus("Sicherung: vorhanden, Rechte 600")
    except KeineSicherung:
        eintraege = None
        aus("Sicherung: keine")
    except Abbruch as ex:
        eintraege = None
        ok = False
        aus("Sicherung unbrauchbar: %s" % ex)
    for art, name in MUSTER.items():
        try:
            daten, _ = laden(_pfad(a, art))
        except FileNotFoundError:
            aus("%s: Datei fehlt" % art)
            ok = False
            continue
        except Abbruch as ex:
            aus(str(ex))
            ok = False
            continue
        n = len(treffer(daten, name))
        anzahl.add(n)
        zeile = "%s: %d Treffer" % (art, n)
        if n > 1:
            gut = False
        elif not eintraege:
            gut = n == 1
            if n == 0:
                zeile += ", keine Sicherung zum Wiederherstellen"
        else:
            e = eintraege[art]
            try:
                if n == 0:
                    zurueck = wiederherstellen(daten, e)
                    gut = bool(treffer(zurueck, name)) and _hook_an(zurueck, name) == e["hook"]
                else:
                    gut = wiederherstellen(entfernen(daten, e), e) == daten
            except Abbruch:
                gut = False
            if n == 0:
                zeile += ", wiederherstellbar" if gut else ", NICHT wiederherstellbar"
            else:
                zeile += ", aktiv wie gesichert, Rundweg verlustfrei" if gut else ", aktiv, weicht von der Sicherung ab"
        ok = ok and gut
        aus(zeile)
    aus("Plist in LaunchAgents: %s" % ("ja" if os.path.lexists(a.plist) else "nein"))
    zustand = ladezustand(a)
    aus("Dienst geladen: %s" % zustand)
    if not ok or zustand == UNBEKANNT:
        return 1
    if len(anzahl) != 1:
        aus("Uneinheitlicher Hook-Zustand")
        return 1
    if anzahl == {1} and zustand == GELADEN:
        aus("Parallelbetrieb: Hooks aktiv und Dienst geladen")
        return 3
    if anzahl == {0} and zustand == NICHT_GELADEN:
        aus("Vollstaendiger Ausfall: keine Hooks aktiv und Dienst nicht geladen")
        return 4
    return 0


def _hook_an(daten, name):
    t = treffer(daten, name)
    i, j = t[0]
    return _ptu(daten)[i]["hooks"][j]


def _erst_danach_melden(befehl):
    """Auch bei geschlossener Pipe erst alle Schreib- und Rueckfallschritte abschliessen."""
    @wraps(befehl)
    def ausfuehren(a, aus):
        meldungen = []
        try:
            return befehl(a, meldungen.append)
        finally:
            for zeile in meldungen:
                try:
                    aus(zeile)
                except OSError:
                    break
    return ausfuehren


@_erst_danach_melden
def umschalten(a, aus):
    eintraege = sicherung_laden(a)
    zustand = None
    if a.laden:
        try:
            quelle = _plist_quelle(a, aus)
            with quelle.open("rb") as fh:
                stand = os.fstat(fh.fileno())
                plist = fh.read()
        except OSError as ex:
            raise Abbruch("Plist nicht lesbar (%s)" % type(ex).__name__)
        try:
            daten = plistlib.loads(plist)
        except OSError:
            raise
        except Exception:
            raise Abbruch("Plist nicht lesbar: %s" % quelle) from None
        if not isinstance(daten, dict) or daten.get("Label") != a.label:
            raise Abbruch("Plist hat anderes Label")
        zustand = ladezustand(a)
        if zustand == UNBEKANNT:
            raise Abbruch("Ladezustand des Dienstes unbekannt, nichts geaendert")
    # Vor dem ersten Schreiben: beide Dateien genau ein Treffer an der gesicherten Stelle, Rundweg verlustfrei
    plan = []
    for art, e in eintraege.items():
        daten, roh = laden(_pfad(a, art))
        ohne = entfernen(daten, e)
        if wiederherstellen(ohne, e) != daten:
            raise Abbruch("%s: Rundweg nicht verlustfrei, nichts geaendert" % art)
        _hook_skript_pruefen(e)
        plan.append((art, roh, _text(ohne)))
    aus_ablage = a.laden and quelle != Path(a.plist)
    if aus_ablage:
        try:
            os.link(quelle, a.plist, follow_symlinks=False)
        except FileExistsError:
            raise Abbruch("Plist in LaunchAgents inzwischen belegt, nichts geschrieben")
        try:
            os.unlink(quelle)
        except OSError:
            if _eigene_plist(a.plist, stand, plist):
                os.unlink(a.plist)
            raise
        aus("Plist nach LaunchAgents zurueckgelegt")
    erledigt = []
    try:
        for art, roh, neu in plan:
            atomar_schreiben(_pfad(a, art), neu, erwartet=roh)
            erledigt.append(art)
            aus("%s: Eintrag entfernt" % art)
        if aus_ablage and not _eigene_plist(a.plist, stand, plist):
            raise Abbruch("Plist in LaunchAgents waehrenddessen geaendert")
    except Exception as ex:
        if aus_ablage:
            # Eine gleichzeitige Neuinstallation nie verschieben. Die eigene Fassung
            # auch dann erhalten, wenn der neue Inhalt direkt in die Datei geschrieben wurde.
            try:
                if _eigene_plist(a.plist, stand, plist):
                    os.link(a.plist, quelle, follow_symlinks=False)
                    os.unlink(a.plist)
                else:
                    atomar_schreiben(quelle, plist, modus=stat.S_IMODE(stand.st_mode),
                                     neu_ohne_ueberschreiben=True)
            except Exception as fehler:
                aus("Plist nach Teilfehler von Hand pruefen (%s)" % _grund(fehler))
        else:
            _plist_sicher_wegraeumen(a, aus)
        meldung = "Umschalten gescheitert nach %s: %s" % (erledigt or "keinem Schreibvorgang", _grund(ex))
        try:
            _zuruecklegen(a, {k: eintraege[k] for k in erledigt}, aus)
        except Exception as ex2:
            meldung += "; Zuruecksetzen gescheitert: %s, `rueckfall` ausfuehren" % _grund(ex2)
        raise Abbruch(meldung)
    if not a.laden:
        aus("Zwischenstand: Dienst nicht gestartet (ohne --laden)")
        return 0
    fehler = None
    try:
        if zustand != GELADEN:
            rc, _ = _launchctl(a, "bootstrap", _domaene(), a.plist)
            if rc != 0:
                fehler = "launchctl bootstrap rc=%d" % rc
        if fehler is None:
            zustand = ladezustand(a)   # vor jeder Erfolgsmeldung neu pruefen (Ruling E)
            if zustand != GELADEN:
                fehler = "Dienst nicht bestaetigt geladen (%s)" % zustand
    except Exception as ex:   # jeder unerwartete Fehler beim Laden oder Pruefen (Ruling B)
        fehler = ex
    if fehler is not None:
        _plist_sicher_wegraeumen(a, aus)   # zuerst, bevor der Fehlergrund ausgewertet wird
        try:
            rueckfall(a, aus)
        finally:
            aus("Start gescheitert (%s)" % (fehler if isinstance(fehler, str) else _grund(fehler)))
        return 1
    aus("Dienst geladen: ja")
    return 0


def _plist_sicher_wegraeumen(a, aus):
    try:
        _plist_wegraeumen(a, aus)
    except Exception as ex:
        aus("Plist nicht verschoben (%s), von Hand aus LaunchAgents entfernen" % _grund(ex))


def _hook_skript_pruefen(e):
    name = e["muster"]
    try:
        woerter = shlex.split(e["hook"]["command"])
    except ValueError:
        raise Abbruch("%s: Hook-Befehl nicht lesbar" % name)
    pfade = [Path(os.path.expandvars(os.path.expanduser(w)))
             for w in woerter if os.path.basename(w) == name]
    if len(pfade) != 1 or not pfade[0].is_absolute():
        raise Abbruch("%s: Hook-Skriptpfad nicht eindeutig" % name)
    try:
        if pfade[0].is_file():
            with pfade[0].open("rb") as fh:
                fh.read(1)
            return
    except OSError:
        pass
    raise Abbruch("%s: Hook-Skript fehlt oder ist nicht lesbar" % name)


@_erst_danach_melden
def rueckfall(a, aus):
    eintraege = sicherung_laden(a)  # vor jedem Eingriff: ohne Sicherung kein Rueckfall
    for art in MUSTER:   # unerwartete Typen vor jedem Eingriff erkennen
        wiederherstellen(laden(_pfad(a, art))[0], eintraege[art])
        _hook_skript_pruefen(eintraege[art])
    _dienst_entladen(a, aus)
    _plist_wegraeumen(a, aus)
    _zuruecklegen(a, eintraege, aus)
    for art in MUSTER:
        aus("%s: Datei %s" % (art, "vorhanden" if os.path.exists(_pfad(a, art)) else "FEHLT"))
        _hook_skript_pruefen(eintraege[art])
        aus("%s: Hook-Skript %s lesbar" % (art, MUSTER[art]))
    return 0


# --- Aufruf -----------------------------------------------------------------------------------------------

def parser():
    home = Path.home()
    zustand = home / ".local/state/verknuepfen"
    gemeinsam = argparse.ArgumentParser(add_help=False)
    gemeinsam.add_argument("--claude", default=str(home / ".claude/settings.json"))
    gemeinsam.add_argument("--codex", default=str(home / ".codex/hooks.json"))
    gemeinsam.add_argument("--sicherung", default=str(zustand / "hooks-vor-waechter.json"))
    gemeinsam.add_argument("--plist", default=str(home / "Library/LaunchAgents" / (LABEL + ".plist")))
    gemeinsam.add_argument("--zustand", default=str(zustand), help="Zielordner der Plist beim Rueckfall")
    gemeinsam.add_argument("--launchctl", default="/bin/launchctl")
    gemeinsam.add_argument("--label", default=LABEL)
    # Optionen nur am Unterbefehl: argparse ueberschreibt sonst Werte vor dem Unterbefehl mit Vorgaben
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="befehl", required=True)
    for name in ("sichern", "pruefen", "rueckfall"):
        sub.add_parser(name, parents=[gemeinsam])
    u = sub.add_parser("umschalten", parents=[gemeinsam])
    u.add_argument("--laden", action="store_true", help="danach launchctl bootstrap")
    return p


def main(argv=None, aus=print):
    a = parser().parse_args(argv)
    befehl = {"sichern": sichern, "pruefen": pruefen, "umschalten": umschalten, "rueckfall": rueckfall}
    try:
        return befehl[a.befehl](a, aus)
    except Abbruch as ex:
        meldung = "Abbruch: %s" % ex
    except OSError as ex:
        meldung = "Abbruch: %s (%s)" % (type(ex).__name__, Path(ex.filename).name if ex.filename else "-")
    try:
        aus(meldung)
    except OSError:
        pass
    return 1


if __name__ == "__main__":
    sys.exit(main())
