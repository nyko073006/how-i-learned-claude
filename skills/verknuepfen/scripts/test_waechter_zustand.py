"""Tests fuer waechter_zustand.py (Ruhezeit, Schreibgenerationen, offene Arbeit, dauerhafter Zustand).
Nur erfundene Pfade und Wegwerf-Ordner, keine echten Wartezeiten.

    python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts -p test_waechter_zustand.py -v
"""
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from waechter_zustand import Zustand  # noqa: E402


class Ruhezeit(unittest.TestCase):
    def test_ruhezeit_beginnt_bei_jeder_aenderung_neu(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        z.aenderung("A.md", "a", 90)
        self.assertEqual(z.faellig(120), [])
        self.assertEqual(z.faellig(209.999), [])
        self.assertEqual(z.faellig(210), ["A.md"])

    def test_faellige_nach_faelligkeit_und_pfad_sortiert(self):
        z = Zustand(120)
        z.aenderung("C.md", "c", 10)
        z.aenderung("B.md", "b", 0)
        z.aenderung("A.md", "a", 10)
        self.assertEqual(z.faellig(130), ["B.md", "A.md", "C.md"])
        self.assertEqual(z.faellig(125), ["B.md"])

    def test_faellig_entfernt_nichts(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        self.assertEqual(z.faellig(500), ["A.md"])
        self.assertEqual(z.faellig(500), ["A.md"])

    def test_gleicher_text_neue_inode_startet_ruhe_neu(self):
        # Pruefschwerpunkt 1: Obsidian speichert denselben Text erneut, die Ruhezeit beginnt erneut
        z = Zustand(120)
        z.aenderung("A.md", "x", 0)
        z.aenderung("A.md", "x", 100)
        self.assertEqual(z.faellig(219), [])
        self.assertEqual(z.faellig(220), ["A.md"])

    def test_ruhezeit_ungueltig(self):
        for wert in (-1, float("nan"), float("inf"), True, "120", None):
            with self.subTest(wert=wert), self.assertRaises(ValueError):
                Zustand(wert)


class LetzterHash(unittest.TestCase):
    def test_letzter_hash(self):
        z = Zustand(120)
        self.assertIsNone(z.letzter_hash("A.md"))
        z.aenderung("A.md", "a", 0)
        self.assertEqual(z.letzter_hash("A.md"), "a")
        z.aenderung("A.md", None, 5)
        self.assertIsNone(z.letzter_hash("A.md"))
        z.aenderung("A.md", "b", 6)
        z.loeschen("A.md")
        self.assertIsNone(z.letzter_hash("A.md"))


class Schreibgeneration(unittest.TestCase):
    def test_eigen_a_fremd_b_fremd_a(self):
        z = Zustand(120)
        z.eigen("A.md", "a", 100)
        self.assertEqual(z.aenderung("A.md", "a", 101), "eigenes Ereignis")
        self.assertEqual(z.aenderung("A.md", "b", 102), "eingereiht")
        self.assertEqual(z.aenderung("A.md", "a", 103), "eingereiht")
        self.assertEqual(z.faellig(223), ["A.md"])

    def test_fremd_vor_eigen_verbraucht_generation(self):
        z = Zustand(120)
        z.eigen("A.md", "a", 100)
        self.assertEqual(z.aenderung("A.md", "b", 101), "eingereiht")
        self.assertEqual(z.aenderung("A.md", "a", 102), "eingereiht")

    def test_abgelaufene_und_andere_generation(self):
        z = Zustand(120)
        z.eigen("A.md", "a", 100)
        self.assertEqual(z.aenderung("B.md", "a", 101), "eingereiht")
        self.assertEqual(z.aenderung("A.md", "a", 221), "eingereiht")

    def test_grenze_der_generation(self):
        z = Zustand(120)
        z.eigen("A.md", "a", 100)
        self.assertEqual(z.aenderung("A.md", "a", 219.999), "eigenes Ereignis")
        z.eigen("A.md", "a", 100)
        self.assertEqual(z.aenderung("A.md", "a", 220), "eingereiht")
        z.eigen("A.md", "a", 100)
        self.assertEqual(z.aenderung("A.md", "a", 100), "eigenes Ereignis")

    def test_uhr_zurueckgestellt_ist_fremd(self):
        # I4: Fenster zeit <= jetzt < zeit + ruhezeit; Ereignis vor der Schreibzeit ist fremd
        z = Zustand(120)
        z.eigen("A.md", "a", 100)
        self.assertEqual(z.aenderung("A.md", "a", 99.999), "eingereiht")
        self.assertEqual(z.faellig(219.998), [])
        self.assertEqual(z.faellig(219.999), ["A.md"])

    def test_genaue_grenze_gleich_fuer_generation_und_faelligkeit(self):
        # I4: Wo die Ruhe ablaeuft (faellig), ist die Schreibgeneration abgelaufen
        z = Zustand(120)
        z.aenderung("B.md", "b", 100)
        z.eigen("A.md", "a", 100)
        self.assertEqual(z.faellig(220), ["B.md"])
        self.assertEqual(z.aenderung("A.md", "a", 220), "eingereiht")
        z.eigen("C.md", "c", 100)
        self.assertEqual(z.faellig(219.999), [])
        self.assertEqual(z.aenderung("C.md", "c", 219.999), "eigenes Ereignis")

    def test_rundungsgrenze_unix_zeit(self):
        # I4: Bei Unix-Zeit rundet (jetzt - zeit) anders als (zeit + ruhezeit):
        # 1765800000.25 + 120.1 == 1765800120.35, aber 1765800120.35 - 1765800000.25 == 120.0999999...
        t, r = 1765800000.25, 120.1
        grenze = t + r
        z = Zustand(r)
        z.aenderung("B.md", "b", t)
        z.eigen("A.md", "a", t)
        self.assertEqual(z.faellig(grenze), ["B.md"])
        self.assertEqual(z.aenderung("A.md", "a", grenze), "eingereiht")
        z.eigen("C.md", "c", t)
        davor = math.nextafter(grenze, 0)
        self.assertEqual(z.faellig(davor), [])
        self.assertEqual(z.aenderung("C.md", "c", davor), "eigenes Ereignis")

    def test_riesige_zahl_ist_valueerror(self):
        with self.assertRaises(ValueError):
            Zustand(10 ** 400)

    def test_unbekannter_hash_ist_fremd(self):
        z = Zustand(120)
        z.eigen("A.md", "a", 100)
        self.assertEqual(z.aenderung("A.md", None, 101), "eingereiht")
        self.assertEqual(z.aenderung("A.md", "a", 102), "eingereiht")

    def test_eigenes_ereignis_reiht_nicht_ein(self):
        z = Zustand(120)
        z.eigen("A.md", "a", 100)
        z.aenderung("A.md", "a", 101)
        self.assertEqual(z.faellig(10_000), [])

    def test_p2_eigenes_ereignis_laesst_nachbarauftrag_und_nummer(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        z.erledigt("A.md")
        gen = z.stapel()["A.md"]
        z.eigen("A.md", "b", 130)
        self.assertEqual(z.aenderung("A.md", "b", 131), "eigenes Ereignis")
        self.assertEqual(z.stapel(), {"A.md": gen})
        z.bestaetigen("A.md", gen)
        self.assertEqual(z.stapel(), {})

    def test_p2_eigenes_ereignis_setzt_nur_ruhe_zurueck(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        z.erledigt("A.md")
        gen = z.stapel()["A.md"]
        z.neu_einreihen("A.md", 10)
        z.eigen("A.md", "b", 50)
        self.assertEqual(z.aenderung("A.md", "b", 60), "eigenes Ereignis")
        self.assertEqual(z.faellig(179), [])
        self.assertEqual(z.faellig(180), ["A.md"])
        self.assertEqual(z.stapel(), {"A.md": gen})
        # Die eigene Schreibung hat die Aenderungsnummer nicht erhoeht
        z.erledigt("A.md")
        self.assertEqual(z.stapel(), {"A.md": gen})


class OffeneArbeit(unittest.TestCase):
    def test_neue_aenderung_waehrend_stapel(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        z.erledigt("A.md")
        alt = z.stapel()["A.md"]
        z.aenderung("A.md", "b", 200)
        self.assertNotIn("A.md", z.stapel())
        z.erledigt("A.md")
        z.bestaetigen("A.md", alt)
        self.assertIn("A.md", z.stapel())
        self.assertNotEqual(z.stapel()["A.md"], alt)
        z.bestaetigen("A.md", z.stapel()["A.md"])
        self.assertEqual(z.stapel(), {})

    def test_loeschung_entfernt_beide_warteschlangen(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        z.erledigt("A.md")
        alt = z.stapel()["A.md"]
        z.aenderung("A.md", "b", 200)
        z.erledigt("A.md")
        z.bestaetigen("A.md", alt)
        self.assertIn("A.md", z.stapel())
        z.aenderung("A.md", "c", 300)
        z.loeschen("A.md")
        self.assertEqual(z.faellig(1000), [])
        self.assertEqual(z.stapel(), {})

    def test_loeschung_waehrend_ruhezeit_legt_nichts_an(self):
        # Pruefschwerpunkt 3
        z = Zustand(120)
        z.eigen("A.md", "a", 0)
        z.aenderung("A.md", "b", 1)
        z.loeschen("A.md")
        self.assertEqual(z.faellig(1000), [])
        self.assertEqual(z.stapel(), {})
        self.assertEqual(z.aenderung("A.md", "a", 2), "eingereiht")

    def test_nummern_nach_loeschen_nicht_wiederverwendet(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        z.erledigt("A.md")
        alt = z.stapel()["A.md"]
        z.loeschen("A.md")
        z.aenderung("A.md", "a", 10)
        z.erledigt("A.md")
        z.bestaetigen("A.md", alt)
        self.assertIn("A.md", z.stapel())

    def test_erledigt_entfernt_linkarbeit(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        z.aenderung("B.md", "b", 0)
        z.erledigt("A.md")
        self.assertEqual(z.faellig(1000), ["B.md"])
        self.assertEqual(list(z.stapel()), ["A.md"])

    def test_neu_einreihen_beginnt_neue_ruhe(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        self.assertEqual(z.faellig(120), ["A.md"])
        z.neu_einreihen("A.md", 130)
        self.assertEqual(z.faellig(249), [])
        self.assertEqual(z.faellig(250), ["A.md"])

    def test_bestaetigen_unbekannt_ohne_wirkung(self):
        z = Zustand(120)
        z.bestaetigen("X.md", 7)
        self.assertEqual(z.stapel(), {})

    def test_umbenennen_uebertraegt_arbeit(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        z.eigen("A.md", "a", 5)
        z.umbenennen("A.md", "B.md", 50)
        self.assertEqual(z.faellig(169), [])
        self.assertEqual(z.faellig(170), ["B.md"])
        self.assertEqual(z.aenderung("B.md", "a", 51), "eingereiht")
        self.assertEqual(z.aenderung("A.md", "a", 52), "eingereiht")

    def test_umbenennen_uebertraegt_nachbarauftrag(self):
        z = Zustand(120)
        z.aenderung("A.md", "a", 0)
        z.erledigt("A.md")
        gen = z.stapel()["A.md"]
        z.umbenennen("A.md", "B.md", 200)
        self.assertEqual(z.stapel(), {"B.md": gen})
        # Festlegung Fix-Runde 1 (I1): umbenennen startet fuer das Ziel immer eine neue Ruhezeit
        self.assertEqual(z.faellig(319), [])
        self.assertEqual(z.faellig(320), ["B.md"])
        z.bestaetigen("B.md", gen)
        self.assertEqual(z.stapel(), {})

    def test_umbenennen_ohne_offene_arbeit_startet_ruhe(self):
        z = Zustand(120)
        z.umbenennen("A.md", "B.md", 50)
        self.assertEqual(z.faellig(169), [])
        self.assertEqual(z.faellig(170), ["B.md"])
        self.assertEqual(z.stapel(), {})
        z.erledigt("B.md")
        self.assertIn("B.md", z.stapel())

    def test_umbenennen_ersetzt_ziel(self):
        z = Zustand(120)
        z.aenderung("B.md", "b", 0)
        z.erledigt("B.md")
        z.eigen("B.md", "b", 1)
        z.aenderung("A.md", "a", 0)
        z.umbenennen("A.md", "B.md", 10)
        self.assertEqual(z.stapel(), {})
        self.assertEqual(z.faellig(130), ["B.md"])
        self.assertEqual(z.aenderung("B.md", "b", 11), "eingereiht")


class Dauerhaft(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="waechter-zustand-test-")
        self.addCleanup(self._tmp.cleanup)
        self.ordner = Path(self._tmp.name)
        self.pfad = self.ordner / "zustand.json"

    def test_erststart_ohne_datei(self):
        z = Zustand.laden(self.pfad, 120)
        self.assertIsNone(z.uhr)
        self.assertEqual(z.bestand, {})
        self.assertIsNone(z.letzter_index)
        self.assertEqual(z.faellig(10_000), [])
        self.assertEqual(z.stapel(), {})

    def test_neustart_erhaelt_uhr_und_arbeit(self):
        alt = Zustand(120)
        alt.uhr = "c:1:2:3:4"
        alt.bestand = {"A.md": {"mtime": 1.5, "groesse": 3}}
        alt.letzter_index = 1765800000.25
        alt.aenderung("A.md", "a", 0)
        alt.eigen("C.md", "c", 20)
        alt.aenderung("B.md", "b", 0)
        alt.erledigt("B.md")
        alt.speichern(self.pfad)
        neu = Zustand.laden(self.pfad, 120)
        self.assertEqual(neu.uhr, "c:1:2:3:4")
        self.assertEqual(neu.bestand, {"A.md": {"mtime": 1.5, "groesse": 3}})
        self.assertEqual(neu.letzter_index, 1765800000.25)
        self.assertEqual(neu.faellig(119.999), [])
        self.assertEqual(neu.faellig(120), ["A.md"])
        self.assertEqual(neu.stapel(), alt.stapel())
        self.assertEqual(neu.aenderung("C.md", "c", 30), "eigenes Ereignis")
        # Nummern laufen nach dem Neustart weiter, nichts wird wiederverwendet
        neu.aenderung("B.md", "b", 40)
        neu.erledigt("B.md")
        self.assertGreater(neu.stapel()["B.md"], alt.stapel()["B.md"])

    def test_neustart_verwendet_neue_ruhezeit_fuer_generation(self):
        alt = Zustand(120)
        alt.eigen("C.md", "c", 0)
        alt.speichern(self.pfad)
        neu = Zustand.laden(self.pfad, 10)
        self.assertEqual(neu.aenderung("C.md", "c", 11), "eingereiht")

    def test_datei_ist_versioniertes_json(self):
        z = Zustand(120)
        z.uhr = "c:9"
        z.aenderung("A.md", "a", 0)
        z.speichern(self.pfad)
        daten = json.loads(self.pfad.read_text(encoding="utf-8"))
        self.assertEqual(daten["version"], 1)
        self.assertEqual(daten["uhr"], "c:9")
        self.assertEqual(sorted(p.name for p in self.ordner.iterdir()), ["zustand.json"])

    def test_defekter_zustand_ist_kein_erststart(self):
        self.pfad.write_text('{"version": 1, "uhr": ', encoding="utf-8")
        vorher = self.pfad.read_bytes()
        with self.assertRaises(ValueError):
            Zustand.laden(self.pfad, 120)
        self.assertEqual(self.pfad.read_bytes(), vorher)

    def test_nicht_unterstuetzte_oder_falsche_inhalte(self):
        gut = Zustand(120)
        gut.aenderung("A.md", "a", 0)
        gut.erledigt("A.md")
        gut.speichern(self.pfad)
        basis = json.loads(self.pfad.read_text(encoding="utf-8"))
        faelle = {
            "version 2": {"version": 2},
            "version fehlt": {"version": None},
            "version bool": {"version": True},
            "uhr zahl": {"uhr": 5},
            "bestand liste": {"bestand": []},
            "bestand wert": {"bestand": {"A.md": 1}},
            "index text": {"letzter_index": "x"},
            "index bool": {"letzter_index": True},
        }
        for name, aenderung in faelle.items():
            with self.subTest(name):
                daten = dict(basis, **aenderung)
                if aenderung.get("version", 1) is None:
                    del daten["version"]
                self.pfad.write_text(json.dumps(daten), encoding="utf-8")
                with self.assertRaises(ValueError):
                    Zustand.laden(self.pfad, 120)
        for text in ("[]", "null", '{"version": 1, "uhr": NaN}', "\xff"):
            with self.subTest(text=text):
                self.pfad.write_bytes(text.encode("latin-1"))
                with self.assertRaises(ValueError):
                    Zustand.laden(self.pfad, 120)

    def test_beschaedigte_warteschlangen(self):
        Zustand(120).speichern(self.pfad)
        basis = json.loads(self.pfad.read_text(encoding="utf-8"))
        schluessel_tabellen = [k for k, v in basis.items() if isinstance(v, dict) and k != "bestand"]
        self.assertTrue(schluessel_tabellen)
        for k in schluessel_tabellen:
            for falsch in ([], {"A.md": "x"}, {"A.md": None}):
                with self.subTest(feld=k, wert=falsch):
                    self.pfad.write_text(json.dumps(dict(basis, **{k: falsch})), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        Zustand.laden(self.pfad, 120)

    def _gespeichert(self):
        z = Zustand(120)
        z.uhr = "c:1"
        z.letzter_index = 5.0
        z.aenderung("A.md", "a", 0)
        z.erledigt("A.md")
        z.speichern(self.pfad)
        return json.loads(self.pfad.read_text(encoding="utf-8"))

    def test_fehlende_schluessel_sind_valueerror(self):
        # I3: fehlendes Feld ist kein null
        basis = self._gespeichert()
        for k in sorted(basis):
            with self.subTest(feld=k):
                daten = dict(basis)
                del daten[k]
                self.pfad.write_text(json.dumps(daten), encoding="utf-8")
                with self.assertRaises(ValueError):
                    Zustand.laden(self.pfad, 120)

    def test_explizites_null_bleibt_gueltig(self):
        basis = self._gespeichert()
        self.pfad.write_text(json.dumps(dict(basis, uhr=None, letzter_index=None)), encoding="utf-8")
        z = Zustand.laden(self.pfad, 120)
        self.assertIsNone(z.uhr)
        self.assertIsNone(z.letzter_index)
        self.assertEqual(z.stapel(), {"A.md": basis["nachbarauftraege"]["A.md"]})

    def test_ueberholter_nachbarauftrag_ist_valueerror(self):
        # I2: Nachbarauftrag muss zur aktuellen Aenderungsnummer desselben Pfads passen
        basis = self._gespeichert()
        nr = basis["aenderungsnummern"]["A.md"]
        faelle = {
            "alte Nummer": dict(basis, naechste_nummer=nr + 2, aenderungsnummern={"A.md": nr + 1}),
            "ohne Nummer": dict(basis, aenderungsnummern={}),
            "fremder Pfad": dict(basis, nachbarauftraege={"B.md": nr}),
        }
        for name, daten in faelle.items():
            with self.subTest(name):
                self.pfad.write_text(json.dumps(daten), encoding="utf-8")
                with self.assertRaises(ValueError):
                    Zustand.laden(self.pfad, 120)

    def test_riesige_zahl_in_datei_ist_valueerror(self):
        basis = self._gespeichert()
        text = json.dumps(basis).replace('"letzter_index": 5.0', '"letzter_index": 1' + "0" * 400)
        self.assertIn("0" * 400, text)
        self.pfad.write_text(text, encoding="utf-8")
        with self.assertRaises(ValueError):
            Zustand.laden(self.pfad, 120)

    def test_abbruch_beim_speichern(self):
        alt = Zustand(120)
        alt.uhr = "c:1"
        alt.aenderung("A.md", "a", 0)
        alt.speichern(self.pfad)
        vorher = self.pfad.read_bytes()
        neu = Zustand(120)
        neu.uhr = "c:2"
        neu.aenderung("B.md", "b", 0)
        with mock.patch("waechter_zustand.os.replace", side_effect=OSError("erzwungen")):
            with self.assertRaises(OSError):
                neu.speichern(self.pfad)
        self.assertEqual(self.pfad.read_bytes(), vorher)
        self.assertEqual(sorted(p.name for p in self.ordner.iterdir()), ["zustand.json"])

    def test_uhr_nur_zusammen_mit_arbeit(self):
        # Gegenprobe zur Vorgabe: Uhr und Warteschlangen stehen in derselben Datei und demselben Austausch
        z = Zustand(120)
        z.uhr = "c:5"
        z.aenderung("A.md", "a", 0)
        z.speichern(self.pfad)
        z.uhr = "c:6"
        z.aenderung("B.md", "b", 1)
        with mock.patch("waechter_zustand.os.replace", side_effect=OSError("erzwungen")):
            with self.assertRaises(OSError):
                z.speichern(self.pfad)
        neu = Zustand.laden(self.pfad, 120)
        self.assertEqual(neu.uhr, "c:5")
        self.assertEqual(neu.faellig(1000), ["A.md"])


if __name__ == "__main__":
    unittest.main()
