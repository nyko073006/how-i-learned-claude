"""Tests fuer verknuepfen.py. Jeder Test arbeitet auf einem Wegwerf-Vault in tempfile.

    python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts
"""
import atexit
import contextlib
import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

# Vorspann VOR dem Import: HOME und Einstellungsdatei zeigen in einen Wegwerf-Ordner, damit weder
# ein Test noch eine Mutation die echte Konfiguration oder den echten Vault liest oder beschreibt.
# Subprozesse erben os.environ und damit diese Werte.
_VORSPANN_HOME = tempfile.mkdtemp(prefix="verknuepfen-home-")
atexit.register(shutil.rmtree, _VORSPANN_HOME, True)
os.environ["HOME"] = _VORSPANN_HOME
os.environ["CLAUDE_SKILLS_EINSTELLUNGEN"] = os.path.join(_VORSPANN_HOME, "fehlt.json")

HIER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HIER)
import verknuepfen as vk  # noqa: E402
import vault_lint as vl  # noqa: E402
import nachbarn as nb  # noqa: E402

TESTDATEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdaten")
ENT = "04 Ressourcen/Entitäten"
NB = "03 Bereiche/Notizen/"
KAPPA = ENT + "/Kappa.md"
RHO = ENT + "/Rho GmbH.md"
SIGMA = ENT + "/Sigma Müller.md"
OMEGA = "02 Projekte/Omega/Omega - PMO HUB.md"
NOTIZ = "03 Bereiche/Notizen/Test.md"
FM = "---\ntags: [test]\n---\n"
DIENST = "02 Projekte/Dienst"


@contextlib.contextmanager
def mit_einstellungen(**werte):
    """Temp-Einstellungsdatei mit diesen Werten, per CLAUDE_SKILLS_EINSTELLUNGEN aktiv."""
    d = tempfile.mkdtemp(prefix="verknuepfen-einst-")
    try:
        pfad = os.path.join(d, "einstellungen.json")
        with open(pfad, "w", encoding="utf-8") as fh:
            json.dump(werte, fh)
        with mock.patch.dict(os.environ, {"CLAUDE_SKILLS_EINSTELLUNGEN": pfad}):
            yield pfad
    finally:
        shutil.rmtree(d, ignore_errors=True)


def setUpModule():
    os.environ["VERKNUEPFEN_TEST"] = "1"
    # Die Tests lesen und schreiben nie die echte Zustandsdatei (Sperrliste).
    global _SPERRE_DIR
    _SPERRE_DIR = tempfile.mkdtemp(prefix="verknuepfen-sperre-")
    os.environ["AUTO_LINK_SPERRE"] = os.path.join(_SPERRE_DIR, "sperre.json")


def tearDownModule():
    shutil.rmtree(_SPERRE_DIR, ignore_errors=True)
    os.environ.pop("AUTO_LINK_SPERRE", None)


def ent(typ, aliases="[]"):
    return f"---\ntags: [entitaet]\ntype: {typ}\naliases: {aliases}\n---\n# Notiz\n"


BASIS = {
    KAPPA: ent("werkzeug", '["Kappa Tool"]'),
    RHO: ent("firma", "[Rho]"),
    SIGMA: ent("person"),
    OMEGA: ent("projekt"),
}


class Basis(unittest.TestCase):
    def setUp(self):
        # Je Test eine leere Zustandsdatei (Sperrliste), sonst wirken Notizen gleichen Namens aufeinander.
        try:
            os.unlink(os.environ["AUTO_LINK_SPERRE"])
        except OSError:
            pass

    def tmp(self):
        d = tempfile.mkdtemp(prefix="verknuepfen-test-")
        self.addCleanup(shutil.rmtree, d)
        return d

    def bau(self, files):
        d = self.tmp()
        for rel, content in {**BASIS, **files}.items():
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(content)
        return d

    def link(self, body, rel=NOTIZ, extra=None):
        """Verlinkt eine Notiz mit Inhalt body; gibt (neuer Text oder None, Aenderungen)."""
        d = self.bau({rel: body, **(extra or {})})
        v = vk.load_vault(d)
        return vk.link_note(v, rel, set())

    def kopie(self, name):
        d = self.tmp()
        ziel = os.path.join(d, "vault")
        shutil.copytree(os.path.join(TESTDATEN, name), ziel)
        return ziel


