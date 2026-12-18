"""Tests fuer waechter_umschalten.py: Sicherung, Umschalten, Rueckfall an erfundenen Konfigurationen.

Alles im Wegwerfordner: HOME zeigt dorthin, jeder Pfad wird ausdruecklich uebergeben, launchctl ist ein
Skript-Ersatz, das nur seine Aufrufe und einen simulierten Ladezustand in Dateien schreibt.

    python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts -p test_waechter_umschalten.py -v
"""
import copy
import json
import os
import plistlib
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import waechter_umschalten as wu  # noqa: E402

AUTO_CLAUDE = {"type": "command", "command": "python3 /x/hooks/auto-link-entities.py", "timeout": 30,
               "statusMessage": "verlinke"}
AUTO_CODEX = {"type": "command", "command": "/usr/bin/python3 '/y/z/auto-link-notes.py' --leise", "timeout": 30,
              "statusMessage": "verlinke"}
IMPECCABLE = {"type": "command", "command": "node /x/impeccable/hook.mjs", "timeout": 10}
STOP = [{"hooks": [{"type": "command", "command": "python3 /x/stop.py"}]}]


def konfig(auto, gemeinsam=False):
    if gemeinsam:
        ptu = [{"matcher": "Edit|Write", "hooks": [copy.deepcopy(IMPECCABLE), copy.deepcopy(auto)]}]
    else:
        ptu = [{"matcher": "Edit|Write|MultiEdit", "hooks": [copy.deepcopy(auto)]},
               {"matcher": "Edit|Write", "hooks": [copy.deepcopy(IMPECCABLE)]}]
    return {"model": "x", "hooks": {"PostToolUse": ptu, "Stop": copy.deepcopy(STOP)}, "andere": [1, 2]}


FAKE_LAUNCHCTL = """#!/bin/sh
echo "$@" >> "{log}"
case "$1" in
  print)
    [ -e "{print_kaputt}" ] && {{ echo "Bad request." >&2; exit 5; }}
    [ -e "{geladen}" ] && exit 0
    echo "Bad request." >&2
    echo "Could not find service \\"local.verknuepfen.vault-waechter\\" in domain for user gui: 501" >&2
    exit 113 ;;
  bootstrap)
    [ -e "{utf8_kaputt}" ] && {{ printf '\\377\\376 kaputt' >&2; exit 5; }}
    [ -e "{fehler}" ] && exit 5
    [ -e "{haengt}" ] && sleep 5
    [ -e "{ohne_wirkung}" ] && exit 0
    touch "{geladen}"; exit 0 ;;
  bootout)
    [ -e "{weg_trotz_fehler}" ] && {{ rm -f "{geladen}"; exit 5; }}
    [ -e "{klemmt}" ] && exit 5
    [ -e "{geladen}" ] || exit 113
    rm -f "{geladen}"; exit 0 ;;
esac
exit 64
"""


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="umschalten-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.dict(os.environ, {"HOME": self.tmp})
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(wu, "ENTLADEN_WARTEN", 0.01)
        p.start()
        self.addCleanup(p.stop)
        t = Path(self.tmp)
        self.claude = t / ".claude" / "settings.json"
        self.codex = t / ".codex" / "hooks.json"
        self.zustand = t / ".local" / "state" / "verknuepfen"
        self.sicherung = self.zustand / "hooks-vor-waechter.json"
        self.plist = t / "Library" / "LaunchAgents" / (wu.LABEL + ".plist")
        for d in (self.claude.parent, self.codex.parent, self.plist.parent):
            d.mkdir(parents=True)
        self.plist.write_bytes(b'<?xml version="1.0"?><plist version="1.0"><dict><key>Label</key>'
                               b'<string>local.verknuepfen.vault-waechter</string></dict></plist>')
        lc = t / "lc"
        lc.mkdir()
        self.lc_log, self.lc_geladen = lc / "aufrufe", lc / "geladen"
        self.lc_fehler, self.lc_klemmt = lc / "fehler", lc / "klemmt"
        self.lc_print_kaputt, self.lc_haengt, self.lc_ohne_wirkung = lc / "print_kaputt", lc / "haengt", lc / "ohne"
        self.lc_utf8_kaputt, self.lc_weg_trotz_fehler = lc / "utf8_kaputt", lc / "weg_trotz_fehler"
        self.launchctl = lc / "launchctl"
        self.launchctl.write_text(FAKE_LAUNCHCTL.format(
            log=self.lc_log, geladen=self.lc_geladen, fehler=self.lc_fehler, klemmt=self.lc_klemmt,
            print_kaputt=self.lc_print_kaputt, haengt=self.lc_haengt, ohne_wirkung=self.lc_ohne_wirkung,
            utf8_kaputt=self.lc_utf8_kaputt, weg_trotz_fehler=self.lc_weg_trotz_fehler))
        self.launchctl.chmod(0o755)
        skripte = t / "eigene Hooks"
        skripte.mkdir()
        self.claude_hook = skripte / wu.MUSTER["claude"]
        self.codex_hook = skripte / wu.MUSTER["codex"]
        self.claude_hook.touch()
        self.codex_hook.touch()
        self.enterContext(mock.patch.dict(AUTO_CLAUDE, command="python3 -I '%s'" % self.claude_hook))
        self.enterContext(mock.patch.dict(AUTO_CODEX, command="python3 '%s' --leise" % self.codex_hook))
        self.schreibe(konfig(AUTO_CLAUDE), konfig(AUTO_CODEX))
        self.ausgabe = []

    def schreibe(self, claude, codex):
        self.claude.write_text(json.dumps(claude, indent=2, ensure_ascii=False) + "\n")
        self.codex.write_text(json.dumps(codex, indent=2, ensure_ascii=False) + "\n")
        self.claude.chmod(0o640)
        self.codex.chmod(0o644)
        self.vorher = (self.claude.read_bytes(), self.codex.read_bytes())

    def lauf(self, befehl, *extra, aus=None):
        argv = [befehl, "--claude", str(self.claude), "--codex", str(self.codex), "--sicherung",
                str(self.sicherung), "--plist", str(self.plist), "--zustand", str(self.zustand),
                "--launchctl", str(self.launchctl), *extra]
        return wu.main(argv, aus=aus if aus is not None else self.ausgabe.append)

    def lesen(self, pfad):
        return json.loads(Path(pfad).read_text())

    def aufrufe(self):
        return self.lc_log.read_text().splitlines() if self.lc_log.exists() else []

    def bytes_jetzt(self):
        return (self.claude.read_bytes(), self.codex.read_bytes())


