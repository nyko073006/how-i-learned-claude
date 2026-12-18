"""Tests fuer waechter.py (Dienststart, Ereignisschleife, Hintergrundarbeiter).

Nur erfundene Daten in Wegwerf-Ordnern. HOME, Einstellungen, Sperrdatei und Link-Log zeigen je Test in einen
eigenen Ordner; Watchman, Uhr und Nachbarstapel sind kontrollierte Gegenstuecke, es wird nie echt gewartet.

    python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts -p test_waechter.py -v
"""
import atexit
import contextlib
import errno
import hashlib
import io
import json
import math
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

# Vorspann VOR dem Import: HOME und alle Pfade zeigen in einen Wegwerf-Ordner.
_HOME = tempfile.mkdtemp(prefix="waechter-dienst-home-")
atexit.register(shutil.rmtree, _HOME, True)
os.environ["HOME"] = _HOME
os.environ["CLAUDE_SKILLS_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt.json")
os.environ["VERKNUEPFEN_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt-v.json")
os.environ["AUTO_LINK_SPERRE"] = os.path.join(_HOME, "sperre.json")
os.environ["AUTO_LINK_LOG"] = os.path.join(_HOME, "auto-link.log")
os.environ["VERKNUEPFEN_TEST"] = "1"
# qmd-Pfade (Index, Konfiguration, Cache) ebenfalls in den Wegwerf-Ordner
os.environ["INDEX_PATH"] = os.path.join(_HOME, "qmd", "index.sqlite")
os.environ["QMD_CONFIG_DIR"] = os.path.join(_HOME, "qmd-config")
os.environ["XDG_CACHE_HOME"] = os.path.join(_HOME, ".cache")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_HOME, ".config")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verknuepfen as vk  # noqa: E402
import waechter  # noqa: E402
import waechter_link as wl  # noqa: E402
import waechter_stapel as wst  # noqa: E402
import waechter_watchman as ww  # noqa: E402
from waechter_watchman import Ereignis, Paket, WatchmanFehler  # noqa: E402
from waechter_zustand import Zustand  # noqa: E402

RUHE = 120


def raster(t):
    """Zeitpunkt auf Millisekunden aufgerundet: jede Wartezeit > 0 bringt die simulierte Uhr voran."""
    return math.ceil(round(t * 1000, 6)) / 1000


class Uhr:
    """Simulierte Unix-Uhr: steht, bis ein Gegenstueck sie stellt."""
    def __init__(self, t=0.0):
        self.t = float(t)

    def __call__(self):
        return self.t


class Skript:
    """Zeitgesteuerte Schritte auf der simulierten Uhr. Ein Schritt ist (zeit, fn); fn() liefert ein Ergebnis
    oder None (nur Aktion). Nach `ende` haelt der Dienst ueber waechter.anhalten() an."""
    def __init__(self, uhr, schritte=(), ende=None):
        self.uhr = uhr
        self.schritte = sorted(schritte, key=lambda s: s[0])
        self.ende = ende

    def warten(self, frist):
        ziel = raster(self.uhr.t + max(0.0, frist))
        while self.schritte and self.schritte[0][0] <= ziel:
            t, fn = self.schritte.pop(0)
            self.uhr.t = max(self.uhr.t, t)
            erg = fn()
            if erg is not None:
                return erg
        self.uhr.t = max(self.uhr.t, ziel)
        if self.ende is not None and self.uhr.t >= self.ende:
            waechter.anhalten()
        return None


class FakeWatchman:
    """Gegenstueck zu waechter_watchman.Watchman (Fabrik und Verbindung in einem)."""
    def __init__(self, uhr, schritte=(), ende=None, start_paket=None, probe_pakete=(), start_fehler=None,
                 probe_fehler=None, folge=None):
        self.skript = Skript(uhr, schritte, 10 ** 5 if ende is None else ende)   # nie endlos
        self.start_paket = start_paket
        self.probe_pakete = list(probe_pakete)
        self.start_fehler = start_fehler
        self.probe_fehler = probe_fehler
        self.folge = folge if folge is not None else []
        self.start_args = None
        self.vault = None
        self.geschlossen = False
        self.erzeugt = 0

    def __call__(self, vault):
        self.vault = vault
        self.erzeugt += 1
        return self

    def start(self, uhr, bestand):
        self.folge.append("watchman")
        self.start_args = (uhr, bestand)
        if self.start_fehler:
            raise self.start_fehler
        if self.start_paket is not None:
            return self.start_paket
        return Paket(uhr or "c:1:1:1:1", bestand, [])

    def probe(self, timeout=10.0):
        self.folge.append("probe")
        if self.probe_fehler:
            raise self.probe_fehler
        return list(self.probe_pakete)

    def lesen(self, timeout):
        return self.skript.warten(timeout)

    def schliessen(self):
        self.geschlossen = True


def stand(pfad):
    st = os.stat(pfad)
    return {"dev": st.st_dev, "ino": st.st_ino, "mtime_ns": st.st_mtime_ns, "size": st.st_size}


