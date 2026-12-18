"""Tests fuer waechter_link.py (Einzelnotiz nachladen, verlinken, im Zustand melden).
Nur erfundene Daten in Wegwerf-Ordnern; brctl und iCloud-Platzhalter sind Gegenstuecke.

    python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts -p test_waechter_link.py -v
"""
import atexit
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Vorspann VOR dem Import: HOME und Einstellungsdateien zeigen in einen Wegwerf-Ordner.
_HOME = tempfile.mkdtemp(prefix="waechter-link-home-")
atexit.register(shutil.rmtree, _HOME, True)
os.environ["HOME"] = _HOME
os.environ["CLAUDE_SKILLS_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt.json")
os.environ["VERKNUEPFEN_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt-v.json")
os.environ["AUTO_LINK_SPERRE"] = os.path.join(_HOME, "sperre.json")
os.environ["AUTO_LINK_LOG"] = os.path.join(_HOME, "link.log")
os.environ["VERKNUEPFEN_TEST"] = "1"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verknuepfen as vk  # noqa: E402
import waechter_link as wl  # noqa: E402
from waechter_link import inhalts_hash, nachladen, verarbeiten  # noqa: E402
from waechter_zustand import Zustand  # noqa: E402

ENT = "04 Ressourcen/Entitäten"
KAPPA = ENT + "/Kappa.md"
REL = "01 Inbox/A.md"


def ent(typ, aliases="[]"):
    return f"---\ntags: [entitaet]\ntype: {typ}\naliases: {aliases}\n---\n# Notiz\n"


