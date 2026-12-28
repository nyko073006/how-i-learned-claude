#!/usr/bin/env python3
"""Beweist, dass neue Tests den Fix wirklich pruefen: mit Fix gruen, ohne Fix rot.

Aufruf: ohne_fix.py [-b BASIS] [-t REGEX] [--frist SEKUNDEN] -- <Testbefehl>
Beide Laeufe finden in eigenen Wegwerf-Worktrees statt, das Repo bleibt unberuehrt.
Ausnahme: node_modules, .venv und venv sind verlinkt. Der Testlauf schreibt dort ins Original. Fuehrt ein
Link darin zurueck ins Repo (npm-Workspace, editierbar installiertes Paket), testet er den Code des Originals:
Dann ist WERTLOS nicht verlaesslich, und "uv run" kann die venv auf den geloeschten Worktree verbiegen.

Exit 0  Tests fallen ohne den Fix, sie sichern ihn ab.
Exit 1  Tests bleiben ohne den Fix gruen, sie beweisen nichts.
Exit 2  Nicht beurteilbar (Aufruf, Einrichtung, Frist, mit Fix schon rot).
Exit 3  Ohne Fix rot, aber wohl nur wegen Compile- oder Importfehler,
        weil eine Datei des Fix fehlt, oder es liefen keine Tests.
"""
import argparse, contextlib, os, re, shutil, signal, subprocess, sys, tempfile
from pathlib import Path

TESTS = (r"(^|/)(tests?|__tests__|__snapshots__|specs?)/|(^|/)[\w-]*Tests/|(^|/)(test_[^/]+|conftest\.py)$"
         r"|[._-](test|spec)\.[^/]+$|[a-z0-9]Tests?\.(swift|kt|java|cs)$")
KEIN_ROT = (r"(?m)^(E +)?[\w.]*(ImportError|ModuleNotFoundError|SyntaxError|IndentationError|TabError|NameError|ReferenceError)\b"
            r"|module '[^']+' has no attribute|Cannot find module|Failed to resolve import|is not a function|error TS\d+"
            r"|cannot find .* in scope|has no member|error\[E\d+\]|undefined: |Parse Error:|error: (cannot find symbol|package \S+ does not exist)|[Uu]nresolved reference"
            r"|no tests ran|NO TESTS RAN|No test files found|no test files"
            r"|No rule to make target|[Nn]o makefile found|Missing script:|could not find `Cargo\.toml`|go\.mod file not found|cannot find main module"
            r"|ERR_PNPM_NO_IMPORTER_MANIFEST_FOUND|\.swift:\d+:\d+: error:")
FEHLT = r"(?i)no such file|not a directory|ENOENT|ENOTDIR|NoSuchFile|FileNotFound|can't open|couldn.t be opened"
SIGNALE = {signal.SIGTERM, signal.SIGINT}
ABHAENGIG = ("node_modules", ".venv", "venv")


def git(ordner, *args, pruefen=True):
    p = subprocess.run(["git", "-C", str(ordner), "-c", "core.hooksPath=/dev/null", *args], capture_output=True)
    if pruefen and p.returncode:
        raise RuntimeError(f"git {args[0]}: {p.stderr.decode(errors='replace').strip()}")
    return p.stdout.decode(errors="surrogateescape") if p.returncode == 0 else ""


