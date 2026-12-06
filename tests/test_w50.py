import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.cli import main
from grok_radar.vault import Vault
from grok_radar.w50 import render_w50


class W50Tests(unittest.TestCase):
    def test_draft_has_five_linked_conclusions(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        parent = Path(tmp.name)
        vault = Vault(parent / "public", parent / "private")
        for index in range(5):
            vault.put(
                "public",
                {
                    "adapter": "xai_api",
                    "author_handle": f"writer_{index}",
                    "claims": [],
                    "cost_usd": "0.000000",
                    "created_at": "2026-12-06T00:00:00Z",
                    "id": f"obs_{index:016x}",
                    "model": "grok-4.7",
                    "post_ids": [],
                    "probe_id": "probe_0000000000aa",
                    "question": "What should a builder try this week?",
                    "review_status": "reviewed",
                    "schema_version": "radar.observation.v1",
                    "source_date": "2026-12-01",
                    "source_url": f"https://example.com/tip-{index}",
                    "summary": f"Reviewed note {index} about keeping probes cheap.",
                    "synthetic_only": False,
                    "topic": "w50-grok-bot-build-cn-tips",
                    "confidence": 0.8,
                },
            )
        text = render_w50(
            [vault.get("public", f"obs_{index:016x}") for index in range(5)]
        )
        self.assertGreaterEqual(text.count("## 结论 "), 5)
        self.assertIn("https://example.com/tip-0", text)
        self.assertIn("置信度：0.80", text)
        self.assertIn("可执行建议", text)
        out = parent / "w50.md"
        with redirect_stdout(StringIO()):
            code = main(
                [
                    "w50",
                    "--out",
                    str(out),
                    "--public-root",
                    str(vault.public_root),
                    "--private-root",
                    str(vault.private_root),
                ]
            )
        self.assertEqual(code, 0)
        self.assertGreaterEqual(out.read_text(encoding="utf-8").count("## 结论 "), 5)

    def test_fewer_than_five_is_refused(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        parent = Path(tmp.name)
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            code = main(
                [
                    "w50",
                    "--out",
                    str(parent / "w50.md"),
                    "--public-root",
                    str(parent / "public"),
                    "--private-root",
                    str(parent / "private"),
                ]
            )
        self.assertEqual(code, 3)


if __name__ == "__main__":
    unittest.main()
