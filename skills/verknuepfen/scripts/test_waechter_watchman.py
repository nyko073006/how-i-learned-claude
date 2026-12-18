"""Tests fuer waechter_watchman.py (Watchman-Protokoll, Bestandsvergleich, Umbenennung, Startprobe).
Keine echte Watchman-Verbindung: erfundene Antworten ueber einen Ersatz-Transport oder ein Ersatzprogramm
im Wegwerf-Ordner. Nur erfundene Pfade.

    python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts -p test_waechter_watchman.py -v
"""
import atexit
import collections
import json
import random
import os
import shutil
import stat
import sys
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

# Vorspann VOR dem Import: HOME, Einstellungen, Sperrdatei und Protokoll zeigen in einen Wegwerf-Ordner.
_HOME = tempfile.mkdtemp(prefix="watchman-test-home-")
atexit.register(shutil.rmtree, _HOME, True)
os.environ["HOME"] = _HOME
os.environ["CLAUDE_SKILLS_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt.json")
os.environ["VERKNUEPFEN_EINSTELLUNGEN"] = os.path.join(_HOME, "fehlt-v.json")
os.environ["AUTO_LINK_SPERRE"] = os.path.join(_HOME, "sperre.json")
os.environ["AUTO_LINK_LOG"] = os.path.join(_HOME, "auto-link.log")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verknuepfen as vk  # noqa: E402
from waechter_watchman import Watchman, WatchmanFehler, auswerten  # noqa: E402
from waechter_zustand import Zustand  # noqa: E402

NAME = "verknuepfen-waechter"


def setUpModule():
    os.environ["VERKNUEPFEN_TEST"] = "1"


def datei(name, ino, mtime_ns, exists=True, dev=1, size=10, new=False):
    return {"name": name, "exists": exists, "new": new, "type": "f", "dev": dev, "ino": ino,
            "mtime_ns": mtime_ns, "size": size}


def stand(ino, mtime_ns=100, dev=1, size=10):
    return {"dev": dev, "ino": ino, "mtime_ns": mtime_ns, "size": size}


def arten(p):
    return sorted((e.art, e.rel, e.alt) for e in p.ereignisse)


def abo(clock, files, fresh=False):
    return {"subscription": NAME, "root": "/x", "clock": clock, "is_fresh_instance": fresh,
            "files": files, "unilateral": True}


def folge(p):
    return [(e.art, e.rel, e.alt) for e in p.ereignisse]


# --- Modell fuer den Eigenschaftstest (Fix-Runde 4, Festlegung Lead: Nettovergleich) -------------------

PFADE = [c + ".md" for c in "abcdef"]
SEED = 20261215
FAELLE = 3000
FAELLE_WATCHMAN = 1000


def _ident(s):
    return s["dev"], s["ino"]


def zufallsfall(rnd):
    """Zufaelliger alter Bestand, Vormerkungen und Endbestand ueber die Pfade a bis f mit kleinen
    Inode-Mengen: Umbenennungen, Ketten, Zyklen, harte Links, Loeschungen und Neuanlagen."""
    alt = {}
    for p in PFADE:
        if rnd.random() < 0.65:
            alt[p] = stand(rnd.randint(1, 5), rnd.choice((100, 200)), dev=rnd.choice((1, 1, 1, 2)))
    vor = {p: stand(rnd.randint(1, 7)) for p in PFADE if p not in alt and rnd.random() < 0.25}
    for s in vor.values():
        if rnd.random() < 0.2:
            s["mehrdeutig"] = True   # Fix-Runde 5: Vormerkung eines harten Links sperrt nur
    return alt, vor, zufallsende(rnd, alt, vor)


def zufallsende(rnd, alt, vor):
    """Zufaelliger Folgebestand aus alten und vorgemerkten Identitaeten, teils mit neuem Stand, und Neuanlagen."""
    herkunft = [{k: s[k] for k in ("dev", "ino", "mtime_ns", "size")} for s in list(alt.values()) + list(vor.values())]
    end = {}
    for p in PFADE:
        r = rnd.random()
        if r < 0.15:
            continue
        if r < 0.35 and p in alt:
            end[p] = dict(alt[p])
        elif r < 0.8 and herkunft:
            s = dict(rnd.choice(herkunft))
            if rnd.random() < 0.3:
                s[rnd.choice(("mtime_ns", "size"))] += 1
            end[p] = s
        else:
            end[p] = stand(rnd.randint(1, 9), rnd.choice((100, 300)))
    return end


def delta(von, nach):
    """Watchman-Delta (Dateiliste ohne frische Instanz) von Bestand von zu Bestand nach."""
    files = []
    for p in sorted(set(von) | set(nach)):
        if p not in nach:
            s = von[p]
            files.append(datei(p, s["ino"], s["mtime_ns"], exists=False, dev=s["dev"], size=s["size"]))
        elif von.get(p) != nach[p]:
            s = nach[p]
            files.append(datei(p, s["ino"], s["mtime_ns"], dev=s["dev"], size=s["size"]))
    return files


def erwartete_umbenennungen(alt, vor, end):
    """Unabhaengig von der Umsetzung: Paare (alt, neu) mit genau einmal alter und genau einmal neuer
    Identitaet an einem anderen Pfad, ohne Paare auf einem Zyklus des ganzen Zuordnungsgraphen."""
    alte = {**{p: s for p, s in vor.items() if p not in alt}, **alt}
    za = collections.Counter()
    for s in alte.values():
        za[_ident(s)] += 2 if s.get("mehrdeutig") else 1   # gesperrte Vormerkung ist nie eindeutig
    ze = collections.Counter(_ident(s) for s in end.values())
    kanten = {(p, q) for p, s in alte.items() for q, t in end.items() if p != q and _ident(s) == _ident(t)}

    def erreicht(von, zu):
        offen, gesehen = [von], {von}
        while offen:
            x = offen.pop()
            if x == zu:
                return True
            for a, b in kanten:
                if a == x and b not in gesehen:
                    gesehen.add(b)
                    offen.append(b)
        return False
    eindeutig = {(p, q) for p, q in kanten if za[_ident(alte[p])] == 1 and ze[_ident(end[q])] == 1}
    zyklisch = {(p, q) for p, q in kanten if erreicht(q, p)}
    return eindeutig - zyklisch, zyklisch, kanten - eindeutig


def modell_anwenden(tc, alt, vor, end, ereignisse, ohne_arbeit=()):
    """Wendet die Ereignisse in Listenfolge auf ein Modell an, das je Pfad Arbeit und Sperre haelt
    (Semantik von Zustand.aenderung, loeschen, umbenennen und sperre_umbenennen). Prueft dabei, dass jedes
    Ereignis auf einen zum Anwendungszeitpunkt vorhandenen Pfad verweist und jedes Umbenennungsziel frei
    ist. Liefert (arbeit, sperre)."""
    vorgemerkt = {p for p in vor if p not in alt}
    arbeit = {p: ("alt", p) for p in alt if p not in ohne_arbeit}
    sperre = {p: {("alt", p)} for p in list(alt) + sorted(vorgemerkt)}
    vorhanden = set(alt)
    tc.assertEqual(len(ereignisse), len({(e.art, e.rel) for e in ereignisse}), "doppeltes Ereignis")
    for k, e in enumerate(ereignisse):
        if e.art == "umbenennung":
            tc.assertTrue(e.alt in vorhanden or e.alt in vorgemerkt, "Quelle %s fehlt" % e.alt)
            tc.assertNotEqual(e.alt, e.rel)
            spaeter = [x.alt for x in ereignisse[k + 1:] if x.art == "umbenennung"]
            tc.assertNotIn(e.rel, spaeter, "Ziel %s noch nicht frei" % e.rel)
            a = arbeit.pop(e.alt, None)
            arbeit[e.rel] = a if a is not None else ("neu", e.rel)
            sperre[e.rel] = sperre.get(e.rel, set()) | sperre.pop(e.alt, set())
            vorhanden.discard(e.alt)
            vorgemerkt.discard(e.alt)
            vorhanden.add(e.rel)
        elif e.art == "loeschung":
            tc.assertIn(e.rel, vorhanden, "Loeschung ohne Pfad")
            tc.assertNotIn(e.rel, end, "Loeschung eines bleibenden Pfads")
            arbeit.pop(e.rel, None)
            vorhanden.discard(e.rel)
        elif e.art == "aenderung":
            tc.assertIn(e.rel, end, "Aenderung ohne Pfad")
            arbeit[e.rel] = ("frisch", e.rel)
            vorhanden.add(e.rel)
        else:
            tc.fail("unbekannte Art %r" % e.art)
    tc.assertEqual(vorhanden, set(end))
    return arbeit, sperre


def modell_pruefen(tc, alt, vor, end, ereignisse, ohne_arbeit=()):
    """Nettobild: Sperre und Arbeit folgen jeder eindeutig identifizierten Notiz, unveraenderte Pfade bleiben
    unberuehrt, alles andere bekommt frische Arbeit, nirgends landet eine fremde Sperre. Liefert die
    erwarteten Umbenennungen, Zyklus- und mehrdeutige Kanten sowie die Arbeit des Modells."""
    paare, zyklisch, mehrdeutig = erwartete_umbenennungen(alt, vor, end)
    tc.assertEqual({(e.alt, e.rel) for e in ereignisse if e.art == "umbenennung"}, paare)
    arbeit, sperre = modell_anwenden(tc, alt, vor, end, ereignisse, ohne_arbeit)
    alte = {**vor, **alt}
    quelle_von = {q: p for p, q in paare}
    beruehrt = {e.rel for e in ereignisse} | {e.alt for e in ereignisse if e.alt}
    for q, s in end.items():
        erlaubt = {("alt", q)} if q in alte else set()
        if q in quelle_von:
            p = quelle_von[q]
            erlaubt.add(("alt", p))
            tc.assertIn(("alt", p), sperre[q], "Sperre folgt %s nicht nach %s" % (p, q))
            gleich = all(alte[p][k] == s[k] for k in ("mtime_ns", "size"))
            if not gleich:
                tc.assertEqual(arbeit[q], ("frisch", q))
            elif p in alt and p not in ohne_arbeit:
                tc.assertEqual(arbeit[q], ("alt", p), "Arbeit folgt %s nicht" % p)
            else:
                tc.assertIn(arbeit[q][0], ("neu", "frisch"))
        elif q in alt and alt[q] == s:
            tc.assertNotIn(q, beruehrt, "Ereignis fuer unveraenderten Pfad %s" % q)
            tc.assertEqual(arbeit.get(q), None if q in ohne_arbeit else ("alt", q))
        else:
            tc.assertEqual(arbeit[q], ("frisch", q))
        tc.assertLessEqual(sperre.get(q, set()), erlaubt, "fremde Sperre an %s" % q)
    for q in set(arbeit) - set(end):
        tc.fail("Arbeit an verschwundenem Pfad %s" % q)
    for p, q in paare:
        for x, toks in sperre.items():
            if x != q:
                tc.assertNotIn(("alt", p), toks, "Sperre von %s bleibt an %s" % (p, x))
    return paare, zyklisch, mehrdeutig, arbeit


