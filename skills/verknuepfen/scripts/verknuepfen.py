#!/usr/bin/env python3
"""Kern des Skills /verknuepfen: verlinkt Erwaehnungen von Entitaeten im Vault.

Eine Quelle nennt eine Entitaet beim Titel oder Alias, ohne irgendwo auf sie zu
verlinken. Je Entitaet wird die erste freie Erwaehnung zum Wikilink. Lint L1
zaehlt mit vorschau() genau diese Stellen. Geschuetzte Stellen (Code,
Zitate, Links, Kommentare, Pfade, Domains, Hashtags, Frontmatter) bleiben
unberuehrt. Nur Python-Standardbibliothek.

    python3 -I verknuepfen.py link [--vault P] [--dry-run] [--json DATEI] (NOTIZ... | --alle)
    python3 -I verknuepfen.py kandidaten [--vault P] [--min N] [--notiz NOTIZ...] [--json DATEI]
"""
import argparse
import contextlib
import ctypes
import datetime
import errno
import hashlib
import io
import json
import os
import posixpath
import re
import secrets
import stat
import sys
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover
    # ASSUMPTION: Ohne fcntl (Windows) laeuft alles ohne Sperre wie vor der Fix-Welle, weil der Skill
    # dort sonst gar nicht ladbar waere; parallele Laeufe koennen dann Eintraege verlieren.
    fcntl = None

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lint" / "scripts"))
import vault_lint as vl  # noqa: E402

TEST_ENV = "VERKNUEPFEN_TEST"

# --- Maske: geschuetzte Stellen ---
QUOTE = re.compile(r"[ \t]*>")
LIST_ITEM = re.compile(r"(?:[-*+]|\d+[.)])(?:[ \t]|$)")
OBS_COMMENT = re.compile(r"%%.*?(?:%%|\Z)", re.S)
HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
TOKEN = re.compile(r"\S+")
DOMAIN = re.compile(r"(?<![\w-])(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}(?![\w-])")
HASHTAG = re.compile(r"#\w")
HEADING = re.compile(r"#{1,6}(?:[ \t]|$)")
# Referenzlink [Text][ref], Referenzdefinition [ref]: ziel (ganze Zeile), Fussnote [^x] und [^x]:
REFLINK = re.compile(r"\[[^\]\n]*\]\[[^\]\n]*\]")
REFDEF = re.compile(r"(?m)^[ \t]{0,3}\[(?!\^)[^\]\n]+\]:.*$")
FOOTNOTE = re.compile(r"\[\^[^\]\s]+\]:?")
# Endungen, bis zu denen ein Pfad mit Leerzeichen reicht (Ruling Lead, Fix-Runde 1)
PATH_EXTENSIONS = (".md", ".py", ".json", ".png", ".jpg", ".pdf", ".txt", ".csv", ".ts", ".sh")
TRAILING_PUNCT = ")]}>\"'.,;:!?»«“”„‘’"
SOURCE_EXCLUDED_DIRS = ("00 Kontext/Claude.MD/",)
# Feste Ordnersegmente fuer Quelle, Linkziel, Index und Treffer, unabhaengig von graph.ausschluss:
# Segment SDD-Ledger und jedes Segment mit kopie-Praefix (Arbeitskopien); der Dateiname zaehlt nicht.
LEDGER_SEGMENT = "SDD-Ledger"
KOPIE_PRAEFIX = "kopie"
GRUND_INSTABIL = "beim Laden nicht stabil lesbar"  # Vault.nicht_verarbeitbar; link_einzeln: verworfen


@dataclass
class Vault:
    root: str
    files: dict
    texts: dict
    resolver: object
    ents: dict
    staende: dict = field(default_factory=dict)  # rel -> Dateistand des geladenen Texts
    # rel -> Grund: in diesem Lauf nicht verarbeitbar (ausgeschlossen, Symlink, instabil, unlesbar).
    # link_and_record ueberspringt sie vor jeder Sperrberechnung; die Sperrdatei bleibt fuer sie unberuehrt.
    nicht_verarbeitbar: dict = field(default_factory=dict)


def _text_aus(raw):
    """Wie vault_lint.read: UTF-8 mit Ersetzung, \r\n und \r werden \n."""
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def load_vault(vault):
    """Laedt den Vault. Gelesen werden nur Quellen (is_source): Nur sie werden verlinkt, und nur unter
    ihnen liegen Linkziele (is_graph_note ist eine Teilmenge). Ausgeschlossene Notizen (memory/,
    06 Archiv/, Briefings/, SDD-Ledger, kopie*, generierte, Wurzeldateien) stehen nur mit leerem Text in
    texts, damit Pfadaufloesung und "Notiz im Vault" gleich bleiben; ihr Inhalt wird nie gelesen.
    Je Quelle wird der Text aus einem stabilen Lesestand (lesestand) gebildet und der Stand in staende
    gemerkt; write_note prueft genau gegen ihn. Symbolische Links und andere nicht regulaere Dateien
    werden nie gelesen (leerer Text). Wechselt eine Quelle beim Lesen (z. B. iCloud synchronisiert
    gerade), kommt ihr Text aus vault_lint.read (nur als Linkziel); unlesbare Quellen bleiben leer.
    Alle diese Notizen stehen mit Grund in nicht_verarbeitbar und werden in diesem Lauf weder
    verlinkt noch in der Sperrliste beruehrt (link_and_record, P12)."""
    root = os.path.abspath(os.path.expanduser(vault))
    files = vl.walk(root)
    texts, staende, nicht = {}, {}, {}
    for f in sorted(files):
        if not f.endswith(".md") or vl.top(f) == vl.ATTACHMENTS:
            continue
        texts[f] = ""
        if not is_source(f):
            nicht[f] = "ausgeschlossen"  # Ausschluss vor Inhaltszugriff (globale Vorgabe)
            continue
        try:
            regulaer = stat.S_ISREG(os.lstat(files[f]).st_mode)
        except OSError:
            nicht[f] = "nicht lesbar"
            continue
        if not regulaer:
            nicht[f] = "symbolischer Link" if os.path.islink(files[f]) else "keine regulaere Datei"
            continue
        try:
            st = lesestand(files[f])
        except StandInstabil:
            nicht[f] = GRUND_INSTABIL
            texts[f] = vl.read(files[f])  # nur als Linkziel; die Notiz selbst wird nicht verarbeitet
            continue
        except OSError:
            nicht[f] = "nicht lesbar"
            continue
        staende[f] = st
        texts[f] = _text_aus(st.raw)
    notes = [f for f in texts if vl.top(f) != "memory"]
    return Vault(root, files, texts, vl.Resolver(files.keys()), vl.entities(notes, texts), staende, nicht)


def _feste_segmente(rel):
    """True, wenn ein Ordnersegment (nicht der Dateiname) von rel SDD-Ledger heisst oder mit kopie beginnt."""
    ordner = vl.nfc(rel).split("/")[:-1]
    return any(seg == LEDGER_SEGMENT or seg.startswith(KOPIE_PRAEFIX) for seg in ordner)


def is_source(rel):
    """Quelle wie bei L1 (ausserhalb memory/, 06 Archiv/, Briefings/, nicht generiert, ohne _), dazu
    nie 00 Kontext/Claude.MD/ und nie die Wurzeldateien aus ROOT_SYSTEM_FILES (Ruling Lead) und nie
    unter einem Ordnersegment SDD-Ledger oder kopie*."""
    return (rel.endswith(".md") and vl.top(rel) != vl.ATTACHMENTS
            and not vl.is_underscore_or_excluded(rel) and not vl.is_generated(rel)
            and rel not in vl.ROOT_SYSTEM_FILES
            and not rel.startswith(SOURCE_EXCLUDED_DIRS)
            and not _feste_segmente(rel))


def kanonisch(rel):
    """Vault-relativer Pfad in kanonischer Form (NFC, ohne ./ und doppelte /), sonst None: leer, absolut
    oder mit .. ausserhalb des Vaults. Einzige Stelle, die Schreibweisen vereinheitlicht."""
    rel = vl.nfc(rel)
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    rel = posixpath.normpath(rel)
    return None if rel in (".", "") else rel


def dienst_ordner():
    """Dienstordner der Einstellungen in derselben kanonischen Form wie Notizpfade (./ und // entfallen).
    Absolut oder mit .. ist nicht kanonisierbar: EinstellungsFehler (fail closed, Abbruch beim Start)."""
    d = vl.dienst_ordner()
    if not d:
        return ""
    k = kanonisch(d)
    if k is None:
        raise vl.EinstellungsFehler("Einstellung `dienst_ordner` in %s muss ein Pfad im Vault sein "
                                    "(nicht absolut, ohne ..), gefunden: %s" % (vl.einstellungen_pfad(), d[:60]))
    return k


def is_dienst(rel):
    """Liegt rel unter dem Dienstordner? Wie vl.is_dienst, aber mit kanonisiertem Dienstordner."""
    if vl.is_dienst(rel):
        return True
    d = dienst_ordner()
    k = kanonisch(rel)
    return bool(d) and k is not None and k.startswith(d + "/")


def vorab_pruefen():
    """Einstellungen vor der Arbeit pruefen (vault_lint plus kanonisierbarer Dienstordner)."""
    vl.einstellungen_vorab_pruefen()
    dienst_ordner()


def is_graph_note(rel):
    """Quelle des Skills und zugleich Teil des Graphen (Schreibquelle des Waechters, Linkziel, Index,
    Treffer): wie is_source, aber nicht im Dienstordner und nie ausserhalb des Vaults. Schreibweisen
    wie ./memory/A.md oder a//b.md gelten wie der kanonische Pfad."""
    rel = kanonisch(rel)
    return rel is not None and is_source(rel) and not is_dienst(rel)


