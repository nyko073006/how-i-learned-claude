# logo-check

Prueft ein Logo, Icon, einen Schriftzug oder Firmennamen, bevor er auf ein Auto, ein Schaufenster oder ein Shirt kommt: Sieht etwas nach Penis oder Hakenkreuz aus (DAST, "dick and swastika test"), und was bleibt zu lesen, wenn im Alltag ein Teil verdeckt ist? Wer ein Logo entworfen hat, sieht darin, was gemeint ist; deshalb zeigt ein Skript das Logo in 28 Varianten, und ein Sub-Agent ohne Vorwissen beschreibt sie zuerst.

![logo-check Ablauf](logo-check-overview.png)

> Quelle des Diagramms: [`logo-check-overview.excalidraw`](logo-check-overview.excalidraw)

## Installation

Ordner nach `~/.claude/skills/logo-check/` kopieren (Befehle im Abschnitt "Skills" des Haupt-README von [how-i-learned-claude](https://github.com/nyko073006/how-i-learned-claude#installation)). Abhaengigkeiten: `python3`; fuer Bilder Pillow in einer eigenen venv (legt der Skill beim ersten Lauf an, siehe `SKILL.md` Abschnitt 2). Der Textteil braucht nur die Standardbibliothek.

## Nutzung

```text
/logo-check ~/Desktop/logo.png       (Bild, Einsatzort wird erfragt)
/logo-check "Manus Haustechnik"      (nur der Name)
sieht das sus aus? <Bild>            (loest den Skill ebenfalls aus)
```

Das Skript direkt:

```bash
cd ~/.claude/skills/logo-check
venv/bin/python scripts/varianten.py bild logo.png        # formen.png und verdecken.png im Temp
python3 scripts/varianten.py text "Manus|Haustechnik"     # Reste, | trennt Zeilen
python3 scripts/varianten.py text "Pen Island" --json
```

## Umfang

- **Formen (F1 bis F12):** Original, Silhouette, Negativraum, Umriss, Blinzeltest, 90/180/270 Grad, waagerecht und senkrecht gespiegelt, 16 und 32 px.
- **Verdecken (V1 bis V16):** links und rechts 10 %, 20 %, 1/3, 1/2 (Schiebetuer, Pfosten, Falz), Mitte verdeckt, nur Mitte sichtbar (offene Jacke), Zaun, obere und untere Haelfte, Profilbild-Kreis, App-Icon.
- **Text:** alle Reste von links, rechts und in der Mitte verdeckt, einzelne Woerter und Zeilen, zusammengeschrieben (Domain, Handle), Initialen, rueckwaerts (Schaufenster von innen), enge Laufweite (rn/m, cl/d, vv/w), bekannte rechtsextreme Codes (14, 18, 28, 88, 1488; SS, SA, NS, KZ, HJ, HH) als ganzes Wort, ganze Zahl oder verdeckter Rest.
- **Frischer Blick:** Sub-Agent (Sonnet) bekommt nur die beiden Kontaktboegen, keinen Namen und keine Absicht; Ordner und Titel der Boegen enthalten deshalb keinen Dateinamen.
- **Bericht:** rot/gelb/gruen je Fund mit Kachel oder Rest als Beleg, gewichtet nach Einsatzort; gruen nur als "in diesen Varianten nichts gefunden".

## Hintergrund

Aus einem YouTube-Short von Ryan Selvy ("Will your logo pass the DAST check?", 12/2026). Das Transkript liess sich nicht laden: YouTube verlangt von Cloud-Servern eine Anmeldung. Grundlage sind Titel, Vorschaubild (offene Schiebetuer verdeckt den ersten Buchstaben eines Firmennamens auf einem Lieferwagen, "Every designer should DAST") und die Erklaerung des Nutzers: DAST steht fuer "dick and swastika test", gemeint ist allgemein alles, was "sus" aussieht, und das Verdecken im Alltag. Die Liste der Symbole und Codes und der Hinweis auf § 86a StGB stammen nicht aus dem Reel, sondern aus Gesetzestext und Verfassungsschutz-Material (Quellen unten).

Gegentest am 14.12.2026, Schritt "Frischer Blick" wie in `SKILL.md`, je ein Lauf mit Sonnet, Briefing woertlich, nur die zwei Pfade:

- Schriftzug "click" mit enger Laufweite: "dick" schon im Original (F1) gefunden, dazu ungeplant "lick" bei 10 % links verdeckt (V2).
- Schriftzug "Manus Bau": "anus Bau" bei 10 % und 20 % links verdeckt (V2, V3) gefunden.
- Gegenprobe "Gartenbau Lindner": kein Fehlalarm; angemerkt wurde nur, dass der Name bei 16 px nicht mehr lesbar ist.
- Alle drei Laeufe lieferten 28 von 28 Kachelzeilen. Kosten je Lauf rund 74.000 Tokens Sub-Agent-Kontext.

Ein eingebautes Hakenkreuz- oder Penis-Motiv war nicht unter den Testbildern; dieser Teil ist ungetestet.

33 Unit-Tests (`scripts/test_varianten.py`), darunter Gegentests fuer den Zuschnitt auf den Inhalt und den fehlenden Dateinamen im Zielordner.

## Quellen

- [YouTube: Ryan Selvy, "Will your logo pass the DAST check?"](https://www.youtube.com/shorts/NEBAqEJl9es)
- [§ 86a StGB, gesetze-im-internet.de](https://www.gesetze-im-internet.de/stgb/__86a.html)
- [bpb: Zahlencodes im Rechtsextremismus](https://www.bpb.de/themen/rechtsextremismus/dossier-rechtsextremismus/500822/zahlencodes/)
- [Verfassungsschutz Hessen: Kennzeichen und Symbole (Broschuere 2020)](https://verfassungsschutz.lfv.hessen.de/sites/lfv.hessen.de/files/2022-08/broschuere_kennzeichen_und_symbole_2020.pdf)

## Dateistruktur

```
logo-check/
├── SKILL.md
├── README.md
├── LICENSE
├── requirements.txt
├── scripts/
│   ├── varianten.py
│   └── test_varianten.py
├── logo-check-overview.excalidraw
└── logo-check-overview.png
```