class Ersatz:
    """Transport ohne Prozess: Befehle bekommen der Reihe nach vorbereitete Antworten, der Strom
    liefert vorbereitete PDUs (dict, Aufrufbares oder Ausnahme). Leer: Fristablauf (None)."""

    def __init__(self, antworten=(), pdus=()):
        self.antworten = list(antworten)
        self.pdus = list(pdus)
        self.befehle = []
        self.fristen = []
        self.abos = []
        self.geschlossen = False

    def befehl(self, cmd, frist):
        self.befehle.append(cmd)
        self.fristen.append(frist)
        if not self.antworten:
            raise AssertionError("unerwarteter Befehl %r" % (cmd,))
        a = self.antworten.pop(0)
        if isinstance(a, Exception):
            raise a
        return a(cmd) if callable(a) else a

    def abonnieren(self, cmd):
        self.abos.append(cmd)
        return self

    def empfangen(self, frist):
        if not self.pdus:
            time.sleep(min(frist, 0.01))
            return None
        p = self.pdus.pop(0)
        if isinstance(p, Exception):
            raise p
        return p() if callable(p) else p

    def schliessen(self):
        self.geschlossen = True


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="watchman-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.vault = os.path.join(self.tmp, "Vault")
        os.mkdir(self.vault)
        self.wurzel = os.path.realpath(self.tmp)

    def watch(self):
        return {"version": "t", "watch": self.wurzel, "relative_path": "Vault"}

    def gestartet(self, pdus=(), antworten=(), uhr="c:1", bestand=None, start_files=()):
        """Watchman mit Ersatz, gestartet ab uhr mit bestand; liefert (Watchman, Ersatz, Startpaket)."""
        e = Ersatz([{"version": "t"}, self.watch(),
                    {"clock": "c:2", "is_fresh_instance": False, "files": list(start_files)}]
                   + list(antworten),
                   [{"subscribe": NAME, "clock": "c:2"}] + list(pdus))
        w = Watchman(self.vault, transport=e)
        self.addCleanup(w.schliessen)
        p = w.start(uhr, dict(bestand or {}))
        return w, e, p


class Protokoll(unittest.TestCase):
    def test_erststart_verlinkt_keinen_bestand(self):
        a = {"clock": "c:1:2:3:4", "is_fresh_instance": True,
             "files": [datei("A.md", 7, 100)]}
        p = auswerten(a, {}, True)
        self.assertEqual(p.ereignisse, [])
        self.assertIn("A.md", p.bestand)
        self.assertEqual(p.uhr, "c:1:2:3:4")

    def test_ausfall_mit_ungueltiger_uhr(self):
        # Pruefschwerpunkt 2: frische Instanz nach Neustart, nur Aenderungen gegenueber dem Bestand
        alt = {"A.md": {"dev": 1, "ino": 7, "mtime_ns": 100, "size": 10},
               "B.md": {"dev": 1, "ino": 8, "mtime_ns": 100, "size": 10}}
        a = {"clock": "c:2:3:4:5", "is_fresh_instance": True,
             "files": [datei("A.md", 7, 100), datei("B.md", 8, 200),
                       datei("C.md", 9, 200)]}
        p = auswerten(a, alt, False)
        self.assertEqual(sorted(e.rel for e in p.ereignisse), ["B.md", "C.md"])
        self.assertEqual(sorted(p.bestand), ["A.md", "B.md", "C.md"])
        self.assertEqual(p.uhr, "c:2:3:4:5")

    def test_ausfall_erkennt_loeschung_und_umbenennung(self):
        alt = {"A.md": stand(7), "Weg.md": stand(8), "Alt.md": stand(17)}
        a = {"clock": "c:3", "is_fresh_instance": True,
             "files": [datei("A.md", 7, 100), datei("Neu.md", 17, 100)]}
        p = auswerten(a, alt, False)
        self.assertEqual(folge(p), [("umbenennung", "Neu.md", "Alt.md"), ("loeschung", "Weg.md", None)])
        self.assertEqual(sorted(p.bestand), ["A.md", "Neu.md"])

    def test_bestand_wird_kopiert(self):
        alt = {"A.md": stand(7)}
        p = auswerten({"clock": "c:2", "files": [datei("A.md", 7, 200)]}, alt, False)
        self.assertEqual(alt, {"A.md": stand(7)})
        self.assertEqual(p.bestand["A.md"]["mtime_ns"], 200)

    def test_unveraenderter_stand_kein_ereignis(self):
        # Festlegung Lead: xattr oder Auslagerung melden die Datei mit unveraendertem Stand
        alt = {"A.md": stand(7), "B.md": stand(8)}
        p = auswerten({"clock": "c:2", "files": [datei("A.md", 7, 100), datei("B.md", 8, 100, size=11)]},
                      alt, False)
        self.assertEqual(arten(p), [("aenderung", "B.md", None)])

    def test_unvollstaendiger_altstand_ist_aenderung(self):
        p = auswerten({"clock": "c:2", "files": [datei("A.md", 7, 100)]},
                      {"A.md": {"mtime": 1.5, "groesse": 3}}, False)
        self.assertEqual(arten(p), [("aenderung", "A.md", None)])

    def test_loeschung_ohne_felder(self):
        alt = {"A.md": stand(7), "B.md": stand(8)}
        p = auswerten({"clock": "c:2", "files": [{"name": "A.md", "exists": False},
                                                {"name": "Unbekannt.md", "exists": False}]}, alt, False)
        self.assertEqual(arten(p), [("loeschung", "A.md", None)])
        self.assertEqual(sorted(p.bestand), ["B.md"])

    def test_rename_und_fremde_neuanlage(self):
        # Pruefschwerpunkt 4: Umbenennung und unabhaengige Neuanlage im selben Stapel
        alt = {"Alt.md": stand(17), "B.md": stand(8)}
        a = {"clock": "c:2", "is_fresh_instance": False,
             "files": [datei("Alt.md", 17, 100, exists=False), datei("Neu.md", 17, 100, new=True),
                       datei("Anders.md", 23, 100, new=True)]}
        p = auswerten(a, alt, False)
        self.assertEqual(
            sorted((e.art, e.rel, e.alt) for e in p.ereignisse),
            [("aenderung", "Anders.md", None), ("umbenennung", "Neu.md", "Alt.md")],
        )
        self.assertEqual(sorted(p.bestand), ["Anders.md", "B.md", "Neu.md"])

    def test_umbenennung_ueber_bestehende_notiz(self):
        alt = {"Alt.md": stand(17), "Ziel.md": stand(5)}
        a = {"clock": "c:2", "files": [datei("Alt.md", 17, 100, exists=False), datei("Ziel.md", 17, 100)]}
        self.assertEqual(arten(auswerten(a, alt, False)), [("umbenennung", "Ziel.md", "Alt.md")])

    def test_ersatz_gleicher_pfad_ist_aenderung(self):
        # Obsidian ersetzt die Datei beim Speichern: gleicher Pfad, neue Inode
        alt = {"A.md": stand(7), "B.md": stand(9)}
        p = auswerten({"clock": "c:2", "files": [datei("A.md", 8, 100)]}, alt, False)
        self.assertEqual(arten(p), [("aenderung", "A.md", None)])
        self.assertEqual(p.bestand["A.md"]["ino"], 8)
        # gleiche Inode, neue mtime: ebenfalls Aenderung am selben Pfad
        p = auswerten({"clock": "c:3", "files": [datei("A.md", 7, 200)]}, alt, False)
        self.assertEqual(arten(p), [("aenderung", "A.md", None)])

    def test_mehrdeutige_inode_keine_sperrenuebertragung(self):
        faelle = {
            "zwei Quellen": ({"Alt1.md": stand(17), "Alt2.md": stand(17)},
                             [datei("Alt1.md", 17, 100, exists=False), datei("Alt2.md", 17, 100, exists=False),
                              datei("Neu.md", 17, 100)],
                             [("aenderung", "Neu.md", None), ("loeschung", "Alt1.md", None),
                              ("loeschung", "Alt2.md", None)]),
            "zwei Ziele": ({"Alt.md": stand(17)},
                           [datei("Alt.md", 17, 100, exists=False), datei("Neu1.md", 17, 100),
                            datei("Neu2.md", 17, 100)],
                           [("aenderung", "Neu1.md", None), ("aenderung", "Neu2.md", None),
                            ("loeschung", "Alt.md", None)]),
            "harter Link bleibt": ({"Alt.md": stand(17), "B.md": stand(17)},
                                   [datei("Alt.md", 17, 100, exists=False), datei("Neu.md", 17, 100)],
                                   [("aenderung", "Neu.md", None), ("loeschung", "Alt.md", None)]),
            "anderes Geraet": ({"Alt.md": stand(17, dev=1)},
                               [datei("Alt.md", 17, 100, exists=False), datei("Neu.md", 17, 100, dev=2)],
                               [("aenderung", "Neu.md", None), ("loeschung", "Alt.md", None)]),
            "gleicher Inhalt andere Inode": ({"Alt.md": stand(17)},
                                             [datei("Alt.md", 17, 100, exists=False),
                                              datei("Neu.md", 18, 100)],
                                             [("aenderung", "Neu.md", None), ("loeschung", "Alt.md", None)]),
        }
        for name, (alt, files, erwartet) in faelle.items():
            with self.subTest(name):
                p = auswerten({"clock": "c:2", "files": files}, alt, False)
                self.assertEqual(arten(p), erwartet)
                self.assertNotIn("umbenennung", [e.art for e in p.ereignisse])

    def test_nfd_und_icloud_platzhalter(self):
        nfd = unicodedata.normalize("NFD", "Notiz Ä.md")
        nfc = unicodedata.normalize("NFC", "Notiz Ä.md")
        self.assertNotEqual(nfd, nfc)
        files = [datei(nfd, 7, 100), datei(".Andere.md.icloud", 8, 100), datei("Bild.png", 9, 100)]
        # P5: dataless gemeldete Datei ist eine normale .md mit ihrem Namen
        with mock.patch.object(vk.vl, "ist_platzhalter", return_value=True):
            p = auswerten({"clock": "c:2", "files": files}, {}, False)
            self.assertEqual(arten(p), [("aenderung", nfc, None)])
            self.assertEqual(list(p.bestand), [nfc])
            # unveraenderter Stand nach Auslagerung: kein Ereignis, auch unter NFD gemeldet
            p2 = auswerten({"clock": "c:3", "files": [datei(nfd, 7, 100)]}, p.bestand, False)
            self.assertEqual(p2.ereignisse, [])
            p3 = auswerten({"clock": "c:4", "files": [datei(nfd, 7, 100, exists=False)]}, p.bestand, False)
            self.assertEqual(arten(p3), [("loeschung", nfc, None)])

    def test_pfade_ausserhalb_abgelehnt(self):
        alt = {"A.md": stand(7)}
        files = [datei("/etc/x.md", 1, 1), datei("../x.md", 2, 1), datei("a/../../x.md", 3, 1),
                 datei("", 4, 1), datei("../A.md", 7, 1, exists=False),
                 datei("memory/M.md", 6, 1), datei("./A.md", 7, 100)]
        p = auswerten({"clock": "c:2", "files": files}, alt, False)
        self.assertEqual(p.ereignisse, [])
        self.assertEqual(p.bestand, alt)

    def test_kein_ordner_oder_link(self):
        for typ in ("d", "l", "sonstiger"):
            with self.subTest(typ=typ):
                f = {"name": "A.md", "exists": True, "type": typ}
                p = auswerten({"clock": "c:2", "files": [f]}, {"A.md": stand(7)}, False)
                self.assertEqual(p.bestand, {})
                self.assertEqual(folge(p), [("loeschung", "A.md", None)])
        f = datei("A.md", 7, 1)
        del f["type"]
        for felder in ({}, {"type": None}, {"type": 7}, {"type": ""}):
            with self.subTest(felder=felder), self.assertRaises(WatchmanFehler):
                auswerten({"clock": "c:2", "files": [dict(f, **felder)]}, {"A.md": stand(7)}, False)

    def test_umbenennung_trotz_neuer_datei_am_alten_pfad(self):
        # Fix-Runde 1, Befund 1: Alt.md (17) nach Neu.md verschoben, danach neue Alt.md (23)
        for fresh in (True, False):
            with self.subTest(fresh=fresh):
                a = {"clock": "c:2", "is_fresh_instance": fresh,
                     "files": [datei("Alt.md", 23, 200), datei("Neu.md", 17, 100)]}
                p = auswerten(a, {"Alt.md": stand(17)}, False)
                erwartet = ([("umbenennung", "Neu.md", "Alt.md"), ("aenderung", "Alt.md", None)] if not fresh
                            else [("aenderung", "Alt.md", None), ("aenderung", "Neu.md", None)])   # frisch: pfadweise
                self.assertEqual([(e.art, e.rel, e.alt) for e in p.ereignisse], erwartet)

    def test_zyklus_keine_umbenennung(self):
        # nur echte Zyklen bekommen keine Uebertragung (Festlegung Lead, Fix-Runde 2)
        faelle = {
            "Tausch": ({"A.md": stand(1), "B.md": stand(2)}, [datei("A.md", 2, 100), datei("B.md", 1, 100)],
                       [("aenderung", "A.md", None), ("aenderung", "B.md", None)]),
            "Dreieck": ({"A.md": stand(1), "B.md": stand(2), "C.md": stand(3)},
                        [datei("A.md", 3, 100), datei("B.md", 1, 100), datei("C.md", 2, 100)],
                        [("aenderung", "A.md", None), ("aenderung", "B.md", None), ("aenderung", "C.md", None)]),
        }
        for name, (alt, files, erwartet) in faelle.items():
            with self.subTest(name):
                self.assertEqual(arten(auswerten({"clock": "c:2", "files": files}, alt, False)), erwartet)

    def test_kette_in_abhaengigkeitsfolge(self):
        # Fix-Runde 2, E: A->B->C wird vom Ende her gemeldet, Listenfolge ist Anwendungsfolge
        alt = {"A.md": stand(1), "B.md": stand(2), "X.md": stand(9)}
        files = [datei("A.md", 1, 100, exists=False), datei("B.md", 1, 100), datei("C.md", 2, 100)]
        p = auswerten({"clock": "c:2", "files": files}, alt, False)
        self.assertEqual([(e.art, e.rel, e.alt) for e in p.ereignisse],
                         [("umbenennung", "C.md", "B.md"), ("umbenennung", "B.md", "A.md")])
        # laengere Kette D->A->B->C neben dem Zyklus X<->Y. Fix-Runde 4: mtime der Ziele wie im alten Stand,
        # sonst bekaemen die Ziele nach der Festlegung eine aenderung (Thema dieses Tests ist die Folge)
        alt = {"D.md": stand(4), "A.md": stand(1), "B.md": stand(2), "X.md": stand(8), "Y.md": stand(9)}
        files = [datei("D.md", 4, 100, exists=False), datei("A.md", 4, 100), datei("B.md", 1, 100),
                 datei("C.md", 2, 100), datei("X.md", 9, 1), datei("Y.md", 8, 1)]
        p = auswerten({"clock": "c:2", "files": files}, alt, False)
        self.assertEqual([(e.art, e.rel, e.alt) for e in p.ereignisse],
                         [("umbenennung", "C.md", "B.md"), ("umbenennung", "B.md", "A.md"),
                          ("umbenennung", "A.md", "D.md"), ("aenderung", "X.md", None),
                          ("aenderung", "Y.md", None)])

    def test_frische_instanz_leer_bei_bestand(self):
        # Festlegung Lead (Fix-Runde 2, B): vollstaendige Antwort ohne jede .md-Datei bei nicht leerem
        # Bestand ist ein Fehler, gezaehlt vor dem Graph-Filter; gilt auch beim Erststart
        leer = ([], [datei("Bild.png", 3, 1)], [datei("Weg.md", 3, 1, exists=False)])
        for erststart in (False, True):
            for files in leer:
                with self.subTest(erststart=erststart, files=files), self.assertRaises(WatchmanFehler):
                    auswerten({"clock": "c:2", "is_fresh_instance": True, "files": files},
                              {"A.md": stand(7)}, erststart)
            p = auswerten({"clock": "c:2", "is_fresh_instance": True, "files": []}, {}, erststart)
            self.assertEqual((p.bestand, p.ereignisse), ({}, []))

    def test_leerpruefung_zaehlt_nur_gueltige_pfade(self):
        # Fix-Runde 3, H: Pfade ausserhalb des Vaults zaehlen nicht als vorhandene .md
        for files in ([datei("../X.md", 3, 1)], [datei("/abs/X.md", 3, 1)], [datei("a/../../X.md", 3, 1)]):
            for erststart in (False, True):
                with self.subTest(files=files[0]["name"], erststart=erststart), self.assertRaises(WatchmanFehler):
                    auswerten({"clock": "c:2", "is_fresh_instance": True, "files": files},
                              {"A.md": stand(7)}, erststart)

    def test_leerpruefung_vor_graph_filter(self):
        # Fix-Runde 2, D: letzte Graph-Notiz nach SDD-Ledger verschoben, Start bleibt moeglich
        files = [datei("SDD-Ledger/A.md", 7, 100)]
        p = auswerten({"clock": "c:2", "is_fresh_instance": True, "files": files}, {"A.md": stand(7)}, False)
        self.assertEqual(arten(p), [("loeschung", "A.md", None)])
        p = auswerten({"clock": "c:2", "is_fresh_instance": True, "files": files}, {"A.md": stand(7)}, True)
        self.assertEqual((p.bestand, p.ereignisse), ({}, []))

    def test_ungueltige_antwort(self):
        for a in ([], {"files": []}, {"clock": 5, "files": []}, {"clock": "c:1"},
                  {"clock": "c:1", "files": {}}, {"clock": "c:1", "files": ["A.md"]}):
            with self.subTest(a=a), self.assertRaises(WatchmanFehler):
                auswerten(a, {}, False)


