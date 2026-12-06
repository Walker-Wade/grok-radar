"""One web_search + x_search probe through the xAI responses API.

Dry-run prints a conservative upper bound and does not open a socket. A missing
XAI_API_KEY refuses both the dry-run and the live call. The private JSONL cache
keeps the full summary and citation metadata. Display text is truncated later.
"""

from __future__ import annotations

import hashlib
import json
import os

from grok_radar.adapters.xai_api import SearchCall, XaiApiAdapter
from grok_radar.cost import CostGuard, format_usd, search_upper_bound
from grok_radar.errors import AdapterError, RadarError, SchemaError
from grok_radar.schema import OBS_ID_RE, STAMP_RE, reject_secrets, validate_question, validate_topic
from grok_radar.vault import Vault

CACHE_NAME = "_search_cache.jsonl"
CACHE_VERSION = "radar.search_cache.v1"
DISPLAY_SUMMARY_LIMIT = 500
CACHE_KEYS = {
    "actual_usd",
    "created_at",
    "estimate_usd",
    "probe_id",
    "question",
    "response_sha256",
    "schema_version",
    "sources",
    "summary",
    "tools",
    "topic",
    "usage",
}


def display_summary(text: str, limit: int = DISPLAY_SUMMARY_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def search_prompt(topic: str, question: str) -> str:
    topic = validate_topic(topic)
    question = validate_question(question)
    prompt = (
        "You are a read-only research probe. "
        "Use one web_search and one x_search, then stop. "
        "Cite each source with its URL, author handle, and date. "
        "Do not propose posting, payments, account creation, or any write action. "
        f"Topic: {topic}\nQuestion: {question}"
    )
    reject_secrets("search prompt", prompt)
    if len(prompt) > 12_000:
        raise SchemaError("prompt exceeds the size cap")
    return prompt


def search_probe_id(model: str, topic: str, question: str) -> str:
    material = "\n".join(["search", model, topic, question, "web_search", "x_search"])
    return "probe_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def require_api_key() -> None:
    if not os.environ.get("XAI_API_KEY", "").strip():
        raise AdapterError("XAI_API_KEY is not set")


def cache_path(vault: Vault):
    return vault.private_root / CACHE_NAME


def read_cache(vault: Vault) -> list[dict]:
    path = cache_path(vault)
    if not path.exists():
        return []
    if path.is_symlink():
        raise RadarError("search cache must be a regular file inside the private vault")
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RadarError(f"search cache line {line_number} is not JSON") from exc
        required = {
            "actual_usd",
            "created_at",
            "estimate_usd",
            "probe_id",
            "question",
            "response_sha256",
            "schema_version",
            "summary",
            "tools",
            "topic",
        }
        if not isinstance(row, dict) or not required <= set(row) <= CACHE_KEYS:
            raise RadarError(f"search cache line {line_number} does not match the cache contract")
        row.setdefault("sources", [])
        row.setdefault(
            "usage",
            {
                "cached_tokens": 0,
                "input_tokens": 0,
                "num_sources_used": 0,
                "output_tokens": 0,
                "reasoning_tokens": 0,
                "web_search_calls": 0,
                "x_posts_fetched": 0,
                "x_users_fetched": 0,
            },
        )
        rows.append(row)
    return rows


def append_cache(vault: Vault, row: dict) -> None:
    if set(row) != CACHE_KEYS:
        raise RadarError("search cache row does not match the cache contract")
    path = cache_path(vault)
    if path.is_symlink():
        raise RadarError("search cache must be a regular file inside the private vault")
    line = json.dumps(row, ensure_ascii=False, sort_keys=True)
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def candidate_id(probe_id: str, url: str) -> str:
    digest = hashlib.sha256(f"{probe_id}\n{url}".encode("utf-8")).hexdigest()[:16]
    document_id = f"obs_{digest}"
    if not OBS_ID_RE.fullmatch(document_id):
        raise SchemaError("candidate id is not addressable")
    return document_id


def write_candidates(
    vault: Vault,
    *,
    result: SearchCall,
    topic: str,
    question: str,
    model: str,
    probe_id: str,
    now: str,
) -> list[str]:
    """One unreviewed observation per citation, stored only in the private vault."""
    written: list[str] = []
    for source in result.sources:
        document_id = candidate_id(probe_id, source.url)
        label = source.author_handle or "unknown"
        when = source.date or "undated"
        summary = f"Candidate source {source.url} by @{label} on {when}."
        document = {
            "adapter": "xai_api",
            "author_handle": source.author_handle,
            "claims": [],
            "cost_usd": "0.000000",
            "created_at": now,
            "id": document_id,
            "inbox_status": "candidate",
            "model": model,
            "post_ids": [],
            "probe_id": probe_id,
            "question": question,
            "review_status": "unreviewed",
            "schema_version": "radar.observation.v1",
            "source_date": source.date,
            "source_url": source.url,
            "summary": summary,
            "synthetic_only": False,
            "topic": topic,
        }
        vault.put("private", document)
        written.append(document_id)
    return written


def run_search(
    *,
    topic: str,
    question: str,
    adapter: XaiApiAdapter,
    vault: Vault,
    guard: CostGuard,
    allow_live: bool,
    dry_run: bool,
    now: str,
) -> dict:
    if not STAMP_RE.fullmatch(now):
        raise SchemaError("created_at is not UTC Zulu")
    require_api_key()
    topic = validate_topic(topic)
    question = validate_question(question)
    prompt = search_prompt(topic, question)
    estimate = search_upper_bound(prompt)
    probe_id = search_probe_id(adapter.model, topic, question)
    if guard.has(probe_id):
        cached = next((row for row in read_cache(vault) if row["probe_id"] == probe_id), None)
        if cached is None:
            raise RadarError(f"probe was already charged but the search cache is missing: {probe_id}")
        return {
            "already_recorded": True,
            "candidate_ids": [],
            "dry_run": False,
            "estimate_usd": cached["estimate_usd"],
            "actual_usd": cached["actual_usd"],
            "probe_id": probe_id,
            "sources": cached["sources"],
            "summary": cached["summary"],
            "tools": ["web_search", "x_search"],
            "would_call": False,
        }
    guard.authorize(probe_id=probe_id, adapter="xai_api", estimate=estimate)
    if dry_run:
        return {
            "already_recorded": False,
            "candidate_ids": [],
            "dry_run": True,
            "estimate_usd": format_usd(estimate),
            "actual_usd": None,
            "probe_id": probe_id,
            "sources": [],
            "summary": "",
            "tools": ["web_search", "x_search"],
            "would_call": True,
            "reserve_note": (
                "upper bound includes output tokens, 5000 reasoning tokens, "
                "2 web searches, 16 X posts, and 2 X profiles"
            ),
        }
    result = adapter.search_call(
        prompt=prompt,
        estimate=estimate,
        guard=guard,
        allow_live=allow_live,
        now=now,
        probe_id=probe_id,
    )
    usage = {
        "cached_tokens": result.usage.cached_tokens,
        "input_tokens": result.usage.input_tokens,
        "num_sources_used": result.usage.num_sources_used,
        "output_tokens": result.usage.output_tokens,
        "reasoning_tokens": result.usage.reasoning_tokens,
        "web_search_calls": result.usage.web_search_calls,
        "x_posts_fetched": result.usage.x_posts_fetched,
        "x_users_fetched": result.usage.x_users_fetched,
    }
    sources = [
        {"author_handle": source.author_handle, "date": source.date, "url": source.url}
        for source in result.sources
    ]
    row = {
        "actual_usd": format_usd(result.actual),
        "created_at": now,
        "estimate_usd": format_usd(result.estimate),
        "probe_id": probe_id,
        "question": question,
        "response_sha256": result.response_sha256,
        "schema_version": CACHE_VERSION,
        "sources": sources,
        "summary": result.summary,
        "tools": ["web_search", "x_search"],
        "topic": topic,
        "usage": usage,
    }
    append_cache(vault, row)
    candidate_ids = write_candidates(
        vault,
        result=result,
        topic=topic,
        question=question,
        model=adapter.model,
        probe_id=probe_id,
        now=now,
    )
    payload = {
        "already_recorded": False,
        "candidate_ids": candidate_ids,
        "dry_run": False,
        "estimate_usd": row["estimate_usd"],
        "actual_usd": row["actual_usd"],
        "probe_id": probe_id,
        "sources": sources,
        "summary": result.summary,
        "tools": ["web_search", "x_search"],
        "usage": usage,
        "would_call": False,
        "over_cap": result.actual > guard.probe_cap,
    }
    if payload["over_cap"]:
        raise RadarError(
            f"recorded {payload['actual_usd']} which is above the per-probe cap "
            f"{format_usd(guard.probe_cap)}; cached probe {probe_id}"
        )
    return payload
