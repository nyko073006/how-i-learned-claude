---
name: verknuepfen
description: >
  Links notes in an Obsidian vault to entities (people, companies, tools, projects): adds wikilinks
  on first mentions and proposes new entities and relations.
  Use when the user says "verknuepfen", "link the note", "link entities", "knowledge graph", "new entities",
  "candidates", "interlink", after writing a vault note, and at session end before the daily note.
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

## Vault path

`<VAULT>` in this skill stands for the path of your Obsidian vault. It is stored in `~/.config/claude-skills/einstellungen.json` under `vault`. `CLAUDE_SKILLS_EINSTELLUNGEN` can specify a different file. Read the path before the first access:

```bash
python3 -c 'import json,os;print(os.path.expanduser(json.load(open(os.path.expanduser(os.getenv("CLAUDE_SKILLS_EINSTELLUNGEN") or "~/.config/claude-skills/einstellungen.json")))["vault"]))'
```

If the file or the key is missing or the value is empty, ask for the path. If the file is missing, create it with `{"vault": "<path>"}`. Otherwise set `vault` in the existing file and leave all other keys unchanged.

# Verknuepfen Skill - Knowledge Graph in the vault

You link notes to the vault's entities and propose what is missing. `scripts/verknuepfen.py` (standard library only)
does the counting and writing. You do not write links into the note text by
hand; the exceptions are listed under Rules.

## Vault

- **Path:** `<VAULT>/` (see Vault path above). The scripts read it from the setting `vault`; `--vault` wins. If neither
  is set they stop with a plain message and exit 2.
- **Work folder (optional):** setting `dienst_ordner` in `~/.config/claude-skills/einstellungen.json`, a vault-relative
  folder for work notes (e.g. `"02 Projekte/Dienst"`). Missing or empty means no note counts as work.
- **Entities:** notes with `type:` (types person, firma, werkzeug, projekt) and `aliases:`, as in Lint L1.
  Usually under `04 Ressourcen/Entitäten/`.
- **Sources and targets.** Apply the same exclusions to notes being edited, entities used as link targets,
  notes in the index and neighbour results. Skip `memory/`, `06 Archiv/`, `Briefings/`, `00 Kontext/Claude.MD/`,
  attachments, generated files, filenames beginning with `_` and system files at the vault root. At any depth,
  a folder named exactly `SDD-Ledger` or starting with `kopie` excludes its subtree. These two rules apply to
  folder names only and remain in force with a custom `graph.ausschluss` list.
- **Work notes.** The watcher never writes anywhere under `dienst_ordner`. The entire folder is excluded from
  link targets, indexing, queries and results. Manual `link` can still process a work note as a source but
  cannot add links to people there.

Manual use requires Python 3 and the `lint` skill (1.9.0 or later). Writing links requires atomic file
exchange on macOS. No watcher or hook is required for manual use.

## Triggers

- The user says `/verknuepfen`, "link the note" or similar.
- After writing a note in the vault, on request or as the closing step of a task.
- At session end before the daily note.

## Usage

| Input | Behaviour |
|-------|-----------|
| `/verknuepfen NOTE` | Flow for one note (steps 1 to 5) |
| `/verknuepfen` | Notes this session wrote (session end) |
| `/verknuepfen kandidaten` | Step 2 only, for the whole vault: propose new entities, without `--notiz` |
| `/verknuepfen --alle` | All sources. A decision for the user, back up first (see limits) |

## Flow for one note

1. **Link entities.** First unlinked mention per entity (title and aliases), entities only:

   ```bash
   python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py link "NOTE" --dry-run
   python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py link "NOTE"
   ```

   `--json FILE` writes the changes and `not_written` (notes that could not be written).
2. **Candidates.** Names that appear in at least two notes without an entity and look like a company, person or
   tool are proposed as new entities. Report only, never create. `--notiz` shows only candidates that occur in that note
   (repeatable, absolute or relative to the vault); counting stays vault-wide:

   ```bash
   python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py kandidaten --min 2 --notiz "NOTE"
   ```

   Output is at most 30 lines; `--json FILE` lists `alle_notizen` (all locations) per candidate. Use a temp file
   (`mktemp`) for it, never a fixed path. Check each proposal against the notes before naming it.
   **Day-job people** (by context employer, work, colleagues, i.e. coworkers, clients, applicants) are never proposed, even when the script lists them,
   because it filters by path only. When in doubt, leave them out.
3. **Relations.** You set the fields `kunde_von`, `nutzt` and `entschieden_in` in the frontmatter of the entity the
   relation starts from yourself with Edit (value as `[[target]]`, see lint L4), but only where a note proves the
   relation with a sentence; name the sentence and location (file, line). Anything unclear is a proposal, not a
   change. The script sets no relations.