class Link(Basis):
    # --- Spec-Faelle ---
    def test_alias_wird_link_mit_anzeigetext(self):
        new, ch = self.link(FM + "Wir setzen das Kappa Tool ein.\n")
        self.assertEqual(new, FM + "Wir setzen das [[Kappa|Kappa Tool]] ein.\n")
        self.assertEqual(ch, [{"entity": KAPPA, "name": "Kappa Tool", "line": 4, "link": "[[Kappa|Kappa Tool]]"}])

    def test_eingerueckter_codeblock_bleibt(self):
        body = FM + "Beispiel:\n\n    kappa --version\n"
        self.assertEqual(self.link(body), (None, []))

    def test_allgemeines_wort_bleibt(self):
        body = FM + "Ein Werkzeug, eine Firma, ein Projekt und eine Person.\n"
        self.assertEqual(self.link(body), (None, []))

    # --- Linkregeln ---
    def test_erste_fundstelle_ueber_alle_namen(self):
        new, ch = self.link(FM + "Erst Rho, dann Rho GmbH.\n")
        self.assertEqual(new, FM + "Erst [[Rho GmbH|Rho]], dann Rho GmbH.\n")

    def test_laengerer_name_bei_gleicher_position(self):
        new, ch = self.link(FM + "Die Rho GmbH liefert.\n")
        self.assertEqual(new, FM + "Die [[Rho GmbH]] liefert.\n")
        self.assertEqual(ch[0]["name"], "Rho GmbH")

    def test_nur_ein_link_je_entitaet(self):
        new, ch = self.link(FM + "Kappa hier.\nKappa dort.\n")
        self.assertEqual(new, FM + "[[Kappa]] hier.\nKappa dort.\n")

    def test_schon_verlinkt_wikilink(self):
        self.assertEqual(self.link(FM + "[[Kappa]] und Kappa.\n"), (None, []))

    def test_schon_verlinkt_markdownlink(self):
        self.assertEqual(self.link(FM + "[Werkzeug](../../04%20Ressourcen/Entitäten/Kappa.md) und Kappa.\n"),
                         (None, []))

    def test_schon_verlinkt_hub_alias(self):
        self.assertEqual(self.link(FM + "[[Omega - PMO HUB|Omega]] und Omega.\n"), (None, []))

    def test_kein_selbstlink(self):
        d = self.bau({})
        with open(os.path.join(d, KAPPA), "a", encoding="utf-8") as fh:
            fh.write("Kappa ist toll.\n")
        self.assertEqual(vk.link_note(vk.load_vault(d), KAPPA, set()), (None, []))

    def test_bindestrich_und_endung(self):
        self.assertEqual(self.link(FM + "Kappa-Admin, Admin-Kappa und Kappas.\n"), (None, []))

    def test_grossschreibung(self):
        new, _ = self.link(FM + "KAPPA laeuft.\n")
        self.assertEqual(new, FM + "[[Kappa|KAPPA]] laeuft.\n")

    def test_nfd_text_wird_verlinkt(self):
        body = unicodedata.normalize("NFD", FM + "Gespräch mit Sigma Müller.\n")
        new, ch = self.link(body)
        self.assertEqual(new, FM + "Gespräch mit [[Sigma Müller]].\n")
        self.assertEqual(ch[0]["line"], 4)

    def test_umlaut_und_tab_vor_fundstelle(self):
        body = unicodedata.normalize("NFD", FM + "Über Äpfel\tund Öl: Kappa.\n")
        new, _ = self.link(body)
        self.assertEqual(new, FM + "Über Äpfel\tund Öl: [[Kappa]].\n")

    def test_tabelle_titel_exakt(self):
        new, _ = self.link(FM + "| Werkzeug | Wert |\n|---|---|\n| Kappa | 1 |\n")
        self.assertEqual(new, FM + "| Werkzeug | Wert |\n|---|---|\n| [[Kappa]] | 1 |\n")

    def test_tabelle_alias_noetig_kein_link(self):
        self.assertEqual(self.link(FM + "| Werkzeug |\n|---|\n| Kappa Tool |\n"), (None, []))

    def test_tabelle_eingerueckt_alias_noetig(self):
        self.assertEqual(self.link(FM + "  | KAPPA |\n"), (None, []))

    def test_person_im_dienstlichen_nie(self):
        rel = DIENST + "/Notiz.md"
        with mit_einstellungen(dienst_ordner=DIENST):
            new, ch = self.link(FM + "Sigma Müller nutzt Kappa.\n", rel=rel)
        self.assertEqual(new, FM + "Sigma Müller nutzt [[Kappa]].\n")
        self.assertEqual([c["entity"] for c in ch], [KAPPA])

    def test_person_ausserhalb_dienstlich(self):
        new, _ = self.link(FM + "Sigma Müller nutzt Kappa.\n")
        self.assertEqual(new, FM + "[[Sigma Müller]] nutzt [[Kappa]].\n")

    def test_titel_kollidiert_ziel_als_pfad(self):
        new, ch = self.link(FM + "Kappa hilft.\n", extra={"03 Bereiche/Notizen/Kappa.md": FM + "Keine Entitaet.\n"})
        self.assertEqual(new, FM + "[[04 Ressourcen/Entitäten/Kappa|Kappa]] hilft.\n")
        self.assertEqual(ch[0]["link"], "[[04 Ressourcen/Entitäten/Kappa|Kappa]]")

    def test_mehrere_entitaeten_eine_zeile_positionen(self):
        new, ch = self.link(FM + "Kappa, Rho und Omega.\n")
        self.assertEqual(new, FM + "[[Kappa]], [[Rho GmbH|Rho]] und [[Omega - PMO HUB|Omega]].\n")
        self.assertEqual(sorted(c["entity"] for c in ch), sorted([KAPPA, RHO, OMEGA]))

    def test_ueberlappung_laengere_entitaet_gewinnt(self):
        new, ch = self.link(FM + "Das Omega Kappa Team, danach Kappa.\n",
                            extra={ENT + "/Omega Kappa.md": ent("firma")})
        # Erste Fundstelle von Kappa und Omega liegt im laengeren Namen: beide entfallen (ASSUMPTION im Code)
        self.assertEqual(new, FM + "Das [[Omega Kappa]] Team, danach Kappa.\n")
        self.assertEqual([c["entity"] for c in ch], [ENT + "/Omega Kappa.md"])

    def test_sperre_wird_beachtet(self):
        d = self.bau({NOTIZ: FM + "Kappa und Rho.\n"})
        new, ch = vk.link_note(vk.load_vault(d), NOTIZ, {KAPPA})
        self.assertEqual(new, FM + "Kappa und [[Rho GmbH|Rho]].\n")

    def test_keine_quelle(self):
        for rel in ("06 Archiv/Alt.md", "Briefings/B.md", "memory/m.md", "03 Bereiche/_Vorlage.md", "Index.md"):
            with self.subTest(rel=rel):
                self.assertEqual(self.link(FM + "Kappa.\n", rel=rel), (None, []))

    def test_is_source(self):
        self.assertTrue(vk.is_source("03 Bereiche/A/Notiz.md"))
        for rel in ("06 Archiv/A.md", "Briefings/A.md", "memory/a.md", "03 Bereiche/_x.md",
                    "Index.md", "Lint-Reports/r.md", "07 Anhaenge/a.md", "03 Bereiche/bild.png"):
            self.assertFalse(vk.is_source(rel), rel)

    def test_feste_ordnersegmente(self):
        for rel in [
            "SDD-Ledger/A.md", "X/SDD-Ledger/task-1-report.md",
            "kopie/A.md", "X/kopie_altrausch/Y/A.md",
            "Handoffs/alpha-sd/rr4c/kopie_altrausch/A.md",
        ]:
            self.assertFalse(vk.is_source(rel), rel)
            self.assertFalse(vk.is_graph_note(rel), rel)
        for rel in ["X/kopie.md", "X/Vorkopie/A.md", "X/SDD-Ledger-alt/A.md"]:
            self.assertTrue(vk.is_source(rel), rel)
            self.assertTrue(vk.is_graph_note(rel), rel)

    def test_feste_ordnersegmente_nfd_pfad(self):
        nfd = unicodedata.normalize("NFD", "Ärger/kopie_alt/A.md")
        self.assertFalse(vk.is_source(nfd))
        self.assertTrue(vk.is_source(unicodedata.normalize("NFD", "Ärger/Neu/A.md")))

    def test_dienst_ist_keine_waechterquelle(self):
        with mit_einstellungen(dienst_ordner=DIENST):
            self.assertFalse(vk.is_graph_note(DIENST + "/Notiz.md"))
            self.assertTrue(vk.is_graph_note(DIENST + "X/Notiz.md"))
            # die manuelle Quellregel von link bleibt unveraendert: Dienst ist dort weiter Quelle
            self.assertTrue(vk.is_source(DIENST + "/Notiz.md"))
        self.assertTrue(vk.is_graph_note(DIENST + "/Notiz.md"))  # ohne Einstellung nichts dienstlich

    def test_graph_note_nicht_ausserhalb_des_vaults(self):
        for rel in ["../Fremd.md", "A/../../Fremd.md", "/abs/Fremd.md", ""]:
            self.assertFalse(vk.is_graph_note(rel), rel)
        self.assertTrue(vk.is_graph_note("A/B/Notiz.md"))

    def test_graph_note_kanonische_schreibweisen(self):
        for rel in ["./memory/A.md", "./Index.md", "./06 Archiv/A.md", "memory//A.md", "X/./SDD-Ledger/A.md",
                    "./X/kopie_a//A.md", "./03 Bereiche/_Vorlage.md"]:
            self.assertFalse(vk.is_graph_note(rel), rel)
        for rel in ["./03 Bereiche/Notizen/A.md", "03 Bereiche//Notizen/A.md", "./X/kopie.md"]:
            self.assertTrue(vk.is_graph_note(rel), rel)
        self.assertEqual(vk.kanonisch("./a//b/./c.md"), "a/b/c.md")
        self.assertIsNone(vk.kanonisch("./"))
        with mit_einstellungen(dienst_ordner=DIENST):
            for rel in ["./" + DIENST + "/A.md", "02 Projekte//Dienst/A.md"]:
                self.assertFalse(vk.is_graph_note(rel), rel)
            self.assertTrue(vk.is_graph_note("./" + DIENST + "X/A.md"))

    def test_dienstordner_schreibweisen_werden_kanonisiert(self):
        for einstellung in [DIENST, "./" + DIENST, "02 Projekte//Dienst", DIENST + "/", "./02 Projekte//Dienst//"]:
            with mit_einstellungen(dienst_ordner=einstellung):
                for rel in [DIENST + "/A.md", "./" + DIENST + "/A.md", DIENST + "/x/B.md"]:
                    self.assertFalse(vk.is_graph_note(rel), (einstellung, rel))
                    self.assertTrue(vk.is_dienst(rel), (einstellung, rel))
                for rel in [DIENST + "X/A.md", "02 Projekte/Andere/A.md"]:
                    self.assertTrue(vk.is_graph_note(rel), (einstellung, rel))
                    self.assertFalse(vk.is_dienst(rel), (einstellung, rel))

    def test_dienstordner_mit_slash_punkt_sperrt_entitaet_und_person(self):
        d = self.bau({DIENST + "/Tau.md": ent("werkzeug"), NOTIZ: FM + "Tau und Kappa.\n",
                      DIENST + "/N.md": FM + "Sigma Müller nutzt Kappa.\n"})
        with mit_einstellungen(dienst_ordner="./" + DIENST):
            v = vk.load_vault(d)
            self.assertEqual(vk.link_note(v, NOTIZ, set())[0], FM + "Tau und [[Kappa]].\n")
            self.assertEqual(vk.link_note(v, DIENST + "/N.md", set())[0], FM + "Sigma Müller nutzt [[Kappa]].\n")

    def test_dienstordner_nicht_kanonisierbar_bricht_ab(self):
        d = self.bau({NOTIZ: FM + "Kappa.\n"})
        for einstellung in ["../Dienst", "/abs/Dienst", DIENST + "/../x"]:
            with mit_einstellungen(dienst_ordner=einstellung):
                with self.assertRaises(vl.EinstellungsFehler):
                    vk.is_graph_note("A/B.md")
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(vk.main(["link", "--vault", d, "--alle"]), 2)
                self.assertIn("dienst_ordner", err.getvalue())
                with open(os.path.join(d, NOTIZ), encoding="utf-8") as fh:
                    self.assertEqual(fh.read(), FM + "Kappa.\n")  # nichts geschrieben
        with mit_einstellungen(dienst_ordner=DIENST):  # Gegenrichtung: gueltiger Wert laeuft
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(vk.main(["link", "--vault", d, "--alle"]), 0)

    def test_ausgeschlossene_entitaet_ist_kein_linkziel(self):
        for ordner in ["SDD-Ledger", "X/SDD-Ledger", "kopie_probe", "06 Archiv", "Briefings", "memory"]:
            ziel = ordner + "/Tau.md"
            d = self.bau({ziel: ent("werkzeug"), NOTIZ: FM + "Tau und Kappa.\n"})
            v = vk.load_vault(d)
            self.assertEqual(vk.link_note(v, NOTIZ, set())[0], FM + "Tau und [[Kappa]].\n", ordner)
        # Gegenrichtung: gleicher Name in einem erlaubten Ordner wird verlinkt
        d = self.bau({"03 Bereiche/Tools/Tau.md": ent("werkzeug"), NOTIZ: FM + "Tau und Kappa.\n"})
        self.assertEqual(vk.link_note(vk.load_vault(d), NOTIZ, set())[0], FM + "[[Tau]] und [[Kappa]].\n")

    def test_dienst_entitaet_ist_kein_linkziel(self):
        ziel = DIENST + "/Tau.md"
        d = self.bau({ziel: ent("werkzeug"), NOTIZ: FM + "Tau und Kappa.\n"})
        with mit_einstellungen(dienst_ordner=DIENST):
            self.assertEqual(vk.link_note(vk.load_vault(d), NOTIZ, set())[0], FM + "Tau und [[Kappa]].\n")
        # ohne konfigurierten Dienstordner ist dieselbe Datei ein normales Ziel
        self.assertEqual(vk.link_note(vk.load_vault(d), NOTIZ, set())[0], FM + "[[Tau]] und [[Kappa]].\n")

    def test_lint_l1_vermisst_keinen_link_zu_ausgeschlossener_entitaet(self):
        d = self.bau({"SDD-Ledger/Tau.md": ent("werkzeug"), "kopie_x/Ypsilon.md": ent("werkzeug"),
                      DIENST + "/Zeta.md": ent("werkzeug"),
                      NOTIZ: FM + "Tau, Ypsilon, Zeta und Kappa.\n"})
        with mit_einstellungen(dienst_ordner=DIENST):
            g = vl.analyse(d, datetime.date(2026, 12, 15))["graph"]
        self.assertEqual(g["L1_regel"], "verknuepfen")
        self.assertEqual([(f["note"], f["entity"]) for f in g["L1"] if f["note"] == NOTIZ], [(NOTIZ, KAPPA)])

    def test_mask_gleiche_laenge_und_umbrueche(self):
        t = FM + "a `b` c\n\n    code\n> zitat\n%% k\nk %%\n<!-- h -->\nx [[y]] #tag a/b kappa.io\n"
        m = vk.mask(t)
        self.assertEqual(len(m), len(t))
        self.assertEqual([i for i, c in enumerate(m) if c == "\n"], [i for i, c in enumerate(t) if c == "\n"])
        self.assertEqual(m.split("\n")[3], "a     c")
        self.assertEqual(m.split("\n")[:3], ["   ", " " * 12, "   "])
        self.assertEqual(set("".join(m.split("\n")[5:-2])), {" "})
        self.assertEqual(set(m.split("\n")[-2]), {"x", " "})

    def test_linked_targets(self):
        res = vl.Resolver([NOTIZ, KAPPA, RHO])
        self.assertEqual(vk.linked_targets(NOTIZ, "[[Kappa]] [r](../../04%20Ressourcen/Entitäten/Rho%20GmbH.md)\n", res),
                         {KAPPA, RHO})

    # --- Zusammenspiel mit Lint ---
    def test_lint_l1_danach_leer_gesamt_nur_geschuetzte_funde(self):
        # L1 zaehlt mit vorschau genau, was link setzt; L1_gesamt ist die alte Zaehlung jeder Erwaehnung.
        d = self.kopie("link")
        heute = datetime.date(2026, 11, 16)
        g = vl.analyse(d, heute)["graph"]
        vorher = g["L1_gesamt"]
        self.assertEqual(g["L1_regel"], "verknuepfen")
        self.assertEqual(len(g["L1"]), 5)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(vk.main(["link", "--vault", d, "--alle"]), 0)
        g = vl.analyse(d, heute)["graph"]
        self.assertEqual(g["L1"], [])
        nachher = g["L1_gesamt"]
        self.assertEqual(len(vorher), 12)
        # Codeblock: eingerueckter Code; Geschuetzt: Zitat, Kommentar, Hashtag, Pfad; Netz: Domain, HTML-Kommentar
        self.assertEqual(sorted((vl.stem(f["note"]), vl.stem(f["entity"])) for f in nachher), [
            ("Codeblock", "Kappa"),
            ("Geschuetzt", "Kappa"), ("Geschuetzt", "Omega - PMO HUB"),
            ("Geschuetzt", "Rho GmbH"), ("Geschuetzt", "Sigma Müller"),
            ("Netz", "Kappa"), ("Netz", "Rho GmbH"),
        ])
        self.assertIn("5 Links in 2 Notizen", out.getvalue())

    # --- write_note ---
    def test_write_note_zwischendurch_geaendert(self):
        d = self.tmp()
        p = os.path.join(d, "n.md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("neu von Hand\n")
        with self.assertRaises(vk.SchreibKonflikt):
            vk.write_note(p, "alt\n", "verlinkt\n")
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "neu von Hand\n")

    def test_write_note_schreibt(self):
        d = self.tmp()
        p = os.path.join(d, "n.md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("alt\n")
        self.assertTrue(vk.write_note(p, "alt\n", "neu\n"))
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "neu\n")
        self.assertEqual(sorted(os.listdir(d)), ["n.md"])

    def test_testsperre_echter_vault(self):
        echt = self.tmp()
        with mit_einstellungen(vault=echt):
            self.assertTrue(vk.write_locked(os.path.join(echt, "03 Bereiche", "x.md")))
            self.assertTrue(vk.write_locked(echt))
            self.assertFalse(vk.write_locked(os.path.join(self.tmp(), "x.md")))
            self.assertFalse(vk.write_locked(echt + "-Nachbar/x.md"))
            with mock.patch.dict(os.environ, {"VERKNUEPFEN_TEST": "0"}):
                self.assertFalse(vk.write_locked(os.path.join(echt, "x.md")))

    def test_testsperre_vault_des_echten_nutzers(self):
        """Umgebogenes HOME und CLAUDE_SKILLS_EINSTELLUNGEN geben den Vault aus der Datei des
        angemeldeten Nutzers nicht frei; ~ zaehlt dort ab dessen Home."""
        home = self.tmp()
        os.makedirs(os.path.join(home, ".config", "claude-skills"))
        with open(os.path.join(home, ".config", "claude-skills", "einstellungen.json"), "w") as fh:
            json.dump({"vault": "~/Mein Vault"}, fh)
        with mock.patch.object(vk, "_nutzer_home", return_value=home):
            self.assertTrue(vk.write_locked(os.path.join(home, "Mein Vault", "a.md")))
            self.assertFalse(vk.write_locked(os.path.join(home, "Anderes", "a.md")))
            with open(os.path.join(home, ".config", "claude-skills", "einstellungen.json"), "w") as fh:
                fh.write("{kaputt")
            self.assertTrue(vk.write_locked(os.path.join(self.tmp(), "a.md")))  # unlesbar: alles gesperrt

    def test_write_note_beachtet_testsperre(self):
        d = self.tmp()
        p = os.path.join(d, "n.md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("alt\n")
        with mit_einstellungen(vault=d), mock.patch.dict(os.environ, {"VERKNUEPFEN_TEST": "1"}):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(vk.write_note(p, "alt\n", "neu\n"))
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "alt\n")

    def test_write_note_tauscht_atomar(self):
        d = self.tmp()
        p = Path(d, "n.md")
        p.write_bytes(b"alte Fassung\n")
        alt = vk.lesestand(str(p))
        self.assertTrue(vk.write_note(str(p), "alte Fassung\n", "neu\n", alt))
        self.assertNotEqual(p.stat().st_ino, alt.ino)
        self.assertEqual(p.read_bytes(), b"neu\n")
        self.assertEqual(os.listdir(d), ["n.md"])

    def test_write_note_drei_argumente_tauscht_und_behaelt_modus(self):
        d = self.tmp()
        p = Path(d, "n.md")
        p.write_bytes(b"alt\n")
        os.chmod(p, 0o640)
        ino = p.stat().st_ino
        self.assertTrue(vk.write_note(str(p), "alt\n", "neu\n"))
        self.assertNotEqual(p.stat().st_ino, ino)
        self.assertEqual(p.stat().st_mode & 0o777, 0o640)
        self.assertEqual(p.read_bytes(), b"neu\n")
        self.assertEqual(os.listdir(d), ["n.md"])

    def _xattr(self, *args):
        return subprocess.run(["/usr/bin/xattr", *args], capture_output=True, text=True, check=True).stdout

    def test_write_note_erhaelt_erstelldatum_und_xattr(self):
        d = self.tmp()
        p = Path(d, "n.md")
        p.write_bytes(b"alt\n")
        alt_ns = 1_600_000_000_123_456_789  # 2020: mtime vor birthtime setzt auch birthtime zurueck (macOS)
        os.utime(p, ns=(alt_ns, alt_ns))
        os.utime(p)  # mtime wieder jetzt, birthtime bleibt 2020
        wert = "Probe " + chr(0xE4) + chr(0x2713)
        self._xattr("-w", "de.test.probe", wert, str(p))
        vorher = p.stat()
        self.assertLess(vorher.st_birthtime, 1_700_000_000)
        self.assertTrue(vk.write_note(str(p), "alt\n", "neu\n"))
        nachher = p.stat()
        self.assertNotEqual(nachher.st_ino, vorher.st_ino)
        self.assertEqual(nachher.st_birthtime, vorher.st_birthtime)
        self.assertIn("de.test.probe", self._xattr(str(p)).split())
        self.assertEqual(self._xattr("-p", "de.test.probe", str(p)).rstrip("\n"), wert)
        self.assertEqual(p.read_bytes(), b"neu\n")
        self.assertGreaterEqual(nachher.st_mtime_ns, vorher.st_mtime_ns)  # mtime nicht zurueckgedreht

    def test_metadaten_scheitern_schreibt_trotzdem_mit_warnung(self):
        d = self.tmp()
        p = Path(d, "n.md")
        p.write_bytes(b"alt\n")

        def kaputt(quelle, ziel):
            raise OSError(45, "Operation not supported")
        err = io.StringIO()
        with mock.patch.object(vk, "_metadaten_uebernehmen", kaputt), contextlib.redirect_stderr(err):
            self.assertTrue(vk.write_note(str(p), "alt\n", "neu\n"))
        self.assertEqual(p.read_bytes(), b"neu\n")
        self.assertEqual(os.listdir(d), ["n.md"])
        zeilen = err.getvalue().strip().splitlines()
        self.assertEqual(len(zeilen), 1, err.getvalue())
        self.assertIn("Warnung", zeilen[0])

    def test_instabile_notiz_wird_nicht_geschrieben(self):
        """Fix 1 Befund 2 (P12): Notiz, die beim Laden wechselte, bekommt keinen Stand und wird in diesem
        Lauf nie geschrieben, auch wenn sie danach gleich aussieht."""
        d = self.bau({NOTIZ: FM + "Kappa\n"})
        s = os.path.join(self.tmp(), "s.json")
        p = Path(d, NOTIZ)
        echt = vk.lesestand

        def wackelt(path):
            if path.endswith("Test.md"):
                raise vk.StandInstabil("Datei aenderte sich beim Lesen")
            return echt(path)
        with mock.patch.object(vk, "lesestand", wackelt):
            v = vk.load_vault(d)
        self.assertNotIn(NOTIZ, v.staende)
        self.assertEqual(v.texts[NOTIZ], FM + "Kappa\n")  # Text fuer Vorschau bleibt
        st = p.stat()
        os.utime(p, ns=(st.st_mtime_ns, st.st_mtime_ns + 3_000_000_000))  # nur mtime geaendert
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ok, ch, fehler = vk.link_and_record(v, NOTIZ, vk.sperre_load(s), s, False)
        self.assertFalse(ok)
        self.assertEqual(fehler, "nicht geschrieben")
        self.assertEqual(ch, [])  # Fix-Runde 2: uebersprungen vor jeder Link- und Sperrberechnung
        self.assertEqual(p.read_bytes(), (FM + "Kappa\n").encode())
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1, err.getvalue())
        self.assertIn("nicht stabil lesbar", err.getvalue())
        self.assertNotIn(NOTIZ, vk.sperre_load(s)["notes"])
        # Gegenrichtung: stabil geladen wird geschrieben
        ok, _ch, fehler = vk.link_and_record(vk.load_vault(d), NOTIZ, vk.sperre_load(s), s, False)
        self.assertTrue(ok, fehler)
        self.assertEqual(p.read_bytes(), (FM + "[[Kappa]]\n").encode())

    def test_ausgeschlossene_notizen_werden_nicht_gelesen(self):
        """Fix 1 Befund 3: Ausschluss vor Inhaltszugriff; Quellen und Linkziele werden gelesen."""
        aus = ["06 Archiv/B.md", "SDD-Ledger/T.md", "kopie_x/N.md", "memory/A.md", "Briefings/X.md",
               "X/SDD-Ledger/Tau.md"]
        files = {NOTIZ: FM + "Kappa\n"}
        files.update({r: FM + "Kappa " + chr(0xFC) + "\n" for r in aus})
        d = self.bau(files)
        gelesen = []
        os_open, b_open = os.open, open

        def zaehl_os(pfad, *a, **kw):
            gelesen.append(os.fspath(pfad))
            return os_open(pfad, *a, **kw)

        def zaehl_open(pfad, *a, **kw):
            gelesen.append(os.fspath(pfad) if not isinstance(pfad, int) else "")
            return b_open(pfad, *a, **kw)
        with mock.patch("os.open", zaehl_os), mock.patch("builtins.open", zaehl_open):
            v = vk.load_vault(d)
        for r in aus:
            self.assertNotIn(os.path.join(d, r), gelesen, r)
            self.assertEqual(v.texts[r], "")
            self.assertNotIn(r, v.staende)
        # Gegenrichtung: Quelle und Entitaet (Linkziel) gelesen, Verlinken wie bisher
        self.assertIn(os.path.join(d, NOTIZ), gelesen)
        self.assertIn(os.path.join(d, KAPPA), gelesen)
        self.assertIn(KAPPA, v.ents)
        self.assertEqual(vk.link_note(v, NOTIZ, set())[0], FM + "[[Kappa]]\n")

    def test_symlink_wird_nicht_beschrieben(self):
        """Fix 1 Befund 4: Notiz als symbolischer Link: Verweis und Ziel bleiben, eine Meldung."""
        ziel = Path(self.tmp(), "echt.md")
        ziel.write_bytes((FM + "Kappa\n").encode())
        d = self.bau({NB + "Anker.md": FM + "x\n"})
        p = Path(d, NOTIZ)
        os.symlink(ziel, p)
        with self.assertRaises(OSError):
            vk.lesestand(str(p))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertFalse(vk.write_note(str(p), FM + "Kappa\n", FM + "[[Kappa]]\n"))
        self.assertTrue(p.is_symlink())
        self.assertEqual(ziel.read_bytes(), (FM + "Kappa\n").encode())
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1, err.getvalue())
        self.assertIn("symbolischer Link", err.getvalue())
        # ueber den Bestandsaufrufer CLI link: uebersprungen mit Logzeile, Exit 0
        s = os.path.join(self.tmp(), "s.json")
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"AUTO_LINK_SPERRE": s}), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            self.assertEqual(vk.main(["link", "--vault", d, NOTIZ]), 0)
        self.assertTrue(p.is_symlink())
        self.assertEqual(ziel.read_bytes(), (FM + "Kappa\n").encode())
        self.assertIn("symbolischer Link", err.getvalue())
        self.assertEqual(sorted(os.listdir(p.parent)), ["Anker.md", "Test.md"])
        # Gegenrichtung: dieselbe Notiz als regulaere Datei wird geschrieben
        p.unlink()
        p.write_bytes((FM + "Kappa\n").encode())
        with mock.patch.dict(os.environ, {"AUTO_LINK_SPERRE": s}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(vk.main(["link", "--vault", d, NOTIZ]), 0)
        self.assertEqual(p.read_bytes(), (FM + "[[Kappa]]\n").encode())

    def test_langer_notizname_kurzer_tempname(self):
        p = Path(self.tmp(), "a" * 250 + ".md")
        p.write_bytes(b"alt")
        temp = Path(vk._temp_name(str(p)))
        self.assertEqual(temp.parent, p.parent)
        self.assertTrue(temp.name.startswith("."))
        self.assertLess(len(temp.name), 64)
        self.assertTrue(vk.write_note(str(p), "alt", "neu"))
        self.assertEqual(p.read_bytes(), b"neu")

    def test_lesefehler_nach_tausch_erhaelt_beide_fassungen(self):
        p = Path(self.tmp(), "n.md")
        p.write_bytes(b"alt")
        lesen = vk.lesestand
        err = io.StringIO()

        def nachpruefung(pfad):
            if pfad != str(p):
                raise OSError(5, "EIO")
            return lesen(pfad)

        with mock.patch.object(vk, "lesestand", nachpruefung), contextlib.redirect_stderr(err), \
                mock.patch.object(vk, "_tauschen", wraps=vk._tauschen) as tausch:
            self.assertFalse(vk.write_note(str(p), "alt", "neu"))
        self.assertEqual(tausch.call_count, 1)
        sicherung = Path(tausch.call_args.args[0])
        self.assertEqual((p.read_bytes(), sicherung.read_bytes()), (b"neu", b"alt"))
        self.assertIn(str(sicherung), err.getvalue())
        self.assertIn("EIO", err.getvalue())
        self.assertNotIn("verworfen", err.getvalue())
        self.assertNotIn("nicht geschrieben", err.getvalue())
        self.assertIn("bereits getauscht", err.getvalue())

    def test_lesefehler_vor_tausch_ist_fehler_kein_konflikt(self):
        """Fix 1 Befund 5: EIO bei der Pruefung vor dem Tausch ist ein Schreibfehler (False, eine Zeile);
        echte Abweichung (verschwunden, wechselnd) bleibt SchreibKonflikt."""
        for fehler, konflikt in ((OSError(5, "Eingabe-/Ausgabefehler"), False),
                                 (vk.StandInstabil(35, "Datei aenderte sich beim Lesen"), True),
                                 (FileNotFoundError(2, "fehlt"), True)):
            d = self.tmp()
            p = Path(d, "n.md")
            p.write_bytes(b"Kappa\n")
            alt = vk.lesestand(str(p))

            def kaputt(path):
                raise fehler
            err = io.StringIO()
            with self.subTest(fehler=type(fehler).__name__), mock.patch.object(vk, "lesestand", kaputt), \
                    contextlib.redirect_stderr(err):
                if konflikt:
                    with self.assertRaises(vk.SchreibKonflikt):
                        vk.write_note(str(p), "Kappa\n", "[[Kappa]]\n", alt)
                    self.assertEqual(err.getvalue(), "")
                else:
                    self.assertFalse(vk.write_note(str(p), "Kappa\n", "[[Kappa]]\n", alt))
                    self.assertEqual(len(err.getvalue().strip().splitlines()), 1, err.getvalue())
                    self.assertNotIn("verworfen", err.getvalue())
                self.assertEqual(p.read_bytes(), b"Kappa\n")
                self.assertEqual(os.listdir(d), ["n.md"])

    def test_nicht_verarbeitbar_beruehrt_sperrliste_nie(self):
        """Fix-Runde 2: ausgeschlossene, instabile und Symlink-Notizen werden bei expliziter CLI-Auswahl
        uebersprungen, bevor Sperren berechnet werden: Sperrdatei bytegleich, kein sperre_save, Notiz
        unveraendert. Gegenrichtung: dieselbe Lage in einer normalen Notiz wird verarbeitet."""
        ausserhalb = Path(self.tmp(), "echt.md")
        ausserhalb.write_bytes((FM + "Kappa hier.\n").encode())
        symlink = NB + "L.md"
        faelle = [("ausgeschlossen", "kopie_x/N.md"), ("instabil", NOTIZ), ("symlink", symlink)]
        for art, rel in faelle:
            with self.subTest(art):
                files = {NOTIZ: FM + "Kappa hier.\n", "kopie_x/N.md": FM + "Kappa hier.\n"}
                d = self.bau(files)
                if art == "symlink":
                    os.symlink(ausserhalb, os.path.join(d, symlink))
                s = os.path.join(self.tmp(), "s.json")
                # Kappa war gesetzt und fehlt im (leeren oder ungeprueften) Text: wuerde nach "gesperrt" wandern
                vk.sperre_save({"version": 1, "notes": {rel: {"gesetzt": [KAPPA], "gesperrt": []}}}, s)
                vorher = Path(s).read_bytes()
                notiz_vorher = Path(d, rel).read_bytes()
                echt = vk.lesestand

                def wackelt(path):
                    if art == "instabil" and path.endswith("Test.md"):
                        raise vk.StandInstabil("Datei aenderte sich beim Lesen")
                    return echt(path)
                err = io.StringIO()
                with mock.patch.dict(os.environ, {"AUTO_LINK_SPERRE": s}), \
                        mock.patch.object(vk, "lesestand", wackelt), \
                        mock.patch.object(vk, "_sperre_veroeffentlichen",  # einzige Veroeffentlichung
                                          wraps=vk._sperre_veroeffentlichen) as save, \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    self.assertEqual(vk.main(["link", "--vault", d, rel]), 0)
                save.assert_not_called()
                self.assertEqual(Path(s).read_bytes(), vorher)
                self.assertEqual(Path(d, rel).read_bytes(), notiz_vorher)
                if art == "ausgeschlossen":
                    self.assertEqual(err.getvalue(), "")
                else:
                    self.assertIn("nicht stabil lesbar" if art == "instabil" else "symbolischer Link",
                                  err.getvalue())
        # Gegenrichtung: normale Notiz, gleiche Lage: Kappa wird gesperrt und gespeichert
        d = self.bau({NOTIZ: FM + "Kappa hier.\n"})
        s = os.path.join(self.tmp(), "s.json")
        vk.sperre_save({"version": 1, "notes": {NOTIZ: {"gesetzt": [KAPPA], "gesperrt": []}}}, s)
        with mock.patch.dict(os.environ, {"AUTO_LINK_SPERRE": s}), \
                mock.patch.object(vk, "_sperre_veroeffentlichen", wraps=vk._sperre_veroeffentlichen) as save, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(vk.main(["link", "--vault", d, NOTIZ]), 0)
        save.assert_called()
        self.assertEqual(vk.sperre_load(s)["notes"][NOTIZ]["gesperrt"], [KAPPA])

    def test_symlink_wird_beim_laden_nicht_gelesen(self):
        """Fix-Runde 2 (B4): kein Inhaltszugriff auf Symlink oder Ziel; das Ziel wird keine Entitaet."""
        ziel = Path(self.tmp(), "Tau.md")
        ziel.write_text(ent("werkzeug"), encoding="utf-8")
        rel = "03 Bereiche/Tools/Tau.md"
        d = self.bau({NOTIZ: FM + "Tau und Kappa.\n"})
        os.makedirs(os.path.join(d, "03 Bereiche/Tools"))
        os.symlink(ziel, os.path.join(d, rel))
        gelesen = []
        os_open, b_open = os.open, open

        def zaehl_os(pfad, *a, **kw):
            gelesen.append(os.fspath(pfad))
            return os_open(pfad, *a, **kw)

        def zaehl_open(pfad, *a, **kw):
            gelesen.append(os.fspath(pfad) if not isinstance(pfad, int) else "")
            return b_open(pfad, *a, **kw)
        with mock.patch("os.open", zaehl_os), mock.patch("builtins.open", zaehl_open):
            v = vk.load_vault(d)
        self.assertNotIn(os.path.join(d, rel), gelesen)
        self.assertNotIn(str(ziel), gelesen)
        self.assertNotIn(rel, v.ents)
        self.assertEqual(v.texts[rel], "")
        self.assertEqual(v.nicht_verarbeitbar[rel], "symbolischer Link")
        self.assertIn(os.path.join(d, NOTIZ), gelesen)  # Gegenrichtung: regulaere Quelle gelesen
        self.assertEqual(vk.link_note(v, NOTIZ, set())[0], FM + "Tau und [[Kappa]].\n")
        # Gegenrichtung: als regulaere Datei ist Tau eine Entitaet und Linkziel
        os.unlink(os.path.join(d, rel))
        shutil.copy(ziel, os.path.join(d, rel))
        self.assertEqual(vk.link_note(vk.load_vault(d), NOTIZ, set())[0], FM + "[[Tau]] und [[Kappa]].\n")

    def test_nur_mtime_geaendert_verwirft(self):
        p = Path(self.tmp(), "n.md")
        p.write_bytes(b"Kappa\n")
        alt = vk.lesestand(str(p))
        os.utime(p, ns=(alt.mtime_ns, alt.mtime_ns + 2_000_000_000))
        with mock.patch.object(vk, "_tauschen", wraps=vk._tauschen) as tausch:
            with self.assertRaises(vk.SchreibKonflikt) as cm:
                vk.write_note(str(p), "Kappa\n", "[[Kappa]]\n", alt)
        tausch.assert_not_called()  # Pruefung vor dem Tausch greift, nicht erst die Nachpruefung
        self.assertIn(vk.GRUND_KONFLIKT, str(cm.exception))
        self.assertEqual(p.read_bytes(), b"Kappa\n")
        self.assertEqual(os.listdir(p.parent), ["n.md"])

    def test_ersatz_mit_gleichen_bytes_verwirft(self):
        p = Path(self.tmp(), "n.md")
        p.write_bytes(b"Kappa\n")
        alt = vk.lesestand(str(p))
        neu = p.with_name("ersatz")
        neu.write_bytes(alt.raw)
        os.utime(neu, ns=(alt.mtime_ns, alt.mtime_ns))
        os.replace(neu, p)
        self.assertFalse(vk.unveraendert(str(p), alt))
        with self.assertRaises(vk.SchreibKonflikt):
            vk.write_note(str(p), "Kappa\n", "[[Kappa]]\n", alt)
        self.assertEqual(p.read_bytes(), b"Kappa\n")

    def test_unveraendert_gleich_und_verschwunden(self):
        p = Path(self.tmp(), "n.md")
        p.write_bytes(b"Kappa\n")
        alt = vk.lesestand(str(p))
        self.assertTrue(vk.unveraendert(str(p), alt))
        p.unlink()
        self.assertFalse(vk.unveraendert(str(p), alt))

    def test_lesestand_wechselnder_stand_meldet_nur_diese_datei(self):
        p = Path(self.tmp(), "n.md")
        p.write_bytes(b"Kappa\n")
        echt = os.fstat
        zaehler = []

        def wackelt(fd):
            st = echt(fd)
            zaehler.append(1)
            if len(zaehler) == 2:  # zweiter fstat nach dem Lesen: andere mtime
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid, st.st_gid,
                                       st.st_size, st.st_atime, st.st_mtime + 1, st.st_ctime))
            return st
        with mock.patch.object(vk.os, "fstat", wackelt):
            with self.assertRaises(vk.StandInstabil) as cm:
                vk.lesestand(str(p))
        self.assertIn("beim Lesen", str(cm.exception))
        self.assertIsInstance(cm.exception, OSError)

    def test_load_vault_speichert_stand_und_ueberspringt_wackelnde_datei(self):
        zwei = NB + "Zwei.md"
        d = self.bau({NOTIZ: FM + "Kappa\r\nmehr\r\n", zwei: FM + "Rho GmbH\n"})
        v = vk.load_vault(d)
        st = v.staende[NOTIZ]
        self.assertEqual(st.raw, Path(d, NOTIZ).read_bytes())
        self.assertEqual(st.ino, Path(d, NOTIZ).stat().st_ino)
        self.assertEqual(v.texts[NOTIZ], vl.read(os.path.join(d, NOTIZ)))
        echt = vk.lesestand

        def wackelt(path):
            if path.endswith("Zwei.md"):
                raise vk.StandInstabil("Datei aenderte sich beim Lesen")
            return echt(path)
        with mock.patch.object(vk, "lesestand", wackelt):
            v = vk.load_vault(d)
        self.assertIn(NOTIZ, v.staende)
        self.assertNotIn(zwei, v.staende)
        self.assertEqual(v.texts[zwei], FM + "Rho GmbH\n")

    def test_vault_ohne_staende_bleibt_konstruierbar(self):
        v = vk.Vault("/x", {}, {}, None, {})
        self.assertEqual(v.staende, {})
        with self.assertRaises(Exception):
            vk.Dateistand(b"", 0, 0, 0).raw = b"x"  # unveraenderlich

    def test_fremdschreiben_zwischen_pruefung_und_rename(self):
        p = Path(self.tmp(), "n.md")
        p.write_bytes(b"Kappa\n")
        alt = vk.lesestand(str(p))
        fremd = b"Kappa mit vollstaendigem fremdem Schluss.\n"
        tauschen = vk._tauschen
        aufrufe = []

        def konkurrenz(temp, ziel):
            if not aufrufe:
                Path(ziel).write_bytes(fremd)
            aufrufe.append((temp, ziel))
            return tauschen(temp, ziel)

        # P4 (Festlegung Lead): Konflikt ist eine Ausnahme, kein False; die Meldung schreibt der Aufrufer.
        with mock.patch.object(vk, "_tauschen", konkurrenz):
            with self.assertRaises(vk.SchreibKonflikt) as cm:
                vk.write_note(str(p), "Kappa\n", "[[Kappa]]\n", alt)
        self.assertTrue(aufrufe)
        self.assertEqual(p.read_bytes(), fremd)
        self.assertIn("verworfen", str(cm.exception))
        self.assertEqual(os.listdir(p.parent), ["n.md"])

    def test_fremdersatz_zwischen_pruefung_und_rename(self):
        """Fremder Ersatz per rename (neue Inode, wie Obsidian) kurz vor dem Tausch: Fremdfassung bleibt."""
        p = Path(self.tmp(), "n.md")
        p.write_bytes(b"Kappa\n")
        alt = vk.lesestand(str(p))
        fremd = b"Kappa, von Obsidian ersetzt.\n"
        tauschen = vk._tauschen
        aufrufe = []

        def konkurrenz(temp, ziel):
            if not aufrufe:
                ersatz = Path(ziel).with_name("ersatz")
                ersatz.write_bytes(fremd)
                os.replace(ersatz, ziel)
            aufrufe.append((temp, ziel))
            return tauschen(temp, ziel)
        with mock.patch.object(vk, "_tauschen", konkurrenz):
            with self.assertRaises(vk.SchreibKonflikt):
                vk.write_note(str(p), "Kappa\n", "[[Kappa]]\n", alt)
        self.assertEqual(p.read_bytes(), fremd)
        self.assertEqual(os.listdir(p.parent), ["n.md"])

    def test_zweite_konkurrenz_behaelt_beide_fassungen(self):
        """Aendert sich das Ziel nach dem Tausch erneut, wird nicht zurueckgetauscht und nichts geloescht:
        die verdraengte Fremdfassung bleibt unter dem gemeldeten Sicherungspfad."""
        p = Path(self.tmp(), "n.md")
        p.write_bytes(b"Kappa\n")
        alt = vk.lesestand(str(p))
        fremd1, fremd2 = b"erste fremde Fassung\n", b"zweite fremde Fassung\n"
        tauschen = vk._tauschen
        aufrufe = []

        def konkurrenz(temp, ziel):
            if not aufrufe:
                Path(ziel).write_bytes(fremd1)
            aufrufe.append((temp, ziel))
            r = tauschen(temp, ziel)
            if len(aufrufe) == 1:
                ersatz = Path(ziel).with_name("ersatz")
                ersatz.write_bytes(fremd2)
                os.replace(ersatz, ziel)
            return r
        with mock.patch.object(vk, "_tauschen", konkurrenz):
            with self.assertRaises(vk.SchreibKonflikt) as cm:
                vk.write_note(str(p), "Kappa\n", "[[Kappa]]\n", alt)
        self.assertEqual(len(aufrufe), 1)
        self.assertEqual(p.read_bytes(), fremd2)
        rest = [n for n in os.listdir(p.parent) if n != "n.md"]
        self.assertEqual(len(rest), 1)
        sicherung = os.path.join(p.parent, rest[0])
        self.assertEqual(Path(sicherung).read_bytes(), fremd1)
        self.assertIn(sicherung, str(cm.exception))
        self.assertTrue(rest[0].startswith(".") and not rest[0].endswith(".md"), rest[0])

    def test_tauschen_tauscht_inodes_auf_diesem_dateisystem(self):
        d = self.tmp()
        a, b = Path(d, "a"), Path(d, "b")
        a.write_bytes(b"A")
        b.write_bytes(b"B")
        ia, ib = a.stat().st_ino, b.stat().st_ino
        vk._tauschen(str(a), str(b))
        self.assertEqual((a.read_bytes(), b.read_bytes()), (b"B", b"A"))
        self.assertEqual((a.stat().st_ino, b.stat().st_ino), (ib, ia))
        with self.assertRaises(OSError):
            vk._tauschen(str(Path(d, "fehlt")), str(b))  # Tausch braucht beide Dateien

    def test_ohne_tauschunterstuetzung_abbruch_mit_fehler(self):
        d = self.tmp()
        p = Path(d, "n.md")
        p.write_bytes(b"alt\n")
        err = io.StringIO()
        with mock.patch.object(vk.sys, "platform", "linux"), contextlib.redirect_stderr(err):
            self.assertFalse(vk.write_note(str(p), "alt\n", "neu\n"))
        self.assertEqual(p.read_bytes(), b"alt\n")
        self.assertEqual(os.listdir(d), ["n.md"])
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1, err.getvalue())
        self.assertIn("nicht unterst", err.getvalue())

    def test_tauschfehler_erhaelt_original(self):
        d = self.tmp()
        p = Path(d, "n.md")
        p.write_bytes(b"alt Kappa\n")
        ino = p.stat().st_ino

        def kaputt(temp, ziel):
            raise OSError(5, "Eingabe-/Ausgabefehler")
        err = io.StringIO()
        with mock.patch.object(vk, "_tauschen", kaputt), contextlib.redirect_stderr(err):
            self.assertFalse(vk.write_note(str(p), "alt Kappa\n", "alt [[Kappa]]\n"))
        self.assertEqual(p.read_bytes(), b"alt Kappa\n")
        self.assertEqual(p.stat().st_ino, ino)
        self.assertEqual(os.listdir(d), ["n.md"])
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1, err.getvalue())

    def test_cli_konkurrenz_meldet_verworfen_und_behaelt_fremdfassung(self):
        """Bestandsaufrufer CLI link faengt SchreibKonflikt: eine stderr-Zeile, Exit 0, not_written,
        Fremdfassung bleibt, Sperrzustand nicht gespeichert."""
        d = self.bau({NOTIZ: FM + "Kappa\n"})
        p = Path(d, NOTIZ)
        fremd = (FM + "Kappa und ein fremder Schluss" + chr(0xE4) + ".\n").encode("utf-8")
        tauschen = vk._tauschen
        aufrufe = []

        def konkurrenz(temp, ziel):
            if not aufrufe:
                Path(ziel).write_bytes(fremd)
            aufrufe.append(1)
            return tauschen(temp, ziel)
        s = os.path.join(self.tmp(), "s.json")
        js = os.path.join(self.tmp(), "out.json")
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"AUTO_LINK_SPERRE": s}), mock.patch.object(vk, "_tauschen", konkurrenz), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(vk.main(["link", "--vault", d, "--json", js, NOTIZ]), 0)
        self.assertEqual(p.read_bytes(), fremd)
        zeilen = err.getvalue().strip().splitlines()
        self.assertEqual(len(zeilen), 2, err.getvalue())  # Meldung + "1 Notizen nicht geschrieben"
        self.assertIn(vk.GRUND_KONFLIKT, zeilen[0])
        self.assertEqual(zeilen[1], "1 Notizen nicht geschrieben")
        with open(js, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["not_written"], [NOTIZ])
        self.assertEqual(vk.sperre_load(s)["notes"].get(NOTIZ, {}).get("gesetzt", []), [])
        self.assertEqual(sorted(os.listdir(p.parent)), ["Test.md"])

    def test_link_and_record_konflikt_und_schreibfehler_getrennt(self):
        """P4 beide Richtungen: SchreibKonflikt -> Grund verworfen, False aus write_note -> nicht geschrieben."""
        d = self.bau({NOTIZ: FM + "Kappa\n"})
        s = os.path.join(self.tmp(), "s.json")
        for wirkung, grund in ((vk.SchreibKonflikt(vk.GRUND_KONFLIKT), vk.GRUND_KONFLIKT),
                               (lambda *a: False, "nicht geschrieben")):
            v = vk.load_vault(d)
            err = io.StringIO()
            with mock.patch.object(vk, "write_note", side_effect=wirkung) as wn, contextlib.redirect_stderr(err):
                ok, ch, fehler = vk.link_and_record(v, NOTIZ, vk.sperre_load(s), s, False)
            self.assertFalse(ok)
            self.assertEqual(fehler, grund)
            # Task 4: Unter der Sperre neu geladen; der vorab geladene Stand ist nur Erwartung, also
            # gleicher (nicht derselbe) Stand als 4. Argument.
            self.assertEqual(wn.call_args.args[3], v.staende[NOTIZ])
            if grund == vk.GRUND_KONFLIKT:
                self.assertEqual(len(err.getvalue().strip().splitlines()), 1, err.getvalue())
                self.assertIn(vk.GRUND_KONFLIKT, err.getvalue())

    def test_veralteter_ladestand_wird_verworfen(self):
        """Aendert sich die Notiz zwischen load_vault und Schreiben (gleiche Bytes, neue mtime), wird
        nicht geschrieben: kein nachtraegliches Ermitteln der mtime vor dem Schreiben."""
        d = self.bau({NOTIZ: FM + "Kappa\n"})
        s = os.path.join(self.tmp(), "s.json")
        v = vk.load_vault(d)
        p = Path(d, NOTIZ)
        st = vk.lesestand(str(p))
        os.utime(p, ns=(st.mtime_ns, st.mtime_ns + 3_000_000_000))
        with contextlib.redirect_stderr(io.StringIO()) as err:
            ok, _ch, fehler = vk.link_and_record(v, NOTIZ, vk.sperre_load(s), s, False)
        self.assertFalse(ok)
        self.assertEqual(fehler, vk.GRUND_KONFLIKT)
        self.assertEqual(p.read_bytes(), (FM + "Kappa\n").encode())
        self.assertIn("verworfen", err.getvalue())

    def test_keine_quelle_kontext_und_wurzeldateien(self):
        for rel in ["00 Kontext/Claude.MD/History/2026-10-02.md", "00 Kontext/Claude.MD/Changelog.md",
                    *sorted(vl.ROOT_SYSTEM_FILES)]:
            self.assertFalse(vk.is_source(rel), rel)
        self.assertTrue(vk.is_source("00 Kontext/Schreibstil.md"))
        self.assertTrue(vk.is_source("Notiz.md"))
        self.assertEqual(self.link(FM + "Kappa.\n", rel="CLAUDE.md"), (None, []))

    def test_pfad_ohne_endung_nur_token(self):
        new, _ = self.link(FM + "Ordner a/b Kappa hier.\n")
        self.assertEqual(new, FM + "Ordner a/b [[Kappa]] hier.\n")

    def test_write_note_schreibgeschuetzt_liefert_false(self):
        d = self.tmp()
        p = os.path.join(d, "n.md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("alt\n")
        os.chmod(p, 0o444)
        self.addCleanup(os.chmod, p, 0o644)
        self.assertFalse(vk.write_note(p, "alt\n", "neu\n"))
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "alt\n")

    def test_cli_schreibgeschuetzt_nicht_geschrieben_und_weiter(self):
        zwei = "03 Bereiche/Notizen/Zwei.md"
        d = self.bau({NOTIZ: FM + "Kappa\n", zwei: FM + "Rho GmbH\n"})
        p = os.path.join(d, NOTIZ)
        os.chmod(p, 0o444)
        self.addCleanup(os.chmod, p, 0o644)
        js = os.path.join(self.tmp(), "out.json")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(vk.main(["link", "--vault", d, "--json", js, "--alle"]), 0)
        self.assertEqual(out.getvalue().splitlines()[-1], "1 Links in 1 Notizen")
        self.assertIn("1 Notizen nicht geschrieben", err.getvalue())
        with open(js, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["not_written"], [NOTIZ])
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), FM + "Kappa\n")
        with open(os.path.join(d, zwei), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), FM + "[[Rho GmbH]]\n")

    P4 = r"""
import os, sys, signal, resource
sys.path.insert(0, sys.argv[1])
import verknuepfen as vk
p = os.path.join(sys.argv[2], "n.md")
old = "Vorne Kappa und ein wichtiger Schluss.\n"
new = "Vorne [[Kappa]] und ein wichtiger Schluss.\n"
with open(p, "w", encoding="utf-8") as fh:
    fh.write(old)
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (len(old.encode()), resource.RLIM_INFINITY))
r = vk.write_note(p, old, new)
resource.setrlimit(resource.RLIMIT_FSIZE, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
print(r)
print(open(p, encoding="utf-8").read() == old)
"""

    def test_write_note_schreibfehler_laesst_datei_unveraendert(self):
        # Probe P4 aus dem Re-Review: Dateigroessenlimit auf alter Laenge spielt vollen Datentraeger nach
        d, t = self.tmp(), self.tmp()
        env = dict(os.environ, TMPDIR=t, VERKNUEPFEN_TEST="1")
        r = subprocess.run([sys.executable, "-I", "-c", self.P4, os.path.dirname(os.path.abspath(vk.__file__)), d],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.stdout.splitlines(), ["False", "True"], r.stderr)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)
        self.assertEqual(os.listdir(t), [], "Sicherung nach gelungenem Zurueckschreiben nicht entfernt")

    def test_temp_schreibfehler_laesst_original_und_keine_reste(self):
        d = self.tmp()
        p = Path(d, "n.md")
        p.write_bytes(b"alt Kappa\n")
        ino = p.stat().st_ino

        def kaputt(fh, data):
            raise OSError(5, "Eingabe-/Ausgabefehler")
        err = io.StringIO()
        with mock.patch.object(vk, "_write_all", kaputt), contextlib.redirect_stderr(err):
            self.assertFalse(vk.write_note(str(p), "alt Kappa\n", "alt [[Kappa]]\n"))
        self.assertEqual(p.read_bytes(), b"alt Kappa\n")
        self.assertEqual(p.stat().st_ino, ino)
        self.assertEqual(os.listdir(d), ["n.md"])
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1, err.getvalue())

    def test_cli_eine_stderr_zeile_je_notiz(self):
        d = self.bau({NOTIZ: FM + "Kappa\n"})
        p = os.path.join(d, NOTIZ)
        os.chmod(p, 0o444)
        self.addCleanup(os.chmod, p, 0o644)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            vk.main(["link", "--vault", d, NOTIZ])
        zeilen = err.getvalue().strip().splitlines()
        self.assertEqual(len([z for z in zeilen if NOTIZ in z]), 1, zeilen)

    # --- CLI ---
    def test_cli_ausgabe_und_dry_run(self):
        d = self.bau({NOTIZ: FM + "Kappa\n\nund Rho.\n"})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(vk.main(["link", "--vault", d, "--dry-run", os.path.join(d, NOTIZ)]), 0)
        self.assertEqual(out.getvalue().splitlines(), [
            NOTIZ + ":4 [[Kappa]]", NOTIZ + ":6 [[Rho GmbH|Rho]]", "2 Links in 1 Notizen"])
        with open(os.path.join(d, NOTIZ), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), FM + "Kappa\n\nund Rho.\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(vk.main(["link", "--vault", d, NOTIZ]), 0)
        with open(os.path.join(d, NOTIZ), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), FM + "[[Kappa]]\n\nund [[Rho GmbH|Rho]].\n")


