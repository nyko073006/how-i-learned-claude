---
name: logo-check
description: >
  Prueft ein Logo, Icon, einen Schriftzug oder Firmennamen vor Druck, Beklebung oder Veroeffentlichung
  auf ungewollte Formen und Lesarten: DAST ("dick and swastika test": sieht etwas nach Penis oder
  Hakenkreuz aus), weitere heikle Formen und Codes (Koerperteile, NS-Symbole, 18/88), und was im
  Alltag uebrig bleibt, wenn Teile verdeckt sind (Fahrzeugtuer, Pfosten, offene Jacke, Falz,
  Zeilenumbruch, Profilbild), gespiegelt (Schaufenster von innen), gedreht oder winzig (Favicon).
  Erzeugt Kontaktboegen und alle Reste eines Namens, laesst sie zuerst von einem Sub-Agent ohne
  Vorwissen beschreiben und liefert Rot/Gelb/Gruen mit Kachel als Beleg. Nutzen bei "DAST",
  "dick and swastika test", "sieht das sus aus", "Logo pruefen", "kann man das falsch lesen",
  "Doppeldeutigkeit", "neuer Firmenname", "Fahrzeugbeschriftung", "Schaufensterbeschriftung",
  "Shirt-Druck", "App-Icon pruefen", "Domain fuer den Namen".
version: 1.0.0
user-invocable: true
---

# logo-check — sieht das jemand anders als gemeint?

Aus einem YouTube-Short (Ryan Selvy, "Will your logo pass the DAST check?", Stand 12/2026). DAST heisst
"dick and swastika test": Designer pruefen jedes Logo darauf, ob es nach Penis oder Hakenkreuz aussieht.
Gemeint ist allgemein alles, was "sus" wirkt, und ausdruecklich auch das Verdecken im Alltag: Im Reel
verdeckt eine offene Schiebetuer den ersten Buchstaben eines Firmennamens auf einem Lieferwagen, uebrig
bleibt ein peinliches Wort.

Wer ein Logo entworfen oder lange angesehen hat, sieht darin, was gemeint ist. Das gilt auch fuer Claude,
sobald es Namen und Absicht kennt. Daraus folgen die zwei Regeln dieses Skills:

1. **Varianten statt Original ansehen.** Das Skript zeigt das Logo als blosse Form, gedreht, gespiegelt,
   winzig, unscharf und halb verdeckt.
2. **Die erste Beschreibung kommt von einem Sub-Agent ohne Vorwissen.** Er kennt weder Namen noch
   Branche noch Absicht (Abschnitt 3).

## 1. Eingang klaeren

- **Material:** Bilddatei (PNG, JPG, WebP; SVG vorher als PNG exportieren) und/oder der Name als Text.
  Mehrzeiliger Schriftzug: Zeilen mit `|` trennen (`"Manus|Haustechnik"`).
- **Einsatzort:** Fahrzeug, Schaufenster oder Glastuer, Textil, Schild im Freien, Druck mit Falz, Web,
  App, Social-Profil, Tisch (Visitenkarte, Tasse). Unbekannt: alle Varianten pruefen und im Bericht
  sagen, dass der Einsatz offen war.
- **Sprachen:** Zielmaerkte erfragen. Unbekannt: deutsch und englisch.

Fehlt die Bilddatei, nur Abschnitt 4b pruefen und das im Bericht sagen.

## 2. Varianten erzeugen

```bash
cd ~/.claude/skills/logo-check
test -x venv/bin/python || { python3 -m venv venv && venv/bin/pip install -q -r requirements.txt; }
venv/bin/python scripts/varianten.py bild "<DATEI>"
python3 scripts/varianten.py text "<Name>"
```

`bild` legt `formen.png` (F1 bis F12) und `verdecken.png` (V1 bis V16) in einen neuen Ordner im Temp und
nennt beide Pfade. Ordner und Titel enthalten mit Absicht keinen Dateinamen, damit Abschnitt 3 blind
bleibt. Das Logo wird vorher auf seinen Inhalt zugeschnitten; "links 20 % verdeckt" meint 20 % des Logos.

Meldet das Skript `WARNUNG Freistellung unsicher`, die Silhouette (F2) neben das Original (F1) halten.
Stimmt sie nicht, das Logo freigestellt als PNG mit Transparenz anfordern; bis dahin sind F2 bis F10
nicht aussagekraeftig, und das gehoert in den Bericht.

