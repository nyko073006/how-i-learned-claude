"""Tests fuer waechter_stapel.py (Nachbarstapel des Vault-Waechters). Wegwerf-Vault, kein echtes qmd,
kein echtes Protokoll: vk.main (Index) und nb.nachbarn werden ersetzt, das Protokoll liegt im Wegwerf-Ordner.

    python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts -p test_waechter_stapel.py
"""
import atexit
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

# Vorspann VOR dem Import: HOME, Einstellungen, Sperrdatei und Protokoll zeigen in einen Wegwerf-Ordner.
_HOME = tempfile.mkdtemp(prefix="stapel-test-home-")
atexit.register(shutil.rmtree, _HOME, True)
os.environ["HOME"] = _HOME
os.environ["CLAUDE_SKILLS_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt.json")
os.environ["VERKNUEPFEN_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt-v.json")
os.environ["AUTO_LINK_SPERRE"] = os.path.join(_HOME, "sperre.json")
os.environ["AUTO_LINK_LOG"] = os.path.join(_HOME, "auto-link.log")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import belege  # noqa: E402
import nachbarn as nb  # noqa: E402
import verknuepfen as vk  # noqa: E402
from test_nachbarn import Basis, einst  # noqa: E402
from waechter_stapel import StapelErgebnis, bereit, lauf, protokollieren  # noqa: E402


def setUpModule():
    os.environ["VERKNUEPFEN_TEST"] = "1"


def jsonl(pfad):
    p = Path(pfad)
    if not p.exists():
        return []
    return [json.loads(z) for z in p.read_text(encoding="utf-8").splitlines()]


class Uhr:
    """Simulierte monotone Uhr: steht, bis ein Test sie stellt."""
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class Takt(unittest.TestCase):
    def test_nur_nichtleer_und_hoechstens_alle_600_sekunden(self):
        self.assertFalse(bereit({}, None, 100, 600, False))
        self.assertTrue(bereit({"A.md": 1}, None, 100, 600, False))
        self.assertFalse(bereit({"A.md": 1}, 100, 699, 600, False))
        self.assertTrue(bereit({"A.md": 1}, 100, 700, 600, False))
        self.assertFalse(bereit({"A.md": 1}, 100, 700, 600, True))

    def test_uhr_zurueckgestellt_blockiert_nicht(self):
        # P9: Unix-Sekunden; liegt der letzte Start in der Zukunft (Uhr zurueckgestellt), darf ein Lauf starten
        self.assertTrue(bereit({"A.md": 1}, 1.8e9, 50, 600, False))
        self.assertFalse(bereit({"A.md": 1}, 1.8e9, 50, 600, True))
        self.assertFalse(bereit({}, 1.8e9, 50, 600, False))