class RelPfad(Basis):
    """_rel: relative Pfade werden normalisiert (./, //, /./, ..), Ausbruch aus dem Vault bleibt abgelehnt."""

    def vault(self, extra=None):
        files = {NOTIZ: FM + "Kappa\n", NB + "A.md": "Tau GmbH, Pi GmbH.\n", NB + "B.md": "Tau GmbH.\n"}
        files.update(extra or {})
        d = self.bau(files)
        return d, vk.load_vault(d)

    def test_rel_normalisiert_relative_pfade(self):
        _, v = self.vault()
        for roh in ("./" + NOTIZ, "03 Bereiche/./Notizen/Test.md", "03 Bereiche//Notizen/Test.md",
                    "03 Bereiche/x/../Notizen/Test.md", "././" + NOTIZ, NOTIZ):
            with self.subTest(roh):
                self.assertEqual(vk._rel(v, roh), NOTIZ)

    def test_rel_ausbruch_bleibt_abgelehnt(self):
        d, v = self.vault()
        for roh in ("../" + NOTIZ, "03 Bereiche/../../" + NOTIZ, "./../" + NOTIZ,
                    "../" + os.path.basename(d) + "/" + NOTIZ):
            with self.subTest(roh):
                self.assertIsNone(vk._rel(v, roh))

    def test_rel_absolut_und_unbekannt_wie_vorher(self):
        d, v = self.vault()
        self.assertEqual(vk._rel(v, os.path.join(d, NOTIZ)), NOTIZ)
        self.assertIsNone(vk._rel(v, "/gibt/es/nicht.md"))
        self.assertIsNone(vk._rel(v, "gibt/es/nicht.md"))
        self.assertIsNone(vk._rel(v, "./gibt/es/nicht.md"))

    def test_rel_nfd_mit_punkt_schraegstrich(self):
        rel = unicodedata.normalize("NFC", "03 Bereiche/Notizen/Bär.md")
        _, v = self.vault({rel: "x\n"})
        self.assertEqual(vk._rel(v, "./" + unicodedata.normalize("NFD", rel)), rel)

    def test_rel_relativ_gilt_zum_vault_nicht_zum_arbeitsverzeichnis(self):
        d, v = self.vault()
        alt = os.getcwd()
        os.chdir(os.path.join(d, "03 Bereiche"))
        self.addCleanup(os.chdir, alt)
        self.assertEqual(vk._rel(v, "./" + NOTIZ), NOTIZ)
        self.assertIsNone(vk._rel(v, "./Notizen/Test.md"))

    def test_cli_link_mit_punkt_schraegstrich(self):
        d, _ = self.vault()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = vk.main(["link", "--vault", d, "--dry-run", "./" + NOTIZ])
        self.assertEqual(code, 0, err.getvalue())

    def test_cli_kandidaten_mit_punkt_schraegstrich(self):
        d, _ = self.vault()
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = vk.main(["kandidaten", "--vault", d, "--notiz", "./" + NB + "B.md"])
        self.assertEqual(code, 0, err.getvalue())

    def test_cli_ausbruch_wird_gemeldet(self):
        d, _ = self.vault()
        for argv in (["link", "--vault", d, "--dry-run", "../" + NOTIZ],
                     ["kandidaten", "--vault", d, "--notiz", "../" + NOTIZ]):
            with self.subTest(argv[0]):
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    self.assertEqual(vk.main(argv), 1)
                self.assertIn("Notiz nicht im Vault", err.getvalue())