class Struktur(unittest.TestCase):
    def test_rundweg_an_erfundenen_objekten(self):
        vorher = konfig(AUTO_CLAUDE)
        fremder_hook = vorher["hooks"]["PostToolUse"][1]
        e = wu.eintrag_bilden(vorher, "auto-link-entities.py")
        ohne = wu.entfernen(vorher, e)
        wiederhergestellt = wu.wiederherstellen(ohne, e)
        entfernte_eintraege = [h for g in vorher["hooks"]["PostToolUse"] for h in g["hooks"]
                               if h not in [x for g2 in ohne["hooks"]["PostToolUse"] for x in g2["hooks"]]]
        self.assertEqual(wiederhergestellt, vorher)
        self.assertEqual(ohne["hooks"]["Stop"], vorher["hooks"]["Stop"])
        self.assertEqual(len(entfernte_eintraege), 1)
        self.assertIn(fremder_hook, ohne["hooks"]["PostToolUse"])
        self.assertEqual(len(ohne["hooks"]["PostToolUse"]), 1)   # leerer Matcher faellt weg
        self.assertEqual(vorher, konfig(AUTO_CLAUDE))              # Eingabe unveraendert

    def test_gemeinsame_gruppe_bleibt_und_position_stimmt(self):
        vorher = konfig(AUTO_CODEX, gemeinsam=True)
        e = wu.eintrag_bilden(vorher, "auto-link-notes.py")
        ohne = wu.entfernen(vorher, e)
        self.assertEqual(ohne["hooks"]["PostToolUse"], [{"matcher": "Edit|Write", "hooks": [IMPECCABLE]}])
        self.assertEqual(wu.wiederherstellen(ohne, e), vorher)

    def test_eintrag_verlangt_genau_einen_treffer(self):
        d = konfig(AUTO_CLAUDE)
        d["hooks"]["PostToolUse"][1]["hooks"].append(copy.deepcopy(AUTO_CLAUDE))
        with self.assertRaises(wu.Abbruch):
            wu.eintrag_bilden(d, "auto-link-entities.py")
        with self.assertRaises(wu.Abbruch):
            wu.eintrag_bilden(konfig(AUTO_CODEX), "auto-link-entities.py")

    def test_auswahl_strukturell_ueber_befehl(self):
        d = konfig(AUTO_CLAUDE)
        d["hooks"]["PostToolUse"][1]["hooks"].append({"type": "command", "command": "echo auto-link-entities.pyc"})
        d["hooks"]["Stop"][0]["hooks"].append(copy.deepcopy(AUTO_CLAUDE))   # ausserhalb PostToolUse zaehlt nicht
        self.assertEqual(wu.treffer(d, "auto-link-entities.py"), [(0, 0)])
        self.assertEqual(wu.treffer(konfig(AUTO_CODEX), "auto-link-notes.py"), [(0, 0)])
        self.assertEqual(wu.treffer(konfig(AUTO_CODEX), "auto-link-entities.py"), [])


