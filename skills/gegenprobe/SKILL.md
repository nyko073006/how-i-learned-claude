---
name: gegenprobe
description: Code bauen oder reparieren und danach von einem kleineren, fremden Modell angreifen lassen, das jeden Befund durch Ausführen belegt. Nutzen bei "Gegenprobe", "prüf meinen Diff", "kann das gemergt werden", "hält der Fix", "beweist der Test etwas" oder vor einem Pull Request.
version: 1.0.1
---

# Gegenprobe

Du schreibst den Code. Ein kleineres Modell versucht Runde für Runde, ihn zu brechen. Ein starkes Modell sieht ihn einmal am Schluss, und nur bei riskanten Änderungen.

## Bauen

1. Nenne das Ziel in einem Satz und die Prüfung, die es belegt.
2. **Fehler:** erst nachstellen. Ursachen durch Ausführen ausschließen, bis eine übrig bleibt. **Neue Funktion:** erst die Form der Daten klären, dann die Logik.
3. Mache die kleinste Änderung, die das Ziel erreicht. Behebe die Ursache, nicht das Symptom. Alles andere bleibt, wie es ist.
4. Führe die Prüfung am echten Ergebnis aus. „Es kompiliert“ ist keine Prüfung.
5. Beweise bei einer Fehlerkorrektur, dass die neuen Tests den Fehler fangen:
   `python3 <dieser Ordner>/scripts/ohne_fix.py -b <Basis> -- <Testbefehl>`

   | Exit | Bedeutung | Was du tust |
   | --- | --- | --- |
   | 0 | Tests fallen ohne den Fix | weiter |
   | 1 | Tests bleiben ohne den Fix grün | Test umschreiben, er beweist nichts |
   | 2 | nicht beurteilbar | Meldung lesen, Einrichtung klären |
   | 3 | rot nur durch Compile- oder Importfehler, eine fehlende Datei des Fix, oder es liefen keine Tests | Stub anlegen oder die Ausgabe selbst beurteilen |

Bei npm-Workspaces und editierbar installierten Python-Paketen ist Exit 1 nicht verlässlich: Der Test kann über `node_modules` oder die venv den Code des Originals laden. Starte dort nicht mit `uv run`, das kann die venv auf den gelöschten Worktree verbiegen.

Schreibe den Code selbst. Weitere Agenten startest du nur zum Prüfen.

## Prüfen

| Stufe | Was sich ändert | Wer prüft |
| --- | --- | --- |
| Grün | Doku, Tests, eine neue Datei ohne Nutzer | niemand, deine eigene Prüfung reicht |
| Gelb | Code, der läuft | der kleine Prüfer |
| Rot | Anmeldung, Zahlung, gespeicherte oder personenbezogene Daten, öffentliche Schnittstelle, Secrets, Veröffentlichung, alles Unumkehrbare | der kleine Prüfer, dann der Schlussprüfer, dann gibt der Mensch frei |

Im Zweifel gilt die höhere Stufe.

Kläre vor dem ersten Versand, ob der Code an den Anbieter des Prüfers gehen darf. Beantwortet keine Regel im Projekt die Frage, frage den Menschen. Secrets und personenbezogene Daten gehen nie mit.

Committe zuerst, damit der Prüfer die echte Änderung sieht. Er bekommt einen eigenen Git-Worktree und nur diesen Auftrag, nichts aus dem Gespräch:

> Ziel: <ein Satz>. Prüfe `git diff <Basis>...<Commit>` in <Pfad>.
> Brich diese Änderung. Belege jeden Befund, indem du den echten Code ausführst. Antworte nur mit: Befehl, tatsächliche Ausgabe, erwartete Ausgabe. Lass Stilfragen weg und alles, was du nicht ausgeführt hast. Ändere nichts. Kein Befund ist ein gültiges Ergebnis. Lege Testdaten in einem neuen Ordner aus `mktemp -d` an. Ende mit HÄLT oder ÄNDERN.

Danach:

1. Führe jeden Befehl selbst aus. Streiche, was sich nicht nachstellen lässt oder was kein echter Nutzer auslösen kann. Notiere den Grund.
2. Behebe den Rest. Aus jedem nachgestellten Befund wird ein Test.
3. Schicke demselben Prüfer nur den neuen Commit und eine Zeile je gestrichenem Befund.
4. Höre bei HÄLT auf, spätestens nach drei Runden. Was dann offen ist, zeigst du dem Menschen.

Der Schlussprüfer bekommt denselben Auftrag einmal, auf dem fertigen Stand. Korrekturen daraus gehen wieder an den kleinen Prüfer.

Kann ein Prüfer nichts ausführen, ersetze im Auftrag den Satz zum Belegen durch: „Du kannst nichts ausführen. Nenne je Verdacht Datei und Zeile, eine konkrete Eingabe und das falsche Ergebnis, das du erwartest.“ Streiche dazu „und alles, was du nicht ausgeführt hast“. Seine Befunde sind Vermutungen, bis du sie selbst nachgestellt hast. Ein HÄLT von ihm heißt nur: beim Lesen nichts gefunden.

## Modelle

Es gelten die Zeilen `Kleiner Prüfer:` und `Schlussprüfer:` in `~/.config/gegenprobe/modelle.md`. Fehlt die Datei, wähle aus dem, was da ist, und sage, was du gewählt hast:

- **Kleiner Prüfer:** kleiner als das Modell, das den Code schrieb, möglichst von einem anderen Anbieter. In Claude Code etwa ein Sub-Agent mit `model: "haiku"`, sonst der Befehl eines anderen Agenten, etwa `opencode run`.
- **Schlussprüfer:** das stärkste verfügbare Modell, nicht das, das den Code schrieb. Kostet es extra, frage vorher.

Fällt ein Prüfer aus, sage es. Deine eigene Durchsicht ersetzt ihn nie.

## Korrekturen behalten

Korrigiert dich ein Mensch, schlage eine Zeile für die Regeldatei des Projekts vor (`CLAUDE.md`, `AGENTS.md`). Trage sie erst nach Zustimmung ein.

## Bericht

Höchstens fünf Zeilen: was sich geändert hat, die Prüfung mit Ausgabe, das Ergebnis von `ohne_fix.py`, behobene und gestrichene Befunde, was nicht lief. Sage, was geprüft wurde, nicht, dass der Code fehlerfrei ist.