# --- Je Schutzregel ein Fall: geschuetzte Erwaehnung bleibt, die zweite, freie wird verlinkt ---
SCHUTZ = {
    "frontmatter": ("---\ntags: [test]\nbeschreibung: Kappa\n---\n", ""),
    "codeblock_backticks": (FM, "```\nKappa\n```\n"),
    "codeblock_tilden": (FM, "~~~\nKappa\n~~~\n"),
    "eingerueckter_code_leerzeichen": (FM, "Text\n\n    Kappa\n"),
    "eingerueckter_code_tab": (FM, "Text\n\n\tKappa\n"),
    "zitat": (FM, "> Kappa sagt\n"),
    "callout": (FM, "> [!note] Hinweis\n> Kappa hier\n"),
    "inline_code": (FM, "Befehl `Kappa` hier\n"),
    "wikilink": (FM, "Siehe [[Rho GmbH|Kappa]] hier\n"),
    "markdownlink": (FM, "Siehe [Kappa](Ziel) hier\n"),
    "url": (FM, "Siehe <http://localhost:8080?q=Kappa> hier\n"),
    "hashtag": (FM, "Stichwort #Kappa hier\n"),
    "pfad": (FM, "Ablage Ordner\\Kappa hier\n"),
    "domain": (FM, "Seite www.kappa-tool.de und kappa.io hier\n"),
    "codeblock_in_liste_tab": (FM, "- Schritt\n\t- Unter\n\t\t```bash\n\t\tkappa deploy\n\t\t```\n"),
    "codeblock_in_liste_leerzeichen": (FM, "- Schritt\n    - Unter\n        ```\n        kappa deploy\n        ```\n"),
    # Proben P1/P2 aus dem Re-Review: eingerueckte Fence-Zeile im Fence schliesst den Block nicht
    "fence_im_fence_markdown": (FM, "```markdown\n- Schritt\n    ```bash\n    kappa deploy\n    ```\n```\n\n"
                                    "Text\n\n```\nkappa run\n```\n"),
    "fence_im_docstring": (FM, '```python\ndef f():\n    """\n    Beispiel:\n    ```\n    Kappa starten\n'
                               '    ```\n    """\n```\n'),
    # Tab zaehlt als 4: Fence mit Tab geoeffnet, mit 6 Leerzeichen geschlossen (6 <= 4 + 3)
    "fence_tab_als_vier": (FM, "- a\n\t```\n\tkappa x\n      ```\n"),
    "ueberschrift": (FM, "## Kappa im Einsatz\n"),
    "ueberschrift_h6": (FM, "###### Kappa\n"),
    "pfad_mit_leerzeichen": (FM, "Datei 03 Bereiche/X/2026-10-15 Omega Kappa Tabelle.md hier\n"),
    "pfad_mit_leerzeichen_klammer": (FM, "(04 Ressourcen/R/2026 Kappa Plan.pdf) hier\n"),
    "referenzlink": (FM, "Siehe [Kappa][1].\n\n[1]: https://beispiel.de\n"),
    "referenzdefinition": (FM, "[kappa]: ziel\n"),
    "fussnote": (FM, "Text[^kappa].\n\n[^kappa]: Anmerkung\n"),
    "obsidian_kommentar": (FM, "%% Kappa\nnoch Kappa %%\n"),
    "html_kommentar": (FM, "<!-- Kappa\n-->\n"),
}