class FrischeInstanz(Basis):
    """Nach Neustart kann dev wechseln. Nur eindeutige Tripel erlauben eine Umbenennung."""

    def alt(self, n=5):
        return {"N%d.md" % i: stand(100 + i, mtime_ns=1000 + i, dev=1, size=10 + i) for i in range(n)}

    def antwort(self, alt, fresh=True, **aend):
        files = []
        for p, s in alt.items():
            f = datei(p, s["ino"], s["mtime_ns"], dev=s["dev"], size=s["size"])
            f.update(aend.get(p, {}))
            files.append(f)
        return {"clock": "c:9", "is_fresh_instance": fresh, "files": files}

    def test_anderes_dev_kein_ereignis(self):
        alt = self.alt()
        a = {p: dict(s) for p, s in alt.items()}
        p = auswerten(self.antwort(alt, **{r: {"dev": 77} for r in alt}), a, False)
        self.assertEqual(p.ereignisse, [])
        self.assertEqual({s["dev"] for s in p.bestand.values()}, {77})
        self.assertEqual(p.frisch["dev"], 5)
        self.assertEqual(p.frisch["verglichen"], 5)

    def test_anderes_ino_kein_ereignis(self):
        alt = self.alt()
        p = auswerten(self.antwort(alt, **{r: {"ino": 900 + i} for i, r in enumerate(alt)}), alt, False)
        self.assertEqual(p.ereignisse, [])
        self.assertEqual(p.frisch["ino"], 5)
        self.assertEqual(p.frisch["dev"], 0)
        self.assertEqual({r: s["ino"] for r, s in p.bestand.items()}, {r: 900 + i for i, r in enumerate(alt)})

    def test_geaenderte_mtime_oder_size_bleibt_aenderung(self):
        alt = self.alt()
        p = auswerten(self.antwort(alt, **{"N1.md": {"mtime_ns": 5, "dev": 9}, "N2.md": {"size": 99, "dev": 9},
                                          "N3.md": {"dev": 9}}), alt, False)
        self.assertEqual(arten(p), [("aenderung", "N1.md", None), ("aenderung", "N2.md", None)])

    def test_normalbetrieb_anderes_dev_bleibt_aenderung(self):
        alt = self.alt(2)
        p = auswerten(self.antwort(alt, fresh=False, **{"N0.md": {"dev": 77}}), alt, False)
        self.assertEqual(arten(p), [("aenderung", "N0.md", None)])
        self.assertIsNone(p.frisch)

    def test_erststart_und_leerer_bestand_ohne_diagnose(self):
        alt = self.alt(2)
        self.assertIsNone(auswerten(self.antwort(alt), {}, False).frisch)
        self.assertIsNone(auswerten(self.antwort(alt), alt, True).frisch)

    def test_leere_antwort_bei_bestand_bleibt_fehler(self):
        with self.assertRaises(WatchmanFehler):
            auswerten({"clock": "c:2", "is_fresh_instance": True, "files": []}, self.alt(), False)

    def test_dev_wechsel_umbenennung_und_neuanlage(self):
        alt = self.alt()
        a = self.antwort(alt, **{r: {"dev": 77} for r in alt})
        for f in a["files"]:
            if f["name"] == "N4.md":
                f["name"] = "Neu.md"
        a["files"].append(datei("C.md", 999, 1004, dev=77, size=14))
        p = auswerten(a, alt, False)
        self.assertEqual(folge(p), [("umbenennung", "Neu.md", "N4.md"), ("aenderung", "C.md", None)])
        self.assertEqual(p.offen, {})

    def test_tripeldublette_oder_abweichung_keine_umbenennung(self):
        for neu in ({"B.md": stand(7), "C.md": stand(7, dev=2)},
                    {"B.md": stand(7, mtime_ns=101)}, {"B.md": stand(7, size=11)}):
            with self.subTest(neu=neu):
                p = auswerten(self.antwort(neu), {"A.md": stand(7)}, False)
                self.assertEqual(folge(p), [("loeschung", "A.md", None)] +
                                 [("aenderung", r, None) for r in neu])
                self.assertEqual(p.offen, {})

    def test_gleiche_ino_auf_verschiedenem_dev_keine_umbenennung(self):
        alt = {"A.md": stand(7, dev=1), "B.md": stand(7, dev=2), "X.md": stand(8, dev=1), "Y.md": stand(9, dev=1)}
        files = [datei("X.md", 8, 100, dev=5), datei("Y.md", 9, 100, dev=5), datei("C.md", 7, 100, dev=1)]
        p = auswerten({"clock": "c:9", "is_fresh_instance": True, "files": files}, alt, False)
        self.assertEqual(arten(p), [("aenderung", "C.md", None), ("loeschung", "A.md", None),
                                    ("loeschung", "B.md", None)])

    def test_alte_identitaeten_nicht_vor_zuordnung_ueberschrieben(self):
        """Gegentest Codex: A.md und B.md beide ino 7, C.md neu mit ino 7; kein B->C."""
        alt = {"A.md": stand(7), "B.md": stand(7), "X.md": stand(8), "Y.md": stand(9)}
        files = [datei("A.md", 7, 100), datei("X.md", 8, 100, dev=5), datei("Y.md", 9, 100, dev=5),
                 datei("C.md", 7, 100, dev=5)]
        p = auswerten({"clock": "c:9", "is_fresh_instance": True, "files": files}, alt, False)
        self.assertEqual([e.art for e in p.ereignisse if e.art == "umbenennung"], [])
        self.assertEqual(arten(p), [("aenderung", "C.md", None), ("loeschung", "B.md", None)])

    def test_c2_gleiche_ino_pfadweise_ereignisse(self):
        """Codex C2: A und B alt ino 7; A jetzt ino 8, C ino 7, mtime/size gleich: keine Umbenennung."""
        alt = {"A.md": stand(7), "B.md": stand(7)}
        files = [datei("A.md", 8, 100), datei("C.md", 7, 100)]
        p = auswerten({"clock": "c:9", "is_fresh_instance": True, "files": files}, alt, False)
        self.assertEqual(arten(p), [("aenderung", "C.md", None), ("loeschung", "B.md", None)])
        self.assertEqual(p.offen, {})

    def test_n1_keine_vormerkung_aus_frischer_instanz(self):
        """Codex N1: A.md alt (1,7), C.md neu (2,7), frisch; danach B.md (1,7): kein A->B."""
        e = Ersatz([{"version": "t"}, self.watch(),
                    {"clock": "c:2", "is_fresh_instance": True, "files": [datei("C.md", 7, 100, dev=2)]}],
                   [{"subscribe": NAME, "clock": "c:2"}, abo("c:3", [datei("B.md", 7, 100, dev=1)])])
        w = Watchman(self.vault, transport=e)
        self.addCleanup(w.schliessen)
        start = w.start("c:1", {"A.md": stand(7, dev=1)})
        self.assertEqual(arten(start), [("umbenennung", "C.md", "A.md")])
        p = w.lesen(1)
        self.assertEqual(arten(p), [("aenderung", "B.md", None)])

    def test_n1_leerer_bestand_keine_umbenennung_aus_vormerkung(self):
        """Codex Re-Review 2, N1: frische Antwort, leerer Bestand, gefuellte Vormerkung: kein A->B."""
        a = {"clock": "c:9", "is_fresh_instance": True, "files": [datei("B.md", 7, 100, dev=1)]}
        p = auswerten(a, {}, False, {"A.md": stand(7, dev=1)})
        self.assertEqual(arten(p), [("aenderung", "B.md", None)])
        self.assertEqual(p.offen, {})
        self.assertIsNone(p.frisch)

    def test_n1_leerer_bestand_subscription_ohne_umbenennung(self):
        """N1 ueber den Subscription-Pfad: Vormerkung aus frueherem Paket, frisches Paket bei leerem Bestand."""
        e = Ersatz([{"version": "t"}, self.watch(), {"clock": "c:2", "is_fresh_instance": False, "files": []}],
                   [{"subscribe": NAME, "clock": "c:2"},
                    abo("c:3", [datei("B.md", 7, 100, dev=1)], fresh=True)])
        w = Watchman(self.vault, transport=e)
        self.addCleanup(w.schliessen)
        w.start("c:1", {})
        w._offen = {"A.md": stand(7, dev=1)}
        p = w.lesen(1)
        self.assertEqual(arten(p), [("aenderung", "B.md", None)])
        self.assertIsNone(p.frisch)

    def test_leerer_bestand_frische_folgeabfrage_ignoriert_vormerkung(self):
        w, e, start = self.gestartet(bestand={"A.md": stand(7)},
                                     start_files=[datei("A.md", 7, 100, exists=False)],
                                     pdus=[abo("c:3", [])],
                                     antworten=[{"clock": "c:4", "is_fresh_instance": True,
                                                 "files": [datei("B.md", 7, 100)]}])
        self.assertEqual(start.bestand, {})
        self.assertEqual(w._offen, {"A.md": stand(7)})
        p = w.lesen(1)
        self.assertEqual(e.befehle[-1][2]["since"], "c:3")
        self.assertEqual(folge(p), [("aenderung", "B.md", None)])
        self.assertIsNone(p.frisch)
        self.assertEqual(w._offen, {})

    def test_normalbetrieb_umbenennung_unveraendert(self):
        alt = {"A.md": stand(7)}
        p = auswerten({"clock": "c:2", "is_fresh_instance": False, "files": [
            datei("A.md", 7, 100, exists=False), datei("B.md", 7, 100)]}, alt, False)
        self.assertEqual(arten(p), [("umbenennung", "B.md", "A.md")])

    def test_leere_frische_folgeabfrage_nach_letzter_loeschung(self):
        alt = {"A.md": stand(7)}
        w, e, _ = self.gestartet(bestand=alt, pdus=[abo("c:3", [datei("A.md", 7, 100, exists=False)])],
                                 antworten=[{"clock": "c:4", "is_fresh_instance": True, "files": []}])
        with self.assertRaisesRegex(WatchmanFehler, "ohne .md-Datei"):
            w.lesen(1)
        self.assertEqual(e.befehle[-1][2]["since"], "c:3")
        self.assertEqual((w._bestand, w._uhr, w._grenze), (alt, "c:2", None))

    def test_folgeabfrage_frische_instanz(self):
        alt = self.alt(3)
        start = [datei(r, s["ino"], s["mtime_ns"], dev=1, size=s["size"]) for r, s in alt.items()]
        rest = [datei(r, s["ino"], s["mtime_ns"], dev=5, size=s["size"]) for r, s in alt.items() if r != "N0.md"]
        pdu = abo("c:3", [datei("N0.md", 100, 1000, exists=False, size=10)])
        folge = {"clock": "c:4", "is_fresh_instance": True, "files": rest}
        w, e, _ = self.gestartet(bestand=alt, pdus=[pdu], antworten=[folge], start_files=start)
        p = w.lesen(1)
        self.assertEqual(arten(p), [("loeschung", "N0.md", None)])
        self.assertEqual(p.frisch["dev"], 2)
        self.assertEqual(p.frisch["verglichen"], 2)

    def test_start_ueber_ersatz_und_subscription(self):
        alt = self.alt()
        files = [datei(r, s["ino"], s["mtime_ns"], dev=77, size=s["size"]) for r, s in alt.items()]
        e = Ersatz([{"version": "t"}, self.watch(), {"clock": "c:2", "is_fresh_instance": True, "files": files}],
                   [{"subscribe": NAME, "clock": "c:2"}])
        w = Watchman(self.vault, transport=e)
        self.addCleanup(w.schliessen)
        p = w.start("c:1", alt)
        self.assertEqual(p.ereignisse, [])
        self.assertEqual(p.frisch["dev"], 5)

    def test_subscription_frische_instanz(self):
        alt = self.alt(3)
        files = [datei(r, s["ino"], s["mtime_ns"], dev=5, size=s["size"]) for r, s in alt.items()]
        w, e, _ = self.gestartet(bestand=alt, pdus=[abo("c:3", files, fresh=True)], start_files=[
            datei(r, s["ino"], s["mtime_ns"], dev=1, size=s["size"]) for r, s in alt.items()])
        p = w.lesen(1)
        self.assertEqual(p.ereignisse, [])
        self.assertEqual(p.frisch["dev"], 3)