class Stapel(Basis):
    def setUp(self):
        super().setUp()
        self.protokoll = os.path.join(self.tmp(), "zustand", "nachbarn.jsonl")
        self.logs = []
        self.folge = []
        for name in ("link_einzeln", "link_and_record", "link_note", "write_note"):
            p = mock.patch.object(vk, name, side_effect=AssertionError("Link-Funktion %s aufgerufen" % name))
            self.link_sperre = p.start()
            self.addCleanup(p.stop)

    def e(self, **graph):
        e = einst(**graph)
        e["waechter"] = {"an": True, "ruhezeit": 120, "index_takt": 600, "protokoll": self.protokoll}
        return e

    def starten(self, vault, offen, e, suche, rc=0, uhr=None, index_effekt=None):
        """lauf mit ersetztem vk.main (Index), mitgeschnittenem vk.load_vault und ersetztem nb.nachbarn."""
        folge = self.folge

        def index(argv):
            folge.append("index")
            if index_effekt:
                index_effekt()
            return rc

        def nachbarn(v, rel, einst_, **kw):
            folge.append(rel)
            return suche(v, rel, einst_, **kw)

        with mock.patch.object(vk, "main", side_effect=index) as m, \
                mock.patch.object(vk, "load_vault", wraps=vk.load_vault) as lv, \
                mock.patch.object(nb, "nachbarn", side_effect=nachbarn) as s:
            erg = lauf(vault, offen, e, self.logs.append, uhr or Uhr())
        self.index, self.laden, self.suche = m, lv, s
        return erg

    # --- Takt, Reihenfolge, Budget ----------------------------------------------

    def test_ein_index_vor_allen_notizen(self):
        d = self.bau({"A.md": "Alpha.\n", "B.md": "Beta.\n"})
        treffer = {"A.md": [nb.Nachbar("B.md", 0.7, "B", False)], "B.md": [nb.Nachbar("A.md", 0.7, "A", True)]}
        erg = self.starten(d, {"A.md": 1, "B.md": 2}, self.e(), lambda v, rel, e, **kw: (treffer[rel], None))
        folge, suche = self.folge, self.suche
        self.assertEqual(folge, ["index", "A.md", "B.md"])
        self.assertEqual(erg.erledigt, {"A.md": 1, "B.md": 2})
        self.assertEqual(erg.rueckstau, 0)
        self.assertTrue(all(aufruf.kwargs["mit_verlinkten"] for aufruf in suche.call_args_list))
        self.assertIsInstance(erg, StapelErgebnis)
        self.index.assert_called_once_with(["index", "--vault", d, "--ohne-platzhalter"])
        self.laden.assert_called_once_with(d)
        self.assertEqual([(z["notiz"], z["nachbar"], z["verlinkt"]) for z in jsonl(self.protokoll)],
                         [("A.md", "B.md", False), ("B.md", "A.md", True)])
        zeit = datetime.fromisoformat(jsonl(self.protokoll)[0]["zeit"])
        self.assertIsNotNone(zeit.utcoffset())

    def test_offen_bleibt_unveraendert(self):
        d = self.bau({"A.md": "Alpha.\n"})
        offen = {"A.md": 1}
        erg = self.starten(d, offen, self.e(), lambda v, rel, e, **kw: ([], None))
        self.assertEqual(offen, {"A.md": 1})
        self.assertIsNot(erg.erledigt, offen)

    def test_ueberlanger_stapel_laesst_rest_offen(self):
        d = self.bau({"A.md": "Alpha.\n", "B.md": "Beta.\n"})
        uhr = Uhr(0)

        def suche(v, rel, e, **kw):
            uhr.t = 601  # die laufende Abfrage darf zu Ende gehen
            return [nb.Nachbar("B.md" if rel == "A.md" else "A.md", 0.7, "X", False)], None
        erg = self.starten(d, {"A.md": 1, "B.md": 2}, self.e(), suche, uhr=uhr)
        logs, suche = self.logs, self.suche
        self.assertEqual(erg.erledigt, {"A.md": 1})
        self.assertEqual(erg.rueckstau, 1)
        self.assertTrue(any("Rückstau" in s and "1" in s for s in logs))
        self.assertEqual(suche.call_count, 1)
        self.assertEqual([z["notiz"] for z in jsonl(self.protokoll)], ["A.md"])

    def test_haltesignal_beendet_vor_naechster_notiz(self):
        import threading
        d = self.bau({"A.md": "Alpha.\n", "B.md": "Beta.\n", "C.md": "Gamma.\n"})
        halt = threading.Event()

        def suche(v, rel, e, **kw):
            halt.set()   # SIGTERM waehrend der ersten Suche: sie darf zu Ende gehen
            return [], None
        folge = self.folge

        def index(argv):
            folge.append("index")
            return 0
        with mock.patch.object(vk, "main", side_effect=index), \
                mock.patch.object(nb, "nachbarn", side_effect=suche) as s:
            erg = lauf(d, {"A.md": 1, "B.md": 2, "C.md": 3}, self.e(), self.logs.append, Uhr(), halt=halt)
        self.assertEqual(s.call_count, 1)
        self.assertEqual(erg.erledigt, {"A.md": 1})
        self.assertEqual(erg.rueckstau, 2)
        self.assertTrue(any("Rückstau: 2" in z and "Haltesignal" in z for z in self.logs), self.logs)
        self.assertFalse(any("Zeitbudget" in z for z in self.logs))

    def test_indexzeit_zaehlt_nicht_ins_budget(self):
        d = self.bau({"A.md": "Alpha.\n", "B.md": "Beta.\n"})
        uhr = Uhr(0)

        def index_effekt():
            uhr.t = 5000  # langer Indexlauf
        erg = self.starten(d, {"A.md": 1, "B.md": 2}, self.e(), lambda v, rel, e, **kw: ([], None),
                           uhr=uhr, index_effekt=index_effekt)
        self.assertEqual(erg.erledigt, {"A.md": 1, "B.md": 2})
        self.assertEqual(erg.rueckstau, 0)
        self.assertFalse(any("Rückstau" in s for s in self.logs))

    def test_indexfehler_keine_suche(self):
        d = self.bau({"A.md": "Alpha.\n", "B.md": "Beta.\n"})
        erg = self.starten(d, {"A.md": 1, "B.md": 2}, self.e(), lambda v, rel, e, **kw: ([], None), rc=1)
        self.assertEqual(erg.erledigt, {})
        self.assertEqual(erg.rueckstau, 2)
        self.assertEqual(self.suche.call_count, 0)
        self.assertEqual(self.laden.call_count, 0)
        self.assertTrue(any("Schritt 4 übersprungen" in s and "Index" in s for s in self.logs), self.logs)
        self.assertEqual(jsonl(self.protokoll), [])

    def test_indexabbruch_keine_suche(self):
        d = self.bau({"A.md": "Alpha.\n"})

        def bricht():
            raise SystemExit(2)
        erg = self.starten(d, {"A.md": 1}, self.e(), lambda v, rel, e, **kw: ([], None), index_effekt=bricht)
        self.assertEqual(erg.erledigt, {})
        self.assertEqual(self.suche.call_count, 0)
        self.assertTrue(any("Schritt 4 übersprungen" in s for s in self.logs), self.logs)

    def test_schwelle_fehlt(self):
        d = self.bau({"A.md": "Alpha.\n"})
        erg = self.starten(d, {"A.md": 1}, self.e(schwelle=None), lambda v, rel, e, **kw: ([], None))
        self.assertEqual(erg.erledigt, {})
        self.assertEqual(erg.rueckstau, 1)
        self.assertEqual(self.index.call_count, 0)  # kein nutzloser qmd-Lauf
        self.assertEqual(self.suche.call_count, 0)
        self.assertTrue(any("Schritt 4 übersprungen" in s and "Schwelle nicht geeicht" in s for s in self.logs),
                        self.logs)

    # --- Ueberspringgruende ------------------------------------------------------

    def test_ueberspringgruende_mit_pfad(self):
        d = self.bau({"A.md": "x\n", "B.md": "Beta.\n"})
        gruende = {"A.md": "Notiz ohne Text", "B.md": "qmd-Index nicht gebaut (verknuepfen.py index)"}
        erg = self.starten(d, {"A.md": 1, "B.md": 2}, self.e(), lambda v, rel, e, **kw: ([], gruende[rel]))
        # dauerhaft ungeeignet: bis zur naechsten Aenderung abgeschlossen; qmd-Fehler: spaeter erneut
        self.assertEqual(erg.erledigt, {"A.md": 1})
        self.assertEqual(erg.rueckstau, 1)
        for rel, grund in gruende.items():
            self.assertTrue(any("Schritt 4 übersprungen" in s and grund in s and rel in s for s in self.logs),
                            self.logs)

    def test_geloeschte_und_ausgeschlossene_auslassen(self):
        d = self.bau({"A.md": "Alpha.\n", "memory/M.md": "Geheim.\n"})
        erg = self.starten(d, {"A.md": 1, "Weg.md": 2, "memory/M.md": 3}, self.e(),
                           lambda v, rel, e, **kw: ([], None))
        self.assertEqual(self.folge, ["index", "A.md"])
        self.assertEqual(erg.erledigt, {"A.md": 1, "Weg.md": 2, "memory/M.md": 3})

    def test_nur_ausgeschlossene_ohne_index(self):
        d = self.bau({"memory/M.md": "Geheim.\n"})
        erg = self.starten(d, {"memory/M.md": 3}, self.e(), lambda v, rel, e, **kw: ([], None))
        self.assertEqual(self.index.call_count, 0)
        self.assertEqual(erg.erledigt, {"memory/M.md": 3})

    def test_lstat_fehler_laesst_auftrag_offen(self):
        d = self.bau({"A.md": "Alpha.\n"})
        echt = os.lstat

        def lesen(pfad, *args, **kw):
            if pfad == os.path.join(d, "A.md"):
                raise PermissionError("gesperrt")
            return echt(pfad, *args, **kw)

        with mock.patch.object(os, "lstat", lesen):
            erg = self.starten(d, {"A.md": 1, "Weg.md": 2}, self.e(), lambda *a, **kw: ([], None))
        self.assertEqual(erg.erledigt, {"Weg.md": 2})
        self.assertEqual(erg.rueckstau, 1)
        self.assertEqual(self.folge, [])

    def test_unbekannter_linkstatus_als_null_protokolliert(self):
        d = self.bau({"A.md": "Alpha.\n", "B.md": "Beta.\n"})
        self.starten(d, {"A.md": 1}, self.e(), lambda *a, **kw: ([nb.Nachbar("B.md", 0.9, "B", None)], None))
        self.assertIsNone(jsonl(self.protokoll)[0]["verlinkt"])
        self.assertIn("0 unverlinkt, 0 verlinkt, 1 unbekannt", self.logs[-1])

    def test_geloescht_nach_index(self):
        d = self.bau({"A.md": "Alpha.\n", "B.md": "Beta.\n"})

        def loescht():
            os.unlink(os.path.join(d, "B.md"))
        erg = self.starten(d, {"A.md": 1, "B.md": 2}, self.e(), lambda v, rel, e, **kw: ([], None),
                           index_effekt=loescht)
        self.assertEqual(self.folge, ["index", "A.md"])
        self.assertEqual(erg.erledigt, {"A.md": 1, "B.md": 2})

    def test_eigene_liste_schliesst_dienst_ledger_kopie_aus(self):
        verboten = ["02 Projekte/Dienst/A.md", "X/SDD-Ledger/task-1-report.md", "X/kopie_alt/A.md"]
        aus, ziel = "03 Bereiche/Notizen/Ausgang.md", "03 Bereiche/Frei/Ziel.md"
        with self.einstellungs_datei({"dienst_ordner": "02 Projekte/Dienst"}):
            d = self.bau({**{r: "Text.\n" for r in verboten}, ziel: "Text.\n", aus: "Text.\n"})
            # absichtlich durchgereichte verbotene Treffer, als ob die Suche sie liefern wuerde
            alle = [nb.Nachbar(r, 0.9, "T", False) for r in verboten] + [nb.Nachbar(ziel, 0.7, "Ziel", False)]
            offen = {**{r: i + 1 for i, r in enumerate(verboten)}, aus: 9}
            erg = self.starten(d, offen, self.e(ausschluss=[]), lambda v, rel, e, **kw: (list(alle), None))
        self.assertEqual(self.folge, ["index", aus])
        daten = jsonl(self.protokoll)
        self.assertEqual([(z["notiz"], z["nachbar"]) for z in daten], [(aus, ziel)])
        for z in daten:
            for r in verboten:
                self.assertNotIn(r, (z["notiz"], z["nachbar"]))
        self.assertEqual(erg.erledigt, offen)

    # --- Fehler und konkurrierende Aenderungen -------------------------------------

    def test_protokollfehler_bestaetigt_nicht(self):
        d = self.bau({"A.md": "Alpha.\n", "B.md": "Beta.\n"})
        blockiert = os.path.join(self.tmp(), "datei")
        Path(blockiert).write_text("kein Ordner", encoding="utf-8")
        self.protokoll = os.path.join(blockiert, "nachbarn.jsonl")  # Elternpfad ist eine Datei
        erg = self.starten(d, {"A.md": 1, "B.md": 2}, self.e(),
                           lambda v, rel, e, **kw: ([nb.Nachbar("B.md" if rel == "A.md" else "A.md", 0.7, "X")],
                                                    None))
        self.assertEqual(erg.erledigt, {})
        self.assertEqual(erg.rueckstau, 2)
        self.assertEqual(self.suche.call_count, 1)  # kein weiterer qmd-Lauf gegen ein kaputtes Protokoll
        self.assertTrue(any("Protokoll" in s and "A.md" in s for s in self.logs), self.logs)
        self.assertTrue(any("Rückstau" in s and "2" in s for s in self.logs), self.logs)

    def test_notiz_waehrend_suche_geaendert(self):
        d = self.bau({"A.md": "Alpha.\n", "B.md": "Beta.\n"})

        def suche(v, rel, e, **kw):
            if rel == "A.md":
                with open(os.path.join(d, "A.md"), "a", encoding="utf-8") as fh:
                    fh.write("Neuer Satz während der Suche.\n")
            return [nb.Nachbar("B.md" if rel == "A.md" else "A.md", 0.7, "X", False)], None
        erg = self.starten(d, {"A.md": 1, "B.md": 2}, self.e(), suche)
        self.assertEqual(erg.erledigt, {"B.md": 2})
        self.assertEqual(erg.rueckstau, 1)
        self.assertEqual([z["notiz"] for z in jsonl(self.protokoll)], ["B.md"])
        self.assertTrue(any("A.md" in s and "geändert" in s for s in self.logs), self.logs)


