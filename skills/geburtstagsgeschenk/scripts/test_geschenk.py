"""Tests: cd scripts && python3 -m unittest"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import geschenk as g

SEITE = "<!DOCTYPE html><title>x</title><script>let a = 1;</script>" + "<p>GEHEIMER INHALT</p>" * 40
NOTIZEN = "Titel: Testding\nStand: offen\nIdee"


def bauer(seite=SEITE, notizen=NOTIZEN, kosten=0.5):
    def rufen(ordner, auftrag, modell, budget):
        (ordner / "geschenk.html").write_text(seite, encoding="utf-8")
        (ordner / "notizen.md").write_text(notizen, encoding="utf-8")
        return kosten
    return rufen


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        env = {"GEBURTSTAGSGESCHENK_ORDNER": str(self.tmp / "ablage"), "CLAUDE_CONFIG_DIR": str(self.tmp / "claude"),
               "CLAUDE_SKILLS_EINSTELLUNGEN": str(self.tmp / "einstellungen.json"),
               "CLAUDE_CODE_REMOTE": "", g.IM_LAUF: ""}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        (self.tmp / "einstellungen.json").write_text(json.dumps({"repo_wurzeln": [str(self.tmp / "repos")]}))
        self.settings = self.tmp / "claude" / "settings.json"
        self.ablage = g.Ablage()
        self.starts = 0

    def starten(self):
        self.starts += 1

    def am(self, jahr, monat, tag):
        """Stellt date.today() und datetime.now() auf einen Tag, 12 Uhr."""
        class Tag(date):
            @classmethod
            def today(cls):
                return date(jahr, monat, tag)

        class Zeit(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(jahr, monat, tag, 12)
        for name, klasse in (("date", Tag), ("datetime", Zeit)):
            p = mock.patch.object(g, name, klasse)
            p.start()
            self.addCleanup(p.stop)

    def einrichten(self, geburtstag="14.05", projekte=True):
        return g.einrichten(self.ablage, geburtstag, str(self.tmp), "sonnet", 2.0, projekte, self.starten)

    def meta(self):
        return self.ablage.lies("meta")


class Krypto(unittest.TestCase):
    def test_hin_und_zurueck(self):
        k = b"k" * 32
        for klar in (b"", b"a", b"x" * 32, "ä€🎁".encode() * 999):
            self.assertEqual(g.entschluesseln(k, g.verschluesseln(k, klar)), klar)

    def test_falscher_schluessel_und_veraenderte_datei(self):
        blob = g.verschluesseln(b"k" * 32, b"hallo")
        for k, b in ((b"x" * 32, blob), (b"k" * 32, blob[:-1] + bytes([blob[-1] ^ 1])), (b"k" * 32, b"")):
            with self.assertRaises(g.Fehler):
                g.entschluesseln(k, b)


@unittest.skipUnless(shutil.which("node"), "node fehlt")
class Huelle(Basis):
    def test_javascript_entschluesselt_was_python_verschluesselt(self):
        self.am(2026, 12, 25)
        self.einrichten()
        seite = SEITE + "ä€🎁" * 5000
        g.bauen(self.ablage, bauer(seite))
        html = g.huelle_pfad(self.meta()).read_text(encoding="utf-8")
        daten = html[html.index("const DATEN"):html.index("const $ =")]
        krypto = html[html.index("// --- Entschlüsseln"):html.index("// --- Anzeige")]
        aus = "process.stdout.write(JSON.stringify(entschluesseln()))"
        p = subprocess.run(["node", "-"], input=daten + krypto + aus, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(json.loads(p.stdout or "null"), {"titel": "Testding", "html": seite, "laeufe": 1}, p.stderr)


class Datum(unittest.TestCase):
    def test_lesen(self):
        for t in ("14.05", "14.5.", "14. 05.", " 14.05.1990 "):
            self.assertEqual(g.geburtstag_lesen(t), (5, 14))
        self.assertEqual(g.geburtstag_lesen("29.02"), (2, 29))
        for t in ("31.02", "14.13", "14", "", "5/14", "morgen"):
            with self.assertRaises(g.Fehler, msg=t):
                g.geburtstag_lesen(t)

    def test_freigabe(self):
        heute = date(2026, 12, 25)
        self.assertEqual(g.freigabe_festlegen(heute, 5, 14), (date(2027, 5, 14), None))
        morgen = date(2026, 12, 26)
        self.assertEqual(g.freigabe_festlegen(heute, 12, 26), (date(2027, 12, 26), morgen))
        self.assertEqual(g.freigabe_festlegen(heute, 12, 25), (date(2027, 12, 25), heute))
        self.assertEqual(g.freigabe_festlegen(heute, 12, 24), (date(2027, 12, 24), None))

    def test_grenze_beim_vorlauf(self):
        heute = date(2026, 12, 25)
        knapp, genug = heute + timedelta(days=27), heute + timedelta(days=28)
        self.assertEqual(g.freigabe_festlegen(heute, knapp.month, knapp.day)[1], knapp)
        self.assertEqual(g.freigabe_festlegen(heute, genug.month, genug.day), (genug, None))

    def test_schalttag(self):
        self.assertEqual(g.naechster_geburtstag(date(2026, 12, 25), 2, 29), date(2027, 3, 1))
        self.assertEqual(g.naechster_geburtstag(date(2027, 12, 25), 2, 29), date(2028, 2, 29))


class Einrichten(Basis):
    def test_geburtstag_geht_nur_einmal(self):
        self.am(2026, 12, 25)
        self.assertIn("14.05.2027", self.einrichten())
        self.assertEqual(self.starts, 1)
        with self.assertRaisesRegex(g.Fehler, "nicht mehr ändern"):
            self.einrichten("26.12")
        self.assertEqual(self.meta()["geburtstag"], [5, 14])

    def test_leckeier(self):
        self.am(2026, 12, 25)
        self.assertTrue(self.einrichten("26.12").startswith("Leckeier, erst nächstes Jahr."))
        self.assertEqual(self.meta()["freigabe"], "2027-12-26")
        self.am(2026, 12, 26)
        self.assertIsNone(g.takt(self.ablage, self.starten))

    def test_nicht_in_der_cloud(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}), self.assertRaises(g.Fehler):
            self.einrichten()
        self.assertFalse(self.ablage.gibt_es())

    def test_vorhandene_html_bleibt(self):
        self.am(2026, 12, 25)
        (self.tmp / "Geburtstagsgeschenk-2027.html").write_text("alt")
        with self.assertRaises(g.Fehler):
            self.einrichten()
        self.assertFalse(self.settings.exists())

    def test_hook_laesst_andere_einstellungen_stehen(self):
        fremd = {"model": "opus", "hooks": {"SessionStart": [{"matcher": "startup", "hooks": [
            {"type": "command", "command": "echo hallo"}]}], "Stop": [{"hooks": []}]}}
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps(fremd))
        self.einrichten()
        neu = json.loads(self.settings.read_text())
        self.assertEqual(len(neu["hooks"]["SessionStart"]), 2)
        self.assertEqual(neu["hooks"]["SessionStart"][0], fremd["hooks"]["SessionStart"][0])
        self.assertIn("nicht mehr gebaut", g.aufhoeren(self.ablage))
        self.assertEqual(json.loads(self.settings.read_text()), fremd)
        self.assertEqual(self.einrichten(), "Hook wieder eingetragen.")
        self.assertEqual(self.einrichten(), "Ist schon eingerichtet.")

    def test_kaputte_settings_bleiben_unberuehrt(self):
        self.settings.parent.mkdir()
        self.settings.write_text("{kaputt")
        with self.assertRaises(g.Fehler):
            self.einrichten()
        self.assertEqual(self.settings.read_text(), "{kaputt")
        self.assertFalse(self.ablage.gibt_es())

    def test_hook_befehl_laeuft_und_bleibt_still(self):
        self.einrichten()
        befehl = json.loads(self.settings.read_text())["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        for b in (befehl, befehl.replace("geschenk.py", "geloescht.py")):
            p = subprocess.run(["sh", "-c", b], capture_output=True, text=True)
            self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))


class Bauen(Basis):
    def test_nichts_liegt_lesbar_herum(self):
        self.am(2026, 12, 25)
        self.einrichten()
        g.bauen(self.ablage, bauer())
        namen = sorted(p.name for p in self.ablage.ordner.iterdir())
        self.assertEqual(namen[0], ".schluessel")
        for n in namen[1:]:
            self.assertRegex(n, r"^[0-9a-f]{32}$")
        for pfad in list(self.ablage.ordner.iterdir()) + [g.huelle_pfad(self.meta())]:
            roh = pfad.read_bytes()
            for wort in (b"GEHEIM", b"Testding", b"Titel", b"geschenk.html"):
                self.assertNotIn(wort, roh, pfad)
        self.assertNotIn("Testding", g.status(self.ablage))
        self.assertIn("1 gelungen, 0 verworfen, zusammen 0.50 Dollar", g.status(self.ablage))

    def test_naechster_lauf_bekommt_die_dateien_wieder(self):
        self.am(2026, 12, 25)
        self.einrichten()
        g.bauen(self.ablage, bauer())
        gesehen = {}

        def rufen(ordner, auftrag, modell, budget):
            gesehen.update({p.name: p.read_text() for p in ordner.iterdir()}, auftrag=auftrag)
            return 0.1
        g.bauen(self.ablage, rufen)
        self.assertEqual(gesehen["geschenk.html"], SEITE)
        self.assertIn("Lauf 2.", gesehen["auftrag"])
        self.assertNotIn("{{", gesehen["auftrag"])

    def test_schlechter_lauf_ersetzt_den_guten_nicht(self):
        self.am(2026, 12, 25)
        self.einrichten()
        g.bauen(self.ablage, bauer())
        extern = SEITE + '<script src="https://cdn.example/x.js"></script>'
        for seite, notizen in ((SEITE, "ohne"), ("kurz", NOTIZEN), (extern, NOTIZEN)):
            g.bauen(self.ablage, bauer(seite, notizen))
            self.assertFalse(self.meta()["laeufe"][-1]["ok"])
            self.assertEqual(self.ablage.lies("inhalt")["dateien"]["geschenk.html"], SEITE)

    @unittest.skipUnless(shutil.which("node"), "node fehlt")
    def test_syntaxfehler_wird_verworfen(self):
        dateien = {"notizen.md": NOTIZEN, "geschenk.html": SEITE + "<script>let = ;</script>"}
        self.assertEqual(g.geschenk_pruefen(dateien), "Syntaxfehler im JavaScript")
        dateien["geschenk.html"] = SEITE + '<script type="application/json">{"a":1}</script>'
        self.assertIsNone(g.geschenk_pruefen(dateien))

    def test_wartezeiten(self):
        self.am(2026, 12, 25)
        self.einrichten()

        def kaputt(*_):
            raise g.Fehler("Limit")
        for rufen, tage in ((bauer(), 7), (kaputt, 1), (kaputt, 7), (bauer(), 7)):
            g.bauen(self.ablage, rufen)
            abstand = datetime.fromisoformat(self.meta()["naechster"]) - datetime(2026, 12, 25, 12)
            self.assertEqual(abstand.days, tage)
        self.assertFalse(self.ablage.pfad("sperre").exists())
        self.assertFalse(self.ablage.pfad("arbeit").exists())

    def test_zweiter_lauf_gleichzeitig_tut_nichts(self):
        self.einrichten()
        self.ablage.pfad("sperre").touch()
        g.bauen(self.ablage, lambda *_: self.fail("darf nicht laufen"))

    def test_am_geburtstag_wird_nicht_mehr_gebaut(self):
        self.am(2026, 12, 25)
        self.einrichten()
        self.am(2027, 5, 14)
        g.bauen(self.ablage, lambda *_: self.fail("darf nicht laufen"))

    def test_projekte_nur_eigene_commits(self):
        repo = self.tmp / "repos" / "meinprojekt"
        repo.mkdir(parents=True)

        def git(*a):
            subprocess.run(["git", "-C", str(repo)] + list(a), check=True, capture_output=True)
        git("init")
        git("config", "user.email", "ich@example.org")
        git("config", "user.name", "Ich")
        git("config", "commit.gpgsign", "false")
        git("commit", "--allow-empty", "-m", "Mein Titel")
        git("commit", "--allow-empty", "-m", "Fremder Titel", "--author", "Er <er@example.org>")
        self.assertEqual(g.projekte_der_woche(), "meinprojekt:\n  - Mein Titel")
        self.einrichten()
        for mit in (True, False):
            auftrag = g.auftrag_schreiben(dict(self.meta(), projekte=mit), self.ablage.lies("inhalt"), date.today())
            self.assertEqual("Mein Titel" in auftrag, mit)


class Takt(Basis):
    def test_hoechstens_ein_start_pro_woche(self):
        self.am(2026, 12, 25)
        self.einrichten()
        g.bauen(self.ablage, bauer())
        self.starts = 0
        for tag in range(25, 32):
            self.am(2026, 12, tag)
            g.takt(self.ablage, self.starten)
        self.assertEqual(self.starts, 0)
        self.am(2027, 1, 1)
        g.takt(self.ablage, self.starten)
        g.takt(self.ablage, self.starten)
        self.assertEqual(self.starts, 1)

    def test_fertig_und_im_lauf_startet_nichts(self):
        self.am(2026, 12, 25)
        self.einrichten()
        self.starts = 0
        self.am(2027, 1, 10)
        with mock.patch.dict(os.environ, {g.IM_LAUF: "1"}):
            g.takt(self.ablage, self.starten)
        g.bauen(self.ablage, bauer(notizen="Titel: T\nStand: fertig\n"))
        self.am(2027, 2, 10)
        g.takt(self.ablage, self.starten)
        self.assertEqual(self.starts, 0)
        self.assertIn("fertig", g.status(self.ablage))

    def test_geburtstag_und_neues_jahr(self):
        self.am(2026, 12, 25)
        self.einrichten()
        g.bauen(self.ablage, bauer())
        alt = g.huelle_pfad(self.meta())
        self.starts = 0

        self.am(2027, 5, 14)
        alt.unlink()                              # fehlt die Datei, schreibt der Geburtstag sie neu
        self.assertEqual(g.takt(self.ablage, self.starten), "Alles Gute zum Geburtstag! Dein Geschenk ist offen: %s" % alt)
        self.assertIsNone(g.takt(self.ablage, self.starten))
        self.assertTrue(alt.exists())
        self.assertEqual(self.starts, 0)

        vorher = alt.read_bytes()
        self.am(2027, 5, 15)
        self.assertIsNone(g.takt(self.ablage, self.starten))
        self.assertEqual(self.starts, 1)
        self.assertEqual(self.meta()["freigabe"], "2028-05-14")
        self.assertEqual(self.ablage.lies("inhalt"), {"dateien": {}, "frueher": ["Testding"]})
        self.assertEqual(alt.read_bytes(), vorher)
        self.assertTrue((self.tmp / "Geburtstagsgeschenk-2028.html").exists())

    def test_erst_wochen_nach_dem_geburtstag_wieder_da(self):
        self.am(2026, 12, 25)
        self.einrichten()
        self.am(2027, 7, 1)
        self.assertIn("nachträglich", g.takt(self.ablage, self.starten))
        self.assertIsNone(g.takt(self.ablage, self.starten))
        self.assertEqual(self.meta()["freigabe"], "2028-05-14")


if __name__ == "__main__":
    unittest.main()