def _glob_gedeckt(rel, dienst):
    """Trifft eines der festen Ordner-, Segment- und Dateimuster aus graph_ignore diesen Pfad? Geprueft
    am Pfad selbst (Segmente, Praefix), nie per Glob, damit Sonderzeichen im Namen nichts verschieben."""
    return (vl.top(rel) in vl.NOT_ENTITY_DIRS or vl.top(rel) in vl.GENERATED_DIRS
            or rel.startswith(SOURCE_EXCLUDED_DIRS) or _feste_segmente(rel)
            or (bool(dienst) and rel.startswith(dienst + "/"))
            or rel in vl.ROOT_SYSTEM_FILES or rel in vl.GENERATED_ROOT_FILES)


def graph_ignore(vault):
    """Zusaetzliche qmd-Ignore-Muster fuer die Quellregel (is_graph_note): Ordner und Dateien als Glob,
    Dienstordner aus den Einstellungen (als Literal maskiert), feste Segmente. Was vault_lint als
    generiert oder ausgeschlossen kennt und kein festes Muster deckt (z. B. _-Dateien), kommt mit seinem
    maskierten Pfad aus dem Dateibestand dazu. Es werden nur Dateinamen gelesen, nie Notizinhalte."""
    dienst = dienst_ordner()
    muster = ["%s/**" % d for d in sorted(vl.NOT_ENTITY_DIRS)]
    muster += ["%s/**" % d for d in sorted(vl.GENERATED_DIRS)]
    muster += ["%s**" % d for d in SOURCE_EXCLUDED_DIRS]
    muster += ["**/%s/**" % LEDGER_SEGMENT, "**/%s*/**" % KOPIE_PRAEFIX]
    if dienst:
        muster.append(_glob_maskiert(dienst) + "/**")
    muster += sorted(vl.ROOT_SYSTEM_FILES | vl.GENERATED_ROOT_FILES)
    einzeln = []
    root = os.path.abspath(os.path.expanduser(vault))
    for rel in sorted(vl.walk(root)):
        if (rel.endswith(".md") and vl.top(rel) != vl.ATTACHMENTS
                and (vl.is_underscore_or_excluded(rel) or vl.is_generated(rel))
                and not _glob_gedeckt(rel, dienst)):
            einzeln.append(_glob_maskiert(rel))
    return list(dict.fromkeys(muster + einzeln))


def _glob_maskiert(rel):
    """Ein Pfad als Glob-Muster: Sonderzeichen mit Backslash, damit er nur sich selbst trifft."""
    return re.sub(r"([\\*?\[\]{}()!])", r"\\\1", rel)


def _blank(s):
    return re.sub(r"[^\n]", " ", s)


def _blank_match(m):
    return _blank(m.group(0))


def _is_indented(line):
    rest = line.lstrip(" \t")
    ws = line[:len(line) - len(rest)]
    return bool(rest) and ("\t" in ws or len(ws) >= 4)


def _indent_width(line):
    """Einzug in Spalten; ein Tab zaehlt als 4."""
    w = 0
    for ch in line:
        if ch == " ":
            w += 1
        elif ch == "\t":
            w += 4
        else:
            break
    return w


def _mask_blocks(text):
    """Zeilenweise: Codebloecke (``` und ~~~), eingerueckter Code, Zitate, Callouts, Ueberschriften.

    Ein Fence zaehlt mit beliebigem Einzug aus Leerzeichen und Tabs, auch in Listen. Er schliesst
    nur mit einer Zeile, die hoechstens 3 Spalten mehr Einzug hat als die oeffnende; eine tiefer
    eingerueckte Fence-Zeile (Codebeispiel im Docstring, Codeblock in einer Liste im Block) ist Inhalt.
    """
    out, fence, fence_indent, prev_blank, prev_code = [], None, 0, True, False
    for line in text.split("\n"):
        code = False
        if fence is not None:
            m = vl.FENCE_CLOSE.match(line.lstrip(" \t"))
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                    and _indent_width(line) <= fence_indent + 3:
                fence = None
            out.append(_blank(line))
        else:
            # ASSUMPTION: Fence auch bei 4+ Zeichen Einzug, weil Codebloecke in Listen so eingerueckt
            # sind; ein frei eingerueckter Fence waere sonst eingerueckter Code und bleibt so ebenfalls maskiert.
            m = vl.FENCE_OPEN.match(line.lstrip(" \t"))
            if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence = m.group(1)
                fence_indent = _indent_width(line)
                out.append(_blank(line))
            elif _is_indented(line) and not LIST_ITEM.match(line.lstrip(" \t")) and (prev_blank or prev_code):
                code = True
                out.append(_blank(line))
            elif QUOTE.match(line) or HEADING.match(line):
                out.append(_blank(line))
            else:
                out.append(line)
        prev_blank, prev_code = not line.strip(), code
    return "\n".join(out)


def _has_extension(tok):
    t = tok.rstrip(TRAILING_PUNCT).lower()
    return t.endswith(PATH_EXTENSIONS)


def _mask_paths_with_spaces(t):
    """Ab einem Token mit / oder \\ bis zum naechsten Token mit Dateiendung in derselben Zeile."""
    out = list(t)
    for line_m in re.finditer(r"[^\n]+", t):
        toks = [(m.start(), m.end(), m.group(0)) for m in TOKEN.finditer(line_m.group(0))]
        i = 0
        while i < len(toks):
            s0, _e0, tok = toks[i]
            if "/" in tok or "\\" in tok:
                for j in range(i, len(toks)):
                    if _has_extension(toks[j][2]):
                        a, b = line_m.start() + s0, line_m.start() + toks[j][1]
                        out[a:b] = " " * (b - a)
                        i = j
                        break
            i += 1
    return "".join(out)


def _mask_token(m):
    tok = m.group(0)
    if "/" in tok or "\\" in tok or DOMAIN.search(tok) or HASHTAG.match(tok):
        return _blank(tok)
    return tok


def mask(text):
    """Text gleicher Laenge, jede geschuetzte Stelle durch Leerzeichen ersetzt, Umbrueche bleiben."""
    fm = vl.FRONTMATTER.match(text)
    t = (_blank(fm.group(0)) + text[fm.end():]) if fm else text
    t = _mask_blocks(t)
    for pat in (OBS_COMMENT, HTML_COMMENT, vl.INLINE_CODE, vl.WIKILINK, vl.MDLINK, REFLINK, REFDEF,
                FOOTNOTE, vl.URL):
        t = pat.sub(_blank_match, t)
    t = _mask_paths_with_spaces(t)
    # Pfad (Token mit / oder \), Domain ohne Schema, Hashtag am Tokenanfang: ganzes Token
    t = TOKEN.sub(_mask_token, t)
    assert len(t) == len(text)
    return t


# --- Link-Regel ---
_PATS = {}


def _name_pat(name):
    p = _PATS.get(name)
    if p is None:
        # ASSUMPTION: Gross/Klein per re.IGNORECASE statt casefold wie L1, weil casefold die Laenge
        # aendern kann (ß -> ss) und die Fundstelle dann nicht mehr auf den Originaltext passt.
        p = _PATS[name] = re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(name), re.I)
    return p


def _target(e, src, ents, resolver):
    title = ents[e]["title"]
    return title if resolver.resolve(title, src) == e else e[:-3]


def link_text(text, src, ents, resolver, linked, sperre):
    """Verlinkt je Entitaet die erste freie Erwaehnung. Gibt (neuer Text in NFC, Aenderungen)."""
    # ASSUMPTION: Text wird vor dem Suchen nach NFC gebracht, das Ergebnis ist NFC, weil die
    # Masken-Positionen sonst verrutschen (Vorgabe aus dem Brief).
    text = vl.nfc(text)
    m_text = mask(text)
    folded = m_text.casefold()
    dienst = is_dienst(src)
    cands = []
    for e in sorted(ents):
        if e == src or e in linked or e in sperre:
            continue
        if dienst and ents[e]["type"] == "person":
            continue
        best = None
        for n in ents[e]["names"]:
            if not n or n.casefold() not in folded:
                continue
            m = _name_pat(n).search(m_text)
            if m and (best is None or m.start() < best[0]
                      or (m.start() == best[0] and m.end() - m.start() > best[1] - best[0])):
                best = (m.start(), m.end(), n)
        if best and is_graph_note(e):  # Ziel nur aus dem Graphen (nicht Dienstordner, SDD-Ledger, kopie*)
            cands.append((best[0], -(best[1] - best[0]), e, best[1], best[2]))
    cands.sort()
    chosen, taken = [], []
    for start, _neg, e, end, n in cands:
        if any(start < b and a < end for a, b in taken):
            # ASSUMPTION: Ueberlappt die erste Fundstelle einer Entitaet eine schon gewaehlte, entfaellt
            # die Entitaet fuer diese Notiz, weil die Regel nur die erste Fundstelle kennt.
            continue
        found = text[start:end]
        tgt = _target(e, src, ents, resolver)
        link = "[[%s]]" % tgt if found == tgt else "[[%s|%s]]" % (tgt, found)
        ls = text.rfind("\n", 0, start) + 1
        le = text.find("\n", start)
        line_txt = text[ls:le if le >= 0 else len(text)]
        if "|" in link and line_txt.lstrip(" \t").startswith("|"):
            continue
        taken.append((start, end))
        chosen.append((start, end, {"entity": e, "name": n, "line": text.count("\n", 0, start) + 1,
                                    "link": link}))
    chosen.sort(key=lambda c: c[0])
    new = text
    for start, end, ch in reversed(chosen):
        new = new[:start] + ch["link"] + new[end:]
    return new, [c[2] for c in chosen]


def linked_targets(src, text, resolver):
    return {tgt for _raw, tgt, _line in vl.note_links(src, text, resolver) if tgt}


def linkstatus(v, a, b, hinziele=None):
    """Ein stabil belegter Link genügt. Ausschließen lässt er sich nur bei zwei stabilen Leseständen."""
    stabil_a = a in v.staende and a not in v.nicht_verarbeitbar
    stabil_b = b in v.staende and b not in v.nicht_verarbeitbar
    if stabil_a:
        if hinziele is None:
            hinziele = linked_targets(a, v.texts[a], v.resolver)
        if b in hinziele:
            return True
    if stabil_b and a in linked_targets(b, v.texts[b], v.resolver):
        return True
    return False if stabil_a and stabil_b else None