4. **Semantic neighbours.** Notes with similar content, found locally through qmd (vector search, no remote). For each note written:

   ```bash
   python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py nachbarn --vault "<VAULT>" "NOTE"
   ```

   Output: by default, up to five lines `Verwandt: [[Name]] (0.xx)` or one line `Schritt 4 übersprungen: <reason>`; exit 0 in both
   cases, exit 1 if the note is not in the vault, exit 2 if the vault or the folder of the `--json` file is missing.
   The command never writes to the note. Suggestions go into the report only; you set no link from them. Links
   stay with step 1 and the reader's judgement. By default, the search skips targets already linked
   from the source, the source itself and excluded results. Use `nachbarn --mit-verlinkten` for the status
   of linked and unlinked hits (see Reviewing neighbour evidence). `graph.schwelle` sets the minimum score.
   A value of `null` disables step 4. Daily notes and
   technical check notes show up often; check that a hit holds up on content before you name it.
5. **Report.** One line per change (`note:line [[link]]`), one line per proposal.

## At session end

The same steps for every note the session wrote, collected once, before the daily note; step 2 with `--notiz` and
all those notes in one call.

Refresh the index after step 1 (`link`), so the freshly linked notes are in it, and before step 4:

```bash
python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py index --vault "<VAULT>"
```

This writes `~/.config/qmd/<index>.yml` from the settings, runs `qmd update`, `cleanup` and `embed`, then checks the
index for excluded paths and foreign collections. The first run is slow (about 24 minutes for 1,300 notes); after
that only changed notes are processed (seconds). The first run takes longer than the Bash tool's time limit: start it
in the background or ask the user to start it in a terminal. Then step 4 for each note. If a foreign qmd configuration
already exists under that name (another collection, another `path`, own keys such as `global_context`), `index` stops
with exit 1 and leaves it untouched; choose another `graph.qmd_index` or back the file up yourself.

## Rules

- Candidates are only proposed, never created.
- A relation needs a proving sentence and location, otherwise it is a proposal. It is set with Edit in the
  frontmatter (step 3), in the three relation fields only.
- Do not set links in the note text by hand, use `link`. The script protects frontmatter, code blocks, quotes, inline code, existing
  links, URLs, hashtags, paths, domains and comments, and keeps tables intact.
- **Atomic writes.** Both manual `link` and the watcher stage the new text in the same directory, verify content,
  modification time and file identity just before the swap, then check the displaced file. Without `RENAME_SWAP`
  support they skip the write. On conflict the script tries to restore the other writer's version or reports
  its backup path. The watcher queues another attempt. The inode changes and Obsidian reloads the note.
  If copying the creation date and attributes fails, the script warns and the displayed creation date may change.
  One accepted risk remains during the swap. A late write through an open handle to the old inode can be lost.
- **Removed links.** The script records entity links it adds or observes in `~/.claude/hooks/auto-link-sperre.json`.
  Once removed, those links stay blocked. When the watcher can identify a rename unambiguously, the block follows
  the new path. It cannot observe a manual link added and removed within one quiet period. The user can restore a
  blocked link by hand. Do so yourself only on explicit request. Never edit the block list to force a link.
- **Damaged block list.** If the contents are invalid, the script saves a copy next to the file with the
  suffix `.kaputt-<time>` (0600) before writing. It reuses the latest copy if identical. The script warns
  and proceeds with an empty list. The user must restore the previous blocks manually. If reading or
  backing up the file fails, the script aborts the write.
- The file lock on the block list waits up to 10 seconds by default (`VERKNUEPFEN_SPERRFRIST`, seconds, capped at 12), then the run aborts with "Sperre belegt" and leaves the note unchanged.
- **Privacy.** Search and embedding run locally. In addition to the source rules, indexing, queries and results use
  the fixed patterns `.obsidian/**`, `.trash/**`, `07 Anhaenge/**` and `graph.ausschluss` (default
  `03 Bereiche/Finanzen/**`, `memory/**`). A custom list replaces only these defaults and does not
  restrict link targets or edits. A foreign model in the qmd configuration (`http(s)` or a model
  without the `hf:` prefix) blocks `index` and `nachbarn`. Only the user changes
  `einstellungen.json` (exclusions, threshold). You may suggest changes.
- Change notes only through `link`, with exactly two exceptions by Edit: the relation fields `kunde_von`, `nutzt`
  and `entschieden_in` in an entity's frontmatter when a note proves the relation (step 3), and a blocked link on the
  user's explicit word (block list). Only the script writes the block file under `~/.claude/hooks/`. Otherwise write
  nothing outside the vault except temp files (`mktemp`); exception `index`: it writes `~/.config/qmd/<index>.yml`
  and the qmd cache under `~/.cache/qmd`.