class Protokoll(Basis):
    def test_jsonl_mit_linkstatus(self):
        pfad = Path(self.tmp(), "nachbarn.jsonl")
        zeit = datetime.fromisoformat("2026-12-15T10:00:00+01:00")
        treffer = [nb.Nachbar("B.md", 0.68, "B", False),
                   nb.Nachbar("C.md", 0.81, "C", True)]
        protokollieren(pfad, zeit, "A.md", treffer)
        self.assertTrue(pfad.exists())
        daten = [json.loads(z) for z in pfad.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(daten, [
            {"zeit": "2026-12-15T10:00:00+01:00", "notiz": "A.md",
             "nachbar": "B.md", "score": 0.68, "verlinkt": False},
            {"zeit": "2026-12-15T10:00:00+01:00", "notiz": "A.md",
             "nachbar": "C.md", "score": 0.81, "verlinkt": True},
        ])

    def test_angebrochene_zeile_bleibt_getrennt(self):
        pfad = Path(self.tmp(), "nachbarn.jsonl")
        pfad.write_bytes(b'{"zeit":"\xc3')
        protokollieren(pfad, datetime.now(), "A.md", [nb.Nachbar("B.md", 0.7, "B")])
        zeilen = pfad.read_bytes().splitlines()
        self.assertEqual(len(zeilen), 2)
        self.assertEqual(zeilen[0], b'{"zeit":"\xc3')
        self.assertEqual(json.loads(zeilen[1])["nachbar"], "B.md")

    def test_tilde_ordner_anhaengen_utf8(self):
        zeit = datetime.fromisoformat("2026-12-15T10:00:00+01:00")
        pfad = Path("~/tief/unten/nachbarn.jsonl")  # Basis biegt HOME in einen Wegwerf-Ordner
        protokollieren(pfad, zeit, "Ü.md", [nb.Nachbar("Ä.md", 0.7, "Ä")])
        protokollieren(pfad, zeit, "A.md", [nb.Nachbar("B.md", 0.6, "B")])
        roh = Path(os.path.expanduser(str(pfad))).read_text(encoding="utf-8")
        self.assertIn('"notiz": "Ü.md"', roh)
        self.assertTrue(roh.endswith("\n"))
        self.assertEqual([(z["notiz"], z["nachbar"]) for z in jsonl(os.path.expanduser(str(pfad)))],
                         [("Ü.md", "Ä.md"), ("A.md", "B.md")])
        self.assertFalse(Path("~").exists())  # nie ein Ordner namens ~

    def test_nan_schreibt_keine_halbe_zeile(self):
        pfad = Path(self.tmp(), "nachbarn.jsonl")
        zeit = datetime.fromisoformat("2026-12-15T10:00:00+01:00")
        with self.assertRaises(ValueError):
            protokollieren(pfad, zeit, "A.md", [nb.Nachbar("B.md", 0.7, "B"), nb.Nachbar("C.md", math.nan, "C")])
        self.assertEqual(jsonl(pfad), [])

    def test_ausschluss_unmittelbar_vor_ausgabe(self):
        pfad = Path(self.tmp(), "nachbarn.jsonl")
        zeit = datetime.fromisoformat("2026-12-15T10:00:00+01:00")
        treffer = [nb.Nachbar("03 Bereiche/Finanzen/F.md", 0.9, "F"), nb.Nachbar("X/kopie_a/K.md", 0.9, "K"),
                   nb.Nachbar("B.md", 0.7, "B")]
        protokollieren(pfad, zeit, "A.md", treffer, ["03 Bereiche/Finanzen/**"])
        self.assertEqual([z["nachbar"] for z in jsonl(pfad)], ["B.md"])
        protokollieren(pfad, zeit, "memory/M.md", [nb.Nachbar("B.md", 0.7, "B")], [])
        self.assertEqual(len(jsonl(pfad)), 1)

    def test_belege_wertet_protokollzeile_aus(self):
        a, b = "01 Inbox/A.md", "01 Inbox/B.md"
        d = self.bau({a: "Gemeinsamer Inhalt.\n", b: "Gemeinsamer Inhalt.\n"})
        pfad = Path(self.tmp(), "nachbarn.jsonl")
        protokollieren(pfad, datetime.fromisoformat("2026-12-15T10:00:00+01:00"), a,
                       [nb.Nachbar(b, 0.91, "B", False)])
        offen, warn = belege.auswerten(vk.load_vault(d), pfad.read_text(encoding="utf-8").splitlines(), einst())
        self.assertEqual(warn, [])
        self.assertEqual([(r["notiz"], r["nachbar"], r["score"]) for r in offen], [(a, b, 0.91)])


class IndexOhnePlatzhalter(Basis):
    def test_dienst_index_laedt_keine_platzhalter(self):
        d = self.bau({"A.md": "Alpha.\n"})
        with mock.patch.object(vk.vl, "platzhalter_laden") as pl, \
                mock.patch.object(nb, "cmd_index", return_value=0) as ci:
            self.assertEqual(vk.main(["index", "--vault", d, "--ohne-platzhalter"]), 0)
            pl.assert_not_called()
            ci.assert_called_once()
            self.assertEqual(vk.main(["index", "--vault", d]), 0)
            pl.assert_called_once()


if __name__ == "__main__":
    unittest.main()
