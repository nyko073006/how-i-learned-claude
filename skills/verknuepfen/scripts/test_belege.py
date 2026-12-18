"""Tests fuer belege.py (Auswertung des Nachbarprotokolls). Wegwerf-Vault, kein echtes Protokoll.

    python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts -p test_belege.py
"""
import atexit
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

# Vorspann VOR dem Import: HOME, Einstellungen, Sperrdatei und Protokoll zeigen in einen Wegwerf-Ordner.
_HOME = tempfile.mkdtemp(prefix="belege-test-home-")
atexit.register(shutil.rmtree, _HOME, True)
os.environ["HOME"] = _HOME
os.environ["CLAUDE_SKILLS_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt.json")
os.environ["VERKNUEPFEN_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt-v.json")
os.environ["AUTO_LINK_SPERRE"] = os.path.join(_HOME, "sperre.json")
os.environ["AUTO_LINK_LOG"] = os.path.join(_HOME, "auto-link.log")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import belege  # noqa: E402
import verknuepfen as vk  # noqa: E402
from test_nachbarn import Basis, einst  # noqa: E402

A = "01 Inbox/A.md"
B = "01 Inbox/B.md"
C = "01 Inbox/C.md"


def setUpModule():
    os.environ["VERKNUEPFEN_TEST"] = "1"


def zeile(a, b, score, verlinkt=False, zeit="2026-12-15T10:00:00+01:00"):
    return json.dumps({"zeit": zeit, "notiz": a, "nachbar": b, "score": score, "verlinkt": verlinkt},
                      ensure_ascii=False)


