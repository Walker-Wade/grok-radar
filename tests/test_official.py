import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.cli import main
from grok_radar.errors import RadarError
from grok_radar.inbox import add_official, list_candidates, promote
from grok_radar.vault import Vault
from grok_radar.w50 import render_w50, reviewed_observations


def _candidate(index: int) -> dict:
    return {
        "adapter": "xai_api",
        "author_handle": "",
        "claims": [],
        "cost_usd": "0.000000",
        "created_at": "2026-12-06T00:00:00Z",
        "id": f"obs_{index:016x}",
        "inbox_status": "candidate",
        "model": "grok-4.7",
        "post_ids": [],
        "probe_id": "probe_0000000000aa",
        "question": "What did people share?",
        "review_status": "unreviewed",
        "schema_version": "radar.observation.v1",
        "source_date": "",
        "source_url": f"https://example.com/post-{index}",
        "summary": "Candidate source placeholder.",
        "synthetic_only": False,
        "topic": "w50-test",
    }


REVIEW = {
    "summary": "Verified claim text.",
    "title": "A short heading",
    "action_tip": "Do the one thing.",
    "source_date": "2026-12-05",
    "author_handle": "@someone",
    "confidence": 0.9,
    "verification": "verified",
    "verified_on": "2026-12-07",
}


class OfficialAndReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        parent = Path(tmp.name)
        self.vault = Vault(parent / "public", parent / "private")

    def test_promote_applies_review_fields(self):
        self.vault.put("private", _candidate(1))
        public = promote(self.vault, "obs_0000000000000001", dict(REVIEW))
        self.assertEqual(public["review_status"], "reviewed")
        self.assertEqual(public["source_date"], "2026-12-05")
        self.assertEqual(public["author_handle"], "someone")
        self.assertEqual(public["summary"], "Verified claim text.")
        self.assertEqual(list_candidates(self.vault), [])

    def test_promote_rejects_unknown_and_bad_fields(self):
        self.vault.put("private", _candidate(2))
        for bad in (
            {"source_url": "https://evil.example"},
            {"source_date": "yesterday"},
            {"confidence": 1.5},
            {"verification": "trust-me"},
            {"summary": "x" * 2001},
        ):
            with self.assertRaises(RadarError):
                promote(self.vault, "obs_0000000000000002", bad)
        self.assertEqual(len(list_candidates(self.vault)), 1)

    def test_official_entry_is_reviewed_and_free(self):
        doc = add_official(
            self.vault,
            url="https://grok.com/builders",
            topic="w50-grok-for-builders",
            review={k: v for k, v in REVIEW.items() if k != "author_handle"},
        )
        self.assertEqual(doc["adapter"], "manual")
        self.assertEqual(doc["cost_usd"], "0.000000")
        self.assertEqual(doc["source_kind"], "official")
        self.assertEqual(reviewed_observations(self.vault)[0]["id"], doc["id"])
        self.assertEqual(list_candidates(self.vault), [])

    def test_official_entry_needs_https_and_verified(self):
        with self.assertRaises(RadarError):
            add_official(self.vault, url="http://grok.com/builders", topic="w50", review=dict(REVIEW))
        with self.assertRaises(RadarError):
            add_official(
                self.vault,
                url="https://grok.com/builders",
                topic="w50",
                review={**REVIEW, "verification": "partial"},
            )
        with self.assertRaises(RadarError):
            add_official(self.vault, url="https://grok.com/builders", topic="w50", review={"summary": "x"})

    def test_w50_shows_date_status_tip_and_sorts_newest_first(self):
        for index in range(1, 5):
            self.vault.put("private", _candidate(index))
            promote(self.vault, f"obs_{index:016x}", {**REVIEW, "source_date": f"2026-12-0{index}"})
        add_official(
            self.vault,
            url="https://grok.com/builders",
            topic="w50-grok-for-builders",
            review={**REVIEW, "source_date": "2026-12-07", "title": "Official page"},
        )
        text = render_w50(reviewed_observations(self.vault))
        self.assertLess(text.index("Official page"), text.index("2026-12-04"))
        self.assertIn("核验状态：已核实", text)
        self.assertIn("来源日期：2026-12-03", text)
        self.assertIn("可执行建议：Do the one thing.", text)
        self.assertIn("官方页面", text)

    def test_cli_official_and_promote(self):
        self.vault.put("private", _candidate(7))
        roots = ["--public-root", str(self.vault.public_root), "--private-root", str(self.vault.private_root)]
        review = [
            "--summary", "Verified claim.", "--source-date", "2026-12-06", "--verification", "verified",
            "--verified-on", "2026-12-07", "--confidence", "0.8",
        ]
        with redirect_stdout(StringIO()) as out:
            code = main(["promote", "--id", "obs_0000000000000007", *review, *roots])
        self.assertEqual(code, 0)
        self.assertIn("promoted:", out.getvalue())
        with redirect_stdout(StringIO()) as out:
            code = main(["official", "--url", "https://grok.com/builders", "--topic", "w50-x", *review, *roots])
        self.assertEqual(code, 0)
        self.assertIn("official:", out.getvalue())


if __name__ == "__main__":
    unittest.main()
