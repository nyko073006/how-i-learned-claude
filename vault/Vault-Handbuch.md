---
tags:
  - kontext
  - vault-regeln
status: aktiv
date: 2027-01-01
source: claude
chat_url: unbekannt
---

# Vault-Handbuch

Einzelheiten zu den Kurzregeln in `AGENTS.md`, am 01.01.2027 wortgleich aus der alten `CLAUDE.md` ausgelagert. Nur den Abschnitt lesen, den die Aufgabe braucht. Bei Widerspruch gilt `AGENTS.md`.

## Daily-Note-Pattern (Projekt-Hub-Integration)

Daily Notes sind die **SSoT fuer Tagesaktivitaeten**. Projekt-Hubs ziehen daraus automatisch via Dataview, das heisst **der Hub wird fuer Tages-Infos nicht manuell gepflegt**.

### Schreib-Regeln fuer Daily Notes

1. **Ein File pro Tag** — `05 Daily Notes/YYYY-MM-DD.md`, chronologische Sortierung.
2. **Projekt-Sektionen** — jede Session/jedes Thema bekommt eine H2-Sektion `## <Projekt> #<tag>`, z.B. `## Beispiel-Projekt #beispiel-projekt`.
3. **Tags im Frontmatter** — pro beruehrtem Projekt ein Tag (plus Standard `daily`). Beispiel:
   ```yaml
   tags:
     - daily
     - beispiel-projekt
     - mein-projekt
   ```
4. **Wikilink zum Projekt-Hub** — in jeder Projekt-Sektion oben: `> [!info] Via <KI-Name> — [[<Projekt> PMO HUB]]`
5. **Inhalt** je Sektion: was wurde gemacht, Entscheidungen (mit Wikilinks zu ADRs), Offene Punkte. Keine Duplikation — Entscheidungen leben in `Decisions/`, die Daily nennt nur den Titel + Wikilink.
6. **Immer projektbezogen.** Jede Sektion gehoert zu genau einem Projekt (`02 Projekte/`) oder Bereich (`03 Bereiche/`) und traegt dessen Tag plus Wikilink auf Hub oder Uebersicht. Sektionen ohne Projekt- oder Bereichsbezug gibt es nicht; was keinem zugeordnet werden kann, kommt in `01 Inbox/`. Inhalt nur, was die naechste Session dieses Projekts braucht. Grund: Token sparen. Eine KI liest beim Start nur die Sektionen ihres Projekts, nie die ganze Daily Note.
7. **Kurz.** Je Session drei bis fuenf Zeilen: Ergebnis, Entscheidungen als Wikilink, Offenes, Link auf Handoff oder Projektnotiz. Messwerte, Rulings, Verlauf und Fehleranalyse stehen dort, nicht in der Daily Note. Grund: Die Daily Notes waren im Median 16 KB gross (17.11.2026), doppelten die Handoffs und wurden selten gelesen (9-mal in 14 Tagen).

### Projekt-Hub nutzt Dataview — keine manuelle Pflege

Jeder Projekt-Hub (z.B. `02 Projekte/Beispiel-Projekt/Beispiel-Projekt - PMO HUB.md`) hat eine Sektion `## Tagesaktivitaeten` mit einer Dataview-Query:

````markdown
## Tagesaktivitaeten

```dataview
LIST file.link
FROM "05 Daily Notes"
WHERE contains(file.tags, "#<projekt-tag>")
SORT file.name DESC
LIMIT 30
```
````

Der Hub zeigt damit automatisch die letzten 30 Tage an denen am Projekt gearbeitet wurde. Keine Redundanz.

### SSoT-Regeln (was wird WO geschrieben)

| Datenart | SSoT (schreiben) | Wo sichtbar |
|----------|-----------------|-------------|
| Tagesaktivitaeten | `05 Daily Notes/YYYY-MM-DD.md` | Projekt-Hub §Tagesaktivitaeten (Dataview) |
| Entscheidungen (ADRs) | `02 Projekte/<projekt>/Decisions/ADR-XX.md` | Hub §ADRs (manuelle Index-Tabelle) |
| Komponenten-Status | `02 Projekte/<projekt>/Components/*.md` | Hub §Components (Wikilinks) |
| Sprint-Retros | `journal/sprint-*.md` im Projekt-Repo + Mirror `04 Ressourcen/<projekt>/sprints/` | `04 Ressourcen/<projekt>/learnings.md` (Dataview) |
| Meetings | `02 Projekte/<projekt>/Meetings/YYYY-MM-DD.md` | Hub §Meetings (Dataview oder Wikilinks) |
| Research | `02 Projekte/<projekt>/Research/*.md` | Hub §Research (manuelle Verweise) |

