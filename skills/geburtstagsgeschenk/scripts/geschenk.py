#!/usr/bin/env python3
"""Geburtstagsgeschenk: Claude baut einmal pro Woche heimlich an einem Geschenk.

Befehle:
  einrichten TT.MM   Geburtstag festlegen (geht genau einmal) und den Hook eintragen
  status             Tage, Läufe und Kosten, nie der Inhalt
  aufhoeren          Hook wieder austragen, Geschenk bleibt liegen
  takt               ruft der SessionStart-Hook auf, startet höchstens einmal pro Woche `bauen`
  bauen              ein Baulauf mit `claude -p`, läuft im Hintergrund

Nur Standardbibliothek, ab Python 3.9.
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

HIER = Path(__file__).resolve().parent
VORLAUF_TAGE = 28      # weniger Vorlauf heißt Leckeier: Geschenk erst im Jahr darauf
TAKT_TAGE = 7
LAUF_MINUTEN = 30
MAX_BYTES = 3_000_000
IM_LAUF = "GEBURTSTAGSGESCHENK_LAUF"


class Fehler(Exception):
    pass


# --- Verschlüsselung -------------------------------------------------------
# Python bringt kein AES mit. Deshalb HMAC-SHA256 im Zählermodus als Schlüsselstrom
# und danach ein HMAC über das Ergebnis. huelle.html rechnet dasselbe in JavaScript.

def _hmac(schluessel, daten):
    return hmac.new(schluessel, daten, hashlib.sha256).digest()


def _strom(schluessel, nonce, laenge):
    bloecke = (_hmac(schluessel, nonce + i.to_bytes(4, "big")) for i in range((laenge + 31) // 32))
    return b"".join(bloecke)[:laenge]


def _xor(a, b):
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big")


def verschluesseln(schluessel, klar):
    nonce = secrets.token_bytes(16)
    geheim = _xor(klar, _strom(_hmac(schluessel, b"strom"), nonce, len(klar)))
    return nonce + geheim + _hmac(_hmac(schluessel, b"marke"), nonce + geheim)


def entschluesseln(schluessel, blob):
    rumpf, marke = blob[:-32], blob[-32:]
    if len(blob) < 48 or not hmac.compare_digest(marke, _hmac(_hmac(schluessel, b"marke"), rumpf)):
        raise Fehler("Eine Datei des Geschenks ist beschädigt.")
    return _xor(rumpf[16:], _strom(_hmac(schluessel, b"strom"), rumpf[:16], len(rumpf) - 16))


# --- Ablage ----------------------------------------------------------------

def _schreibe(pfad, daten, modus=0o600):
    pfad = Path(os.path.realpath(pfad))
    fd, tmp = tempfile.mkstemp(dir=str(pfad.parent), prefix=".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(daten)
        os.chmod(tmp, modus)
        os.replace(tmp, pfad)
    except BaseException:
        os.unlink(tmp)
        raise


class Ablage:
    """Alle Dateinamen außer dem Schlüssel sind Hashes, alle Inhalte verschlüsselt."""

    def __init__(self):
        vorgabe = "~/.local/share/geburtstagsgeschenk"
        self.ordner = Path(os.environ.get("GEBURTSTAGSGESCHENK_ORDNER") or vorgabe).expanduser()
        self.schluesseldatei = self.ordner / ".schluessel"

    def gibt_es(self):
        return self.schluesseldatei.is_file() and self.pfad("meta").is_file()

    def anlegen(self):
        self.ordner.mkdir(parents=True, exist_ok=True)
        os.chmod(self.ordner, 0o700)
        if not self.schluesseldatei.exists():
            _schreibe(self.schluesseldatei, secrets.token_bytes(32))

    def _schluessel(self):
        return self.schluesseldatei.read_bytes()

    def pfad(self, name):
        return self.ordner / _hmac(self._schluessel(), b"name:" + name.encode()).hex()[:32]

    def lies(self, name):
        return json.loads(entschluesseln(self._schluessel(), self.pfad(name).read_bytes()))

    def schreib(self, name, wert):
        klar = json.dumps(wert, ensure_ascii=False).encode()
        _schreibe(self.pfad(name), verschluesseln(self._schluessel(), klar))


# --- Datum -----------------------------------------------------------------

def geburtstag_lesen(text):
    """'14.05', '14.5.' oder '14.05.1990' zu (Monat, Tag). Das Jahr wird nicht gebraucht."""
    m = re.fullmatch(r"\s*(\d{1,2})\.\s*(\d{1,2})\.?(?:\s*\d{4})?\s*", text)
    try:
        tag, monat = int(m[1]), int(m[2])
        date(2000, monat, tag)
    except (TypeError, ValueError):
        raise Fehler("Das ist kein Datum. Erwartet wird Tag und Monat, zum Beispiel 14.05.")
    return monat, tag


def geburtstag_im_jahr(jahr, monat, tag):
    try:
        return date(jahr, monat, tag)
    except ValueError:            # 29. Februar in einem Jahr ohne Schalttag
        return date(jahr, 3, 1)


def naechster_geburtstag(ab, monat, tag):
    """Erster Geburtstag am oder nach `ab`."""
    dieses = geburtstag_im_jahr(ab.year, monat, tag)
    return dieses if dieses >= ab else geburtstag_im_jahr(ab.year + 1, monat, tag)


def freigabe_festlegen(heute, monat, tag):
    """(Tag der Freigabe, verpasster Geburtstag oder None)."""
    erster = naechster_geburtstag(heute, monat, tag)
    if (erster - heute).days >= VORLAUF_TAGE:
        return erster, None
    return naechster_geburtstag(erster + timedelta(days=1), monat, tag), erster


# --- HTML-Hülle ------------------------------------------------------------

def huelle_pfad(meta):
    return Path(meta["ziel"]) / ("Geburtstagsgeschenk-%s.html" % meta["freigabe"][:4])


def huelle_schreiben(meta, inhalt):
    paket = {"titel": titel(inhalt["dateien"]), "html": inhalt["dateien"].get("geschenk.html"),
             "laeufe": sum(1 for l in meta["laeufe"] if l["ok"] and l["fuer"] == meta["freigabe"])}
    schluessel = bytes.fromhex(meta["huellenschluessel"])
    daten = {"freigabe": meta["freigabe"], "leckeier": meta["leckeier"], "vorher": meta["vorher"],
             "k": base64.b64encode(schluessel).decode(),
             "d": base64.b64encode(verschluesseln(schluessel, json.dumps(paket).encode())).decode()}
    vorlage = (HIER / "huelle.html").read_text(encoding="utf-8")
    seite = vorlage.replace("/*DATEN*/null", json.dumps(daten))
    ziel = huelle_pfad(meta)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    _schreibe(ziel, seite.encode(), 0o644)


def titel(dateien):
    m = re.search(r"^Titel:\s*(.+)$", dateien.get("notizen.md", ""), re.M)
    return m[1].strip() if m else None


# --- Hook in settings.json -------------------------------------------------

def _settings_pfad():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser() / "settings.json"


def _settings_lesen():
    pfad = _settings_pfad()
    if not pfad.exists():
        return {}
    try:
        daten = json.loads(pfad.read_text(encoding="utf-8"))
        assert isinstance(daten, dict) and isinstance(daten.get("hooks", {}), dict)
        return daten
    except (ValueError, AssertionError):
        raise Fehler("%s ist kein lesbares JSON. Nichts geändert." % pfad)


def _settings_schreiben(daten):
    pfad = _settings_pfad()
    pfad.parent.mkdir(parents=True, exist_ok=True)
    modus = 0o600
    if pfad.exists():
        modus = pfad.stat().st_mode & 0o777
        shutil.copy2(pfad, str(pfad) + ".bak-geburtstagsgeschenk")
    _schreibe(pfad, (json.dumps(daten, indent=2, ensure_ascii=False) + "\n").encode(), modus)


def _ist_unser_hook(hook):
    return "geschenk.py" in hook.get("command", "") and hook["command"].rstrip().endswith("takt")


def hook_austragen():
    daten = _settings_lesen()
    gruppen, gefunden = [], False
    for gruppe in daten.get("hooks", {}).get("SessionStart", []):
        rest = [h for h in gruppe.get("hooks", []) if not _ist_unser_hook(h)]
        gefunden |= len(rest) != len(gruppe.get("hooks", []))
        if rest or not gruppe.get("hooks"):
            gruppen.append(dict(gruppe, hooks=rest))
    if gefunden:
        daten["hooks"]["SessionStart"] = gruppen
        if not gruppen:
            del daten["hooks"]["SessionStart"]
        if not daten["hooks"]:
            del daten["hooks"]
        _settings_schreiben(daten)
    return gefunden


def hook_eintragen():
    daten = _settings_lesen()
    gruppen = daten.setdefault("hooks", {}).setdefault("SessionStart", [])
    if any(_ist_unser_hook(h) for g in gruppen for h in g.get("hooks", [])):
        return False
    skript = shlex.quote(str(HIER / "geschenk.py"))
    # Ohne die Prüfung meldet jede Sitzung einen Fehler, sobald der Skill-Ordner gelöscht ist.
    befehl = "[ ! -f %s ] || python3 %s takt" % (skript, skript)
    gruppen.append({"hooks": [{"type": "command", "command": befehl, "timeout": 10}]})
    _settings_schreiben(daten)
    return True


# --- Baulauf ---------------------------------------------------------------

def _repo_wurzeln():
    pfad = Path(os.environ.get("CLAUDE_SKILLS_EINSTELLUNGEN")
                or "~/.config/claude-skills/einstellungen.json").expanduser()
    try:
        wurzeln = json.loads(pfad.read_text(encoding="utf-8")).get("repo_wurzeln")
    except (OSError, ValueError, AttributeError):
        wurzeln = None
    if not isinstance(wurzeln, list) or not wurzeln:
        wurzeln = ["~/Developer"]
    return [Path(w).expanduser() for w in wurzeln if isinstance(w, str) and w]


def projekte_der_woche():
    """Repo-Namen und eigene Commit-Titel der letzten acht Tage, als Anregung."""
    def git(repo, *args):
        try:
            return subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True,
                                  text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
    zeilen = []
    for wurzel in _repo_wurzeln():
        repos = [p.parent for muster in ("*/.git", "*/*/.git") for p in wurzel.glob(muster)]
        repos.sort(key=lambda r: (r / ".git").stat().st_mtime, reverse=True)
        for repo in repos[:20]:
            mail = git(repo, "config", "user.email")
            titel_ = mail and git(repo, "log", "--since=8.days", "--no-merges", "-F",
                                  "--author=" + mail, "--format=%s", "-n", "12")
            if titel_:
                zeilen.append("%s:" % repo.name)
                zeilen += ["  - " + t[:120] for t in titel_.splitlines()]
    return "\n".join(zeilen[:80])


class _Teile(HTMLParser):
    """Sammelt Skripte und alles, was die Seite aus dem Netz laden würde."""

    def __init__(self):
        super().__init__()
        self.skripte, self.extern, self._offen = [], [], None

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        quelle = a.get("href" if tag == "link" else "src", "")
        if tag != "a" and re.match(r"\s*(https?:)?//", quelle):
            self.extern.append(tag)
        if tag == "script":
            art = a.get("type", "").lower()
            if art in ("", "text/javascript", "application/javascript", "module"):
                self._offen = ".mjs" if art == "module" else ".js"
                self.skripte.append([self._offen, ""])

    def handle_data(self, data):
        if self._offen:
            self.skripte[-1][1] += data

    def handle_endtag(self, tag):
        if tag == "script":
            self._offen = None


def geschenk_pruefen(dateien):
    """Grund, warum der Lauf verworfen wird, oder None. Nennt nie den Inhalt."""
    seite = dateien.get("geschenk.html", "")
    if len(seite) < 500 or "<" not in seite:
        return "kein fertiges geschenk.html"
    if len(seite.encode()) > MAX_BYTES:
        return "geschenk.html ist größer als 3 MB"
    if not titel(dateien):
        return "notizen.md ohne Titel"
    teile = _Teile()
    teile.feed(seite)
    if teile.extern:
        return "geschenk.html lädt etwas aus dem Netz (%s)" % ", ".join(sorted(set(teile.extern)))
    node = shutil.which("node")
    for endung, quelltext in teile.skripte if node else []:
        with tempfile.TemporaryDirectory() as tmp:
            datei = Path(tmp) / ("skript" + endung)
            datei.write_text(quelltext, encoding="utf-8")
            try:
                if subprocess.run([node, "--check", str(datei)], capture_output=True, timeout=30).returncode:
                    return "Syntaxfehler im JavaScript"
            except (OSError, subprocess.TimeoutExpired):
                pass
    return None


def claude_finden():
    kandidaten = [shutil.which("claude"), os.environ.get("CLAUDE_CODE_EXECPATH"),
                  "~/.local/bin/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude"]
    for k in kandidaten:
        if k and os.access(os.path.expanduser(k), os.X_OK):
            return os.path.expanduser(k)
    raise Fehler("Befehl `claude` nicht gefunden")


def claude_rufen(ordner, auftrag, modell, budget):
    """Ein Lauf ohne Shell und Netz, eingesperrt in `ordner`. Gibt die Kosten zurück."""
    befehl = [claude_finden(), "-p", "--restricted", "--safe-mode", "--strict-mcp-config",
              "--tools", "Read,Write,Edit,Glob,Grep", "--permission-mode", "acceptEdits",
              "--permission-prompts", "none", "--no-session-persistence",
              "--model", modell, "--max-budget-usd", str(budget), "--output-format", "json"]
    env = {k: v for k, v in os.environ.items()
           if k not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_ENTRYPOINT")}
    env[IM_LAUF] = "1"
    # Der Auftrag geht über stdin, damit er nicht in der Prozessliste steht.
    try:
        p = subprocess.run(befehl, input=auftrag, cwd=str(ordner), env=env, capture_output=True,
                           text=True, encoding="utf-8", timeout=LAUF_MINUTEN * 60)
    except subprocess.TimeoutExpired:
        raise Fehler("nach %d Minuten abgebrochen" % LAUF_MINUTEN)
    try:
        antwort = json.loads(p.stdout)
    except ValueError:
        raise Fehler("claude: " + (p.stderr.strip()[:200] or "Exit %d ohne Ausgabe" % p.returncode))
    kosten = float(antwort.get("total_cost_usd") or 0)
    if antwort.get("is_error"):
        # Bei subtype "success" steht im Ergebnis die API-Meldung (Limit, Anmeldung), sonst nichts Brauchbares.
        grund = antwort.get("subtype")
        if grund == "success":
            grund = str(antwort.get("result"))[:200]
        fehler = Fehler("claude: %s" % grund)
        fehler.kosten = kosten
        raise fehler
    return kosten


def auftrag_schreiben(meta, inhalt, heute):
    letzter = meta["laeufe"][-1] if meta["laeufe"] else None
    werte = {
        "LAUF": 1 + sum(1 for l in meta["laeufe"] if l["ok"] and l["fuer"] == meta["freigabe"]),
        "WOCHEN": max(0, (date.fromisoformat(meta["freigabe"]) - heute).days // 7),
        "VERWORFEN": "" if not letzter or letzter["ok"] else
                     "\nDer letzte Lauf wurde verworfen. Grund: %s.\n" % letzter["grund"],
        "FRUEHER": ", ".join(inhalt["frueher"]) or "keine",
        "PROJEKTE": meta["projekte"] and projekte_der_woche() or "(keine Angaben)",
    }
    text = (HIER / "auftrag.md").read_text(encoding="utf-8")
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(werte[m[1]]), text)


def _sperre_nehmen(pfad):
    try:
        if time.time() - pfad.stat().st_mtime > 2 * LAUF_MINUTEN * 60:
            pfad.unlink()
    except FileNotFoundError:
        pass
    try:
        os.close(os.open(str(pfad), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        return True
    except FileExistsError:
        return False


def bauen(ablage, rufen=claude_rufen):
    sperre, arbeit = ablage.pfad("sperre"), ablage.pfad("arbeit")
    if not _sperre_nehmen(sperre):
        return
    try:
        meta, inhalt = ablage.lies("meta"), ablage.lies("inhalt")
        fuer = meta["freigabe"]
        if date.today() >= date.fromisoformat(fuer):
            return
        shutil.rmtree(arbeit, ignore_errors=True)       # Rest eines abgestürzten Laufs
        arbeit.mkdir(mode=0o700)
        lauf = {"wann": datetime.now().isoformat(timespec="minutes"), "fuer": fuer,
                "ok": False, "kosten": 0.0, "grund": None}
        dateien = {}
        try:
            for name, text in inhalt["dateien"].items():
                (arbeit / name).write_text(text, encoding="utf-8")
            lauf["kosten"] = rufen(arbeit, auftrag_schreiben(meta, inhalt, date.today()),
                                   meta["modell"], meta["budget"])
            for name in ("geschenk.html", "notizen.md"):
                if (arbeit / name).is_file() and not (arbeit / name).is_symlink():
                    dateien[name] = (arbeit / name).read_text(encoding="utf-8", errors="replace")
            lauf["grund"] = geschenk_pruefen(dateien)
        except (Fehler, OSError) as e:
            lauf["grund"] = str(e)
            lauf["kosten"] = getattr(e, "kosten", lauf["kosten"])
        finally:
            shutil.rmtree(arbeit, ignore_errors=True)
        lauf["ok"] = lauf["grund"] is None

        meta = ablage.lies("meta")          # `takt` kann inzwischen geschrieben haben
        if meta["freigabe"] != fuer or date.today() >= date.fromisoformat(fuer):
            return                          # der Geburtstag ist da, am Geschenk ändert sich nichts mehr
        vorige_schlug_fehl = bool(meta["laeufe"]) and not meta["laeufe"][-1]["ok"]
        meta["laeufe"].append(lauf)
        # Ein Fehlschlag darf morgen noch einmal, der zweite in Folge wartet die volle Woche.
        warten = TAKT_TAGE if lauf["ok"] or vorige_schlug_fehl else 1
        meta["naechster"] = (datetime.now() + timedelta(days=warten)).isoformat()
        if lauf["ok"]:
            inhalt["dateien"] = dateien
            meta["fertig"] = bool(re.search(r"^Stand:\s*fertig\b", dateien["notizen.md"], re.M | re.I))
            ablage.schreib("inhalt", inhalt)
            huelle_schreiben(meta, inhalt)
        ablage.schreib("meta", meta)
    finally:
        sperre.unlink()


def bauen_im_hintergrund():
    subprocess.Popen([sys.executable, str(HIER / "geschenk.py"), "bauen"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# --- Befehle ---------------------------------------------------------------

def takt(ablage, starten=bauen_im_hintergrund):
    """Gibt die Meldung zum Geburtstag zurück, sonst None. Kostet keine Tokens."""
    if os.environ.get(IM_LAUF) or not ablage.gibt_es():
        return None
    meta = ablage.lies("meta")
    heute, freigabe = date.today(), date.fromisoformat(meta["freigabe"])
    if heute >= freigabe:
        if not meta["gemeldet"]:
            if not huelle_pfad(meta).exists():
                huelle_schreiben(meta, ablage.lies("inhalt"))
            meta["gemeldet"] = True
            ablage.schreib("meta", meta)
            gruss = "Alles Gute zum Geburtstag!" if heute == freigabe else "Alles Gute nachträglich!"
            return "%s Dein Geschenk ist offen: %s" % (gruss, huelle_pfad(meta))
        if heute == freigabe:
            return None
        neues_jahr(ablage, meta, heute)
    if not meta["fertig"] and datetime.now() >= datetime.fromisoformat(meta["naechster"]):
        # Vor dem Start weiterstellen, damit die nächste Sitzung nicht gleich noch einen Lauf startet.
        meta["naechster"] = (datetime.now() + timedelta(days=1)).isoformat()
        ablage.schreib("meta", meta)
        starten()
    return None


def neues_jahr(ablage, meta, heute):
    """Das alte Geschenk bleibt als HTML liegen, das nächste fängt bei null an."""
    inhalt = ablage.lies("inhalt")
    if titel(inhalt["dateien"]):
        inhalt["frueher"].append(titel(inhalt["dateien"]))
    inhalt["dateien"] = {}
    monat, tag = meta["geburtstag"]
    meta.update(freigabe=naechster_geburtstag(heute, monat, tag).isoformat(), leckeier=None, vorher=None,
                gemeldet=False, fertig=False, naechster=datetime.now().isoformat(),
                huellenschluessel=secrets.token_hex(32))
    ablage.schreib("inhalt", inhalt)
    ablage.schreib("meta", meta)
    huelle_schreiben(meta, inhalt)


def einrichten(ablage, geburtstag, ziel, modell, budget, projekte=True, starten=bauen_im_hintergrund):
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        raise Fehler("Diese Sitzung läuft in der Cloud, der Rechner dahinter wird weggeworfen. "
                     "Bitte auf dem eigenen Rechner einrichten.")
    monat, tag = geburtstag_lesen(geburtstag)
    if ablage.gibt_es():
        meta = ablage.lies("meta")
        if meta["geburtstag"] != [monat, tag]:
            raise Fehler("Der Geburtstag steht schon fest und lässt sich nicht mehr ändern.")
        return "Hook wieder eingetragen." if hook_eintragen() else "Ist schon eingerichtet."

    heute = date.today()
    freigabe, verpasst = freigabe_festlegen(heute, monat, tag)
    meta = {"geburtstag": [monat, tag], "freigabe": freigabe.isoformat(),
            "leckeier": verpasst and verpasst.isoformat(),
            "vorher": verpasst and (verpasst - heute).days,
            "ziel": str(Path(ziel).expanduser().resolve()), "modell": modell, "budget": budget,
            "projekte": projekte,
            "naechster": (datetime.now() + timedelta(days=1)).isoformat(), "laeufe": [],
            "gemeldet": False, "fertig": False, "huellenschluessel": secrets.token_hex(32)}
    if huelle_pfad(meta).exists():
        raise Fehler("%s gibt es schon. Bitte erst umbenennen oder verschieben." % huelle_pfad(meta))
    hook_eintragen()                       # zuerst, weil nur das an fremdem JSON scheitern kann
    ablage.anlegen()
    inhalt = {"dateien": {}, "frueher": []}
    ablage.schreib("inhalt", inhalt)
    ablage.schreib("meta", meta)
    huelle_schreiben(meta, inhalt)
    starten()
    kopf = "Leckeier, erst nächstes Jahr. " if verpasst else ""
    return "%sFreigabe am %s.\nCountdown: %s" % (kopf, freigabe.strftime("%d.%m.%Y"), huelle_pfad(meta))


def status(ablage):
    if not ablage.gibt_es():
        return "Nicht eingerichtet."
    meta = ablage.lies("meta")
    tage = (date.fromisoformat(meta["freigabe"]) - date.today()).days
    gut = [l for l in meta["laeufe"] if l["ok"]]
    hook = any(_ist_unser_hook(h) for g in _settings_lesen().get("hooks", {}).get("SessionStart", [])
               for h in g.get("hooks", []))
    if tage <= 0:
        naechster = "erst nach dem Auspacken"
    elif not hook:
        naechster = "keiner, der Hook ist ausgetragen"
    elif meta["fertig"]:
        naechster = "keiner, das Geschenk ist fertig"
    else:
        naechster = "frühestens " + datetime.fromisoformat(meta["naechster"]).strftime("%d.%m.%Y %H:%M")
    zeilen = ["Noch %d Tage." % tage if tage > 0 else "Das Geschenk ist offen.",
              "Countdown: %s" % huelle_pfad(meta),
              "Läufe: %d gelungen, %d verworfen, zusammen %.2f Dollar (geschätzt von Claude Code)"
              % (len(gut), len(meta["laeufe"]) - len(gut), sum(l["kosten"] for l in meta["laeufe"])),
              "Nächster Lauf: " + naechster]
    if ablage.pfad("sperre").exists():
        zeilen.append("Gerade wird gebaut.")
    if meta["laeufe"] and not meta["laeufe"][-1]["ok"]:
        zeilen.append("Letzter Lauf verworfen (%s): %s" % (meta["laeufe"][-1]["wann"], meta["laeufe"][-1]["grund"]))
    return "\n".join(zeilen)


def aufhoeren(ablage):
    kopf = "Hook ausgetragen, es wird nicht mehr gebaut." if hook_austragen() else "Es war kein Hook eingetragen."
    return "%s\nDas Geschenk bleibt liegen: %s" % (kopf, ablage.ordner)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="befehl", required=True)
    e = sub.add_parser("einrichten")
    e.add_argument("geburtstag", help="Tag und Monat, zum Beispiel 14.05")
    e.add_argument("--ziel", default="~", help="Ordner für die HTML-Datei (Vorgabe: Home-Ordner)")
    e.add_argument("--modell", default="sonnet")
    e.add_argument("--budget", type=float, default=2.0, help="Dollar je Lauf, Vorgabe 2")
    e.add_argument("--ohne-projekte", action="store_true",
                   help="Repo-Namen und Commit-Titel nicht in den Auftrag schreiben")
    for name in ("status", "aufhoeren", "takt", "bauen"):
        sub.add_parser(name)
    a = p.parse_args(argv)
    ablage = Ablage()
    if a.befehl == "takt":
        # Ein kaputtes Geschenk darf keine Sitzung stören. `status` zeigt den Fehler.
        try:
            meldung = takt(ablage)
        except Exception:
            return 0
        if meldung:
            print(json.dumps({"systemMessage": meldung}, ensure_ascii=False))
        return 0
    try:
        if a.befehl == "bauen":
            bauen(ablage)
        elif a.befehl == "einrichten":
            print(einrichten(ablage, a.geburtstag, a.ziel, a.modell, a.budget, not a.ohne_projekte))
        else:
            print({"status": status, "aufhoeren": aufhoeren}[a.befehl](ablage))
    except Fehler as fehler:
        print("FEHLER: %s" % fehler, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