class Netto(unittest.TestCase):
    """Fix-Runde 4, Festlegung Lead: ein Paket beschreibt den Nettounterschied zwischen altem Bestand
    und Endbestand, nicht die Geschichte dazwischen."""

    def test_mehrdeutige_paare_vor_zyklenpruefung(self):
        # Befund Runde 3: B<-A, C<-A und A<-B. Die Paare von A sind mehrdeutig (harter Link B, C), A<-B
        # liegt mit A->B auf einem Zyklus: keine Uebertragung, jeder Pfad bekommt eine aenderung
        files = [datei("A.md", 2, 100), datei("B.md", 1, 100), datei("C.md", 1, 100)]
        faelle = {"alter Bestand": ({"A.md": stand(1), "B.md": stand(2)}, None),
                  "vorgemerkte Loeschung": ({"A.md": stand(1)}, {"B.md": stand(2)})}
        for name, (alt, vor) in faelle.items():
            with self.subTest(name):
                p = auswerten({"clock": "c:2", "files": files}, alt, False, vorgemerkt=vor)
                self.assertEqual(folge(p), [("aenderung", "A.md", None), ("aenderung", "B.md", None),
                                            ("aenderung", "C.md", None)])

    def test_aenderung_am_umbenennungsziel(self):
        # Befund Runde 3: das Ziel bekommt eine aenderung, wenn mtime_ns oder size von der alten Identitaet
        # abweichen, sonst nicht
        for feld, wert, erwartet in (("mtime_ns", 200, True), ("size", 11, True), ("mtime_ns", 100, False)):
            with self.subTest(feld=feld, wert=wert):
                ziel = datei("B.md", 1, 100)
                ziel[feld] = wert
                p = auswerten({"clock": "c:2", "files": [datei("A.md", 1, 100, exists=False), ziel]},
                              {"A.md": stand(1), "X.md": stand(5)}, False)
                self.assertEqual(folge(p), [("umbenennung", "B.md", "A.md")]
                                 + ([("aenderung", "B.md", None)] if erwartet else []))

    def test_eigenschaft_nettovergleich(self):
        """Kernbeweis: zufaellige, deterministisch geseedete Bestaende. Die Ereignisliste in Listenfolge auf
        das Modell und auf den echten Zustand angewendet ergibt den Endbestand."""
        rnd = random.Random(SEED)
        zahl = collections.Counter()
        for i in range(FAELLE):
            alt, vor, end = zufallsfall(rnd)
            ohne_arbeit = {p for p in alt if rnd.random() < 0.25}
            erledigt = {p for p in alt if rnd.random() < 0.3}
            ereignisse = None
            try:
                p = auswerten({"clock": "c:2", "files": delta(alt, end)}, alt, False, vorgemerkt=dict(vor))
                ereignisse = p.ereignisse
                self.assertEqual(p.bestand, end)
                paare, zyklisch, mehrdeutig, arbeit = modell_pruefen(self, alt, vor, end, ereignisse, ohne_arbeit)
                self.zustand_pruefen(alt, ereignisse, arbeit, ohne_arbeit, erledigt)
            except (AssertionError, WatchmanFehler) as fehler:
                raise AssertionError("Fall %d (Seed %d)\nalt=%r\nvor=%r\nend=%r\nereignisse=%r\n%s" % (
                    i, SEED, alt, vor, end, ereignisse, fehler)) from None
            ziele = {q for _, q in paare}
            zahl["umbenennung"] += bool(paare)
            zahl["kette"] += any(a in ziele for a, _ in paare)
            zahl["zyklus"] += bool(zyklisch)
            zahl["mehrdeutig"] += bool(mehrdeutig - zyklisch)
            zahl["aus vormerkung"] += any(a in vor for a, _ in paare)
            zahl["loeschung"] += any(e.art == "loeschung" for e in ereignisse)
            zahl["zielaenderung"] += any(e.art == "aenderung" and e.rel in ziele for e in ereignisse)
        # der Generator muss jede Fallart wirklich erzeugen, sonst sichert der Test nichts
        for art in ("umbenennung", "kette", "zyklus", "mehrdeutig", "aus vormerkung", "loeschung",
                    "zielaenderung"):
            self.assertGreaterEqual(zahl[art], 50, "%s: %s" % (art, dict(zahl)))

    def zustand_pruefen(self, alt, ereignisse, arbeit, ohne_arbeit, erledigt):
        """Gegenprobe des Modells am echten Zustand aus waechter_zustand.py."""
        z = Zustand(10)
        for p in sorted(alt):
            if p not in ohne_arbeit:
                z.aenderung(p, "h-" + p, 0.0)
                if p in erledigt:
                    z.erledigt(p)
        d0 = z._daten()
        nummer0, grenze = dict(d0["aenderungsnummern"]), d0["naechste_nummer"]
        for e in ereignisse:
            if e.art == "aenderung":
                z.aenderung(e.rel, "n-" + e.rel, 1.0)
            elif e.art == "loeschung":
                z.loeschen(e.rel)
            else:
                z.umbenennen(e.alt, e.rel, 1.0)
        d = z._daten()
        self.assertEqual(set(d["aenderungsnummern"]), set(arbeit))
        for q, (art, von) in arbeit.items():
            if art == "alt":
                self.assertEqual(d["aenderungsnummern"][q], nummer0[von])
                self.assertEqual(q in d["nachbarauftraege"], von in erledigt)
            else:
                self.assertGreaterEqual(d["aenderungsnummern"][q], grenze)
                self.assertNotIn(q, d["nachbarauftraege"])


