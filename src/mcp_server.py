"""Local MCP interface to the shared session-notes operations."""

import io
import signal
from types import SimpleNamespace
from typing import Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
import session_notes as backend

server = MCPServer("session-notes")
def run_operation(operation, *, input_data: dict | None = None, **fields) -> str:
    output, error = io.StringIO(), io.StringIO()
    conn = backend.connect()
    try:
        options = {"output": output, "error": error}
        if input_data is not None:
            options["input_data"] = input_data
        try:
            operation(conn, SimpleNamespace(**fields), **options)
        except backend.SessionNotesError as exc:
            raise ToolError(error.getvalue().strip() or output.getvalue().strip() or "session-notes operation failed") from exc
    finally:
        conn.close()
    return "\n".join(part for part in (output.getvalue().strip(), error.getvalue().strip()) if part)


@server.tool()
def create_bookmark(session_id: str, name: str, short_context: str, group: str | None = None,
                    tags: list[str] | None = None,
                    source_prompt: str | None = None, source_timestamp: str | None = None) -> str:
    """Bookmark a source session. Provide the exact request or known source timestamp to anchor it."""
    if source_prompt is not None and source_timestamp is not None:
        raise ToolError("provide source_prompt or source_timestamp, not both")
    return run_operation(backend.note_create, session_id=session_id, name=name, short_context=short_context,
                         group=group, tags=tags, source_prompt=source_prompt, source_timestamp=source_timestamp)


@server.tool()
def list_bookmarks(group: str | None = None, tag: str | None = None,
                   order_by: Literal["created_at", "name"] = "created_at",
                   only_unseen: bool = False) -> str:
    """List bookmarks, optionally filtered by group, by tag, or restricted to those not yet marked seen."""
    return run_operation(backend.note_list, group=group, tag=tag, order_by=order_by, only_unseen=only_unseen)


@server.tool()
def set_bookmark_tags(note_id: int, tags: list[str] | None = None) -> str:
    """Replace a bookmark's tags, or clear them when tags is omitted."""
    return run_operation(backend.note_set_tags, note_id=note_id, tags=tags)


@server.tool()
def load_bookmark(note_id: int) -> str:
    """Load historical conversation from a bookmark, with related bookmarks and highlights."""
    return run_operation(backend.note_load, note_id=note_id)


@server.tool()
def list_bookmark_highlights(note_id: int) -> str:
    """List highlights related to a bookmark without loading the transcript."""
    return run_operation(backend.note_highlights, note_id=note_id)


@server.tool()
def list_later_bookmarks(note_id: int) -> str:
    """List later bookmarks in the same session."""
    return run_operation(backend.note_bookmarks, note_id=note_id)


@server.tool()
def rename_bookmark(note_id: int, new_name: str) -> str:
    """Rename a bookmark."""
    return run_operation(backend.note_rename, note_id=note_id, new_name=new_name)


@server.tool()
def delete_bookmark(note_id: int) -> str:
    """Delete a bookmark and its explicit highlight links."""
    return run_operation(backend.note_delete, note_id=note_id)


@server.tool()
def set_bookmark_group(note_id: int, group: str | None = None) -> str:
    """Move a bookmark to a group, or remove its group when omitted."""
    if group is None:
        return run_operation(backend.note_remove_from_group, note_id=note_id)
    return run_operation(backend.note_add_to_group, note_id=note_id, group=group)


@server.tool()
def mark_bookmark_seen(note_id: int, session_id: str | None = None) -> str:
    """Mark a bookmark as seen by a session, or clear it when session_id is omitted."""
    if session_id is None:
        return run_operation(backend.note_unmark_seen, note_id=note_id)
    return run_operation(backend.note_mark_seen, note_id=note_id, session_id=session_id)


