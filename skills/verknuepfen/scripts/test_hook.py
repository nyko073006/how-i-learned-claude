"""Tests fuer den Hook ~/.claude/hooks/auto-link-entities.py (Subprozess, Wegwerf-Vault).

    python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts
"""
import atexit
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Der Hook ist Code unter Test (nur gelesen); sein Pfad zaehlt ab dem Home des angemeldeten Nutzers,
# nicht ab HOME: andere Testdateien biegen HOME beim Sammeln schon um.
try:
    import pwd
    _NUTZER_HOME = pwd.getpwuid(os.getuid()).pw_dir
except (ImportError, KeyError):  # pragma: no cover
    _NUTZER_HOME = os.path.expanduser("~")
HOOK = os.path.join(_NUTZER_HOME, ".claude", "hooks", "auto-link-entities.py")

# Vorspann VOR dem Import: HOME und Einstellungsdatei zeigen in einen Wegwerf-Ordner, damit weder
# ein Test noch eine Mutation die echte Konfiguration oder den echten Vault liest oder beschreibt.
# Subprozesse erben os.environ und damit diese Werte.
_VORSPANN_HOME = tempfile.mkdtemp(prefix="hook-test-home-")
atexit.register(shutil.rmtree, _VORSPANN_HOME, True)
os.environ["HOME"] = _VORSPANN_HOME
os.environ["CLAUDE_SKILLS_EINSTELLUNGEN"] = os.path.join(_VORSPANN_HOME, "fehlt.json")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verknuepfen as vk  # noqa: E402

SKILL = os.path.dirname(os.path.abspath(__file__))
ENT = "04 Ressourcen/Entitäten"
KAPPA = ENT + "/Kappa.md"
RHO = ENT + "/Rho GmbH.md"
NOTIZ = "03 Bereiche/Notizen/Test.md"
FM = "---\ntags: [test]\n---\n"


def ent(typ, aliases="[]"):
    return f"---\ntags: [entitaet]\ntype: {typ}\naliases: {aliases}\n---\n# Notiz\n"


BASIS = {KAPPA: ent("werkzeug", '["Kappa Tool"]'), RHO: ent("firma", "[Rho]")}