class Basis(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="waechter-link-vault-")
        self.addCleanup(shutil.rmtree, self.d, True)
        # die durch write_locked geschuetzte konfigurierte Vault-Wurzel ist ein ANDERER, fremder Pfad
        self.echt = tempfile.mkdtemp(prefix="konfigurierter-vault-", dir=_HOME)
        self.einst({"vault": self.echt})
        self.sperre = os.path.join(_HOME, "sperre-%s.json" % self.id())
        self.log = os.path.join(_HOME, "link-%s.log" % self.id())
        p = mock.patch.dict(os.environ, {"AUTO_LINK_SPERRE": self.sperre, "AUTO_LINK_LOG": self.log})
        p.start()
        self.addCleanup(p.stop)
        self.schreibe(KAPPA, ent("werkzeug"))
        self.logs = []

    def einst(self, werte):
        pfad = os.path.join(_HOME, "einst-%s.json" % self.id())
        with open(pfad, "w", encoding="utf-8") as fh:
            json.dump(werte, fh)
        p = mock.patch.dict(os.environ, {"CLAUDE_SKILLS_EINSTELLUNGEN": pfad})
        p.start()
        self.addCleanup(p.stop)

    def schreibe(self, rel, text):
        p = Path(self.d, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def zustand(self, rel=REL):
        z = Zustand(120)
        z.aenderung(rel, None, 0)
        return z


class Verarbeiten(Basis):
    def test_verarbeitet_und_merkt_eigenes_ereignis(self):
        self.schreibe(REL, "Kappa.\n")
        d, rel, z, logs = self.d, REL, self.zustand(), self.logs
        verarbeiten(d, rel, z, lambda: 120, logs.append)
        self.assertEqual(Path(d, rel).read_text(encoding="utf-8"), "[[Kappa]].\n")
        self.assertIn(rel, z.stapel())
        self.assertEqual(z.aenderung(rel, inhalts_hash(Path(d, rel)), 121), "eigenes Ereignis")
        self.assertEqual(z.faellig(300), [])
        self.assertEqual(sum("verarbeitet" in s for s in logs), 1)
        self.assertIn(rel, Path(os.environ["AUTO_LINK_LOG"]).read_text(encoding="utf-8"))
        self.assertIn(rel, z.stapel())   # P2: Nachbarauftrag bleibt nach dem eigenen Ereignis

    def test_fremder_hash_nach_schreibung_ist_fremd(self):
        self.schreibe(REL, "Kappa.\n")
        z = self.zustand()
        verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(z.aenderung(REL, "anderer-hash", 121), "eingereiht")

    def test_ohne_link_trotzdem_verarbeitet(self):
        p = self.schreibe(REL, "Nichts zu verlinken.\n")
        z = self.zustand()
        verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(p.read_text(encoding="utf-8"), "Nichts zu verlinken.\n")
        self.assertIn(REL, z.stapel())
        self.assertEqual(z.faellig(1000), [])
        self.assertEqual(sum("verarbeitet" in s for s in self.logs), 1)
        # keine Schreibgeneration: derselbe Hash gilt als fremd
        self.assertEqual(z.aenderung(REL, inhalts_hash(p), 121), "eingereiht")

    def test_verworfen_wird_neu_eingereiht(self):
        self.schreibe(REL, "Kappa.\n")
        z = self.zustand()
        erg = vk.LinkErgebnis("verworfen", [], "verworfen wegen Änderung", None, False)
        with mock.patch.object(vk, "link_einzeln", return_value=erg):
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(z.faellig(239), [])
        self.assertEqual(z.faellig(240), [REL])
        self.assertEqual(z.stapel(), {})

    def test_fehler_wird_neu_eingereiht_nach_status_nicht_text(self):
        self.schreibe(REL, "Kappa.\n")
        z = self.zustand()
        erg = vk.LinkErgebnis("fehler", [], "Sicherung unter /irgendwo/verworfen wegen Änderung", None, False)
        with mock.patch.object(vk, "link_einzeln", return_value=erg):
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(z.faellig(240), [REL])
        self.assertEqual(z.stapel(), {})
        self.assertFalse(any("verarbeitet" in s for s in self.logs))

    def test_belegte_sperre_wird_neu_eingereiht(self):
        p = self.schreibe(REL, "Kappa.\n")
        z = self.zustand()
        with mock.patch.object(vk, "_sperre_lock", return_value=vk.SPERRE_BELEGT):
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(p.read_text(encoding="utf-8"), "Kappa.\n")
        self.assertEqual(z.faellig(240), [REL])
        self.assertEqual(z.stapel(), {})

    def test_fehlt_im_link_kern_entfernt(self):
        self.schreibe(REL, "Kappa.\n")
        z = self.zustand()
        erg = vk.LinkErgebnis("fehlt", [], "Notiz nicht im Vault", None, False)
        with mock.patch.object(vk, "link_einzeln", return_value=erg):
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(z.faellig(10 ** 6), [])
        self.assertEqual(z.stapel(), {})

    def test_datei_waehrend_der_verarbeitung_geaendert_wird_verworfen(self):
        p = self.schreibe(REL, "Kappa.\n")
        z = self.zustand()
        orig = vk.lesestand

        def lesen_und_aendern(pfad):
            st = orig(pfad)
            p.write_text("Kappa und neu.\n", encoding="utf-8")
            return st
        with mock.patch.object(vk, "lesestand", side_effect=lesen_und_aendern):
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(p.read_text(encoding="utf-8"), "Kappa und neu.\n")
        self.assertEqual(z.faellig(240), [REL])
        self.assertEqual(z.stapel(), {})

    def test_dienst_und_kopie_bleiben_unberuehrt(self):
        self.einst({"vault": self.echt, "dienst_ordner": "02 Projekte/Dienst"})
        rels = ["02 Projekte/Dienst/N.md", "03 Bereiche/SDD-Ledger/N.md", "03 Bereiche/kopie alt/N.md",
                "memory/N.md"]
        for r in rels:
            self.schreibe(r, "Kappa.\n")
        with mock.patch.object(wl, "nachladen") as nl, mock.patch.object(vk, "link_einzeln") as le:
            for r in rels:
                z = self.zustand(r)
                verarbeiten(self.d, r, z, lambda: 120, self.logs.append)
                self.assertEqual(z.faellig(10 ** 6), [], r)
                self.assertEqual(z.stapel(), {}, r)
                self.assertEqual(Path(self.d, r).read_text(encoding="utf-8"), "Kappa.\n")
        nl.assert_not_called()
        le.assert_not_called()
        self.assertEqual(sum("ausgeschlossen" in s for s in self.logs), len(rels))

    # --- Fix-Runde 1 -------------------------------------------------------------------------

    def test_inhalts_hash_hat_das_format_des_link_ergebnisses(self):
        p = self.schreibe(REL, "Kappa.\n")
        ergebnisse = []
        orig = vk.link_einzeln

        def merken(*a, **k):
            erg = orig(*a, **k)
            ergebnisse.append(erg)
            return erg
        with mock.patch.object(vk, "link_einzeln", side_effect=merken):
            verarbeiten(self.d, REL, self.zustand(), lambda: 120, self.logs.append)
        self.assertEqual(ergebnisse[0].status, "geschrieben")
        self.assertEqual(inhalts_hash(p), ergebnisse[0].hash)

    def test_fremde_schreibung_direkt_nach_dem_tausch_gilt_nicht_als_eigen(self):
        # Befund 2: eigen() bekommt den Hash der vom Kern geschriebenen Fassung, nicht den spaeteren der Platte
        p = self.schreibe(REL, "Kappa.\n")
        z = self.zustand()
        orig = vk.link_einzeln

        def kern_dann_obsidian(*a, **k):
            erg = orig(*a, **k)
            p.write_text("Kappa und eigener Zusatz.\n", encoding="utf-8")
            return erg
        with mock.patch.object(vk, "link_einzeln", side_effect=kern_dann_obsidian):
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        fremd = hashlib.sha256("Kappa und eigener Zusatz.\n".encode()).hexdigest()
        self.assertEqual(z.aenderung(REL, fremd, 121), "eingereiht")
        self.assertEqual(z.faellig(241), [REL])

    def test_frische_aenderung_seit_letztem_ereignis_wird_nicht_verlinkt(self):
        # Befund 1: Obsidian speichert kurz vor der Faelligkeit, das Ereignis steht noch aus
        p = self.schreibe(REL, "Kappa, frisch getippt.\n")
        z = Zustand(120)
        z.aenderung(REL, hashlib.sha256(b"Kappa.\n").hexdigest(), 0)
        with mock.patch.object(vk, "link_einzeln") as link:
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        link.assert_not_called()
        self.assertEqual(p.read_text(encoding="utf-8"), "Kappa, frisch getippt.\n")
        self.assertEqual(z.faellig(239), [])
        self.assertEqual(z.faellig(240), [REL])
        self.assertEqual(z.stapel(), {})

    def test_stand_weicht_vom_bestand_ab_wird_nicht_verlinkt(self):
        p = self.schreibe(REL, "Kappa.\n")
        st = os.stat(p)
        z = self.zustand()
        z.bestand[REL] = {"dev": st.st_dev, "ino": st.st_ino, "mtime_ns": st.st_mtime_ns - 1,
                          "size": st.st_size}
        with mock.patch.object(vk, "link_einzeln") as link:
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        link.assert_not_called()
        self.assertEqual(z.faellig(240), [REL])

    def test_unveraenderte_notiz_mit_bekanntem_stand_wird_verlinkt(self):
        p = self.schreibe(REL, "Kappa.\n")
        st = os.stat(p)
        z = Zustand(120)
        z.aenderung(REL, hashlib.sha256(b"Kappa.\n").hexdigest(), 0)
        z.bestand[REL] = {"dev": st.st_dev, "ino": st.st_ino, "mtime_ns": st.st_mtime_ns,
                          "size": st.st_size}
        verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(p.read_text(encoding="utf-8"), "[[Kappa]].\n")
        self.assertIn(REL, z.stapel())

    # --- Fix-Runde 2 -------------------------------------------------------------------------

    def _zaehle_links(self):
        aufrufe = []
        orig = vk.link_einzeln

        def zaehlen(*a, **k):
            aufrufe.append(a[1])
            return orig(*a, **k)
        p = mock.patch.object(vk, "link_einzeln", side_effect=zaehlen)
        p.start()
        self.addCleanup(p.stop)
        return aufrufe

    def test_nachgeladener_platzhalter_wird_nach_voller_ruhezeit_einmal_verlinkt(self):
        # (a) hash None, Bestand kennt noch die alte Inode/mtime, kein Folgeereignis
        p = self.schreibe(REL, "Kappa.\n")
        st = os.stat(p)
        z = self.zustand()
        z.bestand[REL] = {"dev": st.st_dev, "ino": st.st_ino + 7, "mtime_ns": st.st_mtime_ns - 10 ** 9,
                          "size": st.st_size}
        aufrufe = self._zaehle_links()
        verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(aufrufe, [])
        self.assertEqual(z.faellig(239), [])
        self.assertEqual(z.faellig(240), [REL])
        verarbeiten(self.d, REL, z, lambda: 240, self.logs.append)
        self.assertEqual(aufrufe, [REL])
        self.assertEqual(p.read_text(encoding="utf-8"), "[[Kappa]].\n")
        self.assertEqual(z.faellig(10 ** 6), [])

    def test_veralteter_bestand_ist_keine_dauerschleife(self):
        # (b) Bestand wird beim ersten Abweichen auf den gelesenen Stand gesetzt
        p = self.schreibe(REL, "Kappa.\n")
        z = Zustand(120)
        z.aenderung(REL, "veralteter-hash", 0)
        z.bestand[REL] = {"dev": 1, "ino": 1, "mtime_ns": 1, "size": 1}
        aufrufe = self._zaehle_links()
        for t in (120, 240, 360):
            verarbeiten(self.d, REL, z, lambda t=t: t, self.logs.append)
            if aufrufe:
                break
        self.assertEqual(aufrufe, [REL])
        self.assertEqual(p.read_text(encoding="utf-8"), "[[Kappa]].\n")
        self.assertEqual(z.letzter_hash(REL), z.letzter_hash(REL))
        self.assertEqual(z.bestand[REL]["size"], len("Kappa.\n".encode()))

    def test_echte_aenderung_kurz_vor_faelligkeit_verschiebt_um_volle_ruhezeit(self):
        # (c)
        p = self.schreibe(REL, "Kappa, neu.\n")
        z = Zustand(120)
        z.aenderung(REL, hashlib.sha256(b"Kappa.\n").hexdigest(), 0)
        aufrufe = self._zaehle_links()
        verarbeiten(self.d, REL, z, lambda: 119.5, self.logs.append)
        self.assertEqual(aufrufe, [])
        self.assertEqual(z.faellig(239), [])
        self.assertEqual(z.faellig(239.5), [REL])
        self.assertEqual(z.letzter_hash(REL), hashlib.sha256("Kappa, neu.\n".encode()).hexdigest())
        verarbeiten(self.d, REL, z, lambda: 239.5, self.logs.append)
        self.assertEqual(aufrufe, [REL])

    def test_verarbeiten_hat_docstring(self):
        self.assertTrue(verarbeiten.__doc__)


class Platzhalter(Basis):
    """iCloud-Platzhalter: ist_platzhalter und Popen sind Gegenstuecke, kein echter brctl-Aufruf."""

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(wl._DOWNLOADS, clear=True))
        self.enterContext(mock.patch.dict(wl._ERSTVERSUCH, clear=True))
        self.platz = set()
        self.brctl_aufrufe = []
        self.gib_frei = False
        orig = vk.vl.ist_platzhalter

        self.alle = set()

        def ist_platzhalter(pfad):
            if str(pfad) in self.alle:
                return str(pfad) in self.platz
            return orig(pfad)

        def brctl(argv, **kwargs):
            pfad = argv[-1]
            self.brctl_aufrufe.append(pfad)
            if self.gib_frei:
                self.platz.discard(pfad)
            return mock.Mock(**{"poll.return_value": 0})

        for modul, ziel, ersatz in ((vk.vl, "ist_platzhalter", ist_platzhalter), (subprocess, "Popen", brctl)):
            p = mock.patch.object(modul, ziel, side_effect=ersatz)
            p.start()
            self.addCleanup(p.stop)
        # echtes brctl nie erreichbar machen
        p = mock.patch.object(vk.vl, "BRCTL", "/nicht/vorhanden/brctl")
        p.start()
        self.addCleanup(p.stop)

    def markiere(self, p):
        self.alle.add(str(p))
        self.platz.add(str(p))

    def mit_frist(self, frist):
        self.einst({"vault": self.echt, "icloud_frist": frist})

    def test_nachladen_bereit_ohne_brctl(self):
        p = self.schreibe(REL, "x\n")
        self.assertEqual(nachladen(p, 9), "bereit")
        self.assertEqual(self.brctl_aufrufe, [])

    def test_nachladen_platzhalter_wird_geladen(self):
        p = self.schreibe(REL, "x\n")
        self.markiere(p)
        self.gib_frei = True
        self.assertEqual(nachladen(p, 9), "warten")
        self.assertEqual(nachladen(p, 9), "bereit")
        self.assertEqual(self.brctl_aufrufe, [str(p)])

    def test_nachladen_unvollstaendig_oder_abgelehnt_ist_warten(self):
        p = self.schreibe(REL, "x\n")
        self.markiere(p)
        self.assertEqual(nachladen(p, 9), "warten")        # brctl kehrt zurueck, Datei bleibt Platzhalter
        with mock.patch.object(subprocess, "Popen", side_effect=PermissionError()):
            self.assertEqual(nachladen(p, 9), "warten")

    def test_nachladen_frist_null_kein_download(self):
        p = self.schreibe(REL, "x\n")
        self.markiere(p)
        self.assertEqual(nachladen(p, 0), "warten")
        self.assertEqual(self.brctl_aufrufe, [])

    def test_nachladen_fehlt(self):
        self.assertEqual(nachladen(Path(self.d, "gibt/es/nicht.md"), 9), "fehlt")
        p = self.schreibe(REL, "x\n")
        self.markiere(p)

        self.assertEqual(nachladen(p, 9), "warten")
        p.unlink()
        self.assertEqual(nachladen(p, 9), "fehlt")

    def test_inhalts_hash_platzhalter_none_ohne_download(self):
        p = self.schreibe(REL, "x\n")
        self.assertEqual(inhalts_hash(p), hashlib.sha256(b"x\n").hexdigest())
        self.markiere(p)
        self.assertIsNone(inhalts_hash(p))
        self.assertEqual(self.brctl_aufrufe, [])
        self.assertIsNone(inhalts_hash(Path(self.d, "fehlt.md")))

    def test_platzhalter_frist_neu_einreihen(self):
        self.mit_frist(9)
        p = self.schreibe(REL, "Kappa.\n")
        self.markiere(p)
        z = self.zustand()
        with mock.patch.object(vk, "link_einzeln") as link:
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
            # P7: kurze Wartezeit von 30 s statt voller Ruhezeit
            self.assertEqual(z.faellig(149), [])
            self.assertEqual(z.faellig(150), [REL])
            self.assertEqual(z.stapel(), {})
            link.assert_not_called()
            self.assertTrue(any("iCloud" in s for s in self.logs))
            self.assertEqual(self.brctl_aufrufe, [str(p)])
            # Frist abgelaufen: volle Ruhezeit, dann neuer Versuch ohne Watchman-Ereignis
            self.logs.clear()
            verarbeiten(self.d, REL, z, lambda: 150, self.logs.append)
            self.assertEqual(z.faellig(269), [])
            self.assertEqual(z.faellig(270), [REL])
            self.assertEqual(z.stapel(), {})
            link.assert_not_called()
            self.assertIn("iCloud-Frist abgelaufen %s: neu eingereiht" % REL, self.logs)
        for t in (270, 390):
            vorher = len(self.logs)
            verarbeiten(self.d, REL, z, lambda: t, self.logs.append)
            self.assertLessEqual(len(self.logs) - vorher, 1)
            self.assertEqual(z.faellig(t + 119), [])
            self.assertEqual(z.faellig(t + 120), [REL])
        self.assertEqual(self.brctl_aufrufe, [str(p)] * 3)
        self.assertEqual(sum("Frist abgelaufen" in s for s in self.logs), 1)
        self.platz.clear()
        verarbeiten(self.d, REL, z, lambda: 510, self.logs.append)
        self.assertEqual(p.read_text(), "[[Kappa]].\n")
        self.assertIn(REL, z.stapel())

    def test_kurze_ruhezeit_verkuerzt_wartezeit_nach_frist_nicht(self):
        self.mit_frist(9)
        p = self.schreibe(REL, "x")
        self.markiere(p)
        z = Zustand(5)
        z.aenderung(REL, None, 0)
        for t in (5, 35, 65):
            with self.subTest(zeit=t):
                verarbeiten(self.d, REL, z, lambda: t, self.logs.append)
                self.assertEqual(z.faellig(t + 29), [])
                self.assertEqual(z.faellig(t + 30), [REL])
        self.assertEqual(self.brctl_aufrufe, [str(p)] * 2)

    def test_erstversuch_entfaellt_bei_erfolg_und_fehlender_datei(self):
        self.mit_frist(60)
        for fehlt in (False, True):
            with self.subTest(fehlt=fehlt):
                p = self.schreibe(REL, "Kappa.\n")
                self.markiere(p)
                z = self.zustand()
                verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
                self.assertIn((self.d, REL), wl._ERSTVERSUCH)
                self.platz.clear()
                if fehlt:
                    p.unlink()
                verarbeiten(self.d, REL, z, lambda: 150, self.logs.append)
                self.assertNotIn((self.d, REL), wl._ERSTVERSUCH)
                self.assertEqual(z.faellig(10 ** 6), [])
                if fehlt:
                    self.assertIn("fehlt", self.logs[-1])
                else:
                    self.assertEqual(p.read_text(), "[[Kappa]].\n")

    def test_neue_aenderung_startet_frist_auch_bei_gleichem_hash(self):
        self.mit_frist(30)
        p = self.schreibe(REL, "x")
        self.markiere(p)
        z = self.zustand()
        for t in (120, 150, 270):
            verarbeiten(self.d, REL, z, lambda: t, self.logs.append)
        z.aenderung(REL, None, 271)
        verarbeiten(self.d, REL, z, lambda: 391, self.logs.append)
        self.assertEqual(self.brctl_aufrufe, [str(p)] * 3)
        self.assertEqual(z.faellig(420), [])
        self.assertEqual(z.faellig(421), [REL])
        verarbeiten(self.d, REL, z, lambda: 421, self.logs.append)
        self.assertEqual(sum("Frist abgelaufen" in s for s in self.logs), 2)

    def test_frist_null_nur_ein_uebergang_auch_bei_einstellungsfehler(self):
        self.mit_frist(0)
        p = self.schreibe(REL, "x")
        self.markiere(p)
        z = self.zustand()
        for t in (120, 240):
            verarbeiten(self.d, REL, z, lambda: t, self.logs.append)
        self.assertEqual(self.brctl_aufrufe, [])
        self.assertEqual(sum("Frist abgelaufen" in s for s in self.logs), 1)
        self.mit_frist("kaputt")
        self.logs.clear()
        verarbeiten(self.d, REL, z, lambda: 360, self.logs.append)
        self.assertEqual(self.brctl_aufrufe, [str(p)])
        self.assertEqual(len(self.logs), 1)
        self.assertIn("Warnung", self.logs[0])
        self.assertEqual(z.faellig(479), [])
        self.assertEqual(z.faellig(480), [REL])
        self.platz.clear()
        self.logs.clear()
        verarbeiten(self.d, REL, z, lambda: 480, self.logs.append)
        self.assertIn(REL, z.stapel())
        self.assertEqual(len(self.logs), 1)
        self.assertIn("Warnung", self.logs[0])
        self.assertIn("verarbeitet", self.logs[0])

    def test_frist_vor_download_pruefen(self):
        self.mit_frist(30)
        p = self.schreibe(REL, "Kappa.\n")
        self.markiere(p)
        z = self.zustand()
        for t in (120, 150):
            verarbeiten(self.d, REL, z, lambda: t, self.logs.append)
        self.assertEqual(len(self.brctl_aufrufe), 1)

    def test_frist_null_status_unbekannt_bleibt_offen(self):
        self.mit_frist(0)
        self.schreibe(REL, "Kappa.\n")
        z = self.zustand()
        with mock.patch.object(wl.os, "lstat", side_effect=PermissionError()):
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(z.faellig(240), [REL])
        self.assertFalse(any("iCloud-Frist" in s for s in self.logs))

    def test_download_asynchron_ein_prozess_je_pfad(self):
        p = self.schreibe(REL, "x\n")
        self.markiere(p)
        with mock.patch.object(subprocess, "Popen") as start:
            prozess = start.return_value
            prozess.poll.return_value = None
            for _ in range(2):
                self.assertEqual(nachladen(p, 9), "warten")
            self.assertEqual(start.call_count, 1)
            self.assertEqual(start.call_args.args[0], [vk.vl.BRCTL, "download", str(p)])
            prozess.wait.assert_not_called()
            prozess.communicate.assert_not_called()
            prozess.poll.return_value = 0
            self.assertEqual(nachladen(p, 9), "warten")
            self.assertEqual(start.call_count, 2)

    def test_download_frist_beendet_und_sammelt_auch_bei_fremdem_aufruf(self):
        p = self.schreibe(REL, "x")
        self.markiere(p)
        prozess = mock.Mock()
        prozess.poll.return_value = None
        with mock.patch("time.monotonic", return_value=100) as uhr, \
                mock.patch.object(subprocess, "Popen", return_value=prozess) as start:
            nachladen(p, 9)
            uhr.return_value += vk.vl.BRCTL_FRIST - 1
            nachladen(p, 9)
            prozess.terminate.assert_not_called()
            prozess.kill.assert_not_called()
            uhr.return_value += 1
            self.assertEqual(nachladen(Path(self.d, "fehlt.md"), 0), wl.FEHLT)
            prozess.terminate.assert_called_once_with()
            prozess.kill.assert_called_once_with()
            prozess.wait.assert_called_once()
            self.assertLess(prozess.method_calls.index(mock.call.terminate()),
                            prozess.method_calls.index(mock.call.kill()))
            self.assertFalse(wl._DOWNLOADS)
            nachladen(p, 9)
            self.assertEqual(start.call_count, 2)

    def test_download_abbruch_blockiert_nicht_bis_zum_prozessende(self):
        p = self.schreibe(REL, "x")
        self.markiere(p)
        prozess = mock.Mock(**{"poll.return_value": None})
        prozess.wait.side_effect = subprocess.TimeoutExpired("brctl", 0)
        with mock.patch("time.monotonic", return_value=100) as uhr, \
                mock.patch.object(subprocess, "Popen", return_value=prozess) as start:
            nachladen(p, 9)
            uhr.return_value += vk.vl.BRCTL_FRIST
            self.assertEqual(nachladen(p, 9), wl.WARTEN)
            self.assertIsNotNone(prozess.wait.call_args.kwargs["timeout"])
            self.assertEqual(start.call_count, 1)
            prozess.poll.return_value = -9
            nachladen(p, 0)
            self.assertFalse(wl._DOWNLOADS)

    def test_download_limit_vier_und_wiederholung_nach_wartezeit(self):
        self.mit_frist(600)
        pfade = [self.schreibe(f"{i}.md", "x") for i in range(4)]
        p = self.schreibe(REL, "x")
        self.markiere(p)
        z = self.zustand()
        prozesse = [mock.Mock(**{"poll.return_value": None}) for _ in range(5)]
        with mock.patch.object(subprocess, "Popen", side_effect=prozesse) as start:
            for anderer in pfade:
                self.markiere(anderer)
                nachladen(anderer, 9)
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
            self.assertEqual(start.call_count, 4)
            self.assertEqual(z.faellig(120 + wl.WARTEZEIT - 1), [])
            self.assertEqual(z.faellig(120 + wl.WARTEZEIT), [REL])
            prozesse[2].poll.return_value = 0
            verarbeiten(self.d, REL, z, lambda: 120 + wl.WARTEZEIT, self.logs.append)
            self.assertEqual(start.call_count, 5)
            self.assertEqual(start.call_args.args[0][-1], str(p))
            prozesse[2].terminate.assert_not_called()

    def test_platzhalter_innerhalb_der_frist_wird_weiter_versucht(self):
        self.mit_frist(100)
        p = self.schreibe(REL, "Kappa.\n")
        self.markiere(p)
        z = self.zustand()
        verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        verarbeiten(self.d, REL, z, lambda: 150, self.logs.append)
        self.assertEqual(z.faellig(179), [])
        self.assertEqual(z.faellig(180), [REL])
        self.assertEqual(len(self.brctl_aufrufe), 2)
        # nach dem Laden wird verlinkt
        self.platz.clear()
        verarbeiten(self.d, REL, z, lambda: 180, self.logs.append)
        self.assertEqual(Path(self.d, REL).read_text(encoding="utf-8"), "[[Kappa]].\n")
        self.assertIn(REL, z.stapel())

    def test_frist_null_neu_einreihen_ohne_download(self):
        self.mit_frist(0)
        p = self.schreibe(REL, "Kappa.\n")
        self.markiere(p)
        z = self.zustand()
        verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        self.assertEqual(self.brctl_aufrufe, [])
        self.assertEqual(z.faellig(239), [])
        self.assertEqual(z.faellig(240), [REL])
        self.assertTrue(any("iCloud" in s for s in self.logs))

    def test_ungueltige_frist_einstellung_nimmt_vorgabe_mit_warnung(self):
        self.mit_frist("viel")
        p = self.schreibe(REL, "Kappa.\n")
        self.markiere(p)
        z = self.zustand()
        verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
        verarbeiten(self.d, REL, z, lambda: 120 + 599, self.logs.append)   # noch innerhalb 600 s
        self.assertEqual(z.faellig(120 + 599 + 29), [])
        self.assertEqual(z.faellig(120 + 599 + 30), [REL])
        self.assertTrue(any("Warnung" in s and "icloud_frist" in s for s in self.logs))

    def test_loeschung_waehrend_download(self):
        self.mit_frist(9)
        p = self.schreibe(REL, "Kappa.\n")
        self.markiere(p)
        z = self.zustand()

        with mock.patch.object(vk, "link_einzeln") as link:
            verarbeiten(self.d, REL, z, lambda: 120, self.logs.append)
            p.unlink()
            verarbeiten(self.d, REL, z, lambda: 150, self.logs.append)
        self.assertEqual(z.faellig(1000), [])
        self.assertEqual(z.stapel(), {})
        self.assertFalse(Path(self.d, REL).exists())
        link.assert_not_called()


if __name__ == "__main__":
    unittest.main()
