"""Subprocess adapter for a local Grok CLI.

The prompt is written to stdin and never placed on argv. `-p` is the headless
switch and does not take the prompt as its value. The child environment is a
short allowlist. XAI_API_KEY is copied only when passthrough is on, and even
then it stays off argv. Login, billing, post, MCP, and `--always-approve` are
rejected. Offline runs add `--disable-web-search` and
`--disallowed-tools search_tool,use_tool`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

from grok_radar.adapters.base import (
    AdapterResult,
    ProbeRequest,
    build_prompt,
    claims_from_model,
    prompt_sha256,
)
from grok_radar.config import apply_offline_flags, default_cli_args, validate_cli_args
from grok_radar.cost import MAX_OUTPUT_TOKENS, CostGuard, estimate_usd, price_tokens, quantize
from grok_radar.errors import AdapterError, AdapterUnavailable, AlreadyRecorded, PolicyError

TIMEOUT_SECONDS = 60
ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP")
REPORTED_RE = re.compile(r"^\d+\.\d{1,6}$")


def default_runner(argv: list[str], prompt: str, env: dict[str, str], timeout: int):
    return subprocess.run(
        argv,
        input=prompt,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
        check=False,
    )


def resolve_binary(binary: str) -> str:
    if not isinstance(binary, str) or not binary.strip() or "\n" in binary or "\r" in binary:
        raise AdapterUnavailable("grok CLI binary is not available")
    if os.path.sep in binary:
        path = Path(binary)
        if not path.is_file() or not os.access(path, os.X_OK):
            raise AdapterUnavailable("grok CLI binary is not available")
        return str(path)
    found = shutil.which(binary)
    if not found:
        raise AdapterUnavailable("grok CLI binary is not available")
    return found


def child_env(*, passthrough_key: bool) -> dict[str, str]:
    kept: dict[str, str] = {}
    for key in ENV_KEEP:
        value = os.environ.get(key)
        if value:
            kept[key] = value
    if passthrough_key:
        secret = os.environ.get("XAI_API_KEY", "").strip()
        if secret:
            kept["XAI_API_KEY"] = secret
    return kept


class GrokCliAdapter:
    name = "grok_cli"

    def __init__(
        self,
        *,
        model: str,
        binary: str,
        args: list[str] | tuple[str, ...] | None = None,
        passthrough_key: bool,
        offline: bool = True,
        runner=None,
    ) -> None:
        self.model = model
        self.binary = binary
        chosen = list(default_cli_args(model, offline=False) if args is None else args)
        if offline:
            chosen = apply_offline_flags(chosen)
        self.args = validate_cli_args(chosen)
        self.passthrough_key = passthrough_key
        self._runner = runner if runner is not None else default_runner

    def call(
        self,
        request: ProbeRequest,
        *,
        guard: CostGuard,
        allow_live: bool,
        now: str,
        probe_id: str,
    ) -> AdapterResult:
        if not allow_live:
            raise PolicyError("live adapters require --allow-live or GROK_RADAR_ALLOW_LIVE=1")
        if guard.has(probe_id):
            raise AlreadyRecorded(f"probe already recorded: {probe_id}")
        binary = resolve_binary(self.binary)
        prompt = build_prompt(request)
        estimate = estimate_usd(prompt, MAX_OUTPUT_TOKENS)
        guard.authorize(probe_id=probe_id, adapter=self.name, estimate=estimate)
        argv = [binary, *self.args]
        if any("\n" in arg or "\r" in arg or arg == prompt for arg in argv):
            raise PolicyError("the prompt must be passed on stdin, not argv")
        env = child_env(passthrough_key=self.passthrough_key)
        try:
            completed = self._runner(argv, prompt, env, TIMEOUT_SECONDS)
        except FileNotFoundError:
            raise AdapterUnavailable("grok CLI binary is not available") from None
        except Exception:
            raise AdapterError("grok CLI failed") from None
        if getattr(completed, "returncode", 1) != 0:
            raise AdapterError(f"grok CLI exited {getattr(completed, 'returncode', 1)}")
        stdout = getattr(completed, "stdout", "")
        if not isinstance(stdout, str):
            stdout = ""
        text, reported, input_tokens, output_tokens = _parse_stdout(stdout)
        actual = estimate
        if reported is not None:
            actual = max(actual, reported)
        if input_tokens is not None and output_tokens is not None:
            actual = max(actual, price_tokens(input_tokens, output_tokens))
        actual = quantize(actual)
        guard.commit(
            probe_id=probe_id,
            adapter=self.name,
            estimate=estimate,
            actual=actual,
            now=now,
        )
        allowed = {post.id for post in request.posts}
        summary, claims = claims_from_model(text, allowed)
        return AdapterResult(
            summary=summary,
            claims=claims,
            model=self.model,
            estimate=estimate,
            actual=actual,
            input_tokens=input_tokens or 0,
            output_tokens=output_tokens or 0,
            prompt_sha256=prompt_sha256(prompt),
        )


def _parse_stdout(stdout: str) -> tuple[str, Decimal | None, int | None, int | None]:
    stripped = stdout.strip()
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        return stripped or "Model response was empty.", None, None, None
    if not isinstance(data, dict):
        return stripped or "Model response was empty.", None, None, None
    text = data.get("text", stripped)
    if not isinstance(text, str) or not text.strip():
        text = "Model response was empty."
    raw_cost = data.get("cost_usd", data.get("total_cost_usd"))
    reported = _money_from_cli(raw_cost)
    incoming = data.get("input_tokens")
    outgoing = data.get("output_tokens")
    tokens_ok = (
        not isinstance(incoming, bool)
        and not isinstance(outgoing, bool)
        and isinstance(incoming, int)
        and isinstance(outgoing, int)
        and incoming >= 0
        and outgoing >= 0
    )
    if not tokens_ok:
        return text, reported, None, None
    return text, reported, incoming, outgoing


def _money_from_cli(raw: object) -> Decimal | None:
    if isinstance(raw, str) and REPORTED_RE.fullmatch(raw):
        return quantize(Decimal(raw))
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw < 0:
        return None
    text = format(raw, "f") if isinstance(raw, float) else str(raw)
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return quantize(Decimal(text))
    return None
