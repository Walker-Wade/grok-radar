"""Shared probe request and the prompt both live adapters send."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal

from grok_radar.cost import MAX_OUTPUT_TOKENS
from grok_radar.errors import PolicyError, SchemaError
from grok_radar.schema import Claim, Post, reject_secrets

PROMPT_CHAR_CAP = 12_000
PREAMBLE = (
    "You are a read-only research probe. "
    "Do not propose posting, payments, account creation, or any write action. "
    "Use only the synthetic posts below. "
    "Return a JSON object with keys summary (string) and claims "
    "(array of objects with text, confidence, supporting_post_ids)."
)


@dataclass(frozen=True)
class ProbeRequest:
    topic: str
    question: str
    posts: tuple[Post, ...]


@dataclass(frozen=True)
class AdapterResult:
    summary: str
    claims: tuple[Claim, ...]
    model: str
    estimate: Decimal
    actual: Decimal
    input_tokens: int
    output_tokens: int
    prompt_sha256: str


def build_prompt(request: ProbeRequest) -> str:
    lines = [
        PREAMBLE,
        f"Topic: {request.topic}",
        f"Question: {request.question}",
        "Posts:",
    ]
    for post in sorted(request.posts, key=lambda item: item.id):
        lines.append(
            f"- id={post.id} handle={post.author_handle} "
            f"likes={post.public_metrics.likes} text={post.text}"
        )
    prompt = "\n".join(lines)
    if len(prompt) > PROMPT_CHAR_CAP:
        raise PolicyError("prompt exceeds the Day 1-3 size cap")
    reject_secrets("prompt", prompt)
    return prompt


def prompt_sha256(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    match = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", stripped, flags=re.DOTALL)
    if match:
        return match.group(1).strip()
    return stripped


def claims_from_model(text: str, allowed_ids: set[str]) -> tuple[str, tuple[Claim, ...]]:
    """Turn model text into one summary line and at most eight claims."""
    cleaned = _strip_fence(text)
    summary = cleaned.replace("\n", " ").strip()
    raw_claims: list[object] = []
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        model_summary = parsed.get("summary", summary)
        if isinstance(model_summary, str) and model_summary.strip():
            summary = model_summary.replace("\n", " ").strip()
        candidate = parsed.get("claims", [])
        if isinstance(candidate, list):
            raw_claims = candidate
    if not summary:
        summary = "Model response was empty."
    if len(summary) > 2000:
        summary = summary[:1999].rstrip() + "…"
    try:
        reject_secrets("summary", summary)
    except SchemaError:
        summary = "Model response was withheld because it looked like a secret."
    claims: list[Claim] = []
    for item in raw_claims:
        if len(claims) >= 8 or not isinstance(item, dict):
            continue
        claim_text = item.get("text")
        confidence = item.get("confidence")
        support = item.get("supporting_post_ids")
        if not isinstance(claim_text, str):
            continue
        claim_text = claim_text.replace("\n", " ").strip()
        if not claim_text or len(claim_text) > 500:
            continue
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            continue
        confidence_value = float(confidence)
        if confidence_value < 0 or confidence_value > 1:
            continue
        if not isinstance(support, list):
            continue
        kept = tuple(
            post_id
            for post_id in support
            if isinstance(post_id, str) and post_id in allowed_ids
        )
        if not kept:
            continue
        try:
            reject_secrets("claim text", claim_text)
            reject_secrets("summary", summary)
        except SchemaError:
            continue
        claims.append(
            Claim(
                id=f"claim_{len(claims) + 1}",
                text=claim_text,
                confidence=round(confidence_value, 2),
                supporting_post_ids=kept,
            )
        )
    return summary, tuple(claims)