# Der Hook wird nicht mit dem Skill ausgeliefert; ohne ihn entfallen seine Tests statt rot zu werden.
@unittest.skipUnless(os.path.exists(HOOK), "Hook ~/.claude/hooks/auto-link-entities.py nicht installiert (nicht mitgeliefert)")
class HookBasis(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="hook-test-")
        self.addCleanup(shutil.rmtree, self.d)
        self.vault = os.path.join(self.d, "vault")
        self.sperre = os.path.join(self.d, "sperre.json")
        self.log = os.path.join(self.d, "hook.log")
        self.einst = os.path.join(self.d, "einstellungen.json")
        with open(self.einst, "w", encoding="utf-8") as fh:
            json.dump({"vault": self.vault}, fh)
        self.write(BASIS)

    def write(self, files):
        for rel, content in files.items():
            p = os.path.join(self.vault, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(content)

    def read(self, rel):
        with open(os.path.join(self.vault, rel), "rb") as fh:
            return fh.read().decode("utf-8")

    def run_hook(self, payload, raw=None):
        # ASSUMPTION: VERKNUEPFEN_TEST wird im Hook-Lauf nicht gesetzt, weil write_locked auch den
        # per Einstellungsdatei gesetzten Temp-Vault sperrt (bestehender Test); der Temp-Vault ist
        # hier ausdruecklich gesetzt und liegt nie unter dem echten Vault.
        env = {k: v for k, v in os.environ.items() if k != "VERKNUEPFEN_TEST"}
        env.update(CLAUDE_SKILLS_EINSTELLUNGEN=self.einst, AUTO_LINK_SPERRE=self.sperre,
                   AUTO_LINK_LOG=self.log, VERKNUEPFEN_DIR=SKILL)
        data = raw if raw is not None else json.dumps(payload)
        r = subprocess.run([sys.executable, "-I", HOOK], input=data, text=True, env=env,
                           capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertEqual(r.stderr, "")
        return r

    def lauf(self, rel=NOTIZ):
        return self.run_hook({"tool_input": {"file_path": os.path.join(self.vault, rel)}})

    def state(self):
        with open(self.sperre, encoding="utf-8") as fh:
            return json.load(fh)


class Hook(HookBasis):
    def test_alias_wird_verlinkt(self):
        self.write({NOTIZ: FM + "Wir setzen das Kappa Tool ein.\n"})
        self.lauf()
        self.assertEqual(self.read(NOTIZ), FM + "Wir setzen das [[Kappa|Kappa Tool]] ein.\n")
        self.assertEqual(self.state()["notes"][NOTIZ]["gesetzt"], [KAPPA])

    def test_ausweich_tool_response(self):
        self.write({NOTIZ: FM + "Kappa hier.\n"})
        self.run_hook({"tool_response": {"filePath": os.path.join(self.vault, NOTIZ)}})
        self.assertIn("[[Kappa]]", self.read(NOTIZ))

    def test_eingerueckter_codeblock_bleibt(self):
        body = FM + "Beispiel:\n\n    kappa --version\n"
        self.write({NOTIZ: body})
        self.lauf()
        self.assertEqual(self.read(NOTIZ), body)

    def test_allgemeines_wort_bleibt(self):
        body = FM + "Ein Werkzeug, eine Firma, ein Projekt und eine Person.\n"
        self.write({NOTIZ: body})
        self.lauf()
        self.assertEqual(self.read(NOTIZ), body)

    def test_entfernter_link_wird_gesperrt(self):
        self.write({NOTIZ: FM + "Kappa und Rho GmbH.\n"})
        self.lauf()
        self.assertEqual(self.read(NOTIZ), FM + "[[Kappa]] und [[Rho GmbH]].\n")
        self.write({NOTIZ: FM + "Kappa und [[Rho GmbH]].\n"})
        self.lauf()
        self.assertEqual(self.read(NOTIZ), FM + "Kappa und [[Rho GmbH]].\n")
        e = self.state()["notes"][NOTIZ]
        self.assertEqual(e["gesperrt"], [KAPPA])
        self.assertEqual(e["gesetzt"], [RHO])

    def test_erstkontakt_von_hand_gesetzter_link_kommt_nicht_zurueck(self):
        self.write({NOTIZ: FM + "Kappa und [[Rho GmbH]].\n"})
        self.lauf()  # Erstkontakt: Rho ist schon verlinkt, gilt als gesetzt
        e = self.state()["notes"][NOTIZ]
        self.assertEqual(sorted(e["gesetzt"]), sorted([KAPPA, RHO]))
        self.write({NOTIZ: FM + "Kappa und Rho GmbH.\n"})
        self.lauf()
        self.assertEqual(self.read(NOTIZ), FM + "Kappa und Rho GmbH.\n")
        self.assertEqual(sorted(self.state()["notes"][NOTIZ]["gesperrt"]), sorted([KAPPA, RHO]))

    def test_nie_verlinkte_entitaet_weder_gesetzt_noch_gesperrt(self):
        self.write({NOTIZ: FM + "Nur ein Satz ohne Namen.\n"})
        self.lauf()
        self.write({NOTIZ: FM + "Nur ein Satz, [[Rho GmbH]] steht drin.\n"})
        self.lauf()
        self.write({NOTIZ: FM + "Nur ein Satz ohne Namen.\n"})
        self.lauf()
        e = self.state()["notes"][NOTIZ]
        self.assertNotIn(KAPPA, e["gesetzt"] + e["gesperrt"])

    def test_spaeter_von_hand_gesetzter_link_kommt_nicht_zurueck(self):
        self.write({NOTIZ: FM + "Nur ein Satz ohne Namen.\n"})
        self.lauf()  # Lauf 1: kein Fund
        self.write({NOTIZ: FM + "Hier [[Kappa]] von Hand.\n"})
        self.lauf()  # Lauf 2
        self.assertEqual(self.state()["notes"][NOTIZ]["gesetzt"], [KAPPA])
        self.write({NOTIZ: FM + "Hier Kappa von Hand.\n"})
        self.lauf()  # Lauf 3
        self.assertEqual(self.read(NOTIZ), FM + "Hier Kappa von Hand.\n")
        self.assertEqual(self.state()["notes"][NOTIZ]["gesperrt"], [KAPPA])

    def test_gesperrte_entitaet_wird_nicht_gesetzt(self):
        self.write({NOTIZ: FM + "Kappa hier.\n"})
        self.lauf()
        self.write({NOTIZ: FM + "Kappa hier.\n"})
        self.lauf()  # gesperrt
        self.write({NOTIZ: FM + "[[Kappa]] hier.\n"})
        self.lauf()
        e = self.state()["notes"][NOTIZ]
        self.assertEqual((e["gesetzt"], e["gesperrt"]), ([], [KAPPA]))

    def test_nicht_entitaet_weder_gesetzt_noch_gesperrt(self):
        self.write({"03 Bereiche/Notizen/Andere Notiz.md": FM + "Inhalt.\n",
                    NOTIZ: FM + "[[Andere Notiz]] und [[Kappa]].\n"})
        self.lauf()
        self.write({NOTIZ: FM + "Andere Notiz und [[Kappa]].\n"})
        self.lauf()
        e = self.state()["notes"][NOTIZ]
        self.assertEqual((e["gesetzt"], e["gesperrt"]), ([KAPPA], []))
        with open(self.log, "a+", encoding="utf-8") as fh:
            fh.seek(0)
            self.assertNotIn("gesperrt", fh.read())

    def test_kein_leerer_eintrag(self):
        self.write({NOTIZ: FM + "Nur ein Satz ohne Namen.\n"})
        self.lauf()
        self.assertFalse(os.path.exists(self.sperre))

    def test_zustandsordner_schreibgeschuetzt(self):
        lock = os.path.join(self.d, "zu")
        os.makedirs(lock)
        self.sperre = os.path.join(lock, "sperre.json")
        self.write({NOTIZ: FM + "Kappa hier.\n"})
        os.chmod(lock, 0o555)
        try:
            self.lauf()
        finally:
            os.chmod(lock, 0o755)
        self.assertEqual(self.read(NOTIZ), FM + "Kappa hier.\n")  # Notiz nicht geschrieben
        self.assertFalse(os.path.exists(self.sperre))
        with open(self.log, encoding="utf-8") as fh:
            self.assertIn("Zustandsdatei", fh.read())
        self.lauf()  # jetzt schreibbar
        self.assertEqual(self.read(NOTIZ), FM + "[[Kappa]] hier.\n")
        self.write({NOTIZ: FM + "Kappa hier.\n"})
        self.lauf()
        self.assertEqual(self.read(NOTIZ), FM + "Kappa hier.\n")

    def test_schreibfehler_stellt_zustand_wieder_her(self):
        p = os.path.join(self.vault, NOTIZ)
        self.write({ENT + "/Tau.md": ent("werkzeug"), NOTIZ: FM + "Kappa hier.\n"})
        self.lauf()  # Erstkontakt, Kappa gesetzt
        vorher = self.state()
        # Kappa von Hand entfernt, dazu neue Erwaehnung Tau; Schreiben scheitert
        self.write({NOTIZ: FM + "Kappa und Tau.\n"})
        os.chmod(p, 0o444)
        self.addCleanup(os.chmod, p, 0o644)
        self.lauf()
        self.assertEqual(self.read(NOTIZ), FM + "Kappa und Tau.\n")
        self.assertEqual(self.state(), vorher)  # weder Sperre noch Tau gespeichert

    def test_zweiter_lauf_byte_gleich(self):
        self.write({NOTIZ: FM + "Kappa und Rho.\n"})
        self.lauf()
        erst = self.read(NOTIZ).encode()
        self.lauf()
        self.assertEqual(self.read(NOTIZ).encode(), erst)

    def test_kein_eingriff_ausserhalb(self):
        out = os.path.join(self.d, "aussen.md")
        txt = os.path.join(self.vault, "03 Bereiche", "n.txt")
        arch = "06 Archiv/alt.md"
        body = FM + "Kappa.\n"
        self.write({"03 Bereiche/n.txt": body, arch: body})
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(body)
        for p in (out, txt, os.path.join(self.vault, arch)):
            self.run_hook({"tool_input": {"file_path": p}})
            with open(p, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), body)
        self.assertFalse(os.path.exists(self.sperre))

    def test_kaputter_payload(self):
        self.write({NOTIZ: FM + "Kappa.\n"})
        for raw in ("", "{kaputt", "[]", "null", '{"tool_input": 5}', '{"tool_input": {"file_path": 7}}'):
            self.run_hook(None, raw=raw)
        self.assertEqual(self.read(NOTIZ), FM + "Kappa.\n")

    def test_kaputte_sperrliste(self):
        self.write({NOTIZ: FM + "Kappa.\n"})
        with open(self.sperre, "w", encoding="utf-8") as fh:
            fh.write("{kaputt")
        self.lauf()
        self.assertEqual(self.read(NOTIZ), FM + "[[Kappa]].\n")
        self.assertEqual(self.state()["notes"][NOTIZ]["gesetzt"], [KAPPA])

    def test_fehlender_skill(self):
        env = {k: v for k, v in os.environ.items()}
        env.update(CLAUDE_SKILLS_EINSTELLUNGEN=self.einst, AUTO_LINK_SPERRE=self.sperre, AUTO_LINK_LOG=self.log,
                   VERKNUEPFEN_DIR=os.path.join(self.d, "gibtsnicht"))
        r = subprocess.run([sys.executable, "-I", HOOK], input=json.dumps(
            {"tool_input": {"file_path": os.path.join(self.vault, NOTIZ)}}), text=True, env=env,
            capture_output=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        with open(self.log, encoding="utf-8") as fh:
            self.assertEqual(len(fh.read().splitlines()), 1)

    def test_ohne_vault_einstellung_nur_logzeile(self):
        self.write({NOTIZ: FM + "Kappa.\n"})
        with open(self.einst, "w", encoding="utf-8") as fh:
            fh.write("{}")
        self.lauf()
        self.assertEqual(self.read(NOTIZ), FM + "Kappa.\n")
        with open(self.log, encoding="utf-8") as fh:
            zeilen = fh.read().splitlines()
        self.assertEqual(len(zeilen), 1)
        self.assertIn("Vault-Pfad fehlt", zeilen[0])

    def test_interner_fehler_exit_null(self):
        fake = os.path.join(self.d, "fakeskill")
        os.makedirs(fake)
        with open(os.path.join(fake, "verknuepfen.py"), "w", encoding="utf-8") as fh:
            fh.write("class vl:\n    vault_vorgabe = staticmethod(lambda: %r)\n    nfc = staticmethod(lambda s: s)\n"
                     % self.vault +
                     "def is_source(rel):\n    return True\n"
                     "def link_einzeln(*a, **k):\n    raise RuntimeError('kaputt')\n"
                     "def link_log(*a, **k):\n    raise AssertionError('nie erreicht')\n")
        self.write({NOTIZ: FM + "Kappa.\n"})
        env = dict(os.environ, CLAUDE_SKILLS_EINSTELLUNGEN=self.einst, AUTO_LINK_SPERRE=self.sperre,
                   AUTO_LINK_LOG=self.log, VERKNUEPFEN_DIR=fake)
        r = subprocess.run([sys.executable, "-I", HOOK], input=json.dumps(
            {"tool_input": {"file_path": os.path.join(self.vault, NOTIZ)}}), text=True, env=env,
            capture_output=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        with open(self.log, encoding="utf-8") as fh:
            self.assertIn("RuntimeError", fh.read())
        self.assertEqual(self.read(NOTIZ), FM + "Kappa.\n")

    def test_logzeile_bei_aenderung(self):
        self.write({NOTIZ: FM + "Kappa.\n"})
        self.lauf()
        with open(self.log, encoding="utf-8") as fh:
            zeilen = fh.read().splitlines()
        self.assertEqual(len(zeilen), 1)
        self.assertIn(NOTIZ, zeilen[0])
        self.lauf()  # keine Aenderung: keine weitere Zeile
        with open(self.log, encoding="utf-8") as fh:
            self.assertEqual(len(fh.read().splitlines()), 1)

    def test_schreibfehler_ins_log_nicht_nach_stderr(self):
        p = os.path.join(self.vault, NOTIZ)
        self.write({NOTIZ: FM + "Kappa.\n"})
        os.chmod(p, 0o444)
        self.addCleanup(os.chmod, p, 0o644)
        self.lauf()
        self.assertEqual(self.read(NOTIZ), FM + "Kappa.\n")
        self.assertFalse(os.path.exists(self.sperre))  # nicht geschrieben: Zustand unveraendert
        with open(self.log, encoding="utf-8") as fh:
            self.assertIn("nicht geschrieben", fh.read())


class Parallel(HookBasis):
    """Aus den Gegentests des Abschlussreviews: Mehrere Hook-Laeufe gleichzeitig auf verschiedenen
    Notizen, jeder Eintrag muss im Zustand stehen (Fix-Welle 1)."""

    def parallel(self, rels):
        groesse = "Fuelltext ohne Namen. " * 20000   # ~440 KB, verlaengert das Fenster wie grosse Vault-Notizen
        self.write({r: FM + groesse + "\nKappa am Ende.\n" for r in rels})
        env = {k: v for k, v in os.environ.items() if k != "VERKNUEPFEN_TEST"}
        env.update(CLAUDE_SKILLS_EINSTELLUNGEN=self.einst, AUTO_LINK_SPERRE=self.sperre,
                   AUTO_LINK_LOG=self.log, VERKNUEPFEN_DIR=SKILL)
        procs = [subprocess.Popen([sys.executable, "-I", "-B", HOOK], stdin=subprocess.PIPE, text=True,
                                  env=env) for _ in rels]
        for p, r in zip(procs, rels):
            p.stdin.write(json.dumps({"tool_input": {"file_path": os.path.join(self.vault, r)}}))
            p.stdin.close()
        for p in procs:
            self.assertEqual(p.wait(timeout=120), 0)

    def test_parallele_laeufe_verlieren_keinen_eintrag(self):
        rels = ["03 Bereiche/Notizen/P%02d.md" % i for i in range(12)]
        self.parallel(rels)
        verlinkt = [r for r in rels if "[[Kappa]]" in self.read(r)]
        im_zustand = [r for r in rels if KAPPA in self.state()["notes"].get(r, {}).get("gesetzt", [])]
        self.assertEqual(len(verlinkt), 12)
        self.assertEqual(sorted(im_zustand), sorted(verlinkt))

    def test_entfernter_link_kommt_nach_parallellauf_nicht_zurueck(self):
        rels = ["03 Bereiche/Notizen/Q%02d.md" % i for i in range(12)]
        self.parallel(rels)
        rueck = 0
        for r in rels:                        # Nutzer entfernt den Link in Obsidian (kein Hook) ...
            self.write({r: self.read(r).replace("[[Kappa]]", "Kappa")})
            self.lauf(r)                      # ... naechster Claude-Edit loest den Hook aus
            rueck += "[[Kappa]]" in self.read(r)
        self.assertEqual(rueck, 0)


class FenceDivergenz(HookBasis):
    """Aus den Gegentests des Abschlussreviews: mask() schliesst den Block an der Fence in Spalte 0,
    strip_code (note_links) oeffnet dort einen. Ein Link dort gilt beim naechsten Lauf als entfernt."""

    TEXT = FM + "- Liste\n    ```python\n    x = 1\n```\nText mit Kappa danach.\n"

    def test_nie_entfernter_link_wird_nicht_gesperrt(self):
        self.write({NOTIZ: self.TEXT})
        self.lauf()
        nach1 = self.read(NOTIZ)
        # Angepasst (Fix-Welle 3): Der Gegentest verlangte hier "[[Kappa]]" in nach1; die vorgegebene
        # Loesung verwirft Links, die note_links nicht sieht, also bleibt die Notiz unveraendert.
        self.assertEqual(nach1, self.TEXT)
        self.lauf()                                # Lauf 2, niemand hat etwas entfernt
        self.assertEqual(self.read(NOTIZ), nach1)
        st = self.state() if os.path.exists(self.sperre) else {"notes": {}}
        self.assertNotIn(KAPPA, st["notes"].get(NOTIZ, {}).get("gesperrt", []))


class HookZeilenenden(HookBasis):
    def test_crlf_notiz_wird_geschrieben(self):
        p = os.path.join(self.vault, NOTIZ)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(b"---\r\ntags: [test]\r\n---\r\nKappa hier.\r\n")
        self.lauf()
        with open(p, "rb") as fh:
            self.assertEqual(fh.read(), b"---\r\ntags: [test]\r\n---\r\n[[Kappa]] hier.\r\n")
        self.lauf()   # zweiter Lauf: nichts zu tun, keine Meldung
        with open(p, "rb") as fh:
            self.assertEqual(fh.read(), b"---\r\ntags: [test]\r\n---\r\n[[Kappa]] hier.\r\n")
        with open(self.log, encoding="utf-8") as fh:
            log = fh.read()
        self.assertNotIn("Fehler", log)
        self.assertEqual(self.state()["notes"][NOTIZ], {"gesetzt": [KAPPA], "gesperrt": []})


class SperreCli(unittest.TestCase):
    """CLI link nutzt die Sperrliste (Gegentests aus dem Review, I1)."""

    def setUp(self):
        self.old = {k: os.environ.get(k) for k in ("VERKNUEPFEN_TEST", "AUTO_LINK_SPERRE")}
        self.d = tempfile.mkdtemp(prefix="cli-test-")
        self.addCleanup(shutil.rmtree, self.d)
        self.v = os.path.join(self.d, "vault")
        self.s = os.path.join(self.d, "sperre.json")
        os.environ["VERKNUEPFEN_TEST"] = "1"
        os.environ["AUTO_LINK_SPERRE"] = self.s
        self.addCleanup(self.restore)
        self.w(KAPPA, ent("werkzeug"))

    def restore(self):
        for k, x in self.old.items():
            if x is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = x

    def w(self, rel, t):
        p = os.path.join(self.v, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(t)

    def r(self, rel):
        with open(os.path.join(self.v, rel), encoding="utf-8") as fh:
            return fh.read()

    def link(self, *extra):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            vk.main(["link", "--vault", self.v, *extra, os.path.join(self.v, NOTIZ)])

    def test_cli_entfernter_link_bleibt_weg(self):
        self.w(NOTIZ, FM + "Kappa hier.\n")
        self.link()
        self.assertEqual(self.r(NOTIZ), FM + "[[Kappa]] hier.\n")
        self.w(NOTIZ, FM + "Kappa hier.\n")
        self.link()
        self.assertEqual(self.r(NOTIZ), FM + "Kappa hier.\n")
        with open(self.s, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["notes"][NOTIZ]["gesperrt"], [KAPPA])

    def test_cli_dry_run_schreibt_keinen_zustand(self):
        self.w(NOTIZ, FM + "Kappa hier.\n")
        st = {"version": 1, "notes": {NOTIZ: {"gesetzt": [KAPPA], "gesperrt": []}}}
        with open(self.s, "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        self.link("--dry-run")
        with open(self.s, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), st)

    def test_dry_run_legt_keinen_erstkontakt_an(self):
        self.w(NOTIZ, FM + "Kappa und [[Rho GmbH]].\n")
        self.w(RHO, ent("firma"))
        self.link("--dry-run")
        self.assertFalse(os.path.exists(self.s))

    # --- Task 4: gesperrter Einzel-Einstieg link_einzeln ---
    def still(self):
        return contextlib.redirect_stderr(io.StringIO())

    @contextlib.contextmanager
    def fremd_gehalten(self):
        import fcntl
        fh = open(self.s + ".lock", "a")
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fh.close()

    def test_vault_wird_erst_unter_sperre_geladen(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        folge = []
        lock, laden = vk._sperre_lock, vk.load_vault

        def sperren(*a, **kw):
            folge.append("sperren")
            return lock(*a, **kw)

        def lesen(*a, **kw):
            folge.append("lesen")
            return laden(*a, **kw)

        with mock.patch.object(vk, "_sperre_lock", sperren), mock.patch.object(vk, "load_vault", lesen):
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(folge[:2], ["sperren", "lesen"])
        self.assertEqual(erg.status, "geschrieben")
        self.assertEqual(self.r(NOTIZ), FM + "[[Kappa]].\n")

    def test_cli_laedt_vault_erst_unter_sperre(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        folge = []
        lock, laden = vk._sperre_lock, vk.load_vault

        def sperren(*a, **kw):
            folge.append("sperren")
            return lock(*a, **kw)

        def lesen(*a, **kw):
            folge.append("lesen")
            return laden(*a, **kw)

        with mock.patch.object(vk, "_sperre_lock", sperren), mock.patch.object(vk, "load_vault", lesen):
            self.link()
        self.assertEqual(folge, ["sperren", "lesen"])
        self.assertEqual(self.r(NOTIZ), FM + "[[Kappa]].\n")

    def test_link_and_record_laedt_schreibend_unter_sperre_neu(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        v = vk.load_vault(self.v)  # vorab geladen: nur Erwartung
        folge = []
        lock, laden = vk._sperre_lock, vk.load_vault

        def sperren(*a, **kw):
            folge.append("sperren")
            return lock(*a, **kw)

        def lesen(*a, **kw):
            folge.append("lesen")
            return laden(*a, **kw)
        with mock.patch.object(vk, "_sperre_lock", sperren), mock.patch.object(vk, "load_vault", lesen):
            ok, ch, fehler = vk.link_and_record(v, NOTIZ, {}, self.s, False)
        self.assertEqual(folge, ["sperren", "lesen"])
        self.assertEqual((ok, [c["entity"] for c in ch], fehler), (True, [KAPPA], None))
        self.assertEqual(self.r(NOTIZ), FM + "[[Kappa]].\n")

    def test_cli_mehrere_notizen_ein_gesperrter_lauf(self):
        zwei = "03 Bereiche/Notizen/Zwei.md"
        self.w(NOTIZ, FM + "Kappa.\n")
        self.w(zwei, FM + "Auch Kappa.\n")
        lock = vk._sperre_lock
        with mock.patch.object(vk, "_sperre_lock", side_effect=lock) as sperren, \
                mock.patch.object(vk, "load_vault", wraps=vk.load_vault) as laden, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(vk.main(["link", "--vault", self.v, NOTIZ, zwei]), 0)
        self.assertEqual((sperren.call_count, laden.call_count), (1, 1))
        self.assertEqual(self.r(NOTIZ), FM + "[[Kappa]].\n")
        self.assertEqual(self.r(zwei), FM + "Auch [[Kappa]].\n")
        n = vk.sperre_load(self.s)["notes"]
        self.assertEqual((n[NOTIZ]["gesetzt"], n[zwei]["gesetzt"]), ([KAPPA], [KAPPA]))

    def test_cli_belegte_sperre_laedt_keinen_vault(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.1"}), self.fremd_gehalten(), \
                mock.patch.object(vk, "load_vault") as laden, contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            code = vk.main(["link", "--vault", self.v, NOTIZ])
        laden.assert_not_called()
        self.assertEqual(code, 1)
        self.assertIn("Sperre belegt", err.getvalue())
        self.assertEqual(self.r(NOTIZ), FM + "Kappa.\n")

    def test_veraltete_notiz_ohne_neuen_link_speichert_nichts(self):
        self.w(NOTIZ, FM + "[[Kappa]].\n")
        vk.sperre_save({"version": 1, "notes": {NOTIZ: {"gesetzt": [KAPPA], "gesperrt": []}}}, self.s)
        vorher = Path(self.s).read_bytes()
        self.w(NOTIZ, FM + "Kappa.\n")  # gelesener Text: Link geloescht
        laden = vk.load_vault

        def lesen(*a, **kw):
            v = laden(*a, **kw)
            self.w(NOTIZ, FM + "[[Kappa]].\n")  # vor der Zustandsfreigabe wieder da
            return v
        with mock.patch.object(vk, "load_vault", lesen), \
                mock.patch.object(vk, "sperre_save", wraps=vk.sperre_save) as save, \
                mock.patch.object(vk, "write_note", wraps=vk.write_note) as schreiben, self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(erg.status, "verworfen")
        save.assert_not_called()
        schreiben.assert_not_called()
        self.assertEqual(Path(self.s).read_bytes(), vorher)
        self.assertEqual(self.r(NOTIZ), FM + "[[Kappa]].\n")
        self.assertFalse(erg.gesperrt)

    def test_entfernter_link_ohne_aenderung_wird_gesperrt(self):
        """Gegenrichtung: bleibt die Notiz aktuell, wird die Entfernung gespeichert und gemeldet."""
        self.w(NOTIZ, FM + "Kappa.\n")
        vk.sperre_save({"version": 1, "notes": {NOTIZ: {"gesetzt": [KAPPA], "gesperrt": []}}}, self.s)
        erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual((erg.status, erg.changes, erg.fehler, erg.hash, erg.gesperrt),
                         ("unverändert", [], None, None, True))
        self.assertEqual(vk.sperre_load(self.s)["notes"][NOTIZ], {"gesetzt": [], "gesperrt": [KAPPA]})
        self.assertEqual(self.r(NOTIZ), FM + "Kappa.\n")
        erg = vk.link_einzeln(self.v, NOTIZ, self.s)  # zweiter Lauf: nichts Neues
        self.assertEqual((erg.status, erg.gesperrt), ("unverändert", False))

    def test_konkurrenz_beim_schreiben_speichert_keine_sperre(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        vk.sperre_save({"version": 1, "notes": {"x.md": {"gesetzt": ["a.md"], "gesperrt": []}}}, self.s)
        vorher = Path(self.s).read_bytes()
        fremd = FM + "Kappa mit vollstaendigem fremdem Schluss.\n"
        tauschen = vk._tauschen
        aufrufe = []

        def konkurrenz(temp, ziel):
            if not aufrufe:
                Path(ziel).write_text(fremd, encoding="utf-8")
            aufrufe.append((temp, ziel))
            return tauschen(temp, ziel)
        with mock.patch.object(vk, "_tauschen", konkurrenz), \
                mock.patch.object(vk, "sperre_save", wraps=vk.sperre_save) as save, self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertTrue(aufrufe)
        self.assertEqual(erg.status, "verworfen")
        self.assertTrue(erg.fehler.startswith(vk.GRUND_KONFLIKT), erg.fehler)
        self.assertEqual(self.r(NOTIZ), fremd)
        self.assertEqual(Path(self.s).read_bytes(), vorher)
        save.assert_not_called()
        self.assertEqual(sorted(os.listdir(self.d)), ["sperre.json", "sperre.json.lock", "vault"])

    def test_erwarteter_stand_abweichend_verwirft_vor_berechnung(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        p = os.path.join(self.v, NOTIZ)
        alt = vk.lesestand(p)
        os.utime(p, ns=(alt.mtime_ns, alt.mtime_ns + 2_000_000_000))  # nur mtime anders
        with mock.patch.object(vk, "link_note", wraps=vk.link_note) as ln, self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s, erwartet=alt)
        ln.assert_not_called()
        self.assertEqual((erg.status, erg.fehler), ("verworfen", vk.GRUND_KONFLIKT))
        self.assertEqual(self.r(NOTIZ), FM + "Kappa.\n")
        self.assertFalse(os.path.exists(self.s))
        # Gegenrichtung: passender Stand wird geschrieben
        erg = vk.link_einzeln(self.v, NOTIZ, self.s, erwartet=vk.lesestand(p))
        self.assertEqual(erg.status, "geschrieben")

    def test_hash_der_geschriebenen_bytes_mit_crlf(self):
        p = os.path.join(self.v, NOTIZ)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(b"---\r\ntags: [test]\r\n---\r\nKappa.\r\n")
        erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        with open(p, "rb") as fh:
            roh = fh.read()
        self.assertEqual(roh, b"---\r\ntags: [test]\r\n---\r\n[[Kappa]].\r\n")
        self.assertEqual(erg.status, "geschrieben")
        self.assertEqual(erg.hash, hashlib.sha256(roh).hexdigest())
        self.assertEqual([c["entity"] for c in erg.changes], [KAPPA])
        self.assertIsNone(erg.fehler)
        self.assertFalse(erg.gesperrt)

    def test_nur_geschrieben_traegt_hash(self):
        self.w(NOTIZ, FM + "Nichts zu verlinken.\n")
        erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual((erg.status, erg.hash), ("unverändert", None))
        self.assertFalse(os.path.exists(self.s))

    def test_fehlende_notiz(self):
        erg = vk.link_einzeln(self.v, "03 Bereiche/Notizen/Weg.md", self.s)
        self.assertEqual(erg.status, "fehlt")
        self.assertFalse(os.path.exists(self.s))

    def test_ausgeschlossene_notiz_ohne_sperre_und_laden(self):
        rel = "06 Archiv/alt.md"
        self.w(rel, FM + "Kappa.\n")
        with mock.patch.object(vk, "_sperre_lock") as sperren, mock.patch.object(vk, "load_vault") as laden:
            erg = vk.link_einzeln(self.v, rel, self.s)
        sperren.assert_not_called()
        laden.assert_not_called()
        self.assertEqual(erg.status, "unverändert")
        self.assertEqual(self.r(rel), FM + "Kappa.\n")

    def test_instabile_und_symlink_notiz_ohne_sperraenderung(self):
        self.w(NOTIZ, FM + "[[Kappa]] weg.\n")
        vk.sperre_save({"version": 1, "notes": {NOTIZ: {"gesetzt": [KAPPA], "gesperrt": []}}}, self.s)
        self.w(NOTIZ, FM + "Kappa weg.\n")  # entfernter Link, aber Stand instabil
        vorher = Path(self.s).read_bytes()
        echt = vk.lesestand

        def wackelt(path):
            if path.endswith("Test.md"):
                raise vk.StandInstabil("Datei aenderte sich beim Lesen")
            return echt(path)
        with mock.patch.object(vk, "lesestand", wackelt), self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(erg.status, "verworfen")
        self.assertEqual(Path(self.s).read_bytes(), vorher)
        # symbolischer Link: Fehler, keine Sperraenderung
        ziel = os.path.join(self.d, "ziel.md")
        with open(ziel, "w", encoding="utf-8") as fh:
            fh.write(FM + "Kappa weg.\n")
        os.unlink(os.path.join(self.v, NOTIZ))
        os.symlink(ziel, os.path.join(self.v, NOTIZ))
        with self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(erg.status, "fehler")
        self.assertEqual(Path(self.s).read_bytes(), vorher)

    def test_belegte_sperre_laedt_keinen_vault(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.1"}), self.fremd_gehalten(), \
                mock.patch.object(vk, "load_vault") as laden, self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(erg.status, "fehler")
        self.assertIn("Sperre belegt", erg.fehler)
        laden.assert_not_called()
        self.assertEqual(self.r(NOTIZ), FM + "Kappa.\n")

    def test_zustandsordner_nicht_beschreibbar_bricht_vor_dem_schreiben_ab(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        open(self.s + ".lock", "a").close()  # Lock-Datei existiert, Ordner danach schreibgeschuetzt
        os.chmod(self.d, 0o555)
        try:
            with mock.patch.object(vk, "write_note", wraps=vk.write_note) as schreiben, self.still():
                erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        finally:
            os.chmod(self.d, 0o755)
        schreiben.assert_not_called()
        self.assertEqual((erg.status, erg.fehler), ("fehler", "Zustandsdatei nicht schreibbar"))
        self.assertEqual(self.r(NOTIZ), FM + "Kappa.\n")
        self.assertFalse(os.path.exists(self.s))

    def test_veroeffentlichung_scheitert_notiz_zurueck(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        err = io.StringIO()
        with mock.patch.object(vk, "_sperre_veroeffentlichen", return_value=False), \
                contextlib.redirect_stderr(err):
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(erg.status, "fehler")
        self.assertIn("zurückgesetzt", erg.fehler)
        self.assertNotIn("nicht zurückgesetzt", erg.fehler)
        self.assertEqual(self.r(NOTIZ), FM + "Kappa.\n")
        self.assertFalse(os.path.exists(self.s))
        self.assertIn("zur", err.getvalue())
        self.assertEqual(sorted(os.listdir(self.d)), ["sperre.json.lock", "vault"])

    def test_veroeffentlichung_scheitert_fremde_fassung_bleibt(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        fremd = FM + "[[Kappa]]. Danach fremd ergaenzt.\n"

        def scheitert(tmp, pfad):
            self.w(NOTIZ, fremd)  # nach dem eigenen Schreiben fremd geaendert
            vk._discard(tmp)
            return False
        with mock.patch.object(vk, "_sperre_veroeffentlichen", scheitert), self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(erg.status, "fehler")
        self.assertIn("nicht zurückgesetzt", erg.fehler)
        self.assertEqual(self.r(NOTIZ), fremd)
        self.assertFalse(os.path.exists(self.s))

    # --- Fix-Runde 1 ---
    def unlesbare_sperre(self):
        """Sperrdatei mit gesperrtem Kappa fuer NOTIZ und fremdem Eintrag, danach unlesbar (chmod 000)."""
        vk.sperre_save({"version": 1, "notes": {
            NOTIZ: {"gesetzt": [], "gesperrt": [KAPPA]},
            "fremd.md": {"gesetzt": [RHO], "gesperrt": []},
        }}, self.s)
        os.chmod(self.s, 0o000)
        self.addCleanup(os.chmod, self.s, 0o644)

    def test_kaputte_sperre_nicht_strikt_ohne_kopie_und_warnung(self):
        pfad = Path(self.s)
        pfad.write_bytes(b"{")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(vk.sperre_load(pfad), {"version": 1, "notes": {}})
        self.assertEqual(list(pfad.parent.glob(pfad.name + ".kaputt-*")), [])
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(pfad.read_bytes(), b"{")

    def test_kaputte_sperre_strikt_sichert_bytes_und_warnt(self):
        pfad = Path(self.s)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), mock.patch.object(vk.time, "time_ns", return_value=123):
            for roh in (b'{"notes":', b'\xff'):
                pfad.write_bytes(roh)
                self.assertEqual(vk.sperre_load(pfad, strikt=True), {"version": 1, "notes": {}})
                self.assertEqual(pfad.read_bytes(), roh)
        kopien = list(pfad.parent.glob(pfad.name + ".kaputt-*"))
        self.assertEqual(len(kopien), 2)
        self.assertEqual({p.read_bytes() for p in kopien}, {b'{"notes":', b'\xff'})
        self.assertEqual(len(err.getvalue().splitlines()), 2)
        for p in kopien:
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            self.assertIn(str(p), err.getvalue())
        self.assertIn("Warnung", err.getvalue())

    def test_kaputte_sperre_nur_mit_juengster_kopie_vergleichen(self):
        pfad = Path(self.s)
        with self.still(), mock.patch.object(vk.time, "time_ns", return_value=123):
            for roh, anzahl in ((b"\xff", 1), (b"\xff", 1), (b"\xfe", 2),
                                (b"\xfe", 2), (b"\xff", 3)):
                pfad.write_bytes(roh)
                self.assertEqual(vk.sperre_load(pfad, strikt=True), {"version": 1, "notes": {}})
                self.assertEqual(len(list(pfad.parent.glob(pfad.name + ".kaputt-*"))), anzahl)

    def test_kaputte_sperre_juengste_nach_mtime_ohne_symlinks(self):
        pfad = Path(self.s)
        pfad.write_bytes(b"{")
        alt = Path(self.s + ".kaputt-900")
        neu = Path(self.s + ".kaputt-100")
        alt.write_bytes(b"}")
        neu.write_bytes(b"{")
        os.utime(alt, (1, 1))
        os.utime(neu, (2, 2))
        link = Path(self.s + ".kaputt-999")
        link.symlink_to(alt)
        with self.still():
            vk.sperre_load(self.s, strikt=True)
            self.assertEqual(set(pfad.parent.glob(pfad.name + ".kaputt-*")), {alt, neu, link})
            pfad.write_bytes(b"}")
            vk.sperre_load(self.s, strikt=True)
            self.assertEqual(len(list(pfad.parent.glob(pfad.name + ".kaputt-*"))), 4)

    def test_kaputte_sperre_ohne_kopie_bricht_ab(self):
        Path(self.s).write_bytes(b"{")
        with mock.patch.object(vk.os, "fsync", side_effect=OSError(5, "EIO")):
            with self.assertRaises(vk.SperreUnlesbar):
                vk.sperre_load(self.s, strikt=True)
        self.assertEqual(Path(self.s).read_bytes(), b"{")

    def test_c1_unlesbare_sperrdatei_bricht_schreibende_einstiege_ab(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        self.unlesbare_sperre()
        with self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual((erg.status, erg.fehler), ("fehler", "Zustandsdatei nicht lesbar"))
        self.assertEqual(self.r(NOTIZ), FM + "Kappa.\n")
        neu = "03 Bereiche/Notizen/Neu.md"
        self.assertFalse(vk.sperre_umbenennen(NOTIZ, neu, self.s))
        v = vk.load_vault(self.v)
        with self.still():
            ok, _ch, fehler = vk.link_and_record(v, NOTIZ, {}, self.s, False)
        self.assertEqual((ok, fehler), (False, "Zustandsdatei nicht lesbar"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = vk.main(["link", "--vault", self.v, NOTIZ])
        self.assertEqual(code, 1)
        self.assertIn("Zustandsdatei nicht lesbar", err.getvalue())
        self.assertEqual(self.r(NOTIZ), FM + "Kappa.\n")
        os.chmod(self.s, 0o644)
        n = vk.sperre_load(self.s)["notes"]
        self.assertEqual(n[NOTIZ], {"gesetzt": [], "gesperrt": [KAPPA]})
        self.assertEqual(n["fremd.md"], {"gesetzt": [RHO], "gesperrt": []})
        self.assertNotIn(neu, n)
        # Gegenrichtung: lesende Pfade bleiben fehlertolerant, fehlende Datei gilt strikt als leer
        os.chmod(self.s, 0o000)
        self.assertEqual(vk.sperre_load(self.s), {"version": 1, "notes": {}})
        self.assertEqual(vk.sperre_load(os.path.join(self.d, "fehlt.json"), strikt=True),
                         {"version": 1, "notes": {}})

    def test_c2_fremde_inode_mit_gleichen_bytes_wird_nicht_zurueckgesetzt(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        p = os.path.join(self.v, NOTIZ)
        ino = {}
        echt = vk.write_note

        def schreiben(*a, **kw):
            ok = echt(*a, **kw)
            if not ino:  # direkt nach dem eigenen Tausch: Obsidian ersetzt mit identischem Text
                ersatz = p + ".ersatz"
                with open(p, "rb") as fh, open(ersatz, "wb") as aus:
                    aus.write(fh.read())
                os.replace(ersatz, p)
                ino["fremd"] = os.stat(p).st_ino
            return ok
        with mock.patch.object(vk, "write_note", schreiben), \
                mock.patch.object(vk, "_sperre_veroeffentlichen", return_value=False), self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(erg.status, "fehler")
        self.assertIn("nicht zurückgesetzt", erg.fehler)
        self.assertEqual(os.stat(p).st_ino, ino["fremd"])
        self.assertEqual(self.r(NOTIZ), FM + "[[Kappa]].\n")

    def test_i1_rueckkehr_des_links_waehrend_vorbereitung_wird_erkannt(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        vk.sperre_save({"version": 1, "notes": {NOTIZ: {"gesetzt": [KAPPA], "gesperrt": []}}}, self.s)
        vorher = Path(self.s).read_bytes()
        echt = vk._sperre_vorbereiten

        def langsam(*a, **kw):
            tmp = echt(*a, **kw)
            self.w(NOTIZ, FM + "[[Kappa]].\n")  # Link kommt waehrend fsync zurueck
            return tmp
        with mock.patch.object(vk, "_sperre_vorbereiten", langsam), self.still():
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(erg.status, "verworfen")
        self.assertFalse(erg.gesperrt)
        self.assertEqual(Path(self.s).read_bytes(), vorher)
        self.assertEqual(sorted(os.listdir(self.d)), ["sperre.json", "sperre.json.lock", "vault"])

    def test_i2_konflikt_beim_zuruecksetzen_nennt_sicherungspfad(self):
        self.w(NOTIZ, FM + "Kappa.\n")
        echt = vk.write_note
        aufrufe = []
        sicherung = os.path.join(self.d, "vault", ".Test.md.abc.verknuepfen-tmp")

        def schreiben(*a, **kw):
            aufrufe.append(1)
            if len(aufrufe) == 1:
                return echt(*a, **kw)
            raise vk.SchreibKonflikt("%s, weitere Aenderung, Fassung gesichert unter %s"
                                     % (vk.GRUND_KONFLIKT, sicherung))
        err = io.StringIO()
        with mock.patch.object(vk, "write_note", schreiben), \
                mock.patch.object(vk, "_sperre_veroeffentlichen", return_value=False), \
                contextlib.redirect_stderr(err):
            erg = vk.link_einzeln(self.v, NOTIZ, self.s)
        self.assertEqual(len(aufrufe), 2)
        self.assertEqual(erg.status, "fehler")
        self.assertIn("nicht zurückgesetzt", erg.fehler)
        self.assertIn(sicherung, erg.fehler)
        self.assertIn(sicherung, err.getvalue())

    def test_link_log_kategorien(self):
        log = os.path.join(self.d, "link.log")
        ch = [{"entity": KAPPA, "link": "[[Kappa]]", "line": 4, "name": "Kappa"}]
        vk.link_log(NOTIZ, vk.LinkErgebnis("geschrieben", ch, None, "ab", False), log)
        vk.link_log(NOTIZ, vk.LinkErgebnis("unverändert", [], None, None, True), log)
        vk.link_log(NOTIZ, vk.LinkErgebnis("unverändert", [], None, None, False), log)
        vk.link_log(NOTIZ, vk.LinkErgebnis("verworfen", [], vk.GRUND_KONFLIKT, None, False), log)
        vk.link_log(NOTIZ, vk.LinkErgebnis("fehler", [], "nicht geschrieben (PermissionError)", None, False), log)
        vk.link_log(NOTIZ, vk.LinkErgebnis("fehlt", [], "Notiz nicht im Vault", None, False), log)
        with open(log, encoding="utf-8") as fh:
            zeilen = [z.split(" ", 2)[2] for z in fh.read().splitlines()]
        self.assertEqual(zeilen, [
            NOTIZ + ": 1 Links ([[Kappa]])",
            NOTIZ + ": Link von Hand entfernt, gesperrt",
            "Verworfen %s: %s" % (NOTIZ, vk.GRUND_KONFLIKT),
            "Fehler %s: nicht geschrieben (PermissionError)" % NOTIZ,
        ])

    def test_link_log_unter_testsperre_nie_ins_echte_log(self):
        with mock.patch.dict(os.environ, {"AUTO_LINK_LOG": ""}), \
                mock.patch("builtins.open", side_effect=AssertionError("geoeffnet")):
            vk.link_log(NOTIZ, vk.LinkErgebnis("fehler", [], "x", None, False))

    def test_umbenennung_uebertraegt_sperre(self):
        neu = "03 Bereiche/Notizen/Neu.md"
        vk.sperre_save({"version": 1, "notes": {
            NOTIZ: {"gesetzt": [RHO], "gesperrt": [KAPPA]},
        }}, self.s)
        self.assertTrue(vk.sperre_umbenennen(NOTIZ, neu, self.s))
        n = vk.sperre_load(self.s)["notes"]
        self.assertNotIn(NOTIZ, n)
        self.assertEqual(n[neu], {"gesetzt": [RHO], "gesperrt": [KAPPA]})

    def test_umbenennung_mit_vorhandenem_ziel(self):
        neu = "03 Bereiche/Notizen/Neu.md"
        x, y = ENT + "/X.md", ENT + "/Y.md"
        vk.sperre_save({"version": 1, "notes": {
            NOTIZ: {"gesetzt": [RHO, KAPPA], "gesperrt": [x]},
            neu: {"gesetzt": [KAPPA, y], "gesperrt": [RHO]},
            "andere.md": {"gesetzt": [x], "gesperrt": []},
        }}, self.s)
        self.assertTrue(vk.sperre_umbenennen(NOTIZ, neu, self.s))
        n = vk.sperre_load(self.s)["notes"]
        self.assertNotIn(NOTIZ, n)
        self.assertEqual(n[neu], {"gesetzt": [KAPPA, y], "gesperrt": [RHO, x]})  # gesperrt hat Vorrang
        self.assertEqual(n["andere.md"], {"gesetzt": [x], "gesperrt": []})

    def test_umbenennung_leerlauf(self):
        st = {"version": 1, "notes": {NOTIZ: {"gesetzt": [RHO], "gesperrt": []}}}
        vk.sperre_save(st, self.s)
        vorher = Path(self.s).read_bytes()
        self.assertTrue(vk.sperre_umbenennen("03 Bereiche/Notizen/Fehlt.md", "x.md", self.s))
        self.assertTrue(vk.sperre_umbenennen(NOTIZ, NOTIZ, self.s))
        self.assertEqual(Path(self.s).read_bytes(), vorher)

    def test_umbenennung_scheitert_ohne_verlust(self):
        neu = "03 Bereiche/Notizen/Neu.md"
        st = {"version": 1, "notes": {NOTIZ: {"gesetzt": [RHO], "gesperrt": [KAPPA]}}}
        vk.sperre_save(st, self.s)
        vorher = Path(self.s).read_bytes()
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.1"}), self.fremd_gehalten():
            self.assertFalse(vk.sperre_umbenennen(NOTIZ, neu, self.s))
        self.assertEqual(Path(self.s).read_bytes(), vorher)
        with mock.patch.object(vk, "sperre_save", return_value=False):
            self.assertFalse(vk.sperre_umbenennen(NOTIZ, neu, self.s))
        self.assertEqual(vk.sperre_load(self.s), st)


class SperreKern(unittest.TestCase):
    def test_pruefen_und_merken(self):
        s = {"version": 1, "notes": {}}
        self.assertEqual(vk.sperre_pruefen(s, "a.md", set()), set())
        vk.sperre_merken(s, "a.md", ["x.md", "y.md"])
        vk.sperre_merken(s, "a.md", ["x.md"])
        self.assertEqual(s["notes"]["a.md"]["gesetzt"], ["x.md", "y.md"])
        self.assertEqual(vk.sperre_pruefen(s, "a.md", {"x.md"}), {"y.md"})
        self.assertEqual(s["notes"]["a.md"]["gesetzt"], ["x.md"])
        self.assertEqual(vk.sperre_pruefen(s, "a.md", set()), {"x.md", "y.md"})

    def test_laden_fehlertolerant_und_atomar(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        p = os.path.join(d, "s.json")
        self.assertEqual(vk.sperre_load(p), {"version": 1, "notes": {}})
        with open(p, "w") as fh:
            fh.write('{"notes": []}')
        self.assertEqual(vk.sperre_load(p), {"version": 1, "notes": {}})
        st = {"version": 1, "notes": {"a.md": {"gesetzt": ["x"], "gesperrt": []}}}
        self.assertTrue(vk.sperre_save(st, p))
        self.assertEqual(vk.sperre_load(p), st)
        self.assertEqual(os.listdir(d), ["s.json"])

    def test_zurueck_setzt_nur_eigenen_eintrag(self):
        """Fix-Welle 1: Scheitert write_note, kommt nur der Eintrag der eigenen Notiz zurueck; was
        inzwischen fuer andere Notizen im Zustand steht, bleibt."""
        from unittest import mock
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        vault, p = os.path.join(d, "vault"), os.path.join(d, "s.json")
        for rel, t in ((KAPPA, ent("werkzeug")), (NOTIZ, FM + "Kappa hier.\n")):
            os.makedirs(os.path.dirname(os.path.join(vault, rel)), exist_ok=True)
            with open(os.path.join(vault, rel), "w", encoding="utf-8") as fh:
                fh.write(t)
        alt = {"version": 1, "notes": {"x.md": {"gesetzt": ["a.md"], "gesperrt": []}}}
        vk.sperre_save(alt, p)
        anderer = {"gesetzt": ["b.md"], "gesperrt": []}

        def scheitert(*_a):
            st = vk.sperre_load(p)
            st["notes"]["y.md"] = anderer
            vk.sperre_save(st, p)
            return False

        # Task 4: Der eigene Eintrag wird nur vorbereitet und erst nach erfolgreichem Schreiben
        # veroeffentlicht; scheitert write_note, bleibt die Zustandsdatei, wie sie ist.
        with mock.patch.object(vk, "write_note", side_effect=scheitert), \
                mock.patch.dict(os.environ, {"VERKNUEPFEN_TEST": "1", "AUTO_LINK_SPERRE": p}), \
                contextlib.redirect_stderr(io.StringIO()):
            erg = vk.link_einzeln(vault, NOTIZ, p)
        self.assertEqual(erg.status, "fehler")
        self.assertTrue(erg.fehler.startswith("nicht geschrieben"), erg.fehler)
        self.assertEqual(vk.sperre_load(p)["notes"], {"x.md": alt["notes"]["x.md"], "y.md": anderer})
        self.assertEqual(sorted(os.listdir(d)), ["s.json", "s.json.lock", "vault"])


if __name__ == "__main__":
    unittest.main()
