# Geburtstagsgeschenk

Du baust mit Claude, und Claude baut nebenher heimlich etwas für dich. Einmal pro Woche ein Stück, das ganze Jahr. Aufmachen geht erst am Geburtstag.

![Bombe, Countdown, Leckeier, Auspacken](vorschau.png)

## So läuft es

![Ablauf](geburtstagsgeschenk-overview.png)

> Quelle des Diagramms: [`geburtstagsgeschenk-overview.excalidraw`](geburtstagsgeschenk-overview.excalidraw)

1. Du sagst einmal Tag und Monat. Danach lässt sich das Datum nicht mehr ändern.
2. Bei jedem Start einer Claude-Code-Sitzung sieht ein Hook nach, ob eine Woche um ist. Das kostet keine Tokens. Wenn ja, startet im Hintergrund ein eigener Lauf und baut am Geschenk weiter.
3. In deinem Home-Ordner liegt `Geburtstagsgeschenk-<Jahr>.html`. Machst du sie zu früh auf, zählt eine Bombe von 10 herunter. Danach siehst du den Countdown. Kaputt geht dabei nichts.
4. Am Geburtstag lässt sich das Paket auspacken. Es bleibt danach offen, und das nächste fängt bei null an.

Sind es beim Einrichten weniger als 28 Tage bis zum Geburtstag, steht da: **Leckeier, erst nächstes Jahr.**

## Installation

Den Ordner nach `~/.claude/skills/geburtstagsgeschenk/` kopieren, dann in Claude Code auf dem eigenen Rechner:

```text
/geburtstagsgeschenk 14.05
```

Nötig sind macOS oder Linux, Python ab 3.9 und ein Claude Code, das `--restricted` und `--safe-mode` kennt (geprüft mit 2.1.358). Mit Node werden die Skripte im Geschenk zusätzlich auf Syntaxfehler geprüft. In Cloud-Sitzungen geht es nicht, dort wird der Rechner nach der Sitzung weggeworfen.

| Aufruf | Was passiert |
| --- | --- |
| `/geburtstagsgeschenk` | Tage, Läufe, Kosten. Nie der Inhalt |
| `/geburtstagsgeschenk aufhören` | Hook austragen, Geschenk bleibt liegen |

## Was es kostet

Der Skill steht mit `disable-model-invocation` nicht im Kontext und kostet zwischen den Läufen nichts. Ein Lauf nimmt Sonnet und bricht bei etwa 2 Dollar ab. Ändern lässt sich beides beim Einrichten mit `--modell` und `--budget`. Zwei echte Läufe am 25.12.2026 kosteten zusammen 0,38 Dollar und dauerten je ein bis zwei Minuten. Bei einem Abo zählt das aufs Limit.

Schlägt ein Lauf fehl, gibt es am nächsten Tag einen zweiten Versuch, danach erst wieder nach einer Woche. Hält Claude das Geschenk für fertig, wird nicht mehr gebaut.

## Was du trotzdem weißt

Geheim ist nur, was gebaut wird. Dass gebaut wird, steht hier:

- **Rechte:** Der Lauf hat keine Shell und kein Web-Werkzeug. Er liest und schreibt nur in seinem eigenen Ordner. Deine Projekte fasst er nicht an.
- **Daten:** In den Auftrag gehen Repo-Namen und deine eigenen Commit-Titel der letzten acht Tage ein, damit das Geschenk zu dir passt. Gesucht wird unter `repo_wurzeln` aus `~/.config/claude-skills/einstellungen.json`, sonst unter `~/Developer`. Mit `--ohne-projekte` beim Einrichten bleibt das draußen. Der Auftrag selbst steht in [`scripts/auftrag.md`](scripts/auftrag.md).
- **Ablage:** `~/.local/share/geburtstagsgeschenk/`. Inhalte verschlüsselt, Dateinamen sind Hashes. Während eines Laufs liegt das Geschenk dort für ein paar Minuten lesbar.
- **Einstellungen:** ein SessionStart-Hook in `~/.claude/settings.json`, vorher wird eine Kopie angelegt.
- **Am Geburtstag:** Das Geschenk läuft in einem abgeschotteten iframe ohne Netz. „Sichern“ speichert es als eigene HTML-Datei, die läuft dann ohne diese Sperre.

## Was nicht geht

- **Es ist Geschenkpapier, kein Tresor.** Der Schlüssel liegt auf demselben Rechner und steckt in der HTML-Datei, sonst ginge sie am Geburtstag nicht auf. Wer den Quelltext liest oder die Uhr verstellt, kommt vorher ran. Eine echte Zeitsperre bräuchte einen fremden Dienst, der am Geburtstag noch laufen muss.
- Claude kann das Geschenk beim Bauen nicht ausführen. Geprüft werden Syntax, Größe und ob etwas aus dem Netz geladen wird, nicht ob es Spaß macht.
- Die HTML-Datei ist in Chromium geprüft, nicht in Safari und Firefox. Der ganze Ablauf lief unter Linux, nicht unter macOS.
- Wer im Jahr keine Sitzung startet, bekommt auch nichts gebaut.

## Dateien

```text
SKILL.md                 Anweisung zum Einrichten, Nachsehen, Aufhören
scripts/geschenk.py      Einrichten, Hook, Baulauf, Verschlüsselung
scripts/auftrag.md       Der Auftrag, den der wöchentliche Lauf bekommt
scripts/huelle.html      Bombe, Countdown und Auspacken
scripts/test_geschenk.py Tests: cd scripts && python3 -m unittest
LICENSE                  MIT
```