class Auswertung(Basis):
    def setUp(self):
        super().setUp()
        # Datumsgrenzen gelten in lokaler Zeit: Testzeit fest auf Berlin
        p = mock.patch.dict(os.environ, {"TZ": "Europe/Berlin"})
        p.start()
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(p.stop)

    def vault3(self):
        d = self.bau({A: "Alpha.\n", B: "Beta.\n", C: "Gamma.\n"})
        return vk.load_vault(d)

    def test_erst_spaeter_verlinkt(self):
        d = self.bau({A: "Gemeinsamer Inhalt.\n", B: "Gemeinsamer Inhalt.\n"})
        z = [zeile(A, B, 0.91)]
        v = vk.load_vault(d)
        offen, warn = belege.auswerten(v, z, einst())
        self.assertEqual([(r["notiz"], r["nachbar"]) for r in offen], [(A, B)])
        self.assertEqual(warn, [])
        Path(d, A).write_text("Gemeinsamer Inhalt. [[B]]\n", encoding="utf-8")
        v = vk.load_vault(d)
        self.assertEqual(belege.auswerten(v, z, einst())[0], [])
        alle, _ = belege.auswerten(v, z, einst(), alle=True)
        self.assertEqual([(r["score"], r["heute_verlinkt"]) for r in alle], [(0.91, True)])

    def test_schwelle_datum_dubletten_und_sortierung(self):
        v = self.vault3()
        z = [zeile(A, B, 0.68), zeile(B, A, 0.81), zeile(A, C, 0.50),
             zeile(B, C, 0.49), zeile(A, C, 0.99, zeit="2026-12-14T23:59:59+01:00")]
        res, warn = belege.auswerten(v, z, einst(), seit=date(2026, 12, 15))
        self.assertEqual([r["score"] for r in res], [0.81, 0.50])
        self.assertEqual(warn, [])

    def test_datum_nach_lokaler_zeit_nicht_nach_offset(self):
        v = self.vault3()
        # 15.12. 00:30 +09:00 ist lokal (Berlin) noch der 14.12.; 14.12. 23:30 -05:00 ist lokal der 15.12.
        z = [zeile(A, B, 0.8, zeit="2026-12-15T00:30:00+09:00"),
             zeile(A, C, 0.7, zeit="2026-12-14T23:30:00-05:00")]
        res, _ = belege.auswerten(v, z, einst(), seit=date(2026, 12, 15))
        self.assertEqual([r["score"] for r in res], [0.7])

    def test_gleichstand_nimmt_juengste_beobachtung(self):
        v = self.vault3()
        z = [zeile(A, B, 0.7, zeit="2026-12-15T10:00:00+01:00"),
             zeile(B, A, 0.7, zeit="2026-12-15T11:00:00+01:00"),
             zeile(A, B, 0.6, zeit="2026-12-15T12:00:00+01:00")]
        res, _ = belege.auswerten(v, z, einst())
        self.assertEqual([(r["notiz"], r["nachbar"], r["zeit"]) for r in res],
                         [(B, A, "2026-12-15T11:00:00+01:00")])

    def test_schon_bei_beobachtung_verlinkt(self):
        d = self.bau({A: "Alpha. [[B]]\n", B: "Beta.\n"})
        v = vk.load_vault(d)
        z = [zeile(A, B, 0.68, True)]
        self.assertEqual(belege.auswerten(v, z, einst())[0], [])
        self.assertEqual(belege.auswerten(v, z, einst(), alle=True)[0], [])
        # Gegenprobe: ohne historischen Status waere das Paar inzwischen verlinkt und mit --alle sichtbar
        r, _ = belege.auswerten(v, [zeile(A, B, 0.68)], einst(), alle=True)
        self.assertEqual(len(r), 1)

    def test_beschaedigte_letzte_zeile_und_geloeschtes_ziel(self):
        d = self.bau({A: "Alpha.\n", B: "Beta.\n"})
        v = vk.load_vault(d)
        z = [zeile(A, B, 0.81), zeile(A, C, 0.95), '{"zeit":']
        res, warn = belege.auswerten(v, z, einst())
        self.assertEqual([r["score"] for r in res], [0.81])
        self.assertEqual(len(warn), 2)
        self.assertTrue(warn[0].startswith("Zeile 2"))
        self.assertTrue(warn[1].startswith("Zeile 3"))

    def test_heute_nur_ruecklink(self):
        d = self.bau({A: "Alpha.\n", B: "Beta. [[A]]\n"})
        v = vk.load_vault(d)
        z = [zeile(A, B, 0.8)]
        self.assertEqual(belege.auswerten(v, z, einst())[0], [])
        r, _ = belege.auswerten(v, z, einst(), alle=True)
        self.assertEqual([x["heute_verlinkt"] for x in r], [True])
        # Zeile mit verlinkt=True wird nie als bei Beobachtung unverlinkt gefuehrt
        self.assertEqual(belege.auswerten(v, [zeile(A, B, 0.8, True)], einst(), alle=True)[0], [])

    def test_ausgeschlossene_altzeilen(self):
        d = self.bau({A: "Alpha.\n", B: "Beta.\n", "memory/M.md": "Geheim.\n",
                      "03 Bereiche/Finanzen/F.md": "Zahlen.\n", "01 Inbox/SDD-Ledger/L.md": "x\n",
                      "01 Inbox/kopie neu/K.md": "y\n"})
        v = vk.load_vault(d)
        z = [zeile(A, "memory/M.md", 0.9), zeile("03 Bereiche/Finanzen/F.md", A, 0.9),
             zeile(A, "01 Inbox/SDD-Ledger/L.md", 0.9), zeile("01 Inbox/kopie neu/K.md", B, 0.9),
             zeile(A, A, 0.99), zeile(A, B, 0.6)]
        res, warn = belege.auswerten(v, z, einst())
        self.assertEqual([(r["notiz"], r["nachbar"]) for r in res], [(A, B)])
        self.assertEqual(warn, [])

    def test_ungueltiger_score_und_status(self):
        v = self.vault3()
        z = ['{"zeit":"2026-12-15T10:00:00+01:00","notiz":"%s","nachbar":"%s","score":NaN,"verlinkt":false}' % (A, B),
             '{"zeit":"2026-12-15T10:00:00+01:00","notiz":"%s","nachbar":"%s","score":true,"verlinkt":false}' % (A, B),
             '{"zeit":"2026-12-15T10:00:00+01:00","notiz":"%s","nachbar":"%s","score":0.9,"verlinkt":"false"}' % (A, B),
             '{"zeit":"2026-12-15T10:00:00","notiz":"%s","nachbar":"%s","score":0.9,"verlinkt":false}' % (A, B),
             '{"zeit":"2026-12-15T10:00:00+01:00","notiz":"./01 Inbox/A.md","nachbar":"%s","score":0.9,"verlinkt":false}' % B,
             zeile(A, B, 0.7)]
        res, warn = belege.auswerten(v, z, einst())
        self.assertEqual([r["score"] for r in res], [0.7])
        self.assertEqual(len(warn), 5)

    def test_ueberlauf_score_und_zeit_nur_zeilenweise(self):
        v = self.vault3()
        riesig = '{"zeit":"2026-12-15T10:00:00+01:00","notiz":"%s","nachbar":"%s","score":%s,"verlinkt":false}' % (A, C, "9" * 351)
        z = [zeile(A, B, 0.65), riesig,
             zeile(B, C, 0.9, zeit="0001-01-01T00:00:00+12:00"), zeile(A, C, 0.6)]
        res, warn = belege.auswerten(v, z, einst(), seit=date(2026, 12, 15))
        self.assertEqual([r["score"] for r in res], [0.65, 0.6])
        self.assertEqual([w.split(":")[0] for w in warn], ["Zeile 2 übersprungen", "Zeile 3 übersprungen"])

    def test_zeitformat_strikt(self):
        v = self.vault3()
        z = [zeile(A, B, 0.65),
             zeile(A, C, 0.99, zeit="2026-12-15\ufffd10:00:00+01:00"),
             zeile(A, C, 0.98, zeit="2026-12-15T10:00:00+01:99"),
             zeile(A, C, 0.97, zeit="2026-12-15 10:00:00+01:00")]
        res, warn = belege.auswerten(v, z, einst())
        self.assertEqual([r["score"] for r in res], [0.65])
        self.assertEqual(len(warn), 3)

    def test_kaputtes_utf8_wird_zeile_fuer_zeile_gemeldet(self):
        v = self.vault3()
        pfad = os.path.join(self.tmp(), "n.jsonl")
        gut = zeile(A, B, 0.65).encode("utf-8")
        # kaputtes Byte in einem unbenutzten Zusatzfeld: mit errors="replace" bliebe die Zeile gueltig
        kaputt = zeile(A, C, 0.99).encode("utf-8")[:-1] + b',"x":"\xff"}'
        with open(pfad, "wb") as fh:
            fh.write(gut + b"\n" + kaputt + b"\n" + zeile(B, C, 0.6).encode("utf-8") + b"\n")
        res, warn = belege.auswerten(v, belege._zeilen(pfad), einst())
        self.assertEqual([r["score"] for r in res], [0.65, 0.6])
        self.assertEqual(len(warn), 1)
        self.assertTrue(warn[0].startswith("Zeile 2"))
        self.assertIn("UTF-8", warn[0])

    def test_gleichstand_vergleicht_alle_nachkommastellen(self):
        v = self.vault3()
        spaet = zeile(A, B, 0.7, zeit="2026-12-15T10:00:00.123456789+00:00")
        frueh = zeile(B, A, 0.7, zeit="2026-12-15T10:00:00.123456+00:00")
        for z in ([spaet, frueh], [frueh, spaet]):
            res, _ = belege.auswerten(v, z, einst())
            self.assertEqual([(r["notiz"], r["nachbar"]) for r in res], [(A, B)])

    def test_nachkommastellen_ueber_ziffernlimit(self):
        # 5000 Nachkommastellen liegen ueber Pythons Ziffernlimit fuer int(); die Auswertung muss weiterlaufen
        v = self.vault3()
        lang = "123456" + "0" * 4993 + "1"
        self.assertEqual(len(lang), 5000)
        spaet = zeile(B, A, 0.7, zeit="2026-12-15T10:00:00.%s+00:00" % lang)
        frueh = zeile(A, B, 0.7, zeit="2026-12-15T10:00:00.1234560000+00:00")
        andere = zeile(A, C, 0.6)
        for z in ([spaet, frueh, andere], [frueh, andere, spaet]):
            res, warn = belege.auswerten(v, z, einst())
            self.assertEqual(warn, [])
            self.assertEqual([(r["notiz"], r["nachbar"], r["score"]) for r in res],
                             [(B, A, 0.7), (A, C, 0.6)])
        # Rest mit fuehrenden Nullen ist kleiner als ein kuerzerer Rest ohne: .1234560001 < .1234561
        klein = zeile(B, A, 0.7, zeit="2026-12-15T10:00:00.1234560001+00:00")
        gross = zeile(A, B, 0.7, zeit="2026-12-15T10:00:00.1234561+00:00")
        for z in ([klein, gross], [gross, klein]):
            res, _ = belege.auswerten(v, z, einst())
            self.assertEqual([(r["notiz"], r["nachbar"]) for r in res], [(A, B)])
        # Endnullen aendern den Zeitpunkt nicht: echter Gleichstand, die spaetere Zeile gewinnt
        x = zeile(B, A, 0.7, zeit="2026-12-15T10:00:00.1234561+00:00")
        y = zeile(A, B, 0.7, zeit="2026-12-15T10:00:00.12345610+00:00")
        self.assertEqual([(r["notiz"], r["nachbar"]) for r in belege.auswerten(v, [x, y], einst())[0]], [(A, B)])
        self.assertEqual([(r["notiz"], r["nachbar"]) for r in belege.auswerten(v, [y, x], einst())[0]], [(B, A)])

    def test_unerwartete_ausnahme_ueberspringt_nur_die_zeile(self):
        v = self.vault3()
        echt = belege._lesen

        def lesen(z):
            if '"score": 0.66' in z or '"score":0.66' in z:
                raise RuntimeError("unerwartet")
            return echt(z)
        z = [zeile(A, B, 0.8), zeile(A, C, 0.66), zeile(B, C, 0.6)]
        with mock.patch.object(belege, "_lesen", lesen):
            res, warn = belege.auswerten(v, z, einst())
        self.assertEqual([r["score"] for r in res], [0.8, 0.6])
        self.assertEqual(len(warn), 1)
        self.assertTrue(warn[0].startswith("Zeile 2 übersprungen"))

    def test_zeit_ohne_sekunden_und_lange_nachkommastellen(self):
        v = self.vault3()
        z = [zeile(A, B, 0.9, zeit="2026-12-15T10:00+01:00"),
             zeile(A, C, 0.8, zeit="2026-12-15T10:00:00.123456789+01:00"),
             zeile(B, C, 0.7, zeit="2026-12-15T23:59:59.9999999999+01:00"),
             zeile(A, B, 0.99, zeit="2026-12-15T10:00:00.+01:00"),
             zeile(A, B, 0.98, zeit="2026-12-15T10+01:00"),
             zeile(A, B, 0.97, zeit="2026-12-15 10:00+01:00")]
        res, warn = belege.auswerten(v, z, einst(), seit=date(2026, 12, 15))
        self.assertEqual([r["score"] for r in res], [0.9, 0.8, 0.7])
        self.assertEqual(len(warn), 3)

    def test_keine_notiztexte_in_warnungen(self):
        v = self.vault3()
        _, warn = belege.auswerten(v, ['{"geheim": "Inhalt XYZ"'], einst())
        self.assertNotIn("XYZ", " ".join(warn))

    def test_instabiler_lesestand_keine_negative_aussage(self):
        d = self.bau({A: "Alpha.\n", B: "[[A]]\n"})
        lesen = vk.lesestand

        def instabil(pfad):
            if pfad.endswith("B.md"):
                raise vk.StandInstabil()
            return lesen(pfad)

        with mock.patch.object(vk, "lesestand", instabil), mock.patch.object(vk.vl, "read", return_value=""):
            v = vk.load_vault(d)
        z = [zeile(A, B, 0.8), zeile(B, A, 0.9)]
        res, warn = belege.auswerten(v, z, einst())
        self.assertEqual(res, [])
        self.assertEqual(len(warn), 1)
        self.assertIn("2 Zeilen", warn[0])
        v.texts[A] = "[[B]]"
        res, warn = belege.auswerten(v, z, einst(), alle=True)
        self.assertEqual([r["heute_verlinkt"] for r in res], [True])
        self.assertEqual(warn, [])

    def test_unlesbare_notiz_ueberspringen(self):
        d = self.bau({A: "Alpha.\n", B: "Beta.\n"})
        v = vk.load_vault(d)
        v.nicht_verarbeitbar[B] = "symbolischer Link"
        res, warn = belege.auswerten(v, [zeile(A, B, 0.8)], einst())
        self.assertEqual(res, [])
        self.assertEqual(len(warn), 1)

    def test_schwelle_fehlt(self):
        v = self.vault3()
        with self.assertRaises(belege.nb.NachbarnFehler):
            belege.auswerten(v, [], einst(schwelle=None))


