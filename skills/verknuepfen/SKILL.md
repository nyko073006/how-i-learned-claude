---
name: verknuepfen
description: >
  Verknuepft Notizen in einem Obsidian-Vault mit Entitaeten (Personen, Firmen, Werkzeuge, Projekte):
  setzt Wikilinks auf erste Erwaehnungen, schlaegt neue Entitaeten und Beziehungen vor.
  Verwenden wenn der Nutzer "verknuepfen", "verlinke die notiz", "entitaeten verlinken", "link entities",
  "knowledge graph", "neue entitaeten", "kandidaten", "link note", "interlink" sagt, nach dem Schreiben
  einer Vault-Notiz und am Session-Ende vor der Daily Note.
version: 1.5.0
user-invocable: true
allowed-tools:
  - Read
  - Edit
  - Write
  - Bash
  - Glob
  - Grep
  - AskUserQuestion
---

## Vault-Pfad

`<VAULT>` steht in diesem Skill für den Pfad deines Obsidian-Vaults. Er steht in `~/.config/claude-skills/einstellungen.json` unter `vault`. `CLAUDE_SKILLS_EINSTELLUNGEN` kann eine andere Datei vorgeben. Lies den Pfad vor dem ersten Zugriff:

```bash
python3 -c 'import json,os;print(os.path.expanduser(json.load(open(os.path.expanduser(os.getenv("CLAUDE_SKILLS_EINSTELLUNGEN") or "~/.config/claude-skills/einstellungen.json")))["vault"]))'
```

Fehlt die Datei oder der Schlüssel oder ist der Wert leer, frag nach dem Pfad. Fehlt die Datei, lege sie mit `{"vault": "<Pfad>"}` an. Sonst trag den Pfad unter `vault` in die bestehende Datei ein und lass alle anderen Schlüssel unverändert.

# Verknuepfen Skill - Knowledge Graph im Vault

Du verlinkst Notizen mit den Entitaeten des Vaults und schlaegst vor, was fehlt. Die Zaehl- und Schreibarbeit macht
`scripts/verknuepfen.py` (nur Standardbibliothek). Links im Notiztext schreibst du nicht von Hand; die Ausnahmen
stehen unter Regeln.

## Vault

- **Pfad:** `<VAULT>/` (siehe Vault-Pfad oben). Die Skripte lesen ihn selbst aus der Einstellung `vault`; `--vault` geht vor.
  Fehlt beides, brechen sie mit Klartext und Exit 2 ab.
- **Dienstordner (optional):** Einstellung `dienst_ordner` in `~/.config/claude-skills/einstellungen.json`, ein
  Vault-relativer Ordner fuer dienstliche Notizen (z. B. `"02 Projekte/Dienst"`). Fehlt er oder ist er leer, gilt keine
  Notiz als dienstlich.
- **Entitaeten:** Notizen mit `type:` (Typen person, firma, werkzeug, projekt) und `aliases:`, siehe Lint L1.
  Ablage meist `04 Ressourcen/Entitäten/`.
- **Quellen und Ziele.** Dieselbe Ausschlussregel gilt an vier Stellen – für die Schreibquelle, die Entität als
  Linkziel, die Notiz im Index und den Nachbartreffer. Ausgeschlossen sind `memory/`, `06 Archiv/`, `Briefings/`,
  `00 Kontext/Claude.MD/`, Anhänge, generierte Dateien, Dateinamen mit führendem `_` und Systemdateien im Vault-Stamm.
  Auf jeder Ebene gelten zusätzlich die festen Ordnersegmente `SDD-Ledger` (genau) und `kopie` (Präfix).
  Diese beiden Tests betreffen nur Ordnernamen und bleiben auch bei eigener Liste `graph.ausschluss` aktiv.
- **Dienstordner.** Der Wächter schreibt dort gar nichts. Der gesamte konfigurierte `dienst_ordner` entfällt
  auch als Linkziel, im Index, als Suchausgangspunkt und als Treffer. Beim manuellen `link` bleibt eine
  Dienstnotiz als Quelle möglich, Personenlinks sind dort gesperrt.

Für den Handbetrieb brauchst du Python 3 und den Skill `lint` ab 1.9.0. Das Schreiben von Links setzt den
atomaren Dateitausch von macOS voraus. Der Handbetrieb funktioniert ohne Wächter und ohne Hook.

## Ausloeser

- Nutzer sagt `/verknuepfen`, "verlinke die Notiz" oder aehnlich.
- Nach dem Schreiben einer Notiz im Vault, auf Wunsch oder als Abschluss des Auftrags.
- Am Session-Ende vor der Daily Note.

## Aufruf

