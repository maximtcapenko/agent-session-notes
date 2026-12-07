#!/usr/bin/env python3
import argparse
import json
from functools import partial
from builtins import print as builtin_print
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

DB_FILE = Path.home() / ".session-notes" / "notes.db"

class SessionNotesError(Exception):
    pass


ORDER_COLUMNS = {"created_at": "created_at", "name": "name"}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def extract_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block["text"] for block in content
            if isinstance(block, dict) and block.get("type") in ("text", "input_text", "output_text")
            and isinstance(block.get("text"), str)
        )
    return ""


def find_transcripts(session_id: str) -> list[tuple[Path, str]]:
    claude_dir = Path.home() / ".claude" / "projects"
    codex_dir = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    matches = [(path, "claude") for path in claude_dir.glob("*/*.jsonl") if path.stem == session_id]
    for directory in (codex_dir / "sessions", codex_dir / "archived_sessions"):
        matches.extend(
            (path, "codex") for path in directory.rglob("*.jsonl")
            if path.name.endswith(f"-{session_id}.jsonl")
        )
    return matches


def find_prompt_timestamp(session_id: str, prompt: str) -> str | None:
    matches = find_transcripts(session_id)
    if len(matches) != 1:
        return None
    path, source = matches[0]
    timestamps = []
    with path.open() as f:
        for line in f:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if source == "claude":
                role = entry.get("type")
                message = entry.get("message", {})
            else:
                message = entry.get("payload", {})
                if entry.get("type") != "response_item" or message.get("type") != "message":
                    continue
                role = message.get("role")
            timestamp = entry.get("timestamp")
            content = message.get("content")
            prompt_matches = extract_text(message) == prompt or (
                isinstance(content, list) and any(
                    isinstance(block, dict) and block.get("type") in ("text", "input_text")
                    and block.get("text") == prompt for block in content
                )
            )
            if role == "user" and prompt_matches and isinstance(timestamp, str):
                try:
                    parse_timestamp(timestamp)
                except ValueError:
                    continue
                timestamps.append(timestamp)
    return timestamps[0] if len(timestamps) == 1 else None


def connect() -> sqlite3.Connection:
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_FILE)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS groups (
            id INTEGER PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '[]'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY,
            session_id TEXT NOT NULL,
            name TEXT NOT NULL,
            short_context TEXT NOT NULL,
            group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            source_timestamp TEXT,
            is_broken INTEGER NOT NULL DEFAULT 0,
            tags TEXT NOT NULL DEFAULT '[]'
        )
        """
    )
    if "source_timestamp" not in {row[1] for row in conn.execute("PRAGMA table_info(notes)")}:
        conn.execute("ALTER TABLE notes ADD COLUMN source_timestamp TEXT")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS highlights (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            purpose TEXT NOT NULL,
            prompt TEXT NOT NULL,
            context TEXT NOT NULL,
            outcome TEXT NOT NULL,
            side_effects TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            session_id TEXT NOT NULL,
            source_message_id TEXT,
            source_timestamp TEXT,
            group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '[]'
        )
        """
    )
    if "version" not in {row[1] for row in conn.execute("PRAGMA table_info(highlights)")}:
        conn.execute("ALTER TABLE highlights ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS highlight_versions (
            id INTEGER PRIMARY KEY,
            highlight_id INTEGER NOT NULL REFERENCES highlights(id) ON DELETE CASCADE,
            version INTEGER NOT NULL,
            context TEXT NOT NULL,
            outcome TEXT NOT NULL,
            side_effects TEXT NOT NULL DEFAULT '',
            reason TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (highlight_id, version)
        )
        """
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS note_highlights (
            note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
            highlight_id INTEGER NOT NULL REFERENCES highlights(id) ON DELETE CASCADE,
            PRIMARY KEY (note_id, highlight_id)
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS note_seen (
            note_id INTEGER PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
            session_id TEXT NOT NULL,
            seen_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS highlight_seen (
            id INTEGER PRIMARY KEY,
            highlight_id INTEGER NOT NULL REFERENCES highlights(id) ON DELETE CASCADE,
            session_id TEXT NOT NULL,
            seen_at TEXT NOT NULL,
            reason TEXT
        )"""
    )
    highlight_seen_columns = conn.execute("PRAGMA table_info(highlight_seen)").fetchall()
    if any(column[1] == "highlight_id" and column[5] == 1 for column in highlight_seen_columns):
        conn.execute("ALTER TABLE highlight_seen RENAME TO highlight_seen_old")
        conn.execute(
            """CREATE TABLE highlight_seen (
                id INTEGER PRIMARY KEY,
                highlight_id INTEGER NOT NULL REFERENCES highlights(id) ON DELETE CASCADE,
                session_id TEXT NOT NULL,
                seen_at TEXT NOT NULL,
                reason TEXT
            )"""
        )
        conn.execute(
            """INSERT INTO highlight_seen (highlight_id, session_id, seen_at)
               SELECT highlight_id, session_id, seen_at FROM highlight_seen_old"""
        )
        conn.execute("DROP TABLE highlight_seen_old")
    conn.commit()
    return conn