def link_note(v, rel, sperre):
    """Verlinkt eine Notiz. Behalten werden nur Links, die linked_targets (vault_lint.note_links) im
    neuen Text auch sieht; sonst gaelte ein solcher Link beim naechsten Lauf als entfernt und wuerde
    gesperrt (Maske und strip_code erkennen Code verschieden, "[Kappa]" wird "[[[Kappa]]]",
    HTML-Kommentar mit Backtick). Unsichtbare Entitaeten entfallen fuer diese Notiz ganz; danach wird
    der Text ohne sie neu gebaut, bis alle verbleibenden Links sichtbar sind."""
    if not is_source(rel) or rel not in v.texts:
        return None, []
    text = v.texts[rel]
    linked = linked_targets(rel, text, v.resolver)
    aus = set(sperre)
    while True:
        new, changes = link_text(text, rel, v.ents, v.resolver, linked, aus)
        if not changes:
            return None, []
        seen = linked_targets(rel, new, v.resolver)
        unsichtbar = {c["entity"] for c in changes if c["entity"] not in seen}
        if not unsichtbar:
            return new, changes
        # Endet: aus waechst je Runde um mindestens eine Entitaet.
        aus |= unsichtbar


# --- Schreiben ---
def _norm_path(p):
    return unicodedata.normalize("NFC", os.path.realpath(os.path.expanduser(p))).casefold()


def _nutzer_home():
    """Home des angemeldeten Nutzers aus der Passwortdatenbank, unabhaengig von HOME (Tests biegen HOME um)."""
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError, AttributeError):  # pragma: no cover
        return os.path.expanduser("~")


def _gesperrte_vaults():
    """Vaults, die die Testsperre schuetzt: der aus der aktiven Einstellungsdatei und der aus der Datei
    des angemeldeten Nutzers (~ dort ab dessen Home), damit ein umgebogenes HOME oder
    CLAUDE_SKILLS_EINSTELLUNGEN den echten Vault nicht freigibt. None, wenn eine Datei unlesbar ist."""
    home = _nutzer_home()
    quellen = ((None, os.path.expanduser("~")),
               (os.path.join(home, ".config", "claude-skills", "einstellungen.json"), home))
    roots = []
    for pfad, basis in quellen:
        try:
            v = vl.einstellungen(pfad).get("vault")
        except vl.EinstellungsFehler:
            return None
        if isinstance(v, str) and v.strip():
            v = v.strip()
            if v == "~" or v.startswith("~/"):
                v = basis + v[1:]
            roots.append(v)
    return roots


def write_locked(path):
    """Testsperre: Unter VERKNUEPFEN_TEST=1 nie unter dem echten Vault schreiben. Ist eine
    Einstellungsdatei unlesbar, sperrt sie alles (fail closed)."""
    if os.environ.get(TEST_ENV) != "1":
        return False
    roots = _gesperrte_vaults()
    if roots is None:
        return True
    p = _norm_path(path)
    for root in roots:
        r = _norm_path(root)
        if p == r or p.startswith(r.rstrip(os.sep) + os.sep):
            return True
    return False


def _write_all(fh, data):
    """Schreibt alle Bytes ueber einen ungepufferten Deskriptor, auch bei Teilschreibungen."""
    mv = memoryview(data)
    while mv:
        n = fh.write(mv)
        if not n:
            raise OSError("write schrieb 0 Bytes")
        mv = mv[n:]


def _discard(path):
    try:
        os.unlink(path)
    except OSError:
        pass


_LETZTER = threading.local()  # letzter Grund aus _fail je Thread, fuer LinkErgebnis.fehler


def _fail(path, grund, meldung="nicht geschrieben"):
    _LETZTER.grund = "%s (%s)" % (meldung, grund)
    print("verknuepfen: %s: %s" % (_LETZTER.grund, path), file=sys.stderr)
    return False


@dataclass(frozen=True)
class Dateistand:
    """Gelesene Bytes einer Notiz mit mtime, Geraet und Inode zum Zeitpunkt des Lesens."""
    raw: bytes
    mtime_ns: int
    dev: int
    ino: int


class StandInstabil(OSError):
    """Die Datei aenderte sich waehrend des Lesens; betrifft nur diese eine Datei."""


class SchreibKonflikt(Exception):
    """Ein fremder Schreibvorgang (Inhalt, mtime oder Inode geaendert) kam dazwischen; nichts
    ueberschrieben. Aufrufer fangen ihn und melden ihn als Fehlschlag mit Grund auf stderr."""


GRUND_KONFLIKT = "verworfen wegen \u00c4nderung"


RENAME_SWAP = 0x00000002  # <sys/stdio.h> auf macOS


def _stand_aus(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def lesestand(path):
    """Liest die Bytes von path und den zugehoerigen Stand.

    Vor und nach dem Lesen per fstat: Inode, Geraet, Groesse und st_mtime_ns muessen gleich bleiben,
    die gelesene Laenge muss der Groesse entsprechen und der Pfad muss danach noch auf dieselbe Inode
    zeigen. Sonst StandInstabil (ein OSError) mit lesbarer Ursache; das betrifft nur diese Datei.
    Fehlende oder unlesbare Datei: der OSError des Systems.
    """
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)  # symbolischer Link: OSError (ELOOP)
    try:
        vor = os.fstat(fd)
        if not stat.S_ISREG(vor.st_mode):
            raise OSError(errno.EINVAL, "keine regulaere Datei", path)
        teile = []
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            teile.append(b)
        nach = os.fstat(fd)
    finally:
        os.close(fd)
    raw = b"".join(teile)
    if _stand_aus(vor) != _stand_aus(nach) or len(raw) != nach.st_size:
        raise StandInstabil(errno.EAGAIN, "Datei aenderte sich beim Lesen", path)
    jetzt = os.stat(path)
    if (jetzt.st_dev, jetzt.st_ino) != (nach.st_dev, nach.st_ino):
        raise StandInstabil(errno.EAGAIN, "Datei wurde beim Lesen ersetzt", path)
    return Dateistand(raw, nach.st_mtime_ns, nach.st_dev, nach.st_ino)


def _gleich(a, b):
    return (a.raw, a.mtime_ns, a.dev, a.ino) == (b.raw, b.mtime_ns, b.dev, b.ino)


def _abweichung(path, stand):
    """True bei echter Abweichung vom Stand (andere Bytes, mtime, Geraet oder Inode, Datei verschwunden
    oder beim Lesen wechselnd), False bei gleichem Stand. Andere Lesefehler (EIO, EACCES, ...) sind
    keine Konkurrenz und werden als OSError weitergereicht."""
    try:
        return not _gleich(lesestand(path), stand)
    except (FileNotFoundError, StandInstabil):
        return True


def unveraendert(path, stand):
    """True, wenn path noch genau den Stand hat: gleiche Bytes, mtime, Geraet und Inode.
    Verschwundene, nicht lesbare oder beim Lesen wechselnde Datei: False."""
    try:
        return not _abweichung(path, stand)
    except OSError:
        return False


def _renamex_np():
    """renamex_np der libc (macOS ab 10.12) oder None."""
    if sys.platform != "darwin":
        return None
    try:
        f = ctypes.CDLL(None, use_errno=True).renamex_np
    except (OSError, AttributeError):
        return None
    f.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    f.restype = ctypes.c_int
    return f


def _tauschen(temp, ziel):
    """Tauscht temp und ziel atomar (renamex_np mit RENAME_SWAP): danach liegt unter ziel die Datei von
    temp und unter temp die verdraengte Datei von ziel. Beide muessen existieren. Ohne Unterstuetzung
    (anderes System, Dateisystem ohne Tausch) OSError; es wird nie ersatzweise per rename ersetzt."""
    f = _renamex_np()
    if f is None:
        raise OSError(errno.ENOTSUP, "atomarer Tausch (RENAME_SWAP) nicht unterstuetzt", ziel)
    if f(os.fsencode(temp), os.fsencode(ziel), RENAME_SWAP) != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e), ziel)


# copyfile(3) und setattrlist(2) auf macOS
COPYFILE_ACL = 1 << 0
COPYFILE_XATTR = 1 << 2
ATTR_BIT_MAP_COUNT = 5
ATTR_CMN_CRTIME = 0x00000200


class _Attrlist(ctypes.Structure):
    _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16),
                ("commonattr", ctypes.c_uint32), ("volattr", ctypes.c_uint32), ("dirattr", ctypes.c_uint32),
                ("fileattr", ctypes.c_uint32), ("forkattr", ctypes.c_uint32)]


class _Timespec(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]


class _CrtimePuffer(ctypes.Structure):
    _pack_ = 4  # getattrlist legt Attribute auf 4 Byte ausgerichtet hinter die Laenge
    _fields_ = [("laenge", ctypes.c_uint32), ("crtime", _Timespec)]


def _libc():
    if sys.platform != "darwin":
        raise OSError(errno.ENOTSUP, "nur macOS")
    return ctypes.CDLL(None, use_errno=True)


def _pruefe(r, pfad):
    if r != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e), pfad)


def _metadaten_uebernehmen(quelle, ziel):
    """Uebertraegt erweiterte Attribute und ACL (copyfile mit COPYFILE_XATTR|COPYFILE_ACL) und das
    Erstelldatum (getattrlist/setattrlist, ATTR_CMN_CRTIME, nanosekundengenau) von quelle auf ziel.
    Inhalt, Modus und mtime von ziel bleiben. Fehler: OSError."""
    libc = _libc()
    cf = libc.copyfile
    cf.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32]
    cf.restype = ctypes.c_int
    _pruefe(cf(os.fsencode(quelle), os.fsencode(ziel), None, COPYFILE_XATTR | COPYFILE_ACL), ziel)
    al = _Attrlist(ATTR_BIT_MAP_COUNT, 0, ATTR_CMN_CRTIME, 0, 0, 0, 0)
    puf = _CrtimePuffer()
    get = libc.getattrlist
    get.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32]
    get.restype = ctypes.c_int
    _pruefe(get(os.fsencode(quelle), ctypes.byref(al), ctypes.byref(puf), ctypes.sizeof(puf), 0), quelle)
    zeit = _Timespec(puf.crtime.tv_sec, puf.crtime.tv_nsec)
    setz = libc.setattrlist
    setz.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32]
    setz.restype = ctypes.c_int
    _pruefe(setz(os.fsencode(ziel), ctypes.byref(al), ctypes.byref(zeit), ctypes.sizeof(zeit), 0), ziel)


