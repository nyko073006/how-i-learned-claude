"""Einzelne faellige Notiz des Vault-Waechters: bei Bedarf aus iCloud nachladen, ueber den Link-Kern
verlinken und das Ergebnis im Zustand melden.

Nur Standardbibliothek. Alle Aenderungen am Zustand gehoeren dem Hauptthread. Meldungen enthalten nie
Notiztext, nur Pfade, Zaehler und Gruende.

Nachladen blockiert nicht (Festlegung Lead P7): `brctl download` stoesst das Laden dieser einen Datei
an, ist sie noch Platzhalter, wird die Notiz nach WARTEZEIT Sekunden neu eingereiht. Nach Ablauf
der `icloud_frist` gilt bis zur naechsten Aenderung die volle Ruhezeit, mindestens WARTEZEIT. Die Uhr
ist der uebergebene `jetzt`-Aufruf; der erste Versuch je Notiz steht nur im Speicher.
"""
import errno
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verknuepfen as vk  # noqa: E402

BEREIT = "bereit"
WARTEN = "warten"
FEHLT = "fehlt"
UNKLAR = "unklar"
WARTEZEIT = 30          # Sekunden bis zum naechsten Versuch bei Platzhalter
FRIST_VORGABE = 600     # wie vault_lint.ICLOUD_FRIST_VORGABE, bei fehlerhafter Einstellung

MAX_DOWNLOADS = 4
_DOWNLOADS = {}         # Pfad -> (brctl-Prozess, monotone Startzeit), nur im Hauptthread
_ERSTVERSUCH = {}       # (vault, rel) -> (Ereignis, Startzeit oder None fuer Ruhezeit-Takt)