class Ablauf(Basis):
    def test_sichern_nur_die_zwei_eintraege_mit_0600(self):
        self.assertEqual(self.lauf("sichern"), 0, self.ausgabe)
        self.assertEqual(stat.S_IMODE(self.sicherung.stat().st_mode), 0o600)
        s = self.lesen(self.sicherung)
        self.assertEqual(set(s["eintraege"]), {"claude", "codex"})
        roh = self.sicherung.read_text()
        for fremd in ("impeccable", "stop.py", '"model"', "andere"):
            self.assertNotIn(fremd, roh)
        c = s["eintraege"]["claude"]
        self.assertEqual((c["matcher_position"], c["hook_position"], c["gruppe"], c["hook"]),
                         (0, 0, {"matcher": "Edit|Write|MultiEdit"}, AUTO_CLAUDE))
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertEqual(self.aufrufe(), [])
        # erneut sichern mit gleichem Stand: unveraendert, kein Fehler
        self.assertEqual(self.lauf("sichern"), 0)

    def test_umschalten_ohne_laden_dann_rueckfall_exakt(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("umschalten"), 0, self.ausgabe)
        for pfad, name in ((self.claude, "auto-link-entities.py"), (self.codex, "auto-link-notes.py")):
            d = self.lesen(pfad)
            self.assertEqual(wu.treffer(d, name), [])
            self.assertEqual(d["hooks"]["PostToolUse"], [{"matcher": "Edit|Write", "hooks": [IMPECCABLE]}])
            self.assertEqual(d["hooks"]["Stop"], STOP)
            self.assertEqual(d["andere"], [1, 2])
        self.assertEqual(stat.S_IMODE(self.claude.stat().st_mode), 0o640)   # Rechte erhalten
        self.assertEqual(stat.S_IMODE(self.codex.stat().st_mode), 0o644)
        self.assertFalse(any("bootstrap" in z for z in self.aufrufe()))
        self.assertEqual(sorted(os.listdir(self.claude.parent)), ["settings.json"])   # keine Temp-Reste
        self.assertEqual(self.lauf("rueckfall"), 0, self.ausgabe)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())
        self.assertTrue((self.zustand / self.plist.name).exists())
        self.assertTrue(any(z.startswith("print gui/") for z in self.aufrufe()))
        self.assertFalse(any(z.startswith("bootout") for z in self.aufrufe()))   # nicht geladen: kein bootout

    def test_umschalten_mit_laden_startet_dienst(self):
        self.lauf("sichern")
        self.assertEqual(self.lauf("umschalten", "--laden"), 0, self.ausgabe)
        self.assertIn("bootstrap gui/%d %s" % (os.getuid(), self.plist), self.aufrufe())
        self.assertTrue(self.lc_geladen.exists())
        self.assertEqual(self.lauf("rueckfall"), 0, self.ausgabe)
        self.assertFalse(self.lc_geladen.exists())
        self.assertEqual(self.bytes_jetzt(), self.vorher)

    def test_bootstrap_fehler_fuehrt_rueckfall(self):
        self.lauf("sichern")
        self.lc_fehler.touch()
        self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())

    def test_umschalten_ohne_sicherung_schreibt_nichts(self):
        self.assertEqual(self.lauf("umschalten"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.sicherung.exists())

    def test_teilfehler_setzt_erste_datei_zurueck(self):
        self.lauf("sichern")
        echt = wu.atomar_schreiben
        codex = os.path.realpath(self.codex)

        def schreiben(pfad, inhalt, **kw):
            if os.path.realpath(pfad) == codex:
                raise PermissionError(13, "gesperrt", pfad)
            return echt(pfad, inhalt, **kw)
        with mock.patch.object(wu, "atomar_schreiben", side_effect=schreiben):
            self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertEqual(stat.S_IMODE(self.claude.stat().st_mode), 0o640)
        self.assertTrue(any("claude: Eintrag wiederhergestellt" in z for z in self.ausgabe), self.ausgabe)
        self.assertFalse(any("bootstrap" in z for z in self.aufrufe()))
        self.assertFalse(self.plist.exists())   # Befund 5: Plist nicht im LaunchAgents-Ordner

    def test_teilfehler_echt_schreibgeschuetzter_ordner(self):
        self.lauf("sichern")
        self.codex.parent.chmod(0o500)
        self.addCleanup(self.codex.parent.chmod, 0o755)
        self.assertEqual(self.lauf("umschalten"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())

    def test_doppelter_rueckfall_aendert_nichts(self):
        self.lauf("sichern")
        self.lauf("umschalten")
        self.assertEqual(self.lauf("rueckfall"), 0)
        stand = (self.bytes_jetzt(), self.claude.stat().st_mtime_ns, self.codex.stat().st_mtime_ns,
                 sorted(os.listdir(self.zustand)))
        self.assertEqual(self.lauf("rueckfall"), 0, self.ausgabe)
        self.assertEqual((self.bytes_jetzt(), self.claude.stat().st_mtime_ns, self.codex.stat().st_mtime_ns,
                          sorted(os.listdir(self.zustand))), stand)

    def test_fremde_aenderung_zwischen_umschalten_und_rueckfall(self):
        self.lauf("sichern")
        self.lauf("umschalten")
        d = self.lesen(self.claude)
        neu_gruppe = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo neu"}]}
        d["hooks"]["PostToolUse"].append(neu_gruppe)
        d["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "echo stop2"}]})
        d["model"] = "y"
        self.claude.write_text(json.dumps(d, indent=2) + "\n")
        self.assertEqual(self.lauf("rueckfall"), 0, self.ausgabe)
        z = self.lesen(self.claude)
        self.assertEqual(wu.treffer(z, "auto-link-entities.py"), [(0, 0)])
        self.assertEqual(z["hooks"]["PostToolUse"][0], {"matcher": "Edit|Write|MultiEdit", "hooks": [AUTO_CLAUDE]})
        self.assertIn(neu_gruppe, z["hooks"]["PostToolUse"])
        self.assertEqual(len(z["hooks"]["Stop"]), 2)
        self.assertEqual(z["model"], "y")
        self.assertEqual(self.codex.read_bytes(), self.vorher[1])

    def test_rueckfall_ohne_duplikat_wenn_hook_fremd_zurueckgelegt(self):
        self.lauf("sichern")
        self.lauf("umschalten")
        d = self.lesen(self.codex)
        d["hooks"]["PostToolUse"][0]["hooks"].append(dict(AUTO_CODEX, timeout=99))   # von Hand zurueck
        self.codex.write_text(json.dumps(d, indent=2) + "\n")
        vorher = self.codex.read_bytes()
        self.assertEqual(self.lauf("rueckfall"), 0)
        self.assertEqual(self.codex.read_bytes(), vorher)
        self.assertEqual(len(wu.treffer(self.lesen(self.codex), "auto-link-notes.py")), 1)

    def test_rueckfall_bricht_ab_wenn_dienst_geladen_bleibt(self):
        self.lauf("sichern")
        self.lauf("umschalten", "--laden")
        self.lc_klemmt.touch()
        nachher = self.bytes_jetzt()
        self.assertEqual(self.lauf("rueckfall"), 1)
        self.assertEqual(self.bytes_jetzt(), nachher)   # keine Hooks neben laufendem Dienst
        self.assertTrue(self.plist.exists())

    def test_rueckfall_ohne_sicherung_ruehrt_nichts_an(self):
        self.assertEqual(self.lauf("rueckfall"), 1)
        self.assertEqual(self.aufrufe(), [])
        self.assertTrue(self.plist.exists())

    def test_rueckfall_dienst_nicht_geladen_ist_kein_fehler(self):
        self.lauf("sichern")
        self.lauf("umschalten")
        self.assertFalse(self.lc_geladen.exists())
        self.assertEqual(self.lauf("rueckfall"), 0, self.ausgabe)

    def test_null_treffer_bricht_ohne_schreiben_ab(self):
        d = konfig(AUTO_CLAUDE)
        del d["hooks"]["PostToolUse"][0]
        self.schreibe(d, konfig(AUTO_CODEX))
        self.assertEqual(self.lauf("sichern"), 1)
        self.assertFalse(self.sicherung.exists())
        self.assertEqual(self.lauf("umschalten"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)

    def test_zwei_treffer_bricht_ohne_schreiben_ab(self):
        d = konfig(AUTO_CODEX)
        d["hooks"]["PostToolUse"][1]["hooks"].append(copy.deepcopy(AUTO_CODEX))
        self.schreibe(konfig(AUTO_CLAUDE), d)
        self.assertEqual(self.lauf("sichern"), 1)
        self.assertFalse(self.sicherung.exists())

    def test_zwei_treffer_nach_sicherung_umschalten_schreibt_nichts(self):
        self.lauf("sichern")
        d = konfig(AUTO_CODEX)
        d["hooks"]["PostToolUse"][1]["hooks"].append(copy.deepcopy(AUTO_CODEX))
        self.schreibe(konfig(AUTO_CLAUDE), d)
        self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(any("bootstrap" in z for z in self.aufrufe()))

    def test_veraltete_sicherung_umschalten_schreibt_nichts(self):
        self.lauf("sichern")
        d = konfig(AUTO_CLAUDE)
        d["hooks"]["PostToolUse"].insert(0, {"matcher": "Bash", "hooks": [{"type": "command", "command": "x"}]})
        self.schreibe(d, konfig(AUTO_CODEX))
        self.assertEqual(self.lauf("umschalten"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)

    def test_abweichende_sicherung_wird_nicht_ueberschrieben(self):
        self.zustand.mkdir(parents=True)
        self.sicherung.write_text('{"version": 1, "eintraege": {}}\n')
        self.assertEqual(self.lauf("sichern"), 1)
        self.assertEqual(self.sicherung.read_text(), '{"version": 1, "eintraege": {}}\n')

    def test_pruefen_liest_nur_und_nennt_keine_inhalte(self):
        self.assertEqual(self.lauf("pruefen"), 0)
        self.lauf("sichern")
        self.lauf("umschalten")
        stand = self.bytes_jetzt()
        self.ausgabe.clear()
        self.assertEqual(self.lauf("pruefen"), 4, self.ausgabe)
        text = "\n".join(self.ausgabe)
        self.assertIn("claude: 0 Treffer, wiederherstellbar", text)
        self.assertIn("codex: 0 Treffer, wiederherstellbar", text)
        self.assertIn("Dienst geladen: nein", text)
        self.assertIn("Plist in LaunchAgents: ja", text)
        for inhalt in ("/x/", "impeccable", "verlinke", "Edit|Write"):
            self.assertNotIn(inhalt, text)
        self.assertEqual(self.bytes_jetzt(), stand)
        self.assertEqual([z.split()[0] for z in self.aufrufe()], ["print", "print"])

    def test_vorgaben_sind_echte_pfade_unter_home(self):
        a = wu.parser().parse_args(["pruefen"])
        self.assertEqual(a.claude, os.path.join(self.tmp, ".claude/settings.json"))
        self.assertEqual(a.codex, os.path.join(self.tmp, ".codex/hooks.json"))
        self.assertEqual(a.sicherung, os.path.join(self.tmp, ".local/state/verknuepfen/hooks-vor-waechter.json"))
        self.assertEqual(a.plist, os.path.join(self.tmp, "Library/LaunchAgents/local.verknuepfen.vault-waechter.plist"))
        self.assertEqual(a.launchctl, "/bin/launchctl")


class FixRunde1(Basis):
    """Je Befund aus dem Review ein Test, der ohne den Fix rot wird."""

    def entfernt(self):
        return (wu.treffer(self.lesen(self.claude), "auto-link-entities.py"),
                wu.treffer(self.lesen(self.codex), "auto-link-notes.py"))

    # Befund 1: Ruecksetzen beim Teilfehler erhaelt fremde Aenderungen
    def test_teilfehler_ruecksetzen_erhaelt_fremde_aenderung(self):
        self.lauf("sichern")
        echt = wu.atomar_schreiben
        codex = os.path.realpath(self.codex)

        def schreiben(pfad, inhalt, **kw):
            if os.path.realpath(pfad) == codex:
                d = self.lesen(self.claude)   # fremde Sitzung aendert Claude zwischen beiden Schreibvorgaengen
                d["model"] = "fremd"
                self.claude.write_text(json.dumps(d, indent=2) + "\n")
                raise PermissionError(13, "gesperrt", pfad)
            return echt(pfad, inhalt, **kw)
        with mock.patch.object(wu, "atomar_schreiben", side_effect=schreiben):
            self.assertEqual(self.lauf("umschalten"), 1)
        z = self.lesen(self.claude)
        self.assertEqual(z["model"], "fremd")
        self.assertEqual(z["hooks"]["PostToolUse"], konfig(AUTO_CLAUDE)["hooks"]["PostToolUse"])
        self.assertEqual(self.codex.read_bytes(), self.vorher[1])

    # Befund 2: Ladezustand dreiwertig, fail closed
    def test_ladezustand_nur_eindeutiges_nicht_gefunden(self):
        a = wu.parser().parse_args(["pruefen"])
        satz = 'Bad request.\nCould not find service "local.verknuepfen.vault-waechter" in domain for user gui: 501\n'
        for antwort, erwartet in (((0, ""), wu.GELADEN), ((113, satz), wu.NICHT_GELADEN),
                                  ((113, "Could not find domain for user gui: 501"), wu.UNBEKANNT),
                                  ((5, satz), wu.UNBEKANNT), ((5, "Bad request."), wu.UNBEKANNT),
                                  (wu.Abbruch("Zeitlimit"), wu.UNBEKANNT)):
            with mock.patch.object(wu, "_launchctl", side_effect=[antwort]):
                self.assertEqual(wu.ladezustand(a), erwartet, antwort)

    def test_rueckfall_unbekannter_zustand_stellt_keine_hooks_her(self):
        self.lauf("sichern")
        self.lauf("umschalten", "--laden")
        nachher = self.bytes_jetzt()
        self.lc_print_kaputt.touch()   # print scheitert mit Code 5, Dienst laeuft weiter
        self.assertEqual(self.lauf("rueckfall"), 1)
        self.assertEqual(self.bytes_jetzt(), nachher)
        self.assertEqual(self.entfernt(), ([], []))
        self.assertTrue(any("unbekannt" in z for z in self.ausgabe), self.ausgabe)
        self.assertFalse(any(z.startswith("bootout") for z in self.aufrufe()))

    def test_rueckfall_bootout_fehler_und_print_fehler_fail_closed(self):
        self.lauf("sichern")
        self.lauf("umschalten", "--laden")
        nachher = self.bytes_jetzt()
        self.lc_klemmt.touch()
        self.assertEqual(self.lauf("rueckfall"), 1)
        self.lc_print_kaputt.touch()
        self.assertEqual(self.lauf("rueckfall"), 1)
        self.assertEqual(self.bytes_jetzt(), nachher)

    def test_pruefen_unbekannter_zustand_exit_1(self):
        self.lc_print_kaputt.touch()
        self.assertEqual(self.lauf("pruefen"), 1)
        self.assertIn("Dienst geladen: unbekannt", self.ausgabe)

    # Befund 3: vor dem ersten Schreiben beide Dateien genau ein Treffer
    def test_umschalten_eintrag_fehlt_nach_sicherung_schreibt_nichts(self):
        self.lauf("sichern")
        d = konfig(AUTO_CODEX)
        del d["hooks"]["PostToolUse"][0]
        self.schreibe(konfig(AUTO_CLAUDE), d)
        self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(any("bootstrap" in z for z in self.aufrufe()))

    # Befund 4: Ladezustand nach bootstrap immer nachpruefen
    def test_bootstrap_ohne_wirkung_fuehrt_rueckfall(self):
        self.lauf("sichern")
        self.lc_ohne_wirkung.touch()   # rc 0, Dienst aber nicht geladen
        self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())

    def test_bootstrap_zeitlimit_fuehrt_rueckfall(self):
        self.lauf("sichern")
        self.lc_haengt.touch()
        self.lc_ohne_wirkung.touch()
        with mock.patch.object(wu, "LAUNCHCTL_ZEITLIMIT", 0.5):
            self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())
        self.assertTrue(any("TimeoutExpired" in z for z in self.ausgabe), self.ausgabe)

    # Befund 5: Plist verlaesst den LaunchAgents-Ordner bei Fehler nach dem Entfernen
    def test_teilfehler_ohne_laden_raeumt_plist_weg(self):
        self.lauf("sichern")
        echt = wu.atomar_schreiben
        codex = os.path.realpath(self.codex)

        def schreiben(pfad, inhalt, **kw):
            if os.path.realpath(pfad) == codex:
                raise OSError(28, "voll", pfad)
            return echt(pfad, inhalt, **kw)
        with mock.patch.object(wu, "atomar_schreiben", side_effect=schreiben):
            self.assertEqual(self.lauf("umschalten"), 1)
        self.assertFalse(self.plist.exists())
        self.assertTrue((self.zustand / self.plist.name).exists())

    def test_unbekannter_zustand_vor_umschalten_schreibt_nichts(self):
        self.lauf("sichern")
        self.lc_print_kaputt.touch()
        self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertTrue(self.plist.exists())   # nichts geschrieben: Plist bleibt fuer den naechsten Versuch

    def test_start_gescheitert_und_rueckfall_unbekannt_plist_trotzdem_weg(self):
        self.lauf("sichern")
        echt = wu.ladezustand
        antworten = iter([wu.NICHT_GELADEN, wu.UNBEKANNT, wu.UNBEKANNT])
        self.lc_ohne_wirkung.touch()
        with mock.patch.object(wu, "ladezustand", side_effect=lambda a: next(antworten, None) or echt(a)):
            self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertFalse(self.plist.exists())
        self.assertEqual(self.entfernt(), ([], []))   # fail closed: Hooks bleiben entfernt

    # Befund 6 / Ruling A: Auswahl bewusst weit, jedes shlex-Wort zaehlt
    def test_auswahl_weit_jedes_wort(self):
        n = "auto-link-entities.py"
        ja = ["python3 /x/auto-link-entities.py", "/opt/homebrew/bin/python3 -I /x/auto-link-entities.py",
              "python3 -X dev /x/" + n, "python3 -- /x/" + n, "python3 -V /x/" + n, "echo " + n,
              "node /x/" + n, "bash -c 'python3 /x/auto-link-entities.py'", "/x/" + n,
              "python3 /x/other.py /x/" + n, "unbalanced 'quote /x/" + n]
        nein = ["python3 /x/" + n + "c", "python3 /x/other.py", "echo auto-link-notes.py", "",
                "python3 -m auto_link_entities"]
        for befehl in ja:
            self.assertTrue(wu._trifft({"command": befehl}, n), befehl)
        for befehl in nein:
            self.assertFalse(wu._trifft({"command": befehl}, n), befehl)
        with self.assertRaises(wu.Abbruch):
            wu._trifft({"command": "echo 'offen"}, n)   # unlesbar und ohne Namen: Abbruch

    def test_zusatzhook_mit_python_optionen_bricht_umschalten_ab(self):
        self.lauf("sichern")
        for befehl in ("python3 -X dev /x/auto-link-entities.py", "python3 -- /x/auto-link-entities.py",
                       "echo auto-link-entities.py"):
            d = konfig(AUTO_CLAUDE)
            d["hooks"]["PostToolUse"][1]["hooks"].append({"type": "command", "command": befehl})
            self.schreibe(d, konfig(AUTO_CODEX))
            self.assertEqual(self.lauf("umschalten", "--laden"), 1, befehl)
            self.assertEqual(self.bytes_jetzt(), self.vorher)
            self.assertFalse(any("bootstrap" in z for z in self.aufrufe()))
            self.assertFalse(self.lc_geladen.exists())

    def test_sichern_zaehlt_zusatzhook_und_unlesbaren_befehl(self):
        for befehl in ("echo auto-link-notes.py", "echo 'offen"):
            d = konfig(AUTO_CODEX)
            d["hooks"]["PostToolUse"][1]["hooks"].append({"type": "command", "command": befehl})
            self.schreibe(konfig(AUTO_CLAUDE), d)
            self.assertEqual(self.lauf("sichern"), 1, befehl)
            self.assertFalse(self.sicherung.exists())

    def test_rueckfall_fremder_namenstreffer_bricht_ab(self):
        self.lauf("sichern")
        self.assertEqual(self.lauf("umschalten", "--laden"), 0)
        for befehl in ("echo auto-link-entities.py", "python3 /fremd/auto-link-entities.py"):
            with self.subTest(befehl=befehl):
                fremd = dict(AUTO_CLAUDE, command=befehl)
                d = konfig(fremd)
                self.claude.write_text(json.dumps(d, indent=2) + "\n")
                vorher = self.bytes_jetzt()
                self.assertEqual(self.lauf("rueckfall"), 1)
                self.assertEqual(self.bytes_jetzt(), vorher)
                self.assertTrue(self.lc_geladen.exists())
                self.assertIn("Namenstreffer", self.ausgabe[-1])

    # Befund 7: unerwartete Typen beim Rueckfall
    def test_rueckfall_unerwarteter_typ_bricht_ohne_schreiben_ab(self):
        self.lauf("sichern")
        self.lauf("umschalten", "--laden")
        for wert in ({"hooks": {"PostToolUse": {"x": 1}}}, {"hooks": [1]}):
            d = self.lesen(self.claude)
            d.update(copy.deepcopy(wert))
            self.claude.write_text(json.dumps(d, indent=2) + "\n")
            vorher = self.bytes_jetzt()
            self.assertEqual(self.lauf("rueckfall"), 1)
            self.assertEqual(self.bytes_jetzt(), vorher)
            self.assertTrue(self.lc_geladen.exists())   # vor jedem Eingriff erkannt: Dienst bleibt
        with self.assertRaises(wu.Abbruch):
            wu.wiederherstellen({"hooks": {"PostToolUse": "x"}},
                                wu.eintrag_bilden(konfig(AUTO_CLAUDE), "auto-link-entities.py"))

    # Befund 8: Symlink am Sicherungspfad
    def test_sichern_defekter_symlink_bricht_ab(self):
        self.zustand.mkdir(parents=True)
        fremd = Path(self.tmp, "fremd", "ziel.json")
        fremd.parent.mkdir()
        self.sicherung.symlink_to(fremd)
        self.assertEqual(self.lauf("sichern"), 1)
        self.assertFalse(fremd.exists())
        self.assertTrue(self.sicherung.is_symlink())

    def test_symlink_auf_gueltige_sicherung_bricht_ab(self):
        self.lauf("sichern")
        echt = Path(self.tmp, "echt.json")
        os.replace(self.sicherung, echt)
        self.sicherung.symlink_to(echt)
        for befehl in ("sichern", "pruefen", "umschalten", "rueckfall"):
            self.assertEqual(self.lauf(befehl), 1, befehl)
        self.assertEqual(self.bytes_jetzt(), self.vorher)

    def test_neu_ohne_ueberschreiben_scheitert_an_belegtem_ziel(self):
        ziel = Path(self.tmp, "ziel.json")
        ziel.symlink_to(Path(self.tmp, "nirgends"))
        with self.assertRaises(FileExistsError):
            wu.atomar_schreiben(ziel, "{}", modus=0o600, neu_ohne_ueberschreiben=True)
        self.assertFalse(Path(self.tmp, "nirgends").exists())
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith(".tmp")], [])

    # Befund 9: Rechte 0600 und eigener Besitzer
    def test_sicherung_mit_falschen_rechten_ungueltig(self):
        self.lauf("sichern")
        self.sicherung.chmod(0o644)
        for befehl in ("sichern", "pruefen", "umschalten", "rueckfall"):
            self.assertEqual(self.lauf(befehl), 1, befehl)
        self.assertEqual(self.bytes_jetzt(), self.vorher)

    def test_sicherung_fremder_besitzer_ungueltig(self):
        self.lauf("sichern")
        st = os.stat(self.sicherung)
        fremd = os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid + 1) + tuple(st[5:10]))
        echt_fstat = os.fstat
        with mock.patch.object(wu.os, "fstat",
                               side_effect=lambda fd: fremd if os.path.samestat(echt_fstat(fd), st) else echt_fstat(fd)):
            self.assertEqual(self.lauf("pruefen"), 1)
            self.assertEqual(self.lauf("umschalten"), 1)
        self.assertTrue(any("eigenen Nutzer" in z for z in self.ausgabe), self.ausgabe)
        self.assertEqual(self.bytes_jetzt(), self.vorher)

    # Befund 10: pruefen unterscheidet keine von unbrauchbarer Sicherung
    def test_pruefen_unbekannte_version_exit_1(self):
        self.zustand.mkdir(parents=True)
        self.sicherung.write_text('{"version": 99, "eintraege": {}}\n')
        self.sicherung.chmod(0o600)
        self.assertEqual(self.lauf("pruefen"), 1)

    def test_pruefen_hooks_entfernt_ohne_sicherung_exit_1(self):
        self.lauf("sichern")
        self.lauf("umschalten")
        self.sicherung.unlink()
        self.assertEqual(self.lauf("pruefen"), 1)

    def test_pruefen_ausgangsstand_ohne_sicherung_exit_0(self):
        self.assertEqual(self.lauf("pruefen"), 0, self.ausgabe)
        self.assertIn("Sicherung: keine", self.ausgabe)