class Basis(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="home-", dir=_HOME)
        self.vault = os.path.join(self.home, "Vault")
        os.makedirs(self.vault)
        self.schreibe("A.md", "Erste Notiz.\n")
        self.skills = os.path.join(self.home, "skills.json")
        self.einst_skills({"vault": self.vault})
        self.vpfad = os.path.join(self.home, "verknuepfen.json")
        self.einst_waechter({})
        self.sperre = os.path.join(self.home, "sperre.json")
        env = {"HOME": self.home, "CLAUDE_SKILLS_EINSTELLUNGEN": self.skills,
               "VERKNUEPFEN_EINSTELLUNGEN": self.vpfad, "AUTO_LINK_SPERRE": self.sperre,
               "AUTO_LINK_LOG": os.path.join(self.home, "auto-link.log"), "VERKNUEPFEN_TEST": "1",
               "INDEX_PATH": os.path.join(self.home, "qmd", "index.sqlite"),
               "QMD_CONFIG_DIR": os.path.join(self.home, "qmd-config"),
               "XDG_CACHE_HOME": os.path.join(self.home, ".cache"),
               "XDG_CONFIG_HOME": os.path.join(self.home, ".config")}
        for p in (mock.patch.dict(os.environ, env),):
            p.start()
            self.addCleanup(p.stop)
        self.uhr = Uhr(0)
        self.patch(waechter, "_jetzt", self.uhr)
        self.ordner = Path(self.home, ".local", "state", "verknuepfen")
        self.zpfad = self.ordner / "zustand.json"
        self.logpfad = self.ordner / "waechter.log"
        # Nachbarstapel nie echt (kein qmd): bestaetigt alles sofort
        self.stapel_laeufe = []

        def lauf(vault, offen, einst, log, uhr=time.monotonic, halt=None):
            self.stapel_laeufe.append(dict(offen))
            return wst.StapelErgebnis(dict(offen), 0)
        self.patch(wst, "lauf", lauf)

    def patch(self, ziel, name, wert):
        p = mock.patch.object(ziel, name, wert)
        p.start()
        self.addCleanup(p.stop)

    def einst_skills(self, werte):
        with open(self.skills, "w", encoding="utf-8") as fh:
            json.dump(werte, fh)

    def einst_waechter(self, waechter_werte):
        werte = {"ruhezeit": RUHE, "index_takt": 600}
        werte.update(waechter_werte)
        with open(self.vpfad, "w", encoding="utf-8") as fh:
            json.dump({"waechter": werte}, fh)

    def schreibe(self, rel, text):
        p = Path(self.vault, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def stand(self, rel):
        return stand(os.path.join(self.vault, rel))

    def logs(self):
        try:
            return self.logpfad.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []

    def starte(self, wm):
        fehler = io.StringIO()
        with mock.patch.object(waechter, "_watchman_fabrik", wm), contextlib.redirect_stderr(fehler):
            code = waechter.main([])
        self.stderr = fehler.getvalue()
        return code

    def laden(self):
        return Zustand.laden(self.zpfad, RUHE)

    def aenderung(self, *rels, uhr="c:1:1:1:%d"):
        """Paket mit Aenderungen; der Bestand kommt zum Zeitpunkt der Zustellung von der Platte."""
        zaehler = [10]

        def fn():
            zaehler[0] += 1
            bestand = {r: self.stand(r) for r in sorted(os.listdir(self.vault)) if r.endswith(".md")}
            return Paket(uhr % (zaehler[0] + int(self.uhr.t)), bestand, [Ereignis("aenderung", r) for r in rels])
        return fn

    def startfehler(self, code):
        logs = self.logs()
        self.assertEqual(code, 1)
        self.assertTrue(any("Fehler" in s for s in logs), logs)
        self.assertFalse(any("bereit" in s for s in logs), logs)
        self.assertNotIn("Traceback", self.stderr)


# --- Start ------------------------------------------------------------------------------------------------

class Start(Basis):
    def test_start_ohne_rechte(self):
        wm = FakeWatchman(self.uhr)
        with mock.patch("os.listdir", side_effect=PermissionError(1, "Operation not permitted")):
            self.startfehler(self.starte(wm))
        self.assertEqual(wm.erzeugt, 0)
        self.assertTrue(any("nicht lesbar" in s for s in self.logs()), self.logs())
        # Gegenstueck: mit Rechten startet derselbe Aufbau
        wm = FakeWatchman(self.uhr, ende=1)
        self.assertEqual(self.starte(wm), 0)

    def test_start_mit_still_leerer_liste(self):
        wm = FakeWatchman(self.uhr)
        with mock.patch("os.listdir", return_value=[]):
            self.startfehler(self.starte(wm))
        self.assertEqual(wm.erzeugt, 0)
        self.assertTrue(any("leer" in s for s in self.logs()), self.logs())

    def test_start_ohne_vault_pfad(self):
        for wert in ({}, {"vault": ""}, {"vault": "   "}):
            with self.subTest(wert=wert):
                self.einst_skills(wert)
                wm = FakeWatchman(self.uhr)
                with mock.patch("os.listdir", side_effect=AssertionError("listdir ohne Vault")) as ld:
                    self.startfehler(self.starte(wm))
                ld.assert_not_called()
                self.assertEqual(wm.erzeugt, 0)
                self.logpfad.unlink()

    def test_start_ohne_watchman(self):
        wm = FakeWatchman(self.uhr, start_fehler=WatchmanFehler("Watchman nicht startbar: FileNotFoundError"))
        self.startfehler(self.starte(wm))
        self.assertTrue(any("Watchman nicht startbar" in s for s in self.logs()))
        self.assertTrue(wm.geschlossen)

    def test_start_ohne_probe(self):
        wm = FakeWatchman(self.uhr, probe_fehler=WatchmanFehler("Bereitschaftsprobe nach 10 s nicht bestaetigt"))
        self.startfehler(self.starte(wm))
        self.assertEqual(wm.folge, ["watchman", "probe"])
        self.assertTrue(wm.geschlossen)
        # das Startpaket ist uebernommen und gesichert; die Probe entscheidet nur ueber die Bereitschaft
        self.assertEqual(self.laden().uhr, "c:1:1:1:1")

    def test_keine_lesbare_markdownnotiz(self):
        os.unlink(os.path.join(self.vault, "A.md"))
        self.schreibe("notiz.txt", "kein Markdown\n")
        self.schreibe("memory/M.md", "ausgeschlossen\n")
        gesperrt = self.schreibe("B.md", "unlesbar\n")
        os.chmod(gesperrt, 0)
        self.addCleanup(os.chmod, gesperrt, 0o600)
        wm = FakeWatchman(self.uhr)
        self.startfehler(self.starte(wm))
        self.assertEqual(wm.erzeugt, 0)
        self.assertTrue(any("keine lesbare" in s for s in self.logs()), self.logs())
        # Gegenstueck: eine lesbare zulaessige Notiz genuegt
        self.schreibe("C.md", "lesbar\n")
        self.assertEqual(waechter.pruefe_vault(self.vault), 1)

    def test_start_meldet_bereit_erst_nach_probe(self):
        folge = []
        wm = FakeWatchman(self.uhr, ende=1, folge=folge)
        echt_listdir = os.listdir
        echt_lesbar = waechter._lesbare_notizen
        echt_log = waechter._log_oeffnen
        vault = os.path.realpath(self.vault)

        def listdir(p="."):
            if os.path.realpath(p) == vault:
                folge.append("listdir")
            return echt_listdir(p)

        def lesbar(v):
            folge.append("lesbare Notizen")
            return echt_lesbar(v)

        def log_oeffnen(pfad):
            log = echt_log(pfad)

            def schreiben(text):
                if "bereit" in text:
                    folge.append("bereit")
                log(text)
            schreiben.schliessen = log.schliessen
            return schreiben

        with mock.patch("os.listdir", listdir), mock.patch.object(waechter, "_lesbare_notizen", lesbar), \
                mock.patch.object(waechter, "_log_oeffnen", log_oeffnen):
            code = self.starte(wm)
        self.assertEqual(code, 0)
        self.assertEqual(folge[:4], ["listdir", "lesbare Notizen", "watchman", "probe"])
        self.assertEqual(folge[4], "bereit")
        anzahl_bereit = sum("bereit" in s for s in self.logs())
        self.assertEqual(anzahl_bereit, 1)
        zeile = next(s for s in self.logs() if "bereit" in s)
        self.assertIn("1 lesbare Notizen", zeile)
        self.assertIn("Watchman", zeile)

    def test_ausgeschaltet(self):
        self.einst_waechter({"an": False})
        wm = FakeWatchman(self.uhr)
        with mock.patch("os.listdir", side_effect=AssertionError("listdir")) as ld, \
                mock.patch.object(vk.vl, "vault_vorgabe", side_effect=AssertionError("vault")) as vv:
            code = self.starte(wm)
        self.assertEqual(code, 0)
        self.assertTrue(any("ausgeschaltet" in s for s in self.logs()))
        ld.assert_not_called()
        vv.assert_not_called()
        self.assertEqual(wm.erzeugt, 0)

    def test_log_nicht_beschreibbar(self):
        self.ordner.parent.mkdir(parents=True)
        self.ordner.write_text("kein Ordner")
        wm = FakeWatchman(self.uhr)
        code = self.starte(wm)
        self.assertEqual(code, 1)
        self.assertIn("waechter.log", self.stderr)
        self.assertEqual(wm.erzeugt, 0)

    def test_logschreibfehler_ergibt_exit_1(self):
        class Voll:
            def write(self, text):
                raise OSError(errno.ENOSPC, "No space left on device")

            def flush(self):
                pass

            def close(self):
                pass
        echt = waechter._log_oeffnen

        def oeffnen(pfad):
            log = echt(pfad)
            log._fh.close()
            log._fh = Voll()
            return log
        for name, werte in (("ausgeschaltet", {"an": False}), ("aktiv", {})):
            with self.subTest(name):
                self.einst_waechter(werte)
                self.uhr.t = 0.0
                wm = FakeWatchman(self.uhr, ende=10 ** 4)
                with mock.patch.object(waechter, "_log_oeffnen", oeffnen):
                    code = self.starte(wm)
                self.assertEqual(code, 1)
                self.assertIn("nicht schreibbar", self.stderr)
                self.assertEqual(self.uhr.t, 0.0)   # Betrieb nicht ohne Log fortgesetzt
        # Gegenstueck: mit schreibbarem Log Exit 0
        self.assertEqual(self.starte(FakeWatchman(self.uhr, ende=1)), 0)

    def test_einstellungswarnung_im_log(self):
        self.einst_waechter({"ruhezeit": "lang"})
        self.assertEqual(self.starte(FakeWatchman(self.uhr, ende=1)), 0)
        self.assertTrue(any("Warnung" in s and "ruhezeit" in s for s in self.logs()), self.logs())


class FrischeInstanzAnwenden(Basis):
    """Task 13a: Neustart (anderes dev) ist kein Erstlauf des Bestands."""

    def aufbau(self, n=4):
        for i in range(n):
            self.schreibe("N%d.md" % i, "Notiz %d.\n" % i)
        alt = {r: self.stand(r) for r in sorted(os.listdir(self.vault)) if r.endswith(".md")}
        z = Zustand(RUHE)
        for r in alt:
            z.aenderung(r, wl.inhalts_hash(Path(self.vault, r)), 1.0)
            z.erledigt(r)
        z.uhr = "c:1:1:1:1"
        z.bestand = {r: dict(s) for r, s in alt.items()}
        return z, alt

    def antwort(self, alt, **aend):
        files = []
        for r, s in alt.items():
            f = dict(s, name=r, exists=True, new=False, type="f")
            f.update(aend.get(r, {}))
            files.append(f)
        return {"clock": "c:1:1:1:2", "is_fresh_instance": True, "files": files}

    def test_ueberschreiben_im_ausfall_ohne_sperruebertragung(self):
        ziel = self.schreibe("B.md", "Alt.\n")
        z = Zustand(RUHE)
        z.uhr = "c:1:1:1:1"
        z.bestand = {r: self.stand(r) for r in ("A.md", "B.md")}
        sperren = {"A.md": {"gesetzt": [], "gesperrt": ["X"]},
                   "B.md": {"gesetzt": [], "gesperrt": ["Y"]}}
        Path(self.sperre).write_text(json.dumps({"version": 1, "notes": sperren}), encoding="utf-8")
        Path(self.vault, "A.md").replace(ziel)
        neu = {"B.md": self.stand("B.md")}
        self.assertEqual(neu["B.md"], z.bestand["A.md"])
        paket = ww.auswerten(self.antwort(neu), z.bestand, False)
        self.assertEqual(paket.ereignisse, [Ereignis("loeschung", "A.md"), Ereignis("aenderung", "B.md")])
        waechter.anwenden(paket, self.vault, z, self.zpfad, 100.0, lambda s: None)
        self.assertEqual(json.loads(Path(self.sperre).read_text(encoding="utf-8"))["notes"], sperren)

    def test_anderes_dev_und_ino_nichts_eingereiht(self):
        for feld, wert in (("dev", 4242), ("ino", 777)):
            with self.subTest(feld=feld):
                z, alt = self.aufbau()
                n = len(alt)
                paket = ww.auswerten(self.antwort(alt, **{r: {feld: wert + i} for i, r in enumerate(alt)}),
                                     z.bestand, False)
                logs = []
                waechter.anwenden(paket, self.vault, z, self.zpfad, 100.0, logs.append)
                self.assertEqual([s for s in logs if s.startswith("eingereiht")], [])
                self.assertEqual(z.faellig(10 ** 6), [])
                self.assertEqual([s for s in logs if s.startswith("frische Instanz")],
                                 ["frische Instanz: %d Pfade verglichen, abweichend dev %d, ino %d, mtime_ns 0, "
                                  "size 0; faellig 0" % ((n, n, 0) if feld == "dev" else (n, 0, n))])
                self.assertEqual(self.laden().bestand, paket.bestand)

    def test_dienststart_ohne_eingereiht(self):
        z, alt = self.aufbau()
        z.speichern(self.zpfad)
        paket = ww.auswerten(self.antwort(alt, **{r: {"dev": 4242} for r in alt}), z.bestand, False)
        self.assertEqual(self.starte(FakeWatchman(self.uhr, ende=1, start_paket=paket)), 0)
        logs = self.logs()
        self.assertFalse(any("eingereiht" in s and "frische" not in s for s in logs), logs)
        self.assertTrue(any(s.endswith("faellig 0") and "frische Instanz" in s for s in logs), logs)

    def test_mtime_geaendert_gleicher_inhalt_nicht_eingereiht(self):
        z, alt = self.aufbau()
        os.utime(Path(self.vault, "N1.md"), ns=(5 * 10 ** 18, 5 * 10 ** 18))
        neu = {r: self.stand(r) for r in alt}
        paket = ww.auswerten(self.antwort(neu), z.bestand, False)
        self.assertEqual([(e.art, e.rel) for e in paket.ereignisse], [("aenderung", "N1.md")])
        logs = []
        waechter.anwenden(paket, self.vault, z, self.zpfad, 100.0, logs.append)
        self.assertFalse(any(s.startswith("eingereiht") for s in logs), logs)
        self.assertEqual(z.faellig(10 ** 6), [])
        self.assertTrue(any(s.startswith("unveraendert nach Neustart: 1") for s in logs), logs)

    def test_geaenderter_inhalt_genau_diese_eingereiht(self):
        z, alt = self.aufbau()
        self.schreibe("N2.md", "Ganz anderer Inhalt.\n")
        neu = {r: self.stand(r) for r in alt}
        paket = ww.auswerten(self.antwort(neu, **{r: {"dev": 4242} for r in alt}), z.bestand, False)
        logs = []
        waechter.anwenden(paket, self.vault, z, self.zpfad, 100.0, logs.append)
        self.assertEqual([s.split(":")[0] for s in logs if s.startswith("eingereiht")], ["eingereiht N2.md"])
        self.assertEqual(z.faellig(10 ** 6), ["N2.md"])
        self.assertTrue(any(s.endswith("faellig 1") for s in logs), logs)

    def test_gleicher_hash_laesst_keine_schreibgeneration_stehen(self):
        z, alt = self.aufbau()
        h = wl.inhalts_hash(Path(self.vault, "N1.md"))
        z.eigen("N1.md", h, 99.0)
        os.utime(Path(self.vault, "N1.md"), ns=(5 * 10 ** 18, 5 * 10 ** 18))
        paket = ww.auswerten(self.antwort({r: self.stand(r) for r in alt}), z.bestand, False)
        waechter.anwenden(paket, self.vault, z, self.zpfad, 100.0, lambda s: None)
        self.assertEqual(z.aenderung("N1.md", h, 101.0), "eingereiht")

    def test_normalbetrieb_gleicher_inhalt_wird_eingereiht(self):
        """Gegenprobe: ohne frische Instanz bleibt der Inhaltsabgleich aus."""
        z, alt = self.aufbau()
        paket = Paket("c:1:1:1:2", dict(z.bestand), [Ereignis("aenderung", "N0.md")])
        logs = []
        waechter.anwenden(paket, self.vault, z, self.zpfad, 100.0, logs.append)
        self.assertEqual(z.faellig(10 ** 6), ["N0.md"])
        self.assertFalse(any("frische" in s for s in logs), logs)


# --- Ereignisse und Zustand -------------------------------------------------------------------------------

class Ereignisse(Basis):
    def test_paket_und_uhr_gemeinsam_gespeichert(self):
        z = Zustand(RUHE)
        z.uhr = "c:1:1:1:1"
        paket = Paket("c:1:1:1:2", {"A.md": self.stand("A.md")}, [Ereignis("aenderung", "A.md")])
        logs = []
        waechter.anwenden(paket, self.vault, z, self.zpfad, 100.0, logs.append)
        neu = self.laden()
        self.assertEqual(neu.uhr, paket.uhr)
        self.assertEqual(neu.faellig(220), ["A.md"])
        self.assertEqual(neu.faellig(219), [])
        self.assertEqual(neu.bestand, paket.bestand)
        self.assertIs(z.bestand, paket.bestand)

    def test_ausgeschlossene_pfade_erreichen_anwenden_nicht(self):
        """Fix-Runde 1, Ruling Lead: der echte Weg ueber ww.auswerten filtert ausgeschlossene Pfade mit derselben
        Regel (vk.is_graph_note); anwenden sieht nur die zulaessige Aenderung, ein Zweig `ausgeschlossen` dort
        waere tot. Die Logzeile `ausgeschlossen` bleibt Sache von waechter_link (Regel aendert sich bis zur
        Faelligkeit)."""
        self.einst_skills({"vault": self.vault, "dienst_ordner": "Dienst"})
        fremd = ["kopie_1/B.md", "memory/M.md", "Dienst/D.md", "x/SDD-Ledger/L.md", "06 Archiv/R.md"]
        for rel in fremd:
            self.schreibe(rel, "fremd\n")
        alt = {"A.md": self.stand("A.md")}
        self.schreibe("A.md", "Erste Notiz, nun laenger.\n")

        def eintrag(rel):
            return dict(self.stand(rel), name=rel, exists=True, new=True, type="f")
        antwort = {"subscription": ww.NAME, "clock": "c:1:1:1:3",
                   "files": [eintrag(r) for r in fremd + ["A.md"]]}
        paket = ww.auswerten(antwort, alt, False)
        self.assertEqual([(e.art, e.rel) for e in paket.ereignisse], [("aenderung", "A.md")])
        self.assertEqual(set(paket.bestand), {"A.md"})
        logs = []
        waechter.anwenden(paket, self.vault, Zustand(RUHE), self.zpfad, 100.0, logs.append)
        self.assertFalse(any("ausgeschlossen" in s for s in logs), logs)
        self.assertEqual([s.split(":")[0] for s in logs], ["eingereiht A.md"])
        self.assertEqual(self.laden().faellig(220), ["A.md"])

    def test_loeschung_entfernt_aus_warteschlange(self):
        z = Zustand(RUHE)
        z.aenderung("A.md", None, 0)
        z.aenderung("B.md", None, 0)
        z.erledigt("A.md")   # offener Nachbarauftrag fuer A
        self.assertEqual((list(z.stapel()), z.faellig(1000)), (["A.md"], ["B.md"]))   # Vorbedingung
        paket = Paket("c:1:1:1:2", {}, [Ereignis("loeschung", "A.md"), Ereignis("loeschung", "B.md")])
        waechter.anwenden(paket, self.vault, z, self.zpfad, 5.0, lambda s: None)
        neu = self.laden()
        self.assertEqual((neu.uhr, neu.faellig(1000), neu.stapel()), ("c:1:1:1:2", [], {}))

    def kette_vorbereiten(self):
        with open(self.sperre, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "notes": {"A.md": {"gesetzt": ["S"], "gesperrt": ["X"]},
                                               "B.md": {"gesetzt": [], "gesperrt": ["Y"]}}}, fh)
        z = Zustand(RUHE)
        z.uhr = "c:1:1:1:5"
        z.speichern(self.zpfad)
        # Netto-Folge wie von auswerten: B->C vor A->B
        return Paket("c:1:1:1:9", {}, [Ereignis("umbenennung", "C.md", "B.md"),
                                        Ereignis("umbenennung", "B.md", "A.md")])

    def sperrnotizen(self):
        return json.loads(Path(self.sperre).read_text(encoding="utf-8"))["notes"]

    def test_kette_umbenennungen_wiederholbar_nach_abbruch(self):
        """Fix-Runde 1 (Critical): Abbruch an jeder Stelle, dann dasselbe Paket erneut: Sperrdatei wie nach
        einer einzigen erfolgreichen Anwendung."""
        soll = {"B.md": {"gesetzt": ["S"], "gesperrt": ["X"]}, "C.md": {"gesetzt": [], "gesperrt": ["Y"]}}
        paket = self.kette_vorbereiten()
        waechter.anwenden(paket, self.vault, self.laden(), self.zpfad, 10.0, lambda s: None)
        self.assertEqual(self.sperrnotizen(), soll)   # einmalige Anwendung
        echt_umbenennen = vk.sperre_umbenennen

        def scheitert_bei(n):
            zaehler = [0]

            def umbenennen(alt, neu, sperre_pfad=None):
                zaehler[0] += 1
                return False if zaehler[0] == n else echt_umbenennen(alt, neu, sperre_pfad)
            return mock.patch.object(vk, "sperre_umbenennen", umbenennen)
        abbrueche = {
            "vor dem Vermerk": [mock.patch.object(waechter, "_vermerk_schreiben", side_effect=OSError("voll"))],
            "vor der ersten Uebertragung": [scheitert_bei(1)],
            "zwischen den Uebertragungen": [scheitert_bei(2)],
            "beim Speichern": [mock.patch.object(Zustand, "speichern", side_effect=OSError("voll"))],
            "zwischen, dann beim Speichern": [scheitert_bei(2),
                                              mock.patch.object(Zustand, "speichern", side_effect=OSError("voll"))],
        }
        for name, folge in abbrueche.items():
            with self.subTest(name):
                paket = self.kette_vorbereiten()
                for abbruch in folge:
                    with abbruch, self.assertRaises((waechter.DienstFehler, OSError)):
                        waechter.anwenden(paket, self.vault, self.laden(), self.zpfad, 10.0, lambda s: None)
                    self.assertEqual(self.laden().uhr, "c:1:1:1:5")
                waechter.anwenden(paket, self.vault, self.laden(), self.zpfad, 10.0, lambda s: None)
                self.assertEqual(self.sperrnotizen(), soll)
                self.assertEqual(self.laden().uhr, "c:1:1:1:9")
                self.assertFalse((self.ordner / waechter.VERMERK).exists())

    def test_wiederanlauf_mit_anderem_paket_setzt_auf_ausgangsstand_zurueck(self):
        """Kommt nach dem Abbruch ab derselben Uhr ein anderes Paket (weitere Aenderungen im Ausfall), gilt der
        Ausgangsstand plus die Umbenennungen des neuen Pakets."""
        paket = self.kette_vorbereiten()
        with mock.patch.object(Zustand, "speichern", side_effect=OSError("voll")), self.assertRaises(OSError):
            waechter.anwenden(paket, self.vault, self.laden(), self.zpfad, 10.0, lambda s: None)
        nur_a = Paket("c:1:1:1:12", {}, [Ereignis("umbenennung", "D.md", "A.md")])
        waechter.anwenden(nur_a, self.vault, self.laden(), self.zpfad, 10.0, lambda s: None)
        self.assertEqual(self.sperrnotizen(), {"B.md": {"gesetzt": [], "gesperrt": ["Y"]},
                                               "D.md": {"gesetzt": ["S"], "gesperrt": ["X"]}})

    def test_veralteter_vermerk_setzt_nicht_zurueck(self):
        """Fix-Runde 2: Abbruch nach erfolgreichem speichern (vor dem Entfernen des Vermerks), dann ein neues
        Paket ab der neuen Uhr: der Vermerk ist veraltet und wird ohne Ruecksetzen geloescht."""
        paket = self.kette_vorbereiten()
        with mock.patch.object(waechter, "_vermerk_entfernen", side_effect=RuntimeError("Abbruch")), \
                self.assertRaises(RuntimeError):
            waechter.anwenden(paket, self.vault, self.laden(), self.zpfad, 10.0, lambda s: None)
        self.assertEqual(self.laden().uhr, "c:1:1:1:9")
        self.assertTrue((self.ordner / waechter.VERMERK).exists())
        weiter = Paket("c:1:1:1:12", {}, [Ereignis("umbenennung", "E.md", "C.md")])
        waechter.anwenden(weiter, self.vault, self.laden(), self.zpfad, 20.0, lambda s: None)
        self.assertEqual(self.sperrnotizen(), {"B.md": {"gesetzt": ["S"], "gesperrt": ["X"]},
                                               "E.md": {"gesetzt": [], "gesperrt": ["Y"]}})
        self.assertFalse((self.ordner / waechter.VERMERK).exists())
        # auch ein Paket ohne Umbenennung entfernt einen veralteten Vermerk, ohne die Sperren zu beruehren
        waechter._vermerk_schreiben(self.ordner / waechter.VERMERK,
                                    {"basis": "c:1:1:1:9", "vorher": {"B.md": None, "E.md": None}})
        waechter.anwenden(Paket("c:1:1:1:13", {}, []), self.vault, self.laden(), self.zpfad, 21.0, lambda s: None)
        self.assertEqual(sorted(self.sperrnotizen()), ["B.md", "E.md"])
        self.assertFalse((self.ordner / waechter.VERMERK).exists())

    def test_vermerk_exklusiv_atomar(self):
        ziel = self.ordner / waechter.VERMERK
        self.ordner.mkdir(parents=True)
        fremd = self.ordner / (waechter.VERMERK + ".tmp")
        fremd.write_text("fremd")
        echt = tempfile.mkstemp
        aufrufe = []

        def mkstemp(*a, **k):
            aufrufe.append(k.get("dir"))
            return echt(*a, **k)
        with mock.patch.object(tempfile, "mkstemp", mkstemp):
            waechter._vermerk_schreiben(ziel, {"basis": None, "vorher": {}})
        self.assertEqual([Path(d) for d in aufrufe], [self.ordner])
        self.assertEqual(fremd.read_text(), "fremd")
        self.assertEqual(json.loads(ziel.read_text()), {"basis": None, "vorher": {}})
        self.assertEqual(sorted(x.name for x in self.ordner.iterdir()), sorted([waechter.VERMERK, fremd.name]))

    def test_unvollstaendiger_bestand_weist_paket_zurueck(self):
        """Fix-Runde 2, Ruling Lead: Paket mit fehlendem size vor allen Seiteneffekten zurueckweisen (Exit 1,
        nichts gespeichert); der Wiederanlauf ab der letzten gueltigen Uhr uebertraegt A->D samt Sperre."""
        with open(self.sperre, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "notes": {"A.md": {"gesetzt": [], "gesperrt": ["Kappa"]}}}, fh)
        a = self.stand("A.md")
        z = Zustand(RUHE)
        z.uhr = "c:1:1:1:5"
        z.bestand = {"A.md": a}
        z.speichern(self.zpfad)
        vorher, sperre_vorher = self.zpfad.read_bytes(), Path(self.sperre).read_bytes()
        os.rename(os.path.join(self.vault, "A.md"), os.path.join(self.vault, "D.md"))
        d = self.stand("D.md")
        mangelhaft = Paket("c:1:1:1:7", {"D.md": {k: v for k, v in d.items() if k != "size"}},
                           [Ereignis("umbenennung", "D.md", "A.md")])
        wm = FakeWatchman(self.uhr, schritte=[(10, lambda: mangelhaft)], ende=500)
        self.assertEqual(self.starte(wm), 1)
        self.assertTrue(any("Fehler" in s and "unvollstaendig" in s for s in self.logs()), self.logs())
        self.assertEqual(self.zpfad.read_bytes(), vorher)
        self.assertEqual(Path(self.sperre).read_bytes(), sperre_vorher)
        self.assertEqual(self.laden().bestand, {"A.md": a})
        # Wiederanlauf: Watchman liefert ab der gueltigen Uhr das vollstaendige Paket A->D
        gueltig = Paket("c:1:1:1:8", {"D.md": d}, [Ereignis("umbenennung", "D.md", "A.md")])
        wm2 = FakeWatchman(self.uhr, start_paket=gueltig, ende=self.uhr.t + 1)
        self.assertEqual(self.starte(wm2), 0)
        self.assertEqual(wm2.start_args, ("c:1:1:1:5", {"A.md": a}))
        neu = self.laden()
        self.assertEqual((neu.uhr, neu.bestand), ("c:1:1:1:8", {"D.md": d}))
        notizen = self.sperrnotizen()
        self.assertNotIn("A.md", notizen)
        self.assertEqual(notizen["D.md"]["gesperrt"], ["Kappa"])

    def test_fehlgeschlagene_umbenennung_schreibt_uhr_nicht_fort(self):
        alt = Zustand(RUHE)
        alt.uhr = "c:1:1:1:5"
        alt.bestand = {"A.md": self.stand("A.md")}
        alt.speichern(self.zpfad)
        vorher = self.zpfad.read_bytes()
        os.rename(os.path.join(self.vault, "A.md"), os.path.join(self.vault, "B.md"))
        paket = Paket("c:1:1:1:9", {"B.md": self.stand("B.md")}, [Ereignis("umbenennung", "B.md", "A.md")])
        wm = FakeWatchman(self.uhr, schritte=[(10, lambda: paket)], ende=500)
        with mock.patch.object(vk, "sperre_umbenennen", return_value=False):
            code = self.starte(wm)
        self.assertEqual(code, 1)
        self.assertTrue(any("Fehler" in s for s in self.logs()))
        self.assertEqual(self.zpfad.read_bytes(), vorher)
        neu = self.laden()
        self.assertEqual(neu.uhr, "c:1:1:1:5")
        self.assertEqual(list(neu.bestand), ["A.md"])
        self.assertTrue(wm.geschlossen)
        # Wiederanlauf: dasselbe Paket kommt erneut, nun mit erfolgreicher Uebertragung
        wm2 = FakeWatchman(self.uhr, schritte=[(20, lambda: paket)], ende=30)
        self.assertEqual(self.starte(wm2), 0)
        self.assertEqual(wm2.start_args[0], "c:1:1:1:5")
        neu = self.laden()
        self.assertEqual((neu.uhr, list(neu.bestand)), ("c:1:1:1:9", ["B.md"]))
        self.assertEqual(neu.faellig(10 ** 6), ["B.md"])

    def test_drei_minuten_schreiben(self):
        aufrufe = []

        def verarbeiten(vault, rel, zustand, jetzt, log):
            aufrufe.append((rel, jetzt()))
            zustand.erledigt(rel)
            log("verarbeitet %s" % rel)
        self.patch(wl, "verarbeiten", verarbeiten)
        schritte = [(t, self.aenderung("A.md")) for t in (0, 30, 60, 90, 120, 150, 180)]
        stichproben = []
        for t in (179.9, 250, 299, 299.999):
            schritte.append((t, lambda t=t: stichproben.append((t, len(aufrufe))) and None))
        wm = FakeWatchman(self.uhr, schritte=schritte, ende=400)
        self.assertEqual(self.starte(wm), 0)
        self.assertEqual([n for _, n in stichproben], [0, 0, 0, 0])
        self.assertEqual(aufrufe, [("A.md", 300.0)])
        self.assertEqual(sum("verarbeitet" in s for s in self.logs()), 1)
        # Nachbarstapel: ein Lauf mit der Kopie, Bestaetigung im Hauptthread, Start in Unix-Sekunden gesichert
        self.assertEqual(len(self.stapel_laeufe), 1)
        neu = self.laden()
        self.assertEqual(neu.stapel(), {})
        self.assertEqual(neu.letzter_index, 300.0)

    def test_pakete_vor_faelligen_auftraegen(self):
        aufrufe = []

        def verarbeiten(vault, rel, zustand, jetzt, log):
            aufrufe.append((rel, jetzt()))
            zustand.erledigt(rel)
        self.patch(wl, "verarbeiten", verarbeiten)
        self.schreibe("B.md", "Zweite Notiz.\n")
        # A faellig bei 120; genau dann liegen zwei Pakete an, das zweite aendert A erneut
        wm = FakeWatchman(self.uhr, schritte=[(0, self.aenderung("A.md")), (120, self.aenderung("B.md")),
                                              (120, self.aenderung("A.md"))], ende=300)
        self.assertEqual(self.starte(wm), 0)
        self.assertEqual(aufrufe, [("A.md", 240.0), ("B.md", 240.0)])

    def test_eigenes_ereignis_genau_einmal(self):
        neu_text = b"Erste Notiz mit [[Kappa]].\n"

        def link_einzeln(vault, rel, sperre_pfad=None, erwartet=None):
            Path(vault, rel).write_bytes(neu_text)
            return vk.LinkErgebnis(vk.GESCHRIEBEN, [{"link": "Kappa"}], None,
                                   hashlib.sha256(neu_text).hexdigest(), False)
        self.patch(vk, "link_einzeln", link_einzeln)
        wm = FakeWatchman(self.uhr, schritte=[(10, self.aenderung("A.md")), (131, self.aenderung("A.md"))],
                          ende=1000)
        self.assertEqual(self.starte(wm), 0)
        logs = self.logs()
        self.assertEqual(sum("eigenes Ereignis" in s for s in logs), 1, logs)
        self.assertEqual(sum("verarbeitet" in s for s in logs), 1, logs)
        z = self.laden()
        self.assertEqual(z.faellig(1000), [])

    def test_index_takt_wechsel_steuert_start_und_budget(self):
        for alt, neu in ((600, 1200), (1200, 600)):
            with self.subTest(alt=alt, neu=neu):
                self.einst_waechter({"index_takt": alt})
                z = Zustand(RUHE)
                z.erledigt("A.md")
                z.letzter_index = 100
                dienst = waechter._Dienst(self.vault, waechter.nb.einstellungen_laden(), z,
                                          self.zpfad, None, mock.Mock())
                self.addCleanup(dienst.schliessen)
                self.einst_waechter({"index_takt": neu})
                with mock.patch.object(dienst.arbeiter, "submit") as start:
                    self.uhr.t = 701
                    dienst._stapel_starten()
                    self.assertEqual(start.called, neu == 600)
                    if neu == 1200:
                        self.uhr.t = 1300
                        dienst._stapel_starten()
                    self.assertEqual(start.call_count, 1)
                    self.assertEqual(start.call_args.args[3]["waechter"]["index_takt"], neu)

    def test_stapel_blockiert_keine_ereignisse(self):
        freigabe = threading.Event()
        self.addCleanup(freigabe.set)
        gestartet = threading.Event()
        zaehler = {"aktiv": 0, "max": 0, "starts": 0}
        sperre = threading.Lock()
        zeitablauf, aktiv_bei_b = [], []

        def lauf(vault, offen, einst, log, uhr=time.monotonic, halt=None):
            with sperre:
                zaehler["starts"] += 1
                zaehler["aktiv"] += 1
                zaehler["max"] = max(zaehler["max"], zaehler["aktiv"])
            gestartet.set()
            try:
                if not freigabe.wait(5):
                    zeitablauf.append("Freigabe nie erteilt: Stapel blockierte den Hauptthread")
            finally:
                with sperre:
                    zaehler["aktiv"] -= 1
            return wst.StapelErgebnis(dict(offen), 0)
        self.patch(wst, "lauf", lauf)

        def verarbeiten(vault, rel, zustand, jetzt, log):
            zustand.erledigt(rel)
            log("verarbeitet %s" % rel)
        self.patch(wl, "verarbeiten", verarbeiten)
        self.schreibe("B.md", "Zweite Notiz.\n")

        def freigeben():
            freigabe.set()
            time.sleep(0.2)
        # A faellig bei 120, Stapel startet und haengt; B aendert sich bei 800 (faellig 920), weiterer Takt ab 720
        b_aendern = self.aenderung("B.md")

        def b_eingang():   # B kommt an, waehrend der Arbeiter tatsaechlich laeuft
            gestartet.wait(5)
            with sperre:
                aktiv_bei_b.append(zaehler["aktiv"])
            return b_aendern()
        wm = FakeWatchman(self.uhr, schritte=[(0, self.aenderung("A.md")), (800, b_eingang),
                                              (890, freigeben)], ende=900)
        self.assertEqual(self.starte(wm), 0)
        gleichzeitig_maximal = zaehler["max"]
        indexstarts = zaehler["starts"]
        z = self.laden()
        self.assertEqual(zeitablauf, [])
        self.assertEqual(aktiv_bei_b, [1])
        self.assertEqual(gleichzeitig_maximal, 1)
        self.assertIn("B.md", z.faellig(1000))
        self.assertEqual(indexstarts, 1)

    def test_ausfall_waehrend_ruhezeit(self):
        aufrufe = []

        def verarbeiten(vault, rel, zustand, jetzt, log):
            aufrufe.append((rel, jetzt()))
            zustand.erledigt(rel)
            log("verarbeitet %s" % rel)
        self.patch(wl, "verarbeiten", verarbeiten)
        wm = FakeWatchman(self.uhr, schritte=[(10, self.aenderung("A.md"))], ende=60)
        self.assertEqual(self.starte(wm), 0)
        self.assertEqual(aufrufe, [])
        gespeichert = self.laden()
        self.assertEqual(gespeichert.faellig(130), ["A.md"])
        # Ausfall bis 500, in der Zeit kam B dazu; der Start liefert die Aenderung seit der Uhr
        self.uhr.t = 500.0
        self.schreibe("B.md", "Waehrend des Ausfalls.\n")
        start = Paket("c:1:1:1:600", {"A.md": self.stand("A.md"), "B.md": self.stand("B.md")},
                      [Ereignis("aenderung", "B.md")])
        wm2 = FakeWatchman(self.uhr, start_paket=start, ende=700)
        self.assertEqual(self.starte(wm2), 0)
        self.assertEqual(wm2.start_args[0], gespeichert.uhr)
        self.assertEqual(aufrufe, [("A.md", 500.0), ("B.md", 620.0)])

    def test_verbindung_abgebrochen(self):
        def abbruch():
            raise WatchmanFehler("Watchman-Verbindung beendet (EOF)")
        wm = FakeWatchman(self.uhr, schritte=[(10, self.aenderung("A.md", uhr="c:1:1:1:%d")), (20, abbruch)],
                          ende=1000)
        code = self.starte(wm)
        self.assertEqual(code, 1)
        self.assertTrue(any("Fehler" in s and "EOF" in s for s in self.logs()), self.logs())
        self.assertNotIn("Traceback", self.stderr)
        self.assertTrue(wm.geschlossen)
        z = self.laden()
        uhr = z.uhr
        self.assertEqual(z.faellig(130), ["A.md"])
        # Fortsetzung ab der gespeicherten Uhr
        wm2 = FakeWatchman(self.uhr, ende=200)
        self.assertEqual(self.starte(wm2), 0)
        self.assertEqual(wm2.start_args[0], uhr)

    def test_fehlerhaftes_zustandsjson(self):
        gut = {"dev": 1, "ino": 2, "mtime_ns": 3, "size": 4}
        faelle = {
            "kein JSON": b"{kaputt",
            "fehlendes Feld": None,
            "Bestand ohne size": {"A.md": {"dev": 1, "ino": 2, "mtime_ns": 3}},
            "Bestand mit bool": {"A.md": dict(gut, size=True)},
            "Bestand mit Text": {"A.md": dict(gut, ino="2")},
        }
        for name, wert in faelle.items():
            with self.subTest(name):
                self.ordner.mkdir(parents=True, exist_ok=True)
                if isinstance(wert, bytes):
                    self.zpfad.write_bytes(wert)
                elif wert is None:
                    self.zpfad.write_text(json.dumps({"version": 1}), encoding="utf-8")
                else:
                    z = Zustand(RUHE)
                    z.uhr = "c:1:1:1:1"
                    z.bestand = wert
                    z.speichern(self.zpfad)
                vorher = self.zpfad.read_bytes()
                wm = FakeWatchman(self.uhr, ende=1)
                self.startfehler(self.starte(wm))
                self.assertEqual(wm.erzeugt, 0)
                self.assertTrue(any("zustand.json" in s for s in self.logs()), self.logs())
                self.assertEqual(self.zpfad.read_bytes(), vorher)
                self.logpfad.unlink()
        # Gegenstueck: vollstaendiger Eintrag startet
        z = Zustand(RUHE)
        z.uhr = "c:1:1:1:1"
        z.bestand = {"A.md": gut}
        z.speichern(self.zpfad)
        self.assertEqual(self.starte(FakeWatchman(self.uhr, ende=1)), 0)

    def test_sigterm_sichert_und_schliesst(self):
        z = Zustand(RUHE)
        z.uhr = "c:1:1:1:1"
        z.bestand = {"A.md": self.stand("A.md")}
        z.aenderung("A.md", None, -500)
        z.erledigt("A.md")   # offener Nachbarauftrag
        z.speichern(self.zpfad)
        freigabe = threading.Event()
        self.addCleanup(freigabe.set)
        gestartet = threading.Event()

        def lauf(vault, offen, einst, log, uhr=time.monotonic, halt=None):
            gestartet.set()
            freigabe.wait(5)
            return wst.StapelErgebnis(dict(offen), 0)
        self.patch(wst, "lauf", lauf)

        def sigterm():
            gestartet.wait(5)
            os.kill(os.getpid(), signal.SIGTERM)
        vorher = signal.getsignal(signal.SIGTERM)
        self.schreibe("B.md", "Zweite Notiz.\n")
        wm = FakeWatchman(self.uhr, schritte=[(10, self.aenderung("B.md")), (20, sigterm)], ende=10 ** 6)
        self.assertEqual(self.starte(wm), 0)
        self.assertIs(signal.getsignal(signal.SIGTERM), vorher)
        self.assertTrue(wm.geschlossen)
        self.assertTrue(any("beendet" in s for s in self.logs()), self.logs())
        neu = self.laden()
        self.assertEqual(neu.faellig(140), ["B.md"])
        self.assertIn("A.md", neu.stapel())   # unbestaetigt bleibt offen

    def test_sigterm_reicht_haltesignal_in_den_stapel(self):
        """Der Dienst reicht sein Haltesignal in den Stapel; SIGTERM beendet den laufenden Stapel vorzeitig,
        statt beim Beenden auf das Zeitbudget (bis index_takt) zu warten."""
        z = Zustand(RUHE)
        z.uhr = "c:1:1:1:1"
        z.bestand = {"A.md": self.stand("A.md")}
        z.aenderung("A.md", None, -500)
        z.erledigt("A.md")   # offener Nachbarauftrag
        z.speichern(self.zpfad)
        gestartet = threading.Event()
        erhalten = []

        def lauf(vault, offen, einst, log, uhr=time.monotonic, halt=None):
            erhalten.append(halt)
            gestartet.set()
            angehalten = halt is not None and halt.wait(5)
            return wst.StapelErgebnis({} if angehalten else dict(offen), len(offen) if angehalten else 0)
        self.patch(wst, "lauf", lauf)

        def sigterm():
            gestartet.wait(5)
            os.kill(os.getpid(), signal.SIGTERM)
        wm = FakeWatchman(self.uhr, schritte=[(20, sigterm)], ende=10 ** 6)
        self.assertEqual(self.starte(wm), 0)
        self.assertEqual(len(erhalten), 1)
        self.assertIs(erhalten[0], waechter._halt)
        self.assertIn("A.md", self.laden().stapel())   # vorzeitig beendet: Auftrag bleibt offen