@server.tool()
def create_highlight(name: str, purpose: str, prompt: str, context: str, outcome: str,
                     session_id: str, side_effects: str = "", group: str | None = None,
                     source_message_id: str | None = None, source_timestamp: str | None = None) -> str:
    """Save an exact prompt and its context; use the source conversation's session ID."""
    data = {"name": name, "purpose": purpose, "prompt": prompt, "context": context,
            "outcome": outcome, "session_id": session_id, "side_effects": side_effects,
            "group": group, "source_message_id": source_message_id, "source_timestamp": source_timestamp}
    return run_operation(backend.highlight_create, input_data=data)


@server.tool()
def list_highlights(group: str | None = None, session: str | None = None,
                    name: str | None = None, search: str | None = None,
                    order_by: Literal["created_at", "name"] = "created_at",
                    only_unseen: bool = False) -> str:
    """List highlights. Combine exact group/session filters with case-insensitive text filters, or restrict to those not yet marked seen."""
    return run_operation(backend.highlight_list, group=group, session=session, name=name, search=search,
                         order_by=order_by, only_unseen=only_unseen)


@server.tool()
def load_highlight(highlight_id: int) -> str:
    """Load a highlight's prompt, context, outcome, and source metadata."""
    return run_operation(backend.highlight_load, highlight_id=highlight_id)


@server.tool()
def update_highlight(highlight_id: int, context: str | None = None, outcome: str | None = None,
                     side_effects: str | None = None, reason: str | None = None) -> str:
    """Edit a highlight's context, outcome, and/or side effects, keeping prior versions in its history."""
    return run_operation(backend.highlight_update, highlight_id=highlight_id, context=context,
                         outcome=outcome, side_effects=side_effects, reason=reason)


@server.tool()
def list_highlight_versions(highlight_id: int) -> str:
    """List a highlight's version history (context, outcome, side effects, and edit reason per version)."""
    return run_operation(backend.highlight_history, highlight_id=highlight_id)


@server.tool()
def list_highlight_seen_history(highlight_id: int) -> str:
    """List every time a highlight was marked seen, with the session and optional reason."""
    return run_operation(backend.highlight_seen_history, highlight_id=highlight_id)


@server.tool()
def delete_highlight(highlight_id: int) -> str:
    """Delete a highlight and its explicit bookmark links."""
    return run_operation(backend.highlight_delete, highlight_id=highlight_id)


@server.tool()
def link_highlight(highlight_id: int, note_id: int) -> str:
    """Explicitly link a highlight to a bookmark."""
    return run_operation(backend.highlight_link, highlight_id=highlight_id, note_id=note_id)


@server.tool()
def unlink_highlight(highlight_id: int, note_id: int) -> str:
    """Remove an explicit link; timestamp-based matches may still appear."""
    return run_operation(backend.highlight_unlink, highlight_id=highlight_id, note_id=note_id)


@server.tool()
def mark_highlight_seen(highlight_id: int, session_id: str | None = None, reason: str | None = None) -> str:
    """Mark a highlight as seen by a session, optionally with a reason; omitting session_id removes the most recent review instead."""
    if session_id is None:
        if reason is not None:
            raise ToolError("reason requires session_id")
        return run_operation(backend.highlight_unmark_seen, highlight_id=highlight_id)
    return run_operation(backend.highlight_mark_seen, highlight_id=highlight_id, session_id=session_id, reason=reason)


@server.tool()
def list_groups(order_by: Literal["created_at", "name"] = "created_at") -> str:
    """List bookmark and highlight groups."""
    return run_operation(backend.group_list, order_by=order_by)


@server.tool()
def rename_group(group_name: str, new_name: str) -> str:
    """Rename a group shared by bookmarks and highlights."""
    return run_operation(backend.group_rename, group_name=group_name, new_name=new_name)


@server.tool()
def delete_group(group_name: str) -> str:
    """Delete a group while keeping its bookmarks and highlights."""
    return run_operation(backend.group_delete, group_name=group_name)


def _raise_keyboard_interrupt(signum, frame) -> None:
    raise KeyboardInterrupt


def main() -> None:
    signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)
    try:
        server.run(transport="stdio")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
