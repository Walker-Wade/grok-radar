"""Spend caps for live probes.

Live text is priced at the published grok-4.7 long-context rates
($4 / 1M input, $12 / 1M output). Short prompts are therefore overestimated.
The $0.25 per-probe cap and the $3 cumulative cap are ceilings: configuration
may lower them and may not raise them.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation

from grok_radar.errors import CostError
from grok_radar.schema import LEDGER_VERSION, MONEY_RE, PROBE_ID_RE, STAMP_RE
from grok_radar.vault import Vault

SIX = Decimal("0.000001")
HARD_PROBE_CAP = Decimal("0.25")
HARD_CUMULATIVE_CAP = Decimal("3")
INPUT_USD_PER_MILLION = Decimal("4")
OUTPUT_USD_PER_MILLION = Decimal("12")
MAX_OUTPUT_TOKENS = 512
MILLION = Decimal(1_000_000)
# Published server-side tool fees. Token rates above stay the long-context ceiling.
WEB_SEARCH_CALL_USD = Decimal("0.005")
X_POST_USD = Decimal("0.005")
X_USER_USD = Decimal("0.010")
SHORT_INPUT_USD_PER_MILLION = Decimal("2")
SHORT_CACHED_USD_PER_MILLION = Decimal("0.50")
SHORT_OUTPUT_USD_PER_MILLION = Decimal("6")
# One probe's conservative ceiling: two web calls, 16 posts, 2 profiles, 5000 reasoning tokens.
BOUND_WEB_CALLS = 2
BOUND_X_POSTS = 16
BOUND_X_USERS = 2
BOUND_REASONING_TOKENS = 5000
USD_TICKS = Decimal(10_000_000_000)

LIVE_ADAPTERS = {"grok_cli", "xai_api"}
LEDGER_KEYS = {
    "actual_usd",
    "adapter",
    "at",
    "cached_tokens",
    "estimate_usd",
    "input_tokens",
    "num_sources_used",
    "output_tokens",
    "probe_id",
    "reasoning_tokens",
    "schema_version",
    "web_search_calls",
    "x_posts_fetched",
    "x_users_fetched",
}


def quantize(value: Decimal) -> Decimal:
    try:
        return value.quantize(SIX)
    except InvalidOperation as exc:
        raise CostError("cost is not a decimal amount") from exc


def format_usd(value: Decimal) -> str:
    return str(quantize(value))


def parse_usd(value: str) -> Decimal:
    if not isinstance(value, str) or not MONEY_RE.fullmatch(value):
        raise CostError("cost must be a 6-decimal USD string")
    return quantize(Decimal(value))


def cap_from_env(raw: str | None, *, default: Decimal, ceiling: Decimal, label: str) -> Decimal:
    if raw is None or raw == "":
        return default
    try:
        parsed = quantize(Decimal(raw))
    except InvalidOperation as exc:
        raise CostError(f"{label} is not a USD amount") from exc
    if parsed <= 0 or parsed > ceiling:
        raise CostError(f"{label} must be greater than 0 and at most {format_usd(ceiling)}")
    return parsed


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 2) // 3)


def price_tokens(input_tokens: int, output_tokens: int) -> Decimal:
    if (
        isinstance(input_tokens, bool)
        or isinstance(output_tokens, bool)
        or not isinstance(input_tokens, int)
        or not isinstance(output_tokens, int)
        or input_tokens < 0
        or output_tokens < 0
    ):
        raise CostError("token counts must be non-negative integers")
    raw = (
        Decimal(input_tokens) * INPUT_USD_PER_MILLION + Decimal(output_tokens) * OUTPUT_USD_PER_MILLION
    ) / MILLION
    return quantize(raw)


def _count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise CostError("token counts must be non-negative integers")
    return value


def search_upper_bound(prompt: str) -> Decimal:
    """Worst case we will authorize for one web_search plus one x_search.

    The bound prices the prompt, the output cap, a reasoning reserve, and the
    search-source fees for a bounded fetch. It is the number the $0.25 check uses.
    """
    tokens = price_tokens(estimate_tokens(prompt), MAX_OUTPUT_TOKENS)
    reasoning = Decimal(BOUND_REASONING_TOKENS) * OUTPUT_USD_PER_MILLION / MILLION
    tools = (
        WEB_SEARCH_CALL_USD * BOUND_WEB_CALLS
        + X_POST_USD * BOUND_X_POSTS
        + X_USER_USD * BOUND_X_USERS
    )
    return quantize(tokens + reasoning + tools)


def price_metered_search(
    *,
    input_tokens: int,
    output_tokens: int,
    reasoning_tokens: int,
    cached_tokens: int,
    web_search_calls: int,
    x_posts_fetched: int,
    x_users_fetched: int,
    num_sources_used: int,
    api_usd: Decimal | None = None,
) -> Decimal:
    """Bill from the API cost when it is present, otherwise from published rates.

    output_tokens on this API already include reasoning tokens. If the reasoning
    count is larger, the larger figure is billed so the ledger does not drop it.
    """
    if api_usd is not None:
        return quantize(api_usd)
    for value in (
        input_tokens,
        output_tokens,
        reasoning_tokens,
        cached_tokens,
        web_search_calls,
        x_posts_fetched,
        x_users_fetched,
        num_sources_used,
    ):
        _count(value)
    cached = min(cached_tokens, input_tokens)
    uncached = input_tokens - cached
    billed_output = max(output_tokens, reasoning_tokens)
    token_cost = (
        Decimal(uncached) * SHORT_INPUT_USD_PER_MILLION
        + Decimal(cached) * SHORT_CACHED_USD_PER_MILLION
        + Decimal(billed_output) * SHORT_OUTPUT_USD_PER_MILLION
    ) / MILLION
    posts = Decimal(x_posts_fetched)
    if x_posts_fetched == 0 and x_users_fetched == 0 and num_sources_used:
        posts = Decimal(num_sources_used)
    tool_cost = (
        WEB_SEARCH_CALL_USD * Decimal(web_search_calls)
        + X_POST_USD * posts
        + X_USER_USD * Decimal(x_users_fetched)
    )
    return quantize(token_cost + tool_cost)


def estimate_usd(prompt: str, max_output_tokens: int = MAX_OUTPUT_TOKENS) -> Decimal:
    if not isinstance(max_output_tokens, int) or isinstance(max_output_tokens, bool) or max_output_tokens < 1:
        raise CostError("max output tokens must be positive")
    return price_tokens(estimate_tokens(prompt), max_output_tokens)


class CostGuard:
    def __init__(self, vault: Vault, *, probe_cap: Decimal, cumulative_cap: Decimal) -> None:
        self.vault = vault
        self.probe_cap = quantize(probe_cap)
        self.cumulative_cap = quantize(cumulative_cap)
        if self.probe_cap <= 0 or self.probe_cap > HARD_PROBE_CAP:
            raise CostError("per-probe cap must be greater than 0 and at most 0.250000")
        if self.cumulative_cap <= 0 or self.cumulative_cap > HARD_CUMULATIVE_CAP:
            raise CostError("cumulative cap must be greater than 0 and at most 3.000000")
        if self.cumulative_cap < self.probe_cap:
            raise CostError("cumulative cap must be at least the per-probe cap")

    def rows(self) -> list[dict]:
        path = self.vault.ledger_path()
        if not path.exists():
            return []
        if path.is_symlink():
            raise CostError("cost ledger must be a regular file inside the private vault")
        found: list[dict] = []
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise CostError(f"cost ledger line {line_number} is not JSON") from exc
            if not isinstance(row, dict) or not {
                "actual_usd",
                "adapter",
                "at",
                "estimate_usd",
                "probe_id",
                "schema_version",
            } <= set(row) <= LEDGER_KEYS:
                raise CostError(f"cost ledger line {line_number} does not match the ledger contract")
            for key in (
                "cached_tokens",
                "input_tokens",
                "num_sources_used",
                "output_tokens",
                "reasoning_tokens",
                "web_search_calls",
                "x_posts_fetched",
                "x_users_fetched",
            ):
                row.setdefault(key, 0)
            if row["schema_version"] != LEDGER_VERSION or not PROBE_ID_RE.fullmatch(row["probe_id"]):
                raise CostError(f"cost ledger line {line_number} does not match the ledger contract")
            if row["adapter"] not in {"mock", "grok_cli", "xai_api"}:
                raise CostError(f"cost ledger line {line_number} has an unknown adapter")
            if not STAMP_RE.fullmatch(row["at"]):
                raise CostError(f"cost ledger line {line_number} has a bad timestamp")
            parse_usd(row["estimate_usd"])
            parse_usd(row["actual_usd"])
            for key in (
                "cached_tokens",
                "input_tokens",
                "num_sources_used",
                "output_tokens",
                "reasoning_tokens",
                "web_search_calls",
                "x_posts_fetched",
                "x_users_fetched",
            ):
                _count(row[key])
            found.append(row)
        return found

    def has(self, probe_id: str) -> bool:
        return any(row["probe_id"] == probe_id for row in self.rows())

    def spent(self) -> Decimal:
        total = Decimal("0")
        for row in self.rows():
            total += parse_usd(row["actual_usd"])
        return quantize(total)

    def remaining(self) -> Decimal:
        left = self.cumulative_cap - self.spent()
        if left < 0:
            return Decimal("0.000000")
        return quantize(left)

    def authorize(self, *, probe_id: str, adapter: str, estimate: Decimal) -> None:
        if not PROBE_ID_RE.fullmatch(probe_id):
            raise CostError("probe id is not addressable")
        if self.has(probe_id):
            return
        estimate = quantize(estimate)
        if adapter == "mock":
            if estimate != 0:
                raise CostError("mock probes must cost 0")
            return
        if adapter not in LIVE_ADAPTERS:
            raise CostError("unknown adapter")
        if estimate <= 0:
            raise CostError("live probes require a positive estimate")
        if estimate > self.probe_cap:
            raise CostError(
                f"estimate {format_usd(estimate)} exceeds the per-probe cap {format_usd(self.probe_cap)}"
            )
        projected = quantize(self.spent() + estimate)
        if projected > self.cumulative_cap:
            raise CostError(
                f"estimate {format_usd(estimate)} would pass the cumulative cap "
                f"{format_usd(self.cumulative_cap)} (spent {format_usd(self.spent())})"
            )

    def commit(
        self,
        *,
        probe_id: str,
        adapter: str,
        estimate: Decimal,
        actual: Decimal,
        now: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        reasoning_tokens: int = 0,
        cached_tokens: int = 0,
        web_search_calls: int = 0,
        x_posts_fetched: int = 0,
        x_users_fetched: int = 0,
        num_sources_used: int = 0,
    ) -> None:
        if self.has(probe_id):
            return
        if not STAMP_RE.fullmatch(now):
            raise CostError("ledger timestamp must be UTC Zulu")
        estimate = quantize(estimate)
        actual = quantize(actual)
        if adapter == "mock":
            if estimate != 0 or actual != 0:
                raise CostError("mock probes must cost 0")
        elif adapter in LIVE_ADAPTERS:
            if actual <= 0:
                raise CostError("live probes must record a positive cost")
        else:
            raise CostError("unknown adapter")
        counts = {
            "cached_tokens": _count(cached_tokens),
            "input_tokens": _count(input_tokens),
            "num_sources_used": _count(num_sources_used),
            "output_tokens": _count(output_tokens),
            "reasoning_tokens": _count(reasoning_tokens),
            "web_search_calls": _count(web_search_calls),
            "x_posts_fetched": _count(x_posts_fetched),
            "x_users_fetched": _count(x_users_fetched),
        }
        row = {
            "actual_usd": format_usd(actual),
            "adapter": adapter,
            "at": now,
            "estimate_usd": format_usd(estimate),
            "probe_id": probe_id,
            "schema_version": LEDGER_VERSION,
            **counts,
        }
        path = self.vault.ledger_path()
        if path.is_symlink():
            raise CostError("cost ledger must be a regular file inside the private vault")
        line = json.dumps(row, ensure_ascii=False, sort_keys=True)
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