Regel: **Schreiben im SSoT, Hub zeigt nur.** Wenn Inhalt an mehreren Stellen stehen muss → Wikilink statt Copy-Paste.

### Beispiel-Struktur einer Daily Note

```markdown
---
tags:
  - daily
  - beispiel-projekt
  - mein-projekt
date: 2026-04-18
source: claude
chat_url: https://claude.ai/chat/...
---

# 2026-04-18

## Beispiel-Projekt #beispiel-projekt

> [!info] Via Claude — [[Beispiel-Projekt - PMO HUB]]

### Was wurde gemacht
- v0.6.0 Blueprint-Ordner angelegt
- ADR-10 revidiert nach Deep-Research

### Entscheidungen
- [[Decisions/ADR-10 Beispiel-Entscheidung]] — Begruendung kurz erklaert

### Offen fuer naechste Session
- [ ] Naechsten Schritt umsetzen (Ticket-ID im Backlog-Tool)

## Mein Projekt #mein-projekt

> [!info] Via Claude — [[Mein Projekt PMO HUB]]

...
```

## Deep Research ablegen

Wenn der Nutzer eine Deep Research durchfuehrt oder mehrere zusammenhaengende Research-Ergebnisse produziert, gilt:

### Einfache Research (ein Thema, ein Dokument)
Direkt als Einzeldatei in `04 Ressourcen/Research/` im Format:
```
YYYY-MM-DD Thema.md
```

### Komplexe Research (mehrere zusammenhaengende Dokumente oder mit Grafiken)
Als Ordner in `04 Ressourcen/Research/` anlegen:
```
YYYY-MM-DD Thema/
├── README.md                     ← Einstiegs-Zusammenfassung mit Wikilinks
├── 01-Dokument-Name.md           ← Erstes Original-Dokument (vollstaendig)
├── 02-Dokument-Name.md           ← Weiteres Original-Dokument (vollstaendig)
├── 03-Dokument-Name.md           ← ...
└── assets/
    └── grafik.svg                ← Diagramme, Bilder, Artefakte
```

Regeln fuer komplexe Research:
- `README.md` ist der Einstieg: kurze Zusammenfassung, Kernerkenntnisse, offene Punkte, Wikilinks zu allen Unter-Dokumenten
- Alle im Chat erzeugten Artefakte (Research-Dokumente, Prompts, Grafiken, Diagramme) werden VOLLSTAENDIG abgelegt — nicht gekuerzt oder paraphrasiert
- Grafiken und Diagramme kommen als SVG/PNG in den `assets/` Unterordner und werden via `![[dateiname.svg]]` in die passende Markdown-Datei eingebettet
- Unter-Dokumente nutzen `parent: "[[README]]"` im Frontmatter fuer Navigation in beide Richtungen
- Dateinamen mit Prefix-Nummern (`01-`, `02-`, `03-`) fuer empfohlene Lesereihenfolge
- Tracking-Regeln (`source:`, `chat_url:`) gelten in jeder einzelnen Datei

### Trigger-Befehle
Wenn der Nutzer einen dieser Saetze verwendet, nutze automatisch das Komplex-Research-Muster:
- "archiviere das komplett"
- "leg das als Research-Paket ab"
- "speicher das vollstaendig mit allen Dokumenten"

Im Zweifel das Komplex-Muster. Mehrere Deep Researches zum gleichen Thema, Grafiken/Diagramme, oder Dokumente >2000 Woerter sind klare Indikatoren fuer das Komplex-Muster.

## Skills-Dokumentation

Die qualitative Dokumentation aller KI-Skills liegt zentral in `03 Bereiche/Skills/`. Das SecondBrain ist die Single Source of Truth fuer Skill-Wissen — nicht der Skill-Ordner selbst.

### Drei-Ebenen-Modell

| Ebene | Zweck | Ort |
|-------|-------|-----|
| Implementation | SKILL.md, scripts/, templates/ | `~/.claude/skills/` (oder analog fuer andere KIs) |
| Code & Versioning | README.md, Changelog | [[GitHub]]: `<dein-handle>/<skill-repo>` |
| Wissen & Kontext | Doku, Zusatzinfos, Verknuepfungen | SecondBrain: `03 Bereiche/Skills/` |

### Regeln

- Pro Skill eine Datei: `03 Bereiche/Skills/<skill-name>.md`
- Frontmatter: `tags: [ki-skill]`, `skill`, `version`, `aktualisiert`, `status`
- Skills koennen auf Kontext im SecondBrain verweisen statt eigene Referenzen mitzuschleppen (z.B. Farbschema aus `00 Kontext/Branding.md`, Schreibstil aus `00 Kontext/Schreibstil.md`)
- Bei jeder Skill-Aenderung auch die Doku in `03 Bereiche/Skills/` aktualisieren
