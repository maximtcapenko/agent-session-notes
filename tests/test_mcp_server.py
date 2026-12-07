import json
import asyncio
import os
import signal
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters


class MCPServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_bookmark_and_highlight_workflow(self):
        with tempfile.TemporaryDirectory() as temp:
            installed_command = os.environ.get("SESSION_NOTES_TEST_COMMAND")
            params = StdioServerParameters(
                command=installed_command or sys.executable,
                args=[] if installed_command else ["-m", "mcp_server"],
                env={"HOME": temp, "CODEX_HOME": str(Path(temp) / ".codex")},
            )
            async with Client(params) as client:
                tools = await client.list_tools()
                self.assertIn("create_bookmark", {tool.name for tool in tools.tools})
                self.assertIn("list_highlights", {tool.name for tool in tools.tools})
                result = await client.call_tool("create_bookmark", {
                    "session_id": "test-session", "name": "Bookmark", "short_context": "context",
                    "source_timestamp": "2026-01-01T00:00:00Z", "tags": ["queue", "urgent"],
                })
                self.assertFalse(result.is_error)
                self.assertIn("created note 1", result.content[0].text)
                result = await client.call_tool("list_bookmarks", {"tag": "urgent"})
                self.assertIn("Bookmark", result.content[0].text)
                self.assertIn("tags: queue, urgent", result.content[0].text)
                result = await client.call_tool("list_bookmarks", {"tag": "missing"})
                self.assertIn("no notes yet", result.content[0].text)
                result = await client.call_tool("set_bookmark_tags", {"note_id": 1, "tags": ["renamed"]})
                self.assertIn("set tags for note 1: renamed", result.content[0].text)
                result = await client.call_tool("set_bookmark_tags", {"note_id": 1})
                self.assertIn("cleared tags for note 1", result.content[0].text)
                result = await client.call_tool("create_highlight", {
                    "name": "Queue", "purpose": "investigate", "prompt": "exact prompt",
                    "context": "context", "outcome": "fixed", "session_id": "test-session",
                    "source_timestamp": "2026-01-02T00:00:00Z", "group": "team",
                })
                self.assertFalse(result.is_error)
                result = await client.call_tool("list_bookmark_highlights", {"note_id": 1})
                self.assertIn("Queue", result.content[0].text)
                result = await client.call_tool("list_highlights", {"group": "team", "search": "FIXED"})
                self.assertIn("Queue", result.content[0].text)
                result = await client.call_tool("load_highlight", {"highlight_id": 1})
                self.assertEqual(json.loads(result.content[0].text)["prompt"], "exact prompt")
                results = await asyncio.gather(*[
                    client.call_tool("load_highlight", {"highlight_id": 1}),
                    client.call_tool("list_bookmarks", {}),
                    client.call_tool("list_highlights", {"search": "missing"}),
                ])
                self.assertEqual(json.loads(results[0].content[0].text)["prompt"], "exact prompt")
                self.assertIn("Bookmark", results[1].content[0].text)
                self.assertEqual(results[2].content[0].text, "no highlights found")
                result = await client.call_tool("load_highlight", {"highlight_id": 999})
                self.assertTrue(result.is_error)
                self.assertIn("no such highlight", result.content[0].text)

                result = await client.call_tool("list_bookmarks", {"only_unseen": True})
                self.assertIn("Bookmark", result.content[0].text)
                result = await client.call_tool("mark_bookmark_seen", {"note_id": 1, "session_id": "viewer"})
                self.assertIn("marked note 1 as seen by viewer", result.content[0].text)
                result = await client.call_tool("list_bookmarks", {"only_unseen": True})
                self.assertNotIn("Bookmark", result.content[0].text)
                result = await client.call_tool("mark_bookmark_seen", {"note_id": 1})
                self.assertIn("unmarked note 1 as seen", result.content[0].text)
                result = await client.call_tool("list_bookmarks", {"only_unseen": True})
                self.assertIn("Bookmark", result.content[0].text)

                result = await client.call_tool("mark_highlight_seen", {"highlight_id": 1, "session_id": "viewer"})
                self.assertIn("marked highlight 1 as seen by viewer", result.content[0].text)
                result = await client.call_tool("list_highlights", {"only_unseen": True})
                self.assertEqual(result.content[0].text, "no highlights found")

                result = await client.call_tool("update_highlight", {"highlight_id": 1, "outcome": "fixed and verified", "reason": "double-checked"})
                self.assertIn("updated highlight 1 to version 2", result.content[0].text)
                result = await client.call_tool("list_highlight_versions", {"highlight_id": 1})
                versions = json.loads(result.content[0].text)
                self.assertEqual([v["version"] for v in versions], [1, 2])
                self.assertEqual(versions[1]["reason"], "double-checked")
                result = await client.call_tool("load_highlight", {"highlight_id": 1})
                self.assertEqual(json.loads(result.content[0].text)["outcome"], "fixed and verified")

                result = await client.call_tool("mark_highlight_seen", {"highlight_id": 1, "session_id": "second-viewer", "reason": "re-review"})
                self.assertIn("marked highlight 1 as seen by second-viewer (re-review)", result.content[0].text)
                result = await client.call_tool("list_highlight_seen_history", {"highlight_id": 1})
                history = result.content[0].text
                self.assertIn("seen by viewer", history)
                self.assertIn("seen by second-viewer - re-review", history)
                result = await client.call_tool("mark_highlight_seen", {"highlight_id": 1})
                self.assertIn("removed most recent review", result.content[0].text)
                result = await client.call_tool("list_highlight_seen_history", {"highlight_id": 1})
                history = result.content[0].text
                self.assertIn("seen by viewer", history)
                self.assertNotIn("second-viewer", history)

                self.assertTrue((Path(temp) / ".session-notes" / "notes.db").exists())

    async def test_sigint_and_sigterm_exit_cleanly(self):
        installed_command = os.environ.get("SESSION_NOTES_TEST_COMMAND")
        command = installed_command or sys.executable
        args = [] if installed_command else ["-m", "mcp_server"]
        for sig in (signal.SIGINT, signal.SIGTERM):
            with tempfile.TemporaryDirectory() as temp:
                proc = await asyncio.create_subprocess_exec(
                    command, *args,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    env={**os.environ, "HOME": temp, "CODEX_HOME": str(Path(temp) / ".codex")},
                )
                await asyncio.sleep(2)
                proc.send_signal(sig)
                try:
                    _, stderr = await asyncio.wait_for(proc.communicate(), timeout=5)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.communicate()
                    self.fail(f"server did not exit after {sig.name}")
                self.assertEqual(proc.returncode, 0, stderr.decode())
                self.assertNotIn(b"Traceback", stderr)


if __name__ == "__main__":
    unittest.main()