def _temp_name(path):
    # Versteckt und ohne Endung .md: weder Obsidian noch der Vault-Index sehen die Datei als Notiz.
    return os.path.join(os.path.dirname(path), ".verknuepfen-tmp-" + secrets.token_hex(6))


def write_note(path, old_text, new_text, stand=None):
    """Ersetzt die Notiz atomar durch new_text, nur wenn sie noch genau dem gelesenen Stand entspricht.

    stand ist der beim Laden erfasste Dateistand (load_vault, Vault.staende); fehlt er (drei
    Argumente), wird er zu Beginn gelesen. In beiden Faellen muss er zu old_text passen.
    Ablauf: Testsperre, Schreibrecht, UTF-8 und Zeilenenden pruefen; neue Bytes in eine versteckte
    Temp-Datei im selben Ordner (Modus der Notiz, vollstaendig, fsync, Erstelldatum und xattrs der
    Notiz); unmittelbar vor dem Tausch _abweichung() (echte Abweichung: SchreibKonflikt; anderer
    Lesefehler wie EIO: False mit Meldung); dann _tauschen (RENAME_SWAP); danach die verdraengte Fassung
    mit stand vergleichen.

    Liefert True bei Erfolg, False bei Fehlern (eine Zeile auf stderr). Bei Lesefehler nach
    dem Tausch bleiben beide Fassungen erhalten, die Meldung nennt den Sicherungspfad.
    Ein fremder Schreibvorgang (Inhalt, mtime oder Inode anders) loest SchreibKonflikt aus (Festlegung
    Lead P4); die Meldung auf stderr schreibt der Aufrufer. Kam er erst zwischen letzter Pruefung und
    Tausch, wird die Fremdfassung atomar zurueckgetauscht, solange das Ziel noch die eigene unveraenderte
    Ausgabe ist; sonst bleiben beide Fassungen erhalten und die Ausnahme nennt den Sicherungspfad.
    Geloescht werden nur eindeutig eigene Temp-Dateien.

    Restrisiko (akzeptiert, Spec Verhalten 3): Ein fremder Schreiber, der zwischen der letzten Pruefung
    und dem Tausch schreibt, wird nur erkannt, weil die verdraengte Fassung danach nachgeprueft wird.
    Schreibt er noch nach dieser Nachpruefung in place in die verdraengte Inode (Deskriptor vor dem
    Tausch geoeffnet), landet die Aenderung in der verdraengten Datei und geht mit ihr verloren. Ersetzt
    er das Ziel genau zwischen der Pruefung der eigenen Ausgabe und dem Zuruecktausch, steht seine
    Fassung danach unter dem Sicherungspfad statt am Ziel (nicht geloescht, aber nicht am Ort).
    """
    if write_locked(path):
        return _fail(path, "Testsperre, echter Vault")
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            # Der Tausch ersetzte den Verzeichniseintrag, nicht das Linkziel: nie beschreiben.
            return _fail(path, "symbolischer Link oder keine regulaere Datei")
    except OSError as exc:
        return _fail(path, exc.__class__.__name__)
    if not os.access(path, os.W_OK):
        return _fail(path, "PermissionError")
    if stand is None:
        try:
            stand = lesestand(path)
        except OSError as exc:
            return _fail(path, exc.__class__.__name__)
    try:
        current = stand.raw.decode("utf-8")
    except UnicodeDecodeError:
        # ASSUMPTION: Datei, die nicht sauber als UTF-8 lesbar ist, wird nie geschrieben, weil
        # vault_lint.read Fehler ersetzt und ein Rueckschreiben Bytes zerstoerte.
        return _fail(path, "kein UTF-8")
    # vault_lint.read liest mit Newline-Uebersetzung (\r\n und \r werden \n), old_text hat also nie
    # \r. Eine Datei durchgehend mit \r\n wird mit \r\n zurueckgeschrieben.
    # ASSUMPTION: Gemischte Zeilenenden oder einzelne \r werden nie geschrieben, weil sie sich aus
    # dem uebersetzten Text nicht verlustfrei wiederherstellen lassen.
    crlf = "\r" in current
    if crlf and current != old_text.replace("\n", "\r\n"):
        norm = current.replace("\r\n", "\n").replace("\r", "\n")
        if norm == old_text:
            return _fail(path, "gemischte Zeilenenden")
        raise SchreibKonflikt("%s, seit dem Lesen geaendert" % GRUND_KONFLIKT)
    if not crlf and current != old_text:
        raise SchreibKonflikt("%s, seit dem Lesen geaendert" % GRUND_KONFLIKT)
    data = (new_text.replace("\n", "\r\n") if crlf else new_text).encode("utf-8")

    if _renamex_np() is None:  # vor jeder Temp-Datei und Metadaten-Warnung: genau eine Meldung
        return _fail(path, "atomarer Tausch (RENAME_SWAP) nicht unterstuetzt, Original unveraendert")
    temp = _temp_name(path)
    try:
        modus = stat.S_IMODE(os.stat(path).st_mode)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as exc:
        return _fail(path, exc.__class__.__name__)
    try:
        with open(fd, "wb", buffering=0) as fh:
            os.fchmod(fd, modus)
            _write_all(fh, data)
            os.fsync(fd)
    except OSError as exc:
        _discard(temp)
        return _fail(path, "%s, Original unveraendert" % exc.__class__.__name__)
    try:
        # Festlegung Lead (nach Umsetzung): neue Inode, aber Erstelldatum und xattrs der Notiz behalten,
        # sonst zeigt Obsidian ein falsches "Erstellt". Scheitert das, trotzdem schreiben, mit Warnung.
        _metadaten_uebernehmen(path, temp)
    except OSError as exc:
        print("verknuepfen: Warnung, Erstelldatum/Attribute nicht uebernommen (%s): %s"
              % (exc.strerror or exc.__class__.__name__, path), file=sys.stderr)
    try:
        eigen = os.stat(temp)  # mtime nach Schliessen und Metadaten
    except OSError as exc:
        _discard(temp)
        return _fail(path, "%s, Original unveraendert" % exc.__class__.__name__)
    eigen_stand = Dateistand(data, eigen.st_mtime_ns, eigen.st_dev, eigen.st_ino)

    try:
        abweichend = _abweichung(path, stand)
    except OSError as exc:
        _discard(temp)
        return _fail(path, "Pruefung vor dem Tausch gescheitert: %s, Original unveraendert"
                     % (exc.strerror or exc.__class__.__name__))
    if abweichend:
        _discard(temp)
        raise SchreibKonflikt(GRUND_KONFLIKT)
    try:
        _tauschen(temp, path)
    except OSError as exc:
        _discard(temp)
        return _fail(path, "Austausch gescheitert: %s, Original unveraendert" % (exc.strerror or exc))
    # Nachpruefung: Unter temp liegt jetzt die verdraengte Fassung.
    try:
        abweichend = _abweichung(temp, stand)
    except OSError as exc:
        return _fail(path, "Nachprüfung gescheitert: %s, verdrängte Fassung gesichert unter %s"
                     % (exc.strerror or exc.__class__.__name__, temp), "bereits getauscht")
    if not abweichend:
        _discard(temp)
        _LETZTER.eigen = eigen_stand  # fuer _link_unter_sperre: eigener Stand inkl. Inode und mtime
        return True
    # Zwischen letzter Pruefung und Tausch kam ein fremder Schreibvorgang: Fremdfassung zuruecktauschen,
    # solange das Ziel noch die eigene unveraenderte Ausgabe ist.
    if unveraendert(path, eigen_stand):
        try:
            _tauschen(temp, path)
        except OSError:
            raise SchreibKonflikt("%s, Fremdfassung gesichert unter %s, Ziel enthaelt die eigene Fassung"
                                  % (GRUND_KONFLIKT, temp)) from None
        if unveraendert(temp, eigen_stand):
            _discard(temp)
            raise SchreibKonflikt("%s, Fremdfassung wiederhergestellt" % GRUND_KONFLIKT)
    raise SchreibKonflikt("%s, weitere Aenderung, Fassung gesichert unter %s" % (GRUND_KONFLIKT, temp))


# --- Sperrliste ---
SPERRE_ENV = "AUTO_LINK_SPERRE"
SPERRE_DEFAULT = "~/.claude/hooks/auto-link-sperre.json"


def sperre_path():
    return os.path.expanduser(os.environ.get(SPERRE_ENV) or SPERRE_DEFAULT)


class SperreUnlesbar(OSError):
    """Die vorhandene Zustandsdatei liess sich nicht lesen (strikter Lademodus schreibender Einstiege)."""


GRUND_SPERRE_UNLESBAR = "Zustandsdatei nicht lesbar"


def _gleiche_kopie(pfad, roh):
    """Nur die juengste regulaere Kopie zaehlt. Im Zweifel erneut sichern."""
    datei = Path(pfad)
    praefix = datei.name + ".kaputt-"
    juengste = None
    try:
        for kopie in datei.parent.iterdir():
            if not kopie.name.startswith(praefix):
                continue
            stand = kopie.lstat()
            if stat.S_ISREG(stand.st_mode):
                # Bei gleicher mtime die Kollisionsnummer -10 nach -9 einordnen.
                rang = (stand.st_mtime_ns, len(kopie.name), kopie.name)
                if juengste is None or rang > juengste[0]:
                    juengste = (rang, kopie, stand.st_size)
        if juengste is not None and juengste[2] == len(roh) and lesestand(juengste[1]).raw == roh:
            return juengste[1]
    except OSError:
        pass
    return None