class FixRunde2(Basis):
    """Rulings B bis F aus Fix-Runde 2; je ein Test, der ohne den Fix rot wird."""

    def entfernt(self):
        return (wu.treffer(self.lesen(self.claude), "auto-link-entities.py"),
                wu.treffer(self.lesen(self.codex), "auto-link-notes.py"))

    # B: Prozessausgaben mit errors="replace", jeder unerwartete Fehler fuehrt zum Rueckfall
    def test_bootstrap_ungueltiges_utf8_fuehrt_rueckfall(self):
        self.lauf("sichern")
        self.lc_utf8_kaputt.touch()
        self.assertEqual(self.lauf("umschalten", "--laden"), 1, self.ausgabe)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())

    def test_launchctl_ausgabe_mit_ungueltigem_utf8_wird_ersetzt(self):
        a = wu.parser().parse_args(["pruefen", "--launchctl", str(self.launchctl)])
        self.lc_utf8_kaputt.touch()
        rc, text = wu._launchctl(a, "bootstrap", "gui/1", "x")
        self.assertEqual(rc, 5)
        self.assertIn("\ufffd", text)
        self.assertIn("kaputt", text)

    def test_unerwarteter_fehler_bei_bootstrap_fuehrt_rueckfall(self):
        self.lauf("sichern")
        echt = wu._launchctl

        def launchctl(a, *argumente):
            if argumente[0] == "bootstrap":
                raise RuntimeError("unerwartet")
            return echt(a, *argumente)
        with mock.patch.object(wu, "_launchctl", side_effect=launchctl):
            self.assertEqual(self.lauf("umschalten", "--laden"), 1, self.ausgabe)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())

    def test_unerwarteter_fehler_bei_ladekontrolle_plist_zuerst_weg(self):
        self.lauf("sichern")
        echt = wu._launchctl
        aufrufe = []

        def launchctl(a, *argumente):
            aufrufe.append(argumente[0])
            if argumente[0] == "print" and "bootstrap" in aufrufe:
                raise RuntimeError("unerwartet")
            return echt(a, *argumente)
        with mock.patch.object(wu, "_launchctl", side_effect=launchctl):
            self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertFalse(self.plist.exists())
        self.assertEqual(self.entfernt(), ([], []))   # Zustand unbekannt: fail closed, Hooks bleiben entfernt

    def test_unerwarteter_schreibfehler_raeumt_plist_weg_und_setzt_zurueck(self):
        self.lauf("sichern")
        echt = wu.atomar_schreiben
        codex = os.path.realpath(self.codex)

        def schreiben(pfad, inhalt, **kw):
            if os.path.realpath(pfad) == codex:
                raise RuntimeError("unerwartet")
            return echt(pfad, inhalt, **kw)
        with mock.patch.object(wu, "atomar_schreiben", side_effect=schreiben):
            self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())

    def test_plist_wird_vor_der_fehlerauswertung_verschoben(self):
        self.lauf("sichern")
        self.lc_fehler.touch()
        reihenfolge = []
        echt_weg, echt_rueck = wu._plist_wegraeumen, wu.rueckfall

        def weg(a, aus):
            reihenfolge.append("plist")
            return echt_weg(a, aus)

        def rueck(a, aus):
            reihenfolge.append("rueckfall")
            return echt_rueck(a, aus)
        with mock.patch.object(wu, "_plist_wegraeumen", side_effect=weg), \
                mock.patch.object(wu, "rueckfall", side_effect=rueck):
            self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(reihenfolge[:2], ["plist", "rueckfall"])
        self.assertLess(self.ausgabe.index(next(z for z in self.ausgabe if z.startswith("Plist verschoben"))),
                        self.ausgabe.index(next(z for z in self.ausgabe if z.startswith("Start gescheitert"))))

    # C: nach bootout erst beide Dateien pruefen, dann schreiben
    def test_rueckfall_typfehler_waehrend_bootout_schreibt_keine_datei(self):
        self.lauf("sichern")
        self.lauf("umschalten", "--laden")
        echt = wu._dienst_entladen

        def entladen(a, aus):
            echt(a, aus)
            d = self.lesen(self.codex)
            d["hooks"]["PostToolUse"] = {"fremd": 1}
            self.codex.write_text(json.dumps(d, indent=2) + "\n")
        nachher_claude = self.claude.read_bytes()
        with mock.patch.object(wu, "_dienst_entladen", side_effect=entladen):
            self.assertEqual(self.lauf("rueckfall"), 1)
        self.assertEqual(self.claude.read_bytes(), nachher_claude)

    # D: Rechte und Besitzer am offenen Deskriptor
    def test_sicherung_zwischen_pruefung_und_oeffnen_ersetzt(self):
        self.lauf("sichern")
        echt_open = os.open
        sicherung = str(self.sicherung)

        def oeffnen(pfad, *args, **kw):
            if str(pfad) == sicherung:   # inhaltsgleiche Datei mit 0644 schiebt sich unmittelbar davor
                ersatz = sicherung + ".ersatz"
                shutil.copyfile(sicherung, ersatz)
                os.chmod(ersatz, 0o644)
                os.replace(ersatz, sicherung)
            return echt_open(pfad, *args, **kw)
        with mock.patch.object(wu.os, "open", side_effect=oeffnen):
            self.assertEqual(self.lauf("pruefen"), 1)
        self.assertTrue(any("Rechte 644" in z for z in self.ausgabe), self.ausgabe)

    # E: vor jeder Erfolgsmeldung Ladezustand neu pruefen
    def test_dienst_zwischendurch_entladen_fuehrt_rueckfall(self):
        self.lauf("sichern")
        echt = wu.ladezustand
        antworten = iter([wu.GELADEN, wu.NICHT_GELADEN])
        with mock.patch.object(wu, "ladezustand", side_effect=lambda a: next(antworten, None) or echt(a)):
            self.assertEqual(self.lauf("umschalten", "--laden"), 1, self.ausgabe)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())
        self.assertNotIn("Dienst geladen: ja", self.ausgabe)

    # F: bootout scheitert, Dienst danach aber nachweislich weg
    def test_bootout_fehler_dienst_weg_rueckfall_laeuft_durch(self):
        self.lauf("sichern")
        self.lauf("umschalten", "--laden")
        self.lc_weg_trotz_fehler.touch()
        self.assertEqual(self.lauf("rueckfall"), 0, self.ausgabe)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.lc_geladen.exists())
        self.assertTrue(any("bootout meldete rc=5" in z for z in self.ausgabe), self.ausgabe)


