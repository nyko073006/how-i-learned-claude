"""Nachbarstapel des Vault-Waechters (Schritt 4): takten, einmal indexieren, je Notiz die Nachbarn suchen
und als JSON-Zeilen protokollieren. Schreibt nie in Notizen und ruft keine Link-Funktion auf.

Nur Standardbibliothek. Der Stapel laeuft im Hintergrundarbeiter des Waechters (Task 11) und veraendert
den gemeinsamen Zustand nie: er bekommt eine Kopie der offenen Generationen und gibt die erledigten
zurueck; bestaetigt wird im Hauptthread. Meldungen enthalten nie Notiztext, nur Pfade, Zaehler, Gruende.

Festlegungen des Leads: Der Indexlauf laedt keine iCloud-Platzhalter vaultweit nach, und seine Dauer
zaehlt nicht ins Zeitbudget der Nachbarsuche (P8). `bereit` rechnet in Unix-Sekunden, nur das Budget
misst die monotone Uhr (P9). `protokollieren` wendet die Ausschluesse unmittelbar vor der Ausgabe an (P10).
"""
import json
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import MappingProxyType

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nachbarn as nb  # noqa: E402
import verknuepfen as vk  # noqa: E402

UEBERSPRUNGEN = "Schritt 4 übersprungen"
GRUND_SCHWELLE = "Schwelle nicht geeicht"  # wie nb.nachbarn
GRUND_AUSGESCHLOSSEN = "Notiz vom Vektorindex ausgeschlossen"  # wie nb.nachbarn
GRUND_FEHLT = "Notiz nicht im Vault"  # wie nb.nachbarn
# Gruende aus nb.nachbarn, die bis zur naechsten Aenderung der Notiz bestehen: Auftrag abschliessen.
# Alle anderen (qmd, Konfiguration, Python) sind voruebergehend: Auftrag bleibt fuer einen spaeteren Takt.
DAUERHAFT = frozenset({GRUND_AUSGESCHLOSSEN, GRUND_FEHLT, "Notiz ohne Text"})
# Lesegruende aus vk.load_vault (nicht_verarbeitbar), die voruebergehend sein koennen
LESEN_VORUEBERGEHEND = frozenset({vk.GRUND_INSTABIL, "nicht lesbar"})


@dataclass
class StapelErgebnis:
    erledigt: dict = field(default_factory=dict)  # rel -> abgeschlossene Generation
    rueckstau: int = 0  # Auftraege, die beim Hauptthread offen bleiben


def bereit(offen, letzter_index, jetzt, takt, aktiv):
    """Darf ein Stapel starten? Nur mit offenen Auftraegen, ohne laufenden Stapel und frühestens takt
    Sekunden nach dem letzten Start (Unix-Sekunden). Der erste nichtleere Stapel darf sofort laufen;
    liegt der letzte Start in der Zukunft (Uhr zurueckgestellt), blockiert er nicht."""
    if aktiv or not offen:
        return False
    if letzter_index is None:
        return True
    return jetzt - letzter_index >= takt or jetzt < letzter_index


def _zeile(zeit, rel, n):
    return json.dumps({"zeit": zeit, "notiz": rel, "nachbar": n.rel, "score": n.score, "verlinkt": n.verlinkt},
                      ensure_ascii=False, allow_nan=False) + "\n"