class Verbindung(Basis):
    def test_md_ordner_bei_erststart_neustart_und_uhr_ersatz(self):
        alt = {"A.md": stand(7)}
        files = [{"name": "00 Kontext/Claude.MD", "type": "d", "exists": True},
                 datei("A.md", 7, 100, dev=2)]
        for uhr in (None, "c:1", "c:kaputt"):
            with self.subTest(uhr=uhr):
                ersatz = uhr == "c:kaputt"
                antworten = [{"error": "invalid clockspec"}] if ersatz else []
                antworten.append({"clock": "c:9", "is_fresh_instance": not ersatz, "files": files})
                e = Ersatz([{}, self.watch(), *antworten], [{"subscribe": NAME}])
                w = Watchman(self.vault, transport=e)
                self.addCleanup(w.schliessen)
                p = w.start(uhr, alt if uhr else {})
                self.assertEqual(p.ereignisse, [])
                self.assertEqual(p.bestand, {"A.md": stand(7, dev=2)})
                if uhr:
                    self.assertEqual(p.frisch["dev"], 1)
                if ersatz:
                    self.assertEqual(e.befehle[2][2]["since"], uhr)
                    self.assertNotIn("since", e.befehle[3][2])

    def test_mangelhafter_eintrag_belaesst_uhr_und_bestand(self):
        alt = {"A.md": stand(7)}
        for feld, wert in (("type", None), ("exists", 0), ("name", 5), ("ino", True),
                           ("mtime_ns", "100"), ("dev", None), ("size", 1.5)):
            for fehlt in (False, True):
                with self.subTest(feld=feld, fehlt=fehlt):
                    f = datei("A.md", 7, 100)
                    if fehlt:
                        del f[feld]
                    else:
                        f[feld] = wert
                    w, e, _ = self.gestartet(bestand=alt, pdus=[abo("c:3", [datei("B.md", 8, 1), f])])
                    w._offen = {"X.md": stand(9)}
                    with self.assertRaises(WatchmanFehler):
                        w.lesen(1)
                    self.assertEqual((w._bestand, w._uhr, w._offen), (alt, "c:2", {"X.md": stand(9)}))
                    self.assertEqual(len(e.befehle), 3)

    def pruefe_uhr_ersatz(self, erste):
        alt = {"A.md": stand(7), "Bleibt.md": stand(8), "Weg.md": stand(9)}
        voll = {"clock": "c:9", "is_fresh_instance": False,
                "files": [datei("B.md", 7, 100, dev=2), datei("Bleibt.md", 8, 100, dev=2),
                          datei("C.md", 10, 200)]}
        e = Ersatz([{}, self.watch(), erste, voll], [{"subscribe": NAME}])
        w = Watchman(self.vault, transport=e)
        self.addCleanup(w.schliessen)
        p = w.start("c:1", alt)
        self.assertEqual(folge(p), [("umbenennung", "B.md", "A.md"), ("loeschung", "Weg.md", None),
                                   ("aenderung", "C.md", None)])
        self.assertEqual(p.frisch["dev"], 1)
        self.assertEqual(w._offen, {})
        self.assertEqual(e.befehle[2][2]["since"], "c:1")
        self.assertEqual(e.befehle[3], ["query", self.wurzel,
                                       {k: v for k, v in e.befehle[2][2].items() if k != "since"}])
        self.assertEqual((p.uhr, e.abos[0][3]["since"]), ("c:9", "c:9"))

    def test_abgelehnte_fortsetzungsuhr(self):
        for fehler in ("failed to parse query: invalid clockspec", "invalid since value", "clock rejected"):
            with self.subTest(fehler=fehler):
                self.pruefe_uhr_ersatz({"error": fehler})

    def test_ungueltige_antwortuhr(self):
        for felder in ({}, {"clock": ""}, {"clock": 7}, {"clock": "kaputt"}, {"clock": "c:1:x:3:4"},
                       {"clock": "c:1:2:3"}):
            with self.subTest(felder=felder):
                self.pruefe_uhr_ersatz(dict(felder, files=[]))

    def test_uhr_ersatz_einmal_mit_leerpruefung(self):
        for zweite in ({"clock": "c:9", "files": []}, {"clock": None, "files": [datei("C.md", 7, 1)]}):
            with self.subTest(zweite=zweite):
                e = Ersatz([{}, self.watch(), {"error": "invalid clock"}, zweite])
                with self.assertRaises(WatchmanFehler):
                    Watchman(self.vault, transport=e).start("c:1", {"A.md": stand(7)})
                self.assertEqual(len(e.befehle), 4)
                self.assertEqual(e.abos, [])

    def test_anderer_protokollfehler_ohne_uhr_ersatz(self):
        for erste in ({"error": "invalid field: clock"}, {"error": "permission denied"}, {"clock": "c:3"},
                      {"files": {}}, {"clock": None, "files": [dict(datei("C.md", 7, 1), type=None)]}):
            with self.subTest(erste=erste):
                e = Ersatz([{}, self.watch(), erste])
                with self.assertRaises(WatchmanFehler):
                    Watchman(self.vault, transport=e).start("c:1", {})
                self.assertEqual(len(e.befehle), 3)

    def test_since_nimmt_gespeicherte_uhr(self):
        w, e, p = self.gestartet(uhr="c:gespeichert", bestand={"A.md": stand(7)},
                                 start_files=[datei("A.md", 7, 200)])
        self.assertEqual([b[0] for b in e.befehle], ["version", "watch-project", "query"])
        self.assertEqual(e.befehle[1], ["watch-project", os.path.abspath(self.vault)])
        query = e.befehle[2]
        self.assertEqual(query[1], self.wurzel)
        self.assertEqual(query[2]["since"], "c:gespeichert")
        self.assertEqual(query[2]["relative_root"], "Vault")
        self.assertEqual(query[2]["fields"],
                         ["name", "exists", "new", "type", "dev", "ino", "mtime_ns", "size"])
        # Subscription schliesst an die Uhr der Abfrage an, mit derselben Feld- und Pfadauswahl
        sub = e.abos[0]
        self.assertEqual(sub[:3], ["subscribe", self.wurzel, NAME])
        self.assertEqual(sub[3]["since"], "c:2")
        self.assertEqual({k: v for k, v in sub[3].items() if k != "since"},
                         {k: v for k, v in query[2].items() if k != "since"})
        self.assertEqual(p.uhr, "c:2")
        self.assertEqual(arten(p), [("aenderung", "A.md", None)])

    def test_erststart_ohne_since(self):
        w, e, p = self.gestartet(uhr=None, bestand={"Alt.md": stand(3)},
                                 start_files=[datei("A.md", 7, 100)])
        self.assertNotIn("since", e.befehle[2][2])
        self.assertEqual(p.ereignisse, [])
        self.assertEqual(sorted(p.bestand), ["A.md"])

    def test_vault_als_wurzel_ohne_relative_root(self):
        e = Ersatz([{"version": "t"}, {"watch": os.path.realpath(self.vault)},
                    {"clock": "c:2", "files": []}], [{"subscribe": NAME}])
        w = Watchman(self.vault, transport=e)
        self.addCleanup(w.schliessen)
        w.start("c:1", {})
        self.assertNotIn("relative_root", e.befehle[2][2])
        self.assertNotIn("relative_root", e.abos[0][3])

    def test_fremde_wurzel_abgelehnt(self):
        e = Ersatz([{"version": "t"}, {"watch": self.wurzel, "relative_path": "Anderer"}])
        with self.assertRaises(WatchmanFehler):
            Watchman(self.vault, transport=e).start("c:1", {})

    def test_lesen_fortlaufend(self):
        w, e, _ = self.gestartet(bestand={"A.md": stand(7)},
                                 pdus=[{"log": "x", "unilateral": True},
                                       abo("c:3", [datei("A.md", 7, 200)]),
                                       abo("c:4", [datei("A.md", 7, 200)])])
        p = w.lesen(1.0)
        self.assertEqual((p.uhr, arten(p)), ("c:3", [("aenderung", "A.md", None)]))
        p = w.lesen(1.0)
        self.assertEqual((p.uhr, p.ereignisse), ("c:4", []))
        self.assertIsNone(w.lesen(0.05))

    def test_getrennte_rename_pakete(self):
        w, e, _ = self.gestartet(
            bestand={"Alt.md": stand(17), "B.md": stand(8)},
            pdus=[abo("c:3", [datei("Alt.md", 17, 100, exists=False)]),
                  abo("c:5", [datei("Neu.md", 17, 100, new=True)])],
            antworten=[{"clock": "c:4", "is_fresh_instance": False,
                        "files": [datei("Neu.md", 17, 100, new=True)]}])
        p = w.lesen(1.0)
        # Zuordnung aus der synchronisierten Abfrage. Fix-Runde 4 (Nettovergleich): Alt.md ist
        # Umbenennungsquelle, also keine loeschung im selben Paket
        self.assertEqual([(x.art, x.rel, x.alt) for x in p.ereignisse],
                         [("umbenennung", "Neu.md", "Alt.md")])
        self.assertEqual(e.befehle[-1][0], "query")
        self.assertEqual(e.befehle[-1][2]["since"], "c:3")
        self.assertEqual(p.uhr, "c:4")
        self.assertEqual(sorted(p.bestand), ["B.md", "Neu.md"])
        # die Subscription liefert dieselbe Neuanlage nach: unveraenderter Stand, kein Ereignis
        p = w.lesen(1.0)
        self.assertEqual(p.ereignisse, [])

    def test_vormerkung_nur_bis_zur_synchronisierten_abfrage(self):
        w, e, _ = self.gestartet(
            bestand={"Alt.md": stand(17)},
            pdus=[abo("c:3", [datei("Alt.md", 17, 100, exists=False)]),
                  abo("c:5", [datei("Neu.md", 17, 100, new=True)])],
            antworten=[{"clock": "c:4", "files": []}])
        self.assertEqual(arten(w.lesen(1.0)), [("loeschung", "Alt.md", None)])
        self.assertEqual(arten(w.lesen(1.0)), [("aenderung", "Neu.md", None)])

    def test_wiederkehr_am_selben_pfad_ist_aenderung(self):
        w, e, _ = self.gestartet(
            bestand={"A.md": stand(17)},
            pdus=[abo("c:3", [datei("A.md", 17, 100, exists=False)])],
            antworten=[{"clock": "c:4", "files": [datei("A.md", 17, 300)]}])
        # Fix-Runde 4 (Nettovergleich): A.md steht im alten und im Endbestand, nur die mtime ist neu
        self.assertEqual([(x.art, x.rel, x.alt) for x in w.lesen(1.0).ereignisse],
                         [("aenderung", "A.md", None)])

    def test_frische_instanz_im_betrieb(self):
        w, e, _ = self.gestartet(bestand={"A.md": stand(7), "B.md": stand(8)},
                                 pdus=[abo("c:3", [datei("A.md", 7, 100), datei("B.md", 8, 300)], fresh=True)])
        self.assertEqual(arten(w.lesen(1.0)), [("aenderung", "B.md", None)])

    def test_fehler_im_strom(self):
        for pdu in ({"error": "kaputt"}, {"subscription": NAME, "canceled": True, "clock": "c:3"},
                    abo(5, []), WatchmanFehler("EOF")):
            with self.subTest(pdu=pdu):
                w, e, _ = self.gestartet(pdus=[pdu])
                with self.assertRaises(WatchmanFehler):
                    w.lesen(1.0)

    def test_start_fehler(self):
        faelle = {
            "Version": [{"error": "client required capabilities not supported"}],
            "watch-project": [{"version": "t"}, {"error": "unable to resolve root"}],
            "watch ohne Wurzel": [{"version": "t"}, {"version": "t"}],
            "query": [{"version": "t"}, None, {"error": "kaputt"}],
        }
        for name, antworten in faelle.items():
            with self.subTest(name):
                antworten = [self.watch() if a is None else a for a in antworten]
                with self.assertRaises(WatchmanFehler):
                    Watchman(self.vault, transport=Ersatz(antworten, [{"subscribe": NAME}])).start("c:1", {})

    def test_fehlende_bestaetigung(self):
        for pdus in ([], [{"subscribe": NAME, "error": "nein"}]):
            with self.subTest(pdus=pdus):
                e = Ersatz([{"version": "t"}, self.watch(), {"clock": "c:2", "files": []}], pdus)
                w = Watchman(self.vault, transport=e)
                w.bestaetigung_frist = 0.1
                with self.assertRaises(WatchmanFehler):
                    w.start("c:1", {})
                self.assertTrue(e.geschlossen)

    def test_schliessen_mehrfach(self):
        w, e, _ = self.gestartet()
        w.schliessen()
        w.schliessen()
        self.assertTrue(e.geschlossen)


    def test_startloeschung_bis_zur_naechsten_abfrage(self):
        # Fix-Runde 1, Befund 2: Loeschung aus der Startabfrage, Neuanlage erst in der Subscription
        w, e, p = self.gestartet(bestand={"Alt.md": stand(17)},
                                 start_files=[datei("Alt.md", 17, 100, exists=False)],
                                 pdus=[abo("c:3", [datei("Neu.md", 17, 100, new=True)])])
        self.assertEqual(arten(p), [("loeschung", "Alt.md", None)])
        self.assertEqual(arten(w.lesen(1.0)), [("umbenennung", "Neu.md", "Alt.md")])

    def test_loeschung_aus_folgeabfrage_bleibt_vorgemerkt(self):
        w, e, _ = self.gestartet(
            bestand={"X.md": stand(5), "Y.md": stand(6)},
            pdus=[abo("c:3", [datei("X.md", 5, 100, exists=False)]),
                  abo("c:5", [datei("Z.md", 6, 100, new=True)])],
            antworten=[{"clock": "c:4", "files": [datei("Y.md", 6, 100, exists=False)]}])
        self.assertEqual(arten(w.lesen(1.0)), [("loeschung", "X.md", None), ("loeschung", "Y.md", None)])
        self.assertEqual(arten(w.lesen(1.0)), [("umbenennung", "Z.md", "Y.md")])

    def test_start_ohne_uhr_mit_bestand_und_leerer_liste(self):
        # Fix-Runde 2, B: start(None, nicht leerer Bestand) mit leerer Liste
        e = Ersatz([{"version": "t"}, self.watch(), {"clock": "c:2", "is_fresh_instance": True, "files": []}],
                   [{"subscribe": NAME}])
        with self.assertRaises(WatchmanFehler):
            Watchman(self.vault, transport=e).start(None, {"A.md": stand(7)})

    def test_vormerkung_bleibt_bei_neubelegung(self):
        # Fix-Runde 2, A: Alt.md geloescht (Start), neue Alt.md (23), Folgeabfrage meldet Neu.md (17)
        w, e, p = self.gestartet(bestand={"Alt.md": stand(17)},
                                 start_files=[datei("Alt.md", 17, 100, exists=False)],
                                 pdus=[abo("c:3", [datei("Alt.md", 23, 200, new=True)])],
                                 antworten=[{"clock": "c:4", "files": [datei("Neu.md", 17, 100, new=True)]}])
        self.assertEqual(arten(p), [("loeschung", "Alt.md", None)])
        p = w.lesen(1.0)
        # Fix-Runde 3, G: hoechstens eine aenderung je Pfad, hinter der Umbenennung mit diesem Quellpfad
        self.assertEqual([(x.art, x.rel, x.alt) for x in p.ereignisse],
                         [("umbenennung", "Neu.md", "Alt.md"), ("aenderung", "Alt.md", None)])
        self.assertEqual(sorted(p.bestand), ["Alt.md", "Neu.md"])

    def test_kette_ueber_teilantworten(self):
        # Fix-Runde 3, E/F Fall 1: B-Loeschung vorgemerkt, A->B in der Subscription, B->C in der Folgeabfrage
        w, e, p = self.gestartet(bestand={"A.md": stand(1), "B.md": stand(2)},
                                 start_files=[datei("B.md", 2, 100, exists=False)],
                                 pdus=[abo("c:3", [datei("A.md", 1, 100, exists=False), datei("B.md", 1, 100)])],
                                 antworten=[{"clock": "c:4", "files": [datei("C.md", 2, 100, new=True)]}])
        self.assertEqual(arten(p), [("loeschung", "B.md", None)])
        p = w.lesen(1.0)
        self.assertEqual([(x.art, x.rel, x.alt) for x in p.ereignisse],
                         [("umbenennung", "C.md", "B.md"), ("umbenennung", "B.md", "A.md")])

    def test_hoechstens_eine_aenderung_je_pfad(self):
        # Fix-Runde 3, G: Aenderung in Subscription und Folgeabfrage ergibt eine aenderung
        w, e, _ = self.gestartet(bestand={"A.md": stand(7), "X.md": stand(5)},
                                 pdus=[abo("c:3", [datei("A.md", 7, 200), datei("X.md", 5, 1, exists=False)])],
                                 antworten=[{"clock": "c:4", "files": [datei("A.md", 7, 300)]}])
        self.assertEqual([(x.art, x.rel, x.alt) for x in w.lesen(1.0).ereignisse],
                         [("loeschung", "X.md", None), ("aenderung", "A.md", None)])

    def test_aenderung_am_ziel_aus_folgeabfrage(self):
        # Befund Runde 3: A->B in der Subscription, B danach geaendert (Folgeabfrage). Die aenderung an B muss
        # kommen, damit Zustand.aenderung den alten Nachbarauftrag von A zuruecknimmt
        w, e, _ = self.gestartet(bestand={"A.md": stand(1), "X.md": stand(5)},
                                 pdus=[abo("c:3", [datei("A.md", 1, 100, exists=False), datei("B.md", 1, 100),
                                                   datei("X.md", 5, 100, exists=False)])],
                                 antworten=[{"clock": "c:4", "files": [datei("B.md", 1, 200)]}])
        p = w.lesen(1.0)
        self.assertEqual(folge(p), [("umbenennung", "B.md", "A.md"), ("loeschung", "X.md", None),
                                    ("aenderung", "B.md", None)])
        modell_pruefen(self, {"A.md": stand(1), "X.md": stand(5)}, {}, p.bestand, p.ereignisse)

    def test_zwei_verschiebungen_derselben_datei(self):
        # Befund Runde 3: A->B in der Subscription, B->C in der Folgeabfrage, dieselbe Datei. Netto A->C
        alt = {"A.md": stand(1), "X.md": stand(5)}
        w, e, _ = self.gestartet(bestand=alt,
                                 pdus=[abo("c:3", [datei("A.md", 1, 100, exists=False), datei("B.md", 1, 100),
                                                   datei("X.md", 5, 100, exists=False)])],
                                 antworten=[{"clock": "c:4", "files": [datei("B.md", 1, 100, exists=False),
                                                                       datei("C.md", 1, 100)]}])
        p = w.lesen(1.0)
        self.assertEqual(folge(p), [("umbenennung", "C.md", "A.md"), ("loeschung", "X.md", None)])
        modell_pruefen(self, alt, {}, p.bestand, p.ereignisse)

    def test_loeschung_vor_wiederbelegung_des_ziels(self):
        # Befund Runde 3: Subscription loescht B, Folgeabfrage meldet A->B. B steht im Endbestand, also keine
        # loeschung, die die gerade uebertragene Arbeit wieder entfernt
        alt = {"A.md": stand(1), "B.md": stand(2)}
        w, e, _ = self.gestartet(bestand=alt, pdus=[abo("c:3", [datei("B.md", 2, 100, exists=False)])],
                                 antworten=[{"clock": "c:4", "files": [datei("A.md", 1, 100, exists=False),
                                                                       datei("B.md", 1, 100)]}])
        p = w.lesen(1.0)
        self.assertEqual(folge(p), [("umbenennung", "B.md", "A.md")])
        modell_pruefen(self, alt, {}, p.bestand, p.ereignisse)

    def test_harter_link_mehrdeutig_ueber_pakete(self):
        # Fix-Runde 5, Befund 1: harte Links A(1), B(1). A faellt weg, spaeter verschwindet B und C(1)
        # erscheint. A und B waren beide moegliche Quellen: keine Uebertragung, auch ueber Pakete hinweg
        with self.subTest("Startabfrage"):
            w, e, p = self.gestartet(bestand={"A.md": stand(1), "B.md": stand(1)},
                                     start_files=[datei("A.md", 1, 100, exists=False)],
                                     pdus=[abo("c:3", [datei("B.md", 1, 100, exists=False), datei("C.md", 1, 100)])],
                                     antworten=[{"clock": "c:4", "files": []}])
            self.assertEqual(folge(p), [("loeschung", "A.md", None)])
            self.assertEqual(folge(w.lesen(1.0)), [("loeschung", "B.md", None), ("aenderung", "C.md", None)])
            self.assertEqual(e.antworten, [])
        with self.subTest("geteilte Subscription-Meldungen"):
            w, e, _ = self.gestartet(bestand={"A.md": stand(1), "B.md": stand(1)},
                                     pdus=[abo("c:3", [datei("A.md", 1, 100, exists=False)]),
                                           abo("c:5", [datei("B.md", 1, 100, exists=False), datei("C.md", 1, 100)])],
                                     antworten=[{"clock": "c:4", "files": []}, {"clock": "c:6", "files": []}])
            self.assertEqual(folge(w.lesen(1.0)), [("loeschung", "A.md", None)])
            self.assertEqual(folge(w.lesen(1.0)), [("loeschung", "B.md", None), ("aenderung", "C.md", None)])
            self.assertEqual(e.antworten, [])

    def test_vormerkung_mit_alter_identitaet(self):
        # Fix-Runde 5, Befund 2: A(1)->B und Loeschung X in der Subscription, B in der Folgeabfrage geloescht.
        # Vorgemerkt wird die alte Identitaet A(1), nie B mit der Zwischenidentitaet. C(1) danach: C<-A
        for name, bestand in (("B belegt", {"A.md": stand(1), "B.md": stand(2), "X.md": stand(9)}),
                              ("B frei", {"A.md": stand(1), "X.md": stand(9)})):
            with self.subTest(name):
                w, e, _ = self.gestartet(
                    bestand=bestand,
                    pdus=[abo("c:3", [datei("A.md", 1, 100, exists=False), datei("B.md", 1, 100),
                                      datei("X.md", 9, 100, exists=False)]),
                          abo("c:5", [datei("C.md", 1, 100, new=True)])],
                    antworten=[{"clock": "c:4", "files": [datei("B.md", 1, 100, exists=False)]}])
                self.assertEqual(folge(w.lesen(1.0)), [("loeschung", p, None) for p in sorted(bestand)])
                p = w.lesen(1.0)
                self.assertEqual(folge(p), [("umbenennung", "C.md", "A.md")])
                modell_pruefen(self, {}, {"A.md": stand(1)}, p.bestand, p.ereignisse)

    def test_tausch_ueber_teilantworten_mit_vormerkung(self):
        # Minor Runde 3 (ersetzt den frueheren _ordnen-Test): B-Loeschung aus der Startabfrage vorgemerkt,
        # A(1)->B und neue A(3) in der Subscription, B(2)->A und A(3)->C in der Folgeabfrage. Netto ein
        # Tausch A<->B: keine Uebertragung. Zweiter Fall mit mehrfachem Ziel (harter Link B, C)
        faelle = {"Tausch": [datei("A.md", 2, 100), datei("C.md", 3, 100)],
                  "mehrfaches Ziel": [datei("A.md", 2, 100), datei("C.md", 1, 100)]}
        for name, folgeabfrage in faelle.items():
            with self.subTest(name):
                w, e, p = self.gestartet(bestand={"A.md": stand(1), "B.md": stand(2)},
                                         start_files=[datei("B.md", 2, 100, exists=False)],
                                         pdus=[abo("c:3", [datei("A.md", 3, 100), datei("B.md", 1, 100)])],
                                         antworten=[{"clock": "c:4", "files": folgeabfrage}])
                self.assertEqual(folge(p), [("loeschung", "B.md", None)])
                p = w.lesen(1.0)
                self.assertEqual(e.befehle[-1][0], "query")
                self.assertEqual(folge(p), [("aenderung", "A.md", None), ("aenderung", "B.md", None),
                                            ("aenderung", "C.md", None)])
                modell_pruefen(self, {"A.md": stand(1)}, {"B.md": stand(2)}, p.bestand, p.ereignisse)

    def test_folgeabfrage_eilt_voraus(self):
        # Fix-Runde 1, Befund 3: die Abfrage kennt A.md schon bei Uhr 5, im Strom wartet noch Uhr 4
        w, e, _ = self.gestartet(
            bestand={"Alt.md": stand(17), "A.md": stand(7, mtime_ns=1)},
            pdus=[abo("c:3", [datei("Alt.md", 17, 100, exists=False)]),
                  abo("c:4", [datei("A.md", 7, 4)]),
                  abo("c:6", [datei("A.md", 7, 5)])],
            antworten=[{"clock": "c:5", "files": [datei("A.md", 7, 5)]}])
        p = w.lesen(1.0)
        self.assertEqual((p.uhr, arten(p)), ("c:5", [("aenderung", "A.md", None), ("loeschung", "Alt.md", None)]))
        p = w.lesen(1.0)
        self.assertEqual((p.uhr, p.ereignisse, p.bestand["A.md"]["mtime_ns"]), ("c:6", [], 5))


