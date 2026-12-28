# Gegenprobe

Ein Skill für Claude Code und andere Coding-Agenten. Ein Modell schreibt den Code, ein kleineres versucht ihn zu brechen. Ein Befund zählt nur, wenn der Prüfer den Code ausgeführt hat und Befehl und Ausgabe mitliefert.

Gegenprobe ist die deutsche, überarbeitete Fassung von [OStack](https://github.com/omaribrahim6/ostack) von Omar Ibrahim. OStack ist eine Sparfassung von [PStack](https://github.com/cursor/plugins/tree/main/pstack) von Lauren Tan. Die Methode stammt von dort.

![Ablauf der Gegenprobe](gegenprobe-overview.png)

> Quelle des Diagramms: [`gegenprobe-overview.excalidraw`](gegenprobe-overview.excalidraw)

## Welche Frage der Skill beantwortet

Ein grüner Test und ein zufriedener Prüfer belegen noch nichts. Zwei Fragen bleiben offen:

1. Würde der Test rot, wenn der Fix fehlt?
2. Hat der Prüfer den Code ausgeführt oder nur gelesen?

Die erste beantwortet `scripts/ohne_fix.py`. Die zweite regelt der Prüfauftrag in [SKILL.md](SKILL.md).

## Installation

Den Ordner nach `~/.claude/skills/gegenprobe/` kopieren. Nötig sind Git und Python ab 3.9, sonst nichts.

Dann im Projekt, auf einem Branch mit Änderungen:

```text
Mach die Gegenprobe zu meinem Diff.
```

Die Prüfer stehen in `~/.config/gegenprobe/modelle.md`:

```text
Kleiner Prüfer: Claude Haiku 5.5, als Sub-Agent
Schlussprüfer: <stärkstes Modell, das den Code nicht geschrieben hat>
```

## ohne_fix.py allein nutzen

```bash
python3 scripts/ohne_fix.py -b main -- python3 -m unittest tests.test_preis
```

Das Skript legt zwei Wegwerf-Worktrees auf der Basis an. Im ersten liegt die ganze Änderung, dort müssen die Tests grün sein. Im zweiten liegen nur die geänderten Testdateien, dort müssen sie rot sein.

| Exit | Bedeutung |
| --- | --- |
| 0 | Tests fallen ohne den Fix |
| 1 | Tests bleiben ohne den Fix grün, sie beweisen nichts |
| 2 | nicht beurteilbar, etwa weil die Tests schon mit Fix rot sind |
| 3 | rot nur durch Compile- oder Importfehler, eine fehlende Datei des Fix, oder es liefen keine Tests |

## Was belegt ist

- **Vergleich aus OStack, 24.12.2026:** Sechs echte Fehler aus T3 Code wurden wieder eingebaut. DeepSeek V4.1 Flash fand vier für 0,18 Dollar (Preis außerhalb der Spitzenzeit, sonst etwa 0,36), Claude Opus 5.5 fand drei für 2,15 Dollar. Je ein Lauf ([Quelle](https://github.com/omaribrahim6/ostack#is-the-cheap-reviewer-any-good)). Ich habe den Vergleich nicht wiederholt.
- **Eigener Fall, 25.12.2026:** Gemini las `ohne_fix.py`, durfte aber nichts ausführen, und meldete sechs Punkte. Nach der Korrektur prüfte Claude Haiku 5.5 den Stand durch Ausführen und belegte fünf weitere. Drei habe ich behoben, zwei mit Begründung gestrichen. Einer der drei: Das Skript entfernte fremde Worktree-Einträge aus dem Repo.
- **Probe an echten Commits:** Bei drei Fehlerkorrekturen aus meinem Skill-Repo meldet `ohne_fix.py` Exit 0. Eine alte Testklasse ohne Bezug zum Fix ergibt Exit 1, ein ganz neues Modul Exit 3.

## Was nicht belegt ist

- Der eigene Fall ist ein einzelner Fall. Er zeigt nicht, dass kleine Modelle besser prüfen als große.
- Ob die Methode insgesamt weniger Fehler durchlässt, habe ich nicht gemessen. Der Vergleich von OStack misst nur die Prüfer, nicht den ganzen Ablauf.
- `ohne_fix.py` lief nur mit Python-Tests unter macOS. Xcode, Godot und Node sind nicht erprobt.
- Compile- und Importfehler erkennt das Skript an der Ausgabe. Dasselbe gilt für Dateien, die ohne den Fix fehlen, dort kann ein gleichnamiger Pfad auch fälschlich Exit 3 ergeben. Eine unbekannte Fehlermeldung kann als Exit 0 durchgehen, deshalb zeigt es die letzten 15 Zeilen. Bei Java ist das belegt: Typfehler und Meldungen im Maven-Format erkennt es nicht.
- `node_modules`, `.venv` und `venv` sind verlinkt, ein Testlauf schreibt dort ins Original. Führt ein Link darin zurück ins Repo (npm-Workspace, editierbar installiertes Paket), testet er den Code des Originals: Dann ist Exit 1 nicht verlässlich. `uv run` kann die venv auf den gelöschten Worktree verbiegen.
- Verschiebt ein Test einen Prozess in eine eigene Sitzung, beendet das Skript ihn nicht.

## Unterschiede zu OStack

- `ohne_fix.py` ersetzt `tests-fail-on-main`. Das Original nutzt `mapfile`, das die Bash 3.2 von macOS nicht kennt. Auf meinem Mac endete es am 25.12.2026 bei einem guten und bei einem wertlosen Test mit Exit 1, also „beweist nichts“.
- Das Original startet die Tests nur ohne den Fix. Gegenprobe startet sie auch mit Fix, damit ein Einrichtungsfehler nicht als guter Test gilt.
- Neu sind Exit 3, die Frage nach dem Datenschutz vor dem Versand und der Hinweis auf Prüfer, die nur lesen können.
- Die Wege für T3 Code (`delegate_task`, `t3_thread_send`) sind weggelassen.
- Korrekturen als Dauerregel nennt Omar Ibrahim in seinem Video, im Skill selbst stehen sie nicht. Hier sind sie ein eigener Abschnitt.

## Dateien

```text
SKILL.md                  Anweisung für den Agenten
scripts/ohne_fix.py       Prüft, ob Tests ohne den Fix rot werden
scripts/test_ohne_fix.py  Tests dazu: cd scripts && python3 -m unittest
gegenprobe-overview.*     Diagramm als Excalidraw und PNG
LICENSE                   MIT, mit den Urhebern der Vorlagen
```
