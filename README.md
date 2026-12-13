# session-notes

Tag a moment in an agent session and later read back what was said. Save a
successful prompt as a highlight with its context, outcome, and side effects.

Claude Code and Codex CLI, same machine only: it reads local transcript files
from `~/.claude/projects/` and `~/.codex/sessions/` (including Codex archived
sessions). Set `CODEX_HOME` if Codex uses a different home directory. Data is
stored in a local SQLite database (`~/.session-notes/notes.db`, raw `sqlite3` from the standard
library, no ORM, no migration framework - the schema is small and local, not
deployed anywhere).

A local MCP server exposes the database to MCP-compatible agents. The CLI
also remains available for manual use, but the skill below relies on the MCP
server and will not fall back to the CLI, so set up the server (see
[Local MCP server](#local-mcp-server)) before or alongside installing the
skill - installing only the skill leaves it unable to do anything.

Packaged as an installable [Agent Skill](https://agentskills.io)
(`skills/session-notes/SKILL.md`), so an agent calls it on its own when the
user asks to bookmark or recall a moment, instead of you running the script
by hand. Install the skill with either:

```bash
npx skills add maximtcapenko/agent-session-notes
# or
gh skill install maximtcapenko/agent-session-notes
```

Then set up the [Local MCP server](#local-mcp-server) and configure your agent
to connect to it - the skill has nothing to call until that's done.

For Codex CLI, install the skill and MCP server, then start a new session so
Codex discovers both. Ask Codex to bookmark or restore a moment; it uses
`CODEX_THREAD_ID` when available. If the session ID is unavailable, provide it
explicitly (for example, from `codex resume`). Notes can be restored across
supported agents.

## Local MCP server

Clone this repository, create a virtual environment, and install the official
MCP Python SDK (Python 3.11 or later):

```bash
python3 -m venv .venv
.venv/bin/python -m pip install .
```

Configure your agent to start the stdio server using absolute paths. For Codex:

```bash
codex mcp add session-notes -- /absolute/path/to/agent-session-notes/.venv/bin/session-notes-mcp
```

For other MCP clients, use their stdio configuration with the absolute path to
the virtual environment's `session-notes-mcp` executable as `command`.
Configure `CODEX_HOME` in the server environment if Codex uses a
custom directory. The MCP server uses the same `~/.session-notes/notes.db` and
local transcripts as the CLI; both interfaces can be used together.

Install the skill separately so the agent knows when and how to use the tools.
The MCP host may require an initial trust or tool approval, depending on its
configuration. Running the server in a sandbox without access to the database
still requires appropriate permissions; MCP does not bypass the host's sandbox.
The agent must provide the source session ID when creating a bookmark or
highlight, since the MCP process may not inherit the current agent session ID.

Run the tests with `make test`. Use `make pre-commit-install` to install the
local pre-commit hook.

## Manual usage

Create a note using the current agent session ID:

```bash
.venv/bin/session-notes note create-current --agent codex "<name>" "<short_context>" [--group <group>] [--tags <tag> [<tag> ...]]
```

Use `--agent claude` for Claude Code. The command uses the selected agent’s
environment variable and fails with instructions if it is unavailable; supply
the current session ID explicitly using `note create` below in that case.
Add `--source-prompt "<exact bookmark request>"` to anchor the bookmark to a
uniquely matching user message, or `--source-timestamp <ISO timestamp>` when
the exact source timestamp is known. If a prompt cannot be uniquely matched,
the command warns and uses creation time. Existing notes also use creation
time unless they have a source timestamp. `--tags` takes any number of short
keywords for fast search later; they are deduplicated but kept as given.

The commands below use the CLI installed in `.venv`.

Tag the current moment (an agent reads its own session id, e.g.
`$CLAUDE_CODE_SESSION_ID` or `$CODEX_THREAD_ID`, when available, and passes it in):

```bash
.venv/bin/session-notes note create <session_id> "<name>" "<short_context>" [--group <group>] [--tags <tag> [<tag> ...]]
```

List notes, optionally filtered to one group, to one tag, or to only those not
yet marked seen, ordered by creation time or name:

```bash
.venv/bin/session-notes note list [--group <group>] [--tag <tag>] [--only-unseen] [--order-by created_at|name]
```

Replace a note's tags, or clear them by passing none:

```bash
.venv/bin/session-notes note set-tags <id> [<tag> ...]
```

Read the original session's conversation from a note onward:

```bash
.venv/bin/session-notes note load <id>
```

Rename or delete a note, or move it in or out of a group:

```bash
.venv/bin/session-notes note rename <id> "<new name>"
.venv/bin/session-notes note delete <id>
.venv/bin/session-notes note add-to-group <id> <group>
.venv/bin/session-notes note remove-from-group <id>
```

Mark a note as seen by a session, or unmark it:

```bash
.venv/bin/session-notes note mark-seen <id> <session_id>
.venv/bin/session-notes note unmark-seen <id>
```

Groups are created automatically the first time a note or highlight references them.
Rename or delete one, and list them:

```bash
.venv/bin/session-notes group rename <name> "<new name>"
.venv/bin/session-notes group delete <name>
.venv/bin/session-notes group list [--order-by created_at|name]
```

Deleting a group doesn't delete its notes or highlights - they become ungrouped.

## Highlights

Highlights preserve the exact prompt and its context even if the source
transcript is no longer available. Create one by passing a JSON object on
standard input:

```bash
.venv/bin/session-notes highlight create < highlight.json
.venv/bin/session-notes highlight list [--group <group>] [--session <session_id>] [--name <text>] [--search <text>] [--only-unseen] [--order-by created_at|name]
.venv/bin/session-notes highlight load <id>
.venv/bin/session-notes highlight update <id> [--context <text>] [--outcome <text>] [--side-effects <text>] [--reason <text>]
.venv/bin/session-notes highlight versions <id>
.venv/bin/session-notes highlight delete <id>
.venv/bin/session-notes note highlights <note_id>
.venv/bin/session-notes note bookmarks <note_id>
.venv/bin/session-notes highlight link <highlight_id> <note_id>
.venv/bin/session-notes highlight unlink <highlight_id> <note_id>
.venv/bin/session-notes highlight mark-seen <id> <session_id> [--reason <text>]
.venv/bin/session-notes highlight unmark-seen <id>
.venv/bin/session-notes highlight seen-history <id>
```

Example `highlight.json`:

```json
{
  "name": "Debug queue",
  "purpose": "Find the cause of a queue failure",
  "prompt": "Investigate why the queue is not processing tasks.",
  "context": "The worker was running but tasks stayed pending.",
  "outcome": "The investigation identified a configuration error.",
  "side_effects": "No changes were made.",
  "session_id": "original-session-id",
  "source_message_id": "optional-message-id",
  "source_timestamp": "2026-01-01T12:00:00Z",
  "group": "queue"
}
```

`name`, `purpose`, `prompt`, `context`, `outcome`, and `session_id` are required.
The other fields shown are optional. The session ID refers to the original
conversation; the message ID and timestamp should only be supplied when known.
List filters can be combined: `--group` and `--session` match exactly, `--name`
matches part of a name, and `--search` matches text in the name, purpose, prompt,
context, outcome, or side effects. Text searches are case-insensitive and treat
characters such as `%` literally. Listings show titles and purposes, not prompts.
If the source timestamp is omitted, the tool finds it only when the exact
prompt uniquely matches a user message in the local transcript. Otherwise it
remains unset; link it explicitly if needed. A note lists highlights from the
same session whose source timestamps are at or after the note's boundary, plus
explicit links. A highlight can appear under multiple notes. Unlink removes only
an explicit link, so a timestamp match may still appear.
Loading a note also lists later bookmarks from the same session; `note bookmarks`
lists them without loading the transcript.

A highlight's `prompt` stays fixed, but `highlight update` can revise its
`context`, `outcome`, and/or `side_effects` later (at least one must be
given), optionally with `--reason` explaining why. Every revision is kept as
a new version rather than overwritten; `highlight load` always shows the
latest version plus its `version` number, and `highlight versions` prints the
full chain (every version's context, outcome, side effects, reason, and
timestamp).

`mark-seen` on a note records which session saw it and when, overwriting any
previous record; `unmark-seen` clears it. On a highlight, `mark-seen` instead
appends a new review (with an optional `--reason`) to its history rather than
overwriting the last one, and `unmark-seen` removes only the most recent
review (the item goes back to unseen if that was the only one). `highlight
seen-history` lists every past review; `--only-unseen` on `list` and
`highlight load` both consider only the most recent review. Listings show
`(seen by <session_id> at <timestamp>)` when set.

## Schema

```
groups: id, name, created_at, updated_at, tags
notes:  id, session_id, name, short_context, group_id, created_at, updated_at, source_timestamp, is_broken, tags
highlights: id, name, purpose, prompt, context, outcome, side_effects, version, session_id,
            source_message_id, source_timestamp, group_id, created_at, updated_at, tags
highlight_versions: id, highlight_id, version, context, outcome, side_effects, reason, created_at
note_highlights: note_id, highlight_id (explicit links)
note_seen: note_id, session_id, seen_at
highlight_seen: id, highlight_id, session_id, seen_at, reason
```

`is_broken` is set when `note load` can't find the session's transcript file
on this machine (and cleared again if it later can) - it's written back on
load, not recomputed every time notes are listed.

`tags` exists on all three tables for future use - there's no command to set or
search by it yet.