def _kaputte_sperre_sichern(pfad, roh):
    """Sichert genau die gelesenen Bytes, auch bei gleichem Zeitstempel nie eine Kopie ersetzen."""
    vorhanden = _gleiche_kopie(pfad, roh)
    if vorhanden is not None:
        return vorhanden
    basis = "%s.kaputt-%d" % (pfad, time.time_ns())
    kopie = basis
    nummer = 0
    while True:
        try:
            fd = os.open(kopie, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            nummer += 1
            kopie = "%s-%d" % (basis, nummer)
    try:
        with open(fd, "wb", buffering=0) as fh:
            os.fchmod(fd, 0o600)
            _write_all(fh, roh)
            os.fsync(fd)
    except OSError:
        _discard(kopie)
        raise
    return kopie


def sperre_load(path=None, strikt=False):
    """Liest die Zustandsdatei fehlertolerant: fehlt sie oder ist sie kaputt, ist der Zustand leer.

    strikt (schreibende Einstiege): Nur eine tatsaechlich fehlende Datei gilt als leer; jeder andere
    Lesefehler (PermissionError, EIO, Verzeichnis, ...) loest SperreUnlesbar aus, damit kein Lauf aus
    einem nur scheinbar leeren Zustand gesperrte Links neu setzt oder fremde Eintraege beim
    Veroeffentlichen loescht. Kaputter Inhalt (kein JSON, falsche Struktur) gilt in beiden Modi als leer
    und wird im strikten Modus zuvor gesichert. Ohne Sicherung bricht der Schreibzugriff ab."""
    pfad = path or sperre_path()
    leer = {"version": 1, "notes": {}}
    try:
        with open(pfad, "rb") as fh:
            roh = fh.read()
    except FileNotFoundError:
        return leer
    except OSError as exc:
        if strikt:
            raise SperreUnlesbar(exc.errno, GRUND_SPERRE_UNLESBAR, pfad) from None
        return leer
    try:
        data = json.loads(roh.decode("utf-8"))
        notes = data["notes"]
        if not isinstance(notes, dict):
            raise ValueError
        clean = {}
        for rel, e in notes.items():
            if isinstance(e, dict):
                clean[rel] = {k: [x for x in e.get(k, []) if isinstance(x, str)]
                              if isinstance(e.get(k, []), list) else [] for k in ("gesetzt", "gesperrt")}
        return {"version": 1, "notes": clean}
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        if strikt:
            try:
                kopie = _kaputte_sperre_sichern(pfad, roh)
            except OSError as exc:
                raise SperreUnlesbar(exc.errno, "Sperrdatei nicht sicherbar", pfad) from None
            print("verknuepfen: Warnung, beschädigte Sperrdatei als leer behandelt, Kopie unter %s" % kopie,
                  file=sys.stderr)
        return leer


def _sperre_testgesperrt(path):
    # ASSUMPTION: Unter VERKNUEPFEN_TEST=1 ohne AUTO_LINK_SPERRE wird die echte Zustandsdatei nie
    # geschrieben, weil die bestehenden Tests sie sonst anlegten (Brief: nie anlegen).
    return not path and os.environ.get(TEST_ENV) == "1" and not os.environ.get(SPERRE_ENV)


def _sperre_vorbereiten(state, path=None):
    """Schreibt state vollstaendig (fsync) in eine Temp-Datei im Ordner der Zustandsdatei und gibt ihren
    Pfad zurueck; None, wenn der Ordner nicht beschreibbar ist (oder unter der Testsperre)."""
    if _sperre_testgesperrt(path):
        return None
    path = path or sperre_path()
    tmp = None
    try:
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".sperre-", dir=d)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        return tmp
    except OSError:
        if tmp:
            _discard(tmp)
        return None


def _sperre_veroeffentlichen(tmp, path):
    """Ersetzt die Zustandsdatei atomar durch die vorbereitete Temp-Datei (os.replace). Bei Fehler wird
    die Temp-Datei entfernt und die alte Zustandsdatei bleibt unveraendert."""
    try:
        os.replace(tmp, path)
        return True
    except OSError:
        _discard(tmp)
        return False


def sperre_save(state, path=None):
    """Schreibt atomar (Temp-Datei im selben Ordner, dann os.replace). Gibt True bei Erfolg."""
    if _sperre_testgesperrt(path):
        return False
    path = path or sperre_path()
    tmp = _sperre_vorbereiten(state, path)
    return tmp is not None and _sperre_veroeffentlichen(tmp, path)


def _entry(state, rel):
    return state.setdefault("notes", {}).setdefault(rel, {"gesetzt": [], "gesperrt": []})


def sperre_pruefen(state, rel, linked_now):
    """Jede gesetzte Entitaet, die nicht mehr verlinkt ist, wird gesperrt. Gibt gesperrt[rel]."""
    e = state.get("notes", {}).get(rel)
    if not e:
        return set()
    weg = [x for x in e["gesetzt"] if x not in linked_now]
    if weg:
        e["gesetzt"] = [x for x in e["gesetzt"] if x in linked_now]
        e["gesperrt"] += [x for x in weg if x not in e["gesperrt"]]
    return set(e["gesperrt"])


def sperre_merken(state, rel, neu):
    if not neu:
        return
    e = _entry(state, rel)
    e["gesetzt"] += [x for x in neu if x not in e["gesetzt"]]


SPERRFRIST_ENV = "VERKNUEPFEN_SPERRFRIST"
SPERRFRIST_VORGABE = 10.0  # Sekunden; unter dem Hook-Timeout von 15 s
SPERRFRIST_MAX = 12.0  # Obergrenze: Vault laden (bis ~1 s) plus Frist bleibt unter dem Hook-Timeout von 15 s
SPERRE_PAUSE = 0.05
SPERRE_BELEGT = object()  # Rueckgabe von _sperre_lock: Frist abgelaufen, Sperre gehoert jemand anderem
GRUND_BELEGT = "Sperre belegt (Frist %s s abgelaufen)"


def _sperrfrist():
    """Frist in Sekunden: VERKNUEPFEN_SPERRFRIST (float >= 0, endlich, hoechstens SPERRFRIST_MAX), sonst
    SPERRFRIST_VORGABE. Gibt nie -0.0 zurueck."""
    try:
        wert = float(os.environ[SPERRFRIST_ENV])
    except (KeyError, ValueError):
        return SPERRFRIST_VORGABE
    if not (0 <= wert < float("inf")):  # auch NaN
        return SPERRFRIST_VORGABE
    return max(0.0, min(wert, SPERRFRIST_MAX))


def _sperre_lock(sperre_pfad, frist=None):
    """Oeffnet <Zustandsdatei>.lock und sperrt sie exklusiv (fcntl.flock, LOCK_NB in einer Schleife mit
    SPERRE_PAUSE) hoechstens frist Sekunden lang (None = _sperrfrist(); 0 = ein Versuch). Gibt das Dateihandle (close() gibt frei),
    None, wenn die Lock-Datei sich nicht anlegen oder sperren laesst, oder SPERRE_BELEGT, wenn die
    Frist ablief (Handle ist dann geschlossen)."""
    if not sperre_pfad and os.environ.get(TEST_ENV) == "1" and not os.environ.get(SPERRE_ENV):
        return None  # wie sperre_save: unter der Testsperre nie neben der echten Zustandsdatei anlegen
    if fcntl is None:  # pragma: no cover
        return contextlib.nullcontext()
    pfad = (sperre_pfad or sperre_path()) + ".lock"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(pfad)), exist_ok=True)
        fh = open(pfad, "a")
    except OSError:
        return None
    if frist is None:
        frist = _sperrfrist()
    ende = time.monotonic() + frist
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh  # close() gibt die Sperre frei
        except OSError as e:
            if not (isinstance(e, BlockingIOError) or e.errno in (errno.EWOULDBLOCK, errno.EAGAIN)):
                fh.close()  # EACCES, ENOLCK usw.: nicht belegt, sondern nicht sperrbar
                return None
            rest = ende - time.monotonic()
            if rest > 0:
                time.sleep(min(SPERRE_PAUSE, rest))
            if time.monotonic() >= ende:  # nach Ablauf kein weiterer Versuch
                fh.close()
                return SPERRE_BELEGT


GESCHRIEBEN = "geschrieben"
UNVERAENDERT = "unverändert"
VERWORFEN = "verworfen"
FEHLT = "fehlt"
FEHLER = "fehler"
GRUND_NICHT_SCHREIBBAR = "Zustandsdatei nicht schreibbar"
GRUND_FEHLT = "Notiz nicht im Vault"


@dataclass(frozen=True)
class LinkErgebnis:
    """Ergebnis von link_einzeln.

    status: geschrieben, unverändert, verworfen (gelesener Stand nicht mehr aktuell oder fremder
    Schreibvorgang, Festlegung Lead P4), fehlt (Notiz nicht im Vault) oder fehler (Schreib-, Sperr- oder
    Zustandsfehler). changes: gesetzte Links, nur bei geschrieben. fehler: Grund ohne Notiztext oder
    None. hash: SHA-256 (hex) der tatsaechlich geschriebenen Bytes einschliesslich der urspruenglichen
    Zeilenenden, nur bei geschrieben. gesperrt: True, wenn dieser Lauf eine Entfernung von Hand neu
    erkannt und dauerhaft gespeichert hat."""
    status: str
    changes: list
    fehler: object
    hash: object
    gesperrt: bool


def _sperrgrund(lk, frist):
    return GRUND_BELEGT % ("%g" % frist) if lk is SPERRE_BELEGT else GRUND_NICHT_SCHREIBBAR


