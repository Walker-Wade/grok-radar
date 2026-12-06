import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PrivacyTests(unittest.TestCase):
    def test_history_and_worktree(self):
        completed = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "privacy_scan.py"), "--repo", str(ROOT)],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("privacy scan: clean", completed.stdout)


if __name__ == "__main__":
    unittest.main()
