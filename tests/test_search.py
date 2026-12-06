import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.adapters.xai_api import RESPONSES_URL, XaiApiAdapter
from grok_radar.cli import main
from grok_radar.config import default_cli_args, load_config
from grok_radar.cost import HARD_CUMULATIVE_CAP, HARD_PROBE_CAP, CostGuard, search_upper_bound
from grok_radar.errors import AdapterError, ConfigError, CostError
from grok_radar.inbox import list_candidates, promote
from grok_radar.search_probe import display_summary, run_search, search_prompt
from grok_radar.vault import Vault

KEY = "xai-testkey"


class _Body:
    def __init__(self, payload: dict):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        parent = Path(self.tmp.name)
        self.vault = Vault(parent / "public", parent / "private")
        self.guard = CostGuard(self.vault, probe_cap=HARD_PROBE_CAP, cumulative_cap=HARD_CUMULATIVE_CAP)
        self.previous = os.environ.get("XAI_API_KEY")
        os.environ["XAI_API_KEY"] = KEY

    def tearDown(self):
        if self.previous is None:
            os.environ.pop("XAI_API_KEY", None)
        else:
            os.environ["XAI_API_KEY"] = self.previous

    def test_dry_run_estimates_without_a_request(self):
        calls = []

        def opener(req, timeout=30):
            calls.append(req)
            raise AssertionError("network")

        result = run_search(
            topic="northglass-lanterns",
            question="What is publicly said about the lantern trial?",
            adapter=XaiApiAdapter(model="grok-4.7", opener=opener),
            vault=self.vault,
            guard=self.guard,
            allow_live=False,
            dry_run=True,
            now="2026-06-01T18:00:00Z",
        )
        self.assertEqual(calls, [])
        self.assertTrue(result["dry_run"])
        self.assertTrue(result["would_call"])
        self.assertEqual(result["tools"], ["web_search", "x_search"])
        estimate = Decimal(result["estimate_usd"])
        self.assertGreaterEqual(estimate, Decimal("0.137384"))
        self.assertLessEqual(estimate, HARD_PROBE_CAP)
        self.assertEqual(
            estimate,
            search_upper_bound(
                search_prompt("northglass-lanterns", "What is publicly said about the lantern trial?")
            ),
        )
        self.assertEqual(self.guard.rows(), [])
        self.assertFalse((self.vault.private_root / "_search_cache.jsonl").exists())

    def test_missing_key_refuses_before_a_request(self):
        os.environ.pop("XAI_API_KEY", None)
        calls = []

        def opener(req, timeout=30):
            calls.append(req)
            raise AssertionError("network")

        with self.assertRaises(AdapterError) as caught:
            run_search(
                topic="northglass-lanterns",
                question="What is publicly said about the lantern trial?",
                adapter=XaiApiAdapter(model="grok-4.7", opener=opener),
                vault=self.vault,
                guard=self.guard,
                allow_live=True,
                dry_run=True,
                now="2026-06-01T18:00:00Z",
            )
        self.assertNotIn(KEY, str(caught.exception))
        self.assertEqual(calls, [])

    def test_one_search_call_writes_cache_and_ledger(self):
        calls = []

        def opener(req, timeout=30):
            calls.append((req, timeout))
            long_summary = "The trial log called that a pass. " + ("detail " * 80)
            return _Body(
                {
                    "output_text": long_summary,
                    "citations": [
                        {
                            "url": "https://x.com/ada_northglass/status/1",
                            "author_handle": "ada_northglass",
                            "created_at": "2026-06-01T15:00:00Z",
                            "text": "THIS POST BODY MUST NOT BE STORED " * 20,
                        }
                    ],
                    "usage": {
                        "input_tokens": 120,
                        "output_tokens": 400,
                        "input_tokens_details": {"cached_tokens": 10},
                        "output_tokens_details": {"reasoning_tokens": 300},
                        "num_sources_used": 1,
                        "server_side_tool_usage_details": {
                            "web_search_calls": 1,
                            "x_posts_fetched": 4,
                            "x_users_fetched": 1,
                        },
                        "cost_in_usd_ticks": 1373840000,
                    },
                }
            )

        adapter = XaiApiAdapter(model="grok-4.7", opener=opener)
        result = run_search(
            topic="northglass-lanterns",
            question="What is publicly said about the lantern trial?",
            adapter=adapter,
            vault=self.vault,
            guard=self.guard,
            allow_live=True,
            dry_run=False,
            now="2026-06-01T18:00:00Z",
        )
        self.assertEqual(len(calls), 1)
        request, timeout = calls[0]
        self.assertEqual(timeout, 90)
        self.assertEqual(request.full_url, RESPONSES_URL)
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual([tool["type"] for tool in body["tools"]], ["web_search", "x_search"])
        self.assertNotIn(KEY, request.data.decode("utf-8"))
        self.assertGreater(len(result["summary"]), 500)
        self.assertNotIn("…", result["summary"])
        self.assertLess(len(display_summary(result["summary"])), len(result["summary"]))
        self.assertEqual(result["actual_usd"], "0.137384")
        self.assertEqual(result["sources"][0]["url"], "https://x.com/ada_northglass/status/1")
        self.assertEqual(result["sources"][0]["author_handle"], "ada_northglass")
        self.assertEqual(result["sources"][0]["date"], "2026-06-01T15:00:00Z")
        self.assertEqual(len(result["candidate_ids"]), 1)
        ledger = self.guard.rows()[0]
        self.assertEqual(ledger["input_tokens"], 120)
        self.assertEqual(ledger["output_tokens"], 400)
        self.assertEqual(ledger["reasoning_tokens"], 300)
        self.assertEqual(ledger["cached_tokens"], 10)
        self.assertEqual(ledger["web_search_calls"], 1)
        self.assertEqual(ledger["x_posts_fetched"], 4)
        self.assertEqual(ledger["x_users_fetched"], 1)
        self.assertEqual(ledger["num_sources_used"], 1)
        cache = (self.vault.private_root / "_search_cache.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("THIS POST BODY", cache)
        stored = json.loads(cache.splitlines()[0])
        self.assertEqual(stored["summary"], result["summary"])
        self.assertGreater(len(stored["summary"]), 500)
        candidate = self.vault.get("private", result["candidate_ids"][0])
        self.assertEqual(candidate["inbox_status"], "candidate")
        self.assertEqual(candidate["review_status"], "unreviewed")
        self.assertEqual(candidate["source_url"], "https://x.com/ada_northglass/status/1")
        self.assertNotIn("THIS POST BODY", json.dumps(candidate))
        self.assertEqual(len(list_candidates(self.vault)), 1)
        promoted = promote(self.vault, result["candidate_ids"][0])
        self.assertEqual(promoted["review_status"], "reviewed")
        self.assertEqual(self.vault.get("public", promoted["id"])["source_url"], candidate["source_url"])
        self.assertEqual(list_candidates(self.vault), [])
        again = run_search(
            topic="northglass-lanterns",
            question="What is publicly said about the lantern trial?",
            adapter=adapter,
            vault=self.vault,
            guard=self.guard,
            allow_live=True,
            dry_run=False,
            now="2026-06-01T18:05:00Z",
        )
        self.assertTrue(again["already_recorded"])
        self.assertEqual(len(calls), 1)

    def test_lowered_cap_blocks_the_search(self):
        calls = []

        def opener(req, timeout=30):
            calls.append(req)
            raise AssertionError("network")

        guard = CostGuard(self.vault, probe_cap=Decimal("0.001000"), cumulative_cap=Decimal("0.001000"))
        with self.assertRaises(CostError):
            run_search(
                topic="northglass-lanterns",
                question="What is publicly said about the lantern trial?",
                adapter=XaiApiAdapter(model="grok-4.7", opener=opener),
                vault=self.vault,
                guard=guard,
                allow_live=True,
                dry_run=True,
                now="2026-06-01T18:00:00Z",
            )
        self.assertEqual(calls, [])

    def test_cli_dry_run_shape(self):
        stdout = StringIO()
        with redirect_stdout(stdout):
            code = main(
                [
                    "probe",
                    "--live-search",
                    "--topic",
                    "northglass-lanterns",
                    "--question",
                    "What is publicly said about the lantern trial?",
                    "--dry-run",
                    "--public-root",
                    str(self.vault.public_root),
                    "--private-root",
                    str(self.vault.private_root),
                ]
            )
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["tools"], ["web_search", "x_search"])

    def test_default_grok_flags_are_offline_and_never_auto_approve(self):
        args = default_cli_args("grok-4.7", offline=True)
        self.assertEqual(
            args,
            [
                "-p",
                "--output-format",
                "json",
                "--model",
                "grok-4.7",
                "--disable-web-search",
                "--disallowed-tools",
                "search_tool,use_tool",
            ],
        )
        self.assertNotIn("--always-approve", args)
        loaded = load_config({})
        self.assertEqual(list(loaded.cli_args), args)
        self.assertTrue(loaded.cli_offline)
        with self.assertRaises(ConfigError):
            load_config({"GROK_RADAR_CLI_ARGS": "[\"--always-approve\"]"})


if __name__ == "__main__":
    unittest.main()