def inhalts_hash(pfad):
    """SHA-256 (hex) der tatsaechlichen Bytes. None, wenn die Datei fehlt, nur in iCloud liegt
    (Platzhalter, ohne Downloadanforderung), ein Link ist oder nicht gelesen werden kann."""
    pfad = str(pfad)
    if vk.vl.ist_platzhalter(pfad):
        return None
    try:
        fd = os.open(pfad, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        h = hashlib.sha256()
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            h.update(b)
    except OSError:
        return None
    finally:
        os.close(fd)
    return h.hexdigest()


def _vorhanden(pfad):
    """True: Eintrag existiert, False: verschwunden, None: nicht entscheidbar (anderer Fehler)."""
    try:
        os.lstat(pfad)
        return True
    except FileNotFoundError:
        return False
    except OSError as ex:
        return False if ex.errno == errno.ENOTDIR else None


def nachladen(pfad, frist):
    """Stellt eine einzelne Datei lokal bereit. bereit: Inhalt liegt vor; warten: Platzhalter, Download
    angestossen oder nicht moeglich (frist 0 = kein Download); fehlt: Datei ist verschwunden.
    unklar: Status nicht lesbar. Nur abgebrochene Prozesse werden mit wait eingesammelt."""
    pfad = str(pfad)
    nun = time.monotonic()
    for name, (prozess, start) in list(_DOWNLOADS.items()):
        if prozess.poll() is None:
            if nun - start < vk.vl.BRCTL_FRIST:
                continue
            prozess.terminate()
            if prozess.poll() is None:
                prozess.kill()
            try:
                prozess.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                continue  # Platz belegt lassen, beim naechsten Aufruf erneut pruefen
        del _DOWNLOADS[name]
    da = _vorhanden(pfad)
    if da is False:
        return FEHLT
    if da is None:
        return UNKLAR
    if not vk.vl.ist_platzhalter(pfad):
        return BEREIT
    if frist > 0 and pfad not in _DOWNLOADS and len(_DOWNLOADS) < MAX_DOWNLOADS:
        try:
            prozess = subprocess.Popen([vk.vl.BRCTL, "download", pfad],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _DOWNLOADS[pfad] = (prozess, time.monotonic())
        except (subprocess.SubprocessError, OSError):
            pass
    return WARTEN


def _frist():
    try:
        return vk.vl.icloud_frist(), ""
    except vk.vl.EinstellungsFehler:
        return FRIST_VORGABE, "Warnung: Einstellung icloud_frist ungueltig, Vorgabe %d s, " % FRIST_VORGABE


def _stand_dict(gelesen):
    return {"dev": gelesen.dev, "ino": gelesen.ino, "mtime_ns": gelesen.mtime_ns, "size": len(gelesen.raw)}


def _seit_faelligkeit_geaendert(z, rel, gelesen, hash):
    """True, wenn der gelesene Stand von dem abweicht, der dem Zustand zuletzt gemeldet wurde: Hash der
    letzten Aenderung (Zustand.letzter_hash) und Watchman-Bestand (Zustand.bestand: dev, ino, mtime_ns,
    size). Fehlende Angaben (None, kein Eintrag, fehlendes Feld) pruefen nichts."""
    letzter = z.letzter_hash(rel)
    if letzter is not None and letzter != hash:
        return True
    bekannt = z.bestand.get(rel)
    if isinstance(bekannt, dict):
        return any(k in bekannt and bekannt[k] != v for k, v in _stand_dict(gelesen).items())
    return False


def _spaeter(z, rel, jetzt, sekunden):
    """Neu einreihen, faellig in `sekunden` (Zustand.neu_einreihen addiert die Ruhezeit selbst)."""
    z.neu_einreihen(rel, jetzt - z.ruhezeit + sekunden)


def verarbeiten(vault, rel, zustand, jetzt, log):
    """Verarbeitet eine faellige Notiz. vault: absoluter Vault-Pfad, rel: Vault-relativ. jetzt() ist die
    Uhr (Unix-Sekunden), log(zeile) der Betriebslog. Nie Notiztext in Meldungen."""
    z = zustand
    rel = vk.vl.nfc(rel)
    if not vk.is_graph_note(rel):
        z.loeschen(rel)
        log("ausgeschlossen %s" % rel)
        return
    pfad = Path(vault, rel)
    schluessel = (str(vault), rel)
    # aenderung ersetzt den Eintrag auch bei gleichem Hash, neu_einreihen behaelt ihn.
    ereignis = z._letzte.get(rel)
    frist, warnung = _frist()

    def melden(text):
        log(warnung + text)

    nun = jetzt()
    vorher, start = _ERSTVERSUCH.get(schluessel, (ereignis, nun))
    if vorher is not ereignis:
        _ERSTVERSUCH.pop(schluessel, None)
        start = nun
    abgelaufen = start is not None and (frist <= 0 or nun - start >= frist)
    stand = nachladen(pfad, 0 if abgelaufen else frist)
    if stand == WARTEN:
        if abgelaufen:
            _ERSTVERSUCH[schluessel] = (ereignis, None)
            meldung = "iCloud-Frist abgelaufen %s: neu eingereiht" % rel
        else:
            _ERSTVERSUCH[schluessel] = (ereignis, start)
            meldung = "wartet auf iCloud-Download %s" % rel
        pause = max(z.ruhezeit, WARTEZEIT) if abgelaufen or start is None else WARTEZEIT
        _spaeter(z, rel, nun, pause)
        melden(meldung)
        return
    if stand == UNKLAR:
        z.neu_einreihen(rel, nun)
        melden("Dateistatus unklar %s: neu eingereiht" % rel)
        return
    _ERSTVERSUCH.pop(schluessel, None)
    if stand == FEHLT:
        z.loeschen(rel)
        melden("fehlt %s: aus der Warteschlange entfernt" % rel)
        return

    try:
        gelesen = vk.lesestand(str(pfad))
    except FileNotFoundError:
        z.loeschen(rel)
        melden("fehlt %s: aus der Warteschlange entfernt" % rel)
        return
    except OSError as ex:
        z.neu_einreihen(rel, jetzt())
        melden("Fehler %s: nicht lesbar (%s), neu eingereiht" % (rel, type(ex).__name__))
        return

    h = hashlib.sha256(gelesen.raw).hexdigest()
    if _seit_faelligkeit_geaendert(z, rel, gelesen, h):
        # wie eine erkannte Aenderung: volle Ruhezeit, Vergleichsstand nachziehen, sonst weicht jeder
        # weitere Versuch ohne Folgeereignis wieder ab
        z.aenderung(rel, h, jetzt())
        z.bestand[rel] = _stand_dict(gelesen)
        melden("geaendert seit Faelligkeit %s: volle Ruhezeit erneut" % rel)
        return

    try:
        erg = vk.link_einzeln(str(vault), rel, erwartet=gelesen)
    except Exception as ex:  # nie Notiztext; nur der Typ
        z.neu_einreihen(rel, jetzt())
        melden("Fehler %s: Link-Kern warf %s, neu eingereiht" % (rel, type(ex).__name__))
        return
    vk.link_log(rel, erg)

    if erg.status == vk.GESCHRIEBEN:
        h = erg.hash   # SHA-256 der vom Kern geschriebenen Bytes, nicht ein spaeterer Plattenstand
        z.erledigt(rel)
        z.eigen(rel, h, jetzt())
        melden("verarbeitet %s" % rel)
    elif erg.status == vk.UNVERAENDERT:
        z.erledigt(rel)
        melden("verarbeitet %s" % rel)
    elif erg.status == vk.FEHLT:
        z.loeschen(rel)
        melden("fehlt %s: aus der Warteschlange entfernt" % rel)
    elif erg.status == vk.VERWORFEN:
        z.neu_einreihen(rel, jetzt())
        melden("verworfen wegen \u00c4nderung %s: neu eingereiht" % rel)
    else:  # fehler und alles Unbekannte; nie nach dem Fehlertext entscheiden
        z.neu_einreihen(rel, jetzt())
        melden("Fehler %s: neu eingereiht" % rel)