def protokollieren(pfad, zeit, rel, treffer, muster=()):
    """Haengt je Treffer eine vollstaendige UTF-8-Zeile an das Protokoll an (Pfad mit ~, Elternordner bei
    Bedarf angelegt). Ausgeschlossene Ausgangsnotiz oder Treffer erscheinen nie. Zeit mit UTC-Offset.
    Fehler (OSError, ValueError etwa bei NaN) gehen an den Aufrufer; es wird dann nichts geschrieben,
    ausser das Betriebssystem bricht mitten im Schreiben ab."""
    if nb.ist_ausgeschlossen(rel, muster):
        return
    if zeit.utcoffset() is None:
        zeit = zeit.astimezone()  # lokale Zone
    stempel = zeit.isoformat(timespec="seconds")
    # Erst alle Zeilen bauen: ein Wertfehler (NaN) bricht ab, bevor ein Byte geschrieben ist
    zeilen = [_zeile(stempel, rel, n) for n in treffer
              if n.rel != rel and not nb.ist_ausgeschlossen(n.rel, muster)]
    if not zeilen:
        return
    ziel = Path(os.path.expanduser(str(pfad)))
    ziel.parent.mkdir(parents=True, exist_ok=True)
    daten = "".join(zeilen).encode("utf-8")
    fd = os.open(ziel, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        ende = os.fstat(fd).st_size
        if ende and os.pread(fd, 1, ende - 1) != b"\n":
            daten = b"\n" + daten
        while daten:
            daten = daten[os.write(fd, daten):]
        os.fsync(fd)
    finally:
        os.close(fd)


def _globaler_grund(einst):
    """Grund, warum kein Stapel laufen darf, bevor qmd aufgerufen wird; sonst None."""
    if einst["graph"].get("schwelle") is None:
        return GRUND_SCHWELLE
    return nb.python_grund()


def _index(vault):
    """Ein Indexlauf mit explizitem Vault, ohne vaultweites Nachladen der Platzhalter (P8).
    Gibt None bei Erfolg, sonst den Grund."""
    try:
        rc = vk.main(["index", "--vault", vault, "--ohne-platzhalter"])
    except SystemExit as ex:  # argparse und Einstellungsfehler
        return "Index fehlgeschlagen (Exitcode %s)" % ex.code
    except Exception as ex:  # der Hintergrundarbeiter darf nie still sterben
        return "Index fehlgeschlagen (%s)" % type(ex).__name__
    if rc != 0:
        return "Index fehlgeschlagen (Exitcode %s)" % rc
    return None


def lauf(vault, offen, einst, log, uhr=time.monotonic, halt=None):
    """Ein Nachbarstapel: zulaessige Ausgangsnotizen waehlen, einmal indexieren, dann je Notiz (aelteste
    Generation zuerst) suchen und protokollieren, bis das Zeitbudget (waechter.index_takt) ab Ende des
    Indexlaufs aufgebraucht ist oder `halt` (threading.Event des Dienstes) gesetzt wird; beides wird vor
    jeder Notiz geprueft, die uebrigen bleiben offen. Gibt die abgeschlossenen Generationen und den Rueckstau
    zurueck."""
    offen = MappingProxyType(dict(offen))  # unveraenderliche Kopie; der Hauptthread behaelt das Original
    erledigt = {}
    muster = einst["graph"].get("ausschluss", [])
    root = os.path.abspath(os.path.expanduser(vault))

    def ende(grund=None):
        rest = len(offen) - len(erledigt)
        if rest:
            log("Rückstau: %d Aufträge bleiben offen%s" % (rest, ", " + grund if grund else ""))
        return StapelErgebnis(dict(erledigt), rest)

    def abschliessen(rel, grund):
        log("%s: %s (%s)" % (UEBERSPRUNGEN, grund, rel))
        erledigt[rel] = offen[rel]

    zulaessig = []
    for rel in sorted(offen, key=lambda r: (offen[r], r)):
        if nb.ist_ausgeschlossen(rel, muster):
            abschliessen(rel, GRUND_AUSGESCHLOSSEN)
            continue
        try:
            os.lstat(os.path.join(root, rel))
        except (FileNotFoundError, NotADirectoryError):
            abschliessen(rel, GRUND_FEHLT)
        except OSError as ex:
            log("%s: Dateistatus unklar (%s, %s), später erneut" % (UEBERSPRUNGEN, rel, type(ex).__name__))
        else:
            zulaessig.append(rel)
    if not zulaessig:
        return ende()
    grund = _globaler_grund(einst) or _index(vault)
    if grund:
        log("%s: %s, %d Notizen nicht gesucht" % (UEBERSPRUNGEN, grund, len(zulaessig)))
        return ende()

    budget = einst["waechter"]["index_takt"]
    start = uhr()  # erst nach dem Index (P8)
    try:
        v = vk.load_vault(vault)
    except OSError as ex:
        log("%s: Vault nicht lesbar (%s), %d Notizen nicht gesucht" % (UEBERSPRUNGEN, ex.strerror or ex,
                                                                        len(zulaessig)))
        return ende()
    pfad = einst["waechter"]["protokoll"]
    for rel in zulaessig:
        if halt is not None and halt.is_set():
            return ende("Haltesignal, Stapel vorzeitig beendet")
        if uhr() - start >= budget:
            return ende("Zeitbudget %g s aufgebraucht" % budget)
        if rel not in v.texts:
            abschliessen(rel, GRUND_FEHLT)
            continue
        if rel not in v.staende:
            lesegrund = v.nicht_verarbeitbar.get(rel, "kein Lesestand")
            if lesegrund in LESEN_VORUEBERGEHEND:
                log("%s: %s (%s), später erneut" % (UEBERSPRUNGEN, lesegrund, rel))
            else:
                abschliessen(rel, lesegrund)
            continue
        try:
            treffer, grund = nb.nachbarn(v, rel, einst, mit_verlinkten=True)
        except Exception as ex:  # nie den Arbeiter verlieren; Auftrag bleibt offen
            log("%s: Nachbarsuche fehlgeschlagen (%s) (%s)" % (UEBERSPRUNGEN, type(ex).__name__, rel))
            continue
        if grund:
            if grund in DAUERHAFT:
                abschliessen(rel, grund)
            else:
                log("%s: %s (%s), später erneut" % (UEBERSPRUNGEN, grund, rel))
            continue
        if not vk.unveraendert(v.files[rel], v.staende[rel]):
            log("Nachbarn %s verworfen: seit dem Lesen geändert, später erneut" % rel)
            continue
        try:
            protokollieren(pfad, datetime.now().astimezone(), rel, treffer, muster)
        except OSError as ex:
            log("Protokoll nicht schreibbar (%s): %s; %s und Rest bleiben offen"
                % (pfad, ex.strerror or ex, rel))
            return ende("Protokollfehler")
        except ValueError as ex:
            log("Protokoll für %s abgelehnt (%s), später erneut" % (rel, ex))
            continue
        unverlinkt = sum(n.verlinkt is False for n in treffer)
        verlinkt = sum(n.verlinkt is True for n in treffer)
        unbekannt = len(treffer) - unverlinkt - verlinkt
        log("Nachbarn %s: %d Treffer (%d unverlinkt, %d verlinkt%s)"
            % (rel, len(treffer), unverlinkt, verlinkt, ", %d unbekannt" % unbekannt if unbekannt else ""))
        erledigt[rel] = offen[rel]
    return ende()