def erwartete_vormerkung(alt, vor, end, beobachtet=None):
    """Eigenes Modell der Vormerkung (Festlegung Lead, Fix-Runde 5): jede Nettoloeschung mit ihrer Identitaet
    aus dem alten Bestand. Kommt die Identitaet unter den alten Identitaeten (Bestand plus Vormerkung)
    mehrfach vor, ist die Vormerkung gesperrt: sie zaehlt fuer die Mehrdeutigkeit, ist aber nie Quelle.
    beobachtet: Identitaeten des Zwischenstands vor der Folgeabfrage; nur deren Verschwinden hat noch keine
    synchronisierte Abfrage gesehen (None: Startabfrage, alle)."""
    quellen = {p for p, _ in erwartete_umbenennungen(alt, vor, end)[0]}
    zahl = collections.Counter()
    for s in {**{p: s for p, s in vor.items() if p not in alt}, **alt}.values():
        zahl[_ident(s)] += 2 if s.get("mehrdeutig") else 1
    out = {}
    for p, s in sorted(alt.items()):
        if p in end or p in quellen or (beobachtet is not None and _ident(s) not in beobachtet):
            continue
        out[p] = {k: s[k] for k in ("dev", "ino", "mtime_ns", "size")}
        if zahl[_ident(s)] > 1:
            out[p]["mehrdeutig"] = True
    return out


