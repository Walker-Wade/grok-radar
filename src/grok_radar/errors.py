"""Errors the CLI maps to exit codes."""


class RadarError(Exception):
    """User-facing failure. The CLI prints the message and exits 3."""


class SchemaError(RadarError):
    """A document does not match the Day 1–3 contract."""


class VaultError(RadarError):
    """A vault root or id was refused."""


class CostError(RadarError):
    """A probe would break, or has broken, a spend cap."""


class PolicyError(RadarError):
    """A live call, tool, or prompt was refused by policy."""


class ConfigError(RadarError):
    """Environment or flags are inconsistent."""


class AdapterError(RadarError):
    """The adapter failed. The CLI exits 4."""


class AdapterUnavailable(AdapterError):
    """The adapter cannot run in this environment."""


class AlreadyRecorded(RadarError):
    """This probe id is already in the cost ledger."""
