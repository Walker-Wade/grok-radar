import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.errors import VaultError
from grok_radar.vault import Vault, parse_address


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent = Path(self.tmp.name)
        self.public = self.parent / "public"
        self.private = self.parent / "private"
        self.vault = Vault(self.public, self.private)

    def test_put_and_get_by_id(self):
        document = {"id": "obs_abc123", "note": "lantern"}
        self.vault.put("public", document)
        self.assertEqual(self.vault.get("public", "obs_abc123"), document)
        with self.assertRaises(VaultError):
            self.vault.get("private", "obs_abc123")

    def test_roots_must_be_separate(self):
        with self.assertRaises(VaultError):
            Vault(self.public, self.public)
        with self.assertRaises(VaultError):
            Vault(self.parent / "outer", self.parent / "outer" / "inner")

    def test_rejects_path_ids(self):
        for document_id in ("../private", "obs_ok/../../etc", "/etc/passwd", "..", "Obs_Upper"):
            with self.assertRaises(VaultError):
                self.vault.get("public", document_id)

    def test_symlink_does_not_escape(self):
        secret = self.parent / "secret.json"
        secret.write_text('{"secret":"keep-me"}\n', encoding="utf-8")
        link = self.public / "obs_aaaaaaaaaaaaaaaa.json"
        link.symlink_to(secret)
        with self.assertRaises(VaultError) as caught:
            self.vault.get("public", "obs_aaaaaaaaaaaaaaaa")
        self.assertNotIn("keep-me", str(caught.exception))
        with self.assertRaises(VaultError):
            self.vault.put("public", {"id": "obs_aaaaaaaaaaaaaaaa", "note": "nope"})
        self.assertEqual(secret.read_text(encoding="utf-8"), '{"secret":"keep-me"}\n')

    def test_address_form(self):
        self.vault.put("private", {"id": "rcpt_abc", "kind": "receipt"})
        scope, document_id = parse_address("vault://private/rcpt_abc")
        self.assertEqual((scope, document_id), ("private", "rcpt_abc"))
        self.assertEqual(self.vault.get(scope, document_id)["kind"], "receipt")
        with self.assertRaises(VaultError):
            parse_address("vault://public/../private/rcpt_abc")
        with self.assertRaises(VaultError):
            parse_address(str(self.private / "rcpt_abc.json"))

    def test_private_ledger_is_not_an_id(self):
        path = self.vault.ledger_path()
        path.write_text("{}\n", encoding="utf-8")
        with self.assertRaises(VaultError):
            self.vault.get("public", "_cost_ledger")
        self.assertTrue(path.is_file())
        self.assertEqual(json.loads(path.read_text(encoding="utf-8").strip()), {})


if __name__ == "__main__":
    unittest.main()
