import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.schema import SHARE_VERSION, read_share_file

ROOT = Path(__file__).resolve().parents[1]
SHARE = ROOT / "schema" / "share" / "example-w01.json"


class ShareTests(unittest.TestCase):
    def test_frozen_w01_share(self):
        bundle = read_share_file(SHARE)
        self.assertEqual(bundle["share_version"], SHARE_VERSION)
        self.assertEqual(bundle["week"], "W01")
        self.assertEqual(bundle["review_status"], "reviewed")
        self.assertEqual(bundle["schema_versions"]["post"], "xpost.v1")
        self.assertEqual(bundle["schema_versions"]["observation"], "radar.observation.v1")
        self.assertEqual(bundle["schema_versions"]["fact"], "radar.fact.v1")
        self.assertTrue(all(post["synthetic"] is True for post in bundle["posts"]))
        observation = bundle["observation"]
        self.assertEqual(observation["id"], "obs_dcb68a3130ed6b0c")
        self.assertEqual(observation["week"], "W01")
        self.assertEqual(observation["review_status"], "reviewed")
        post_ids = {post["id"] for post in bundle["posts"]}
        self.assertEqual(set(observation["post_ids"]), post_ids)
        for fact in bundle["facts"]:
            self.assertEqual(fact["week"], "W01")
            self.assertEqual(fact["review_status"], "reviewed")
            self.assertTrue(set(fact["supporting_post_ids"]) <= post_ids)
        raw = json.loads(SHARE.read_text(encoding="utf-8"))
        self.assertLess(SHARE.stat().st_size, 65_536)
        self.assertEqual(raw["share_version"], "example-w01")


if __name__ == "__main__":
    unittest.main()
