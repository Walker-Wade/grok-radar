import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

ROOT = Path(__file__).resolve().parents[1]
SECRET = re.compile(r"(xai-|sk-|ghp_|github_pat_)[A-Za-z0-9_\-]{16,}", re.IGNORECASE)
SKIP = {".git", "__pycache__", ".grok-radar", ".venv", "venv"}
FORBIDDEN = (
    "create_posts",
    "shell=True",
    "os.system",
    "management-api.x.ai",
    "api.x.com",
    "search_parameters",
)


class HygieneTests(unittest.TestCase):
    def test_sources_stay_small_and_secret_free(self):
        for path in ROOT.rglob("*"):
            if any(part in SKIP for part in path.parts):
                continue
            if not path.is_file():
                continue
            if path.stat().st_size > 65_536:
                self.fail(f"{path.relative_to(ROOT)} is larger than 64 KiB")
            if path.suffix in {".py", ".json", ".md", ".toml", ".js", ".sh", ".example"} or path.name == "LICENSE":
                text = path.read_text(encoding="utf-8")
                self.assertIsNone(SECRET.search(text), path.relative_to(ROOT))

    def test_runtime_has_no_write_or_billing_calls(self):
        src = ROOT / "src"
        for path in src.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for token in FORBIDDEN:
                self.assertNotIn(token, text, f"{path.name} contains {token}")
        urls = []
        for path in src.rglob("*.py"):
            urls.extend(re.findall(r"https://[^\s\"']+", path.read_text(encoding="utf-8")))
        self.assertEqual(
            set(urls),
            {
                "https://api.x.ai/v1/chat/completions",
                "https://api.x.ai/v1/responses",
            },
        )

    def test_fixtures_are_synthetic(self):
        fixture = (ROOT / "src" / "grok_radar" / "fixtures" / "northglass_lanterns.json").read_text(
            encoding="utf-8"
        )
        self.assertNotIn('"synthetic": false', fixture)
        self.assertEqual(fixture.count('"synthetic": true'), 4)


if __name__ == "__main__":
    unittest.main()
