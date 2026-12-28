"""Tests fuer ohne_fix.py. Start in diesem Ordner: python3 -m unittest"""
import os, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path

SKRIPT = Path(__file__).with_name("ohne_fix.py")
KOPF = "import unittest\nfrom calc import *\nclass N(unittest.TestCase):\n    def test_n(self): "


class Faelle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "repo mit ü"
        self.schreibe("calc.py", "def runden(x): return int(x + 0.0)\n")
        self.schreibe("sub/a.txt", "x")
        self.git("init", "-q", "-b", "main")
        self.commit()
        self.git("checkout", "-q", "-b", "fix")
        self.schreibe("calc.py", "def runden(x): return int(x + 0.5)\n")  # gleiche Laenge: alter pyc-Cache fiele auf

    def git(self, *a):
        konto = "-c", "user.name=t", "-c", "user.email=t@example.invalid"
        return subprocess.run(["git", "-C", self.repo, *konto, *a], check=True, capture_output=True, text=True).stdout

    def commit(self):
        self.git("add", "-A"), self.git("commit", "-qm", "x")

    def schreibe(self, name, text):
        (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / name).write_text(text)

    def lauf(self, soll, wort, *opt, befehl=(sys.executable, "-m", "unittest", "tests.test_neu"), cwd=".", worktrees=1, umgebung=None):
        vorher = self.git("status", "--porcelain")
        p = subprocess.run([sys.executable, SKRIPT, *opt, "--", *befehl], cwd=self.repo / cwd, capture_output=True, text=True,
                           env={**os.environ, **(umgebung or {})})
        self.assertEqual((soll, True), (p.returncode, wort in p.stdout), p.stdout + p.stderr)
        self.assertEqual((vorher, worktrees), (self.git("status", "--porcelain"), len(self.git("worktree", "list").splitlines())))

    def test_urteile(self):
        self.schreibe("neu.py", "def f(): return 1\n")
        self.schreibe("calc.py", "def runden(x): return int(x + 0.5)\ndef zusatz(): return 1\n")
        for zeile, soll, wort in (("self.assertEqual(runden(2.6), 3)", 0, "GUT"), ("self.assertEqual(runden(2.0), 2)", 1, "WERTLOS"),
                                  ("self.assertEqual(runden(2.6), 9)", 2, "schon mit Fix rot"),
                                  ("from neu import f; self.assertEqual(f(), 1)", 3, "UNKLAR"),
                                  ("self.assertEqual(zusatz(), 1)", 3, "UNKLAR"),
                                  ("self.assertEqual(runden(2.6), 3, 'SyntaxError not raised')", 0, "GUT")):
            with self.subTest(zeile):
                self.schreibe("tests/test_neu.py", KOPF + zeile + "\n")
                self.lauf(soll, wort)  # nicht committet
        self.schreibe("tests/test_neu.py", KOPF + "self.assertEqual(runden(2.6), 3)\n")
        self.commit()
        self.lauf(0, "GUT")

    def test_kompilerfehler_und_fremder_worktree(self):
        self.git("worktree", "add", "-q", "--detach", self.repo.parent / "ssd")
        (self.repo.parent / "ssd").rename(self.repo.parent / "abgezogen")
        self.schreibe("tests/test_neu.py", "")
        for zeile, soll, wort in (("A.java:3: error: cannot find symbol", 3, "UNKLAR"), ("A.java:1: error: package a.b does not exist", 3, "UNKLAR"),
                                  ("'ok' != 'Parse Error'", 0, "GUT")):
            self.lauf(soll, wort, befehl=("sh", "-c", f'grep -q 0.5 calc.py || {{ echo "{zeile}"; exit 1; }}'), worktrees=2)

    def test_nicht_beurteilbar(self):
        self.lauf(2, "davon 0 Tests")
        self.schreibe("tests/test_neu.py", KOPF + "pass\n")
        self.lauf(2, "gibt-es-nicht", befehl=("gibt-es-nicht",))
        self.lauf(2, "timed out", "--frist", "0.5", befehl=("sleep", "20"))

    def test_unterordner_und_geloeschte_datei(self):
        self.schreibe("tests/test_neu.py", "")
        (self.repo / "calc.py").unlink()
        self.lauf(0, "GUT", befehl=("test", "!", "-e", "../calc.py"), cwd="sub")

    def test_abhaengigkeiten_bleiben_und_prozesse_enden(self):
        self.schreibe(".git/info/exclude", "node_modules\n")
        self.schreibe("node_modules/x", "x")
        self.schreibe("tests/test_neu.py", "")
        marke = self.repo.parent / "marke"
        self.lauf(1, "WERTLOS", befehl=("sh", "-c", f"cat node_modules/x && {{ (sleep 2; touch '{marke}') >/dev/null 2>&1 & }}"))
        p = subprocess.Popen([sys.executable, SKRIPT, "--", "sh", "-c", f"sleep 3; touch '{marke}'"], cwd=self.repo, stdout=subprocess.PIPE)
        p.stdout.readline(), time.sleep(0.5)
        while p.poll() is None:  # Signale treffen auch das Aufraeumen
            p.terminate(), time.sleep(0.005)
        p.stdout.close(), time.sleep(3)
        self.assertEqual((False, True, 1), (marke.exists(), (self.repo / "node_modules/x").exists(),
                                            len(self.git("worktree", "list").splitlines())))

    def test_index_des_aufrufers_bleibt(self):
        self.schreibe("tests/test_neu.py", KOPF + "self.assertEqual(runden(2.6), 3)\n")
        self.git("add", "-A")
        index = self.repo.parent / "index-des-hooks"
        shutil.copy2(self.repo / ".git/index", index)
        vorher = index.read_bytes()
        self.lauf(0, "GUT", umgebung={"GIT_INDEX_FILE": str(index), "GIT_DIR": str(self.repo / ".git"), "GIT_WORK_TREE": str(self.repo)})
        self.assertEqual(vorher, index.read_bytes())
        self.lauf(0, "GUT", umgebung={"GIT_INDEX_FILE": str(self.repo / ".git/index")})
        self.assertIn("tests/test_neu.py", self.git("diff", "--cached", "--name-only"))

    def test_schreibt_nicht_ins_original(self):
        self.schreibe("daten/x", "alt")
        (self.repo / "alter-link").symlink_to(self.repo / "daten/x")
        self.commit()
        basis = self.git("rev-parse", "HEAD").strip()
        self.schreibe("calc.py", "def runden(x): return int(x + 0.7)\n")
        (self.repo / "neuer-link").symlink_to(self.repo / "daten")
        self.schreibe("tests/test_neu.py", "")
        befehl = 'echo neu > alter-link; if [ -e neuer-link ]; then echo neu > neuer-link/x; fi; echo neu > "$PWD/daten/x"; echo neu > "$PWD/spur"; grep -q 0.7 calc.py'
        self.lauf(0, "GUT", "-b", basis, befehl=("sh", "-c", befehl), umgebung={"PWD": str(self.repo)})
        self.lauf(0, "GUT", "-b", basis, befehl=(sys.executable, "-c", "import os; open(os.environ['PWD'] + '/spur', 'w'); assert '0.7' in open('calc.py').read()"),
                  umgebung={"PWD": str(self.repo)})
        self.assertEqual(("alt", False), ((self.repo / "daten/x").read_text(), (self.repo / "spur").exists()))

    def test_kein_test_lief(self):
        self.schreibe("tests/test_neu.py", KOPF + "pass\n")
        self.schreibe("Makefile", f"test:\n\t'{sys.executable}' -m unittest tests.test_neu\n")
        self.lauf(3, "UNKLAR", befehl=("make", "test"))
        (self.repo / "Makefile").unlink()
        self.lauf(1, "WERTLOS")

    def test_fehlende_datei_im_setup(self):
        self.schreibe("vorlagen/daten.json", "{}")
        kopf = KOPF.replace("    def test_n", "    def setUp(self): open(PFAD).close()\n    def test_n")
        for pfad, soll, wort in (("vorlagen/daten.json", 3, "UNKLAR"), ("calc.py", 0, "GUT")):
            with self.subTest(pfad):
                self.schreibe("tests/test_neu.py", f"PFAD = {pfad!r}\n" + kopf + "self.assertEqual(runden(2.6), 3)\n")
                self.lauf(soll, wort)
        # Der Fix soll eine Datei erzeugen, die er selbst nicht mitbringt: Das ist ein echter Fehlschlag.
        self.schreibe("calc.py", "def runden(x): open('aus.txt', 'w').close()\n")
        self.schreibe("tests/test_neu.py", KOPF + "runden(1); open('aus.txt').close()\n")
        self.schreibe(".git/info/exclude", "aus.txt\n")
        self.lauf(0, "GUT")

    def test_datei_wird_ordner_und_zurueck(self):
        self.schreibe("a", "datei"), self.schreibe("b/x", "ordner"), self.schreibe("aussen/x", "bleibt")
        (self.repo / "c").symlink_to("aussen")
        (self.repo / "d").symlink_to(self.repo / "aussen")
        self.commit()
        basis = self.git("rev-parse", "HEAD").strip()
        (self.repo / "a").unlink(), shutil.rmtree(self.repo / "b"), (self.repo / "c").unlink(), (self.repo / "d").unlink()
        self.schreibe("a/x", "neu"), self.schreibe("b", "neu"), self.schreibe("c/x", "neu"), self.schreibe("d/x", "neu")
        self.schreibe("tests/test_neu.py", "")
        befehl = 'test "$(cat a/x b c/x d/x aussen/x 2>/dev/null)" = neuneuneuneubleibt'
        self.lauf(0, "GUT", "-b", basis, befehl=("sh", "-c", befehl))
        self.assertEqual("bleibt", (self.repo / "aussen/x").read_text())
        # und rueckwaerts: Ordner werden wieder zu Datei und Link
        self.commit()
        basis = self.git("rev-parse", "HEAD").strip()
        for name in "acd":
            shutil.rmtree(self.repo / name)
        self.schreibe("a", "neu"), (self.repo / "c").symlink_to("aussen"), (self.repo / "d").symlink_to(self.repo / "aussen")
        self.schreibe("tests/test_neu.py", "# x\n")
        self.lauf(0, "GUT", "-b", basis, befehl=("sh", "-c", 'test "$(cat a c/x d/x 2>/dev/null)" = neubleibtbleibt'))
        self.assertEqual("bleibt", (self.repo / "aussen/x").read_text())

    def test_testordner_war_ein_link(self):
        self.schreibe("aussen/test_neu.py", "bleibt")
        (self.repo / "tests").symlink_to(self.repo / "aussen")
        self.commit()
        basis = self.git("rev-parse", "HEAD").strip()
        (self.repo / "tests").unlink()
        self.schreibe("calc.py", "def runden(x): return int(x + 0.7)\n")
        self.schreibe("tests/test_neu.py", KOPF + "self.assertEqual(runden(2.4), 3)\n")
        self.lauf(0, "GUT", "-b", basis)
        self.assertEqual("bleibt", (self.repo / "aussen/test_neu.py").read_text())

    def test_link_mit_anderer_schreibweise(self):
        anders = self.repo.parent / "REPO mit ü"
        if not anders.exists():
            self.skipTest("Dateisystem unterscheidet Gross- und Kleinschreibung")
        self.schreibe("daten/x", "alt")
        (self.repo / "alter-link").symlink_to(anders / "daten")
        self.commit()
        (self.repo / "neuer-link").symlink_to(anders / "daten")
        self.schreibe("calc.py", "def runden(x): return int(x + 0.7)\n")
        self.schreibe("tests/test_neu.py", "")
        befehl = "echo neu > alter-link/x; if [ -L neuer-link ]; then rm neuer-link/x; fi; grep -q 0.7 calc.py"
        self.lauf(0, "GUT", "-b", "HEAD", befehl=("sh", "-c", befehl))
        self.assertEqual("alt", (self.repo / "daten/x").read_text())

    def test_fehlende_datei_nach_pfad(self):
        self.schreibe("paket", "datei")
        self.commit()
        (self.repo / "paket").unlink()
        self.schreibe("paket/daten.json", "{}")
        self.schreibe("kopf.json", "{}")
        self.schreibe("tests/test_neu.py", "")
        for text, soll, wort in (("NotADirectoryError: [Errno 20] Not a directory: 'paket/daten.json'", 3, "UNKLAR"),
                                 ("No such file or directory: '/tmp/x/aus/daten.json'", 0, "GUT"),
                                 ("No such file or directory: 'daten.json'", 3, "UNKLAR"),
                                 ("No such file or directory: '../paket/daten.json'", 3, "UNKLAR"),
                                 ("No such file or directory: 'aus/kopf.json'", 0, "GUT"),
                                 ("No such file or directory: './kopf.json'", 3, "UNKLAR")):
            with self.subTest(text):
                self.lauf(soll, wort, "-b", "HEAD", befehl=("sh", "-c", f'grep -q 0.5 calc.py && test -d paket || {{ echo "{text}"; exit 1; }}'))
        self.schreibe("tests/test_neu.py", "import os, unittest\nclass N(unittest.TestCase):\n    def test_n(self): open(os.path.abspath('kopf.json')).close()\n")
        self.lauf(3, "UNKLAR", "-b", "HEAD")

    def test_fremde_pfade_und_werkzeugmeldungen(self):
        self.schreibe("vorlagen/config.json", "{}"), self.schreibe("lib/file/x", "x")
        self.schreibe("tests/test_neu.py", "")
        for text, soll, wort in (("No such file or directory: '/var/tmp/kopie/vorlagen/config.json'", 0, "GUT"),
                                 ("No such file or directory: 'ausgabe.txt'", 0, "GUT"),
                                 ("No such file or directory: 'vorlagen/config.json'", 3, "UNKLAR"),
                                 ("/x/A.swift:3:19: error: extra argument 'stellen' in call", 3, "UNKLAR"),
                                 ("/x/ATests.swift:3: error: -[P.ATests testA] : XCTAssertEqual failed", 0, "GUT"),
                                 ("ERR_PNPM_NO_IMPORTER_MANIFEST_FOUND  No package.json was found", 3, "UNKLAR")):
            with self.subTest(text):
                self.lauf(soll, wort, befehl=("sh", "-c", f'grep -q 0.5 calc.py || {{ echo "{text}"; exit 1; }}'))
