"""Deterministic heuristic over synthetic posts. Cost is always zero."""

from __future__ import annotations

from decimal import Decimal

from grok_radar.adapters.base import AdapterResult, ProbeRequest, build_prompt, prompt_sha256
from grok_radar.cost import CostGuard
from grok_radar.errors import AlreadyRecorded
from grok_radar.schema import Claim

MODEL = "mock-heuristic-v1"


class MockAdapter:
    name = "mock"
    model = MODEL

    def call(
        self,
        request: ProbeRequest,
        *,
        guard: CostGuard,
        allow_live: bool,
        now: str,
        probe_id: str,
    ) -> AdapterResult:
        del allow_live
        if guard.has(probe_id):
            raise AlreadyRecorded(f"probe already recorded: {probe_id}")
        estimate = Decimal("0")
        guard.authorize(probe_id=probe_id, adapter=self.name, estimate=estimate)
        summary, claims = summarize(request)
        prompt = build_prompt(request)
        guard.commit(
            probe_id=probe_id,
            adapter=self.name,
            estimate=estimate,
            actual=estimate,
            now=now,
        )
        return AdapterResult(
            summary=summary,
            claims=claims,
            model=self.model,
            estimate=estimate,
            actual=estimate,
            input_tokens=0,
            output_tokens=0,
            prompt_sha256=prompt_sha256(prompt),
        )


def summarize(request: ProbeRequest) -> tuple[str, tuple[Claim, ...]]:
    ranked = sorted(request.posts, key=lambda post: (-post.public_metrics.likes, post.id))
    top = ranked[0]
    unresolved = [
        post
        for post in ranked
        if any(word in post.text.lower() for word in ("until", "want", "?"))
    ]
    summary = (
        f"{len(request.posts)} synthetic posts on {request.topic}. "
        f"Highest like count is {top.public_metrics.likes} from @{top.author_handle}: {top.text}"
    )
    if unresolved:
        names = ", ".join(f"@{post.author_handle}" for post in unresolved)
        summary += f" Unresolved in posts by {names}."
    peak = top.public_metrics.likes or 1
    claims: list[Claim] = []
    for index, post in enumerate(ranked, start=1):
        claims.append(
            Claim(
                id=f"claim_{index}",
                text=post.text,
                confidence=round(post.public_metrics.likes / peak, 2),
                supporting_post_ids=(post.id,),
            )
        )
    return summary, tuple(claims)