| Input | Verhalten |
|-------|-----------|
| `/verknuepfen NOTIZ` | Ablauf fuer eine Notiz (Schritte 1 bis 5) |
| `/verknuepfen` | Notizen, die diese Session geschrieben hat (Session-Ende) |
| `/verknuepfen kandidaten` | Nur Schritt 2 fuer den ganzen Vault: neue Entitaeten vorschlagen, ohne `--notiz` |
| `/verknuepfen --alle` | Alle Quellen. Eine Entscheidung des Nutzers, vorher Sicherung (siehe Grenzen) |

## Ablauf fuer eine Notiz

1. **Entitaeten verlinken.** Erste unverlinkte Erwaehnung je Entitaet (Titel und Aliase), nur Entitaeten:

   ```bash
   python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py link "NOTIZ" --dry-run
   python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py link "NOTIZ"
   ```

   Option `--json DATEI` schreibt Aenderungen und `not_written` (Notizen, die nicht geschrieben werden konnten).
2. **Kandidaten.** Namen, die in mindestens zwei Notizen ohne Entitaet vorkommen und wie Firma, Person oder Werkzeug
   aussehen, als neue Entitaet vorschlagen. Nur melden, nie anlegen. `--notiz` zeigt nur Kandidaten, die in dieser Notiz
   (mehrfach moeglich, absolut oder relativ zum Vault) vorkommen; gezaehlt wird weiter im ganzen Vault:

   ```bash
   python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py kandidaten --min 2 --notiz "NOTIZ"
   ```

   Ausgabe hoechstens 30 Zeilen; `--json DATEI` fuehrt je Kandidat `alle_notizen` mit allen Fundstellen. Fuer die Datei
   eine Temp-Datei (`mktemp`) nehmen, nie einen festen Pfad. Pruefe jeden Vorschlag mit Blick in die Notizen, bevor du ihn nennst.
   **Personen aus dem Dienst** (nach Kontext Arbeitgeber, Kollegium, also Kollegen, Klienten, Antragsteller) schlaegst du nie vor, auch wenn das Skript sie
   nennt, weil es nur nach Pfad filtert. Im Zweifel weglassen.
3. **Beziehungen.** Die Felder `kunde_von`, `nutzt` und `entschieden_in` im Frontmatter der Entitaet, von der die
   Beziehung ausgeht, setzt du selbst per Edit (Wert als `[[Ziel]]`, siehe Lint L4), aber nur, wo eine Notiz die
   Beziehung mit einem Satz belegt; Satz und Fundstelle (Datei, Zeile) nennen. Unklares ist ein Vorschlag, keine
   Aenderung. Das Skript setzt keine Beziehungen.
4. **Semantische Nachbarn.** Notizen mit aehnlichem Inhalt, lokal ueber qmd (Vektorsuche, kein Remote). Je geschriebener Notiz:

   ```bash
   python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py nachbarn --vault "<VAULT>" "NOTIZ"
   ```

   Ausgabe: standardmäßig bis zu fünf Zeilen `Verwandt: [[Name]] (0.xx)` oder eine Zeile `Schritt 4 übersprungen: <Grund>`; Exit 0
   in beiden Faellen, Exit 1, wenn die Notiz nicht im Vault liegt, Exit 2, wenn der Vault oder der Ordner der
   `--json`-Datei fehlt. Der Befehl schreibt nie in die Notiz. Die Vorschlaege kommen nur in den Bericht, du setzt daraus
   keinen Link. Links bleiben Schritt 1 und dem Urteil des Lesers. Die normale Suche lässt bereits von der
   Quelle verlinkte Ziele, die Notiz selbst und ausgeschlossene Treffer weg. `nachbarn --mit-verlinkten`
   liefert auch verlinkte Treffer mit Status (siehe „Nachbarbelege auswerten“). `graph.schwelle` ist der
   Mindestwert, `null` schaltet Schritt 4 aus. Daily Notes und technische Pruefnotizen tauchen oft auf; pruefe, ob der Treffer inhaltlich traegt,
   bevor du ihn nennst.
5. **Bericht.** Eine Zeile je Aenderung (`Notiz:Zeile [[Link]]`), eine Zeile je Vorschlag.

## Am Session-Ende

Dieselben Schritte fuer alle Notizen, die die Session geschrieben hat, einmal gesammelt, vor der Daily Note;
Schritt 2 mit `--notiz` und allen diesen Notizen in einem Aufruf.

Den Index nach Schritt 1 (`link`) auffrischen, damit die frisch verlinkten Notizen drin sind, und vor Schritt 4:

```bash
python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py index --vault "<VAULT>"
```

