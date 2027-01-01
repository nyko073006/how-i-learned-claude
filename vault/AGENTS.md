# Vault-Regeln SecondBrain

Einzige Regeldatei für alle KIs; `CLAUDE.md` bindet sie nur ein. Ausführlich: `00 Kontext/Vault-Handbuch.md` (Daily Notes, Research, Skills), `00 Kontext/Projekt-Struktur.md` (Projekte). Dort nur den nötigen Abschnitt lesen.

## Ablage

- `00 Kontext/`: Profil, Angebot, ICP, Branding. Vor Mails, Angeboten und Content lesen. `Design-Stack.md` gilt für UI in allen Repos.
- `01 Inbox/`: alles ohne klaren Platz.
- `02 Projekte/`: Projekte mit Ziel und Ende. `03 Bereiche/`: Dauerthemen, auch `Skills/`. Bereiche und Ressourcen sind immer Ordner.
- `04 Ressourcen/`: Wissen, `Research/` für Recherchen.
- `05 Daily Notes/`: Logbuch. `06 Archiv/`: nur auf Anweisung dorthin verschieben. `07 Anhaenge/`: Bilder, PDFs.

„Merk dir das“ geht dorthin, wo es thematisch hingehört: Schreibregeln nach `00 Kontext/Schreibstil.md`, Projektinfos ins Projekt, Technisches nach `04 Ressourcen/`, Vault-Regeln in diese Datei. Im Zweifel `01 Inbox/` und sagen.

## Notizen

- Deutsch und Englisch sind gleichberechtigt. Eine Idee pro Notiz, Verknüpfung per `[[Wikilink]]`, Verweis statt Kopie.
- Dateiname in normaler Schreibweise: `Beschreibender Name.md`.
- Frontmatter immer mit `tags`, `status` (aktiv/abgeschlossen/pausiert), `date`, `source: <ki-name>`, `chat_url` (sonst `unbekannt`).
- Beim Anlegen oder Verschieben kurz sagen, warum. Vor Löschen oder Überschreiben fragen.

## Daily Notes

- Eine Datei pro Tag: `05 Daily Notes/YYYY-MM-DD.md`. Andere Sitzungen schreiben mit: frisch lesen, nur den eigenen Abschnitt ändern.
- Je Projekt oder Bereich ein Abschnitt `## <Name> #<tag>`, der Tag auch im Frontmatter (plus `daily`). Darunter `> [!info] Via <KI-Name> — [[<Hub oder Übersicht>]]`.
- Drei bis fünf Zeilen: Ergebnis, Entscheidungen als Link, Offenes. Messwerte und Verlauf gehören in Projektnotiz oder Handoff. Ohne Projektbezug nach `01 Inbox/`.
- Hubs ziehen die Einträge per Dataview, dort nichts von Hand nachtragen.
- Beim Lesen nur den Abschnitt des eigenen Projekts: `grep -n '#<tag>'`.

## Projekte und Entscheidungen

- „Neues Projekt“, „lege ein Projekt an“, „erstelle ein Projekt für …“: erst die 9 Fragen aus `00 Kontext/Workflows/Projekt-Anlegen.md`, außer bei „ohne Fragen“ oder „Standard“. Immer ein Ordner nach `00 Kontext/Projekt-Struktur.md`, nie eine Einzeldatei.
- Vor allem zu Backlog, Entscheidungen (ADR), Risiken oder Financials zuerst `Projekt-Governance.md` des Projekts lesen, dann den passenden Abschnitt unter „Trigger-Saetze“ in `Projekt-Struktur.md`.
- Aufgaben leben im Backlog-Tool, Wissen im Vault. Entscheidungen: eine Datei in `Decisions/`, Besprechungen in `Meetings/`.

## Recherchen

- Ein Dokument: `04 Ressourcen/Research/YYYY-MM-DD Thema.md`. Gehört sie zu einem Projekt, in dessen `Research/`.
- Mehrere Dokumente, Grafiken, über 2000 Wörter oder „archiviere das komplett“, „leg das als Research-Paket ab“, „speicher das vollständig mit allen Dokumenten“: Ordner mit `README.md` nach Handbuch, Abschnitt „Deep Research ablegen“. Nichts kürzen.

## Überblick und Ende

- „Was ist aktuell?“, „Wo war ich?“ oder Start ohne konkreten Auftrag: `Index.md` lesen (bei altem `generated_at` zusätzlich die letzten Daily Notes) und anbieten, `01 Inbox/` einzusortieren.
- Nach Arbeit mit bleibendem Ergebnis: Daily Note, neue Erkenntnisse an ihren Platz.
- Fehler in `Fehlerlog.md` des Projekts oder Bereichs: Datum, Ursache, Gegenmaßnahme, höchstens drei Zeilen. Vor größerer Arbeit dort lesen.
- Skill geändert: auch `03 Bereiche/Skills/<skill-name>.md` nachziehen.
- Keine Zugangsdaten in Notizen.