## Step 4: setup and settings

- Install: `npm install -g @tobilu/qmd@2.8.3` (npm 11 blocks install scripts, qmd works anyway), Python 3.13+,
  Node 22+. The first `index` run downloads the model (embeddinggemma-300M, about 330 MB) once.
- Queries go through `scripts/qmd_vektor.mjs` (qmd SDK `store.searchVector`, embedding model only, about 2 s per
  query), not `qmd vsearch`: that loads a second model for query expansion on every call, and its score is then no
  longer a pure cosine.
- Settings: `~/.config/verknuepfen/einstellungen.json` (path via `VERKNUEPFEN_EINSTELLUNGEN`), read fresh on every
  run. Keys under `graph`: `ausschluss` (list, replaces the default entirely, so list every pattern), `schwelle`
  (a number with a decimal point, e.g. `0.37`; `null` = step 4 off), `max_nachbarn` (5), `qmd_index` (`vault`),
  `qmd_frist` (30 s). A value of the wrong type does not count: the default applies, with a warning.
- Calibrating the threshold: `python3 -I ~/.claude/skills/verknuepfen/scripts/eichen.py --vault "<VAULT>" "pairs.md"`
  with lines `- [[A]] | [[B]] | verwandt|nicht`; `--einstellungen <file>` reads another settings file instead of the
  default. Prints scores, threshold and hit rate, writes nothing. The user enters the
  threshold in `einstellungen.json`. The pair list is private and does not belong in the skill.
- Known limit: the top five hits almost always lie above the threshold, so it rarely cuts anything.

## Optional macOS vault watcher

Manual use works without hooks or a service. Watchman (`/opt/homebrew/bin/watchman`) monitors Markdown
changes from any editor and iCloud. The local launchd agent `local.verknuepfen.vault-waechter` runs
`scripts/waechter.py` with Homebrew Python (`/opt/homebrew/bin/python3 -I`) and needs access
to the vault. The watcher handles steps 1 and 4 only. Step 4 needs Node, qmd and the local model described above.

**Upgrading?** As of 1.5.0, the label is `local.verknuepfen.vault-waechter`.
If your existing plist uses a different label, first unload the old agent and confirm it is gone:

```bash
launchctl bootout "gui/$(id -u)/<old-label>"
launchctl print "gui/$(id -u)/<old-label>"
```

Only remove the old plist once `launchctl print` exits with 113 and „Could not find service“. On any
other result, delete nothing and stop. The file was usually named `<old-label>.plist`; before deleting, confirm
with `plutil -extract Label raw <file>` that it carries that label. Only then load the new agent.

Order matters: in the default call (without `--label`), `waechter_umschalten.py` only knows the new label.
It cannot see an old agent: if only that one is loaded, `pruefen` reports „Dienst geladen: nein“, and after `rueckfall` the hooks and
the old watcher would run side by side.

Use these plist settings (expand `~` to an absolute path).

- `RunAtLoad: true` starts the agent when loaded. `KeepAlive` with `SuccessfulExit: false` restarts it only after
  an unsuccessful exit. Set both `ThrottleInterval` and `ExitTimeOut` to 60 seconds.
- In `EnvironmentVariables`, include `/opt/homebrew/bin` and `~/.npm-global/bin` in `PATH` for `node` and `qmd`.
- Set both `StandardOutPath` and `StandardErrorPath` to `~/.local/state/verknuepfen/waechter.stderr.log`.

### Settings

Add `waechter` alongside `graph` in `~/.config/verknuepfen/einstellungen.json`. These are the defaults:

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

The service checks `an` at startup. Setting it to `true` alone does not install or load the agent. Both
intervals take positive values in seconds. A wrong type triggers a warning and the corresponding default.

### Temporarily stopping and restarting the watcher

This section applies after migration with both hooks disabled. Skip it after a successful `rueckfall`,
when `pruefen` exits with status 0.
Stop a running watcher before the backup, dry run and `link --alle`. On SIGTERM it saves its state.
The hooks stay disabled and the plist stays in place.

```bash
launchctl bootout "gui/$(id -u)/local.verknuepfen.vault-waechter"
/opt/homebrew/bin/python3 -I ~/.claude/skills/verknuepfen/scripts/waechter_umschalten.py pruefen
```

Start the backup only when `pruefen` prints `Dienst geladen: nein` and exits with status 4.
With both hooks disabled, the message `Vollstaendiger Ausfall: keine Hooks aktiv und Dienst nicht geladen`
is expected during the pause.