def basis_finden(repo, wunsch):
    haupt = git(repo, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD", pruefen=False).strip()
    for ref in [wunsch] if wunsch else [haupt, "main", "master"]:
        if ref and git(repo, "rev-parse", "-q", "--verify", ref + "^{commit}", pruefen=False):
            return git(repo, "merge-base", ref, "HEAD").strip()
    raise RuntimeError("keine Basis gefunden, bitte -b angeben")


def umgebung_saeubern():
    """Ein Git-Hook reicht GIT_INDEX_FILE, GIT_DIR und andere weiter. Damit schriebe das Skript ins Original."""
    for name in git(".", "rev-parse", "--local-env-vars").split():
        if not name.startswith("GIT_CONFIG"):
            os.environ.pop(name, None)


def liegt(wurzel, name):
    """Gibt es den Pfad wirklich unter wurzel, also nicht nur ueber einen verlinkten Ordner?"""
    return os.path.lexists(wurzel / name) and not any((wurzel / o).is_symlink() for o in Path(name).parents)


def ordner(pfad):
    return pfad.is_dir() and not pfad.is_symlink()


def uebertrage(repo, ziel, dateien):
    """Bringt die Dateien in ziel auf den Stand von repo, auch wenn aus einer Datei ein Ordner wurde oder umgekehrt."""
    for name in dateien:
        alt, neu = repo / name, ziel / name
        if liegt(repo, name) and ordner(alt) and ((alt / ".git").exists() or not any(alt.iterdir()) or ordner(neu)):
            raise RuntimeError(f"{name} ist ein Submodul, ein eigenes Repo oder ein leerer Ordner, das geht hier nicht")
        if liegt(ziel, name):
            shutil.rmtree(neu) if ordner(neu) else neu.unlink()
        if liegt(repo, name) and not ordner(alt):
            for oben in reversed(Path(name).parents):
                if (ziel / oben).is_symlink() or (ziel / oben).is_file():
                    (ziel / oben).unlink()
            neu.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(alt, neu, follow_symlinks=False)


def links_umbiegen(repo, ziel, dateien):
    """Absolute Links ins Original zeigen danach auf dieselbe Stelle im Wegwerf-Worktree."""
    im_index = [z.split("\t", 1)[1] for z in git(ziel, "ls-files", "-s", "-z").split("\0") if z.startswith("120000")]
    for name in {*im_index, *dateien}:
        link = ziel / name
        if liegt(ziel, name) and link.is_symlink() and os.path.isabs(os.readlink(link)):
            echt = Path(os.path.realpath(link))
            for oben in (echt, *echt.parents):  # samefile: macOS unterscheidet Gross- und Kleinschreibung meist nicht
                if oben.exists() and oben.samefile(repo):
                    link.unlink()
                    link.symlink_to(ziel / echt.relative_to(oben))
                    break


def fehlt_ohne_fix(repo, basis, fix, aus):
    """Nennt die Ausgabe eine Datei als fehlend, die erst der Fix mitbringt? Dann fiel nicht der Test, sondern die Einrichtung."""
    def mit_ordnern(namen):
        return {str(p) for n in namen for p in (Path(n), *Path(n).parents)}
    neu = mit_ordnern(n for n in fix if liegt(repo, n)) - mit_ordnern(git(repo, "ls-tree", "-r", "-z", "--name-only", basis).split("\0"))
    # Weg faellt, was keine Datei des Fix nennt: der Wortlaut der Meldung und absolute Pfade ausserhalb des Wegwerf-Worktrees.
    egal = r"(?i:no such file or directory|not a directory)|(?<![\w.~/-])/(?!\S*test-ohne-fix-)[^'\"\s]*"
    zeilen = [re.sub(egal, "", z) for z in aus.splitlines() if re.search(FEHLT, z)]
    for p in map(Path, neu):  # Nennt die Zeile einen Ordner vor dem Namen, muss er passen: aus/x.json ist nicht vorlagen/x.json
        ordnername = re.escape(p.parent.name) or r"test-ohne-fix-\w+"
        ueber = rf"\.\.?|{ordnername}"
        muster = rf"((?<![\w./-])|(?<![\w.-])({ueber})/){re.escape(p.name)}(?![\w-]|\.\w)"
        if any(re.search(muster, z) for z in zeilen):
            return True
    return False


def lauf(repo, unter, basis, dateien, befehl, frist):
    """Legt die Dateien auf die Basis und startet den Befehl. Liefert (Exit-Code, Ausgabe)."""
    ziel, p = Path(tempfile.mkdtemp(prefix="test-ohne-fix-")).resolve(), None
    try:
        git(repo, "worktree", "add", "--detach", "-q", str(ziel), basis)
        uebertrage(repo, ziel, dateien)
        links_umbiegen(repo, ziel, dateien)
        for ort in {Path("."), unter}:
            for dep in ABHAENGIG:
                if (repo / ort / dep).is_dir() and (ziel / ort).is_dir() and not os.path.lexists(ziel / ort / dep):
                    (ziel / ort / dep).symlink_to(repo / ort / dep)
        umgebung = {**os.environ, "PWD": str(ziel / unter)}  # PWD zeigte sonst auf das Original
        umgebung.pop("OLDPWD", None)
        p = subprocess.Popen(befehl, cwd=ziel / unter, env=umgebung, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        aus = p.communicate(timeout=frist)[0]
        return p.returncode, aus.decode(errors="replace")
    finally:
        signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALE)  # ein weiteres Signal darf das Aufraeumen nicht abbrechen
        if p:
            with contextlib.suppress(OSError):  # Gruppe schon leer
                os.killpg(p.pid, signal.SIGKILL)
        git(repo, "worktree", "remove", "--force", str(ziel), pruefen=False)
        shutil.rmtree(ziel, ignore_errors=True)
        signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALE)