class HomeForm(Basis):
    def setUp(self):
        super().setUp()
        self.claude_hook = self.claude.parent / "hooks" / wu.MUSTER["claude"]
        self.claude_hook.parent.mkdir()
        self.claude_hook.touch()
        self.enterContext(mock.patch.dict(AUTO_CLAUDE,
            command='python3 "$HOME/.claude/hooks/auto-link-entities.py" 2>/dev/null || true'))
        self.schreibe(konfig(AUTO_CLAUDE), konfig(AUTO_CODEX))

    def _pruefe_abbruch_vor_schreiben(self, skript, *optionen):
        self.assertEqual(self.lauf("sichern"), 0)
        plist = self.plist.read_bytes()
        with mock.patch.object(wu, "atomar_schreiben", wraps=wu.atomar_schreiben) as schreiben:
            rc = self.lauf("umschalten", *optionen)
        schreiben.assert_not_called()
        self.assertEqual(rc, 1)
        self.assertIn(skript.name, self.ausgabe[-1])
        self.assertIn("lesbar", self.ausgabe[-1])
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertEqual(self.plist.read_bytes(), plist)
        self.assertFalse(any(z.startswith("bootstrap") for z in self.aufrufe()))

    def test_umschalten_fehlendes_hook_skript(self):
        self.claude_hook.unlink()
        self._pruefe_abbruch_vor_schreiben(self.claude_hook, "--laden")

    def test_umschalten_unlesbares_hook_skript(self):
        self.codex_hook.chmod(0)
        self._pruefe_abbruch_vor_schreiben(self.codex_hook)

    def test_rueckfall_nach_umschalten(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("umschalten", "--laden"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0, self.ausgabe)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.lc_geladen.exists())

    def test_startfehler_stellt_hooks_wieder_her(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.lc_fehler.touch()
        self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertTrue(any("bootstrap rc=5" in z for z in self.ausgabe))
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.lc_geladen.exists())
        self.assertFalse(self.plist.exists())


