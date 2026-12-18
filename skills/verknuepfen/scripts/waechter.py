#!/opt/homebrew/bin/python3
"""Vault-Waechter: Dienst, der geaenderte Vault-Notizen nach einer Ruhezeit verlinkt und ihre Nachbarn
protokolliert.

    /opt/homebrew/bin/python3 waechter.py

Ablauf beim Start (Exit 1 mit Logzeile bei jedem Fehler, Exit 0 bei `waechter.an: false`):
1. Betriebslog `~/.local/state/verknuepfen/waechter.log` (anhaengend, UTF-8) oeffnen; geht das nicht:
   Meldung auf stderr.
2. Einstellungen laden, Warnungen protokollieren, ausgeschaltet: beenden.
3. Vault-Pfad aus den Einstellungen, leer: Fehler vor jeder Pfadexpansion.
4. `pruefe_vault`: Wurzel per `os.listdir` (leere Liste ist ein Fehler), dann Anzahl tatsaechlich lesbarer
   zulaessiger Notizen (null ist ein Fehler).
5. `zustand.json` laden und jeden Bestandseintrag pruefen (dev, ino, mtime_ns, size als Ganzzahl).
6. Watchman verbinden (`start` mit gespeicherter Uhr und Bestand), Startpaket anwenden, Bereitschaftsprobe im
   Vault, deren Pakete anwenden. Erst dann die Zeile `bereit`.

Betrieb: Die Hauptschleife wartet auf Watchman hoechstens bis zur naechsten Faelligkeit oder KONTROLLE
Sekunden. Eingehende Pakete gehen vor faelligen Schreibauftraegen; je Durchlauf wird hoechstens eine faellige
Notiz verarbeitet (`waechter_link.verarbeiten` prueft Dateistand und Ruhezeit selbst). Schritt 4 laeuft in
einem einzigen Hintergrundarbeiter (`ThreadPoolExecutor(max_workers=1)`, hoechstens ein offenes Future) mit
einer Kopie der offenen Nachbarauftraege; bestaetigt wird nur im Hauptthread. Alle Aenderungen am Zustand
gehoeren dem Hauptthread.

Eigentum am Bestand (Festlegung Lead): `zustand.bestand` ist nach jedem Paket dasselbe Dict, das Watchman als
Vergleichsbasis haelt (`paket.bestand`). Schreibt `waechter_link.verarbeiten` dort einen neuen Stand, hebt
das auch die Basis von Watchman an; so erzeugt dieselbe Aenderung kein zweites Ereignis.

Fehler der Verbindung, eine nicht uebertragbare Sperre bei Umbenennung oder ein unerwarteter Fehler beenden
den Dienst mit Exit 1, ohne den angefangenen Paketstand zu speichern; der Wiederanlauf erhaelt das Paket ab
der gespeicherten Uhr erneut. SIGTERM und SIGINT halten geordnet an: Zustand sichern, Verbindung schliessen,
Exit 0. Unbestaetigte Nachbarauftraege bleiben dauerhaft offen.

Zeiten im Zustand sind Unix-Sekunden (`letzter_index` ist der Start des letzten Stapels, Festlegung P9).
Meldungen enthalten nie Notiztext, nur Pfade, Zaehler und Gruende.
"""
import argparse
import json
import os
import signal
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nachbarn as nb  # noqa: E402
import verknuepfen as vk  # noqa: E402
import waechter_link as wl  # noqa: E402
import waechter_stapel as wst  # noqa: E402
import waechter_watchman as ww  # noqa: E402
from waechter_zustand import EIGEN, Zustand  # noqa: E402

ZUSTANDSORDNER = (".local", "state", "verknuepfen")  # unter dem expandierten Nutzer-Home
LOGNAME = "waechter.log"
ZUSTANDSNAME = "zustand.json"
KONTROLLE = 2.0          # Sekunden: laengste Wartezeit auf Watchman, danach Arbeiter und Faelligkeiten pruefen
PROBE_FRIST = 10.0       # Sekunden fuer die Bereitschaftsprobe

# Austauschbar fuer Tests: Unix-Uhr und Watchman-Fabrik (vault -> Verbindung)
_jetzt = time.time
_watchman_fabrik = ww.Watchman

_halt = threading.Event()


class DienstFehler(Exception):
    """Startfehler oder Abbruch im Betrieb; str(e) ist die Ursache fuer die Logzeile."""


def anhalten():
    """Geordnetes Anhalten anfordern (SIGTERM, SIGINT, Tests). Die Schleife sichert und schliesst."""
    _halt.set()