# --- Gemeinsamer Bestand mit echter Watchman-Auswertung ---------------------------------------------------

class FakeTransport:
    """Transport fuer die echte Klasse ww.Watchman: Befehle und Subscription aus dem Wegwerf-Vault."""
    def __init__(self, vault, skript):
        self.vault = vault
        self.skript = skript
        self.tick = 1
        self.gemeldet = set()
        self.ohne = set()   # Felder, die Watchman nicht liefert

    def uhr(self):
        self.tick += 1
        return "c:1:2:3:%d" % self.tick

    def eintrag(self, rel):
        p = os.path.join(self.vault, rel)
        if not os.path.exists(p):
            return {"name": rel, "exists": False, "new": False, "type": "f"}
        e = dict(stand(p), name=rel, exists=True, new=False, type="f")
        return {k: v for k, v in e.items() if k not in self.ohne}

    def pdu(self, *rels):
        return {"subscription": ww.NAME, "clock": self.uhr(), "files": [self.eintrag(r) for r in rels]}

    def befehl(self, cmd, frist):
        if cmd[0] == "version":
            return {"version": "2026.10.26.00"}
        if cmd[0] == "watch-project":
            return {"watch": os.path.realpath(self.vault)}
        if cmd[0] == "query":
            namen = sorted(n for n in os.listdir(self.vault) if n.endswith(".md"))
            return {"clock": self.uhr(), "files": [self.eintrag(n) for n in namen],
                    "is_fresh_instance": "since" not in cmd[2]}
        raise AssertionError(cmd)

    def abonnieren(self, cmd):
        return FakeStrom(self)


