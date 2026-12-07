import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import session_notes as notes


class TranscriptTests(unittest.TestCase):
    def test_highlight_list_filters(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(notes, "DB_FILE", Path(temp) / "notes.db"):
            conn = notes.connect()
            for name, session, group, context in (("Queue Retry", "one", "team", "100% reliable"), ("Queue Scan", "two", "team", "not here"), ("Überprüfung", "one", "other", "context")):
                payload = {"name": name, "purpose": "purpose", "prompt": "prompt", "context": context, "outcome": "outcome", "session_id": session, "group": group}
                with patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(io.StringIO()):
                    notes.highlight_create(conn, Namespace())
            for arguments, expected, absent in (
                (["--group", "team", "--session", "one", "--name", "QUEUE"], "Queue Retry", "Queue Scan"),
                (["--search", "100%"], "Queue Retry", "Queue Scan"),
                (["--name", "ÜBER"], "Überprüfung", "Queue Retry"),
                (["--search", "missing"], "no highlights found", "Queue Retry"),
            ):
                args = notes.build_parser().parse_args(["highlight", "list", *arguments])
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    notes.highlight_list(conn, args)
                self.assertIn(expected, output.getvalue())
                self.assertNotIn(absent, output.getvalue())
            conn.close()

    def test_highlight_links_use_prompt_time_and_explicit_links(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(notes, "DB_FILE", Path(temp) / "notes.db"):
            conn = notes.connect()
            for note_id, timestamp in ((1, "2026-01-01T10:00:00Z"), (2, "2026-01-01T11:00:00Z")):
                conn.execute("INSERT INTO notes (id, session_id, name, short_context, created_at, updated_at) VALUES (?, 'session', 'note', 'context', ?, ?)", (note_id, timestamp, timestamp))
            def create(name, session, timestamp):
                payload = {"name": name, "purpose": "purpose", "prompt": "prompt", "context": "context", "outcome": "outcome", "session_id": session, "source_timestamp": timestamp}
                with patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(io.StringIO()):
                    notes.highlight_create(conn, Namespace())
            create("before", "session", "2026-01-01T09:00:00Z")
            create("between", "session", "2026-01-01T12:30:00+02:00")
            create("after", "session", "2026-01-01T11:00:00Z")
            create("other session", "other", "2026-01-01T12:00:00Z")
            create("no timestamp", "session", None)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_highlights(conn, Namespace(note_id=1))
            self.assertIn("between", output.getvalue())
            self.assertIn("after", output.getvalue())
            self.assertNotIn("before", output.getvalue())
            self.assertNotIn("other session", output.getvalue())
            self.assertNotIn("no timestamp", output.getvalue())
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_bookmarks(conn, Namespace(note_id=1))
            self.assertIn("[2]", output.getvalue())
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_highlights(conn, Namespace(note_id=2))
            self.assertNotIn("between", output.getvalue())
            self.assertIn("after", output.getvalue())
            with contextlib.redirect_stdout(io.StringIO()):
                notes.highlight_link(conn, Namespace(note_id=2, highlight_id=5))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_highlights(conn, Namespace(note_id=2))
            self.assertIn("no timestamp", output.getvalue())
            self.assertIn("explicit link", output.getvalue())
            with contextlib.redirect_stdout(io.StringIO()):
                notes.highlight_unlink(conn, Namespace(note_id=2, highlight_id=5))
                notes.highlight_link(conn, Namespace(note_id=2, highlight_id=5))
                notes.highlight_delete(conn, Namespace(highlight_id=5))
            self.assertEqual(conn.execute("SELECT count(*) FROM note_highlights").fetchone()[0], 0)
            conn.close()

    def test_find_prompt_timestamp_requires_unique_match(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "rollout.jsonl"
            entry = {"timestamp": "2026-01-01T10:00:00Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "prompt"}]}}
            path.write_text(json.dumps(entry) + "\n")
            with patch.object(notes, "find_transcripts", return_value=[(path, "codex")]):
                self.assertEqual(notes.find_prompt_timestamp("session", "prompt"), entry["timestamp"])
                path.write_text((json.dumps(entry) + "\n") * 2)
                self.assertIsNone(notes.find_prompt_timestamp("session", "prompt"))

    def test_bookmark_and_highlight_capture_source_timestamp(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(notes, "DB_FILE", Path(temp) / "notes.db"):
            conn = notes.connect()
            args = Namespace(session_id="session", name="note", short_context="context", group=None, source_prompt="bookmark request", source_timestamp=None)
            with patch.object(notes, "find_prompt_timestamp", return_value="2026-01-01T10:00:00Z"), contextlib.redirect_stdout(io.StringIO()):
                notes.note_create(conn, args)
                payload = {"name": "highlight", "purpose": "purpose", "prompt": "prompt", "context": "context", "outcome": "outcome", "session_id": "session"}
                with patch("sys.stdin", io.StringIO(json.dumps(payload))):
                    notes.highlight_create(conn, Namespace())
            self.assertEqual(conn.execute("SELECT source_timestamp FROM notes").fetchone()[0], "2026-01-01T10:00:00Z")
            self.assertEqual(conn.execute("SELECT source_timestamp FROM highlights").fetchone()[0], "2026-01-01T10:00:00Z")
            conn.close()

    def test_highlight_lifecycle_with_existing_database(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "notes.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE groups (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '[]')")
            conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, name TEXT NOT NULL, short_context TEXT NOT NULL, group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, is_broken INTEGER NOT NULL DEFAULT 0, tags TEXT NOT NULL DEFAULT '[]')")
            conn.execute("INSERT INTO notes (session_id, name, short_context, created_at, updated_at) VALUES ('old', 'existing', 'context', 'now', 'now')")
            conn.commit()
            conn.close()
            with patch.object(notes, "DB_FILE", db):
                conn = notes.connect()
                payload = {"name": "Fix queue", "purpose": "Investigate", "prompt": "exact\nprompt", "context": "project", "outcome": "passed", "session_id": "session", "group": "team"}
                with patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(io.StringIO()):
                    notes.highlight_create(conn, Namespace())
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    notes.highlight_load(conn, Namespace(highlight_id=1))
                self.assertEqual(json.loads(output.getvalue())["prompt"], payload["prompt"])
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    notes.highlight_list(conn, Namespace(group="team", session=None, name=None, search=None, order_by="name"))
                self.assertIn("Fix queue", output.getvalue())
                with contextlib.redirect_stdout(io.StringIO()):
                    notes.group_delete(conn, Namespace(group_name="team"))
                self.assertIsNone(conn.execute("SELECT group_id FROM highlights").fetchone()[0])
                self.assertEqual(conn.execute("SELECT name FROM notes").fetchone()[0], "existing")
                with contextlib.redirect_stdout(io.StringIO()):
                    notes.highlight_delete(conn, Namespace(highlight_id=1))
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(notes.SessionNotesError):
                    notes.highlight_load(conn, Namespace(highlight_id=1))
                conn.close()

    def test_highlight_rejects_missing_fields_without_creating_group(self):
        conn = sqlite3.connect(":memory:")
        error = io.StringIO()
        with patch("sys.stdin", io.StringIO('{"group": "team"}')), contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
            notes.highlight_create(conn, Namespace())
        self.assertIn("session_id", error.getvalue())

    def test_highlight_reports_invalid_json(self):
        conn = sqlite3.connect(":memory:")
        error = io.StringIO()
        with patch("sys.stdin", io.StringIO("{")), contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
            notes.highlight_create(conn, Namespace())
        self.assertIn("invalid highlight JSON", error.getvalue())
        conn.close()

    def test_create_current_uses_the_selected_agent_id(self):
        for agent, expected in (("codex", "codex-id"), ("claude", "claude-id")):
            conn = sqlite3.connect(":memory:")
            conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, session_id TEXT, name TEXT, short_context TEXT, group_id INTEGER, created_at TEXT, updated_at TEXT, source_timestamp TEXT, tags TEXT NOT NULL DEFAULT '[]')")
            args = Namespace(agent=agent, name="bookmark", short_context="context", group=None)
            with patch.dict("os.environ", {"CODEX_THREAD_ID": "codex-id", "CLAUDE_CODE_SESSION_ID": "claude-id"}, clear=True), contextlib.redirect_stdout(io.StringIO()):
                notes.note_create_current(conn, args)
            self.assertEqual(conn.execute("SELECT session_id FROM notes").fetchone()[0], expected)
            conn.close()

    def test_create_current_requires_the_selected_agent_id(self):
        conn = sqlite3.connect(":memory:")
        args = Namespace(agent="codex", name="bookmark", short_context="context", group=None)
        error = io.StringIO()
        with patch.dict("os.environ", {"CLAUDE_CODE_SESSION_ID": "other-session"}, clear=True), contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
            notes.note_create_current(conn, args)
        self.assertIn("CODEX_THREAD_ID is not available", error.getvalue())
        self.assertIn("note create <session_id>", error.getvalue())
        conn.close()

    def test_note_rename_and_delete_report_missing_id(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, session_id TEXT, name TEXT, short_context TEXT, group_id INTEGER, created_at TEXT, updated_at TEXT, source_timestamp TEXT)")
        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
            notes.note_rename(conn, Namespace(note_id=404, new_name="renamed"))
        self.assertIn("no such note: 404", error.getvalue())
        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
            notes.note_delete(conn, Namespace(note_id=404))
        self.assertIn("no such note: 404", error.getvalue())
        conn.close()

    def test_mark_and_unmark_seen_filters_lists(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(notes, "DB_FILE", Path(temp) / "notes.db"):
            conn = notes.connect()
            with contextlib.redirect_stdout(io.StringIO()):
                notes.note_create(conn, Namespace(session_id="session", name="note", short_context="context", group=None, source_prompt=None, source_timestamp=None))
                payload = {"name": "highlight", "purpose": "purpose", "prompt": "prompt", "context": "context", "outcome": "outcome", "session_id": "session"}
                with patch("sys.stdin", io.StringIO(json.dumps(payload))):
                    notes.highlight_create(conn, Namespace())

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_list(conn, Namespace(group=None, only_unseen=True, order_by="created_at"))
            self.assertIn("[1]", output.getvalue())
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_list(conn, Namespace(group=None, session=None, name=None, search=None, only_unseen=True, order_by="created_at"))
            self.assertIn("[1]", output.getvalue())

            with contextlib.redirect_stdout(io.StringIO()):
                notes.note_mark_seen(conn, Namespace(note_id=1, session_id="viewer-session"))
                notes.highlight_mark_seen(conn, Namespace(highlight_id=1, session_id="viewer-session"))

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_list(conn, Namespace(group=None, only_unseen=False, order_by="created_at"))
            self.assertIn("seen by viewer-session", output.getvalue())
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_list(conn, Namespace(group=None, only_unseen=True, order_by="created_at"))
            self.assertNotIn("[1]", output.getvalue())
            self.assertIn("no notes yet", output.getvalue())

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_list(conn, Namespace(group=None, session=None, name=None, search=None, only_unseen=False, order_by="created_at"))
            self.assertIn("seen by viewer-session", output.getvalue())
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_list(conn, Namespace(group=None, session=None, name=None, search=None, only_unseen=True, order_by="created_at"))
            self.assertIn("no highlights found", output.getvalue())

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_load(conn, Namespace(highlight_id=1))
            self.assertEqual(json.loads(output.getvalue())["seen_by"], "viewer-session")

            with contextlib.redirect_stdout(io.StringIO()):
                notes.note_unmark_seen(conn, Namespace(note_id=1))
                notes.highlight_unmark_seen(conn, Namespace(highlight_id=1))

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_list(conn, Namespace(group=None, only_unseen=True, order_by="created_at"))
            self.assertIn("[1]", output.getvalue())
            conn.close()

    def test_highlight_update_builds_version_history(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(notes, "DB_FILE", Path(temp) / "notes.db"):
            conn = notes.connect()
            payload = {"name": "highlight", "purpose": "purpose", "prompt": "prompt", "context": "v1 context", "outcome": "v1 outcome", "session_id": "session"}
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(io.StringIO()):
                notes.highlight_create(conn, Namespace())

            with contextlib.redirect_stdout(io.StringIO()):
                notes.highlight_update(conn, Namespace(highlight_id=1, context="v2 context", outcome=None, side_effects=None, reason="learned more"))
                notes.highlight_update(conn, Namespace(highlight_id=1, context=None, outcome="v3 outcome", side_effects="cleanup", reason=None))

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_load(conn, Namespace(highlight_id=1))
            loaded = json.loads(output.getvalue())
            self.assertEqual(loaded["version"], 3)
            self.assertEqual(loaded["context"], "v2 context")
            self.assertEqual(loaded["outcome"], "v3 outcome")
            self.assertEqual(loaded["side_effects"], "cleanup")

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_history(conn, Namespace(highlight_id=1))
            versions = json.loads(output.getvalue())
            self.assertEqual([v["version"] for v in versions], [1, 2, 3])
            self.assertEqual(versions[0]["context"], "v1 context")
            self.assertEqual(versions[1]["reason"], "learned more")
            self.assertIsNone(versions[2]["reason"])
            conn.close()

    def test_highlight_update_rejects_missing_id_and_empty_update(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(notes, "DB_FILE", Path(temp) / "notes.db"):
            conn = notes.connect()
            error = io.StringIO()
            with contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
                notes.highlight_update(conn, Namespace(highlight_id=404, context="x", outcome=None, side_effects=None, reason=None))
            self.assertIn("no such highlight: 404", error.getvalue())

            payload = {"name": "highlight", "purpose": "purpose", "prompt": "prompt", "context": "context", "outcome": "outcome", "session_id": "session"}
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(io.StringIO()):
                notes.highlight_create(conn, Namespace())
            error = io.StringIO()
            with contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
                notes.highlight_update(conn, Namespace(highlight_id=1, context=None, outcome=None, side_effects=None, reason=None))
            self.assertIn("provide at least one of", error.getvalue())
            error = io.StringIO()
            with contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
                notes.highlight_history(conn, Namespace(highlight_id=404))
            self.assertIn("no such highlight: 404", error.getvalue())
            conn.close()

    def test_highlight_seen_keeps_history_and_unmark_removes_latest_only(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(notes, "DB_FILE", Path(temp) / "notes.db"):
            conn = notes.connect()
            payload = {"name": "highlight", "purpose": "purpose", "prompt": "prompt", "context": "context", "outcome": "outcome", "session_id": "session"}
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(io.StringIO()):
                notes.highlight_create(conn, Namespace())

            with contextlib.redirect_stdout(io.StringIO()):
                notes.highlight_mark_seen(conn, Namespace(highlight_id=1, session_id="alice", reason="first pass"))
                notes.highlight_mark_seen(conn, Namespace(highlight_id=1, session_id="bob", reason=None))

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_seen_history(conn, Namespace(highlight_id=1))
            history = output.getvalue()
            self.assertIn("seen by alice - first pass", history)
            self.assertIn("seen by bob", history)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_list(conn, Namespace(group=None, session=None, name=None, search=None, only_unseen=False, order_by="created_at"))
            self.assertIn("seen by bob", output.getvalue())

            with contextlib.redirect_stdout(io.StringIO()):
                notes.highlight_unmark_seen(conn, Namespace(highlight_id=1))

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_seen_history(conn, Namespace(highlight_id=1))
            history = output.getvalue()
            self.assertIn("seen by alice - first pass", history)
            self.assertNotIn("seen by bob", history)

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.highlight_list(conn, Namespace(group=None, session=None, name=None, search=None, only_unseen=False, order_by="created_at"))
            self.assertIn("seen by alice", output.getvalue())
            conn.close()

    def test_highlight_seen_schema_migrates_from_old_single_row_table(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "notes.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE groups (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '[]')")
            conn.execute("CREATE TABLE highlights (id INTEGER PRIMARY KEY, name TEXT, purpose TEXT, prompt TEXT, context TEXT, outcome TEXT, side_effects TEXT, session_id TEXT, source_message_id TEXT, source_timestamp TEXT, group_id INTEGER, created_at TEXT, updated_at TEXT, tags TEXT NOT NULL DEFAULT '[]')")
            conn.execute("INSERT INTO highlights (id, name, purpose, prompt, context, outcome, side_effects, session_id, created_at, updated_at) VALUES (1, 'old', 'purpose', 'prompt', 'context', 'outcome', '', 'session', 'now', 'now')")
            conn.execute("CREATE TABLE highlight_seen (highlight_id INTEGER PRIMARY KEY REFERENCES highlights(id) ON DELETE CASCADE, session_id TEXT NOT NULL, seen_at TEXT NOT NULL)")
            conn.execute("INSERT INTO highlight_seen (highlight_id, session_id, seen_at) VALUES (1, 'carol', '2026-01-01T00:00:00Z')")
            conn.commit()
            conn.close()
            with patch.object(notes, "DB_FILE", db):
                conn = notes.connect()
                row = conn.execute("SELECT highlight_id, session_id, seen_at, reason FROM highlight_seen").fetchone()
                self.assertEqual(row, (1, "carol", "2026-01-01T00:00:00Z", None))
                with contextlib.redirect_stdout(io.StringIO()):
                    notes.highlight_mark_seen(conn, Namespace(highlight_id=1, session_id="dave", reason="second look"))
                self.assertEqual(conn.execute("SELECT count(*) FROM highlight_seen").fetchone()[0], 2)
                conn.close()

    def test_mark_seen_rejects_missing_id_and_unmark_rejects_unseen(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, session_id TEXT, name TEXT, short_context TEXT, group_id INTEGER, created_at TEXT, updated_at TEXT, source_timestamp TEXT)")
        conn.execute("CREATE TABLE note_seen (note_id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, seen_at TEXT NOT NULL)")
        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
            notes.note_mark_seen(conn, Namespace(note_id=404, session_id="viewer"))
        self.assertIn("no such note: 404", error.getvalue())
        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
            notes.note_unmark_seen(conn, Namespace(note_id=404))
        self.assertIn("not marked seen", error.getvalue())
        conn.close()

    def test_note_tags_create_filter_and_set(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(notes, "DB_FILE", Path(temp) / "notes.db"):
            conn = notes.connect()
            with contextlib.redirect_stdout(io.StringIO()):
                notes.note_create(conn, Namespace(session_id="session", name="tagged", short_context="context", group=None, tags=["Queue", "queue", " urgent "], source_prompt=None, source_timestamp=None))
                notes.note_create(conn, Namespace(session_id="session", name="untagged", short_context="context", group=None, tags=None, source_prompt=None, source_timestamp=None))

            self.assertEqual(json.loads(conn.execute("SELECT tags FROM notes WHERE name = 'tagged'").fetchone()[0]), ["Queue", "queue", "urgent"])

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_list(conn, Namespace(group=None, tag="urgent", only_unseen=False, order_by="created_at"))
            self.assertIn("tags: Queue, queue, urgent", output.getvalue())
            self.assertNotIn("untagged", output.getvalue())

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                notes.note_list(conn, Namespace(group=None, tag="missing", only_unseen=False, order_by="created_at"))
            self.assertIn("no notes yet", output.getvalue())

            with contextlib.redirect_stdout(io.StringIO()):
                notes.note_set_tags(conn, Namespace(note_id=1, tags=["renamed"]))
            self.assertEqual(json.loads(conn.execute("SELECT tags FROM notes WHERE id = 1").fetchone()[0]), ["renamed"])

            with contextlib.redirect_stdout(io.StringIO()):
                notes.note_set_tags(conn, Namespace(note_id=1, tags=[]))
            self.assertEqual(conn.execute("SELECT tags FROM notes WHERE id = 1").fetchone()[0], "[]")

            error = io.StringIO()
            with contextlib.redirect_stderr(error), self.assertRaises(notes.SessionNotesError):
                notes.note_set_tags(conn, Namespace(note_id=404, tags=["x"]))
            self.assertIn("no such note: 404", error.getvalue())
            conn.close()

    def test_load_claude_and_codex_transcripts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            claude = root / ".claude/projects/project/claude-id.jsonl"
            codex = root / ".codex/archived_sessions/rollout-codex-id.jsonl"
            for path in (claude, codex):
                path.parent.mkdir(parents=True, exist_ok=True)
            claude.write_text(json.dumps({"timestamp": "2026-01-02T00:00:00Z", "type": "user", "message": {"content": "claude message"}}) + "\n")
            codex.write_text("\n".join(json.dumps(entry) for entry in [
                {"timestamp": "2025-01-01T00:00:00Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "old"}]}},
                {"timestamp": "2026-01-02T00:00:00Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "codex message"}]}},
                {"timestamp": "2026-01-02T00:00:00Z", "type": "response_item", "payload": {"type": "function_call", "role": "assistant", "content": [{"type": "output_text", "text": "tool call"}]}},
            ]) + "\n{incomplete")
            conn = sqlite3.connect(":memory:")
            conn.execute("CREATE TABLE notes (id INTEGER, session_id TEXT, created_at TEXT, is_broken INTEGER, updated_at TEXT, source_timestamp TEXT, name TEXT, short_context TEXT)")
            conn.execute("CREATE TABLE highlights (id INTEGER, name TEXT, purpose TEXT, source_timestamp TEXT, session_id TEXT, created_at TEXT)")
            conn.execute("CREATE TABLE note_highlights (note_id INTEGER, highlight_id INTEGER)")
            conn.executemany("INSERT INTO notes VALUES (?, ?, ?, 0, '', NULL, 'name', 'context')", [(1, "claude-id", "2026-01-01T00:00:00Z"), (2, "codex-id", "2026-01-01T00:00:00Z")])
            with patch.object(Path, "home", return_value=root), patch.dict("os.environ", {"CODEX_HOME": str(root / ".codex")}):
                for note_id, expected in ((1, "claude message"), (2, "codex message")):
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        notes.note_load(conn, Namespace(note_id=note_id))
                    self.assertIn(expected, output.getvalue())
                    self.assertNotIn("old", output.getvalue())
                    self.assertNotIn("tool call", output.getvalue())
            conn.close()


if __name__ == "__main__":
    unittest.main()
