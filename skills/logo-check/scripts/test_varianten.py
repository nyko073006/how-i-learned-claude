"""Tests fuer varianten.py. Text-Tests brauchen nur die Standardbibliothek,
Bild-Tests Pillow (fehlt es, werden sie uebersprungen).

    python3 -I -m unittest discover -s ~/.claude/skills/logo-check/scripts
    ~/.claude/skills/logo-check/venv/bin/python -I -m unittest discover -s ~/.claude/skills/logo-check/scripts
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HIER = os.path.dirname(os.path.abspath(__file__))
SKRIPT = os.path.join(HIER, "varianten.py")
sys.path.insert(0, HIER)
import varianten as v  # noqa: E402

try:
    from PIL import Image, ImageDraw
    PILLOW = True
except ImportError:
    PILLOW = False


def aufruf(*argumente):
    return subprocess.run([sys.executable, "-I", SKRIPT, *argumente], capture_output=True, text=True)


class TextReste(unittest.TestCase):
    def test_tuer_verdeckt_ersten_buchstaben(self):
        # Der Fall aus dem Reel: ein Buchstabe vorn fehlt, ein anderes Wort bleibt.
        r = v.reste("Manus Haustechnik")
        self.assertIn("anus Haustechnik", r["von_links"])

    def test_mehrzeilig_jede_zeile_einzeln(self):
        r = v.reste("Manus|Haustechnik")
        self.assertIn("anus", r["von_links"])
        self.assertIn("Manus", r["woerter"])
        self.assertIn("Haustechnik", r["woerter"])

    def test_von_rechts(self):
        self.assertIn("Bau", v.reste("Bauer")["von_rechts"])

    def test_mitte_verdeckt_liest_zusammen(self):
        # "Pfosten" vor dem n: "Manus" wird "Maus"
        self.assertIn("Maus", v.reste("Manus")["mitte"])
        # mehr als MITTE_MAX Zeichen verschwinden nie in der Mitte
        self.assertNotIn("Ms", v.reste("Manus")["mitte"])

    def test_zusammengeschrieben_fuer_domain(self):
        self.assertEqual(["penisland"], v.reste("Pen Island")["zusammen"])
        self.assertEqual(["expertsexchange"], v.reste("Experts-Exchange")["zusammen"])

    def test_enge_laufweite(self):
        self.assertIn("dick", v.reste("click")["laufweite"])
        self.assertIn("bum", v.reste("burn")["laufweite"])

    def test_laufweite_liest_klein(self):
        # Verschmelzen gibt es nur in Kleinbuchstaben; der Name wird deshalb
        # klein gelesen, egal wie er eingegeben wurde (Versalien-Logo: Abschnitt entfaellt)
        self.assertIn("dick", v.reste("CLICK")["laufweite"])
        self.assertEqual([], v.reste("HAUS")["laufweite"])

    def test_rueckwaerts(self):
        self.assertIn("MURDER", v.reste("REDRUM")["rueckwaerts"])

    def test_initialen(self):
        self.assertEqual(["SS"], v.reste("Sicherheit Service")["initialen"])
        self.assertEqual([], v.reste("Einwort")["initialen"])

    def test_keine_einbuchstabigen_reste(self):
        for werte in v.reste("Manus Haustechnik").values():
            for w in werte:
                self.assertGreaterEqual(len(w.replace(" ", "")), 2, w)

    def test_keine_doppelten(self):
        for werte in v.reste("Anna Nanna").values():
            self.assertEqual(len(werte), len(set(werte)))

    def test_leerer_name(self):
        with self.assertRaises(ValueError):
            v.reste(" | ")


class TextCodes(unittest.TestCase):
    def test_initialen_als_code(self):
        name = "Sicherheit Service"
        hinweise = v.codes(name, v.reste(name))
        self.assertTrue(any(h.startswith("SS:") and "Initialen" in h for h in hinweise), hinweise)

    def test_zahl_im_namen(self):
        hinweise = v.codes("Bau 88", v.reste("Bau 88"))
        self.assertTrue(any(h.startswith("88:") for h in hinweise), hinweise)

    def test_jahreszahl_nur_verdeckt(self):
        # 1988 ist als ganze Zahl kein Code; verdeckt eine Tuer die 19, bleibt 88 stehen
        hinweise = v.codes("Gegruendet 1988", v.reste("Gegruendet 1988"))
        self.assertEqual(["88: Von links verdeckt"], hinweise)

    def test_verdeckter_rest_als_code(self):
        # SSB-Bau: rechts verdeckt bleibt "SS" stehen
        hinweise = v.codes("SSB Bau", v.reste("SSB Bau"))
        self.assertTrue(any(h.startswith("SS:") for h in hinweise), hinweise)

    def test_harmloser_name(self):
        self.assertEqual([], v.codes("Gartenbau Lindner", v.reste("Gartenbau Lindner")))


class TextCli(unittest.TestCase):
    def test_bericht(self):
        lauf = aufruf("text", "Manus Haustechnik")
        self.assertEqual(0, lauf.returncode, lauf.stderr)
        self.assertIn("anus Haustechnik", lauf.stdout)
        self.assertIn("== Bekannte Codes ==", lauf.stdout)

    def test_json(self):
        lauf = aufruf("text", "Pen Island", "--json")
        self.assertEqual(0, lauf.returncode, lauf.stderr)
        daten = json.loads(lauf.stdout)
        self.assertEqual(["penisland"], daten["reste"]["zusammen"])

    def test_leerer_name_exit_2(self):
        lauf = aufruf("text", "x")
        self.assertEqual(2, lauf.returncode)
        self.assertIn("FEHLER", lauf.stderr)


@unittest.skipUnless(PILLOW, "Pillow fehlt")
class Bild(unittest.TestCase):
    def setUp(self):
        self.ordner = tempfile.mkdtemp(prefix="logo-check-test-")
        self.addCleanup(shutil.rmtree, self.ordner, True)

    def speichere(self, bild, name="logo.png"):
        pfad = os.path.join(self.ordner, name)
        bild.save(pfad)
        return pfad

    def test_maske_transparenz(self):
        bild = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        ImageDraw.Draw(bild).rectangle((0, 0, 49, 99), fill=(200, 30, 30, 255))
        self.assertAlmostEqual(0.5, v.vordergrund_anteil(v.maske(bild)), places=2)

    def test_maske_hell_auf_dunkel(self):
        # Hintergrund ist die Randfarbe, egal ob hell oder dunkel
        bild = Image.new("RGBA", (100, 100), (10, 10, 10, 255))
        ImageDraw.Draw(bild).rectangle((40, 40, 59, 59), fill=(255, 255, 255, 255))
        m = v.maske(bild)
        self.assertAlmostEqual(0.04, v.vordergrund_anteil(m), places=2)
        self.assertEqual(255, m.getpixel((50, 50)))
        self.assertEqual(0, m.getpixel((5, 5)))

    def test_silhouette_schwarz_auf_weiss(self):
        bild = Image.new("RGBA", (100, 100), (255, 255, 255, 255))
        ImageDraw.Draw(bild).rectangle((40, 40, 59, 59), fill=(0, 90, 200, 255))
        sil = v.silhouette(v.maske(bild))
        self.assertEqual((0, 0, 0), sil.getpixel((50, 50)))
        self.assertEqual((255, 255, 255), sil.getpixel((5, 5)))

    def test_lade_schneidet_leeren_rand_ab(self):
        # Prozente beim Verdecken sollen sich auf das Logo beziehen, nicht auf den Rand
        bild = Image.new("RGB", (500, 500), "white")
        ImageDraw.Draw(bild).rectangle((100, 200, 299, 249), fill="black")
        geladen = v.lade(self.speichere(bild))
        self.assertLess(abs(geladen.width - 216), 3)
        self.assertLess(abs(geladen.height - 66), 3)

    def test_verdecke_links_haelfte(self):
        bild = Image.new("RGB", (100, 50), "black")
        aus = v.verdecke(bild, links=0.5)
        self.assertEqual(v.ABDECKUNG, aus.getpixel((49, 25)))
        self.assertEqual((0, 0, 0), aus.getpixel((50, 25)))

    def test_verdecke_offene_jacke(self):
        bild = Image.new("RGB", (100, 50), "black")
        aus = v.verdecke(bild, rahmen=0.25)
        self.assertEqual(v.ABDECKUNG, aus.getpixel((10, 25)))
        self.assertEqual(v.ABDECKUNG, aus.getpixel((90, 25)))
        self.assertEqual((0, 0, 0), aus.getpixel((50, 25)))

    def test_zuschnitt_schneidet_breite_logos(self):
        breit = Image.new("RGB", (400, 100), "black")
        ImageDraw.Draw(breit).rectangle((0, 0, 99, 99), fill="red")  # Anfang des Schriftzugs
        kreis = v.zuschnitt(breit, "kreis")
        self.assertEqual((100, 100), kreis.size)
        self.assertNotIn((255, 0, 0), [kreis.getpixel((x, 50)) for x in range(100)])

    def test_kontaktboegen(self):
        bild = Image.new("RGBA", (300, 120), (255, 255, 255, 255))
        ImageDraw.Draw(bild).rectangle((20, 20, 280, 100), fill=(0, 0, 0, 255))
        pfad = self.speichere(bild)
        aus = os.path.join(self.ordner, "aus")
        lauf = aufruf("bild", pfad, "--aus", aus)
        self.assertEqual(0, lauf.returncode, lauf.stderr)
        formen = Image.open(os.path.join(aus, "formen.png"))
        verdecken = Image.open(os.path.join(aus, "verdecken.png"))
        breite = v.SPALTEN * v.KACHEL + (v.SPALTEN + 1) * v.RAND
        self.assertEqual(breite, formen.width)
        self.assertEqual(breite, verdecken.width)
        self.assertGreater(verdecken.height, formen.height)  # 16 gegen 12 Kacheln
        self.assertNotIn("WARNUNG", lauf.stdout)

    def test_zielordner_verraet_den_namen_nicht(self):
        # Der Sub-Agent fuer den frischen Blick bekommt die Pfade; der Dateiname
        # darf darin nicht stehen.
        bild = Image.new("RGB", (200, 100), "white")
        ImageDraw.Draw(bild).rectangle((20, 20, 180, 80), fill="black")
        pfad = self.speichere(bild, "geheimname.png")
        lauf = aufruf("bild", pfad)
        self.assertEqual(0, lauf.returncode, lauf.stderr)
        ordner = os.path.dirname(lauf.stdout.splitlines()[0].split(": ", 1)[1])
        self.addCleanup(shutil.rmtree, ordner, True)
        self.assertNotIn("geheimname", lauf.stdout)

    def test_kachelzahl(self):
        bild = Image.new("RGBA", (200, 100), (255, 255, 255, 255))
        ImageDraw.Draw(bild).ellipse((20, 10, 180, 90), fill=(0, 0, 0, 255))
        self.assertEqual(12, len(v.varianten_formen(bild)))
        self.assertEqual(16, len(v.varianten_verdecken(bild)))

    def test_leeres_bild_warnt(self):
        pfad = self.speichere(Image.new("RGB", (100, 100), "white"))
        lauf = aufruf("bild", pfad, "--aus", os.path.join(self.ordner, "aus"))
        self.assertEqual(0, lauf.returncode, lauf.stderr)
        self.assertIn("WARNUNG Freistellung unsicher", lauf.stdout)

    def test_fehlende_datei_exit_2(self):
        lauf = aufruf("bild", os.path.join(self.ordner, "gibt-es-nicht.png"))
        self.assertEqual(2, lauf.returncode)
        self.assertIn("Datei fehlt", lauf.stderr)

    def test_svg_exit_2(self):
        pfad = os.path.join(self.ordner, "logo.svg")
        with open(pfad, "w") as f:
            f.write("<svg xmlns='http://www.w3.org/2000/svg'/>")
        lauf = aufruf("bild", pfad)
        self.assertEqual(2, lauf.returncode)
        self.assertIn("PNG", lauf.stderr)

    def test_kaputtes_bild_exit_2(self):
        pfad = os.path.join(self.ordner, "kaputt.png")
        with open(pfad, "w") as f:
            f.write("kein Bild")
        lauf = aufruf("bild", pfad)
        self.assertEqual(2, lauf.returncode)
        self.assertIn("nicht lesbar", lauf.stderr)


if __name__ == "__main__":
    unittest.main()
