import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.cli import main
from grok_radar.errors import PolicyError
from grok_radar.mcp_readonly import McpTransportError, dispatch_readonly, readonly_tools

DENIED = (
    "create_posts",
    "send_chat_message",
    "users_id_block",
    "follow_list",
    "pin_list",
    "create_lists",
    "media_upload",
    "article_create_draft",
    "create_scheduled_broadcast",
    "go_live_scheduled_broadcast",
    "schedule_call",
    "delete_users_bookmark",
    "get_chat_conversations",
    "get_users_bookmarks",
    "get_users_timeline",
    "search_posts_all_extra",
    "SEARCH_POSTS_ALL",
    "",
)


def _run(argv):
    stdout, stderr = StringIO(), StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class McpTests(unittest.TestCase):
    def test_allowlist_is_public_read_only(self):
        names = readonly_tools()
        self.assertIn("search_posts_all", names)
        self.assertIn("get_posts_by_id", names)
        for name in DENIED:
            self.assertNotIn(name, names)

    def test_writes_fail_before_the_missing_transport(self):
        for name in DENIED:
            with self.assertRaises(PolicyError) as caught:
                dispatch_readonly(name, {"text": "no"})
            self.assertNotIsInstance(caught.exception, McpTransportError)
            self.assertNotIn("Day 1-3", str(caught.exception))

    def test_reads_are_not_wired_to_a_network(self):
        with self.assertRaises(McpTransportError):
            dispatch_readonly("search_posts_all", {"query": "lanterns"})

    def test_cli_check(self):
        code, stdout, _stderr = _run(["mcp", "check", "search_users"])
        self.assertEqual(code, 0)
        self.assertEqual(stdout.strip(), "read")
        code, _stdout, stderr = _run(["mcp", "check", "create_posts"])
        self.assertEqual(code, 3)
        self.assertIn("not allowed", stderr)
        code, _stdout, stderr = _run(["mcp", "check", "get_users_bookmarks"])
        self.assertEqual(code, 3)
        self.assertIn("not allowed", stderr)


if __name__ == "__main__":
    unittest.main()
