"""xAI chat-completions adapter.

Fixture probes use https://api.x.ai/v1/chat/completions
One live search probe uses https://api.x.ai/v1/responses
Non-text models are not requested. The API key is read from the environment
at call time, sent only as an Authorization header, and never copied into
errors, receipts, or the vault.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from decimal import Decimal

from grok_radar.adapters.base import (
    AdapterResult,
    ProbeRequest,
    build_prompt,
    claims_from_model,
    prompt_sha256,
)
from grok_radar.config import http_timeout_seconds
from grok_radar.cost import (
    MAX_OUTPUT_TOKENS,
    USD_TICKS,
    CostGuard,
    estimate_usd,
    price_metered_search,
    price_tokens,
    quantize,
)
from grok_radar.errors import AdapterError, AlreadyRecorded, PolicyError
from grok_radar.schema import reject_secrets

CHAT_URL = "https://api.x.ai/v1/chat/completions"
RESPONSES_URL = "https://api.x.ai/v1/responses"
DEFAULT_TIMEOUT_SECONDS = 90
SEARCH_TOOLS = ("web_search", "x_search")
ERROR_BODY_LIMIT = 400
STATUS_URL = re.compile(r"https?://(?:www\.)?(?:x|twitter)\.com/([^/]+)/status/\d+")


@dataclass(frozen=True)
class SearchSource:
    url: str
    author_handle: str
    date: str


@dataclass(frozen=True)
class SearchUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    web_search_calls: int = 0
    x_posts_fetched: int = 0
    x_users_fetched: int = 0
    num_sources_used: int = 0
    api_usd: Decimal | None = None


@dataclass(frozen=True)
class SearchCall:
    summary: str
    estimate: Decimal
    actual: Decimal
    response_sha256: str
    sources: tuple[SearchSource, ...] = ()
    usage: SearchUsage = field(default_factory=SearchUsage)


class XaiApiAdapter:
    name = "xai_api"

    def __init__(self, *, model: str, opener=None, timeout: int | None = None) -> None:
        self.model = model
        self._opener = opener if opener is not None else urllib.request.urlopen
        self.timeout = http_timeout_seconds() if timeout is None else timeout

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
        key = os.environ.get("XAI_API_KEY", "").strip()
        if not key:
            raise AdapterError("XAI_API_KEY is not set")
        prompt = build_prompt(request)
        estimate = estimate_usd(prompt, MAX_OUTPUT_TOKENS)
        guard.authorize(probe_id=probe_id, adapter=self.name, estimate=estimate)
        body = {
            "max_tokens": MAX_OUTPUT_TOKENS,
            "messages": [
                {"role": "system", "content": prompt.split("\n", 1)[0]},
                {"role": "user", "content": prompt},
            ],
            "model": self.model,
            "stream": False,
            "temperature": 0,
        }
        payload = json.dumps(body).encode("utf-8")
        http_request = urllib.request.Request(
            CHAT_URL,
            data=payload,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener(http_request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise _http_error(exc, key) from None
        except Exception:
            raise AdapterError("xAI request failed") from None
        parsed = None
        text = ""
        try:
            parsed = json.loads(raw.decode("utf-8"))
            text = parsed["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError, UnicodeError, AttributeError):
            text = ""
        if not isinstance(text, str) or not text.strip():
            text = "Model response was empty."
        usage = parsed.get("usage") if isinstance(parsed, dict) else None
        input_tokens, output_tokens = _usage(usage)
        actual = estimate
        if input_tokens is not None and output_tokens is not None:
            actual = max(actual, price_tokens(input_tokens, output_tokens))
        actual = quantize(actual)
        guard.commit(
            probe_id=probe_id,
            adapter=self.name,
            estimate=estimate,
            actual=actual,
            now=now,
            input_tokens=input_tokens or 0,
            output_tokens=output_tokens or 0,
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

    def search_call(
        self,
        *,
        prompt: str,
        estimate: Decimal,
        guard: CostGuard,
        allow_live: bool,
        now: str,
        probe_id: str,
    ) -> SearchCall:
        """One responses call that enables web_search and x_search together."""
        if not allow_live:
            raise PolicyError("live adapters require --allow-live or GROK_RADAR_ALLOW_LIVE=1")
        if guard.has(probe_id):
            raise AlreadyRecorded(f"probe already recorded: {probe_id}")
        key = os.environ.get("XAI_API_KEY", "").strip()
        if not key:
            raise AdapterError("XAI_API_KEY is not set")
        guard.authorize(probe_id=probe_id, adapter=self.name, estimate=estimate)
        body = {
            "input": prompt,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "model": self.model,
            "temperature": 0,
            "tools": [{"type": name} for name in SEARCH_TOOLS],
        }
        http_request = urllib.request.Request(
            RESPONSES_URL,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener(http_request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise _http_error(exc, key) from None
        except Exception:
            raise AdapterError("xAI request failed") from None
        parsed: dict = {}
        try:
            loaded = json.loads(raw.decode("utf-8"))
            if isinstance(loaded, dict):
                parsed = loaded
        except (UnicodeError, json.JSONDecodeError):
            parsed = {}
        text = _response_text(parsed).strip()
        if not text:
            text = "Model response was empty."
        usage = _search_usage(parsed.get("usage") if isinstance(parsed, dict) else None)
        actual = price_metered_search(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            reasoning_tokens=usage.reasoning_tokens,
            cached_tokens=usage.cached_tokens,
            web_search_calls=usage.web_search_calls,
            x_posts_fetched=usage.x_posts_fetched,
            x_users_fetched=usage.x_users_fetched,
            num_sources_used=usage.num_sources_used,
            api_usd=usage.api_usd,
        )
        if actual <= 0:
            actual = quantize(Decimal("0.000001"))
        guard.commit(
            probe_id=probe_id,
            adapter=self.name,
            estimate=estimate,
            actual=actual,
            now=now,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            reasoning_tokens=usage.reasoning_tokens,
            cached_tokens=usage.cached_tokens,
            web_search_calls=usage.web_search_calls,
            x_posts_fetched=usage.x_posts_fetched,
            x_users_fetched=usage.x_users_fetched,
            num_sources_used=usage.num_sources_used,
        )
        return SearchCall(
            summary=text,
            estimate=estimate,
            actual=actual,
            response_sha256=hashlib.sha256(raw if isinstance(raw, bytes) else str(raw).encode()).hexdigest(),
            sources=tuple(extract_sources(parsed)),
            usage=usage,
        )


def _response_text(payload: dict) -> str:
    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct
    chunks: list[str] = []
    output = payload.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("text"), str):
                chunks.append(item["text"])
            content = item.get("content")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and isinstance(block.get("text"), str):
                        chunks.append(block["text"])
    return " ".join(chunks)


def _http_error(exc: urllib.error.HTTPError, secret: str) -> AdapterError:
    try:
        raw = exc.read()
    except Exception:
        raw = b""
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw or "")
    text = _redact(text, secret).replace("\n", " ").replace("\r", " ").strip()
    if len(text) > ERROR_BODY_LIMIT:
        text = text[: ERROR_BODY_LIMIT - 1].rstrip() + "…"
    if text:
        return AdapterError(f"xAI request failed with HTTP {exc.code}: {text}")
    return AdapterError(f"xAI request failed with HTTP {exc.code}")


def _redact(text: str, secret: str) -> str:
    if secret:
        text = text.replace(secret, "[redacted]")
    text = re.sub(r"Bearer\s+\S+", "Bearer [redacted]", text, flags=re.IGNORECASE)
    try:
        reject_secrets("error body", text)
    except Exception:
        text = re.sub(
            r"(xai-|sk-|ghp_|github_pat_)[A-Za-z0-9_\-]{8,}",
            "[redacted]",
            text,
            flags=re.IGNORECASE,
        )
    return text


def _usage(usage: object) -> tuple[int | None, int | None]:
    if not isinstance(usage, dict):
        return None, None
    incoming = usage.get("prompt_tokens", usage.get("input_tokens"))
    outgoing = usage.get("completion_tokens", usage.get("output_tokens"))
    if isinstance(incoming, bool) or isinstance(outgoing, bool):
        return None, None
    if not isinstance(incoming, int) or not isinstance(outgoing, int):
        return None, None
    if incoming < 0 or outgoing < 0:
        return None, None
    return incoming, outgoing


def _nonneg(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _search_usage(usage: object) -> SearchUsage:
    if not isinstance(usage, dict):
        return SearchUsage()
    details_in = usage.get("input_tokens_details") if isinstance(usage.get("input_tokens_details"), dict) else {}
    details_out = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
    tools = (
        usage.get("server_side_tool_usage_details")
        if isinstance(usage.get("server_side_tool_usage_details"), dict)
        else {}
    )
    input_tokens = _nonneg(usage.get("input_tokens", usage.get("prompt_tokens")))
    output_tokens = _nonneg(usage.get("output_tokens", usage.get("completion_tokens")))
    reasoning = _nonneg(details_out.get("reasoning_tokens", usage.get("reasoning_tokens")))
    cached = _nonneg(details_in.get("cached_tokens", usage.get("cached_tokens")))
    api_usd = None
    ticks = usage.get("cost_in_usd_ticks")
    nano = usage.get("cost_in_nano_usd")
    if isinstance(ticks, int) and not isinstance(ticks, bool) and ticks >= 0:
        api_usd = quantize(Decimal(ticks) / USD_TICKS)
    elif isinstance(nano, int) and not isinstance(nano, bool) and nano >= 0:
        api_usd = quantize(Decimal(nano) / Decimal(1_000_000_000))
    return SearchUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning,
        cached_tokens=cached,
        web_search_calls=_nonneg(tools.get("web_search_calls")),
        x_posts_fetched=_nonneg(tools.get("x_posts_fetched")),
        x_users_fetched=_nonneg(tools.get("x_users_fetched")),
        num_sources_used=_nonneg(usage.get("num_sources_used")),
        api_usd=api_usd,
    )


def _handle_from_url(url: str) -> str:
    match = STATUS_URL.search(url)
    if not match:
        return ""
    handle = match.group(1)
    if handle in {"i", "intent", "share"}:
        return ""
    return handle


def _text_field(obj: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            nested = _text_field(value, ("username", "handle", "screen_name", "author_handle"))
            if nested:
                return nested
    return ""


def extract_sources(payload: object) -> list[SearchSource]:
    """Pull citation URLs, handles, and dates. Post bodies are not kept."""
    found: list[SearchSource] = []
    seen: set[str] = set()

    def add(url: object, handle: str = "", date: str = "") -> None:
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return
        if url in seen:
            return
        seen.add(url)
        cleaned = handle.lstrip("@").strip() or _handle_from_url(url)
        found.append(SearchSource(url=url, author_handle=cleaned, date=date.strip()))

    def walk(node: object) -> None:
        if isinstance(node, dict):
            url = node.get("url") or node.get("uri") or node.get("link")
            if isinstance(url, str):
                add(
                    url,
                    _text_field(node, ("author_handle", "username", "author", "screen_name")),
                    _text_field(node, ("date", "created_at", "published_at", "posted_at")),
                )
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, str):
                    add(item)
                else:
                    walk(item)

    if isinstance(payload, dict):
        walk(payload.get("citations"))
        walk(payload.get("output"))
    return found
