"""Belege: wertet das Nachbarprotokoll (JSONL des Wächters) gegen den heutigen Vault aus.
Nur lesend, keine qmd-Abfrage, keine Notiztexte in der Ausgabe.

    verknuepfen.py belege [--vault V] [--seit YYYY-MM-DD] [--alle]

Protokollvertrag: eine UTF-8-JSON-Zeile je Treffer mit zeit (ISO-8601 mit UTC-Offset), notiz und
nachbar (Vault-relative NFC-Pfade mit .md), score (endliche Zahl) und verlinkt (Boolean oder null bei unbekanntem Status).
"""
import json
import os
import re
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nachbarn as nb  # noqa: E402
import verknuepfen as vk  # noqa: E402

DATUM = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z", re.ASCII)
# Strenges ISO-8601 laut Protokollvertrag: T als Trenner, Sekunden optional, beliebig viele Nachkommastellen, Offset Z oder +-hh:mm (hh bis 23, mm bis 59)
ZEIT = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)\Z",
                  re.ASCII)
NACHKOMMA = re.compile(r"\.(\d+)", re.ASCII)
UNGUELTIG_UTF8 = "\x00"  # Platzhalterzeile fuer nicht dekodierbare Bytes; kein gueltiges JSON


def _konstante(name):
    raise ValueError("Konstante %s" % name)


def _pfad_ok(p):
    return isinstance(p, str) and p.endswith(".md") and vk.kanonisch(p) == p


def _lesen(zeile):
    """Eine Protokollzeile -> (Datensatz, None) oder (None, Grund). Der Grund nennt nie Inhalt."""
    if zeile.startswith(UNGUELTIG_UTF8):
        return None, "kein gültiges UTF-8"
    try:
        d = json.loads(zeile, parse_constant=_konstante)
    except ValueError:
        return None, "kein gültiges JSON"
    if not isinstance(d, dict):
        return None, "kein Objekt"
    for k in ("zeit", "notiz", "nachbar", "score", "verlinkt"):
        if k not in d:
            return None, "Feld %s fehlt" % k
    if not isinstance(d["zeit"], str) or not ZEIT.match(d["zeit"]):
        return None, "zeit ungültig"
    try:
        # Nachkommastellen auf Mikrosekunden kuerzen (abschneiden, nie runden)
        zeit = datetime.fromisoformat(NACHKOMMA.sub(lambda m: "." + m.group(1)[:6], d["zeit"]))
    except ValueError:
        return None, "zeit ungültig"
    if zeit.tzinfo is None or zeit.utcoffset() is None:
        return None, "zeit ohne UTC-Offset"
    if not _pfad_ok(d["notiz"]) or not _pfad_ok(d["nachbar"]):
        return None, "Pfad ungültig"
    s = d["score"]
    if not nb._zahl(s):  # ueberlaufsicher, gemeinsame Regel mit den Einstellungen
        return None, "score ungültig"
    if d["verlinkt"] is not None and not isinstance(d["verlinkt"], bool):
        return None, "verlinkt ungültig"
    m = NACHKOMMA.search(d["zeit"])
    # Abgeschnittener Rest als Ziffernfolge ohne Endnullen: so entspricht der lexikografische Vergleich dem
    # numerischen (.1 < .12, .0001 < .1), ohne Zahlumwandlung und damit ohne Ziffernlimit
    rest = (m.group(1)[6:] if m else "").rstrip("0")
    return (zeit, rest, d), None