def _schutz_test(kopf, geschuetzt):
    def test(self):
        body = kopf + geschuetzt + "\nFrei: Kappa.\n"
        new, ch = self.link(body)
        self.assertIsNotNone(new, "freie Erwaehnung wurde nicht verlinkt")
        self.assertEqual(new, kopf + geschuetzt + "\nFrei: [[Kappa]].\n")
        self.assertEqual(len(ch), 1)
    return test


for _name, (_kopf, _geschuetzt) in SCHUTZ.items():
    setattr(Link, "test_schutz_" + _name, _schutz_test(_kopf, _geschuetzt))


class NurSichtbareLinks(Basis):
    """Fix-Welle 3: Ein Link, den note_links nicht sieht, entfaellt (sonst sperrt ihn der naechste Lauf)."""

    def sichtbar(self, body):
        d = self.bau({NOTIZ: body})
        v = vk.load_vault(d)
        new, changes = vk.link_note(v, NOTIZ, set())
        if new is not None:
            seen = vk.linked_targets(NOTIZ, new, v.resolver)
            for c in changes:
                self.assertIn(c["entity"], seen, new)
        return new, changes

    def test_eckige_klammer_wird_kein_dreifachlink(self):
        new, changes = self.sichtbar(FM + "Siehe [Kappa] hier.\n")
        self.assertNotIn("[[[", new or "")
        self.assertEqual([c["entity"] for c in changes], [])

    def test_html_kommentar_mit_backtick(self):
        new, changes = self.sichtbar(FM + "<!-- ` --> Kappa hier ` x\n")
        self.assertEqual([c["entity"] for c in changes], [])

    def test_fence_divergenz(self):
        new, changes = self.sichtbar(FM + "- Liste\n    ```python\n    x = 1\n```\nText mit Kappa danach.\n")
        self.assertEqual([c["entity"] for c in changes], [])

    def test_sichtbare_entitaet_bleibt_neben_unsichtbarer(self):
        new, changes = self.sichtbar(FM + "Rho und [Kappa] hier.\n")
        self.assertEqual(new, FM + "[[Rho GmbH|Rho]] und [Kappa] hier.\n")
        self.assertEqual([c["entity"] for c in changes], [RHO])