Das schreibt `~/.config/qmd/<index>.yml` aus den Einstellungen, ruft `qmd update`, `cleanup` und `embed` und prueft den
Index danach auf ausgeschlossene Pfade und fremde Collections. Der erste Lauf dauert lange (rund 24 Minuten fuer 1.300
Notizen), laenger als die Frist des Bash-Werkzeugs: den ersten Lauf im Hintergrund starten oder den Nutzer bitten, ihn
im Terminal zu starten. Danach nur geaenderte Notizen (Sekunden). Erst dann Schritt 4 je Notiz. Liegt unter dem Namen
schon eine fremde qmd-Konfiguration (andere Collection, anderer `path`, eigene Schluessel wie `global_context`), bricht
`index` mit Exit 1 ab und laesst sie unveraendert; dann einen anderen `graph.qmd_index` waehlen oder die Datei selbst
sichern.

## Regeln

- Kandidaten nur vorschlagen, nie anlegen.
- Beziehung nur mit belegendem Satz und Fundstelle, sonst Vorschlag. Gesetzt wird sie per Edit im Frontmatter
  (Schritt 3), nur in den drei Beziehungsfeldern.
- Links im Notiztext nicht von Hand setzen, sondern per `link`. Das Skript schuetzt Frontmatter, Codebloecke, Zitate, Inline-Code,
  bestehende Links, URLs, Hashtags, Pfade, Domains und Kommentare, und es haelt Tabellen heil.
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
  Du darfst das nur auf sein ausdrückliches Wort. Bearbeite nie die Sperrdatei, um einen Link zu erzwingen.
- **Beschädigte Sperrdatei.** Bei ungültigem Inhalt sichert das Skript vor dem Schreiben eine Kopie mit
  dem Zusatz `.kaputt-<Zeit>` neben der Sperrdatei (0600). Eine identische jüngste Kopie genügt.
  Das Skript warnt und arbeitet mit einer leeren Sperrliste weiter. Der Nutzer muss die bisherigen Sperren
  von Hand wiederherstellen. Scheitert das Lesen oder Sichern, bricht der Schreibzugriff ab.
- Die Dateisperre auf der Sperrliste wartet standardmäßig höchstens 10 Sekunden (`VERKNUEPFEN_SPERRFRIST`, Sekunden, auf 12 gekappt), danach bricht der Lauf mit "Sperre belegt" ab und laesst die Notiz unveraendert.
- **Datenschutz.** Die Suche und das Embedding laufen lokal. Zusätzlich zur Quellregel gelten für Index, Abfrage und Treffer
  die festen Muster `.obsidian/**`, `.trash/**`, `07 Anhaenge/**` und `graph.ausschluss` (Vorgabe
  `03 Bereiche/Finanzen/**`, `memory/**`). Die eigene Liste ersetzt nur diese Vorgabe und sperrt keine
  zusätzlichen Linkziele oder Schreibquellen. Ein Fremdmodell in der qmd-Konfiguration (`http(s)` oder
  Modell ohne `hf:`) blockiert `index` und `nachbarn`. Nur der Nutzer ändert
  `einstellungen.json` (Ausschluss, Schwelle). Du schlägst Änderungen höchstens vor.
- Notizen aenderst du nur ueber `link`, mit genau zwei Ausnahmen per Edit: die Beziehungsfelder `kunde_von`,
  `nutzt` und `entschieden_in` im Frontmatter einer Entitaet, wenn eine Notiz die Beziehung belegt (Schritt 3), und
  ein gesperrter Link auf ausdrueckliches Wort des Nutzers (Sperrliste). Die Sperrdatei unter `~/.claude/hooks/` schreibt nur das Skript. Sonst nichts
  ausserhalb des Vaults schreiben ausser Temp-Dateien (`mktemp`); Ausnahme `index`: Es schreibt
  `~/.config/qmd/<index>.yml` und den qmd-Cache unter `~/.cache/qmd`.

## Schritt 4: Einrichtung und Einstellungen

- Installation: `npm install -g @tobilu/qmd@2.8.3` (npm 11 sperrt Install-Skripte, qmd laeuft trotzdem), Python ab 3.13,
  Node ab 22. Das Modell (embeddinggemma-300M, rund 330 MB) laedt der erste `index`-Lauf einmal herunter.
- Abfrage ueber `scripts/qmd_vektor.mjs` (qmd-SDK `store.searchVector`, nur das Embedding-Modell, rund 2 s je Abfrage),
  nicht ueber `qmd vsearch`: Das laedt je Abfrage ein zweites Modell zur Erweiterung, und sein Score ist dann kein
  reiner Kosinus.
