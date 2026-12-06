"""Run one probe and store the public observation plus the private receipt."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from importlib.resources import files

from grok_radar.adapters.base import ProbeRequest
from grok_radar.cost import CostGuard, format_usd
from grok_radar.errors import CostError, PolicyError, RadarError, SchemaError
from grok_radar.schema import (
    load_bundle,
    observation_document,
    parse_post,
    post_to_dict,
    receipt_document,
    validate_question,
    validate_topic,
)
from grok_radar.vault import Vault


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def address_ids(
    adapter: str,
    model: str,
    topic: str,
    question: str,
    post_ids: list[str],
) -> tuple[str, str, str]:
    material = "\n".join([adapter, model, topic, question, *sorted(post_ids)])
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"probe_{digest[:12]}", f"obs_{digest[:16]}", f"rcpt_{digest[16:32]}"


def load_bundled_example() -> ProbeRequest:
    raw = files("grok_radar").joinpath("fixtures/northglass_lanterns.json").read_text(encoding="utf-8")
    topic, question, posts = load_bundle(json.loads(raw))
    return ProbeRequest(topic=topic, question=question, posts=posts)


def ensure_request(request: ProbeRequest) -> ProbeRequest:
    topic = validate_topic(request.topic)
    question = validate_question(request.question)
    if not 1 <= len(request.posts) <= 8:
        raise SchemaError("a probe accepts 1 to 8 posts")
    posts = tuple(parse_post(post_to_dict(post)) for post in request.posts)
    ids = [post.id for post in posts]
    if len(set(ids)) != len(ids):
        raise SchemaError("post ids must be unique")
    for post in posts:
        if post.topic != topic:
            raise SchemaError("every post topic must match the probe topic")
    return ProbeRequest(topic=topic, question=question, posts=posts)


def run_probe(
    request: ProbeRequest,
    adapter,
    vault: Vault,
    guard: CostGuard,
    *,
    allow_live: bool,
    now: str | None = None,
) -> dict:
    request = ensure_request(request)
    if now is None:
        now = max(post.created_at for post in request.posts) if adapter.name == "mock" else utc_now()
    post_ids = [post.id for post in request.posts]
    probe_id, observation_id, receipt_id = address_ids(
        adapter.name,
        adapter.model,
        request.topic,
        request.question,
        post_ids,
    )
    if guard.has(probe_id):
        existing = vault.maybe_get("public", observation_id)
        if existing is not None:
            return existing
        raise RadarError(
            f"probe was already charged but the public observation is missing: {probe_id}"
        )
    if adapter.name != "mock" and not allow_live:
        raise PolicyError("live adapters require --allow-live or GROK_RADAR_ALLOW_LIVE=1")
    result = adapter.call(
        request,
        guard=guard,
        allow_live=allow_live,
        now=now,
        probe_id=probe_id,
    )
    document = observation_document(
        observation_id=observation_id,
        probe_id=probe_id,
        topic=request.topic,
        question=request.question,
        adapter=adapter.name,
        model=result.model,
        created_at=now,
        summary=result.summary,
        claims=result.claims,
        post_ids=tuple(sorted(post_ids)),
        cost_usd=format_usd(result.actual),
    )
    receipt = receipt_document(
        receipt_id=receipt_id,
        probe_id=probe_id,
        adapter=adapter.name,
        model=result.model,
        estimate_usd=format_usd(result.estimate),
        actual_usd=format_usd(result.actual),
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        at=now,
        prompt_sha256=result.prompt_sha256,
    )
    vault.put("public", document)
    vault.put("private", receipt)
    if result.actual > guard.probe_cap:
        raise CostError(
            f"recorded {format_usd(result.actual)} which is above the per-probe cap "
            f"{format_usd(guard.probe_cap)}; stored vault://public/{observation_id}"
        )
    return document
