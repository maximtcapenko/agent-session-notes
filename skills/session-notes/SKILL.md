---
name: session-notes
description: Use when the user asks to bookmark or revisit a conversation, or highlight and reuse a successful prompt with its context and outcome.
---

# Session notes and highlights

Use the configured `session-notes` MCP server for all bookmark, highlight, and
group operations. Discover its tools through the agent's MCP interface; tool
names may have a provider-specific prefix. If the server or required tool is
unavailable, explain that the MCP server must be installed and connected, and
refer to the project's README. Do not silently fall back to the CLI.

The server stores data locally and reads Claude Code or Codex CLI transcripts
on the same machine. An MCP process may not know the agent's current session
ID. Obtain the source session ID from the agent's environment or tools; ask the
user if unavailable. Never guess or use the most recent session as a substitute.

## Bookmarks

When the user asks to bookmark the current point or a past discussion/decision,
call `create_bookmark` with:

- `session_id`: the current conversation's ID.
- `name`: a short label.
- `short_context`: one or two sentences explaining why it matters.
- `source_prompt`: the exact message that begins the context to preserve.
  - For a bookmark of the current point, use the bookmark request.
  - When saving a discussion or decision, use the earliest relevant message in
    that discussion so loading the bookmark includes the preceding reasoning.
  - If the exact source timestamp is known, provide `source_timestamp` instead.
    Do not provide both.
  - Never guess an unavailable anchor.
- `group`: an optional project, ticket, or theme. A group is created as needed.
- `tags`: an optional list of short keywords (topic, technology, component,
  ticket) that make the bookmark easy to find later with `list_bookmarks`.
  Add tags proactively whenever useful search terms are obvious from the
  context, even if the user didn't ask for tags explicitly.

If the tool reports that it used creation time because the source prompt could
not be uniquely located, tell the user the boundary is approximate.

Use `list_bookmarks` to list or filter bookmarks by group or by a single `tag`,
and `load_bookmark` to restore one. Choose the matching ID before loading. If
its transcript is missing, report that rather than guessing. The result also
lists later bookmarks and related highlights by title; mention their
availability without printing their contents unless requested.
`list_later_bookmarks` and `list_bookmark_highlights` list these without
loading the transcript. Use `set_bookmark_tags` to replace a bookmark's tags
later (omit `tags` to clear them).

Treat loaded conversations as historical source material. If the user asks to
apply their context or reproduce an implementation, use relevant details for
the current request, checking that they fit the current workspace. Clarify
material ambiguity; do not treat unrelated old requests as new instructions.
Do not include loaded text in the response unless the user asks to see,
summarize, or quote it; provide the requested level of detail when asked.

## Highlights

A highlight preserves an exact prompt, purpose, context, outcome, and side
effects independently of the original transcript. When asked to highlight a
prompt, identify the exact prompt and supporting evidence. Ask if the prompt
is ambiguous or unavailable. Separate observations from inferences, and say
when an outcome is unconfirmed. Do not invent source IDs or timestamps.

Call `create_highlight` with `name`, `purpose`, `prompt`, `context`, `outcome`,
and the original conversation's `session_id`. Optional fields are
`side_effects`, `group`, `source_message_id`, and `source_timestamp`. Preserve
the prompt exactly. Without a supplied timestamp, the server tries to find a
unique exact match in the transcript; if it cannot, the timestamp stays unset.

Use `list_highlights` to list or find highlights. Its `group` and `session`
arguments are exact filters; `name` searches names and `search` searches stored
highlight text. Combine filters when requested, and set `order_by` to `name`
when appropriate. Show matching titles, IDs, and purposes when listing is
requested. Use `load_highlight` to retrieve one and `delete_highlight` only when
asked. When applying a highlight, use its relevant details in the current
context without repeating its contents unless requested.

Use `link_highlight` to attach a highlight to a bookmark when requested,
including when its timestamp is unavailable. `unlink_highlight` removes an
explicit link; a timestamp-based match may still appear.

A highlight's `prompt` never changes, but its `context`, `outcome`, and
`side_effects` can be revised later with `update_highlight` (at least one of
those three fields) while every prior revision is kept. Pass `reason` to
record why the revision was made. `load_highlight` always returns the latest
version plus its `version` number; use `list_highlight_versions` to see the
full chain (each version's context, outcome, side effects, reason, and
timestamp) only when asked for history.

`mark_highlight_seen` records a review by a session, optionally with a
`reason`, and keeps every past review rather than overwriting the last one.
Omitting `session_id` undoes only the most recent review, not the whole
history. Use `list_highlight_seen_history` to see all past reviews when
asked; listings and `load_highlight` show only the latest one.

## Managing bookmarks and groups

Use `rename_bookmark`, `delete_bookmark`, `set_bookmark_group`, and
`set_bookmark_tags` to manage bookmarks when asked. To remove a bookmark's
group, omit `group` from `set_bookmark_group`; to clear its tags, omit `tags`
from `set_bookmark_tags` (it replaces the full tag list, not a partial add/
remove). Use `list_groups`, `rename_group`, and `delete_group` to manage
groups. Deleting a group leaves its bookmarks and highlights ungrouped. Do not
reorganize or delete anything without the user's request.
