"""xpost.v1 and radar.observation.v1, validated without a JSON Schema library.

The files in schema/ are the contract x-post-simulator can target. This module
is the checker the probes actually run.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from grok_radar.errors import SchemaError

XPOST_VERSION = "xpost.v1"
OBSERVATION_VERSION = "radar.observation.v1"
RECEIPT_VERSION = "radar.receipt.v1"
LEDGER_VERSION = "radar.ledger.v1"

TOPIC_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
POST_ID_RE = re.compile(r"^syn_[a-z0-9_]{1,64}$")
AUTHOR_ID_RE = re.compile(r"^syn_[a-z0-9_]{1,40}$")
HANDLE_RE = re.compile(r"^[a-z0-9_]{1,30}$")
CONV_RE = re.compile(r"^syn_[a-z0-9_]{1,40}$")
STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
LANG_RE = re.compile(r"^[a-z]{2}$")
OBS_ID_RE = re.compile(r"^obs_[a-f0-9]{16}$")
PROBE_ID_RE = re.compile(r"^probe_[a-f0-9]{12}$")
RCPT_ID_RE = re.compile(r"^rcpt_[a-f0-9]{16}$")
CLAIM_ID_RE = re.compile(r"^claim_[1-8]$")
MONEY_RE = re.compile(r"^\d+\.\d{6}$")
SHA_RE = re.compile(r"^[a-f0-9]{64}$")
SECRET_RE = re.compile(
    r"(xai-|sk-|ghp_|github_pat_|Bearer\s+)[A-Za-z0-9_\-]{8,}",
    re.IGNORECASE,
)

POST_KEYS = {
    "author_handle",
    "author_id",
    "conversation_id",
    "created_at",
    "id",
    "in_reply_to_id",
    "lang",
    "public_metrics",
    "schema_version",
    "synthetic",
    "text",
    "topic",
}
METRIC_KEYS = {"bookmarks", "likes", "quotes", "replies", "reposts"}
BUNDLE_KEYS = {"posts", "question", "topic"}
CLAIM_KEYS = {"confidence", "id", "supporting_post_ids", "text"}
WEEK_RE = re.compile(r"^W(?:0[1-9]|[1-4][0-9]|5[0-3])$")
FACT_ID_RE = re.compile(r"^fact_[a-z0-9_]{1,64}$")
FACT_VERSION = "radar.fact.v1"
SHARE_VERSION = "example-w01"
OPTIONAL_OBSERVATION_KEYS = {"review_status", "week"}
FACT_KEYS = {
    "confidence",
    "id",
    "observation_id",
    "review_status",
    "schema_version",
    "supporting_post_ids",
    "text",
    "week",
}
SHARE_KEYS = {
    "facts",
    "observation",
    "posts",
    "review_status",
    "schema_versions",
    "share_version",
    "week",
}

OBSERVATION_KEYS = {
    "adapter",
    "claims",
    "cost_usd",
    "created_at",
    "id",
    "model",
    "post_ids",
    "probe_id",
    "question",
    "schema_version",
    "summary",
    "synthetic_only",
    "topic",
}
MAX_POSTS = 8
MAX_TEXT = 500
MAX_QUESTION = 500
MAX_SUMMARY = 2000
MAX_FIXTURE_BYTES = 65_536


@dataclass(frozen=True)
class PublicMetrics:
    likes: int
    reposts: int
    replies: int
    quotes: int
    bookmarks: int


@dataclass(frozen=True)
class Post:
    id: str
    author_id: str
    author_handle: str
    text: str
    created_at: str
    lang: str
    conversation_id: str
    in_reply_to_id: str | None
    synthetic: bool
    topic: str
    public_metrics: PublicMetrics


@dataclass(frozen=True)
class Claim:
    id: str
    text: str
    confidence: float
    supporting_post_ids: tuple[str, ...]


def reject_secrets(label: str, text: str) -> None:
    if SECRET_RE.search(text):
        raise SchemaError(f"{label} looks like a secret and was refused")


def validate_topic(topic: str) -> str:
    if not isinstance(topic, str) or not TOPIC_RE.fullmatch(topic) or len(topic) > 60:
        raise SchemaError("topic must be a lowercase slug of at most 60 characters")
    return topic


def validate_question(question: str) -> str:
    if not isinstance(question, str):
        raise SchemaError("question must be a string")
    question = question.strip()
    if not question or len(question) > MAX_QUESTION:
        raise SchemaError("question must be 1 to 500 characters")
    if "\n" in question or "\r" in question:
        raise SchemaError("question must be a single line")
    reject_secrets("question", question)
    return question


def _line(label: str, value: object, pattern: re.Pattern[str], *, max_len: int) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value) or len(value) > max_len:
        raise SchemaError(f"{label} does not match the Day 1-3 contract")
    if "\n" in value or "\r" in value:
        raise SchemaError(f"{label} must be a single line")
    reject_secrets(label, value)
    return value


def _metrics(raw: object) -> PublicMetrics:
    if not isinstance(raw, dict) or set(raw) != METRIC_KEYS:
        raise SchemaError("public_metrics must contain likes, reposts, replies, quotes, bookmarks")
    values: dict[str, int] = {}
    for key in METRIC_KEYS:
        number = raw[key]
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise SchemaError(f"public_metrics.{key} must be a non-negative integer")
        values[key] = number
    return PublicMetrics(
        likes=values["likes"],
        reposts=values["reposts"],
        replies=values["replies"],
        quotes=values["quotes"],
        bookmarks=values["bookmarks"],
    )


def parse_post(raw: object) -> Post:
    if not isinstance(raw, dict) or set(raw) != POST_KEYS:
        raise SchemaError("post keys do not match xpost.v1")
    if raw["schema_version"] != XPOST_VERSION:
        raise SchemaError("post schema_version must be xpost.v1")
    if raw["synthetic"] is not True:
        raise SchemaError("Day 1-3 accepts only synthetic posts")
    text = raw["text"]
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise SchemaError("post text must be 1 to 500 characters")
    if "\n" in text or "\r" in text:
        raise SchemaError("post text must be a single line")
    reject_secrets("post text", text)
    reply = raw["in_reply_to_id"]
    if reply is not None and (not isinstance(reply, str) or not POST_ID_RE.fullmatch(reply)):
        raise SchemaError("in_reply_to_id must be null or a syn_ id")
    return Post(
        id=_line("id", raw["id"], POST_ID_RE, max_len=68),
        author_id=_line("author_id", raw["author_id"], AUTHOR_ID_RE, max_len=44),
        author_handle=_line("author_handle", raw["author_handle"], HANDLE_RE, max_len=30),
        text=text,
        created_at=_line("created_at", raw["created_at"], STAMP_RE, max_len=20),
        lang=_line("lang", raw["lang"], LANG_RE, max_len=2),
        conversation_id=_line("conversation_id", raw["conversation_id"], CONV_RE, max_len=44),
        in_reply_to_id=reply,
        synthetic=True,
        topic=validate_topic(raw["topic"]),
        public_metrics=_metrics(raw["public_metrics"]),
    )


def post_to_dict(post: Post) -> dict:
    return {
        "author_handle": post.author_handle,
        "author_id": post.author_id,
        "conversation_id": post.conversation_id,
        "created_at": post.created_at,
        "id": post.id,
        "in_reply_to_id": post.in_reply_to_id,
        "lang": post.lang,
        "public_metrics": {
            "bookmarks": post.public_metrics.bookmarks,
            "likes": post.public_metrics.likes,
            "quotes": post.public_metrics.quotes,
            "replies": post.public_metrics.replies,
            "reposts": post.public_metrics.reposts,
        },
        "schema_version": XPOST_VERSION,
        "synthetic": True,
        "text": post.text,
        "topic": post.topic,
    }


def load_bundle(data: object) -> tuple[str, str, tuple[Post, ...]]:
    if not isinstance(data, dict) or set(data) != BUNDLE_KEYS:
        raise SchemaError("fixture bundle must contain topic, question, and posts")
    topic = validate_topic(data["topic"])
    question = validate_question(data["question"])
    raw_posts = data["posts"]
    if not isinstance(raw_posts, list) or not 1 <= len(raw_posts) <= MAX_POSTS:
        raise SchemaError("a probe accepts 1 to 8 posts")
    posts = tuple(parse_post(item) for item in raw_posts)
    ids = [post.id for post in posts]
    if len(set(ids)) != len(ids):
        raise SchemaError("post ids must be unique")
    for post in posts:
        if post.topic != topic:
            raise SchemaError("every post topic must match the bundle topic")
        if post.in_reply_to_id == post.id:
            raise SchemaError("a post cannot reply to itself")
    return topic, question, posts


def read_bundle_file(path: Path) -> tuple[str, str, tuple[Post, ...]]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise SchemaError(f"fixture file is not readable: {path.name}") from exc
    if size > MAX_FIXTURE_BYTES:
        raise SchemaError("fixture file is too large")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SchemaError("fixture file is not UTF-8 JSON") from exc
    return load_bundle(data)


def observation_document(
    *,
    observation_id: str,
    probe_id: str,
    topic: str,
    question: str,
    adapter: str,
    model: str,
    created_at: str,
    summary: str,
    claims: tuple[Claim, ...],
    post_ids: tuple[str, ...],
    cost_usd: str,
) -> dict:
    if not OBS_ID_RE.fullmatch(observation_id):
        raise SchemaError("observation id is not addressable")
    if not PROBE_ID_RE.fullmatch(probe_id):
        raise SchemaError("probe id is not addressable")
    if adapter not in {"mock", "grok_cli", "xai_api"}:
        raise SchemaError("unknown adapter")
    if not isinstance(model, str) or not model.strip() or len(model) > 80:
        raise SchemaError("model name is missing")
    if not STAMP_RE.fullmatch(created_at):
        raise SchemaError("created_at is not UTC Zulu")
    summary = summary.strip()
    if not summary or len(summary) > MAX_SUMMARY:
        raise SchemaError("summary must be 1 to 2000 characters")
    if "\n" in summary or "\r" in summary:
        raise SchemaError("summary must be a single line")
    reject_secrets("summary", summary)
    if not MONEY_RE.fullmatch(cost_usd):
        raise SchemaError("cost_usd must be a 6-decimal USD string")
    if len(claims) > 8:
        raise SchemaError("a probe stores at most 8 claims")
    allowed = set(post_ids)
    if not post_ids or len(post_ids) > MAX_POSTS or list(post_ids) != sorted(post_ids):
        raise SchemaError("post_ids must be a sorted list of 1 to 8 ids")
    seen: set[str] = set()
    claim_rows = []
    for claim in claims:
        if not CLAIM_ID_RE.fullmatch(claim.id) or claim.id in seen:
            raise SchemaError("claim ids must be claim_1 through claim_8 and unique")
        seen.add(claim.id)
        if not isinstance(claim.text, str) or not claim.text.strip() or len(claim.text) > MAX_TEXT:
            raise SchemaError("claim text must be 1 to 500 characters")
        if "\n" in claim.text or "\r" in claim.text:
            raise SchemaError("claim text must be a single line")
        reject_secrets("claim text", claim.text)
        if isinstance(claim.confidence, bool) or not isinstance(claim.confidence, (int, float)):
            raise SchemaError("claim confidence must be a number from 0 to 1")
        confidence = float(claim.confidence)
        if confidence < 0 or confidence > 1:
            raise SchemaError("claim confidence must be a number from 0 to 1")
        support = tuple(claim.supporting_post_ids)
        if not support or any(item not in allowed or not POST_ID_RE.fullmatch(item) for item in support):
            raise SchemaError("claim support must cite posts from this probe")
        claim_rows.append(
            {
                "confidence": round(confidence, 2),
                "id": claim.id,
                "supporting_post_ids": list(support),
                "text": claim.text,
            }
        )
    for post_id in post_ids:
        if not POST_ID_RE.fullmatch(post_id):
            raise SchemaError("post_ids must be syn_ ids")
    document = {
        "adapter": adapter,
        "claims": claim_rows,
        "cost_usd": cost_usd,
        "created_at": created_at,
        "id": observation_id,
        "model": model,
        "post_ids": list(post_ids),
        "probe_id": probe_id,
        "question": question,
        "schema_version": OBSERVATION_VERSION,
        "summary": summary,
        "synthetic_only": True,
        "topic": topic,
    }
    if set(document) != OBSERVATION_KEYS:
        raise SchemaError("observation keys drifted from radar.observation.v1")
    return document


def receipt_document(
    *,
    receipt_id: str,
    probe_id: str,
    adapter: str,
    model: str,
    estimate_usd: str,
    actual_usd: str,
    input_tokens: int,
    output_tokens: int,
    at: str,
    prompt_sha256: str,
) -> dict:
    if not RCPT_ID_RE.fullmatch(receipt_id) or not PROBE_ID_RE.fullmatch(probe_id):
        raise SchemaError("receipt id is not addressable")
    if not MONEY_RE.fullmatch(estimate_usd) or not MONEY_RE.fullmatch(actual_usd):
        raise SchemaError("receipt costs must be 6-decimal USD strings")
    if not STAMP_RE.fullmatch(at) or not SHA_RE.fullmatch(prompt_sha256):
        raise SchemaError("receipt timestamp or prompt hash is invalid")
    for label, value in (("input_tokens", input_tokens), ("output_tokens", output_tokens)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise SchemaError(f"{label} must be a non-negative integer")
    return {
        "actual_usd": actual_usd,
        "adapter": adapter,
        "at": at,
        "estimate_usd": estimate_usd,
        "id": receipt_id,
        "input_tokens": input_tokens,
        "model": model,
        "output_tokens": output_tokens,
        "probe_id": probe_id,
        "prompt_sha256": prompt_sha256,
        "schema_version": RECEIPT_VERSION,
    }


def _week(value: object, label: str) -> str:
    if not isinstance(value, str) or not WEEK_RE.fullmatch(value):
        raise SchemaError(f"{label} must be a week id from W01 through W53")
    return value


def _review(value: object, label: str) -> str:
    if value not in {"reviewed", "unreviewed"}:
        raise SchemaError(f"{label} review_status must be reviewed or unreviewed")
    return str(value)


def check_observation_shape(document: dict) -> None:
    keys = set(document)
    if not OBSERVATION_KEYS <= keys <= OBSERVATION_KEYS | OPTIONAL_OBSERVATION_KEYS:
        raise SchemaError("observation keys drifted from radar.observation.v1")
    if document.get("schema_version") != OBSERVATION_VERSION:
        raise SchemaError("observation schema_version must be radar.observation.v1")
    if "week" in document:
        _week(document["week"], "observation")
    if "review_status" in document:
        _review(document["review_status"], "observation")


def parse_fact(raw: object, *, allowed_posts: set[str]) -> dict:
    if not isinstance(raw, dict) or set(raw) != FACT_KEYS:
        raise SchemaError("fact keys do not match radar.fact.v1")
    if raw["schema_version"] != FACT_VERSION:
        raise SchemaError("fact schema_version must be radar.fact.v1")
    fact_id = raw["id"]
    if not isinstance(fact_id, str) or not FACT_ID_RE.fullmatch(fact_id):
        raise SchemaError("fact id is not addressable")
    text = raw["text"]
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or "\n" in text or "\r" in text:
        raise SchemaError("fact text must be a single line of 1 to 500 characters")
    reject_secrets("fact text", text)
    confidence = raw["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= float(confidence) <= 1:
        raise SchemaError("fact confidence must be a number from 0 to 1")
    support = raw["supporting_post_ids"]
    if not isinstance(support, list) or not support or any(item not in allowed_posts for item in support):
        raise SchemaError("fact support must cite posts in the same share file")
    observation_id = raw["observation_id"]
    if not isinstance(observation_id, str) or not OBS_ID_RE.fullmatch(observation_id):
        raise SchemaError("fact observation_id is not addressable")
    return raw


def load_share_bundle(data: object) -> dict:
    if not isinstance(data, dict) or set(data) != SHARE_KEYS:
        raise SchemaError("share bundle keys do not match example-w01")
    if data["share_version"] != SHARE_VERSION:
        raise SchemaError("share_version must be example-w01")
    versions = data["schema_versions"]
    expected_versions = {"fact": FACT_VERSION, "observation": OBSERVATION_VERSION, "post": XPOST_VERSION}
    if versions != expected_versions:
        raise SchemaError("schema_versions do not match xpost.v1, radar.observation.v1, and radar.fact.v1")
    week = _week(data["week"], "share bundle")
    review = _review(data["review_status"], "share bundle")
    if week != "W01" or review != "reviewed":
        raise SchemaError("example-w01 is the reviewed W01 share")
    posts = data["posts"]
    if not isinstance(posts, list) or not posts:
        raise SchemaError("share bundle needs posts")
    parsed_posts = [parse_post(post) for post in posts]
    allowed = {post.id for post in parsed_posts}
    observation = data["observation"]
    if not isinstance(observation, dict):
        raise SchemaError("share observation must be an object")
    check_observation_shape(observation)
    if observation.get("week") != "W01" or observation.get("review_status") != "reviewed":
        raise SchemaError("example-w01 observation must be reviewed W01")
    if set(observation.get("post_ids") or []) != allowed:
        raise SchemaError("observation post_ids must match the share posts")
    facts = data["facts"]
    if not isinstance(facts, list) or not facts:
        raise SchemaError("share bundle needs reviewed facts")
    for fact in facts:
        parsed = parse_fact(fact, allowed_posts=allowed)
        if parsed["week"] != "W01" or parsed["review_status"] != "reviewed":
            raise SchemaError("example-w01 facts must be reviewed W01")
        if parsed["observation_id"] != observation["id"]:
            raise SchemaError("fact observation_id must match the share observation")
    return data


def read_share_file(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SchemaError("share file is not UTF-8 JSON") from exc
    return load_share_bundle(data)