| Kachel | Variante | Alltag |
|---|---|---|
| F1 | Original | Referenz |
| F2 | Silhouette, schwarz auf weiss | Farbe lenkt ab, die Form bleibt |
| F3 | Negativraum | Formen in den Luecken zwischen den Teilen |
| F4 | Umriss | Strichzeichnung, Konturen ohne Flaeche |
| F5 | Blinzeltest (unscharf) | Entfernung, schneller Blick; Buchstaben verschmelzen |
| F6 bis F8 | 90, 180, 270 Grad | Schild schief, Visitenkarte gegenueber, Tasse, Aufkleber |
| F9 | waagerecht gespiegelt | Schaufenster und Glastuer von innen, Spiegel |
| F10 | senkrecht gespiegelt | Spiegelung im Wasser oder Boden |
| F11, F12 | 16 und 32 px | Favicon, Browser-Tab, Liste |
| V1 | Original | Referenz |
| V2 bis V5 | links 10 %, 20 %, 1/3, 1/2 verdeckt | Schiebetuer, Pfosten, Person davor, Falz |
| V6 bis V9 | rechts 10 %, 20 %, 1/3, 1/2 verdeckt | dasselbe von der anderen Seite |
| V10 | Mitte verdeckt | Pfosten, Laterne, Tuerfuge der Hecktueren |
| V11 | nur die Mitte sichtbar | offene Jacke ueber einem Shirt |
| V12 | hinter Latten | Zaun, Gelaender, Jalousie |
| V13, V14 | obere, untere Haelfte verdeckt | Tischkante, Regal, Theke |
| V15 | Kreis, fuellend zugeschnitten | Profilbild |
| V16 | abgerundetes Quadrat | App-Icon |

`text` listet je Abschnitt alle Reste: von links und rechts verdeckt (ganzer Schriftzug, jede Zeile,
jedes Wort), Mitte verdeckt (1 bis 2 Zeichen fehlen), einzelne Woerter, zusammengeschrieben, Initialen,
rueckwaerts, enge Laufweite (rn wird m, cl wird d, vv wird w) und am Ende **Bekannte Codes** (14, 18, 28,
88, 1488; SS, SA, NS, KZ, HJ, HH). Codes zaehlen nur als ganzes Wort, ganze Zahl, Initialen oder ganzer
Rest: "1988" ist kein Treffer, bleibt aber hinter einer Tuer "88" stehen, steht dort "Von links verdeckt".

## 3. Frischer Blick: Sub-Agent ohne Vorwissen

Vor der eigenen Pruefung einen Sub-Agent starten (`general-purpose`, `model: "sonnet"`). Das Briefing
nennt nur die beiden Pfade, keinen Namen, keine Branche, keine Absicht und nicht, wonach Claude selbst
schon sucht:

> Ergebnis: je Kachel eine Zeile, was du siehst. Rolle: unbeteiligter Betrachter, der die Bilder zum
> ersten Mal sieht. Kontext: zwei Bilder mit beschrifteten Kacheln (F1 bis F12, V1 bis V16):
> `<PFAD formen.png>` und `<PFAD verdecken.png>`. Graue Flaechen sind Abdeckungen. Aufgabe: Beide Bilder
> mit Read ansehen. Je Kachel eine Zeile im Format `F1: ...`: was du siehst und welche Woerter du liest.
> Nenne ausdruecklich jede Form oder Lesart, die an Koerperteile, Sexuelles, Ausscheidungen, ein
> Hakenkreuz, SS-Runen oder andere Hasssymbole, Gesichter, Gesten oder Schimpfwoerter erinnert, auch
> wenn es weit hergeholt ist, in jeder Sprache, die du kennst. Nichts beschoenigen: ein peinlicher
> Fund ist hier ein Treffer, kein Fehler. Zum Schluss die drei auffaelligsten Kacheln mit Grund.

Danach zaehlen: 28 Zeilen von `F1` bis `V16`. Fehlen Kacheln, nachfordern, bevor es weitergeht;
Sub-Agents lassen Bilder gern aus (Erfahrung aus reel-ingest). Was der Sub-Agent meldet, ist ein Befund,
noch kein Urteil: Claude prueft jeden Punkt in Abschnitt 4 selbst an der genannten Kachel nach.

## 4. Selbst pruefen

### 4a Formen (DAST und weiter)

Alle F-Kacheln einzeln ansehen, nicht nur F1. Besonders F2 bis F8:

- **Penis und andere Koerperteile:** laenglicher Teil mit runder Spitze, an der Basis zwei Rundungen;
  auch im Negativraum (F3) und gedreht. Brueste, Po, vulvaaehnliche Formen. Ausscheidungen:
  braune Kringel, Tropfen an falscher Stelle.
- **Hakenkreuz:** vier abgewinkelte Arme um eine Mitte, in jeder Drehung und Spiegelung. Warnzeichen
  ist vierfache Drehsymmetrie aus Haken-, L- oder Z-Formen, auch aus Pfeilen, Personen, Blaettern oder
  Buchstaben im Kreis. In Deutschland stellt § 86a Abs. 2 Satz 2 StGB den verbotenen Kennzeichen solche
  gleich, "die ihnen zum Verwechseln aehnlich sind"; entschieden wird im Einzelfall. Kein Rechtsrat.