class FakeStrom:
    def __init__(self, t):
        self.t = t
        self.bestaetigt = False

    def empfangen(self, frist):
        if not self.bestaetigt:
            self.bestaetigt = True
            return {"subscribe": ww.NAME, "clock": self.t.uhr()}
        for n in sorted(os.listdir(self.t.vault)):
            if n.startswith(ww.PROBE_PRAEFIX) and n not in self.t.gemeldet:
                self.t.gemeldet.add(n)
                return self.t.pdu(n)
        return self.t.skript.warten(frist)

    def schliessen(self):
        pass


class GemeinsamerBestand(Basis):
    def test_probe_aufraeumfehler_im_log(self):
        transport = FakeTransport(self.vault, Skript(self.uhr, ende=5))
        entfernen = os.unlink

        def verweigern(pfad, *args, **kwargs):
            if Path(pfad).name.startswith(ww.PROBE_PRAEFIX):
                raise PermissionError("unlink")
            return entfernen(pfad, *args, **kwargs)

        for frist in (waechter.PROBE_FRIST, 0):
            with self.subTest(frist=frist), mock.patch.object(waechter, "PROBE_FRIST", frist):
                vorher = set(os.listdir(self.vault))
                with mock.patch.object(os, "unlink", side_effect=verweigern):
                    self.assertEqual(self.starte(lambda vault: ww.Watchman(vault, transport=transport)), 1)
                name, = set(os.listdir(self.vault)) - vorher
                self.assertTrue(name.startswith(ww.PROBE_PRAEFIX))
                teile = ["Probedatei", "PermissionError", name]
                if frist == 0:
                    teile.append("Bereitschaftsprobe nach 0 s nicht bestaetigt")
                self.assertTrue(any(all(t in s for t in teile) for s in self.logs()), self.logs())

    def test_umbenennung_nach_abweichung_ohne_doppeltes_ereignis(self):
        with open(self.sperre, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "notes": {"A.md": {"gesetzt": [], "gesperrt": ["Kappa"]}}}, fh)
        self.uhr.t = 1000.0
        a = os.path.join(self.vault, "A.md")
        skript = Skript(self.uhr, ende=1140)
        transport = FakeTransport(self.vault, skript)

        def zweite():
            Path(a).write_text("Zweite, laengere Fassung.\n", encoding="utf-8")
            return transport.pdu("A.md")

        def dritte():   # Aenderung ohne zugestelltes Ereignis: waechter_link sieht die Abweichung zuerst
            Path(a).write_text("Dritte und noch deutlich laengere Fassung.\n", encoding="utf-8")

        def umbenennen():
            os.rename(a, os.path.join(self.vault, "B.md"))
            return transport.pdu("A.md", "B.md")
        skript.schritte = [(1005, zweite), (1100, dritte), (1130, umbenennen)]

        def fabrik(vault):
            return ww.Watchman(vault, transport=transport)
        self.assertEqual(self.starte(fabrik), 0)
        logs = self.logs()
        self.assertEqual(sum("geaendert seit Faelligkeit A.md" in s for s in logs), 1, logs)
        self.assertEqual(sum("umbenannt A.md -> B.md" in s for s in logs), 1, logs)
        self.assertFalse(any("B.md" in s and "eingereiht" in s for s in logs), logs)
        z = self.laden()
        self.assertEqual(z.bestand, {"B.md": self.stand("B.md")})
        self.assertEqual(z.faellig(10 ** 6), ["B.md"])
        sperre = json.loads(Path(self.sperre).read_text(encoding="utf-8"))["notes"]
        self.assertNotIn("A.md", sperre)
        self.assertEqual(sperre["B.md"]["gesperrt"], ["Kappa"])


