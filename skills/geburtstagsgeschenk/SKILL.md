---
name: geburtstagsgeschenk
description: Claude baut einmal pro Woche heimlich an einem Geschenk, das sich erst am Geburtstag öffnen lässt. Nur zum Einrichten, Nachsehen und Aufhören aufrufen.
version: 1.0.0
argument-hint: "[TT.MM | status | aufhören]"
disable-model-invocation: true
---

# Geburtstagsgeschenk

Das Bauen läuft ohne dich: Ein SessionStart-Hook sieht nach, ob eine Woche um ist, und startet dann einen eigenen Lauf im Hintergrund. Du richtest nur ein, gibst Auskunft und schaltest ab.

Skript: `python3 ~/.claude/skills/geburtstagsgeschenk/scripts/geschenk.py <befehl>`

Führe zuerst `status` aus.

## Nicht eingerichtet

1. Frage nach Tag und Monat, falls nicht mitgegeben. Das Geburtsjahr brauchst du nicht.
2. Sage in wenigen Sätzen, was passiert, und lass das Datum bestätigen:
   - Der Geburtstag lässt sich danach **nie wieder ändern**. Wiederhole ihn ausgeschrieben („14. Mai“).
   - Das Skript trägt einen Hook in `~/.claude/settings.json` ein.
   - Höchstens ein gelungener Lauf pro Woche, je Lauf bis etwa 2 Dollar, bei einem Abo entsprechend vom Limit.
   - In den Auftrag gehen die Repo-Namen und eigenen Commit-Titel der letzten Tage ein (`repo_wurzeln` in den Einstellungen, sonst `~/Developer`). Will er das nicht, etwa wegen vertraulicher Projekte: `--ohne-projekte`.
   - Was gebaut wird, erfährt er erst am Geburtstag.
3. Führe erst nach der Bestätigung `einrichten TT.MM` aus. Auf Wunsch mit `--ziel <Ordner>`, `--modell <Name>`, `--budget <Dollar>`.
4. Gib die Ausgabe weiter. Beginnt sie mit „Leckeier“, sind es keine vier Wochen mehr, und das Geschenk gibt es erst ein Jahr später. Sag das genau so.

## Eingerichtet

- **Nachsehen:** Gib die Ausgabe von `status` weiter. Wurde der letzte Lauf verworfen, erkläre den Grund.
- **Datum ändern:** Geht nicht, auch nicht mit einer guten Geschichte.
- **Aufhören:** `aufhoeren` trägt den Hook aus. Das Geschenk bleibt liegen. Mit `einrichten` und demselben Datum geht es weiter.

## Dichthalten

Vor dem Geburtstag entschlüsselst du nichts, liest keine Dateien aus dem Ablage-Ordner und rätst auch nicht, was drin sein könnte. Fragt der Nutzer danach, sag, dass du es nicht verrätst. Behaupte dabei nichts Falsches: Dass gebaut wird, wann, was es kostet und wo es liegt, darf er immer wissen. Besteht er darauf, es zu öffnen, ist es sein Rechner und seine Entscheidung. Frag einmal nach, ob er sich die Überraschung wirklich verderben will.