- **Weitere NS- und Hasssymbole** (Liste nach den Verfassungsschutz-Broschueren der Laender): doppelter
  Blitz wie die SS-Runen, Wolfsangel, Kreuz im Kreis (Keltenkreuz), Schwarze Sonne, Totenkopf.
- **Gesichter:** zwei Punkte und ein Bogen ergeben schnell ein Gesicht, oft ein trauriges oder boeses.
- **Gesten** bei Figuren: Mittelfinger, erhobener rechter Arm.
- **Religioese Zeichen**, die nicht gemeint sind: Kreuz, Halbmond, Davidstern.

### 4b Lesarten (Textliste und V-Kacheln)

Jeden Rest der Textliste lesen, deutsch, englisch und in jeder Zielsprache:

- **Verdeckt** (links, rechts, Mitte): ergibt ein Rest ein peinliches, sexuelles oder beleidigendes Wort?
  Die V-Kacheln zeigen, ob der Rest im echten Logo wirklich allein steht.
- **Zusammengeschrieben:** andere Wortgrenzen suchen. Zwei harmlose Woerter koennen zusammen gelesen
  andere ergeben. Gilt fuer Domain, Handle, Hashtag, Dateiname.
- **Initialen:** Abkuerzung mit anderer Bedeutung, nicht nur aus der Codes-Liste.
- **Rueckwaerts:** Schaufenster und Glastuer werden von innen gespiegelt gelesen.
- **Enge Laufweite:** rn, cl, vv in F5 (Blinzeltest) und F12 ansehen: verschmelzen sie im echten Logo?
  Ein Logo in Versalien braucht diesen Punkt nicht.
- **Bekannte Codes:** Treffer im Namen selbst sind rot. Treffer nur in einem verdeckten Rest sind gelb,
  wenn der Einsatzort dieses Verdecken wahrscheinlich macht (Zahl an der Tuerkante), sonst nur nennen.

### 4c Einsatzort gewichten

| Einsatz | Kacheln | Worauf achten |
|---|---|---|
| Fahrzeug | V2 bis V10 | Schiebetuer links und rechts verschieden, Hecktueren teilen in der Mitte; jeden Teil allein lesen |
| Schaufenster, Glastuer | F9, Text rueckwaerts, V5, V9 | von innen gespiegelt; Fluegeltuer trennt in der Mitte |
| Textil | V11, V13, V14, V10 | Arme und Falten verdecken die Seiten, die offene Jacke die Raender |
| Schild im Freien | V10, V12, F5 | Baum, Laterne, Zaun, Entfernung |
| Druck mit Falz | V4, V8 | Wickelfalz in Dritteln: jedes Drittel allein |
| Web, App, Social | F11, F12, V15, V16 | Favicon, App-Icon-Maske, rundes Profilbild |
| Tisch, Tasse, Karte | F7 | Gegenueber sieht es kopfueber |

## 5. Bericht

Oben eine Zeile: `N rot, M gelb, K gruen · Einsatz: ... · Sprachen: ...`. Dann je Fund:

`rot | gelb` · was zu sehen oder zu lesen ist · Beleg (Kachel `V3` oder Rest aus der Textliste) · gesehen
von Sub-Agent, eigener Pruefung oder beiden · konkreter Vorschlag

- **rot:** Hakenkreuz- oder NS-Naehe; Code im Namen; eindeutige sexuelle Form oder Lesart im Original
  oder in einer Variante, die am Einsatzort sicher vorkommt.
- **gelb:** nur in einer Variante, die am Einsatzort vorkommen kann; oder nur Sub-Agent oder eigene
  Pruefung hat es gesehen, nicht beide.
- **gruen** nur je Pruefbereich (Formen, Lesarten, Einsatzort) und immer mit dem Satz "In diesen Varianten
  nichts gefunden." Nie "das Logo ist unbedenklich".

Vorschlaege konkret statt "ueberarbeiten": Laufweite zwischen r und n oeffnen; einen Arm kuerzen oder das
Element um 15 Grad drehen; Schriftzug nicht ueber die Tuerfuge legen, sondern auf die feste Flaeche;
Zeilenumbruch fest setzen; Domain mit Bindestrich; Kuerzel nicht allein verwenden.

Letzte Zeile, immer: "Vor dem Druck drei Menschen, die das Logo nicht kennen, fuenf Sekunden zeigen und
fragen: Was siehst du?" Ein Modell sieht nicht alles, was Menschen sehen.

## Grenzen

- Das Skript urteilt nicht; es zeigt nur. Claude und der Sub-Agent koennen feine Formen uebersehen.
- Keine Pruefung auf Verwechslung mit fremden Marken (dafuer DPMA- oder EUIPO-Markenrecherche).
- Keine Wortliste mit Schimpfwoertern im Skill: Die Reste liest das Modell, in jeder Sprache.
- Kein Rechtsrat, auch nicht bei § 86a StGB.
