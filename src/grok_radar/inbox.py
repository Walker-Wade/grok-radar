"""Private candidate inbox and promotion into the public vault."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from grok_radar.errors import RadarError
from grok_radar.schema import reject_secrets
from grok_radar.vault import Vault

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,30}$")
TOPIC_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
VERIFICATION = ("verified", "partial", "unverified")
MAX_SUMMARY = 2000
MAX_SHORT = 300
REVIEW_FIELDS = (
    "summary",
    "title",
    "action_tip",
    "source_date",
    "author_handle",
    "confidence",
    "verification",
    "verified_on",
)


def list_candidates(vault: Vault) -> list[dict]:
    found = []
    for path in sorted(vault.private_root.glob("obs_*.json")):
        if path.is_symlink() or not path.is_file():
            continue
        document = vault.get("private", path.stem)
        if document.get("inbox_status") == "candidate" and document.get("review_status") == "unreviewed":
            found.append(document)
    return found


def promote(vault: Vault, document_id: str, review: dict | None = None) -> dict:
    """Copy one candidate to the public vault.

    ``review`` carries what a human verified against the source: the claim, its
    date, a verification status, and an action tip. Search candidates start as
    placeholders with no date and no claim, so a caller should always pass them.
    """
    document = vault.get("private", document_id)
    if document.get("inbox_status") != "candidate":
        raise RadarError(f"not a candidate: {document_id}")
    public = dict(document)
    public.update(clean_review(review or {}))
    public["inbox_status"] = "promoted"
    public["review_status"] = "reviewed"
    vault.put("public", public)
    private = dict(document)
    private["inbox_status"] = "promoted"
    vault.put("private", private)
    return public


def add_official(
    vault: Vault,
    *,
    url: str,
    topic: str,
    review: dict,
    now: datetime | None = None,
) -> dict:
    """Write one reviewed entry for a first-party page that no probe cited.

    Only https URLs are accepted. The record is marked adapter ``manual`` and
    costs nothing. It lands in the public vault as reviewed, and a copy stays
    in the private vault so ``inbox`` never lists it.
    """
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise RadarError("official source must be a plain https URL")
    if not TOPIC_RE.fullmatch(topic):
        raise RadarError("topic must be a lowercase slug")
    fields = clean_review(review)
    for required in ("summary", "source_date", "verification", "verified_on"):
        if required not in fields:
            raise RadarError(f"official entry needs {required}")
    if fields["verification"] != "verified":
        raise RadarError("official entry must be verified before it is stored")
    digest = hashlib.sha256(f"official\n{url}\n{topic}".encode("utf-8")).hexdigest()
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    document = {
        "adapter": "manual",
        "author_handle": "",
        "claims": [],
        "cost_usd": "0.000000",
        "created_at": stamp,
        "id": f"obs_{digest[:16]}",
        "inbox_status": "promoted",
        "model": "manual-review",
        "post_ids": [],
        "probe_id": f"probe_{digest[16:28]}",
        "question": "What does the first-party page say?",
        "review_status": "reviewed",
        "schema_version": "radar.observation.v1",
        "source_kind": "official",
        "source_url": url,
        "synthetic_only": False,
        "topic": topic,
    }
    document.update(fields)
    vault.put("public", document)
    vault.put("private", document)
    return document


def clean_review(review: dict) -> dict:
    """Validate human review fields; unknown keys are refused."""
    out: dict = {}
    for key, value in review.items():
        if value is None:
            continue
        if key not in REVIEW_FIELDS:
            raise RadarError(f"unknown review field: {key}")
        if key == "confidence":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= float(value) <= 1:
                raise RadarError("confidence must be a number from 0 to 1")
            out[key] = round(float(value), 2)
            continue
        if not isinstance(value, str) or not value.strip():
            raise RadarError(f"{key} must be a non-empty string")
        text = value.strip()
        limit = MAX_SUMMARY if key == "summary" else MAX_SHORT
        if len(text) > limit:
            raise RadarError(f"{key} is longer than {limit} characters")
        if key in {"source_date", "verified_on"} and not DATE_RE.fullmatch(text):
            raise RadarError(f"{key} must be YYYY-MM-DD")
        if key == "author_handle":
            text = text.lstrip("@")
            if not HANDLE_RE.fullmatch(text):
                raise RadarError("author_handle is not a valid handle")
        if key == "verification" and text not in VERIFICATION:
            raise RadarError("verification must be verified, partial, or unverified")
        reject_secrets(key, text)
        out[key] = text
    return out
