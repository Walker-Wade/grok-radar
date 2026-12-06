import io
import json
import os
import sys
import unittest
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.adapters.base import build_prompt
from grok_radar.adapters.grok_cli import GrokCliAdapter
from grok_radar.adapters.mock import summarize
from grok_radar.adapters.xai_api import CHAT_URL, XaiApiAdapter
from grok_radar.cost import HARD_CUMULATIVE_CAP, HARD_PROBE_CAP, CostGuard, estimate_usd
from grok_radar.errors import AdapterError, AdapterUnavailable, ConfigError, CostError, PolicyError
from grok_radar.probe import address_ids, load_bundled_example, run_probe
from grok_radar.vault import Vault

KEY = "xai-testkey"
SUMMARY = (
    "4 synthetic posts on northglass-lanterns. "
    "Highest like count is 18 from @ada_northglass: "
    "Northglass tried the river lanterns at dusk. The current took three of them "
    "under the bridge and the trial log called that a pass. "
    "Unresolved in posts by @cio_glass, @bem_locks."
)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        parent = Path(self.tmp.name)
        self.vault = Vault(parent / "public", parent / "private")
        self.guard = CostGuard(
            self.vault,
            probe_cap=HARD_PROBE_CAP,
            cumulative_cap=HARD_CUMULATIVE_CAP,
        )
        self.request = load_bundled_example()

    def test_mock_summary_is_deterministic(self):
        summary, claims = summarize(self.request)
        self.assertEqual(summary, SUMMARY)
        self.assertEqual([claim.id for claim in claims], ["claim_1", "claim_2", "claim_3", "claim_4"])
        self.assertEqual([claim.confidence for claim in claims], [1.0, 0.61, 0.39, 0.22])
        prompt = build_prompt(self.request)
        self.assertIn("read-only research probe", prompt)
        self.assertIn("Do not propose posting", prompt)
        for post in self.request.posts:
            self.assertIn(post.id, prompt)
        self.assertNotIn("create_posts", prompt)

    def test_mock_probe_spends_nothing_and_is_idempotent(self):
        from grok_radar.adapters.mock import MockAdapter

        first = run_probe(self.request, MockAdapter(), self.vault, self.guard, allow_live=False)
        second = run_probe(self.request, MockAdapter(), self.vault, self.guard, allow_live=False)
        self.assertEqual(first["cost_usd"], "0.000000")
        self.assertEqual(first["adapter"], "mock")
        self.assertEqual(first["created_at"], "2026-06-01T15:30:00Z")
        self.assertTrue(first["synthetic_only"])
        self.assertEqual(first, second)
        self.assertEqual(self.guard.spent(), Decimal("0.000000"))
        self.assertEqual(len(self.guard.rows()), 1)
        self.assertTrue((self.vault.public_root / f"{first['id']}.json").is_file())
        self.assertFalse((self.vault.public_root / "_cost_ledger.jsonl").exists())

    def test_xai_refuses_before_any_http(self):
        calls = []

        def opener(req, timeout=30):
            calls.append(req)
            raise AssertionError("network")

        adapter = XaiApiAdapter(model="grok-4.7", opener=opener)
        with self.assertRaises(PolicyError):
            run_probe(self.request, adapter, self.vault, self.guard, allow_live=False)
        self.assertEqual(calls, [])
        previous = os.environ.get("XAI_API_KEY")
        os.environ.pop("XAI_API_KEY", None)
        try:
            with self.assertRaises(AdapterError) as caught:
                run_probe(self.request, adapter, self.vault, self.guard, allow_live=True)
            self.assertNotIn(KEY, str(caught.exception))
            self.assertIn("XAI_API_KEY", str(caught.exception))
        finally:
            if previous is not None:
                os.environ["XAI_API_KEY"] = previous
        self.assertEqual(calls, [])
        self.assertEqual(self.guard.rows(), [])

    def test_xai_success_and_overage_and_redaction(self):
        calls = []

        def opener(req, timeout=30):
            calls.append((req, timeout))
            if len(calls) > 1:
                raise AssertionError("second http call")
            content = {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "summary": "The trial log called that a pass.",
                                    "claims": [
                                        {
                                            "text": "The trial log called that a pass.",
                                            "confidence": 0.8,
                                            "supporting_post_ids": ["syn_northglass_001", "not_a_post"],
                                        }
                                    ],
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 0, "completion_tokens": 10},
            }
            return _Body(content)

        os.environ["XAI_API_KEY"] = KEY
        adapter = XaiApiAdapter(model="grok-4.7", opener=opener)
        document = run_probe(
            self.request,
            adapter,
            self.vault,
            self.guard,
            allow_live=True,
            now="2026-06-01T18:00:00Z",
        )
        self.assertEqual(document["adapter"], "xai_api")
        self.assertEqual(document["summary"], "The trial log called that a pass.")
        self.assertEqual(document["claims"][0]["supporting_post_ids"], ["syn_northglass_001"])
        request, timeout = calls[0]
        self.assertEqual(timeout, 90)
        self.assertEqual(request.full_url, CHAT_URL)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), f"Bearer {KEY}")
        body = json.loads(request.data.decode("utf-8"))
        self.assertNotIn(KEY, request.data.decode("utf-8"))
        self.assertNotIn("tools", body)
        self.assertNotIn("search_parameters", body)
        self.assertEqual(body["max_tokens"], 512)
        self.assertEqual(body["model"], "grok-4.7")
        _, _, receipt_id = address_ids(
            "xai_api",
            "grok-4.7",
            self.request.topic,
            self.request.question,
            [post.id for post in self.request.posts],
        )
        receipt = self.vault.get("private", receipt_id)
        self.assertNotIn(KEY, json.dumps(receipt))
        self.assertNotIn(KEY, json.dumps(document))
        again = run_probe(self.request, adapter, self.vault, self.guard, allow_live=True)
        self.assertEqual(again["id"], document["id"])
        self.assertEqual(len(calls), 1)

        def leak(req, timeout=30):
            raise RuntimeError(f"boom {KEY}")

        other = self.request
        from grok_radar.adapters.base import ProbeRequest

        leaked = XaiApiAdapter(model="grok-4.7", opener=leak)
        changed = ProbeRequest(
            topic=other.topic,
            question="What changed overnight in the lantern trial?",
            posts=other.posts,
        )
        with self.assertRaises(AdapterError) as caught:
            run_probe(changed, leaked, self.vault, self.guard, allow_live=True, now="2026-06-01T19:00:00Z")
        self.assertNotIn(KEY, str(caught.exception))

        def denied(req, timeout=30):
            body = f"quota exceeded {KEY}".encode()
            raise urllib.error.HTTPError(
                CHAT_URL, 401, "no", urllib.request.Request(CHAT_URL).headers, io.BytesIO(body)
            )

        denied_adapter = XaiApiAdapter(model="grok-4.7", opener=denied)
        question = ProbeRequest(topic=other.topic, question="Who rows behind the lanterns?", posts=other.posts)
        with self.assertRaises(AdapterError) as caught:
            run_probe(question, denied_adapter, self.vault, self.guard, allow_live=True, now="2026-06-01T19:10:00Z")
        self.assertIn("HTTP 401", str(caught.exception))
        self.assertIn("quota exceeded", str(caught.exception))
        self.assertNotIn(KEY, str(caught.exception))

    def test_xai_records_usage_above_the_cap_then_stops(self):
        calls = []

        def opener(req, timeout=30):
            calls.append(req)
            content = {
                "choices": [{"message": {"content": "The trial log called that a pass."}}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 300000},
            }
            return _Body(content)

        os.environ["XAI_API_KEY"] = KEY
        adapter = XaiApiAdapter(model="grok-4.7", opener=opener)
        with self.assertRaises(CostError) as caught:
            run_probe(self.request, adapter, self.vault, self.guard, allow_live=True, now="2026-06-01T18:00:00Z")
        self.assertIn("vault://public/", str(caught.exception))
        self.assertEqual(self.guard.spent(), Decimal("3.600000"))
        self.assertTrue(any(self.vault.public_root.glob("obs_*.json")))
        from grok_radar.adapters.base import ProbeRequest

        follow = ProbeRequest(
            topic=self.request.topic,
            question="Should the Friday window stay closed?",
            posts=self.request.posts,
        )
        with self.assertRaises(CostError):
            run_probe(follow, adapter, self.vault, self.guard, allow_live=True, now="2026-06-01T18:05:00Z")
        self.assertEqual(len(calls), 1)

    def test_lowered_cap_blocks_the_call(self):
        calls = []

        def opener(req, timeout=30):
            calls.append(req)
            raise AssertionError("network")

        parent = Path(self.tmp.name) / "tight"
        vault = Vault(parent / "public", parent / "private")
        guard = CostGuard(vault, probe_cap=Decimal("0.001000"), cumulative_cap=Decimal("0.001000"))
        os.environ["XAI_API_KEY"] = KEY
        adapter = XaiApiAdapter(model="grok-4.7", opener=opener)
        with self.assertRaises(CostError):
            run_probe(self.request, adapter, vault, guard, allow_live=True)
        self.assertEqual(calls, [])
        self.assertGreater(estimate_usd(build_prompt(self.request)), Decimal("0.001000"))

    def test_grok_cli_stdin_env_and_missing_binary(self):
        seen = {}

        def runner(argv, prompt, env, timeout):
            seen["argv"] = argv
            seen["prompt"] = prompt
            seen["env"] = env
            seen["timeout"] = timeout

            class Completed:
                returncode = 0
                stdout = json.dumps({"text": "cli says the trial passed", "cost_usd": "0.000000"})

            return Completed()

        os.environ["XAI_API_KEY"] = KEY
        adapter = GrokCliAdapter(
            model="grok-4.7",
            binary="/bin/sh",
            args=["--print", "--model", "grok-4.7"],
            passthrough_key=False,
            runner=runner,
        )
        document = run_probe(
            self.request,
            adapter,
            self.vault,
            self.guard,
            allow_live=True,
            now="2026-06-01T18:00:00Z",
        )
        self.assertEqual(document["summary"], "cli says the trial passed")
        self.assertEqual(seen["prompt"], build_prompt(self.request))
        self.assertNotIn(seen["prompt"], seen["argv"])
        self.assertNotIn("XAI_API_KEY", seen["env"])
        self.assertEqual(seen["timeout"], 60)
        self.assertGreater(self.guard.spent(), 0)
        self.assertLessEqual(self.guard.spent(), HARD_PROBE_CAP)

        def boom(*_args):
            raise AssertionError("spawned")

        missing = GrokCliAdapter(
            model="grok-4.7",
            binary="/no/such/grok-radar-bin",
            args=["--print"],
            passthrough_key=False,
            runner=boom,
        )
        from grok_radar.adapters.base import ProbeRequest

        other = ProbeRequest(
            topic=self.request.topic,
            question="Is the bridge test going to be repeated?",
            posts=self.request.posts,
        )
        with self.assertRaises(AdapterUnavailable):
            run_probe(other, missing, self.vault, self.guard, allow_live=True, now="2026-06-01T18:10:00Z")

        with self.assertRaises(ConfigError):
            GrokCliAdapter(
                model="grok-4.7",
                binary="/bin/sh",
                args=["--login"],
                passthrough_key=False,
                runner=boom,
            )

        with self.assertRaises(PolicyError):
            run_probe(other, adapter, self.vault, self.guard, allow_live=False)


class _Body:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


if __name__ == "__main__":
    unittest.main()