- Einstellungen: `~/.config/verknuepfen/einstellungen.json` (Pfad ueber `VERKNUEPFEN_EINSTELLUNGEN`), bei jedem Lauf
  frisch gelesen. Schluessel unter `graph`: `ausschluss` (Liste, ersetzt die Vorgabe ganz, also alle Muster eintragen),
  `schwelle` (Zahl mit Punkt, z. B. `0.37`; `null` = Schritt 4 aus), `max_nachbarn` (5), `qmd_index` (`vault`),
  `qmd_frist` (30 s). Ein Wert mit falschem Typ gilt nicht: Dann greift die Vorgabe, mit Warnung.
- Eichung der Schwelle: `python3 -I ~/.claude/skills/verknuepfen/scripts/eichen.py --vault "<VAULT>" "Paarliste.md"`
  mit Zeilen `- [[A]] | [[B]] | verwandt|nicht`; `--einstellungen <Datei>` liest eine andere Einstellungsdatei statt
  der Vorgabe. Druckt Scores, Schwelle und Trefferquote, schreibt nichts. Die Schwelle traegt der
  Nutzer in `einstellungen.json` ein. Die Paarliste ist privat und gehoert nicht in den Skill.
- Bekannte Grenze: Die fuenf besten Treffer liegen fast immer ueber der Schwelle, sie schneidet also selten etwas ab.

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

### Dateistruktur

Die Dienstskripte und `belege.py` liegen in `scripts/`. Der Dienst nutzt `waechter_watchman.py` für Ereignisse,
`waechter_zustand.py` für Warteschlangen, `waechter_link.py` für einzelne Notizen und `waechter_stapel.py`
für Nachbarstapel. Die Dienstumstellung gehört nicht zum manuellen Skill-Aufruf.

## Grenzen und Abweichungen

- Lint L1 zaehlt seit lint 1.9.0 mit `vorschau()` aus `verknuepfen.py`, also genau die Stellen, die `link --alle` setzen
  wuerde; nach einem vollen Lauf ist L1 in der Regel 0 (steckt die erste Erwaehnung eines kuerzeren Namens in einem laengeren,
  etwa „Claude“ in „Claude Code“, setzt die kuerzere Entitaet erst der naechste Lauf). Die alte Zaehlung jeder Erwaehnung steht im Lint als „Erwähnungen gesamt“:
  Sie enthaelt zusaetzlich, was `/verknuepfen` schuetzt (Ueberschriften, Zitate und Callouts, eingerueckter Code,
  Hashtags, Pfade, Domains, Kommentare, Referenzlinks, Fussnoten, `00 Kontext/Claude.MD/`, Wurzel-Systemdateien) und
  absichtlich nicht behebt (gesperrte Entitaeten, Links mit Alias in Tabellenzeilen). Wer die Link-Regel aendert, aendert
  damit auch Lint L1; der Test `test_lint_l1_danach_leer_gesamt_nur_geschuetzte_funde` haelt beide zusammen.
- iCloud-Platzhalter: `link --alle`, `kandidaten`, `index`, `nachbarn NOTIZ`, `belege` und `eichen.py` laden vor dem Lesen alle Notizen, deren Inhalt nur in
  iCloud liegt (`vault_lint.platzhalter_laden`: `brctl download` je Datei, warten hoechstens `icloud_frist` Sekunden,
  Vorgabe 600, `0` = aus; Dateien, die `brctl` ablehnt, etwa in Google Drive, nicht abwarten; meldet `brctl` „outside of any CloudDocs app library“, liegt der Vault nicht in iCloud und das Vorabladen bricht ab; Meldung auf stderr). `link NOTIZ...` lädt nicht vorab.
- Ein voller Lauf `link --alle` ist eine Entscheidung des Nutzers. Vorher den
  [Wächter stoppen](#vorübergehend-stoppen-und-wieder-starten) und den Vault sichern. Die Sicherung legt
  der Nutzer an. Oder du legst auf sein Wort eine Kopie des Vaults an dem Ort an, den er nennt; das ist die zweite
  Ausnahme von "nichts ausserhalb des Vaults schreiben" und gilt nur fuer genau diesen Ort. Erst mit `--dry-run` zeigen.
  Die Ausgabe hat rund 1.200 Zeilen; deshalb mit `--json` in eine Temp-Datei schreiben und die Datei auswerten, statt
  die Ausgabe zu lesen:

  ```bash
  out="$(mktemp)"
  python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py link --alle --dry-run --json "$out" | tail -n 1
  ```

  Waehrend des Laufs (Sicherung, Trockenlauf und `link --alle`) dürfen weder der Wächter noch andere Sitzungen in den Vault schreiben; sonst
  fehlt deren Aenderung in der Sicherung, und Notizen, die sich seit dem Lesen geaendert haben, bleiben ungeschrieben.

## Tests

```bash
python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts
```