def _sperre_berechnen(v, rel, state):
    """Berechnet den Rueckkehrschutz fuer rel in state (wird veraendert) und die neue Fassung.

    Reihenfolge: Vereinigung gesetzt mit verlinkt, sperre_pruefen, link_note, gesetzte Links merken.
    Gibt (neuer Text oder None, changes)."""
    notes = state.setdefault("notes", {})
    # Jeder Lauf (Ruling Lead): aktuell verlinkte Entitaeten, auch von Hand oder vom alten Hook
    # gesetzte, gelten als gesetzt (ausser den gesperrten); entfernt der Nutzer sie spaeter, kommen
    # sie nicht zurueck. Ein Eintrag entsteht nur, wenn etwas darin steht.
    linked = linked_targets(rel, v.texts[rel], v.resolver)
    alt = notes.get(rel, {}).get("gesperrt", [])
    sperre_merken(state, rel, sorted(x for x in linked if x not in alt and x in v.ents))
    gesperrt = sperre_pruefen(state, rel, linked)
    new, changes = link_note(v, rel, gesperrt)
    if new is not None:
        sperre_merken(state, rel, [c["entity"] for c in changes])
    return new, changes


def _ausgabe_bytes(stand, new_text):
    """Die Bytes, die write_note fuer new_text schreibt: \\r\\n, wenn die gelesene Fassung \\r enthielt."""
    return (new_text.replace("\n", "\r\n") if b"\r" in stand.raw else new_text).encode("utf-8")


def _link_unter_sperre(v, rel, state, sperre_pfad, erwartet=None):
    """Gemeinsamer Kern von link_einzeln, CLI und link_and_record. Der Aufrufer haelt die exklusive
    Sperre; v und state sind unter ihr geladen. state wird nur ersetzt, wenn der neue Zustand
    tatsaechlich veroeffentlicht wurde. Jedes Ergebnis ausser geschrieben, unverändert und fehlt steht
    zusaetzlich als eine Zeile auf stderr.

    Ablauf: Nicht verarbeitbare Notizen (ausgeschlossen, instabil, Symlink, unlesbar) vor jeder
    Sperrberechnung ueberspringen. Den erwarteten Stand vor der Berechnung mit dem gelesenen
    vergleichen (Bytes, mtime, Geraet, Inode; abweichend: verworfen). Die Zustandsaenderung nur in einer
    privaten Kopie berechnen. Ohne neuen Link: bei geaendertem Zustand erst die Aktualitaet der Notiz
    pruefen (veraltet: verworfen, nichts gespeichert), dann speichern. Mit neuem Link: neue Zustandsdatei
    vollstaendig vorbereiten (Ordner nicht beschreibbar: Abbruch vor dem Schreiben), Notiz atomar
    tauschen (write_note prueft den Stand), erst danach den Zustand veroeffentlichen. Scheitert das
    Veroeffentlichen, wird die Notiz nur zurueckgesetzt, wenn sie noch unveraendert die eigene Ausgabe
    enthaelt.

    Ohne neuen Link wird die Zustandsdatei erst vollstaendig vorbereitet (fsync) und die Aktualitaet der
    Notiz unmittelbar vor dem atomaren os.replace geprueft. Restfenster (akzeptiert, wie write_note):
    Aendert jemand die Notiz zwischen dieser letzten Pruefung und dem os.replace (ein Systemaufruf),
    gilt die Sperre fuer den gelesenen Stand. Die Zustandsdatei wird strikt geladen (sperre_load mit
    strikt=True): Ist sie vorhanden, aber unlesbar, bricht jeder schreibende Einstieg ohne Aenderung ab."""
    pfad = sperre_pfad or sperre_path()
    if rel not in v.texts:
        return LinkErgebnis(FEHLT, [], GRUND_FEHLT, None, False)
    datei = v.files[rel]
    grund = v.nicht_verarbeitbar.get(rel)
    if grund == "ausgeschlossen":
        return LinkErgebnis(UNVERAENDERT, [], None, None, False)
    if grund or rel not in v.staende:
        grund = grund or "kein Lesestand"
        _fail(datei, grund)
        return LinkErgebnis(VERWORFEN if grund == GRUND_INSTABIL else FEHLER, [], grund, None, False)
    stand = v.staende[rel]
    if erwartet is not None and not _gleich(erwartet, stand):
        _fail(datei, GRUND_KONFLIKT)
        return LinkErgebnis(VERWORFEN, [], GRUND_KONFLIKT, None, False)

    probe = json.loads(json.dumps(state))
    probe.setdefault("notes", {})
    vorher = json.dumps(probe, sort_keys=True)
    gesperrt_vorher = set(probe["notes"].get(rel, {}).get("gesperrt", []))
    new, changes = _sperre_berechnen(v, rel, probe)
    neu_gesperrt = bool(set(probe["notes"].get(rel, {}).get("gesperrt", [])) - gesperrt_vorher)

    def uebernehmen():
        state.clear()
        state.update(probe)

    if new is None:
        if json.dumps(probe, sort_keys=True) == vorher:
            return LinkErgebnis(UNVERAENDERT, [], None, None, False)
        # Erst vollstaendig vorbereiten (fsync), dann unmittelbar vor dem atomaren Veroeffentlichen die
        # Aktualitaet pruefen: Ist der gelesene Stand veraltet, wuerde eine Sperre fuer einen nur
        # vermeintlich entfernten Link entstehen (Fix-Runde 1, I1).
        tmp = _sperre_vorbereiten(probe, sperre_pfad)
        if tmp is None:
            _fail(pfad, GRUND_NICHT_SCHREIBBAR)
            return LinkErgebnis(FEHLER, [], GRUND_NICHT_SCHREIBBAR, None, False)
        if not unveraendert(datei, stand):
            _discard(tmp)
            _fail(datei, GRUND_KONFLIKT)
            return LinkErgebnis(VERWORFEN, [], GRUND_KONFLIKT, None, False)
        if not _sperre_veroeffentlichen(tmp, pfad):
            _discard(tmp)
            _fail(pfad, GRUND_NICHT_SCHREIBBAR)
            return LinkErgebnis(FEHLER, [], GRUND_NICHT_SCHREIBBAR, None, False)
        uebernehmen()
        return LinkErgebnis(UNVERAENDERT, [], None, None, neu_gesperrt)

    tmp = _sperre_vorbereiten(probe, sperre_pfad)
    if tmp is None:
        _fail(rel, GRUND_NICHT_SCHREIBBAR)
        return LinkErgebnis(FEHLER, [], GRUND_NICHT_SCHREIBBAR, None, False)
    _LETZTER.grund = None
    _LETZTER.eigen = None
    try:
        ok = write_note(datei, v.texts[rel], new, stand)
    except SchreibKonflikt as exc:
        _discard(tmp)
        # Festlegung Lead P4: Konflikt ist kein Schreibfehler; eigener Status fuer getrennte Logkategorien.
        _fail(datei, str(exc))
        return LinkErgebnis(VERWORFEN, [], str(exc), None, False)
    except BaseException:
        _discard(tmp)
        raise
    if not ok:
        _discard(tmp)
        return LinkErgebnis(FEHLER, [], _LETZTER.grund or "nicht geschrieben", None, False)
    data = _ausgabe_bytes(stand, new)
    # Eigener Stand aus write_note (Bytes, mtime, Geraet, Inode der getauschten Temp-Datei), nicht neu
    # gelesen: Ein Ersatz mit gleichen Bytes (neue Inode, Obsidian) gilt nie als eigene Ausgabe (C2).
    eigen = getattr(_LETZTER, "eigen", None)
    if not _sperre_veroeffentlichen(tmp, pfad):
        _discard(tmp)  # nie eine halbe Zustandsdatei liegen lassen
        zurueck, konflikt = False, None
        if eigen is not None and unveraendert(datei, eigen):
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    zurueck = write_note(datei, new, v.texts[rel], eigen)
            except SchreibKonflikt as exc:
                konflikt = str(exc)  # enthaelt ggf. den Sicherungspfad der verdraengten Fassung (I2)
        if zurueck:
            zustand = "auf Ausgangsfassung zurückgesetzt"
        elif konflikt:
            zustand = "nicht zurückgesetzt (%s)" % konflikt
        else:
            zustand = "nicht zurückgesetzt (seit dem Schreiben geändert oder nicht schreibbar)"
        grund = "Zustandsdatei nicht veröffentlicht, Notiz %s" % zustand
        print("verknuepfen: Fehler (%s): %s" % (grund, datei), file=sys.stderr)
        return LinkErgebnis(FEHLER, [], grund, None, False)
    uebernehmen()
    return LinkErgebnis(GESCHRIEBEN, changes, None, hashlib.sha256(data).hexdigest(), neu_gesperrt)


def link_einzeln(vault, rel, sperre_pfad=None, erwartet=None):
    """Verlinkt eine Notiz (rel relativ zum Vault) unter der exklusiven Sperre der Zustandsdatei.

    Einstieg fuer Hook, Waechter und link_and_record. Ausgeschlossene Pfade (is_source) enden ohne Sperre
    und ohne Inhaltszugriff als unverändert. Sonst wird erst die Sperre erworben (Frist _sperrfrist()),
    dann der Vault und die Zustandsdatei geladen; belegte oder nicht anlegbare Sperre: fehler, der Vault
    wird nicht geladen. erwartet ist ein vorab gelesener Dateistand (Waechter); weicht der unter der
    Sperre gelesene ab, ist das Ergebnis verworfen. Ablauf im Einzelnen: _link_unter_sperre."""
    rel = vl.nfc(rel)
    if not is_source(rel):
        return LinkErgebnis(UNVERAENDERT, [], None, None, False)
    frist = _sperrfrist()
    lk = _sperre_lock(sperre_pfad, frist)
    if lk is None or lk is SPERRE_BELEGT:
        grund = _sperrgrund(lk, frist)
        _fail(sperre_pfad or sperre_path(), grund)
        return LinkErgebnis(FEHLER, [], grund, None, False)
    with lk:
        try:
            state = sperre_load(sperre_pfad, strikt=True)
        except SperreUnlesbar:
            _fail(sperre_pfad or sperre_path(), GRUND_SPERRE_UNLESBAR)
            return LinkErgebnis(FEHLER, [], GRUND_SPERRE_UNLESBAR, None, False)
        v = load_vault(vault)
        return _link_unter_sperre(v, rel, state, sperre_pfad, erwartet)