class Zeilenenden(Basis):
    """Fix-Welle 6: CRLF-Notizen werden geschrieben, die Zeilenenden bleiben."""

    def datei(self, raw):
        d = self.tmp()
        p = os.path.join(d, "n.md")
        with open(p, "wb") as fh:
            fh.write(raw)
        return p

    def bytes_(self, p):
        with open(p, "rb") as fh:
            return fh.read()

    def test_crlf_wird_geschrieben_und_bleibt_crlf(self):
        p = self.datei(b"---\r\ntags: [t]\r\n---\r\nKappa hier.\r\n")
        old = vl.read(p)
        self.assertTrue(vk.write_note(p, old, old.replace("Kappa", "[[Kappa]]")))
        self.assertEqual(self.bytes_(p), b"---\r\ntags: [t]\r\n---\r\n[[Kappa]] hier.\r\n")

    def test_gemischte_zeilenenden_bleiben_unberuehrt(self):
        raw = b"a\r\nKappa hier.\n"
        p = self.datei(raw)
        old = vl.read(p)
        self.assertFalse(vk.write_note(p, old, old.replace("Kappa", "[[Kappa]]")))
        self.assertEqual(self.bytes_(p), raw)

    def test_crlf_geaendert_seit_lesen(self):
        p = self.datei(b"anders\r\n")
        with self.assertRaises(vk.SchreibKonflikt):
            vk.write_note(p, "alt\n", "neu\n")
        self.assertEqual(self.bytes_(p), b"anders\r\n")

    def test_crlf_ueber_cli(self):
        d = self.bau({})
        p = os.path.join(d, NOTIZ)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(b"---\r\ntags: [t]\r\n---\r\nKappa hier.\r\n")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(vk.main(["link", "--vault", d, p]), 0)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(self.bytes_(p), b"---\r\ntags: [t]\r\n---\r\n[[Kappa]] hier.\r\n")


