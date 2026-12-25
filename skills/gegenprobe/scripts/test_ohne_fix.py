"""Tests fuer ohne_fix.py. Start in diesem Ordner: python3 -m unittest"""
import subprocess, sys, tempfile, time, unittest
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

    def lauf(self, soll, wort, *opt, befehl=(sys.executable, "-m", "unittest", "tests.test_neu"), cwd=".", worktrees=1):
        vorher = self.git("status", "--porcelain")
        p = subprocess.run([sys.executable, SKRIPT, *opt, "--", *befehl], cwd=self.repo / cwd, capture_output=True, text=True)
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
