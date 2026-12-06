import sys
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from grok_radar.cost import (
    HARD_CUMULATIVE_CAP,
    HARD_PROBE_CAP,
    CostGuard,
    estimate_usd,
    format_usd,
)
from grok_radar.errors import ConfigError, CostError
from grok_radar.config import load_config
from grok_radar.vault import Vault


class CostTests(unittest.TestCase):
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

    def test_token_estimate_uses_long_context_rates(self):
        self.assertEqual(estimate_usd("a" * 30), Decimal("0.006184"))
        self.assertLess(estimate_usd("a" * 30), HARD_PROBE_CAP)

    def test_exact_probe_cap_is_allowed_and_a_hair_over_is_not(self):
        self.guard.authorize(
            probe_id="probe_000000000001",
            adapter="xai_api",
            estimate=Decimal("0.250000"),
        )
        with self.assertRaises(CostError):
            self.guard.authorize(
                probe_id="probe_000000000002",
                adapter="xai_api",
                estimate=Decimal("0.250001"),
            )

    def test_cumulative_stop_at_three_dollars(self):
        for index in range(12):
            probe_id = f"probe_{index:012d}"
            self.guard.authorize(probe_id=probe_id, adapter="xai_api", estimate=Decimal("0.250000"))
            self.guard.commit(
                probe_id=probe_id,
                adapter="xai_api",
                estimate=Decimal("0.250000"),
                actual=Decimal("0.250000"),
                now="2026-06-01T15:30:00Z",
            )
        self.assertEqual(self.guard.spent(), Decimal("3.000000"))
        with self.assertRaises(CostError):
            self.guard.authorize(
                probe_id="probe_000000000013",
                adapter="xai_api",
                estimate=Decimal("0.250000"),
            )

    def test_repeat_probe_does_not_double_charge(self):
        probe_id = "probe_0000000000aa"
        self.guard.authorize(probe_id=probe_id, adapter="grok_cli", estimate=Decimal("0.010000"))
        self.guard.commit(
            probe_id=probe_id,
            adapter="grok_cli",
            estimate=Decimal("0.010000"),
            actual=Decimal("0.010000"),
            now="2026-06-01T15:30:00Z",
        )
        self.guard.authorize(probe_id=probe_id, adapter="grok_cli", estimate=Decimal("0.010000"))
        self.guard.commit(
            probe_id=probe_id,
            adapter="grok_cli",
            estimate=Decimal("0.010000"),
            actual=Decimal("0.250000"),
            now="2026-06-01T15:30:00Z",
        )
        self.assertEqual(self.guard.spent(), Decimal("0.010000"))
        self.assertEqual(len(self.guard.rows()), 1)

    def test_mock_must_be_free_and_live_must_not_be(self):
        with self.assertRaises(CostError):
            self.guard.authorize(probe_id="probe_0000000000bb", adapter="mock", estimate=Decimal("0.010000"))
        with self.assertRaises(CostError):
            self.guard.authorize(probe_id="probe_0000000000cc", adapter="xai_api", estimate=Decimal("0"))

    def test_caps_cannot_be_raised(self):
        with self.assertRaises(CostError):
            CostGuard(self.vault, probe_cap=Decimal("0.26"), cumulative_cap=Decimal("3"))
        with self.assertRaises(CostError):
            CostGuard(self.vault, probe_cap=Decimal("0.25"), cumulative_cap=Decimal("3.01"))
        with self.assertRaises(ConfigError):
            load_config({"GROK_RADAR_PROBE_CAP_USD": "1"})
        lowered = load_config(
            {"GROK_RADAR_PROBE_CAP_USD": "0.10", "GROK_RADAR_CUMULATIVE_CAP_USD": "1"}
        )
        self.assertEqual(lowered.probe_cap, Decimal("0.100000"))
        self.assertEqual(format_usd(lowered.cumulative_cap), "1.000000")


if __name__ == "__main__":
    unittest.main()
