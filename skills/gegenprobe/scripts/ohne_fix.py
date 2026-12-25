#!/usr/bin/env python3
"""Beweist, dass neue Tests den Fix wirklich pruefen: mit Fix gruen, ohne Fix rot.

Aufruf: ohne_fix.py [-b BASIS] [-t REGEX] [--frist SEKUNDEN] -- <Testbefehl>
Beide Laeufe finden in eigenen Wegwerf-Worktrees statt, das Repo bleibt unberuehrt.
Ausnahme: node_modules und venv sind verlinkt, der Testlauf schreibt dort wie sonst auch.

Exit 0  Tests fallen ohne den Fix, sie sichern ihn ab.
Exit 1  Tests bleiben ohne den Fix gruen, sie beweisen nichts.
Exit 2  Nicht beurteilbar (Aufruf, Einrichtung, Frist, mit Fix schon rot).
Exit 3  Ohne Fix rot, aber wohl nur wegen Compile- oder Importfehler, oder es liefen keine Tests.
"""
import argparse, contextlib, os, re, shutil, signal, subprocess, sys, tempfile
from pathlib import Path

TESTS = (r"(^|/)(tests?|__tests__|__snapshots__|specs?)/|(^|/)[\w-]*Tests/|(^|/)(test_[^/]+|conftest\.py)$"
         r"|[._-](test|spec)\.[^/]+$|[a-z0-9]Tests?\.(swift|kt|java|cs)$")
KEIN_ROT = (r"(?m)^(E +)?[\w.]*(ImportError|ModuleNotFoundError|SyntaxError|IndentationError|TabError|NameError|ReferenceError)\b"
            r"|module '[^']+' has no attribute|Cannot find module|Failed to resolve import|is not a function|error TS\d+"
            r"|cannot find .* in scope|has no member|error\[E\d+\]|undefined: |Parse Error:|error: (cannot find symbol|package \S+ does not exist)|[Uu]nresolved reference"
            r"|no tests ran|NO TESTS RAN|No test files found|no test files")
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


def lauf(repo, unter, basis, dateien, befehl, frist):
    """Legt die Dateien auf die Basis und startet den Befehl. Liefert (Exit-Code, Ausgabe)."""
    ziel, p = Path(tempfile.mkdtemp(prefix="test-ohne-fix-")).resolve(), None
    try:
        git(repo, "worktree", "add", "--detach", "-q", str(ziel), basis)
        for name in dateien:
            alt, neu = repo / name, ziel / name
            if os.path.lexists(neu):
                neu.unlink()
            if os.path.lexists(alt):
                neu.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(alt, neu, follow_symlinks=False)
        for ort in {Path("."), unter}:
            for dep in ABHAENGIG:
                if (repo / ort / dep).is_dir() and (ziel / ort).is_dir() and not os.path.lexists(ziel / ort / dep):
                    (ziel / ort / dep).symlink_to(repo / ort / dep)
        p = subprocess.Popen(befehl, cwd=ziel / unter, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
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
    if re.search(KEIN_ROT, aus):
        return 3, "UNKLAR: ohne Fix rot, aber wohl Compile- oder Importfehler. Stub anlegen oder Ausgabe lesen."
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
