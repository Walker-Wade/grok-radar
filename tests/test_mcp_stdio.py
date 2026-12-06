import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.mcp_stdio import TOOLS, handle, read_message, write_message
from grok_radar.probe import load_bundled_example, run_probe
from grok_radar.adapters.mock import MockAdapter
from grok_radar.cost import HARD_CUMULATIVE_CAP, HARD_PROBE_CAP, CostGuard
from grok_radar.vault import Vault

ROOT = Path(__file__).resolve().parents[1]


def _frame(payload: dict) -> bytes:
    body = json.dumps(payload).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


class McpStdioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        parent = Path(self.tmp.name)
        self.vault = Vault(parent / "public", parent / "private")
        guard = CostGuard(self.vault, probe_cap=HARD_PROBE_CAP, cumulative_cap=HARD_CUMULATIVE_CAP)
        self.observation = run_probe(
            load_bundled_example(),
            MockAdapter(),
            self.vault,
            guard,
            allow_live=False,
        )

    def test_four_tools_read_the_public_vault(self):
        listed = handle(self.vault, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = [tool["name"] for tool in listed["result"]["tools"]]
        self.assertEqual(tuple(names), TOOLS)
        found = handle(
            self.vault,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "vault_search", "arguments": {"query": "lantern"}},
            },
        )
        payload = json.loads(found["result"]["content"][0]["text"])
        self.assertEqual(payload["matches"][0]["id"], self.observation["id"])
        fetched = handle(
            self.vault,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "vault_get",
                    "arguments": {"address": f"vault://public/{self.observation['id']}"},
                },
            },
        )
        document = json.loads(fetched["result"]["content"][0]["text"])
        self.assertEqual(document["topic"], "northglass-lanterns")
        entities = handle(
            self.vault,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "vault_list_entities", "arguments": {"kind": "topic"}},
            },
        )
        self.assertEqual(json.loads(entities["result"]["content"][0]["text"])["entities"], ["northglass-lanterns"])
        claims = handle(
            self.vault,
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "vault_read_claims",
                    "arguments": {"observation_id": self.observation["id"]},
                },
            },
        )
        issues = json.loads(claims["result"]["content"][0]["text"])["issues"]
        self.assertGreaterEqual(len(issues), 1)
        self.assertEqual(issues[0]["observation_id"], self.observation["id"])
        denied = handle(
            self.vault,
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "create_posts", "arguments": {}},
            },
        )
        self.assertTrue(denied["result"]["isError"])
        private = handle(
            self.vault,
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "vault_get", "arguments": {"address": "vault://private/rcpt_abc"}},
            },
        )
        self.assertTrue(private["result"]["isError"])

    def test_subprocess_stdio_framing(self):
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "grok_radar.mcp_stdio",
                "--public-root",
                str(self.vault.public_root),
                "--private-root",
                str(self.vault.private_root),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=ROOT,
            env={"PATH": os_path(), "PYTHONPATH": str(ROOT / "src"), "HOME": "/tmp"},
        )
        assert proc.stdin is not None and proc.stdout is not None
        try:
            proc.stdin.write(
                _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            )
            proc.stdin.flush()
            message = read_message(proc.stdout)
        finally:
            proc.kill()
            proc.wait(timeout=5)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()
        self.assertIsNotNone(message)
        assert message is not None
        self.assertEqual(message["result"]["serverInfo"]["name"], "grok-radar")
        self.assertEqual(message["result"]["protocolVersion"], "2024-11-05")


def os_path() -> str:
    import os

    return os.environ["PATH"]


class FramingTests(unittest.TestCase):
    def test_round_trip(self):
        from io import BytesIO

        buffer = BytesIO()
        write_message(buffer, {"jsonrpc": "2.0", "id": 9, "result": {"ok": True}})
        buffer.seek(0)
        self.assertEqual(read_message(buffer)["id"], 9)


if __name__ == "__main__":
    unittest.main()