class Abschluss(Basis):
    def test_fehlendes_hook_skript_vor_rueckgabe_der_plist(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        vorher = ablage.read_bytes()
        self.codex_hook.unlink()
        with mock.patch.object(os, "link", wraps=os.link) as link, \
                mock.patch.object(wu, "atomar_schreiben", wraps=wu.atomar_schreiben) as schreiben:
            self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertIn(self.codex_hook.name, self.ausgabe[-1])
        link.assert_not_called()
        schreiben.assert_not_called()
        self.assertFalse(self.plist.exists())
        self.assertEqual(ablage.read_bytes(), vorher)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(any(z.startswith("bootstrap") for z in self.aufrufe()))

    def test_unlink_der_ablage_scheitert_entfernt_nur_eigenen_link(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        vorher = ablage.read_bytes()
        echt = os.unlink

        def unlink(pfad):
            if Path(pfad) == ablage:
                self.assertTrue(self.plist.samefile(ablage))
                if fremd:
                    ersatz = self.plist.with_suffix(".neu")
                    ersatz.write_bytes(vorher)
                    ersatz.replace(self.plist)
                raise PermissionError
            echt(pfad)

        for fremd in (False, True):
            with self.subTest(fremd=fremd), mock.patch.object(os, "unlink", side_effect=unlink):
                self.assertEqual(self.lauf("umschalten", "--laden"), 1)
                self.assertIn("PermissionError", self.ausgabe[-1])
                self.assertEqual(self.plist.exists(), fremd)
                if fremd:
                    self.assertFalse(self.plist.samefile(ablage))
                self.assertEqual(ablage.read_bytes(), vorher)
                self.assertEqual(self.bytes_jetzt(), self.vorher)
                self.assertFalse(any(z.startswith("bootstrap") for z in self.aufrufe()))

    def _defekte_plists(self):
        xml = self.plist.read_bytes()
        return {
            "abgeschnitten": xml[:-8],
            "ValueError": xml.replace(b"</dict>", b"<key>Zahl</key><integer>abc</integer></dict>"),
            "IndexError": b"<plist><key>x</key></plist>",
            "AttributeError": b"<plist><date>x</date></plist>",
            "binaer": b"bplist00defekt",
        }

    def _pruefe_plist_abbruch(self, pfad, defekt):
        pfad.write_bytes(defekt)
        self.ausgabe.clear()
        vorher = self.aufrufe()
        with mock.patch.object(os, "link", wraps=os.link) as link, \
                mock.patch.object(wu, "atomar_schreiben", wraps=wu.atomar_schreiben) as schreiben:
            self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        link.assert_not_called()
        schreiben.assert_not_called()
        self.assertEqual(self.aufrufe(), vorher)
        self.assertEqual(pfad.read_bytes(), defekt)
        self.assertEqual(self.bytes_jetzt(), self.vorher)

    def test_defekte_plist_in_ablage_warnt_und_bricht_ohne_treffer_ab(self):
        defekte = self._defekte_plists()
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        for art, defekt in defekte.items():
            with self.subTest(art=art):
                self._pruefe_plist_abbruch(ablage, defekt)
                self.assertFalse(self.plist.exists())
                self.assertEqual(self.ausgabe, [
                    "Warnung: Defekte Plist uebersprungen: " + ablage.name,
                    "Abbruch: Keine regulaere Plist mit passendem Label in der Ablage"])

    def test_defekte_plist_in_launchagents_bricht_ohne_schreiben_ab(self):
        self.assertEqual(self.lauf("sichern"), 0)
        ablage = self.zustand / self.plist.name
        original = self.plist.read_bytes()
        ablage.write_bytes(original)
        for art, defekt in self._defekte_plists().items():
            with self.subTest(art=art):
                self._pruefe_plist_abbruch(self.plist, defekt)
                self.assertEqual(ablage.read_bytes(), original)
                self.assertEqual(self.ausgabe, ["Abbruch: Plist nicht lesbar: " + str(self.plist)])

    def test_neueste_gueltige_plist_trotz_defekter_aelterer_kopien(self):
        self._pruefe_gueltige_ablage(zeit_kopien=1000)

    def test_aeltere_gueltige_plist_trotz_defekter_neuerer_kopien(self):
        self._pruefe_gueltige_ablage(zeit_kopien=3000)

    def _pruefe_gueltige_ablage(self, zeit_kopien):
        defekte = self._defekte_plists()
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        original = ablage.read_bytes()
        kopien = {}
        for i, defekt in enumerate(defekte.values()):
            pfad = self.zustand / (self.plist.name + ".20261201-00000%d" % i)
            pfad.write_bytes(defekt)
            os.utime(pfad, (zeit_kopien, zeit_kopien))
            kopien[pfad] = defekt
        os.utime(ablage, (2000, 2000))
        self.ausgabe.clear()
        self.assertEqual(self.lauf("umschalten", "--laden"), 0, self.ausgabe)
        self.assertEqual(self.plist.read_bytes(), original)
        self.assertFalse(ablage.exists())
        self.assertTrue(self.lc_geladen.exists())
        self.assertCountEqual([z for z in self.ausgabe if z.startswith("Warnung:")],
                              ["Warnung: Defekte Plist uebersprungen: " + p.name for p in kopien])
        for pfad, defekt in kopien.items():
            self.assertEqual(pfad.read_bytes(), defekt)

    def test_plist_beim_zuruecklegen_belegt_schreibt_nichts(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        vorher = ablage.read_bytes()
        neu = plistlib.dumps({"Label": wu.LABEL, "Neu": True})
        echt = wu.ladezustand

        def belegen(a):
            self.plist.write_bytes(neu)  # nach der Auswahl der Quelle
            return echt(a)

        with mock.patch.object(wu, "ladezustand", side_effect=belegen), \
                mock.patch.object(wu, "atomar_schreiben", wraps=wu.atomar_schreiben) as schreiben:
            rc = self.lauf("umschalten", "--laden")
        self.assertEqual(rc, 1)
        schreiben.assert_not_called()
        self.assertEqual(self.plist.read_bytes(), neu)
        self.assertEqual(ablage.read_bytes(), vorher)
        self.assertFalse(any(z.startswith("bootstrap") for z in self.aufrufe()))

    def test_plist_erscheint_waehrend_umschalten(self):
        vorher = self.plist.read_bytes()
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("umschalten", "--laden"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        neu = plistlib.dumps({"Label": wu.LABEL, "Neu": True})
        echt = wu.atomar_schreiben

        def schreiben(pfad, *args, **kw):
            echt(pfad, *args, **kw)
            if Path(pfad) == self.codex and self.codex.read_bytes() != self.vorher[1]:
                self.plist.write_bytes(neu)

        self.lc_log.unlink()
        with mock.patch.object(wu, "atomar_schreiben", side_effect=schreiben):
            rc = self.lauf("umschalten", "--laden")
        self.assertEqual(rc, 1)
        self.assertEqual(self.plist.read_bytes(), neu)
        self.assertEqual((self.zustand / self.plist.name).read_bytes(), vorher)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(any(z.startswith("bootstrap") for z in self.aufrufe()))

    def test_plist_ausgetauscht_bei_teilfehler(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        neu = self.plist.with_suffix(".neu")
        neu.write_bytes(ablage.read_bytes())
        identitaet = neu.stat()
        echt = wu.atomar_schreiben

        def schreiben(pfad, *args, **kw):
            if Path(pfad) == self.codex:
                neu.replace(self.plist)
                raise PermissionError
            echt(pfad, *args, **kw)

        with mock.patch.object(wu, "atomar_schreiben", side_effect=schreiben):
            self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertTrue(self.plist.exists())
        self.assertTrue(os.path.samestat(self.plist.stat(), identitaet))
        self.assertEqual(ablage.read_bytes(), self.plist.read_bytes())
        self.assertEqual(self.bytes_jetzt(), self.vorher)

    def test_veraltete_zeitstempel_ablage(self):
        self.assertEqual(self.lauf("sichern"), 0)
        alt = self.zustand / (self.plist.name + ".20261201-000000")
        alt.write_bytes(plistlib.dumps({"Label": wu.LABEL, "Alt": True}))
        neu = plistlib.dumps({"Label": wu.LABEL, "Neu": True})
        self.plist.write_bytes(neu)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        os.utime(alt, (1000, 1000))
        os.utime(ablage, (2000, 2000))
        self.assertEqual(self.lauf("umschalten", "--laden"), 0, self.ausgabe)
        self.assertEqual(self.plist.read_bytes(), neu)
        self.assertFalse(ablage.exists())
        self.assertTrue(alt.exists())

    def test_neueste_passende_ablage_gewinnt(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        passend = self.zustand / (self.plist.name + ".20261201-000000")
        fremd = self.zustand / (self.plist.name + ".20261202-000000")
        neu = plistlib.dumps({"Label": wu.LABEL, "Neu": True})
        passend.write_bytes(neu)
        fremd.write_bytes(plistlib.dumps({"Label": "anderer.dienst"}))
        for zeit, pfad in enumerate((ablage, passend, fremd), start=1000):
            os.utime(pfad, (zeit, zeit))
        self.assertEqual(self.lauf("umschalten", "--laden"), 0, self.ausgabe)
        self.assertEqual(self.plist.read_bytes(), neu)
        self.assertFalse(passend.exists())
        self.assertTrue(ablage.exists() and fremd.exists())

    def test_gleiche_mtime_bricht_ohne_schreiben_ab(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        zweite = self.zustand / (self.plist.name + ".20261201-000000")
        zweite.write_bytes(plistlib.dumps({"Label": wu.LABEL, "Andere": True}))
        for pfad in (ablage, zweite):
            os.utime(pfad, (1000, 1000))
        self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertIn("mehrdeutig", self.ausgabe[-1])
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())
        self.assertTrue(ablage.exists() and zweite.exists())

    def test_lesefehler_der_neuesten_ablage_bricht_ab_statt_aeltere_zu_nehmen(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        ablage = self.zustand / self.plist.name
        aeltere = self.zustand / (self.plist.name + ".20261201-000000")
        aeltere_inhalt = plistlib.dumps({"Label": wu.LABEL, "Alt": True})
        aeltere.write_bytes(aeltere_inhalt)
        neueste_inhalt = ablage.read_bytes()
        os.utime(aeltere, (1000, 1000))
        os.utime(ablage, (2000, 2000))
        echt = plistlib.load

        def laden(fh, *args, **kw):
            if Path(getattr(fh, "name", "")) == ablage:
                raise PermissionError(13, "Permission denied", str(ablage))
            return echt(fh, *args, **kw)

        self.ausgabe.clear()
        if self.lc_log.exists():
            self.lc_log.unlink()
        with mock.patch.object(wu.plistlib, "load", side_effect=laden) as geladen:
            rc = self.lauf("umschalten", "--laden")
        self.assertIn(str(ablage), [str(getattr(c.args[0], "name", "")) for c in geladen.call_args_list])
        self.assertEqual(rc, 1, self.ausgabe)
        self.assertEqual(self.ausgabe, ["Abbruch: Plist nicht lesbar (PermissionError)"])
        self.assertFalse(os.path.lexists(self.plist))
        self.assertEqual(ablage.read_bytes(), neueste_inhalt)
        self.assertEqual(aeltere.read_bytes(), aeltere_inhalt)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.lc_geladen.exists())
        self.assertFalse(any(z.startswith("bootstrap") for z in self.aufrufe()))

    def test_erneut_laden_nach_rueckfall(self):
        plist = self.plist.read_bytes()
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("umschalten", "--laden"), 0)
        self.assertEqual(self.lauf("rueckfall"), 0)
        self.assertEqual(self.lauf("pruefen"), 0, self.ausgabe)
        ablage = self.zustand / self.plist.name
        self.assertEqual(ablage.read_bytes(), plist)
        self.assertFalse(self.plist.exists())
        self.assertEqual(self.lauf("umschalten", "--laden"), 0, self.ausgabe)
        self.assertEqual(self.plist.read_bytes(), plist)
        self.assertFalse(ablage.exists())
        self.assertTrue(self.lc_geladen.exists())
        self.assertEqual(self.lauf("pruefen"), 0)

    def test_erneut_laden_nach_startfehler_mit_zeitstempel(self):
        plist = self.plist.read_bytes()
        self.assertEqual(self.lauf("sichern"), 0)
        ablage = self.zustand / self.plist.name
        ablage.write_bytes(b"alte Ablage")
        self.lc_fehler.touch()
        self.assertEqual(self.lauf("umschalten", "--laden"), 1)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertFalse(self.plist.exists())
        verschoben, = self.zustand.glob(self.plist.name + ".*")
        self.assertEqual(verschoben.read_bytes(), plist)
        self.lc_fehler.unlink()
        self.assertEqual(self.lauf("umschalten", "--laden"), 0, self.ausgabe)
        self.assertEqual(self.plist.read_bytes(), plist)
        self.assertFalse(verschoben.exists())
        self.assertEqual(ablage.read_bytes(), b"alte Ablage")
        self.assertTrue(self.lc_geladen.exists())
        self.assertEqual(self.lauf("pruefen"), 0)

    def test_direkter_rueckfall_trotz_broken_pipe(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("umschalten", "--laden"), 0)
        staende = []

        def aus(zeile):
            if zeile == "Dienst nicht geladen":
                staende.append(self.bytes_jetzt())
                raise BrokenPipeError

        rc = self.lauf("rueckfall", aus=aus)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertEqual(staende, [self.vorher])
        self.assertEqual(rc, 0)
        self.assertFalse(self.lc_geladen.exists())
        self.assertFalse(self.plist.exists())

    def test_teilfehler_trotz_broken_pipe_zurueckgesetzt(self):
        self.assertEqual(self.lauf("sichern"), 0)
        echt = wu.atomar_schreiben

        def schreiben(pfad, *args, **kw):
            if Path(pfad) == self.codex:
                raise PermissionError
            return echt(pfad, *args, **kw)

        def aus(zeile):
            if zeile.startswith("Plist"):
                raise BrokenPipeError

        with mock.patch.object(wu, "atomar_schreiben", side_effect=schreiben):
            rc = self.lauf("umschalten", "--laden", aus=aus)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertEqual(rc, 1)
        self.assertFalse(self.plist.exists())

    def test_startfehler_rueckfall_vor_ausgabe(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.lc_fehler.touch()
        staende = []

        def aus(zeile):
            if zeile.startswith("Start gescheitert"):
                staende.append(self.bytes_jetzt())
                raise OSError

        rc = self.lauf("umschalten", "--laden", aus=aus)
        self.assertEqual(self.bytes_jetzt(), self.vorher)
        self.assertEqual(staende, [self.vorher])
        self.assertEqual(rc, 1)
        self.assertFalse(self.plist.exists())

    def test_pruefen_gesamtzustand(self):
        self.assertEqual(self.lauf("sichern"), 0)
        for aktiv in (True, False):
            if not aktiv:
                self.assertEqual(self.lauf("umschalten"), 0)
                with self.subTest(zwischenstand=True):
                    self.assertIn("Zwischenstand", self.ausgabe[-1])
            for geladen in (False, True):
                with self.subTest(hooks=aktiv, dienst=geladen):
                    if geladen:
                        self.lc_geladen.touch()
                    else:
                        self.lc_geladen.unlink(missing_ok=True)
                    self.ausgabe.clear()
                    rc = self.lauf("pruefen")
                    if aktiv and geladen:
                        self.assertEqual(rc, 3)
                        self.assertIn("Parallelbetrieb", self.ausgabe[-1])
                    elif not aktiv and not geladen:
                        self.assertEqual(rc, 4)
                        self.assertIn("Ausfall", self.ausgabe[-1])
                    else:
                        self.assertEqual(rc, 0)

    def test_pruefen_gemischte_treffer(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("umschalten"), 0)
        self.codex.write_bytes(self.vorher[1])
        self.assertEqual(self.lauf("pruefen"), 1)
        self.lc_geladen.touch()
        self.assertEqual(self.lauf("pruefen"), 1)

    def test_rueckfall_fehlendes_hook_skript(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("umschalten", "--laden"), 0)
        self.codex_hook.unlink()
        self.assertEqual(self.lauf("rueckfall"), 1)
        self.assertIn(self.codex_hook.name, self.ausgabe[-1])
        self.assertTrue(self.lc_geladen.exists())

    def test_rueckfall_unlesbares_hook_skript(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("umschalten"), 0)
        self.claude_hook.chmod(0)
        self.assertEqual(self.lauf("rueckfall"), 1)
        self.assertIn(self.claude_hook.name, self.ausgabe[-1])
        self.assertIn("lesbar", self.ausgabe[-1])

    def test_rueckfall_hook_skript_waehrend_entladen_entfernt(self):
        self.assertEqual(self.lauf("sichern"), 0)
        self.assertEqual(self.lauf("umschalten", "--laden"), 0)
        echt = wu._dienst_entladen

        def entladen(a, aus):
            echt(a, aus)
            self.codex_hook.unlink()

        with mock.patch.object(wu, "_dienst_entladen", side_effect=entladen):
            self.assertEqual(self.lauf("rueckfall"), 1)
        self.assertIn(self.codex_hook.name, self.ausgabe[-1])


if __name__ == "__main__":
    unittest.main()