class Cli(Basis):
    def lauf(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = vk.main(argv)
        return code, out.getvalue(), err.getvalue()

    def konfig(self, protokoll, schwelle=0.5):
        pfad = os.path.join(self.tmp(), "v.json")
        with open(pfad, "w", encoding="utf-8") as fh:
            json.dump({"graph": {"schwelle": schwelle}, "waechter": {"protokoll": protokoll}}, fh)
        return mock.patch.dict(os.environ, {"VERKNUEPFEN_EINSTELLUNGEN": pfad})

    def test_cli_datum(self):
        d = self.bau({A: "Alpha.\n"})
        for falsch in ("2026-02-30", "15.12.2026", "20261215"):
            code, _, err = self.lauf(["belege", "--vault", d, "--seit", falsch])
            self.assertEqual(code, 2, falsch)
            self.assertIn("YYYY-MM-DD", err)

    def test_cli_protokoll_fehlt(self):
        d = self.bau({A: "Alpha.\n"})
        with self.konfig(os.path.join(self.tmp(), "gibt-es-nicht.jsonl")):
            code, out, err = self.lauf(["belege", "--vault", d])
        self.assertEqual(code, 1)
        self.assertIn("Protokoll nicht gefunden", err)

    def test_cli_schwelle_fehlt(self):
        d = self.bau({A: "Alpha.\n"})
        with self.konfig(os.path.join(self.tmp(), "x.jsonl"), schwelle=None):
            code, _, err = self.lauf(["belege", "--vault", d])
        self.assertEqual(code, 1)
        self.assertIn("Schwelle", err)

    def test_cli_ausgabe_vor_und_nach_link(self):
        d = self.bau({A: "Alpha.\n", B: "Beta.\n"})
        prot = os.path.join(self.tmp(), "n.jsonl")
        with open(prot, "w", encoding="utf-8") as fh:
            fh.write(zeile(A, B, 0.91) + "\n" + '{"zeit":')
        with self.konfig(prot):
            code, out, err = self.lauf(["belege", "--vault", d, "--alle"])
            self.assertEqual(code, 0)
            self.assertIn("0.91  %s  %s  unverlinkt" % (A, B), out)
            self.assertIn("1 Paare", out)
            self.assertIn("0 inzwischen verlinkt", out)
            self.assertIn("Zeile 2", err)
            Path(d, B).write_text("Beta. [[A]]\n", encoding="utf-8")
            code, out, _ = self.lauf(["belege", "--vault", d])
            self.assertEqual((code, out), (0, "0 Paare\n"))
            code, out, _ = self.lauf(["belege", "--vault", d, "--alle"])
            self.assertIn("inzwischen verlinkt\n", out.splitlines()[0] + "\n")
            self.assertIn("1 inzwischen verlinkt", out)

    def test_cli_null_sammelwarnung_und_gueltige_altzeile(self):
        d = self.bau({A: "Alpha.\n", B: "Beta.\n", C: "Gamma.\n"})
        prot = Path(self.tmp(), "n.jsonl")
        prot.write_text("\n".join([zeile(A, B, 0.9, None), zeile(B, A, 0.8, None),
                                   zeile(A, C, 0.7), zeile(B, C, 0.9, True)]))
        with self.konfig(str(prot)):
            code, out, err = self.lauf(["belege", "--vault", d])
        self.assertEqual(code, 0)
        self.assertNotIn(B, out)
        self.assertIn(C, out)
        self.assertEqual(len(err.splitlines()), 1)
        self.assertIn("2 Zeilen", err)
        self.assertIn("Linkstatus unbekannt", err)

    def test_cli_seit_filter(self):
        d = self.bau({A: "Alpha.\n", B: "Beta.\n"})
        prot = os.path.join(self.tmp(), "n.jsonl")
        with open(prot, "w", encoding="utf-8") as fh:
            fh.write(zeile(A, B, 0.91) + "\n")
        with self.konfig(prot):
            code, out, _ = self.lauf(["belege", "--vault", d, "--seit", "2099-01-01"])
        self.assertEqual((code, out), (0, "0 Paare\n"))


if __name__ == "__main__":
    unittest.main()