def normalize_tags(tags: list[str] | None) -> list[str]:
    if not tags:
        return []
    normalized = []
    for tag in tags:
        tag = tag.strip()
        if tag and tag not in normalized:
            normalized.append(tag)
    return normalized


def get_or_create_group(conn: sqlite3.Connection, name: str) -> int:
    row = conn.execute("SELECT id FROM groups WHERE name = ?", (name,)).fetchone()
    if row:
        return row[0]
    now = utcnow()
    cur = conn.execute(
        "INSERT INTO groups (name, created_at, updated_at) VALUES (?, ?, ?)",
        (name, now, now),
    )
    conn.commit()
    return cur.lastrowid


def note_create(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    if not args.session_id.strip():
        print("session ID is empty; provide a session ID explicitly", file=error or sys.stderr)
        raise SessionNotesError()
    source_timestamp = getattr(args, "source_timestamp", None)
    source_prompt = getattr(args, "source_prompt", None)
    if source_prompt is not None:
        source_timestamp = find_prompt_timestamp(args.session_id, source_prompt)
        if source_timestamp is None:
            print("bookmark prompt timestamp unavailable or ambiguous; using creation time", file=error or sys.stderr)
    if source_timestamp:
        try:
            parse_timestamp(source_timestamp)
        except ValueError:
            print("source timestamp must be an ISO 8601 timestamp", file=error or sys.stderr)
            raise SessionNotesError()
    group_id = get_or_create_group(conn, args.group) if args.group else None
    tags = normalize_tags(getattr(args, "tags", None))
    now = utcnow()
    cur = conn.execute(
        """
        INSERT INTO notes (session_id, name, short_context, group_id, created_at, updated_at, source_timestamp, tags)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (args.session_id, args.name, args.short_context, group_id, now, now, source_timestamp, json.dumps(tags)),
    )
    conn.commit()
    print(f"created note {cur.lastrowid}: {args.name}")


def note_create_current(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    variable = {"codex": "CODEX_THREAD_ID", "claude": "CLAUDE_CODE_SESSION_ID"}[args.agent]
    session_id = os.environ.get(variable, "").strip()
    if not session_id:
        print(
            f"{variable} is not available; provide the current session ID with "
            "note create <session_id> <name> <short_context> instead. "
            "Do not use another session ID unless it is the current session.",
            file=error or sys.stderr,
        )
        raise SessionNotesError()
    args.session_id = session_id
    note_create(conn, args, output=output, error=error)


def note_rename(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    cur = conn.execute(
        "UPDATE notes SET name = ?, updated_at = ? WHERE id = ?",
        (args.new_name, utcnow(), args.note_id),
    )
    conn.commit()
    if cur.rowcount == 0:
        print(f"no such note: {args.note_id}", file=error or sys.stderr)
        raise SessionNotesError()
    print(f"renamed note {args.note_id} to: {args.new_name}")


def note_delete(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    cur = conn.execute("DELETE FROM notes WHERE id = ?", (args.note_id,))
    conn.commit()
    if cur.rowcount == 0:
        print(f"no such note: {args.note_id}", file=error or sys.stderr)
        raise SessionNotesError()
    print(f"deleted note {args.note_id}")


def note_set_tags(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    tags = normalize_tags(args.tags)
    cur = conn.execute(
        "UPDATE notes SET tags = ?, updated_at = ? WHERE id = ?",
        (json.dumps(tags), utcnow(), args.note_id),
    )
    conn.commit()
    if cur.rowcount == 0:
        print(f"no such note: {args.note_id}", file=error or sys.stderr)
        raise SessionNotesError()
    if tags:
        print(f"set tags for note {args.note_id}: {', '.join(tags)}")
    else:
        print(f"cleared tags for note {args.note_id}")


def note_add_to_group(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    group_id = get_or_create_group(conn, args.group)
    conn.execute(
        "UPDATE notes SET group_id = ?, updated_at = ? WHERE id = ?",
        (group_id, utcnow(), args.note_id),
    )
    conn.commit()
    print(f"added note {args.note_id} to group: {args.group}")


def note_remove_from_group(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    conn.execute(
        "UPDATE notes SET group_id = NULL, updated_at = ? WHERE id = ?",
        (utcnow(), args.note_id),
    )
    conn.commit()
    print(f"removed note {args.note_id} from its group")


def note_mark_seen(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    if not args.session_id.strip():
        print("session ID is empty; provide the session ID that saw it", file=error or sys.stderr)
        raise SessionNotesError()
    if conn.execute("SELECT 1 FROM notes WHERE id = ?", (args.note_id,)).fetchone() is None:
        print(f"no such note: {args.note_id}", file=error or sys.stderr)
        raise SessionNotesError()
    conn.execute(
        """INSERT INTO note_seen (note_id, session_id, seen_at) VALUES (?, ?, ?)
           ON CONFLICT(note_id) DO UPDATE SET session_id = excluded.session_id, seen_at = excluded.seen_at""",
        (args.note_id, args.session_id, utcnow()),
    )
    conn.commit()
    print(f"marked note {args.note_id} as seen by {args.session_id}")


def note_unmark_seen(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    cur = conn.execute("DELETE FROM note_seen WHERE note_id = ?", (args.note_id,))
    conn.commit()
    if cur.rowcount == 0:
        print(f"note {args.note_id} was not marked seen", file=error or sys.stderr)
        raise SessionNotesError()
    print(f"unmarked note {args.note_id} as seen")


def note_list(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    query = """
        SELECT notes.id, notes.created_at, notes.name, notes.short_context,
               groups.name, notes.is_broken, note_seen.session_id, note_seen.seen_at, notes.tags
        FROM notes
        LEFT JOIN groups ON notes.group_id = groups.id
        LEFT JOIN note_seen ON note_seen.note_id = notes.id
    """
    params: list = []
    conditions = []
    if args.group:
        conditions.append("groups.name = ?")
        params.append(args.group)
    if getattr(args, "tag", None):
        conditions.append("EXISTS (SELECT 1 FROM json_each(notes.tags) WHERE json_each.value = ?)")
        params.append(args.tag)
    if getattr(args, "only_unseen", False):
        conditions.append("note_seen.note_id IS NULL")
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += f" ORDER BY notes.{ORDER_COLUMNS[args.order_by]}"

    rows = conn.execute(query, params).fetchall()
    if not rows:
        print("no notes yet - create one with: note create <session_id> <name> <short_context>")
        return
    for note_id, created_at, name, short_context, group_name, is_broken, seen_by, seen_at, tags_json in rows:
        label = f"[{note_id}] {created_at} {name} - {short_context}"
        if group_name:
            label += f" (group: {group_name})"
        tags = json.loads(tags_json) if tags_json else []
        if tags:
            label += f" (tags: {', '.join(tags)})"
        if is_broken:
            label += " [BROKEN: session not found]"
        if seen_by:
            label += f" (seen by {seen_by} at {seen_at})"
        print(label)


def note_load(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    row = conn.execute(
        "SELECT session_id, COALESCE(source_timestamp, created_at), is_broken FROM notes WHERE id = ?", (args.note_id,)
    ).fetchone()
    if row is None:
        print(f"no such note: {args.note_id}", file=error or sys.stderr)
        raise SessionNotesError()
    session_id, created_at, was_broken = row
    cutoff = parse_timestamp(created_at)

    matches = find_transcripts(session_id)

    if not matches:
        if not was_broken:
            conn.execute(
                "UPDATE notes SET is_broken = 1, updated_at = ? WHERE id = ?",
                (utcnow(), args.note_id),
            )
            conn.commit()
        print(f"no transcript found for session {session_id} on this machine", file=error or sys.stderr)
        raise SessionNotesError()

    if len(matches) > 1:
        print(f"multiple transcripts found for session {session_id}: {matches}", file=error or sys.stderr)
        raise SessionNotesError()

    if was_broken:
        conn.execute(
            "UPDATE notes SET is_broken = 0, updated_at = ? WHERE id = ?",
            (utcnow(), args.note_id),
        )
        conn.commit()

    path, source = matches[0]
    with path.open() as f:
        for line in f:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue  # the live session may still be writing its last line

            timestamp = entry.get("timestamp")
            if timestamp is None or parse_timestamp(timestamp) < cutoff:
                continue
            if source == "claude":
                role = entry.get("type")
                message = entry.get("message", {})
            else:
                message = entry.get("payload", {})
                if entry.get("type") != "response_item" or message.get("type") != "message":
                    continue
                role = message.get("role")
            if role not in ("user", "assistant"):
                continue
            text = extract_text(message)
            if text:
                print(f"[{timestamp}] {role}: {text}")

    print_note_bookmarks(conn, args.note_id, output=output, error=error)
    print_note_highlights(conn, args.note_id, output=output, error=error)


def print_note_bookmarks(conn: sqlite3.Connection, note_id: int, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    note = conn.execute("SELECT session_id, COALESCE(source_timestamp, created_at) FROM notes WHERE id = ?", (note_id,)).fetchone()
    if note is None:
        print(f"no such note: {note_id}", file=error or sys.stderr)
        raise SessionNotesError()
    session_id, boundary = note
    cutoff = parse_timestamp(boundary)
    rows = conn.execute("SELECT id, name, short_context, COALESCE(source_timestamp, created_at) FROM notes WHERE session_id = ? AND id != ?", (session_id, note_id)).fetchall()
    later = sorted((parse_timestamp(timestamp), other_id, name, context) for other_id, name, context, timestamp in rows if parse_timestamp(timestamp) > cutoff)
    if later:
        print("\nLater bookmarks:")
        for _, other_id, name, context in later:
            print(f"[{other_id}] {name} - {context}")


def note_bookmarks(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    print_note_bookmarks(conn, args.note_id, output=output, error=error)


def print_note_highlights(conn: sqlite3.Connection, note_id: int, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    note = conn.execute("SELECT session_id, COALESCE(source_timestamp, created_at) FROM notes WHERE id = ?", (note_id,)).fetchone()
    if note is None:
        print(f"no such note: {note_id}", file=error or sys.stderr)
        raise SessionNotesError()
    session_id, created_at = note
    cutoff = parse_timestamp(created_at)
    rows = conn.execute(
        """SELECT h.id, h.name, h.purpose, h.source_timestamp,
                  EXISTS(SELECT 1 FROM note_highlights nh WHERE nh.note_id = ? AND nh.highlight_id = h.id)
           FROM highlights h WHERE h.session_id = ? OR EXISTS
             (SELECT 1 FROM note_highlights nh WHERE nh.note_id = ? AND nh.highlight_id = h.id)
           ORDER BY h.created_at, h.id""", (note_id, session_id, note_id)
    ).fetchall()
    related = []
    for highlight_id, name, purpose, timestamp, linked in rows:
        automatic = False
        if timestamp:
            try:
                automatic = parse_timestamp(timestamp) >= cutoff
            except ValueError:
                pass
        if linked or automatic:
            related.append((highlight_id, name, purpose, linked))
    if related:
        print("\nRelated highlights:")
        for highlight_id, name, purpose, linked in related:
            print(f"[{highlight_id}] {name} - {purpose}" + (" (explicit link)" if linked else ""))
    else:
        print("no related highlights")


def note_highlights(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    print_note_highlights(conn, args.note_id, output=output, error=error)


def highlight_link(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    if conn.execute("SELECT 1 FROM notes WHERE id = ?", (args.note_id,)).fetchone() is None:
        print(f"no such note: {args.note_id}", file=error or sys.stderr)
        raise SessionNotesError()
    if conn.execute("SELECT 1 FROM highlights WHERE id = ?", (args.highlight_id,)).fetchone() is None:
        print(f"no such highlight: {args.highlight_id}", file=error or sys.stderr)
        raise SessionNotesError()
    conn.execute("INSERT OR IGNORE INTO note_highlights (note_id, highlight_id) VALUES (?, ?)",
                 (args.note_id, args.highlight_id))
    conn.commit()
    print(f"linked highlight {args.highlight_id} to note {args.note_id}")


def highlight_unlink(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    cur = conn.execute("DELETE FROM note_highlights WHERE note_id = ? AND highlight_id = ?",
                       (args.note_id, args.highlight_id))
    if not cur.rowcount:
        print("no such explicit link", file=error or sys.stderr)
        raise SessionNotesError()
    conn.commit()
    print(f"removed explicit link between highlight {args.highlight_id} and note {args.note_id}; automatic matches may still appear")


def highlight_create(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None, input_data=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    try:
        data = input_data if input_data is not None else json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(f"invalid highlight JSON: {exc}", file=error or sys.stderr)
        raise SessionNotesError()
    if not isinstance(data, dict):
        print("highlight JSON must be an object", file=error or sys.stderr)
        raise SessionNotesError()
    required = ("name", "purpose", "prompt", "context", "outcome", "session_id")
    optional = ("side_effects", "source_message_id", "source_timestamp", "group")
    invalid = [key for key in required if not isinstance(data.get(key), str) or not data[key].strip()]
    invalid += [key for key in optional if data.get(key) is not None and not isinstance(data[key], str)]
    if invalid:
        print(f"invalid or missing highlight fields: {', '.join(invalid)}", file=error or sys.stderr)
        raise SessionNotesError()
    timestamp = data.get("source_timestamp")
    if timestamp is not None:
        try:
            parse_timestamp(timestamp)
        except ValueError:
            print("source_timestamp must be an ISO 8601 timestamp", file=error or sys.stderr)
            raise SessionNotesError()
    else:
        timestamp = find_prompt_timestamp(data["session_id"], data["prompt"])
    group_id = get_or_create_group(conn, data["group"]) if data.get("group") else None
    now = utcnow()
    side_effects = data.get("side_effects") or ""
    cur = conn.execute(
        """INSERT INTO highlights
        (name, purpose, prompt, context, outcome, side_effects, version, session_id,
         source_message_id, source_timestamp, group_id, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)""",
        (data["name"], data["purpose"], data["prompt"], data["context"], data["outcome"],
         side_effects, data["session_id"], data.get("source_message_id"),
         timestamp, group_id, now, now),
    )
    highlight_id = cur.lastrowid
    conn.execute(
        """INSERT INTO highlight_versions (highlight_id, version, context, outcome, side_effects, reason, created_at)
           VALUES (?, 1, ?, ?, ?, NULL, ?)""",
        (highlight_id, data["context"], data["outcome"], side_effects, now),
    )
    conn.commit()
    print(f"created highlight {highlight_id}: {data['name']}")
    if timestamp is None:
        print("source timestamp unavailable or ambiguous; link it to a note explicitly if needed")


def highlight_update(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    row = conn.execute(
        "SELECT context, outcome, side_effects, version FROM highlights WHERE id = ?", (args.highlight_id,)
    ).fetchone()
    if row is None:
        print(f"no such highlight: {args.highlight_id}", file=error or sys.stderr)
        raise SessionNotesError()
    context, outcome, side_effects, version = row
    new_context = getattr(args, "context", None)
    new_outcome = getattr(args, "outcome", None)
    new_side_effects = getattr(args, "side_effects", None)
    if new_context is None and new_outcome is None and new_side_effects is None:
        print("provide at least one of --context, --outcome, --side-effects", file=error or sys.stderr)
        raise SessionNotesError()
    context = new_context if new_context is not None else context
    outcome = new_outcome if new_outcome is not None else outcome
    side_effects = new_side_effects if new_side_effects is not None else side_effects
    new_version = version + 1
    now = utcnow()
    conn.execute(
        "UPDATE highlights SET context = ?, outcome = ?, side_effects = ?, version = ?, updated_at = ? WHERE id = ?",
        (context, outcome, side_effects, new_version, now, args.highlight_id),
    )
    conn.execute(
        """INSERT INTO highlight_versions (highlight_id, version, context, outcome, side_effects, reason, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (args.highlight_id, new_version, context, outcome, side_effects, getattr(args, "reason", None), now),
    )
    conn.commit()
    print(f"updated highlight {args.highlight_id} to version {new_version}")


def highlight_history(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    if conn.execute("SELECT 1 FROM highlights WHERE id = ?", (args.highlight_id,)).fetchone() is None:
        print(f"no such highlight: {args.highlight_id}", file=error or sys.stderr)
        raise SessionNotesError()
    rows = conn.execute(
        """SELECT version, context, outcome, side_effects, reason, created_at
           FROM highlight_versions WHERE highlight_id = ? ORDER BY version""",
        (args.highlight_id,),
    ).fetchall()
    versions = [
        dict(zip(("version", "context", "outcome", "side_effects", "reason", "created_at"), row))
        for row in rows
    ]
    print(json.dumps(versions, ensure_ascii=False, indent=2))


def highlight_mark_seen(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    if not args.session_id.strip():
        print("session ID is empty; provide the session ID that saw it", file=error or sys.stderr)
        raise SessionNotesError()
    if conn.execute("SELECT 1 FROM highlights WHERE id = ?", (args.highlight_id,)).fetchone() is None:
        print(f"no such highlight: {args.highlight_id}", file=error or sys.stderr)
        raise SessionNotesError()
    reason = getattr(args, "reason", None)
    conn.execute(
        "INSERT INTO highlight_seen (highlight_id, session_id, seen_at, reason) VALUES (?, ?, ?, ?)",
        (args.highlight_id, args.session_id, utcnow(), reason),
    )
    conn.commit()
    suffix = f" ({reason})" if reason else ""
    print(f"marked highlight {args.highlight_id} as seen by {args.session_id}{suffix}")


def highlight_unmark_seen(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    row = conn.execute(
        "SELECT id FROM highlight_seen WHERE highlight_id = ? ORDER BY seen_at DESC, id DESC LIMIT 1",
        (args.highlight_id,),
    ).fetchone()
    if row is None:
        print(f"highlight {args.highlight_id} was not marked seen", file=error or sys.stderr)
        raise SessionNotesError()
    conn.execute("DELETE FROM highlight_seen WHERE id = ?", (row[0],))
    conn.commit()
    print(f"unmarked highlight {args.highlight_id} as seen (removed most recent review)")


def highlight_seen_history(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    if conn.execute("SELECT 1 FROM highlights WHERE id = ?", (args.highlight_id,)).fetchone() is None:
        print(f"no such highlight: {args.highlight_id}", file=error or sys.stderr)
        raise SessionNotesError()
    rows = conn.execute(
        "SELECT session_id, seen_at, reason FROM highlight_seen WHERE highlight_id = ? ORDER BY seen_at, id",
        (args.highlight_id,),
    ).fetchall()
    if not rows:
        print(f"highlight {args.highlight_id} has no review history")
        return
    for session_id, seen_at, reason in rows:
        label = f"{seen_at} seen by {session_id}"
        if reason:
            label += f" - {reason}"
        print(label)


def highlight_list(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    conn.create_function("casefold", 1, lambda value: value.casefold() if value is not None else "")
    query = """SELECT highlights.id, highlights.created_at, highlights.name,
               highlights.purpose, groups.name, latest_seen.session_id, latest_seen.seen_at
               FROM highlights
               LEFT JOIN groups ON highlights.group_id = groups.id
               LEFT JOIN (
                   SELECT highlight_id, session_id, seen_at,
                          ROW_NUMBER() OVER (PARTITION BY highlight_id ORDER BY seen_at DESC, id DESC) AS rn
                   FROM highlight_seen
               ) latest_seen ON latest_seen.highlight_id = highlights.id AND latest_seen.rn = 1"""
    params = []
    filters = []
    if args.group:
        filters.append("groups.name = ?")
        params.append(args.group)
    if args.session:
        filters.append("highlights.session_id = ?")
        params.append(args.session)
    if args.name:
        filters.append("instr(casefold(highlights.name), ?) > 0")
        params.append(args.name.casefold())
    if args.search:
        filters.append("(" + " OR ".join(
            f"instr(casefold(highlights.{field}), ?) > 0"
            for field in ("name", "purpose", "prompt", "context", "outcome", "side_effects")
        ) + ")")
        params.extend([args.search.casefold()] * 6)
    if getattr(args, "only_unseen", False):
        filters.append("NOT EXISTS (SELECT 1 FROM highlight_seen hs WHERE hs.highlight_id = highlights.id)")
    if filters:
        query += " WHERE " + " AND ".join(filters)
    query += f" ORDER BY highlights.{ORDER_COLUMNS[args.order_by]}"
    rows = conn.execute(query, params).fetchall()
    if not rows:
        print("no highlights found")
    for highlight_id, created_at, name, purpose, group, seen_by, seen_at in rows:
        label = f"[{highlight_id}] {created_at} {name} - {purpose}"
        if group:
            label += f" (group: {group})"
        if seen_by:
            label += f" (seen by {seen_by} at {seen_at})"
        print(label)


def highlight_load(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    cursor = conn.execute(
        """SELECT highlights.id, highlights.name, purpose, prompt, context, outcome,
                  side_effects, highlights.version, highlights.session_id, source_message_id, source_timestamp,
                  groups.name AS group_name, highlights.created_at, highlights.updated_at,
                  latest_seen.session_id AS seen_by, latest_seen.seen_at AS seen_at
           FROM highlights
           LEFT JOIN groups ON highlights.group_id = groups.id
           LEFT JOIN (
               SELECT highlight_id, session_id, seen_at,
                      ROW_NUMBER() OVER (PARTITION BY highlight_id ORDER BY seen_at DESC, id DESC) AS rn
               FROM highlight_seen
           ) latest_seen ON latest_seen.highlight_id = highlights.id AND latest_seen.rn = 1
           WHERE highlights.id = ?""", (args.highlight_id,)
    )
    row = cursor.fetchone()
    if row is None:
        print(f"no such highlight: {args.highlight_id}", file=error or sys.stderr)
        raise SessionNotesError()
    print(json.dumps(dict(zip((column[0] for column in cursor.description), row)), ensure_ascii=False, indent=2))


def highlight_delete(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    cur = conn.execute("DELETE FROM highlights WHERE id = ?", (args.highlight_id,))
    if not cur.rowcount:
        print(f"no such highlight: {args.highlight_id}", file=error or sys.stderr)
        raise SessionNotesError()
    conn.commit()
    print(f"deleted highlight {args.highlight_id}")


def group_rename(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    conn.execute(
        "UPDATE groups SET name = ?, updated_at = ? WHERE name = ?",
        (args.new_name, utcnow(), args.group_name),
    )
    conn.commit()
    print(f"renamed group '{args.group_name}' to '{args.new_name}'")


def group_delete(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    conn.execute("DELETE FROM groups WHERE name = ?", (args.group_name,))
    conn.commit()
    print(f"deleted group '{args.group_name}' (its notes and highlights are now ungrouped)")


def group_list(conn: sqlite3.Connection, args: argparse.Namespace, *, output=None, error=None) -> None:
    print = partial(builtin_print, file=output or sys.stdout)
    rows = conn.execute(
        f"SELECT id, created_at, name FROM groups ORDER BY {ORDER_COLUMNS[args.order_by]}"
    ).fetchall()
    if not rows:
        print("no groups yet - groups are created by adding a note or highlight to one")
        return
    for group_id, created_at, name in rows:
        print(f"[{group_id}] {created_at} {name}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="session_notes.py")
    subparsers = parser.add_subparsers(dest="entity", required=True)

    note_parser = subparsers.add_parser("note")
    note_sub = note_parser.add_subparsers(dest="action", required=True)

    p = note_sub.add_parser("create")
    p.add_argument("session_id")
    p.add_argument("name")
    p.add_argument("short_context")
    p.add_argument("--group")
    p.add_argument("--tags", nargs="*")
    anchor = p.add_mutually_exclusive_group()
    anchor.add_argument("--source-timestamp")
    anchor.add_argument("--source-prompt")
    p.set_defaults(func=note_create)

    p = note_sub.add_parser("create-current")
    p.add_argument("--agent", choices=("codex", "claude"), required=True)
    p.add_argument("name")
    p.add_argument("short_context")
    p.add_argument("--group")
    p.add_argument("--tags", nargs="*")
    anchor = p.add_mutually_exclusive_group()
    anchor.add_argument("--source-timestamp")
    anchor.add_argument("--source-prompt")
    p.set_defaults(func=note_create_current)

    p = note_sub.add_parser("rename")
    p.add_argument("note_id", type=int)
    p.add_argument("new_name")
    p.set_defaults(func=note_rename)

    p = note_sub.add_parser("delete")
    p.add_argument("note_id", type=int)
    p.set_defaults(func=note_delete)

    p = note_sub.add_parser("load")
    p.add_argument("note_id", type=int)
    p.set_defaults(func=note_load)

    p = note_sub.add_parser("highlights")
    p.add_argument("note_id", type=int)
    p.set_defaults(func=note_highlights)

    p = note_sub.add_parser("bookmarks")
    p.add_argument("note_id", type=int)
    p.set_defaults(func=note_bookmarks)

    p = note_sub.add_parser("add-to-group")
    p.add_argument("note_id", type=int)
    p.add_argument("group")
    p.set_defaults(func=note_add_to_group)

    p = note_sub.add_parser("remove-from-group")
    p.add_argument("note_id", type=int)
    p.set_defaults(func=note_remove_from_group)

    p = note_sub.add_parser("set-tags")
    p.add_argument("note_id", type=int)
    p.add_argument("tags", nargs="*")
    p.set_defaults(func=note_set_tags)

    p = note_sub.add_parser("mark-seen")
    p.add_argument("note_id", type=int)
    p.add_argument("session_id")
    p.set_defaults(func=note_mark_seen)

    p = note_sub.add_parser("unmark-seen")
    p.add_argument("note_id", type=int)
    p.set_defaults(func=note_unmark_seen)

    p = note_sub.add_parser("list")
    p.add_argument("--group")
    p.add_argument("--tag")
    p.add_argument("--only-unseen", action="store_true")
    p.add_argument("--order-by", choices=ORDER_COLUMNS.keys(), default="created_at")
    p.set_defaults(func=note_list)

    highlight_parser = subparsers.add_parser("highlight")
    highlight_sub = highlight_parser.add_subparsers(dest="action", required=True)

    p = highlight_sub.add_parser("create", help="read highlight JSON from standard input")
    p.set_defaults(func=highlight_create)

    p = highlight_sub.add_parser("list")
    p.add_argument("--group")
    p.add_argument("--session", help="filter by exact source session ID")
    p.add_argument("--name", help="filter by name substring")
    p.add_argument("--search", help="search highlight text")
    p.add_argument("--only-unseen", action="store_true")
    p.add_argument("--order-by", choices=ORDER_COLUMNS.keys(), default="created_at")
    p.set_defaults(func=highlight_list)

    for action, func in (("load", highlight_load), ("delete", highlight_delete), ("versions", highlight_history), ("seen-history", highlight_seen_history)):
        p = highlight_sub.add_parser(action)
        p.add_argument("highlight_id", type=int)
        p.set_defaults(func=func)

    for action, func in (("link", highlight_link), ("unlink", highlight_unlink)):
        p = highlight_sub.add_parser(action)
        p.add_argument("highlight_id", type=int)
        p.add_argument("note_id", type=int)
        p.set_defaults(func=func)

    p = highlight_sub.add_parser("update")
    p.add_argument("highlight_id", type=int)
    p.add_argument("--context")
    p.add_argument("--outcome")
    p.add_argument("--side-effects", dest="side_effects")
    p.add_argument("--reason")
    p.set_defaults(func=highlight_update)

    p = highlight_sub.add_parser("mark-seen")
    p.add_argument("highlight_id", type=int)
    p.add_argument("session_id")
    p.add_argument("--reason")
    p.set_defaults(func=highlight_mark_seen)

    p = highlight_sub.add_parser("unmark-seen")
    p.add_argument("highlight_id", type=int)
    p.set_defaults(func=highlight_unmark_seen)

    group_parser = subparsers.add_parser("group")
    group_sub = group_parser.add_subparsers(dest="action", required=True)

    p = group_sub.add_parser("rename")
    p.add_argument("group_name")
    p.add_argument("new_name")
    p.set_defaults(func=group_rename)

    p = group_sub.add_parser("delete")
    p.add_argument("group_name")
    p.set_defaults(func=group_delete)

    p = group_sub.add_parser("list")
    p.add_argument("--order-by", choices=ORDER_COLUMNS.keys(), default="created_at")
    p.set_defaults(func=group_list)

    return parser


def main() -> None:
    args = build_parser().parse_args()
    conn = connect()
    try:
        try:
            args.func(conn, args)
        except SessionNotesError:
            raise SystemExit(1) from None
    finally:
        conn.close()


if __name__ == "__main__":
    main()