class Sperrfrist(Basis):
    """Die Dateisperre wartet hoechstens eine Frist (VERKNUEPFEN_SPERRFRIST), dann Abbruch."""

    def lies(self, d):
        with open(os.path.join(d, NOTIZ), "rb") as fh:
            return fh.read()

    def sperrpfad(self):
        return os.path.join(self.tmp(), "sperre.json")

    @contextlib.contextmanager
    def fremd_gehalten(self, sperre_pfad):
        import fcntl
        fh = open(sperre_pfad + ".lock", "a")
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fh.close()

    def mit_obergrenze(self, fn, grenze=5.0):
        """Fuehrt fn in einem Thread aus; haengt fn, scheitert der Test statt zu blockieren."""
        import threading
        erg = {}
        t = threading.Thread(target=lambda: erg.setdefault("wert", fn()), daemon=True)
        t.start()
        t.join(grenze)
        self.assertFalse(t.is_alive(), "haengt ueber die Obergrenze")
        return erg["wert"]

    def test_belegte_sperre_kehrt_nach_frist_zurueck(self):
        pfad = self.sperrpfad()
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.3"}):
            with self.fremd_gehalten(pfad):
                t0 = time.monotonic()
                lk = self.mit_obergrenze(lambda: vk._sperre_lock(pfad))
                dauer = time.monotonic() - t0
        self.assertIs(lk, vk.SPERRE_BELEGT)
        self.assertGreaterEqual(dauer, 0.25)
        self.assertLess(dauer, 3.0)

    def test_belegte_sperre_laesst_notiz_unveraendert(self):
        d = self.bau({NOTIZ: FM + "Wir setzen das Kappa Tool ein.\n"})
        v = vk.load_vault(d)
        vorher = self.lies(d)
        pfad = self.sperrpfad()
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.3"}):
            with self.fremd_gehalten(pfad), contextlib.redirect_stderr(err):
                ok, changes, grund = self.mit_obergrenze(
                    lambda: vk.link_and_record(v, NOTIZ, {}, pfad, False))
        self.assertFalse(ok)
        self.assertEqual(changes, [])  # Fix-Runde 1 (I3): ohne Sperre keine Berechnung aus dem Vorab-Stand
        self.assertIn("Sperre belegt", grund)
        self.assertNotIn("nicht schreibbar", grund)
        self.assertEqual(self.lies(d), vorher)
        self.assertFalse(os.path.exists(pfad), "Zustandsdatei darf bei Fristablauf nicht entstehen")
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1)
        self.assertIn("Sperre belegt", err.getvalue())

    def test_belegte_sperre_laesst_zustandsdatei_unveraendert(self):
        d = self.bau({NOTIZ: FM + "Wir setzen das Kappa Tool ein.\n"})
        v = vk.load_vault(d)
        pfad = self.sperrpfad()
        roh = b'{"notes":   {}}  \n'
        with open(pfad, "wb") as fh:
            fh.write(roh)
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.3"}):
            with self.fremd_gehalten(pfad), contextlib.redirect_stderr(io.StringIO()):
                self.mit_obergrenze(lambda: vk.link_and_record(v, NOTIZ, {}, pfad, False))
        with open(pfad, "rb") as fh:
            self.assertEqual(fh.read(), roh)

    def test_anderer_oserror_beim_sperren_liefert_none(self):
        import errno
        import fcntl
        pfad = self.sperrpfad()
        geoeffnet = []
        echt_open = open

        def merk_open(*a, **k):
            fh = echt_open(*a, **k)
            geoeffnet.append(fh)
            return fh
        with mock.patch.object(fcntl, "flock", side_effect=OSError(errno.ENOLCK, "keine Sperren")), \
                mock.patch("builtins.open", merk_open):
            lk = vk._sperre_lock(pfad)
        self.assertIsNone(lk)
        self.assertTrue(geoeffnet and all(f.closed for f in geoeffnet))

    def test_eacces_gilt_nicht_als_belegt(self):
        import errno
        import fcntl
        pfad = self.sperrpfad()
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.3"}), \
                mock.patch.object(fcntl, "flock", side_effect=PermissionError(errno.EACCES, "verweigert")):
            t0 = time.monotonic()
            lk = vk._sperre_lock(pfad)
            self.assertLess(time.monotonic() - t0, 0.2)
        self.assertIsNone(lk)

    def test_wartepfad_bekommt_sperre_nach_freigabe(self):
        import fcntl
        import threading
        pfad = self.sperrpfad()
        fremd = open(pfad + ".lock", "a")
        fcntl.flock(fremd, fcntl.LOCK_EX)
        timer = threading.Timer(0.2, fremd.close)
        timer.start()
        try:
            t0 = time.monotonic()
            lk = self.mit_obergrenze(lambda: vk._sperre_lock(pfad, 3.0))
            dauer = time.monotonic() - t0
        finally:
            timer.join()
        self.assertIsNot(lk, vk.SPERRE_BELEGT)
        self.assertTrue(hasattr(lk, "close"))
        lk.close()
        self.assertGreaterEqual(dauer, 0.15)
        self.assertLess(dauer, 2.0)

    def test_frist_nach_oben_gekappt(self):
        self.assertEqual(vk.SPERRFRIST_MAX, 12.0)
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "20"}):
            self.assertEqual(vk._sperrfrist(), 12.0)
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "11.5"}):
            self.assertEqual(vk._sperrfrist(), 11.5)

    def test_frist_null_ein_versuch(self):
        pfad = self.sperrpfad()
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0"}):
            lk = vk._sperre_lock(pfad)
            self.assertTrue(hasattr(lk, "close"))
            lk.close()
            with self.fremd_gehalten(pfad):
                t0 = time.monotonic()
                lk = self.mit_obergrenze(lambda: vk._sperre_lock(pfad))
                self.assertLess(time.monotonic() - t0, 0.04)
        self.assertIs(lk, vk.SPERRE_BELEGT)

    def test_minus_null_erscheint_als_null(self):
        d = self.bau({NOTIZ: FM + "Wir setzen das Kappa Tool ein.\n"})
        v = vk.load_vault(d)
        pfad = self.sperrpfad()
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "-0"}):
            self.assertEqual(str(vk._sperrfrist()), "0.0")
            with self.fremd_gehalten(pfad), contextlib.redirect_stderr(io.StringIO()):
                _ok, _c, grund = self.mit_obergrenze(lambda: vk.link_and_record(v, NOTIZ, {}, pfad, False))
        self.assertIn("Frist 0 s", grund)
        self.assertNotIn("-0", grund)

    def test_kein_versuch_nach_fristablauf(self):
        import errno
        import fcntl
        pfad = self.sperrpfad()
        zeit = [0.0]
        versuche = []

        def flock(*a):
            versuche.append(zeit[0])
            raise BlockingIOError(errno.EAGAIN, "belegt")

        def schlafe(s):
            zeit[0] += s + 1.0  # Schlaf ueberzieht die Frist
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.5"}), \
                mock.patch.object(fcntl, "flock", flock), \
                mock.patch.object(vk.time, "monotonic", lambda: zeit[0]), \
                mock.patch.object(vk.time, "sleep", schlafe):
            lk = vk._sperre_lock(pfad)
        self.assertIs(lk, vk.SPERRE_BELEGT)
        self.assertEqual(len(versuche), 1)

    def test_belegte_sperre_meldet_immer_fehler(self):
        """Fix-Runde 1 (I3, ersetzt test_belegte_sperre_ohne_arbeit_meldet_nichts): Der vorab geladene
        Vault ist nur Erwartung. Ohne Sperre wird daraus nichts berechnet; belegte Sperre ist immer ein
        Fehler, auch wenn der vorab geladene Text keine Arbeit zeigte, die Notiz inzwischen aber schon."""
        d = self.bau({NOTIZ: FM + "Nichts zu verlinken.\n"})
        v = vk.load_vault(d)
        with open(os.path.join(d, NOTIZ), "w", encoding="utf-8") as fh:
            fh.write(FM + "Jetzt mit Kappa.\n")
        pfad = self.sperrpfad()
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.3"}):
            with self.fremd_gehalten(pfad), contextlib.redirect_stderr(err):
                ok, ch, grund = self.mit_obergrenze(lambda: vk.link_and_record(v, NOTIZ, {}, pfad, False))
        self.assertEqual((ok, ch), (False, []))
        self.assertIsNotNone(grund, "belegte Sperre still als 'nichts zu tun' gemeldet")
        self.assertIn("Sperre belegt", grund)
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1)
        self.assertEqual(self.lies(d), (FM + "Jetzt mit Kappa.\n").encode())

    def test_freie_sperre_greift_sofort(self):
        pfad = self.sperrpfad()
        t0 = time.monotonic()
        lk = vk._sperre_lock(pfad)
        dauer = time.monotonic() - t0
        self.assertTrue(hasattr(lk, "close"))
        lk.close()
        self.assertLess(dauer, 0.2)

    def test_ungueltige_frist_nimmt_vorgabe(self):
        for wert in ("abc", "", "-1", "nan", "inf"):
            with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": wert}):
                self.assertEqual(vk._sperrfrist(), vk.SPERRFRIST_VORGABE, wert)
        with mock.patch.dict(os.environ, {"VERKNUEPFEN_SPERRFRIST": "0.5"}):
            self.assertEqual(vk._sperrfrist(), 0.5)
        self.assertEqual(vk.SPERRFRIST_VORGABE, 10.0)


class Dienst(Basis):
    def test_link_text_nutzt_is_dienst(self):
        rel = DIENST + "X/Notiz.md"   # Praefix ohne /: nicht dienstlich
        with mit_einstellungen(dienst_ordner=DIENST):
            new, _ = self.link(FM + "Sigma Müller kam.\n", rel=rel)
        self.assertIn("[[Sigma Müller]]", new or "")
        with mock.patch.object(vl, "is_dienst", return_value=True):
            self.assertEqual(self.link(FM + "Sigma Müller kam.\n", rel=rel), (None, []))

    def test_kandidaten_nutzt_is_dienst(self):
        body = FM + "Herr Lambda Theta kam.\n"
        d = self.bau({DIENST + "X/a.md": body, DIENST + "X/b.md": body})
        v = vk.load_vault(d)
        with mit_einstellungen(dienst_ordner=DIENST):
            self.assertEqual([r["name"] for r in vk.kandidaten(v)], ["Lambda Theta"])
        with mock.patch.object(vl, "is_dienst", return_value=True):
            self.assertEqual(vk.kandidaten(v), [])


class EingerueckterCode(Basis):
    def test_listenpunkt_ist_kein_code(self):
        new, _ = self.link(FM + "- a\n\n    - Kappa\n")
        self.assertEqual(new, FM + "- a\n\n    - [[Kappa]]\n")

    def test_vorzeile_text_ist_kein_code(self):
        new, _ = self.link(FM + "Text\n    Kappa\n")
        self.assertEqual(new, FM + "Text\n    [[Kappa]]\n")

    def test_fortsetzung_nach_code(self):
        self.assertEqual(self.link(FM + "Text\n\n    code\n    Kappa\n"), (None, []))


