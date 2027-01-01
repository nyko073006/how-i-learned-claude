#!/usr/bin/env python3
"""Totmannschalter: meldet, wenn ein wichtiger Zeitjob AUSBLEIBT oder scheitert.

  totmann.py            pruefen, neue Ausfaelle melden (stuendlich per launchd oder cron)
  totmann.py --zeigen   nur anzeigen, nichts senden, nichts merken
  totmann.py --hook     SessionStart: warnt nur, wenn der Totmann selbst steht

Gezaehlt wird der letzte Erfolg, nicht der letzte Start. Gemeldet wird ein Ausfall erst,
wenn er seit 3 Stunden besteht: Nach dem Aufwachen holt der Mac Verpasstes erst nach.
Dann einmal, danach woechentlich, und einmal, wenn es wieder laeuft.
Neue Jobs kommen in JOBS: Name, hoechstens erlaubtes Alter in Stunden, Erfolgszeit, launchd-Label.
"""
import json, os, re, subprocess, sys, time
from datetime import datetime
from pathlib import Path

H = Path(os.environ.get("TOTMANN_HOME") or Path.home())
C = H / ".claude"
STAND = C / "totmann/stand.json"
KARENZ, WIEDERHOLEN, STEHT = 3 * 3600, 7 * 86400, 26 * 3600


def iso(text):
    return datetime.fromisoformat(text).timestamp()


def feld(pfad, name):
    return lambda: iso(json.loads((C / pfad).read_text())[name])


def datei(pfad):
    return lambda: (C / pfad).stat().st_mtime


# Beispiele, durch eigene Jobs ersetzen
JOBS = [
    ("Backup", 40, feld("backup/stand.json", "letztes_backup"), "de.beispiel.backup"),
    ("Aufraeumer", 40, datei("aufraeumer/verlauf.tsv"), None),
]


def exitcode(label):
    r = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{label}"], capture_output=True, text=True, timeout=20)
    if r.returncode:
        return "nicht geladen"
    m = re.search(r"last exit code = (-?\d+)", r.stdout)
    return int(m[1]) if m else 0


def pruefen(jobs, jetzt, code=exitcode):
    """{Name: Grund} fuer alles, was ausbleibt. Eine unlesbare Spur ist ein Ausfall, kein Erfolg."""
    aus = {}
    for name, stunden, erfolg, label in jobs:
        try:
            t = erfolg()
            if jetzt - t > stunden * 3600:
                aus[name] = f"kein Erfolg seit {datetime.fromtimestamp(t):%d.%m. %H:%M}" if t else "kein Erfolg verzeichnet"
                continue
            c = code(label) if label else 0
            if c:
                aus[name] = "Job nicht geladen" if isinstance(c, str) else f"letzter Lauf endete mit Fehler {c}"
        except Exception as e:
            aus[name] = f"Spur nicht lesbar ({type(e).__name__})"
    return aus


def abgleichen(aus, offen, jetzt):
    """-> (neuer offen-Stand, Zeilen zum Melden). offen: {Name: {seit, gemeldet}}"""
    neu, zeilen = {}, []
    for name, grund in aus.items():
        e = dict(offen.get(name) or {"seit": jetzt, "gemeldet": 0})
        if jetzt - e["seit"] >= KARENZ and jetzt - e["gemeldet"] >= WIEDERHOLEN:
            zeilen.append(f"⚠️ {name}: {grund}")
            e["gemeldet"] = jetzt
        neu[name] = e
    zeilen += [f"✅ {n}: läuft wieder" for n, e in offen.items() if n not in aus and e["gemeldet"]]
    return neu, zeilen


def senden(text):
    """Mitteilung auf dem Mac; fuer unterwegs durch einen eigenen Bot ersetzen. True nur bei Erfolg."""
    skript = "on run a\ndisplay notification (item 1 of a) with title \"Totmann\"\nend run"
    return subprocess.run(["osascript", "-e", skript, text], capture_output=True, timeout=20).returncode == 0


def lauf(jobs=JOBS, jetzt=None, code=exitcode, sende=senden):
    jetzt = jetzt or time.time()
    try:
        offen = json.loads(STAND.read_text())["offen"]
    except (OSError, ValueError, KeyError):
        offen = {}
    neu, zeilen = abgleichen(pruefen(jobs, jetzt, code), offen, jetzt)
    if zeilen and not sende("Totmann\n" + "\n".join(zeilen)):
        return 1  # Stand bleibt alt: naechste Stunde neuer Versuch, und der Hook sieht es
    tmp = STAND.with_suffix(".tmp")
    tmp.write_text(json.dumps({"zeit": jetzt, "offen": neu}, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, STAND)
    return 0


def hook(jetzt=None):
    jetzt = jetzt or time.time()
    try:
        alt = jetzt - json.loads(STAND.read_text())["zeit"]
    except (OSError, ValueError, KeyError):
        alt = None
    if alt is not None and alt <= STEHT:
        return None
    seit = "ohne Stand" if alt is None else f"seit {alt / 3600:.0f} Stunden still"
    return f"Totmannschalter {seit}: Ausfälle von Backup und anderen Jobs werden gerade nicht gemeldet."


if __name__ == "__main__":
    if "--hook" in sys.argv:
        t = hook()
        if t:
            print(json.dumps({"systemMessage": t, "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": t}}))
    elif "--zeigen" in sys.argv:
        aus = pruefen(JOBS, time.time())
        for n, *_ in JOBS:
            print("AUS " if n in aus else "ok  ", n, "-", aus.get(n, ""))
    else:
        sys.exit(lauf())