def auswerten(v, zeilen, einst, seit=None, alle=False):
    """Paare, die bei der Beobachtung unverlinkt und ab der aktuellen Schwelle waren.
    Ohne alle nur die heute noch unverlinkten, mit alle zusätzlich die inzwischen verlinkten.
    Rückgabe: (Datensätze absteigend nach Score, Warnungen mit Zeilennummer)."""
    g = einst["graph"]
    schwelle = g.get("schwelle")
    if schwelle is None:
        raise nb.NachbarnFehler("Schwelle nicht geeicht")
    muster = g.get("ausschluss", [])
    warn, bester, status = [], {}, {}
    unbekannt = 0
    for nr, roh in enumerate(zeilen, 1):
        if not roh.strip():
            continue
        try:
            erg, grund = _lesen(roh)
        except Exception:  # Netz unter den spezifischen Gruenden: eine Zeile bricht nie die Auswertung ab
            erg, grund = None, "nicht auswertbar"
        if grund:
            warn.append("Zeile %d übersprungen: %s" % (nr, grund))
            continue
        zeit, rest, d = erg
        if seit is not None:
            try:
                tag = zeit.astimezone().date()
            except (OverflowError, OSError, ValueError):
                warn.append("Zeile %d übersprungen: Zeitpunkt nicht darstellbar" % nr)
                continue
            if tag < seit:
                continue
        a, b = d["notiz"], d["nachbar"]
        if a == b or nb.ist_ausgeschlossen(a, muster) or nb.ist_ausgeschlossen(b, muster):
            continue
        if d["verlinkt"] or not nb.ueber_schwelle(d["score"], schwelle):
            continue
        if d["verlinkt"] is None:
            unbekannt += 1
            continue
        fehlt = [p for p in (a, b) if p not in v.texts]
        if fehlt:
            warn.append("Zeile %d übersprungen: Notiz nicht im Vault" % nr)
            continue
        schluessel = tuple(sorted((a, b)))
        if schluessel not in status:
            status[schluessel] = vk.linkstatus(v, a, b)
        if status[schluessel] is None:
            unbekannt += 1
            continue
        alt = bester.get(schluessel)
        if alt is None or (d["score"], zeit, rest) >= (alt[0]["score"], alt[1], alt[2]):
            bester[schluessel] = (d, zeit, rest)
    if unbekannt:
        warn.append("%d %s übersprungen: Linkstatus unbekannt" %
                    (unbekannt, "Zeile" if unbekannt == 1 else "Zeilen"))
    res = []
    for schluessel, (d, _zeit, _rest) in bester.items():
        a, b = d["notiz"], d["nachbar"]
        heute = status[schluessel]
        if heute and not alle:
            continue
        res.append({"zeit": d["zeit"], "notiz": a, "nachbar": b, "score": d["score"],
                    "verlinkt": False, "heute_verlinkt": heute})
    res.sort(key=lambda r: (-r["score"], r["notiz"], r["nachbar"]))
    return res, warn


def _seit(text):
    if text is None:
        return None
    if not DATUM.match(text):
        raise ValueError(text)
    return date.fromisoformat(text)


def _zeilen(pfad):
    with open(pfad, "rb") as fh:
        for roh in fh:
            try:
                yield roh.decode("utf-8")
            except UnicodeDecodeError:
                yield UNGUELTIG_UTF8


def cmd_belege(a):
    try:
        seit = _seit(a.seit)
    except ValueError:
        print("--seit erwartet ein gültiges Datum im Format YYYY-MM-DD", file=sys.stderr)
        return 2
    vault = os.path.expanduser(a.vault)
    if not os.path.isdir(vault):
        print("Vault nicht gefunden: %s" % vault, file=sys.stderr)
        return 2
    einst = nb.einstellungen_laden()
    for w in einst["warnungen"]:
        print("Warnung: %s" % w, file=sys.stderr)
    if einst["graph"].get("schwelle") is None:
        print("Schwelle nicht geeicht: erst `verknuepfen.py index` und Eichung laufen lassen", file=sys.stderr)
        return 1
    grund = nb.python_grund()
    if grund:
        print("Belege nicht möglich: %s" % grund, file=sys.stderr)
        return 1
    pfad = os.path.expanduser(einst["waechter"]["protokoll"])
    if not os.path.isfile(pfad):
        print("Protokoll nicht gefunden: %s" % pfad, file=sys.stderr)
        return 1
    vk.vl.platzhalter_laden(vault, vk.vl.icloud_frist())
    v = vk.load_vault(vault)
    try:
        res, warn = auswerten(v, _zeilen(pfad), einst, seit, a.alle)
    except OSError as ex:
        print("Protokoll nicht lesbar: %s (%s)" % (pfad, ex.strerror or ex), file=sys.stderr)
        return 1
    for w in warn:
        print("Warnung: %s" % w, file=sys.stderr)
    for r in res:
        print("%.2f  %s  %s  %s" % (r["score"], r["notiz"], r["nachbar"],
                                    "inzwischen verlinkt" if r["heute_verlinkt"] else "unverlinkt"))
    print("%d Paare" % len(res))
    if a.alle:
        print("%d inzwischen verlinkt" % sum(1 for r in res if r["heute_verlinkt"]))
    return 0