def zustandsordner():
    return Path(os.path.expanduser("~"), *ZUSTANDSORDNER)


# --- Betriebslog -----------------------------------------------------------------------------------------

class _Betriebslog:
    """Anhaengendes UTF-8-Log, eine Zeile je Meldung mit Zeitstempel. Threadsicher. Ein Schreibfehler (etwa
    ENOSPC) geht auf stderr und bleibt in `fehler` stehen; der Hauptthread bricht dann mit Exit 1 ab, statt
    ohne Betriebslog weiterzuarbeiten."""

    def __init__(self, pfad):
        self.pfad = Path(pfad)
        self.pfad.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.pfad, "a", encoding="utf-8")
        self._sperre = threading.Lock()
        self.fehler = None

    def __call__(self, text):
        zeile = "%s %s\n" % (datetime.now().astimezone().isoformat(timespec="seconds"),
                             " ".join(str(text).split()))
        with self._sperre:
            try:
                self._fh.write(zeile)
                self._fh.flush()
            except (OSError, ValueError) as ex:
                if self.fehler is None:
                    self.fehler = ex
                print("waechter: Fehler: Betriebslog %s nicht schreibbar (%s): %s"
                      % (self.pfad, type(ex).__name__, zeile.rstrip()), file=sys.stderr)

    def schliessen(self):
        with self._sperre:
            try:
                self._fh.close()
            except OSError:
                pass


def _log_oeffnen(pfad):
    return _Betriebslog(pfad)


def _log_pruefen(log):
    fehler = getattr(log, "fehler", None)
    if fehler is not None:
        raise DienstFehler("Betriebslog nicht schreibbar (%s)" % type(fehler).__name__)


# --- Startpruefung ---------------------------------------------------------------------------------------