After the run, reload the watcher you stopped and look for a new `bereit` line in `waechter.log`.

```bash
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/local.verknuepfen.vault-waechter.plist"
```

### Switching, checking readiness and rolling back

**Never run auto-link hooks and the watcher together.** The local plist belongs at
`~/Library/LaunchAgents/local.verknuepfen.vault-waechter.plist`. The skill ships without that file or hook configurations.

To migrate existing Claude and Codex hooks, replace `<command>` with `sichern`, `umschalten --laden` or `pruefen`.
Use `rueckfall` only to restore the hooks.

```text
/opt/homebrew/bin/python3 -I ~/.claude/skills/verknuepfen/scripts/waechter_umschalten.py <command>
```

1. `sichern` reads `~/.claude/settings.json` and `~/.codex/hooks.json`. It saves the entries for Claude's `auto-link-entities.py` and Codex's `auto-link-notes.py`
   with their positions in `~/.local/state/verknuepfen/hooks-vor-waechter.json` (0600).
2. Before writing anything, `umschalten --laden` checks that each hook script has an unambiguous path and is
   readable. It then removes both entries and loads the agent. The scripts stay in place.
3. `pruefen` reports hook matches, backup, plist and load status. Expect zero matches per file, a restorable
   backup and a loaded agent. Wait for `bereit` in `waechter.log`. It confirms access to the vault root, at least
   one readable note, a Watchman connection and a confirmed probe event inside the vault. If vault access or
   the probe fails at startup, the watcher logs the error and exits with status 1.

**Only to restore the hooks.** `rueckfall` unloads the agent, moves the plist to `~/.local/state/verknuepfen/`
and restores the saved hooks. If loading fails during the switch, the script attempts this rollback automatically.

After `rueckfall` or a failed start, `umschalten --laden` locates the plist automatically. If it is missing
from `LaunchAgents`, the script restores the most recently modified matching plist from storage. It skips
corrupt copies and issues one warning per file. It stops if no match remains or several matches share the
latest modification time. If the plist in `LaunchAgents` is corrupt, it reports the path and stops without
making any changes.

| `pruefen` exit code | Meaning |
|---|---|
| 0 | Valid. Both hooks active with the agent unloaded, or both inactive with the agent loaded. |
| 1 | Check failed, load status unknown or inconsistent hook states. |
| 3 | Parallel operation. Both hooks are active and the agent is loaded. |
| 4 | Complete outage. Both hooks are inactive and the agent is unloaded. |

### Changes, backlog and recovery

- First startup records a baseline without running `link --alle`. Each edit restarts the quiet period
  (default 120 seconds). Only the first subsequent event for that path can count as the watcher's own write, and only if
  the content hash matches within that period. Deleted notes leave the queue.
- For iCloud placeholders, at most four `brctl download` processes run in the background at once.
  The `BRCTL_FRIST` constant in `vault_lint.py` allows 30 seconds per `brctl` call. This limit is not configurable.
  On the next fetch attempt, the watcher stops processes that have reached the limit.
  It initially checks every 30 seconds until `icloud_frist` elapses (default 600 seconds from the first attempt).
  It then logs the timeout and retries every `ruhezeit` seconds, at least 30 seconds apart.
  This continues until the note is available locally or a new change resets the deadline.
  Setting `icloud_frist` to `0` disables downloads and keeps the note queued for checks.
- The first non-empty neighbour batch can start immediately. Subsequent starts are at least `index_takt`
  seconds apart (default 600), with no overlap. Each batch runs `index --ohne-platzhalter` once. All queries
  then share a budget of one interval. The watcher logs the backlog and leaves unfinished jobs queued.
- After downtime the watcher queries changes since the saved Watchman clock. If Watchman rejects the clock
  or reports it as invalid, the watcher runs a full query as it would for a fresh instance.
- On a fresh instance, for example after a Mac reboot, the watcher compares `mtime_ns` and `size` for existing
  paths. A change to `dev` or `ino` alone does not trigger work. If the available content hash of a reported
  change matches the last reported hash, the watcher skips requeuing that path.
- The watcher recognises a rename during downtime when the old path disappeared, the new path appeared and
  the same `(ino, mtime_ns, size)` tuple occurs exactly once in each snapshot. The block follows the rename.
  Otherwise the watcher treats the deletion and new note separately without transferring the block.

With a saved baseline, `faellig <k>` counts newly queued paths after the hash check. The second log line
appears only if the watcher detected unchanged content during that check.