def _als_tupel(erg):
    """LinkErgebnis -> (geschrieben, changes, fehler) wie bisher bei link_and_record."""
    if erg.status == GESCHRIEBEN:
        return True, erg.changes, None
    if erg.status == UNVERAENDERT:
        return False, [], None
    if erg.status == VERWORFEN:
        return False, [], GRUND_KONFLIKT
    if erg.fehler and erg.fehler.startswith("nicht geschrieben"):
        return False, [], "nicht geschrieben"
    return False, [], erg.fehler or "nicht geschrieben"


def link_and_record(v, rel, state, sperre_pfad, dry_run):
    """Bestehende Schnittstelle fuer Vorschau und Bestandsaufrufer. Gibt (geschrieben, changes, fehler).

    Trockenlauf: keine Sperre, state wie uebergeben, nichts geschrieben. Schreibender Lauf: Unter der
    exklusiven Sperre werden Vault und Zustand neu geladen (state wird ersetzt); der vorab geladene Stand
    v.staende[rel] dient nur als Erwartung (abweichend: verworfen). Ablauf wie link_einzeln
    (_link_unter_sperre). Laesst sich die Lock-Datei nicht anlegen oder ist sie nach der Frist
    (_sperrfrist(), Vorgabe 10 s, hoechstens 12 s) noch belegt, ist das immer ein Fehler ("Zustandsdatei
    nicht schreibbar" bzw. "Sperre belegt (Frist N s abgelaufen)"), ohne Berechnung aus dem vorab
    geladenen Vault. Unlesbare vorhandene Zustandsdatei: "Zustandsdatei nicht lesbar"."""
    # Ohne Lesestand nur kein echter Lauf: lint baut fuer die Vorschau einen Vault ohne staende.
    grund = v.nicht_verarbeitbar.get(rel) or (None if dry_run or rel in v.staende else "kein Lesestand")
    if grund:
        # Vor jeder Sperrberechnung: leerer oder ungepruefter Text darf nie als echter Inhalt gelten
        # (sonst wanderten vorhandene Links nach "gesperrt"). Ausgeschlossene still, sonst eine Zeile.
        if grund == "ausgeschlossen" or dry_run:
            return False, [], None
        _fail(v.files[rel], grund)
        return False, [], "nicht geschrieben"
    if dry_run:
        return _link_and_record(v, rel, state)
    frist = _sperrfrist()
    lk = _sperre_lock(sperre_pfad, frist)
    if lk is None or lk is SPERRE_BELEGT:
        # Fix-Runde 1 (I3): Der vorab geladene Vault ist nur Erwartung; ohne Sperre wird daraus nichts
        # berechnet. Belegte oder nicht anlegbare Sperre ist immer ein Fehler, nie "nichts zu tun".
        grund = _sperrgrund(lk, frist)
        _fail(rel, grund)
        return False, [], grund
    with lk:
        try:
            frisch = sperre_load(sperre_pfad, strikt=True)
        except SperreUnlesbar:
            _fail(sperre_pfad or sperre_path(), GRUND_SPERRE_UNLESBAR)
            return False, [], GRUND_SPERRE_UNLESBAR
        frisch_v = load_vault(v.root)
        state.clear()
        state.update(frisch)
        erg = _link_unter_sperre(frisch_v, rel, state, sperre_pfad, erwartet=v.staende[rel])
    if erg.status == FEHLT:
        _fail(v.files[rel], GRUND_FEHLT)
    return _als_tupel(erg)


def _link_and_record(v, rel, state):
    """Trockenlauf ohne Sperre: berechnet in state (wird veraendert), schreibt und speichert nie.
    Gibt (False, changes, None)."""
    _new, changes = _sperre_berechnen(v, rel, state)
    return False, changes, None


def sperre_umbenennen(alt, neu, sperre_pfad=None):
    """Uebertraegt den Sperreintrag von alt auf neu unter der exklusiven Sperre der Zustandsdatei.

    Liest den aktuellen Stand unter der Sperre. Fehlt ein Eintrag fuer alt oder ist alt gleich neu, ist
    das ein erfolgreicher Leerlauf ohne Speichern. Hat neu schon einen Eintrag, werden beide Listen
    vereinigt (erst die von neu, dann die von alt, ohne Dubletten); was gesperrt ist, faellt aus gesetzt
    (gesperrt hat Vorrang). Belegte oder nicht anlegbare Sperre, unlesbare vorhandene Zustandsdatei
    oder Speicherfehler: False, die Zustandsdatei bleibt unveraendert und der alte Eintrag erhalten."""
    if alt == neu:
        return True
    lk = _sperre_lock(sperre_pfad)
    if lk is None or lk is SPERRE_BELEGT:
        return False
    with lk:
        try:
            state = sperre_load(sperre_pfad, strikt=True)
        except SperreUnlesbar:
            return False
        notes = state["notes"]
        if alt not in notes:
            return True
        quelle = notes.pop(alt)
        ziel = notes.get(neu, {"gesetzt": [], "gesperrt": []})
        gesperrt = list(dict.fromkeys(ziel["gesperrt"] + quelle["gesperrt"]))
        gesetzt = [x for x in dict.fromkeys(ziel["gesetzt"] + quelle["gesetzt"]) if x not in gesperrt]
        notes[neu] = {"gesetzt": gesetzt, "gesperrt": gesperrt}
        return sperre_save(state, sperre_pfad)


LOG_ENV = "AUTO_LINK_LOG"
LOG_DEFAULT = "~/.claude/hooks/auto-link.log"


def link_log(rel, ergebnis, pfad=None):
    """Schreibt die Logzeilen eines LinkErgebnis wie bisher der Hook (AUTO_LINK_LOG, Vorgabe
    ~/.claude/hooks/auto-link.log): gesetzte Links, von Hand entfernte Links ("gesperrt"), Verworfen und
    Fehler als getrennte Kategorien. unverändert ohne neue Sperre und fehlt bleiben still. Nie
    Notiztext, nur Pfad, Links und Grund. Unter VERKNUEPFEN_TEST=1 ohne pfad und ohne AUTO_LINK_LOG
    wird nie ins echte Log geschrieben. Wirft nie."""
    zeilen = []
    if ergebnis.status == GESCHRIEBEN:
        zeilen.append("%s: %d Links (%s)" % (rel, len(ergebnis.changes),
                                             ", ".join(c["link"] for c in ergebnis.changes)))
    if ergebnis.status in (GESCHRIEBEN, UNVERAENDERT) and ergebnis.gesperrt:
        zeilen.append("%s: Link von Hand entfernt, gesperrt" % rel)
    if ergebnis.status == VERWORFEN:
        zeilen.append("Verworfen %s: %s" % (rel, ergebnis.fehler or GRUND_KONFLIKT))
    if ergebnis.status == FEHLER:
        zeilen.append("Fehler %s: %s" % (rel, ergebnis.fehler or "unbekannt"))
    if not zeilen:
        return
    if not pfad and os.environ.get(TEST_ENV) == "1" and not os.environ.get(LOG_ENV):
        return
    try:
        ziel = os.path.expanduser(pfad or os.environ.get(LOG_ENV) or LOG_DEFAULT)
        stempel = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(ziel, "a", encoding="utf-8") as fh:
            for z in zeilen:
                fh.write("%s %s\n" % (stempel, " ".join(str(z).split())))
    except Exception:
        pass


def quellen(v):
    """Alle Quellnotizen fuer `link --alle` und vorschau, in Vault-Reihenfolge; einzige Stelle der Auswahl."""
    return [rel for rel in v.texts if is_source(rel)]


def vorschau(v):
    """Was `link --alle --dry-run` setzen wuerde: [{"note", "entity", "name", "line", "link"}], in der
    Reihenfolge von cmd_link. Liest die Sperrliste, schreibt nichts. Lint L1 zaehlt damit, damit beide
    dieselbe Regel haben und sie nur hier steht."""
    state = sperre_load()
    out = []
    for rel in quellen(v):
        _ok, changes, _f = link_and_record(v, rel, state, None, True)
        out += [{"note": rel, **c} for c in changes]
    return out


# --- Kandidaten (Schritt 2) ---
_CAP = r"[A-ZÄÖÜ][\w&-]*"
SUFFIX = r"(?:GmbH|AG|UG|KG|SE|e\.V\.|Inc\.|Ltd\.)"
FIRMA = re.compile(r"(?<![\w-])((?:%s[ \t]+){0,3}%s)[ \t]+%s(?!\w)" % (_CAP, _CAP, SUFFIX))
# Titelkette ("Herr Dr. X", "Prof. Dr. X"): alle Titel gehoeren nicht zum Namen, "Dr"/"Prof" ist nie der Name.
PERSON = re.compile(r"(?<![\w-])(?:(?:Herr|Frau|Dr\.|Prof\.)[ \t]+)+(?!(?:Dr|Prof)\b)(%s(?:[ \t]+%s)?)(?![\w-])"
                    % (_CAP, _CAP))
WERKZEUG = re.compile(r"(?<![\w-])(?=[A-Za-z0-9]*[a-z][A-Z])[A-Za-z][A-Za-z0-9]{3,}(?![\w-])")


# ASSUMPTION: Fuehrende Artikel und Fuellwoerter gehoeren nicht zum Firmennamen, weil ein Satzanfang
# ("Die Tau GmbH") sonst jede Schreibweise einzeln zaehlt und die Haeufung verhindert.
FUELLWOERTER = {"der", "die", "das", "dem", "den", "des", "ein", "eine", "einer", "einen", "und", "oder", "mit",
                "von", "bei", "fuer", "für", "im", "am", "zur", "zum", "wir", "auch", "dann", "als", "the", "a", "an"}


def _firma_name(m):
    woerter = m.group(1).split()
    while woerter and woerter[0].casefold() in FUELLWOERTER:
        woerter.pop(0)
    if not woerter:  # "Eine GmbH", "Die AG": nur ein Artikel vor der Rechtsform
        return None
    return " ".join(woerter) + " " + m.group(0).split()[-1]


def _treffer(masked):
    for m in FIRMA.finditer(masked):
        name = _firma_name(m)
        if name:
            yield "firma", name
    for m in PERSON.finditer(masked):
        yield "person", m.group(1)
    for m in WERKZEUG.finditer(masked):
        if m.group(0) != "GmbH":  # Rechtsform, kein Werkzeug
            yield "werkzeug", m.group(0)