class EchterEmpfang(Basis):
    def test_unvollstaendige_watchman_antwort_wird_zurueckgewiesen(self):
        skript = Skript(self.uhr, ende=5)
        transport = FakeTransport(self.vault, skript)
        transport.ohne = {"size"}

        def fabrik(vault):
            return ww.Watchman(vault, transport=transport)
        self.assertEqual(self.starte(fabrik), 1)
        self.assertFalse(self.zpfad.exists())
        self.assertFalse(any("bereit" in s for s in self.logs()), self.logs())
        transport.ohne = set()
        skript.ende = 10
        self.assertEqual(self.starte(fabrik), 0)   # Wiederanlauf mit vollstaendiger Antwort laeuft
        self.assertEqual(self.laden().bestand, {"A.md": self.stand("A.md")})

    def test_anliegendes_paket_vor_faelligem_auftrag_bei_frist_null(self):
        """Fix-Runde 1: echter Empfang (_Strom.empfangen) ueber eine Pipe. A ist schon faellig; ein Paket, das
        bereits im Eingang liegt (nicht im Puffer), muss vor dem Schreibauftrag gelesen werden."""
        aufrufe = []
        self.patch(wl, "verarbeiten", lambda vault, rel, z, jetzt, log: aufrufe.append(rel))
        self.patch(waechter, "KONTROLLE", 0.02)
        z = Zustand(RUHE)
        z.uhr = "c:1:2:3:1"
        z.bestand = {"A.md": self.stand("A.md")}
        z.aenderung("A.md", None, -1000)   # faellig seit -880
        z.speichern(self.zpfad)
        lesen, schreiben = os.pipe()
        strom = ww._Strom.__new__(ww._Strom)
        strom._proc = types.SimpleNamespace(stdin=io.BytesIO(), stdout=os.fdopen(lesen, "rb", buffering=0),
                                            poll=lambda: 0)
        strom._puffer = b""
        self.addCleanup(lambda: os.close(schreiben))

        class Transport(FakeTransport):
            def abonnieren(self, cmd):
                os.write(schreiben, json.dumps({"subscribe": ww.NAME}).encode() + b"\n")
                return strom
        transport = Transport(self.vault, Skript(self.uhr))

        def fabrik(vault):
            w = ww.Watchman(vault, transport=transport)

            def probe(timeout=10.0):   # nach der Bestaetigung: Paket liegt im Eingang, nicht im Puffer
                self.schreibe("A.md", "Neu getippt, deutlich laenger.\n")
                os.write(schreiben, json.dumps(transport.pdu("A.md")).encode() + b"\n")
                return []
            w.probe = probe
            return w
        wecker = threading.Timer(0.3, waechter.anhalten)
        wecker.start()
        self.addCleanup(wecker.cancel)
        self.assertEqual(self.starte(fabrik), 0)
        self.assertEqual(aufrufe, [])
        self.assertEqual(self.laden().faellig(119), [])
        self.assertEqual(self.laden().faellig(120), ["A.md"])


if __name__ == "__main__":
    unittest.main()
