import json
import os
import socket
import subprocess
import sys
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.cli import main

ROOT = Path(__file__).resolve().parents[1]
SUMMARY_PREFIX = "4 synthetic posts on northglass-lanterns."


def _run(argv):
    stdout, stderr = StringIO(), StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class ExampleTests(unittest.TestCase):
    def test_example_command_is_offline_even_if_live_env_is_set(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        public = Path(tmp.name) / "public"
        private = Path(tmp.name) / "private"
        previous = urllib.request.urlopen

        def bomb(*_args, **_kwargs):
            raise AssertionError("network")

        urllib.request.urlopen = bomb
        real_create = socket.create_connection

        def no_connect(*_args, **_kwargs):
            raise AssertionError("network")

        socket.create_connection = no_connect
        env = {
            "GROK_RADAR_ADAPTER": "xai_api",
            "GROK_RADAR_ALLOW_LIVE": "1",
            "XAI_API_KEY": "xai-testkey",
            "GROK_RADAR_MODEL": "grok-imagine-image",
            "GROK_RADAR_CLI_ARGS": "not-json",
        }
        saved = {key: os.environ.get(key) for key in env}
        os.environ.update(env)
        try:
            code, _stdout, _stderr = _run(
                [
                    "example",
                    "--json",
                    "--public-root",
                    str(public),
                    "--private-root",
                    str(private),
                ]
            )
        finally:
            urllib.request.urlopen = previous
            socket.create_connection = real_create
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual(code, 0)
        documents = list(public.glob("obs_*.json"))
        self.assertEqual(len(documents), 1)
        document = json.loads(documents[0].read_text(encoding="utf-8"))
        self.assertEqual(document["adapter"], "mock")
        self.assertEqual(document["cost_usd"], "0.000000")
        self.assertTrue(document["summary"].startswith(SUMMARY_PREFIX))
        self.assertNotIn("xai-testkey", documents[0].read_text(encoding="utf-8"))
        code_again, _stdout, _stderr = _run(
            ["example", "--public-root", str(public), "--private-root", str(private)]
        )
        self.assertEqual(code_again, 0)
        ledger = (private / "_cost_ledger.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(ledger), 1)
        self.assertIn('"actual_usd": "0.000000"', ledger[0])

    def test_offline_script_from_clean_environment(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        public = Path(tmp.name) / "public"
        private = Path(tmp.name) / "private"
        completed = subprocess.run(
            [
                "bash",
                "examples/offline.sh",
                "--json",
                "--public-root",
                str(public),
                "--private-root",
                str(private),
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            env={"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp")},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        document = json.loads(completed.stdout)
        self.assertEqual(document["adapter"], "mock")
        self.assertEqual(document["model"], "mock-heuristic-v1")
        self.assertTrue(document["synthetic_only"])
        self.assertEqual(document["cost_usd"], "0.000000")
        self.assertIn("ada_northglass", document["summary"])

    def test_probe_live_flag_is_required(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fixture = ROOT / "src" / "grok_radar" / "fixtures" / "northglass_lanterns.json"
        code, _stdout, stderr = _run(
            [
                "probe",
                "--fixture",
                str(fixture),
                "--adapter",
                "xai_api",
                "--public-root",
                str(Path(tmp.name) / "public"),
                "--private-root",
                str(Path(tmp.name) / "private"),
            ]
        )
        self.assertEqual(code, 3)
        self.assertIn("allow-live", stderr)

    def test_vault_and_cost_commands(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        public = str(Path(tmp.name) / "public")
        private = str(Path(tmp.name) / "private")
        code, _stdout, _stderr = _run(
            ["example", "--public-root", public, "--private-root", private]
        )
        self.assertEqual(code, 0)
        from grok_radar.vault import Vault

        vault = Vault(Path(public), Path(private))
        observation = next(vault.public_root.glob("obs_*.json"))
        address = f"vault://public/{observation.stem}"
        code, stdout, _stderr = _run(
            ["vault", "get", address, "--public-root", public, "--private-root", private]
        )
        self.assertEqual(code, 0)
        self.assertIn("northglass-lanterns", stdout)
        code, stdout, _stderr = _run(["cost", "--public-root", public, "--private-root", private])
        self.assertEqual(code, 0)
        self.assertIn("spent_usd: 0.000000", stdout)
        self.assertIn("hard_cumulative_cap_usd: 3.000000", stdout)


if __name__ == "__main__":
    unittest.main()