```text
frische Instanz: <n> Pfade verglichen, abweichend dev …, ino …, mtime_ns …, size …; faellig <k>
unveraendert nach Neustart: <n> Pfade (Inhalt gleich dem zuletzt gemeldeten)
```

### Local files and permissions

Only background processing needs extra write access to `~/.local/state/verknuepfen/`. This directory holds
`zustand.json` (clock, baseline and queues), `waechter.log` (startup, processing, errors and skipped searches),
`waechter.stderr.log` (stdout and stderr), the hook backup and, by default, `nachbarn.jsonl`.
The link log remains at `~/.claude/hooks/auto-link.log`.
Paths and blocks are private. Never distribute runtime files, backups or hook configurations. Manual calls
retain the write limits in Rules.

### Reviewing neighbour evidence

`nachbarn --mit-verlinkten` includes linked hits and reports each hit's link status (`verlinkt` in `--json`).
A link in either direction counts. This mode also leaves notes untouched. Only the watcher automatically
logs one UTF-8 JSON object per line for each hit:

| Field | Meaning |
|---|---|
| `zeit` | ISO 8601 observation time with UTC offset |
| `notiz`, `nachbar` | Vault-relative NFC paths ending in `.md`, no note text |
| `score` | Similarity as a finite number |
| `verlinkt` | `true` for a confirmed link, `false` for two stable reads without a link, otherwise `null` (unknown) |

An unstable read without a confirmed link leaves the status unknown. Even with `--alle`, `belege` skips
rows with an unknown status at observation time or today and issues a single summary warning.

`belege` requires Python 3.13+, a log and a numeric threshold.
`belege [--seit DATE] [--alle]` compares the log with the current vault in read-only mode without querying qmd.
`--seit` includes the given local calendar date (`YYYY-MM-DD`) and later observations. Only pairs unlinked
when observed and meeting the current `graph.schwelle` qualify. Each unordered pair appears once with its
highest score, in descending score order.

- `belege` shows pairs still unlinked today.
- `belege --alle` also lists and counts pairs marked `inzwischen verlinkt` (linked since observation).

### Script layout

The watcher scripts and `belege.py` live in `scripts/`. The agent delegates events to `waechter_watchman.py`,
queues to `waechter_zustand.py`, single notes to `waechter_link.py` and batches to `waechter_stapel.py`.
Service migration is separate from manual skill use.

## Limits and deviations

- Since lint 1.9.0, Lint L1 counts with `vorschau()` from `verknuepfen.py`, i.e. exactly the places `link --alle` would
  link; after a full run L1 is usually 0 (if the first mention of a shorter name sits inside a longer one, e.g.
  "Claude" in "Claude Code", the shorter entity follows with the next run). Lint keeps the old count of every mention as "Erwähnungen gesamt" (all mentions): it
  also holds what `/verknuepfen` protects (headings, quotes and callouts, indented code, hashtags, paths, domains,
  comments, reference links, footnotes, `00 Kontext/Claude.MD/`, root system files) and deliberately does not fix
  (blocked entities, links with an alias in table rows). Changing the link rule changes Lint L1 too; the test
  `test_lint_l1_danach_leer_gesamt_nur_geschuetzte_funde` keeps both in step.
- iCloud placeholders: `link --alle`, `kandidaten`, `index`, `nachbarn NOTE`, `belege` and `eichen.py` first fetch every note whose content lives only in iCloud
  (`vault_lint.platzhalter_laden`: `brctl download` per file, wait at most `icloud_frist` seconds, default 600, `0` =
  off; files `brctl` rejects, e.g. in Google Drive, are not waited for; if `brctl` says "outside of any CloudDocs app library", the vault is not in iCloud and preloading stops; report on stderr). `link NOTE...` does not preload.
- The user decides whether to run `link --alle`. [Stop the watcher](#temporarily-stopping-and-restarting-the-watcher)
  before backing up the vault. The user makes the backup. Or, on
  their word, you copy the vault to the place they name; that is the second exception to "write nothing outside the
  vault" and applies to exactly that place. Show it with `--dry-run` first. The output is about 1,200 lines, so
  write it with `--json` to a temp file and evaluate the file instead of reading the output:

  ```bash
  out="$(mktemp)"
  python3 -I ~/.claude/skills/verknuepfen/scripts/verknuepfen.py link --alle --dry-run --json "$out" | tail -n 1
  ```

  While it runs (backup, dry run and `link --alle`), neither the watcher nor any other session may write to the vault; otherwise its change is
  missing from the backup, and notes changed since they were read stay unwritten.

## Tests

```bash
python3 -I -m unittest discover -s ~/.claude/skills/verknuepfen/scripts
```