def pruefe(a):
    umgebung_saeubern()
    repo = Path(git(".", "rev-parse", "--show-toplevel").rstrip("\n")).resolve()
    basis = basis_finden(repo, a.basis)
    roh = git(repo, "diff", "--no-renames", "--name-only", "-z", basis) + git(repo, "ls-files", "-o", "--exclude-standard", "-z")
    alle = sorted({n for n in roh.split("\0") if n})
    tests = [n for n in alle if re.search(a.tests, n)]
    if not tests or len(tests) == len(alle):
        raise RuntimeError(f"{len(alle)} Dateien geaendert, davon {len(tests)} Tests: Es braucht Tests und einen Fix (sonst -b oder -t)")
    print(f"Basis {basis[:9]} | Tests: {', '.join(tests)} | Fix: {', '.join(n for n in alle if n not in tests)}", flush=True)
    for titel, dateien in (("mit Fix", alle), ("ohne Fix", tests)):
        code, aus = lauf(repo, Path.cwd().resolve().relative_to(repo), basis, dateien, a.befehl, a.frist)
        print(f"--- {titel}: Exit {code}\n" + "\n".join(aus.splitlines()[-15:]))
        if titel == "mit Fix" and code:
            raise RuntimeError("Tests sind schon mit Fix rot")
    if code == 0:
        return 1, "WERTLOS: Tests bleiben ohne den Fix gruen."
    if code < 0 or code in (126, 127):
        raise RuntimeError(f"Testbefehl lief ohne Fix nicht durch (Exit {code})")
    if re.search(KEIN_ROT, aus) or fehlt_ohne_fix(repo, basis, [n for n in alle if n not in tests], aus):
        return 3, "UNKLAR: ohne Fix rot, aber wohl Compile- oder Importfehler, eine fehlende Datei oder kein Testlauf. Stub anlegen oder Ausgabe lesen."
    return 0, "GUT: Tests fallen ohne den Fix."


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-b", "--basis")
    p.add_argument("-t", "--tests", default=TESTS, help="Regex fuer Testdateien")
    p.add_argument("--frist", type=float, default=900, help="Sekunden je Lauf")
    p.add_argument("befehl", nargs="+", help="Testbefehl nach --")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(2))
    try:
        code, text = pruefe(p.parse_args())
    except Exception as e:  # Ein eigener Fehler darf nie wie "WERTLOS" (Exit 1) aussehen.
        code, text = 2, f"NICHT BEURTEILBAR: {e}"
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