def _lesbare_notizen(vault):
    """Anzahl zulaessiger Notizen (vk.is_graph_note), deren erstes Byte sich tatsaechlich lesen laesst.
    iCloud-Platzhalter werden nicht gelesen (das wuerde sie nachladen) und zaehlen nicht."""
    anzahl = 0
    for rel, pfad in vk.vl.walk(vault).items():
        if not vk.is_graph_note(rel) or vk.vl.ist_platzhalter(pfad):
            continue
        try:
            fd = os.open(pfad, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            os.read(fd, 1)
        except OSError:
            continue
        finally:
            os.close(fd)
        anzahl += 1
    return anzahl


def pruefe_vault(vault):
    """Vault-Wurzel per os.listdir pruefen, dann lesbare zulaessige Notizen zaehlen. Gibt die Anzahl (> 0)
    zurueck; fehlende Rechte, leere Wurzelliste oder keine lesbare Notiz: DienstFehler."""
    try:
        eintraege = os.listdir(vault)
    except OSError as ex:
        raise DienstFehler("Vault-Wurzel %s nicht lesbar (%s: %s); launchd braucht /opt/homebrew/bin/python3 "
                           "mit Zugriff auf Dokumente" % (vault, type(ex).__name__, ex.strerror or ex)) from None
    if not eintraege:
        raise DienstFehler("Vault-Wurzel %s liefert eine leere Liste (fehlende Rechte?)" % vault)
    anzahl = _lesbare_notizen(vault)
    if anzahl <= 0:
        raise DienstFehler("keine lesbare Notiz im Vault %s" % vault)
    return anzahl


def _ganzzahl(w):
    return isinstance(w, int) and not isinstance(w, bool)


def _bestand_maengel(bestand):
    """Einzige Stelle der Bestandsregel (Ruling Task 8): Pfade, deren Eintrag nicht dev, ino, mtime_ns und
    size als Ganzzahl (kein bool) traegt."""
    return sorted(rel for rel, s in bestand.items()
                  if not isinstance(s, dict) or not all(_ganzzahl(s.get(k)) for k in ww.STANDFELDER))


def _bestand_pruefen(bestand, pfad):
    """Start: ein mangelhafter Eintrag in zustand.json ist ein DienstFehler wie eine beschaedigte Datei."""
    maengel = _bestand_maengel(bestand)
    if maengel:
        raise DienstFehler("Zustandsdatei %s ungueltig: Bestandseintrag %s unvollstaendig" % (pfad, maengel[0]))


VERMERK = "umbenennung-vermerk.json"   # im Zustandsordner neben zustand.json


def _vermerk_laden(pfad):
    try:
        daten = json.loads(Path(pfad).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as ex:
        raise DienstFehler("Umbenennungsvermerk %s nicht lesbar (%s)" % (pfad, type(ex).__name__)) from None
    if (not isinstance(daten, dict) or set(daten) != {"basis", "vorher"} or not isinstance(daten["vorher"], dict)
            or not (daten["basis"] is None or isinstance(daten["basis"], str))):
        raise DienstFehler("Umbenennungsvermerk %s ungueltig" % pfad)
    return daten


def _vermerk_schreiben(pfad, daten):
    """Exklusive Temp-Datei im selben Ordner (mkstemp), fsync, dann atomar ersetzen; wie
    Zustand.speichern (dort inline, kein gemeinsamer Helfer)."""
    pfad = Path(pfad)
    text = json.dumps(daten, ensure_ascii=False, sort_keys=True)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=pfad.parent, prefix=".vermerk-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, pfad)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _sperren_uebertragen(paare, basis, vermerk_pfad):
    """Sperreintraege aller Umbenennungen eines Pakets wiederholbar uebertragen (Fix-Runde 1, Vorgabe Lead).

    Vor der ersten Sperraenderung haelt der Vermerk den Ausgangsstand aller beruehrten Pfade fest, zusammen
    mit der Uhr des zuletzt gespeicherten Zustands (`basis`). Ein Wiederanlauf mit derselben Basis (das Paket
    wurde nicht gespeichert) setzt diese Eintraege zuerst auf den Ausgangsstand zurueck und ueberträgt dann
    erneut mit `vk.sperre_umbenennen` in Listenfolge. So ist die Sperrdatei nach jedem Abbruch und erneuter
    Anwendung genau so wie nach einer einzigen erfolgreichen Anwendung. Rest: aendert ein anderer Schreiber
    zwischen Abbruch und Wiederanlauf einen beruehrten Eintrag, gilt wieder der Ausgangsstand."""
    vermerk = _vermerk_laden(vermerk_pfad)
    if vermerk is not None and vermerk["basis"] != basis:
        # veraltet: das zugehoerige Paket wurde gespeichert (Abbruch erst danach); ohne Ruecksetzen loeschen
        _vermerk_entfernen(vermerk_pfad)
        vermerk = None
    if not paare and vermerk is None:
        return
    vorher = dict(vermerk["vorher"]) if vermerk is not None else {}
    lk = vk._sperre_lock(None)
    if lk is None or lk is vk.SPERRE_BELEGT:
        raise DienstFehler("Sperrdatei nicht sperrbar, Umbenennungen nicht uebertragen")
    with lk:
        try:
            state = vk.sperre_load(strikt=True)
        except vk.SperreUnlesbar:
            raise DienstFehler("Sperrdatei nicht lesbar, Umbenennungen nicht uebertragen") from None
        notes = state["notes"]
        for alt, neu in paare:
            for p in (alt, neu):
                if p not in vorher:
                    vorher[p] = notes.get(p)
        _vermerk_schreiben(vermerk_pfad, {"basis": basis, "vorher": vorher})
        geaendert = False
        for p, eintrag in vorher.items():
            if notes.get(p) != eintrag:
                geaendert = True
                if eintrag is None:
                    notes.pop(p, None)
                else:
                    notes[p] = eintrag
        if geaendert and not vk.sperre_save(state):
            raise DienstFehler("Sperrdatei nicht zuruecksetzbar, Umbenennungen nicht uebertragen")
    for alt, neu in paare:
        if not vk.sperre_umbenennen(alt, neu):
            raise DienstFehler("Sperreintrag %s -> %s nicht uebertragbar, Paket nicht gespeichert" % (alt, neu))


def _vermerk_entfernen(vermerk_pfad):
    try:
        os.unlink(vermerk_pfad)
    except OSError:   # ein liegengebliebener Vermerk mit alter Basis wird beim naechsten Paket ersetzt
        pass


# --- Ereignisse ------------------------------------------------------------------------------------------

def anwenden(paket, vault, zustand, pfad, jetzt, log):
    """Ein Watchman-Paket strikt in Listenfolge anwenden (Umbenennungen, Loeschungen, Aenderungen) und danach
    Bestand, Uhr und offene Arbeit in einem speichern-Aufruf sichern.

    Vor jeder Wirkung: verletzt ein Bestandseintrag die Bestandsregel, wird das ganze Paket mit DienstFehler
    zurueckgewiesen (nichts gespeichert, keine Sperraenderung).
    Sperreintraege der Umbenennungen gehen wiederholbar ueber `_sperren_uebertragen`; scheitert das:
    DienstFehler, nichts wird gespeichert.

    Ausgeschlossene Pfade erreichen anwenden nicht: Watchman filtert mit derselben Regel
    (`vk.is_graph_note`), siehe Bericht Fix-Runde 1."""
    z = zustand
    maengel = _bestand_maengel(paket.bestand)
    if maengel:
        # Ruling Lead (Fix-Runde 2): vor allen Seiteneffekten zurueckweisen; nichts gespeichert, Sperren und
        # Zustand unveraendert, der Wiederanlauf fragt ab der letzten gueltigen Uhr
        raise DienstFehler("Watchman-Paket mit unvollstaendigem Bestandseintrag %s zurueckgewiesen" % maengel[0])
    vermerk = Path(pfad).parent / VERMERK
    _sperren_uebertragen([(e.alt, e.rel) for e in paket.ereignisse if e.art == "umbenennung"], z.uhr, vermerk)
    frisch = getattr(paket, "frisch", None)
    faellig, unveraendert = set(), 0   # faellig: verschiedene Pfade
    for e in paket.ereignisse:
        if e.art == "umbenennung":
            z.umbenennen(e.alt, e.rel, jetzt)
            faellig.add(e.rel)
            log("umbenannt %s -> %s: Ruhezeit neu" % (e.alt, e.rel))
        elif e.art == "loeschung":
            z.loeschen(e.rel)
            log("geloescht %s: aus der Warteschlange entfernt" % e.rel)
        elif e.art == "aenderung":
            h = wl.inhalts_hash(Path(vault, e.rel))
            if frisch is not None and h is not None and h == z.letzter_hash(e.rel):
                z.schreibgeneration_verwerfen(e.rel)   # wie `aenderung`: keine Generation stehen lassen
                unveraendert += 1   # nach Neustart: Inhalt wie gemeldet, keine neue Nummer, keine Faelligkeit
                continue
            if z.aenderung(e.rel, h, jetzt) == EIGEN:
                log("%s %s" % (EIGEN, e.rel))
            else:
                faellig.add(e.rel)
                log("eingereiht %s: Ruhezeit %g s" % (e.rel, z.ruhezeit))
        else:
            raise DienstFehler("unbekannte Ereignisart %r fuer %s" % (e.art, e.rel))
    if frisch is not None:
        log("frische Instanz: %d Pfade verglichen, abweichend dev %d, ino %d, mtime_ns %d, size %d; faellig %d"
            % (frisch["verglichen"], frisch["dev"], frisch["ino"], frisch["mtime_ns"], frisch["size"], len(faellig)))
        if unveraendert:
            log("unveraendert nach Neustart: %d Pfade (Inhalt gleich dem zuletzt gemeldeten)" % unveraendert)
    z.uhr = paket.uhr
    z.bestand = paket.bestand   # dasselbe Dict wie die Vergleichsbasis von Watchman
    z.speichern(pfad)
    _vermerk_entfernen(vermerk)


def _naechste_faelligkeit(z):
    # Zustand hat keinen oeffentlichen Zugriff auf die Faelligkeitszeiten; nur lesend
    return min(z._faellig.values(), default=None)


# --- Dienst ----------------------------------------------------------------------------------------------

class _Dienst:
    def __init__(self, vault, einst, zustand, pfad, wm, log):
        self.vault, self.einst, self.z, self.pfad, self.wm, self.log = vault, einst, zustand, pfad, wm, log
        self.arbeiter = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nachbarstapel")
        self.future = None

    def _einsammeln(self):
        """Ergebnis eines fertigen Stapels im Hauptthread bestaetigen und sichern."""
        if self.future is None or not self.future.done():
            return
        f, self.future = self.future, None
        try:
            erg = f.result()
        except Exception as ex:   # der Arbeiter darf nie still sterben; Auftraege bleiben offen
            self.log("Fehler Nachbarstapel: %s, Aufträge bleiben offen" % type(ex).__name__)
            return
        for rel, generation in erg.erledigt.items():
            self.z.bestaetigen(rel, generation)
        self.z.speichern(self.pfad)

    def _stapel_starten(self):
        jetzt = _jetzt()
        offen = self.z.stapel()
        if not offen or self.future is not None:
            return
        einst = nb.einstellungen_laden()  # derselbe Takt fuer Startabstand und Zeitbudget
        if not wst.bereit(offen, self.z.letzter_index, jetzt, einst["waechter"]["index_takt"], False):
            return
        self.z.letzter_index = jetzt
        self.z.speichern(self.pfad)
        self.log("Nachbarstapel gestartet: %d Aufträge" % len(offen))
        self.future = self.arbeiter.submit(wst.lauf, self.vault, dict(offen), einst, self.log, halt=_halt)

    def schleife(self):
        z = self.z
        while not _halt.is_set():
            _log_pruefen(self.log)
            self._einsammeln()
            self._stapel_starten()
            jetzt = _jetzt()
            naechste = _naechste_faelligkeit(z)
            frist = KONTROLLE if naechste is None else max(0.0, min(KONTROLLE, naechste - jetzt))
            paket = self.wm.lesen(frist)
            if paket is not None:
                anwenden(paket, self.vault, z, self.pfad, _jetzt(), self.log)
                continue   # erst alle eingegangenen Pakete, dann Schreibauftraege
            if _halt.is_set():
                break
            faellig = z.faellig(_jetzt())
            if faellig:
                wl.verarbeiten(self.vault, faellig[0], z, _jetzt, self.log)
                z.speichern(self.pfad)

    def beenden(self):
        """Geordnetes Ende: fertigen Stapel bestaetigen, Zustand sichern. Ein laufender Stapel wird nicht
        abgewartet; seine Auftraege bleiben offen."""
        self._einsammeln()
        self.z.speichern(self.pfad)

    def schliessen(self):
        self.arbeiter.shutdown(wait=False, cancel_futures=True)


def _starten(log):
    """Startpruefung bis `bereit`. Gibt (_Dienst) zurueck oder None bei ausgeschaltetem Waechter."""
    einst = nb.einstellungen_laden()
    for w in einst["warnungen"]:
        log("Warnung: %s" % w)
    if not einst["waechter"]["an"]:
        log("ausgeschaltet (waechter.an ist false)")
        return None
    try:
        roh = vk.vl.vault_vorgabe()
        vk.dienst_ordner()
    except vk.vl.EinstellungsFehler as ex:
        raise DienstFehler("Einstellungen: %s" % ex) from None
    if roh is None:   # leer oder fehlend, vor jeder Pfadexpansion
        raise DienstFehler("kein Vault-Pfad in %s" % vk.vl.einstellungen_pfad())
    vault = os.path.abspath(os.path.expanduser(roh.strip()))
    anzahl = pruefe_vault(vault)

    pfad = zustandsordner() / ZUSTANDSNAME
    try:
        z = Zustand.laden(pfad, einst["waechter"]["ruhezeit"])
    except ValueError as ex:
        raise DienstFehler(str(ex)) from None
    _bestand_pruefen(z.bestand, pfad)

    wm = _watchman_fabrik(vault)
    dienst = _Dienst(vault, einst, z, pfad, wm, log)
    try:
        start = wm.start(z.uhr, z.bestand)
        anwenden(start, vault, z, pfad, _jetzt(), log)
        for paket in wm.probe(PROBE_FRIST):
            anwenden(paket, vault, z, pfad, _jetzt(), log)
    except BaseException:
        dienst.schliessen()
        wm.schliessen()
        raise
    log("bereit: %d lesbare Notizen in %s, Watchman verbunden, Probe bestätigt (Uhr %s)"
        % (anzahl, vault, z.uhr))
    return dienst


def _signale_setzen():
    if threading.current_thread() is not threading.main_thread():
        return {}
    alt = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        alt[sig] = signal.signal(sig, lambda *_: anhalten())
    return alt


def main(argv=None):
    argparse.ArgumentParser(prog="waechter.py", description=__doc__.split("\n\n")[0]).parse_args(argv)
    _halt.clear()
    logpfad = zustandsordner() / LOGNAME
    try:
        log = _log_oeffnen(logpfad)
    except OSError as ex:
        print("waechter: Fehler: Betriebslog %s nicht beschreibbar (%s: %s)"
              % (logpfad, type(ex).__name__, ex.strerror or ex), file=sys.stderr)
        return 1
    alt = _signale_setzen()
    dienst = None
    code = 1
    try:
        try:
            dienst = _starten(log)
            if dienst is not None:
                _log_pruefen(log)
                dienst.schleife()
                dienst.beenden()
                log("beendet: Zustand gesichert")
            code = 0
        except DienstFehler as ex:
            log("Fehler: %s" % ex)
        except ww.WatchmanFehler as ex:
            log("Fehler: Watchman: %s" % ex)
        except Exception as ex:   # nie still weiterlaufen; Ursache ins Log, Wiederanlauf durch launchd
            log("Fehler: unerwartet %s: %s" % (type(ex).__name__, ex))
        if getattr(log, "fehler", None) is not None:
            code = 1   # ohne Betriebslog nie Erfolg melden (stderr hat die Meldung)
        return code
    finally:
        if dienst is not None:
            dienst.schliessen()
            dienst.wm.schliessen()
        for sig, handler in alt.items():
            signal.signal(sig, handler)
        log.schliessen()


if __name__ == "__main__":
    sys.exit(main())