class Kandidaten(Basis):
    def lauf(self, minimum=2):
        v = vk.load_vault(self.kopie("kandidaten"))
        with mit_einstellungen(dienst_ordner=DIENST):
            return {k["name"]: k for k in vk.kandidaten(v, minimum)}, v

    def test_firma_in_zwei_notizen(self):
        k, _ = self.lauf()
        self.assertEqual((k["Tau GmbH"]["art"], k["Tau GmbH"]["notizen"]), ("firma", 3))
        self.assertEqual(len(k["Tau GmbH"]["beispiele"]), 2)

    def test_person_in_einer_notiz_keiner(self):
        k, _ = self.lauf()
        self.assertNotIn("Einzel Allein", k)
        self.assertEqual(k["Lambda Weber"]["art"], "person")

    def test_werkzeug_binnenmajuskel_in_zwei(self):
        k, _ = self.lauf()
        self.assertEqual((k["GitHub"]["art"], k["GitHub"]["notizen"]), ("werkzeug", 3))

    def test_vorhandene_entitaet_keiner(self):
        k, _ = self.lauf()
        for n in ("Rho GmbH", "Sigma Müller", "Kappa"):
            self.assertNotIn(n, k)

    def test_person_nur_unter_dienst_dir_keiner(self):
        k, _ = self.lauf()
        self.assertNotIn("Dienst Person", k)

    def test_firma_nur_im_codeblock_keiner(self):
        k, _ = self.lauf()
        self.assertNotIn("Psi GmbH", k)

    def test_sortierung_anzahl_dann_name(self):
        _, v = self.lauf()
        with mit_einstellungen(dienst_ordner=DIENST):
            res = vk.kandidaten(v)
        self.assertEqual([r["name"] for r in res], ["GitHub", "Tau GmbH", "Lambda Weber"])

    def test_ohne_dienst_ordner_auch_dienstnotizen(self):
        """Ohne dienst_ordner ist nichts dienstlich: die Person aus dem Testordner wird Kandidat."""
        v = vk.load_vault(self.kopie("kandidaten"))
        self.assertIn("Dienst Person", {k["name"] for k in vk.kandidaten(v)})

    def test_minimum_eins_zeigt_einzelne(self):
        k, _ = self.lauf(1)
        self.assertIn("Einzel Allein", k)

    def test_cli_json_und_zeilenlimit(self):
        d = self.kopie("kandidaten")
        out = os.path.join(self.tmp(), "k.json")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = vk.main(["kandidaten", "--vault", d, "--json", out])
        self.assertEqual(code, 0)
        self.assertLessEqual(len(buf.getvalue().splitlines()), 30)
        self.assertIn("GitHub", buf.getvalue())
        with open(out, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)[0]["name"], "GitHub")

    # --- Fix-Runde 1 ---
    def kand(self, files, **kw):
        v = vk.load_vault(self.bau(files))
        return {(k["art"], k["name"]): k for k in vk.kandidaten(v, **kw)}

    def zwei(self, text):
        return {NB + "A.md": text, NB + "B.md": text}

    def test_titelkette_gibt_namen_nicht_dr(self):
        k = self.kand({NB + "A.md": "Herr Dr. Kappa Omega kam.\n", NB + "B.md": "Frau Dr. Kappa Omega rief an.\n",
                       NB + "C.md": "Prof. Dr. Kappa Omega schrieb.\n"})
        self.assertNotIn(("person", "Dr"), k)
        self.assertEqual(k[("person", "Kappa Omega")]["notizen"], 3)

    def test_titel_ohne_name_gibt_kein_dr(self):
        k = self.kand(self.zwei("Herr Dr. kam. Frau Prof. ging.\n"))
        self.assertEqual([x for x in k if x[0] == "person"], [])

    def test_artikel_allein_ist_keine_firma(self):
        k = self.kand(self.zwei("Eine GmbH kostet. Die AG lohnt.\n"))
        self.assertEqual([x for x in k if x[0] == "firma"], [])

    def test_dr_und_prof_allein(self):
        k = self.kand({NB + "A.md": "Dr. Kappa Omega.\n", NB + "B.md": "Prof. Kappa Omega.\n"})
        self.assertIn(("person", "Kappa Omega"), k)

    def test_rechtsform_ev(self):
        self.assertIn(("firma", "Phi e.V."), self.kand(self.zwei("Phi e.V. tagt.\n")))

    def test_vier_woerter_firma(self):
        self.assertIn(("firma", "Alpha Beta Gamma Delta GmbH"), self.kand(self.zwei("Alpha Beta Gamma Delta GmbH.\n")))

    def test_zeilenlimit_stdout(self):
        text = " ".join("fooBar%s" % (chr(97 + i % 26) * (1 + i // 26)) for i in range(40)) + "\n"
        d = self.bau(self.zwei(text))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            vk.main(["kandidaten", "--vault", d])
        self.assertLessEqual(len(buf.getvalue().splitlines()), 30)
        self.assertIn("weitere", buf.getvalue())

    def test_firma_ohne_zusatz_ist_vorhanden(self):
        # Entitaet heisst "Zeta" (ohne Alias); "Zeta GmbH" ist dann kein Kandidat.
        k = self.kand({**self.zwei("Die Zeta GmbH liefert.\n"), ENT + "/Zeta.md": ent("firma")})
        self.assertNotIn(("firma", "Zeta GmbH"), k)
        k = self.kand(self.zwei("Die Zeta GmbH liefert.\n"))
        self.assertIn(("firma", "Zeta GmbH"), k)

    def test_notiz_filter_und_zaehlung_vaultweit(self):
        files = {NB + "A.md": "Tau GmbH und Pi GmbH.\n", NB + "B.md": "Tau GmbH.\n",
                 NB + "C.md": "Pi GmbH.\n", NB + "D.md": "Tau GmbH und Pi GmbH.\n"}
        k = self.kand(files, notizen=[NB + "B.md"])
        self.assertEqual([x[1] for x in k], ["Tau GmbH"])
        self.assertEqual(k[("firma", "Tau GmbH")]["notizen"], 3)
        self.assertEqual(k[("firma", "Tau GmbH")]["alle_notizen"], [NB + n for n in ("A.md", "B.md", "D.md")])

    def test_notiz_filter_minimum_gilt_weiter(self):
        k = self.kand({NB + "A.md": "Tau GmbH.\n", NB + "B.md": "Pi GmbH.\n", NB + "C.md": "Pi GmbH.\n"},
                      notizen=[NB + "A.md"])
        self.assertEqual(k, {})

    def test_cli_notiz_absolut_und_relativ(self):
        d = self.bau({NB + "A.md": "Tau GmbH, Pi GmbH.\n", NB + "B.md": "Tau GmbH.\n", NB + "C.md": "Pi GmbH.\n"})
        out = os.path.join(self.tmp(), "k.json")
        with contextlib.redirect_stdout(io.StringIO()):
            code = vk.main(["kandidaten", "--vault", d, "--notiz", os.path.join(d, NB + "B.md"),
                            "--json", out])
        self.assertEqual(code, 0)
        with open(out, encoding="utf-8") as fh:
            self.assertEqual([r["name"] for r in json.load(fh)], ["Tau GmbH"])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(vk.main(["kandidaten", "--vault", d, "--notiz", "gibt/es/nicht.md"]), 1)


class VaultAusEinstellungen(Basis):
    """Vault-Pfad aus --vault oder der Einstellung vault; fehlt beides: Klartext, Exit 2."""

    def cli(self, skript, args, einst="{}"):
        d = self.tmp()
        pfad = os.path.join(d, "einstellungen.json")
        with open(pfad, "w", encoding="utf-8") as fh:
            fh.write(einst)
        env = dict(os.environ, CLAUDE_SKILLS_EINSTELLUNGEN=pfad, HOME=d, VERKNUEPFEN_TEST="1",
                   VERKNUEPFEN_EINSTELLUNGEN=os.path.join(d, "nicht-da.json"), PATH=d)
        r = subprocess.run([sys.executable, "-I", os.path.join(HIER, skript), *args],
                           capture_output=True, text=True, env=env, cwd=d, timeout=60)
        return r, pfad, d

    def test_verknuepfen_cli_ohne_vault_exit2(self):
        r, pfad, _ = self.cli("verknuepfen.py", ["link", "--dry-run", "--alle"])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("Vault-Pfad fehlt", r.stderr)
        self.assertIn(pfad, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_alle_befehle_ohne_vault_exit2(self):
        for args in (["kandidaten"], ["nachbarn", "a.md"], ["index"]):
            with self.subTest(args=args):
                r, _, _ = self.cli("verknuepfen.py", args)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("Vault-Pfad fehlt", r.stderr)
                self.assertNotIn("Traceback", r.stderr)
        r, _, d = self.cli("eichen.py", ["liste.md"])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("Vault-Pfad fehlt", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_kaputte_einstellungen_exit2(self):
        v = self.bau({})
        for einst, text in (("[1]", "JSON-Objekt"), ("{kaputt", "nicht lesbar")):
            for extra in ([], ["--vault", v]):   # auch mit --vault: kaputte Datei nie still uebergehen
                r, pfad, _ = self.cli("verknuepfen.py", ["link", "--dry-run", "--alle", *extra], einst=einst)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(pfad, r.stderr)
                self.assertIn(text, r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_falscher_typ_exit2(self):
        v = self.bau({NOTIZ: FM + "Kappa hier.\n"})
        for schluessel in ("vault", "dienst_ordner"):
            for wert in (5, ["a"], {"a": 1}, True):
                with self.subTest(schluessel=schluessel, wert=wert):
                    r, pfad, d = self.cli("verknuepfen.py", ["link", "--dry-run", "--alle", "--vault", v],
                                          einst=json.dumps({schluessel: wert}))
                    self.assertEqual(r.returncode, 2, r.stderr)
                    self.assertIn(schluessel, r.stderr)
                    self.assertIn("String", r.stderr)
                    self.assertIn(pfad, r.stderr)
                    self.assertNotIn("Traceback", r.stderr)

    def test_richtiger_typ_bleibt_gruen(self):
        v = self.bau({NOTIZ: FM + "Kappa hier.\n"})
        for einst in ({"vault": v, "dienst_ordner": DIENST}, {"dienst_ordner": ""}):
            r, _, _ = self.cli("verknuepfen.py", ["link", "--dry-run", "--alle", "--vault", v],
                               einst=json.dumps(einst))
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_eichen_falscher_typ_exit2(self):
        v = self.bau({NOTIZ: FM + "Kappa hier.\n"})
        for schluessel in ("vault", "dienst_ordner"):
            with self.subTest(schluessel=schluessel):
                r, pfad, _ = self.cli("eichen.py", ["--vault", v, "liste.md"], einst=json.dumps({schluessel: 5}))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(schluessel, r.stderr)
                self.assertIn(pfad, r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_vault_aus_einstellung(self):
        v = self.bau({NOTIZ: FM + "Kappa hier.\n"})
        r, _, d = self.cli("verknuepfen.py", ["link", "--dry-run", "--alle", "--json", "out.json"],
                           einst=json.dumps({"vault": v}))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(d, "out.json"), encoding="utf-8") as fh:
            out = json.load(fh)
        self.assertEqual((out["vault"], out["links"]), (os.path.abspath(v), 1))
        with open(os.path.join(v, NOTIZ), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), FM + "Kappa hier.\n")  # dry-run schreibt nicht

    def test_argument_schlaegt_einstellung(self):
        v = self.bau({NOTIZ: FM + "Kappa hier.\n"})
        r, _, d = self.cli("verknuepfen.py", ["link", "--dry-run", "--alle", "--vault", v, "--json", "out.json"],
                           einst=json.dumps({"vault": os.path.join(v, "gibt-es-nicht")}))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(d, "out.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["vault"], os.path.abspath(v))

    def test_vorgaben_neutral(self):
        self.assertEqual(nb.VORGABEN["graph"]["ausschluss"], ["03 Bereiche/Finanzen/**", "memory/**"])
        self.assertEqual(nb.VORGABEN["graph"]["qmd_index"], "vault")
        self.assertEqual(nb.VORGABEN["graph"]["max_nachbarn"], 5)
        self.assertEqual(nb.VORGABEN["graph"]["qmd_frist"], 30)
        self.assertIsNone(nb.VORGABEN["graph"]["schwelle"])


class Vorschau(Basis):
    """vorschau: genau das, was `link --alle --dry-run` setzen wuerde; Zaehler fuer Lint L1."""
    ZWEI = NB + "Zwei.md"
    DREI = NB + "Drei.md"
    INHALT = FM + "# Kappa\n\nKappa hier, Kappa da.\n"

    def vault(self):
        d = self.bau({
            NOTIZ: self.INHALT,                                   # Ueberschrift geschuetzt, erste freie Stelle Z.6
            self.ZWEI: FM + "> Rho GmbH im Zitat\n",              # nur geschuetzte Stelle: kein Fund
            self.DREI: FM + "Kappa und Rho GmbH.\n",              # Kappa hier gesperrt: nur Rho
            "00 Kontext/Claude.MD/Alt.md": FM + "Kappa\n",        # keine Quelle
            "CLAUDE.md": FM + "Kappa\n",                          # Wurzel-Systemdatei: keine Quelle
        })
        with open(os.environ["AUTO_LINK_SPERRE"], "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "notes": {self.DREI: {"gesetzt": [], "gesperrt": [KAPPA]}}}, fh)
        return d

    def test_vorschau_meldet_nur_setzbare_stellen(self):
        got = [(c["note"], c["entity"], c["line"], c["link"]) for c in vk.vorschau(vk.load_vault(self.vault()))]
        self.assertEqual(got, [(self.DREI, RHO, 4, "[[Rho GmbH]]"), (NOTIZ, KAPPA, 6, "[[Kappa]]")])

    def test_vorschau_gleich_trockenlauf_der_cli(self):
        d = self.vault()
        js = os.path.join(self.tmp(), "out.json")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(vk.main(["link", "--vault", d, "--dry-run", "--json", js, "--alle"]), 0)
        with open(js, encoding="utf-8") as fh:
            erwartet = json.load(fh)["changes"]
        self.assertTrue(erwartet)
        self.assertEqual(vk.vorschau(vk.load_vault(d)), erwartet)

    def test_vorschau_und_cli_waehlen_quellen_an_einer_stelle(self):
        # Doppelzaehler vermeiden: aendert jemand die Auswahl der Quellen, aendert sie sich fuer beide
        d = self.vault()
        js = os.path.join(self.tmp(), "out.json")
        with mock.patch.object(vk, "quellen", return_value=[self.DREI], create=True):
            got = vk.vorschau(vk.load_vault(d))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(vk.main(["link", "--vault", d, "--dry-run", "--json", js, "--alle"]), 0)
        with open(js, encoding="utf-8") as fh:
            cli = json.load(fh)["changes"]
        self.assertEqual(({c["note"] for c in got}, {c["note"] for c in cli}), ({self.DREI}, {self.DREI}))

    def test_kaputte_sperre_lint_vorschau_dry_run_ohne_kopie_und_warnung(self):
        d = self.bau({NOTIZ: FM + "Kappa hier.\n"})
        for weg in ("Lint", "Vorschau", "dry-run"):
            with self.subTest(weg=weg):
                pfad = Path(self.tmp(), "sperre.json")
                pfad.write_bytes(b"{")
                err = io.StringIO()
                with mock.patch.dict(os.environ, {"AUTO_LINK_SPERRE": str(pfad)}), \
                        contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    if weg == "Lint":
                        graph = vl.analyse(d, datetime.date(2026, 12, 18))["graph"]
                        self.assertEqual(graph["L1_regel"], "verknuepfen")
                        self.assertTrue(graph["L1"])
                    elif weg == "Vorschau":
                        self.assertTrue(vk.vorschau(vk.load_vault(d)))
                    else:
                        self.assertEqual(vk.main(["link", "--vault", d, "--dry-run", "--alle"]), 0)
                self.assertEqual(list(pfad.parent.glob(pfad.name + ".kaputt-*")), [])
                self.assertEqual(err.getvalue(), "")
                self.assertEqual(pfad.read_bytes(), b"{")

    def test_vorschau_schreibt_nichts(self):
        d = self.vault()
        pfad = os.environ["AUTO_LINK_SPERRE"]
        with open(pfad, encoding="utf-8") as fh:
            sperre = fh.read()
        self.assertTrue(vk.vorschau(vk.load_vault(d)))
        with open(pfad, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), sperre)
        with open(os.path.join(d, NOTIZ), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), self.INHALT)


class IcloudPlatzhalter(Basis):
    """link --alle, kandidaten und index laden iCloud-Platzhalter vor dem Lesen (vault_lint.platzhalter_laden,
    Frist aus icloud_frist); link NOTIZ nicht, weil der Hook dafuer nur 15 s hat."""

    def folge(self, cmd, *args):
        d = self.bau({NOTIZ: FM + "Kappa\n"})
        folge, lesen = [], vk.load_vault
        with mit_einstellungen(icloud_frist=9), \
                mock.patch.object(vk.vl, "platzhalter_laden", side_effect=lambda *a: folge.append(("laden",) + a)), \
                mock.patch.object(vk, "load_vault", side_effect=lambda *a: folge.append(("lesen",)) or lesen(*a)), \
                mock.patch.object(nb, "cmd_index", side_effect=lambda a: folge.append(("index",)) or 0), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(vk.main([cmd, "--vault", d, *args]), 0)
        return folge, d

    def test_link_alle_laedt_vorab(self):
        folge, d = self.folge("link", "--dry-run", "--alle")
        self.assertEqual(folge, [("laden", d, 9), ("lesen",)])

    def test_kandidaten_laedt_vorab(self):
        folge, d = self.folge("kandidaten")
        self.assertEqual(folge, [("laden", d, 9), ("lesen",)])

    def test_index_laedt_vorab(self):
        folge, d = self.folge("index")
        self.assertEqual(folge, [("laden", d, 9), ("index",)])

    def test_link_einzelne_notiz_laedt_nicht(self):
        folge, _d = self.folge("link", "--dry-run", NOTIZ)
        self.assertEqual(folge, [("lesen",)])


if __name__ == "__main__":
    unittest.main()
