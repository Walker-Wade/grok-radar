"""Environment configuration. API keys are not stored on this object."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from grok_radar.cost import HARD_CUMULATIVE_CAP, HARD_PROBE_CAP, cap_from_env
from grok_radar.errors import ConfigError, CostError

ADAPTERS = ("mock", "grok_cli", "xai_api")
DEFAULT_MODEL = "grok-4.7"
MODEL_RE = re.compile(r"^grok-4(?:[.-][A-Za-z0-9._-]{0,48})?$")
DENIED_ARG_FRAGMENTS = (
    "login",
    "billing",
    "pay",
    "tweet",
    "post",
    "signup",
    "account",
    "mcp",
    "always-approve",
    "always_approve",
    "yolo",
    "dangerously",
)
OFFLINE_DISALLOWED_TOOLS = "search_tool,use_tool"


@dataclass(frozen=True)
class Config:
    adapter: str
    allow_live: bool
    probe_cap: Decimal
    cumulative_cap: Decimal
    model: str
    public_root: Path | None
    private_root: Path | None
    cli_bin: str
    cli_args: tuple[str, ...]
    cli_offline: bool
    passthrough_key: bool


def _caps(source: dict[str, str]):
    try:
        probe_cap = cap_from_env(
            source.get("GROK_RADAR_PROBE_CAP_USD"),
            default=HARD_PROBE_CAP,
            ceiling=HARD_PROBE_CAP,
            label="GROK_RADAR_PROBE_CAP_USD",
        )
        cumulative_cap = cap_from_env(
            source.get("GROK_RADAR_CUMULATIVE_CAP_USD"),
            default=HARD_CUMULATIVE_CAP,
            ceiling=HARD_CUMULATIVE_CAP,
            label="GROK_RADAR_CUMULATIVE_CAP_USD",
        )
    except CostError as exc:
        raise ConfigError(str(exc)) from exc
    if cumulative_cap < probe_cap:
        raise ConfigError("cumulative cap must be at least the per-probe cap")
    return probe_cap, cumulative_cap


def http_timeout_seconds(env: dict[str, str] | None = None) -> int:
    source = os.environ if env is None else env
    raw = source.get("GROK_RADAR_HTTP_TIMEOUT", "90")
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError("GROK_RADAR_HTTP_TIMEOUT must be a whole number of seconds") from exc
    if not 1 <= value <= 600:
        raise ConfigError("GROK_RADAR_HTTP_TIMEOUT must be from 1 to 600 seconds")
    return value


def _flag(value: str | None) -> bool:
    return value in {"1", "true", "TRUE", "yes", "YES"}


def validate_model(name: str) -> str:
    if not isinstance(name, str) or not MODEL_RE.fullmatch(name):
        raise ConfigError("model must be a grok-4 text model")
    lowered = name.lower()
    if any(word in lowered for word in ("imagine", "voice", "image", "video", "tts")):
        raise ConfigError("only text chat models are allowed")
    return name


def default_cli_args(model: str, *, offline: bool = True) -> list[str]:
    """Headless grok invocation. `-p` is the headless switch; the prompt stays on stdin."""
    args = ["-p", "--output-format", "json", "--model", model]
    if offline:
        args.extend(["--disable-web-search", "--disallowed-tools", OFFLINE_DISALLOWED_TOOLS])
    return args


def apply_offline_flags(args: list[str]) -> list[str]:
    chosen = list(args)
    if "--disable-web-search" not in chosen:
        chosen.append("--disable-web-search")
    if "--disallowed-tools" not in chosen:
        chosen.extend(["--disallowed-tools", OFFLINE_DISALLOWED_TOOLS])
    return chosen


def validate_cli_args(args: list[str]) -> tuple[str, ...]:
    if not isinstance(args, list) or not args or not all(isinstance(item, str) and item for item in args):
        raise ConfigError("GROK_RADAR_CLI_ARGS must be a JSON list of strings")
    for item in args:
        lowered = item.lower()
        if any(fragment in lowered for fragment in DENIED_ARG_FRAGMENTS):
            raise ConfigError(f"CLI argument is not allowed: {item}")
    return tuple(args)


def load_example_config(env: dict[str, str] | None = None) -> Config:
    """Caps and vault roots only. The example command ignores live settings."""
    source = os.environ if env is None else env
    probe_cap, cumulative_cap = _caps(source)
    public = source.get("GROK_RADAR_PUBLIC_ROOT") or None
    private = source.get("GROK_RADAR_PRIVATE_ROOT") or None
    return Config(
        adapter="mock",
        allow_live=False,
        probe_cap=probe_cap,
        cumulative_cap=cumulative_cap,
        model=DEFAULT_MODEL,
        public_root=Path(public).expanduser() if public else None,
        private_root=Path(private).expanduser() if private else None,
        cli_bin="grok",
        cli_args=tuple(default_cli_args(DEFAULT_MODEL, offline=True)),
        cli_offline=True,
        passthrough_key=False,
    )


def load_config(env: dict[str, str] | None = None) -> Config:
    source = os.environ if env is None else env
    adapter = source.get("GROK_RADAR_ADAPTER", "mock")
    if adapter not in ADAPTERS:
        raise ConfigError("GROK_RADAR_ADAPTER must be mock, grok_cli, or xai_api")
    model = validate_model(source.get("GROK_RADAR_MODEL", DEFAULT_MODEL))
    probe_cap, cumulative_cap = _caps(source)
    offline = source.get("GROK_RADAR_CLI_OFFLINE", "1") not in {"0", "false", "FALSE", "no", "NO"}
    raw_args = source.get("GROK_RADAR_CLI_ARGS")
    if raw_args:
        try:
            parsed_args = json.loads(raw_args)
        except json.JSONDecodeError as exc:
            raise ConfigError("GROK_RADAR_CLI_ARGS must be a JSON list of strings") from exc
        chosen = list(parsed_args)
    else:
        chosen = default_cli_args(model, offline=False)
    if offline:
        chosen = apply_offline_flags(chosen)
    cli_args = validate_cli_args(chosen)
    public = source.get("GROK_RADAR_PUBLIC_ROOT") or None
    private = source.get("GROK_RADAR_PRIVATE_ROOT") or None
    return Config(
        adapter=adapter,
        allow_live=_flag(source.get("GROK_RADAR_ALLOW_LIVE")),
        probe_cap=probe_cap,
        cumulative_cap=cumulative_cap,
        model=model,
        public_root=Path(public).expanduser() if public else None,
        private_root=Path(private).expanduser() if private else None,
        cli_bin=source.get("GROK_RADAR_CLI_BIN", "grok"),
        cli_args=cli_args,
        cli_offline=offline,
        passthrough_key=_flag(source.get("GROK_RADAR_PASSTHROUGH_XAI_KEY")),
    )