def kandidaten(v, minimum=2, notizen=None):
    """Namen, die in mindestens `minimum` Quellnotizen vorkommen und wie Person, Firma oder Werkzeug
    aussehen, aber keine Entitaet sind. Nur Vorschlag, legt nie etwas an."""
    vorhanden = set()
    for e in v.ents.values():
        for n in e["names"]:
            vorhanden.add(vl.name_key(n))
        vorhanden.add(vl.name_key(e["title"]))
    gesehen = {}  # (art, key) -> {"name": Schreibweise, "notizen": []}
    nur = set(notizen) if notizen is not None else None
    for rel in sorted(v.texts):
        if not is_source(rel):
            continue
        dienst = is_dienst(rel)
        for art, name in _treffer(mask(v.texts[rel])):
            if art == "person" and dienst:
                continue
            k = vl.name_key(name)
            if k in vorhanden:
                continue
            if art == "firma":
                # ASSUMPTION: Eine Firma ohne Rechtsform-Zusatz gilt als vorhanden, weil Entitaeten
                # meist ohne Zusatz heissen ("Rho" fuer "Rho GmbH").
                if vl.name_key(re.sub(r"[ \t]+%s$" % SUFFIX, "", name)) in vorhanden:
                    continue
            d = gesehen.setdefault((art, k), {"name": name, "notizen": []})
            if rel not in d["notizen"]:
                d["notizen"].append(rel)
    # Die Zaehlung bleibt vault-weit; `notizen` (Filter) waehlt nur, welche Kandidaten gezeigt werden.
    res = [{"name": d["name"], "art": art, "notizen": len(d["notizen"]), "beispiele": d["notizen"][:2],
            "alle_notizen": d["notizen"]}
           for (art, _), d in gesehen.items()
           if len(d["notizen"]) >= minimum and (nur is None or nur & set(d["notizen"]))]
    res.sort(key=lambda r: (-r["notizen"], r["name"]))
    return res


def cmd_kandidaten(a):
    vault = os.path.expanduser(a.vault)
    if not os.path.isdir(vault):
        print("Vault nicht gefunden: %s" % vault, file=sys.stderr)
        return 2
    vl.platzhalter_laden(vault, vl.icloud_frist())
    v = load_vault(vault)
    code, nur = 0, None
    if a.notiz:
        nur = []
        for n in a.notiz:
            r = _rel(v, n)
            if r is None:
                print("Notiz nicht im Vault: %s" % n, file=sys.stderr)
                code = 1
            elif r not in nur:
                nur.append(r)
    res = kandidaten(v, a.min, nur)
    for r in res[:29]:
        print("%-9s %-32s %d Notizen  %s" % (r["art"], r["name"], r["notizen"], r["beispiele"][0]))
    if len(res) > 29:
        print("... und %d weitere (siehe --json)" % (len(res) - 29))
    elif not res:
        print("Keine Kandidaten.")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1)
    return code


# --- CLI ---
def _rel(v, note):
    p = os.path.expanduser(note)
    if os.path.isabs(p):
        r = os.path.relpath(os.path.realpath(p), os.path.realpath(v.root))
        if r == ".." or r.startswith(".." + os.sep):
            return None
        p = r
    # ./a, a//b, a/./b, a/x/../b; ein Pfad aus dem Vault (../x) steht nie in v.texts, ergibt also None
    rel = posixpath.normpath(vl.nfc(p.replace(os.sep, "/")))
    return rel if rel in v.texts else None


def cmd_link(a):
    vault = os.path.expanduser(a.vault)
    if not os.path.isdir(vault):
        print("Vault nicht gefunden: %s" % vault, file=sys.stderr)
        return 2
    if bool(a.notes) == bool(a.alle):
        print("Entweder NOTIZ... oder --alle angeben.", file=sys.stderr)
        return 2
    if a.alle:
        # ASSUMPTION: Nur bei --alle vorab laden; einzelne Notizen kommen vom Hook mit 15 s Frist.
        vl.platzhalter_laden(vault, vl.icloud_frist())
    if a.dry_run:
        return _cmd_link_lauf(a, vault)
    # Schreibend: erst die Sperre, dann den Vault laden; alle genannten Notizen in einem gesperrten Lauf.
    frist = _sperrfrist()
    lk = _sperre_lock(None, frist)
    if lk is None or lk is SPERRE_BELEGT:
        _fail(sperre_path(), _sperrgrund(lk, frist))
        return 1
    with lk:
        return _cmd_link_lauf(a, vault)


def _cmd_link_lauf(a, vault):
    """Laedt den Vault und verlinkt; schreibend haelt der Aufrufer die Sperre."""
    v = load_vault(vault)
    code = 0
    if a.alle:
        rels = quellen(v)
    else:
        rels = []
        for n in a.notes:
            r = _rel(v, n)
            if r is None:
                print("Notiz nicht im Vault: %s" % n, file=sys.stderr)
                code = 1
            elif r not in rels:
                rels.append(r)
    report, not_written, n_links, n_notes = [], [], 0, 0
    if a.dry_run:
        state = sperre_load()
    else:
        try:
            state = sperre_load(strikt=True)
        except SperreUnlesbar:
            _fail(sperre_path(), GRUND_SPERRE_UNLESBAR)
            return 1
    for rel in rels:
        if a.dry_run:
            ok, changes, fehler = link_and_record(v, rel, state, None, True)
        else:
            ok, changes, fehler = _als_tupel(_link_unter_sperre(v, rel, state, None))
        if fehler:
            not_written.append(rel)  # Grund steht schon auf stderr
            continue
        if not changes:
            continue
        n_notes += 1
        n_links += len(changes)
        for c in changes:
            print("%s:%d %s" % (rel, c["line"], c["link"]))
            report.append({"note": rel, **c})
    print("%d Links in %d Notizen" % (n_links, n_notes))
    if not_written:
        # ASSUMPTION: Nicht geschriebene Notizen aendern den Exitcode nicht (0), weil der Lauf weitergeht
        # und der Hook (Task 2) nie blockieren darf; sie stehen auf stderr und im JSON.
        print("%d Notizen nicht geschrieben" % len(not_written), file=sys.stderr)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"vault": v.root, "dry_run": a.dry_run, "links": n_links, "notes": n_notes,
                       "changes": report, "not_written": not_written}, fh, ensure_ascii=False, indent=1)
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description="Verlinkt Erwaehnungen von Entitaeten im Vault.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lk = sub.add_parser("link", help="Erwaehnungen verlinken")
    lk.add_argument("--vault", default=None, help="Vorgabe: Einstellung vault")
    lk.add_argument("--dry-run", action="store_true",
                    help="keine Notizen ändern. --json schreibt den Bericht trotzdem.")
    lk.add_argument("--json", help="Aenderungen als JSON in diese Datei")
    lk.add_argument("--alle", action="store_true", help="alle Quellen im Vault")
    lk.add_argument("notes", nargs="*", metavar="NOTIZ", help="absolut oder relativ zum Vault")
    kd = sub.add_parser("kandidaten", help="neue Entitaeten vorschlagen (nur melden)")
    kd.add_argument("--vault", default=None, help="Vorgabe: Einstellung vault")
    kd.add_argument("--min", type=int, default=2, help="mindestens so viele Notizen")
    kd.add_argument("--notiz", nargs="+", action="extend", metavar="NOTIZ", help="nur Kandidaten dieser Notizen")
    kd.add_argument("--json", help="Kandidaten als JSON in diese Datei")
    nbr = sub.add_parser("nachbarn", help="semantische Nachbarn vorschlagen (nur melden, qmd)")
    nbr.add_argument("--vault", default=None, help="Vorgabe: Einstellung vault")
    nbr.add_argument("--json", help="Nachbarn als JSON in diese Datei")
    nbr.add_argument("--mit-verlinkten", action="store_true", help="auch bereits verlinkte Nachbarn, mit Status")
    nbr.add_argument("note", metavar="NOTIZ", help="absolut oder relativ zum Vault")
    bl = sub.add_parser("belege", help="Nachbarprotokoll auswerten (nur lesen, keine qmd-Abfrage)")
    bl.add_argument("--vault", default=None, help="Vorgabe: Einstellung vault")
    bl.add_argument("--seit", default=None, metavar="YYYY-MM-DD", help="nur Beobachtungen ab diesem Tag (lokale Zeit)")
    bl.add_argument("--alle", action="store_true", help="auch inzwischen verlinkte Paare")
    ix = sub.add_parser("index", help="qmd-Konfiguration schreiben, Index bauen und pruefen (qmd, lokal)")
    ix.add_argument("--vault", default=None, help="Vorgabe: Einstellung vault")
    ix.add_argument("--ohne-platzhalter", action="store_true",
                    help="iCloud-Platzhalter nicht vorab laden (Vault-Waechter, Festlegung P8)")
    a = ap.parse_args(argv)
    try:
        vorab_pruefen()
        a.vault = vl.vault_waehlen(a.vault)
    except vl.EinstellungsFehler as ex:
        print(ex, file=sys.stderr)
        return 2
    if a.cmd == "index":
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import nachbarn  # erst hier: nachbarn importiert verknuepfen
        if not a.ohne_platzhalter:
            vl.platzhalter_laden(a.vault, vl.icloud_frist())  # qmd liest den ganzen Vault
        return nachbarn.cmd_index(a)
    if a.cmd == "nachbarn":
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python3 -I kennt das Skriptverzeichnis nicht
        import nachbarn  # erst hier: nachbarn importiert verknuepfen
        return nachbarn.cmd_nachbarn(a)
    if a.cmd == "belege":
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import belege  # erst hier: belege importiert nachbarn und verknuepfen
        return belege.cmd_belege(a)
    if a.cmd == "kandidaten":
        return cmd_kandidaten(a)
    if a.cmd == "link":
        return cmd_link(a)
    return 2


if __name__ == "__main__":
    sys.exit(main())