def folgeabfrage_noetig(alt, vor, mitte):
    """Eigenes Modell: synchronisierte Abfrage, solange eine Vormerkung oder eine Loeschung des Zwischenstands
    nicht zugeordnet ist, auch wenn die Identitaet noch an einem anderen Pfad steht (harter Link)."""
    quellen = {p for p, _ in erwartete_umbenennungen(alt, vor, mitte)[0]}
    return (any(p not in quellen for p in vor if p not in alt)
            or any(p not in mitte and p not in quellen for p in alt))


class Eigenschaft(Basis):
    def test_eigenschaft_pakete_mit_vormerkung(self):
        """Fix-Runden 4 und 5: je Fall Startabfrage mit Loeschungen und drei aufeinanderfolgende Pakete aus
        zufaelligem Zwischenstand (Subscription) und Endstand (Folgeabfrage), harte Links inklusive. Ob die
        Folgeabfrage laeuft, welche Vormerkung entsteht und was uebertragen wird, leitet der Test aus seinem
        eigenen Modell ab; der Ersatztransport kennt nur die erwarteten Befehle. Jedes Paket ist der
        Nettounterschied und besteht die Modellpruefung."""
        rnd = random.Random(SEED + 1)
        zahl = collections.Counter()
        for i in range(FAELLE_WATCHMAN):
            alt, vor, _ = zufallsfall(rnd)
            start = {**alt, **{p: {k: s[k] for k in ("dev", "ino", "mtime_ns", "size")} for p, s in vor.items()}}
            start_files = [datei(v, s["ino"], s["mtime_ns"], exists=False) for v, s in sorted(vor.items())]
            verlauf = []
            try:
                w, e, p0 = self.gestartet(bestand=start, start_files=start_files)
                bestand, vorgemerkt = alt, erwartete_vormerkung(start, {}, alt)
                self.assertEqual(p0.bestand, bestand)
                uhr = 3
                for paket in range(3):
                    end = zufallsende(rnd, bestand, vorgemerkt)
                    if vorgemerkt and rnd.random() < 0.8:
                        # vorgemerkte Identitaet taucht an genau einer Stelle wieder auf (sonst zu selten)
                        s = vorgemerkt[rnd.choice(sorted(vorgemerkt))]
                        end = {q: t for q, t in end.items() if _ident(t) != _ident(s)}
                        end[rnd.choice(PFADE)] = {k: s[k] for k in ("dev", "ino", "mtime_ns", "size")}
                    mitte = {}
                    for q in PFADE:
                        wahl = rnd.choice((bestand.get(q), end.get(q), None, stand(rnd.randint(1, 9))))
                        if wahl is not None:
                            mitte[q] = dict(wahl)
                    noetig = folgeabfrage_noetig(bestand, vorgemerkt, mitte)
                    ziel = end if noetig else mitte
                    verlauf.append((paket, bestand, vorgemerkt, mitte, ziel))
                    e.pdus.append(abo("c:%d" % uhr, delta(bestand, mitte)))
                    if noetig:
                        e.antworten.append({"clock": "c:%d" % (uhr + 1), "files": delta(mitte, end)})
                    uhr += 2
                    p = w.lesen(1.0)
                    verlauf.append(folge(p))
                    self.assertEqual(e.antworten, [], "erwartete Folgeabfrage fehlt")
                    self.assertEqual(p.bestand, ziel)
                    netto = auswerten({"clock": "c:0", "files": delta(bestand, ziel)}, bestand, False,
                                      vorgemerkt=vorgemerkt)
                    self.assertEqual(folge(p), folge(netto))
                    paare = modell_pruefen(self, bestand, vorgemerkt, ziel, p.ereignisse)[0]
                    zahl["folgeabfrage"] += noetig
                    zahl["harter link"] += len({_ident(s) for s in bestand.values()}) < len(bestand)
                    zahl["uebertragung aus vormerkung"] += any(a in vorgemerkt for a, _ in paare)
                    zahl["aus vormerkung im folgepaket"] += paket > 0 and any(a in vorgemerkt for a, _ in paare)
                    zahl["gesperrte vormerkung"] += any(s.get("mehrdeutig") for s in vorgemerkt.values())
                    vorgemerkt = (erwartete_vormerkung(bestand, vorgemerkt, ziel, {_ident(s) for s in mitte.values()})
                                  if noetig else {})
                    bestand = ziel
                w.schliessen()
            except (AssertionError, WatchmanFehler) as fehler:
                raise AssertionError("Fall %d (Seed %d)\nalt=%r\nvor=%r\nverlauf=%r\n%s" % (
                    i, SEED + 1, alt, vor, verlauf, fehler)) from None
        for art in ("folgeabfrage", "harter link", "uebertragung aus vormerkung", "aus vormerkung im folgepaket",
                    "gesperrte vormerkung"):
            self.assertGreaterEqual(zahl[art], 30, "%s: %s" % (art, dict(zahl)))


