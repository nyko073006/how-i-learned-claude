# Verknuepfen Skill - Knowledge Graph im Vault

Verlinkt Notizen in einem Obsidian-Vault mit den Entitaeten (Personen, Firmen, Werkzeuge, Projekte) und schlaegt
neue Entitaeten und Beziehungen vor. Problem: Erwaehnungen blieben Fliesstext, der Graph hatte Luecken, und der alte
Hook verlinkte zu grob (Codeblocks, Zitate, Tabellen). Der Skill setzt Links im Notiztext regelbasiert per Skript, nie von Hand.

![Verknuepfen Ueberblick](verknuepfen-overview.png)

## Installation

Wie im Abschnitt "Skills" des Haupt-README von [how-i-learned-claude](https://github.com/nyko073006/how-i-learned-claude#installation) beschrieben; einen vorhandenen Ordner nicht ueberschreiben:

```bash
git clone https://github.com/nyko073006/how-i-learned-claude.git
mkdir -p ~/.claude/skills
test -e ~/.claude/skills/verknuepfen && echo "verknuepfen existiert schon, nichts kopiert" || cp -R how-i-learned-claude/skills/verknuepfen ~/.claude/skills/
```

Für den Handbetrieb genügen Python 3 (Standardbibliothek) und der Skill `lint` ab 1.9.0 unter
`~/.claude/skills/lint` für `vault_lint.py`. Das Schreiben setzt den atomaren Dateitausch von macOS voraus.
Für `index` und `nachbarn` kommen Python ab 3.13, Node und qmd hinzu. `belege` braucht Python ab 3.13
und ein vorhandenes Protokoll. Der optionale macOS-Wächter benötigt Watchman, Homebrew-Python und launchd.

Vault und Dienstordner stehen in `~/.config/claude-skills/einstellungen.json` (Pfad per Env `CLAUDE_SKILLS_EINSTELLUNGEN`
ueberschreibbar), dieselbe Datei wie beim Skill `lint`:

```json
{"vault": "~/Pfad/zu/deinem/Vault", "dienst_ordner": "02 Projekte/Dienst"}
```

- `vault`: Pfad des Vaults. Ohne `--vault` und ohne diesen Schluessel brechen alle Befehle mit Klartext und Exit 2 ab.
- `dienst_ordner` (optional, Vorgabe leer): Vault-relativer Ordner fuer dienstliche Notizen. Leer heisst: keine Notiz
  gilt als dienstlich.

```bash
python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts
```

Die bisherigen Auto-Link-Hooks werden nicht mitgeliefert. Fehlt der Claude-Hook, überspringt
`test_hook.py` die zugehörigen Tests. Für die Ablösung bestehender Hooks siehe „Optionaler Vault-Wächter“.

## Quellen und Ausschlüsse

- **Quellen und Ziele.** Dieselbe Ausschlussregel gilt an vier Stellen – für die Schreibquelle, die Entität als
  Linkziel, die Notiz im Index und den Nachbartreffer. Ausgeschlossen sind `memory/`, `06 Archiv/`, `Briefings/`,
  `00 Kontext/Claude.MD/`, Anhänge, generierte Dateien, Dateinamen mit führendem `_` und Systemdateien im Vault-Stamm.
  Auf jeder Ebene gelten zusätzlich die festen Ordnersegmente `SDD-Ledger` (genau) und `kopie` (Präfix).
  Diese beiden Tests betreffen nur Ordnernamen und bleiben auch bei eigener Liste `graph.ausschluss` aktiv.
- **Dienstordner.** Der Wächter schreibt dort gar nichts. Der gesamte konfigurierte `dienst_ordner` entfällt
  auch als Linkziel, im Index, als Suchausgangspunkt und als Treffer. Beim manuellen `link` bleibt eine
  Dienstnotiz als Quelle möglich, Personenlinks sind dort gesperrt.

## Nutzung

| Aufruf | Verhalten |
|--------|-----------|
| `/verknuepfen NOTIZ` | Schritte 1 bis 5 fuer eine Notiz |
| `/verknuepfen` | Notizen der laufenden Session, am Session-Ende |
| `/verknuepfen kandidaten` | Nur Schritt 2, neue Entitaeten vorschlagen |
| `/verknuepfen --alle` | Alle Quellen, nur auf Entscheidung des Nutzers, mit Sicherung vorher |

Für `link --alle` den [Wächter schon vor der Sicherung stoppen](#vorübergehend-stoppen-und-wieder-starten).

Das Skript direkt:

```bash
python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py link NOTIZ [--dry-run] [--json DATEI]
python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py link --alle --dry-run
python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py kandidaten [--vault PFAD] [--min 2] [--notiz NOTIZ...] [--json DATEI]
python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py index [--vault PFAD]
python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py nachbarn [--vault PFAD] [--json DATEI] [--mit-verlinkten] NOTIZ
python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py belege [--vault PFAD] [--seit DATUM] [--alle]
```

| Option | Bedeutung |
|--------|-----------|
| `--vault PFAD` | Vorgabe: Einstellung `vault`; fehlt beides, Exit 2 mit Klartext |
| `--dry-run` | keine Notizen ändern (`link`). `--json` schreibt den Bericht trotzdem. |
| `--alle` | alle Quellen (`link`) oder auch inzwischen verlinkte Paare (`belege`) |
| `--min N` | mindestens N verschiedene Notizen (`kandidaten`, Vorgabe 2) |
| `--notiz NOTIZ...` | nur Kandidaten, die in diesen Notizen vorkommen; Zaehlung bleibt vault-weit (`kandidaten`) |
| `--json DATEI` | Ergebnis als JSON; bei `link` mit `not_written`, bei `kandidaten` mit `alle_notizen`, bei `nachbarn` mit `nachbarn` und `uebersprungen` |

`link --alle`, `kandidaten`, `index`, `nachbarn NOTIZ`, `belege` und `eichen.py` laden vor dem Lesen iCloud-Platzhalter (macOS, `brctl download` je Datei,
hoechstens `icloud_frist` Sekunden aus `einstellungen.json`, Vorgabe 600, `0` = aus). Lint L1 zaehlt seit lint 1.9.0
mit `vorschau()` genau die Stellen, die `link --alle` setzen wuerde.

## Ablauf

1. Entitaeten verlinken (`link`): erste unverlinkte Erwaehnung je Entitaet, Titel und Aliase.
2. Kandidaten (`kandidaten`): Firma (bis zu vier Wörter mit großem Anfangsbuchstaben vor GmbH, AG, UG, KG, SE, e.V., Inc., Ltd.),
   Person (Herr, Frau, Dr., Prof. vor einem oder zwei Namen, nie unter dem Dienstordner `dienst_ordner`),
   Werkzeug (Binnenmajuskel wie GitHub, iCloud). Nur Vorschlag.
3. Beziehungen (`kunde_von`, `nutzt`, `entschieden_in` im Frontmatter der Entitaet) setzt das Modell per Edit, nur mit belegendem Satz und Fundstelle, sonst Vorschlag.
4. Semantische Nachbarn (`nachbarn`, qmd, lokal): je Notiz standardmäßig bis zu fünf Zeilen `Verwandt: [[Name]] (0.xx)` oder
   `Schritt 4 übersprungen: <Grund>`, Exit 0 (Exit 1: Notiz nicht im Vault, Exit 2: Vault oder Ordner der `--json`-Datei fehlt). Nur Vorschlaege im Bericht, nie in die Notiz. Im Normalfall entfallen ausgehende Linkziele,
   die Notiz selbst und ausgeschlossene Treffer. Unter `graph.schwelle` kommt nichts.
   `nachbarn --mit-verlinkten` zeigt auch verlinkte Treffer mit Status (siehe „Nachbarbelege auswerten“).
5. Bericht, eine Zeile je Aenderung und Vorschlag.

Geschuetzt (kein Link): Frontmatter, Codebloecke, eingerueckter Code, Zitate und Callouts, Inline-Code, Wikilinks,
Markdown-Links, URLs, Hashtags, Pfade, Domains, Kommentare, Ueberschriften. Tabellenzeilen nur ohne Alias-Link.

## Schreibschutz und Rückkehrschutz

- **Atomarer Austausch.** Auch beim manuellen `link` schreibt das Skript eine temporäre Datei im selben Ordner,
  prüft Inhalt, Änderungszeit und Dateiidentität unmittelbar vor dem Tausch und danach die verdrängte Fassung.
  Ohne Unterstützung für `RENAME_SWAP` schreibt es nicht. Bei Konflikten versucht es, die Fremdfassung zurückzutauschen,
  oder nennt den Sicherungspfad. Der Wächter reiht die Notiz erneut ein. Die Inode wechselt und Obsidian lädt
  die Notiz neu. Scheitert die Übernahme von Erstelldatum und Attributen, erscheint eine Warnung und die Anzeige
  „Erstellt“ kann sich ändern. Akzeptiertes Restrisiko im kurzen Zeitfenster um den Tausch ist ein später Schreibzugriff
  über die alte, noch offene Inode. Diese Änderung kann verloren gehen.
- **Rückkehrschutz.** Das Skript merkt sich gesetzte und beim Lauf vorgefundene Entitätslinks in
  `~/.claude/hooks/auto-link-sperre.json`. Entfernte Links bleiben gesperrt. Bei eindeutig erkannter Umbenennung
  überträgt der Wächter die Sperre auf den neuen Pfad. Einen von Hand innerhalb derselben Ruhezeit gesetzten und
  wieder entfernten Link sieht er nicht. Der Nutzer kann einen gesperrten Link selbst wieder setzen.
- **Beschädigte Sperrdatei.** Bei ungültigem Inhalt sichert das Skript vor dem Schreiben eine Kopie mit
  dem Zusatz `.kaputt-<Zeit>` neben der Sperrdatei (0600). Eine identische jüngste Kopie genügt.
  Das Skript warnt und arbeitet mit einer leeren Sperrliste weiter. Der Nutzer muss die bisherigen Sperren
  von Hand wiederherstellen. Scheitert das Lesen oder Sichern, bricht der Schreibzugriff ab.
- Parallele Laeufe teilen sich eine Dateisperre auf der Sperrliste. Sie wartet standardmäßig höchstens 10 Sekunden (`VERKNUEPFEN_SPERRFRIST`, Sekunden, auf 12 gekappt), danach bricht der Lauf mit "Sperre belegt" ab und die Notiz bleibt unveraendert.

## Schritt 4: semantische Nachbarn (Etappe 4)

Am Session-Ende erst `index`, dann `nachbarn` je geschriebener Notiz.

`index` schreibt `~/.config/qmd/<index>.yml` aus den Einstellungen, ruft `qmd update`, `cleanup` und `embed` und prueft
danach den Index auf ausgeschlossene Pfade und fremde Collections. Der erste Lauf dauert lange (24 Minuten fuer etwa
1.300 Notizen auf einem M-Mac), danach nur geaenderte Notizen (Sekunden). Liegt unter dem Namen schon eine fremde
qmd-Konfiguration (andere Collection, anderer `path`, eigene Schluessel wie `global_context`), bricht `index` mit Exit 1 ab
und laesst sie unveraendert; dann einen anderen `graph.qmd_index` waehlen oder die Datei selbst sichern.

Die Abfrage laeuft ueber `scripts/qmd_vektor.mjs` (qmd-SDK `store.searchVector`, nur das Modell embeddinggemma-300M,
rund 330 MB, etwa 2 s je Abfrage). `qmd vsearch` ist absichtlich nicht im Einsatz: Es laedt je Abfrage ein Modell mit
1,7 B Parametern zur Erweiterung, und sein Score ist dann kein reiner Kosinus mehr.

### Installation

```bash
npm install -g @tobilu/qmd@2.8.3
```

Voraussetzung: Python ab 3.13, Node ab 22. npm 11 sperrt Install-Skripte, qmd laeuft trotzdem. Das Modell laedt der erste
`index`-Lauf einmal herunter.

### Datenschutz

Die Suche und das Embedding laufen lokal. Zusätzlich zur Quellregel gelten für Index, Abfrage und Treffer
die festen Muster `.obsidian/**`, `.trash/**`, `07 Anhaenge/**` und `graph.ausschluss` (Vorgabe
`03 Bereiche/Finanzen/**`, `memory/**`). Die eigene Liste ersetzt nur diese Vorgabe und sperrt keine
zusätzlichen Linkziele oder Schreibquellen. Ein Fremdmodell in der qmd-Konfiguration (`http(s)` oder
Modell ohne `hf:`) blockiert `index` und `nachbarn`.

Offline-Beleg: Die Sandbox sperrt das Netz, der Index wird gebaut und abgefragt, ein Fremdmodell erzeugt keinen Vektor.

```bash
VERKNUEPFEN_QMD_PROBE=1 bash ~/.claude/skills/verknuepfen/scripts/offline_probe.sh
```

### Einstellungen

`~/.config/verknuepfen/einstellungen.json` (Pfad ueber `VERKNUEPFEN_EINSTELLUNGEN`), bei jedem Lauf frisch gelesen.

| Schluessel | Bedeutung | Vorgabe |
|------------|-----------|---------|
| `graph.ausschluss` | Liste von Mustern; ersetzt die Vorgabe ganz, also alle Muster eintragen | siehe Datenschutz |
| `graph.schwelle` | Mindest-Score als Zahl mit Punkt (z. B. `0.37`); `null` schaltet Schritt 4 aus | `null` |
| `graph.max_nachbarn` | hoechstens so viele Zeilen | 5 |
| `graph.qmd_index` | Name des qmd-Index | `vault` |
| `graph.qmd_frist` | Frist je Abfrage in Sekunden | 30 |

### Eichung

```bash
python3 -I ~/.claude/skills/verknuepfen/scripts/eichen.py --vault PFAD PAARLISTE.md
```

Zeilen der Paarliste: `- [[A]] | [[B]] | verwandt` oder `| nicht`. Das Skript druckt die Scores, die Schwelle und die
Trefferquote und schreibt nichts; die Schwelle traegt man selbst in `einstellungen.json` ein. Ergebnis in einem Vault mit
rund 1.300 Notizen: 0,37 bei 19 von 20 Paaren. Die Paarliste ist privat und gehoert nicht in den Skill.

Bekannte Grenze: Daily Notes und technische Pruefnotizen tauchen oft als Nachbarn auf. Die fuenf besten Treffer liegen fast
immer ueber 0,48, die Schwelle schneidet also selten etwas ab.

## Optionaler Vault-Wächter für macOS

Der Handbetrieb funktioniert ohne Dienst und ohne Hook. Für die automatische Verlinkung beobachtet Watchman
(`/opt/homebrew/bin/watchman`) Änderungen an Markdown-Dateien aus allen Editoren und von iCloud.
Der lokale launchd-Agent `local.verknuepfen.vault-waechter` startet `scripts/waechter.py` mit Homebrew-Python
(`/opt/homebrew/bin/python3 -I`). Er braucht Zugriff auf den Vault. Für Schritt 4 müssen Node,
qmd und das lokale Modell wie oben eingerichtet sein. Der Wächter erledigt nur Schritt 1 und Schritt 4.

**Beim Update** gilt ab 1.5.0 das Label `local.verknuepfen.vault-waechter`.
Falls die bisherige Plist ein anderes Label hat, zuerst den alten Agenten entladen und die Entladung prüfen:

```bash
launchctl bootout "gui/$(id -u)/<altes-Label>"
launchctl print "gui/$(id -u)/<altes-Label>"
```

Erst wenn `launchctl print` mit Exit 113 und „Could not find service“ endet, die alte Plist entfernen. Bei
jedem anderen Ergebnis nichts löschen und nicht weitermachen. Die Datei hieß bisher in der Regel `<altes-Label>.plist`; vor dem
Löschen mit `plutil -extract Label raw <Datei>` bestätigen, dass sie dieses Label trägt. Erst danach den neuen
Agenten laden.

Die Reihenfolge ist wichtig: Im Standardaufruf (ohne `--label`) kennt `waechter_umschalten.py` nur das neue
Label. Einen alten Agenten sieht es nicht: Läuft nur dieser, meldet `pruefen` „Dienst geladen: nein“, und nach `rueckfall`
liefen Hooks und alter Wächter parallel.

Die Plist braucht folgende Einstellungen (Pfade mit `~` als absolute Pfade eintragen).

- `RunAtLoad: true` startet den Dienst beim Laden. `KeepAlive` mit `SuccessfulExit: false` startet ihn nur nach
  einem Fehler neu. `ThrottleInterval` und `ExitTimeOut` betragen jeweils 60 Sekunden.
- `EnvironmentVariables` muss im `PATH` für `node` und `qmd` auch `/opt/homebrew/bin` und `~/.npm-global/bin` enthalten.
- `StandardOutPath` und `StandardErrorPath` zeigen beide auf `~/.local/state/verknuepfen/waechter.stderr.log`.

### Einstellungen

In `~/.config/verknuepfen/einstellungen.json` steht `waechter` neben `graph`. Die Vorgaben sind:

```json
{
  "waechter": {
    "an": true,
    "ruhezeit": 120,
    "index_takt": 600,
    "protokoll": "~/.local/state/verknuepfen/nachbarn.jsonl"
  }
}
```

`an` wird beim Start geprüft. `true` allein installiert oder lädt keinen Agenten. Die beiden Zeitwerte sind
positive Sekundenangaben. Bei falschem Typ gilt die jeweilige Vorgabe mit Warnung.

### Vorübergehend stoppen und wieder starten

Dieser Abschnitt gilt nach der Migration bei deaktivierten Hooks. Nach erfolgreichem `rueckfall` meldet
`pruefen` Exit 0 und dieser Abschnitt entfällt.
Vor Sicherung, Trockenlauf und `link --alle` einen laufenden Wächter stoppen. Bei SIGTERM sichert er seinen
Zustand. Die Hooks bleiben deaktiviert und die Plist bleibt am Platz.

```bash
launchctl bootout "gui/$(id -u)/local.verknuepfen.vault-waechter"
/opt/homebrew/bin/python3 -I ~/.claude/skills/verknuepfen/scripts/waechter_umschalten.py pruefen
```

Erst mit der Sicherung beginnen, wenn `pruefen` die Zeile `Dienst geladen: nein` ausgibt und mit Exit 4 endet.
Da beide Hooks deaktiviert bleiben, ist die folgende Meldung während der Pause normal.
`Vollstaendiger Ausfall: keine Hooks aktiv und Dienst nicht geladen`

Nach dem Lauf den zuvor gestoppten Wächter wieder laden und auf eine neue `bereit`-Zeile in `waechter.log` achten.

```bash
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/local.verknuepfen.vault-waechter.plist"
```

### Umschalten, Start prüfen und zurückfallen

**Auto-Link-Hooks und Wächter nie parallel betreiben.** Die lokale Plist gehört nach
`~/Library/LaunchAgents/local.verknuepfen.vault-waechter.plist`. Sie und die Hook-Konfigurationen gehören nicht zum Skill.

Für die Migration bestehender Claude- und Codex-Hooks `<befehl>` durch `sichern`, `umschalten --laden` oder `pruefen` ersetzen.
Nur für die Rückkehr zu den Hooks `rueckfall` einsetzen.

```text
/opt/homebrew/bin/python3 -I ~/.claude/skills/verknuepfen/scripts/waechter_umschalten.py <befehl>
```

1. `sichern` liest `~/.claude/settings.json` und `~/.codex/hooks.json`. Es sichert die Einträge für `auto-link-entities.py` (Claude) und `auto-link-notes.py` (Codex)
   samt Positionen in `~/.local/state/verknuepfen/hooks-vor-waechter.json` (0600).
2. `umschalten --laden` prüft vor dem ersten Schreiben beide Hook-Skripte auf eindeutige Pfade und Lesbarkeit.
   Dann entfernt es beide Einträge und lädt den Dienst. Die Skripte bleiben erhalten.
3. `pruefen` zeigt Hook-Treffer, Sicherung, Plist und Ladezustand. Erwartet werden null Treffer je Datei,
   eine wiederherstellbare Sicherung und ein geladener Dienst. Erst `bereit` in `waechter.log` bestätigt
   lesbare Vault-Wurzel, mindestens eine lesbare Notiz, Watchman-Verbindung und ein bestätigtes Probeereignis
   im Vault. Fehlt der Zugriff oder scheitert die Probe, bricht der Wächterdienst den Start mit Exit 1 ab.

**Nur für die Rückkehr zu den Hooks.** `rueckfall` entlädt den Dienst, verschiebt die Plist nach
`~/.local/state/verknuepfen/` und stellt die gesicherten Hooks wieder her. Scheitert das Laden beim
Umschalten, versucht das Skript diesen Rückfall selbst.

Nach `rueckfall` oder einem gescheiterten Start findet `umschalten --laden` die Plist selbst. Fehlt sie in
`LaunchAgents`, holt das Skript die zuletzt geänderte passende Plist aus der Ablage. Defekte Kopien überspringt
es mit einer Warnung je Datei. Fehlt ein passender Treffer oder teilen sich mehrere Treffer die jüngste
Änderungszeit, bricht es ab. Ist die Plist in `LaunchAgents` defekt, bricht es ohne Änderungen ab und nennt den Pfad.

| Exit-Code von `pruefen` | Bedeutung |
|---|---|
| 0 | Zulässig. Beide Hooks aktiv und Dienst entladen oder beide Hooks inaktiv und Dienst geladen. |
| 1 | Prüffehler, unbekannter Ladezustand oder uneinheitlicher Hook-Zustand. |
| 3 | Parallelbetrieb. Beide Hooks sind aktiv und der Dienst ist geladen. |
| 4 | Vollständiger Ausfall. Beide Hooks sind inaktiv und der Dienst ist entladen. |

### Änderungen, Warteschlange und Neustart

- Der Erststart erfasst den Bestand ohne `link --alle`. Jede weitere Änderung startet die Ruhezeit neu
  (Vorgabe 120 Sekunden). Nur das erste Folgeereignis am selben Pfad mit gleichem Inhalts-Hash innerhalb dieser
  Frist gilt als eigenes Schreiben. Gelöschte Notizen entfallen aus der Warteschlange.
- Für iCloud-Platzhalter laufen höchstens vier `brctl download`-Prozesse gleichzeitig im Hintergrund.
  Die Konstante `BRCTL_FRIST` in `vault_lint.py` gibt 30 Sekunden je `brctl`-Aufruf vor. Sie ist nicht konfigurierbar.
  Beim nächsten Nachladeversuch beendet der Wächter Prozesse, die diese Frist erreicht haben.
  Anfangs prüft er alle 30 Sekunden, bis `icloud_frist` ab dem ersten Versuch abläuft (Vorgabe 600 Sekunden).
  Dann protokolliert er den Fristablauf. Bis zum nächsten Versuch wartet er jeweils die volle `ruhezeit`,
  mindestens 30 Sekunden. Das gilt, bis die Notiz lokal vorliegt oder eine Änderung die Frist neu startet.
  Bei `icloud_frist` gleich `0` bleibt die Notiz ohne Download zur Prüfung eingereiht.
- Der erste nicht leere Nachbarstapel darf sofort starten. Danach liegen mindestens `index_takt` Sekunden
  zwischen den Starts (Vorgabe 600). Es läuft nur ein Stapel zugleich. Nach einmaligem
  `index --ohne-platzhalter` teilen sich alle Nachbarsuchen des Stapels ein Zeitbudget von einem Takt.
  Der Rest bleibt in der Warteschlange und erscheint als Rückstau im Log.
- Nach einem Ausfall fragt der Wächter Änderungen seit der gespeicherten Watchman-Uhr ab. Lehnt Watchman
  die Uhr ab oder meldet sie als ungültig, folgt eine vollständige Abfrage wie bei einer frischen Instanz.
- Bei einer frischen Instanz, etwa nach einem Mac-Neustart, vergleicht der Wächter für bestehende Pfade
  `mtime_ns` und `size`. Änderungen allein an `dev` oder `ino` lösen keine Arbeit aus. Stimmt bei einer
  gemeldeten Änderung der verfügbare Inhalts-Hash mit dem zuletzt gemeldeten überein, entfällt die Neueinreihung.
- Eine Umbenennung während des Ausfalls erkennt der Wächter, wenn der alte Pfad verschwunden und der neue
  hinzugekommen ist und dasselbe Tripel `(ino, mtime_ns, size)` in beiden Beständen jeweils genau einmal
  vorkommt. Dann geht die Sperre mit. Sonst zählen Löschung und neue Notiz getrennt, ohne Übertragung der Sperre.

Bei vorhandenem Vergleichsbestand zählt `faellig <k>` die neu eingereihten Pfade nach dem Hash-Vergleich.
Die zweite Logzeile erscheint nur, wenn der Wächter dabei unveränderte Inhalte erkannt hat.

```text
frische Instanz: <n> Pfade verglichen, abweichend dev …, ino …, mtime_ns …, size …; faellig <k>
unveraendert nach Neustart: <n> Pfade (Inhalt gleich dem zuletzt gemeldeten)
```

### Lokale Daten und Schreibrechte

Nur die Hintergrundarbeit braucht zusätzlich Schreibzugriff auf `~/.local/state/verknuepfen/`.
Dort liegen `zustand.json` (Uhr, Bestand und offene Arbeit), `waechter.log` (Start, Verarbeitung, Fehler,
übersprungene Suchen), `waechter.stderr.log` (stdout und stderr), die Hook-Sicherung und standardmäßig
`nachbarn.jsonl`. Das Linkprotokoll bleibt unter `~/.claude/hooks/auto-link.log`.
Pfade und Sperren sind privat. Laufzeitdaten, Sicherungen und
Hook-Konfigurationen nie mitliefern. Für manuelle Aufrufe gelten die bisherigen Schreibgrenzen.

Der manuelle Skill schreibt außerhalb des Vaults nur temporäre Dateien, die skriptverwaltete Sperrliste
sowie beim Indexieren die qmd-Konfiguration und den Cache. Eine Vault-Sicherung ist nur auf ausdrücklichen
Auftrag am genannten Ort erlaubt.

### Nachbarbelege auswerten

`nachbarn --mit-verlinkten` berücksichtigt auch schon verlinkte Treffer. Die Ausgabe nennt je Treffer
den Linkstatus, mit `--json` als Feld `verlinkt`. Ein Link in einer Richtung genügt. Auch dieser Modus
schreibt keine Links. Nur der Wächter protokolliert automatisch eine UTF-8-JSON-Zeile je Treffer:

| Feld | Inhalt |
|---|---|
| `zeit` | Beobachtungszeit nach ISO 8601 mit UTC-Offset |
| `notiz`, `nachbar` | Vault-relative NFC-Pfade mit `.md`, keine Notiztexte |
| `score` | Ähnlichkeit als endliche Zahl |
| `verlinkt` | `true` bei belegtem Link, `false` bei zwei stabilen Leseständen ohne Link, sonst `null` (unbekannt) |

Bei instabilem Lesestand ohne belegten Link bleibt der Status unbekannt. `belege` überspringt Zeilen mit
unbekanntem damaligem oder heutigem Status und gibt eine Sammelwarnung aus, auch mit `--alle`.

`belege` benötigt Python ab 3.13, ein Protokoll und eine numerische Schwelle.
`belege [--seit DATUM] [--alle]` vergleicht das Protokoll nur lesend mit dem heutigen Vault, ohne qmd-Abfrage.
`--seit` zählt ab dem angegebenen lokalen Kalendertag (`YYYY-MM-DD`, einschließlich). Es zählen nur damals
unverlinkte Paare ab der aktuellen `graph.schwelle`. Pro Paar zählt richtungsunabhängig der höchste Score,
die Ausgabe ist absteigend sortiert.

- `belege` zeigt die heute noch unverlinkten Paare.
- `belege --alle` zeigt zusätzlich die inzwischen verlinkten Paare und zählt sie.

## Hintergrund

Der Skill entstand in den Etappen 3 und 4 des Projekts „Knowledge Graph“. Er verlinkt Entitäten
und schlägt semantische Nachbarn vor. Der optionale Vault-Wächter führt diese Schritte nach Änderungen
aus jedem Editor aus. Unter `dienst_ordner` setzt der manuelle Lauf keine Personenlinks. Der Wächter
überspringt den gesamten Ordner. Ohne konfigurierten Dienstordner entfällt diese Grenze.

## Quellen

- Spec Knowledge Graph, Abschnitte 4 und 8
- Spec Vault-Wächter: Verknüpfen für jeden Schreiber
- Skill `lint`, Regel L1 (Entitäten, Quellen, Namensschlüssel)

## Dateistruktur

```
verknuepfen/
  SKILL.md
  SKILL.en.md
  README.md
  verknuepfen-overview.excalidraw   Diagramm (Quelle)
  verknuepfen-overview.png          Diagramm
  scripts/
    verknuepfen.py           CLI link, kandidaten, index, nachbarn, belege und atomarer Link-Kern
    belege.py                Nachbarprotokoll mit dem aktuellen Vault vergleichen
    waechter.py              Dienst, Startprüfung und Ereignisschleife
    waechter_watchman.py     Watchman-Uhr, Änderungen und Neustartabgleich
    waechter_zustand.py      Warteschlangen und eigene Schreibvorgänge
    waechter_link.py         iCloud und Verarbeitung einer fälligen Notiz
    waechter_stapel.py       Index, Nachbarsuche und JSONL
    waechter_umschalten.py   Hook-Sicherung, Status, Umschalten und Rückfall
    test_waechter*.py        Tests des Wächters
    test_belege.py           Tests der Auswertung
    nachbarn.py              Schritt 4: Einstellungen, Index, Abfrage, Ausschluss
    qmd_vektor.mjs           reine Vektorsuche ueber das qmd-SDK
    eichen.py                Schwelle eichen (schreibt nichts)
    offline_probe.sh         Offline-Beleg (nur mit VERKNUEPFEN_QMD_PROBE=1)
    test_verknuepfen.py      Tests
    test_nachbarn.py         Tests Schritt 4
    test_eichen.py           Tests der Eichung
    test_hook.py             Tests des Hooks
    testdaten/               erfundene Testvaults (link/, kandidaten/)
```

Lokale Betriebsdateien und die LaunchAgent-Plist liegen außerhalb dieses Verzeichnisses.
