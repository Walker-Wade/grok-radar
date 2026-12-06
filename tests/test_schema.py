import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.errors import SchemaError
from grok_radar.probe import load_bundled_example
from grok_radar.schema import POST_KEYS, load_bundle, parse_post, post_to_dict

ROOT = Path(__file__).resolve().parents[1]


class SchemaTests(unittest.TestCase):
    def test_bundled_fixture_round_trip(self):
        request = load_bundled_example()
        self.assertEqual(request.topic, "northglass-lanterns")
        self.assertEqual(len(request.posts), 4)
        self.assertTrue(all(post.synthetic for post in request.posts))
        again = parse_post(post_to_dict(request.posts[0]))
        self.assertEqual(again, request.posts[0])

    def test_fixture_keys_match_shared_schema(self):
        schema = json.loads((ROOT / "schema" / "xpost.v1.json").read_text(encoding="utf-8"))
        self.assertEqual(set(schema["required"]), set(schema["properties"]))
        self.assertFalse(schema["additionalProperties"])
        request = load_bundled_example()
        for post in request.posts:
            self.assertEqual(set(post_to_dict(post)), set(schema["properties"]))
            self.assertEqual(set(post_to_dict(post)), POST_KEYS)

    def test_observation_schema_keys(self):
        schema = json.loads((ROOT / "schema" / "observation.v1.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], "radar.observation.v1")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["synthetic_only"]["type"], "boolean")

    def test_rejects_real_looking_posts(self):
        request = load_bundled_example()
        raw = post_to_dict(request.posts[0])
        raw["synthetic"] = False
        with self.assertRaises(SchemaError):
            parse_post(raw)
        raw = post_to_dict(request.posts[0])
        raw["id"] = "1234567890"
        with self.assertRaises(SchemaError):
            parse_post(raw)
        raw = post_to_dict(request.posts[0])
        raw["text"] = "x" * 501
        with self.assertRaises(SchemaError):
            parse_post(raw)
        raw = post_to_dict(request.posts[0])
        raw["text"] = "token xai-testkey12"
        with self.assertRaises(SchemaError):
            parse_post(raw)

    def test_rejects_bulk_bundle(self):
        request = load_bundled_example()
        posts = [post_to_dict(post) for post in request.posts]
        extra = dict(posts[0])
        while len(posts) < 9:
            extra = dict(extra)
            extra["id"] = f"syn_extra_{len(posts)}"
            posts.append(extra)
        with self.assertRaises(SchemaError):
            load_bundle(
                {
                    "topic": request.topic,
                    "question": request.question,
                    "posts": posts,
                }
            )

    def test_chinese_question_is_kept(self):
        request = load_bundled_example()
        topic, question, posts = load_bundle(
            {
                "topic": request.topic,
                "question": "灯笼试验现在怎样了？",
                "posts": [post_to_dict(post) for post in request.posts],
            }
        )
        self.assertEqual(question, "灯笼试验现在怎样了？")
        self.assertEqual(topic, "northglass-lanterns")
        self.assertEqual(len(posts), 4)


if __name__ == "__main__":
    unittest.main()