class Probe(Basis):
    def probe_pdu(self, zusatz=(), sehen=None, uhr="c:9"):
        """PDU mit der aktuell im Vault liegenden Probedatei (der Test kennt ihren Namen nicht)."""
        def pdu():
            namen = [n for n in os.listdir(self.vault) if n.endswith(".md") and n != "Andere.md"]
            self.assertEqual(len(namen), 1)
            if sehen is not None:
                sehen.append(Path(self.vault) / namen[0])
            return abo(uhr, [datei(namen[0], 99, 1, new=True)] + list(zusatz))
        return pdu

    def test_probe_nur_im_vault(self):
        gesehen = []
        w, e, _ = self.gestartet(pdus=[abo("c:3", [datei("Erst.md", 5, 1)]),
                                       self.probe_pdu([datei("Andere.md", 6, 1)], gesehen)])
        Path(self.vault, "Andere.md").write_text("", encoding="utf-8")
        # alle .md als Graph-Notiz, damit die Probe wirklich aus der Ereignisliste gefiltert werden muss
        with mock.patch.object(vk, "is_graph_note", side_effect=lambda r: r.endswith(".md")):
            pakete = w.probe(1.0)
            probe_pfad = gesehen[0]
            self.assertEqual(probe_pfad.parent, Path(self.vault))
            self.assertFalse(probe_pfad.exists())
            self.assertNotIn(probe_pfad.name, [e.rel for p in pakete for e in p.ereignisse])
            self.assertIn("Andere.md", [e.rel for p in pakete for e in p.ereignisse])
            self.assertIn("Erst.md", [e.rel for p in pakete for e in p.ereignisse])
            self.assertNotIn(probe_pfad.name, pakete[-1].bestand)
            # die spaetere Loeschung der Probe erzeugt kein Ereignis
            e.pdus.append(abo("c:10", [datei(probe_pfad.name, 99, 1, exists=False)]))
            self.assertEqual(w.lesen(1.0).ereignisse, [])
        self.assertEqual(os.listdir(self.vault), ["Andere.md"])

    def test_mangelhafte_probedatei_in_folgeabfrage(self):
        def antwort(cmd):
            name, = os.listdir(self.vault)
            return {"clock": "c:4", "files": [dict(datei(name, 99, 1), type=None)]}

        w, e, _ = self.gestartet(bestand={"A.md": stand(7)}, antworten=[antwort],
                                 pdus=[abo("c:3", [datei("A.md", 7, 100, exists=False)]), self.probe_pdu()])
        with self.assertRaises(WatchmanFehler):
            w.probe(1)
        self.assertEqual(w._uhr, "c:2")
        self.assertEqual(os.listdir(self.vault), [])

    def test_probe_fstat_fehler_raeumt_sofort_auf(self):
        w, e, _ = self.gestartet()
        with mock.patch.object(os, "fstat", side_effect=OSError("fstat")):
            with self.assertRaises((OSError, WatchmanFehler)) as fehler:
                w.probe(1)
        self.assertEqual(os.listdir(self.vault), [])
        self.assertIsInstance(fehler.exception, WatchmanFehler)

    def test_probe_fstat_und_stat_scheitern_datei_bleibt_liegen(self):
        w, e, _ = self.gestartet()
        with mock.patch.object(os, "fstat", side_effect=OSError) as fstat, \
                mock.patch.object(os, "stat", side_effect=PermissionError) as stat, \
                mock.patch.object(os, "close", wraps=os.close) as close:
            with self.assertRaises(WatchmanFehler) as fehler:
                w.probe(1)
        fd, = fstat.call_args.args
        stat.assert_called_once_with(fd)
        close.assert_called_once_with(fd)
        name, = os.listdir(self.vault)
        self.assertIn("Fehler bei Probedatei: PermissionError", str(fehler.exception))
        self.assertIn("eigene Identitaet nicht pruefbar", str(fehler.exception))
        self.assertIn(name, str(fehler.exception))

    def test_probe_close_fehler_raeumt_auf(self):
        w, e, _ = self.gestartet(pdus=[self.probe_pdu()])
        schliessen = os.close

        def fehler(fd):
            schliessen(fd)
            raise OSError("close")

        with mock.patch.object(os, "close", side_effect=fehler):
            with self.assertRaises(WatchmanFehler):
                w.probe(1)
        self.assertEqual(os.listdir(self.vault), [])

    def test_probe_timeout_raeumt_auf(self):
        w, e, _ = self.gestartet(pdus=[abo("c:3", [datei("Fremd.md", 5, 1)])])
        t0 = time.monotonic()
        with self.assertRaises(WatchmanFehler):
            w.probe(0.2)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertEqual(os.listdir(self.vault), [])

    def test_probe_fehler_raeumt_auf(self):
        w, e, _ = self.gestartet(pdus=[WatchmanFehler("EOF")])
        with self.assertRaises(WatchmanFehler):
            w.probe(1.0)
        self.assertEqual(os.listdir(self.vault), [])

    def test_probe_aufraeumfehler_erhaelt_ursprungsfehler(self):
        for typ in (WatchmanFehler, RuntimeError):
            with self.subTest(typ=typ):
                ursprung = typ("EOF bei der Probe")
                w, _, _ = self.gestartet(pdus=[ursprung])
                with mock.patch.object(os, "unlink", side_effect=PermissionError("unlink")):
                    with self.assertRaises(typ) as fehler:
                        w.probe(1)
                self.assertIs(fehler.exception, ursprung)
                self.assertIn("EOF bei der Probe", str(ursprung))
                self.assertIn("PermissionError", str(ursprung))

    def test_probe_ohne_schreibrecht(self):
        w, e, _ = self.gestartet()
        os.chmod(self.vault, stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(os.chmod, self.vault, stat.S_IRWXU)
        with self.assertRaisesRegex(WatchmanFehler, "nicht anlegbar"):
            w.probe(0.1)

    def test_probe_loescht_keine_fremde_datei(self):
        # Fix-Runde 1, Befund 4: ein anderer Schreiber ersetzt die Probedatei durch eine eigene
        gesehen = []

        def ersetzen():
            pdu = self.probe_pdu(sehen=gesehen)()
            os.unlink(gesehen[0])
            gesehen[0].write_text("fremd", encoding="utf-8")
            return pdu
        w, e, _ = self.gestartet(pdus=[ersetzen])
        with self.assertRaises(WatchmanFehler):
            w.probe(1.0)
        self.assertEqual(gesehen[0].read_text(encoding="utf-8"), "fremd")

    def test_probe_bestaetigung_im_uebersprungenen_paket(self):
        # Fix-Runde 2, C: Folgeabfrage bis Uhr 5, die Probe meldet die Subscription bei Uhr 4
        w, e, _ = self.gestartet(bestand={"Alt.md": stand(17)},
                                 pdus=[abo("c:3", [datei("Alt.md", 17, 100, exists=False)]),
                                       self.probe_pdu(uhr="c:4")],
                                 antworten=[{"clock": "c:5", "files": []}])
        pakete = w.probe(1.0)
        self.assertEqual([arten(p) for p in pakete], [[("loeschung", "Alt.md", None)]])
        self.assertEqual(os.listdir(self.vault), [])

    def test_nach_probe_liest_bis_zum_naechsten_ereignis(self):
        w, e, _ = self.gestartet(bestand={"Alt.md": stand(17)},
                                 pdus=[abo("c:3", [datei("Alt.md", 17, 100, exists=False)]),
                                       self.probe_pdu(uhr="c:4"), abo("c:5", []),
                                       abo("c:6", [datei("Neu.md", 8, 200)])],
                                 antworten=[{"clock": "c:5", "files": []}])
        w.probe(1)
        p = w.lesen(1)
        self.assertIsNotNone(p)
        self.assertEqual((p.uhr, arten(p)), ("c:6", [("aenderung", "Neu.md", None)]))

    def test_probe_frist_begrenzt_folgeabfrage(self):
        # Fix-Runde 1, Befund 5: Folgeabfrage nach Loeschung waehrend der Probe
        w, e, _ = self.gestartet(bestand={"Alt.md": stand(17)},
                                 pdus=[abo("c:3", [datei("Alt.md", 17, 100, exists=False)]), self.probe_pdu()],
                                 antworten=[{"clock": "c:4", "files": []}])
        w.probe(0.5)
        self.assertEqual(e.befehle[-1][0], "query")
        self.assertLessEqual(e.fristen[-1], 0.5)
        self.assertEqual(os.listdir(self.vault), [])


SKRIPT = """#!%s -I
import json, os, sys
sz = json.load(open(os.environ["ERSATZ_WATCHMAN"], encoding="utf-8"))
zeile = sys.stdin.readline()
with open(sz["log"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"args": sys.argv[1:], "cmd": zeile.strip()}) + "\\n")
cmd = json.loads(zeile)
aus = sz["antworten"][cmd[0]]
for z in (aus if isinstance(aus, list) else [aus]):
    sys.stdout.write((z if isinstance(z, str) else json.dumps(z)) + "\\n")
    sys.stdout.flush()
if "-p" in sys.argv and sz.get("warten"):
    sys.stdin.read()
sys.exit(sz.get("exit", 0))
"""


class Ersatzprogramm(Basis):
    """Echter Transport gegen ein Ersatzprogramm im Wegwerf-Ordner (kein Watchman)."""

    def setUp(self):
        super().setUp()
        self.programm = os.path.join(self.tmp, "watchman")
        Path(self.programm).write_text(SKRIPT % sys.executable, encoding="utf-8")
        os.chmod(self.programm, 0o700)
        self.log = os.path.join(self.tmp, "log.jsonl")
        self.sz = os.path.join(self.tmp, "szenario.json")
        p = mock.patch.dict(os.environ, {"ERSATZ_WATCHMAN": self.sz})
        p.start()
        self.addCleanup(p.stop)

    def szenario(self, subscribe, warten=True, **ueber):
        antworten = {"version": {"version": "t"}, "watch-project": self.watch(),
                     "query": {"clock": "c:2", "is_fresh_instance": False, "files": []},
                     "subscribe": subscribe}
        antworten.update(ueber)
        Path(self.sz).write_text(json.dumps({"log": self.log, "antworten": antworten, "warten": warten}),
                                 encoding="utf-8")

    def watchman(self):
        w = Watchman(self.vault, programm=self.programm)
        w.bestaetigung_frist = 3.0
        self.addCleanup(w.schliessen)
        return w

    def test_ablauf_ueber_den_client(self):
        self.szenario([{"subscribe": NAME, "clock": "c:2"}, abo("c:3", [datei("A.md", 7, 1)])])
        w = self.watchman()
        p = w.start("c:1", {})
        self.assertEqual(p.uhr, "c:2")
        self.assertEqual(arten(w.lesen(3.0)), [("aenderung", "A.md", None)])
        self.assertIsNone(w.lesen(0.1))
        log = [json.loads(z) for z in Path(self.log).read_text(encoding="utf-8").splitlines()]
        self.assertEqual([json.loads(z["cmd"])[0] for z in log], ["version", "watch-project", "query", "subscribe"])
        self.assertIn("-j", log[0]["args"])
        self.assertNotIn("-p", log[0]["args"])
        self.assertIn("-p", log[3]["args"])
        self.assertIn("--server-encoding=json", log[3]["args"])

    def test_programm_fehlt(self):
        w = Watchman(self.vault, programm=os.path.join(self.tmp, "fehlt", "watchman"))
        with self.assertRaises(WatchmanFehler):
            w.start("c:1", {})

    def test_ungueltiges_json(self):
        self.szenario([], version="{kaputt")
        with self.assertRaises(WatchmanFehler):
            self.watchman().start("c:1", {})

    def test_fehlerantwort(self):
        self.szenario([], **{"watch-project": {"version": "t", "error": "unable to resolve root"}})
        with self.assertRaises(WatchmanFehler):
            self.watchman().start("c:1", {})

    def test_fehlende_bestaetigung(self):
        self.szenario([])
        w = self.watchman()
        w.bestaetigung_frist = 0.3
        with self.assertRaises(WatchmanFehler):
            w.start("c:1", {})

    def test_eof_im_strom(self):
        self.szenario([{"subscribe": NAME, "clock": "c:2"}], warten=False)
        w = self.watchman()
        w.start("c:1", {})
        with self.assertRaises(WatchmanFehler):
            w.lesen(3.0)

    def test_ungueltiges_json_im_strom(self):
        self.szenario([{"subscribe": NAME, "clock": "c:2"}, "{halb"])
        w = self.watchman()
        w.start("c:1", {})
        with self.assertRaises(WatchmanFehler):
            w.lesen(3.0)

    def test_eof_vor_bestaetigung(self):
        self.szenario([], warten=False)
        with self.assertRaises(WatchmanFehler):
            self.watchman().start("c:1", {})



if __name__ == "__main__":
    unittest.main()
