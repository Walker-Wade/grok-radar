"""Command line. `example` always uses the mock adapter."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

from grok_radar import __version__
from grok_radar.adapters import build_adapter
from grok_radar.adapters.base import ProbeRequest
from grok_radar.adapters.mock import MockAdapter
from grok_radar.config import ADAPTERS, http_timeout_seconds, load_config, load_example_config
from grok_radar.cost import HARD_CUMULATIVE_CAP, HARD_PROBE_CAP, CostGuard, format_usd
from grok_radar.errors import AdapterError, RadarError
from grok_radar.mcp_readonly import assert_readonly, readonly_tools
from grok_radar.adapters.xai_api import XaiApiAdapter
from grok_radar.probe import load_bundled_example, run_probe, utc_now
from grok_radar.schema import read_bundle_file
from grok_radar.inbox import add_official, list_candidates, promote
from grok_radar.search_probe import display_summary, run_search
from grok_radar.w50 import write_w50
from grok_radar.vault import Vault, parse_address


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    parser = _parser()
    try:
        parsed = parser.parse_args(args)
    except SystemExit as exc:
        code = exc.code
        return 0 if code is None else int(code)
    try:
        return int(parsed.func(parsed))
    except AdapterError as exc:
        print(f"grok-radar: {exc}", file=sys.stderr)
        return 4
    except RadarError as exc:
        print(f"grok-radar: {exc}", file=sys.stderr)
        return 3


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="grok-radar",
        description="Read-only topic probes through Grok. The default path is offline and spends nothing.",
    )
    parser.add_argument("--version", action="version", version=f"grok-radar {__version__}")
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--public-root", help="public vault directory (default ./.grok-radar/public)")
    shared.add_argument("--private-root", help="private vault directory (default ./.grok-radar/private)")
    commands = parser.add_subparsers(dest="command", required=True)

    example = commands.add_parser(
        "example",
        parents=[shared],
        help="run the bundled synthetic fixture with the mock adapter",
    )
    example.add_argument("--json", action="store_true", help="print the observation JSON only")
    example.set_defaults(func=_example)

    probe = commands.add_parser(
        "probe",
        parents=[shared],
        help="probe a local synthetic fixture",
    )
    probe.add_argument("--fixture", help="path to a topic/question/posts JSON bundle")
    probe.add_argument("--adapter", choices=ADAPTERS, help="mock, grok_cli, or xai_api (default from the environment)")
    probe.add_argument("--allow-live", action="store_true", help="permit a live adapter for this process")
    probe.add_argument("--live-search", action="store_true", help="one web_search and x_search call through xai_api")
    probe.add_argument("--topic", help="topic slug for --live-search")
    probe.add_argument("--question", help="question for --live-search")
    probe.add_argument("--dry-run", action="store_true", help="print the search cost estimate and do not call")
    probe.add_argument("--timeout", type=int, help="HTTP timeout in seconds (default 90)")
    probe.add_argument("--json", action="store_true")
    probe.set_defaults(func=_probe)

    vault = commands.add_parser("vault", help="read one document by vault address")
    vault_commands = vault.add_subparsers(dest="vault_command", required=True)
    get = vault_commands.add_parser("get", parents=[shared], help="print vault://public/<id> or vault://private/<id>")
    get.add_argument("address")
    get.set_defaults(func=_vault_get)

    cost = commands.add_parser("cost", parents=[shared], help="show spend against the hard caps")
    cost.set_defaults(func=_cost)

    mcp = commands.add_parser("mcp", help="inspect the read-only MCP allowlist")
    mcp_commands = mcp.add_subparsers(dest="mcp_command", required=True)
    listing = mcp_commands.add_parser("list", help="list allowed public-read tool names")
    listing.set_defaults(func=_mcp_list)
    check = mcp_commands.add_parser("check", help="exit 0 when a tool is on the allowlist")
    check.add_argument("tool")
    check.set_defaults(func=_mcp_check)
    serve = mcp_commands.add_parser(
        "serve",
        parents=[shared],
        help="serve vault_search, vault_get, vault_list_entities, and vault_read_claims over stdio",
    )
    serve.set_defaults(func=_mcp_serve)

    inbox = commands.add_parser("inbox", parents=[shared], help="list unreviewed candidate observations")
    inbox.set_defaults(func=_inbox)

    promote_cmd = commands.add_parser(
        "promote",
        parents=[shared],
        help="copy one reviewed candidate from the private inbox to the public vault",
    )
    promote_cmd.add_argument("--id", required=True, help="observation id, obs_…")
    _review_args(promote_cmd)
    promote_cmd.set_defaults(func=_promote)

    official_cmd = commands.add_parser(
        "official",
        parents=[shared],
        help="add one reviewed entry for a first-party page that no probe cited",
    )
    official_cmd.add_argument("--url", required=True, help="https URL of the official page")
    official_cmd.add_argument("--topic", required=True, help="topic slug")
    _review_args(official_cmd)
    official_cmd.set_defaults(func=_official)

    weekly = commands.add_parser("w50", parents=[shared], help="write the Chinese W50 draft from reviewed observations")
    weekly.add_argument("--out", default="w50-draft.md", help="markdown path to write")
    weekly.add_argument("--week", default="W50")
    weekly.set_defaults(func=_w50)
    return parser


def _review_args(parser) -> None:
    parser.add_argument("--summary", help="claim as verified against the source")
    parser.add_argument("--title", help="short heading for the weekly draft")
    parser.add_argument("--action-tip", dest="action_tip", help="one thing a reader can do")
    parser.add_argument("--source-date", dest="source_date", help="YYYY-MM-DD the source was published")
    parser.add_argument("--handle", dest="author_handle", help="author handle, without @")
    parser.add_argument("--confidence", type=float, help="0 to 1")
    parser.add_argument("--verification", help="verified, partial, or unverified")
    parser.add_argument("--verified-on", dest="verified_on", help="YYYY-MM-DD you opened the source")


def _review_from(args) -> dict:
    keys = ("summary", "title", "action_tip", "source_date", "author_handle", "confidence", "verification", "verified_on")
    return {key: getattr(args, key, None) for key in keys}


def _vault_for(args, config) -> Vault:
    cwd = Path.cwd()
    public = Path(args.public_root) if getattr(args, "public_root", None) else config.public_root
    private = Path(args.private_root) if getattr(args, "private_root", None) else config.private_root
    if public is None:
        public = cwd / ".grok-radar" / "public"
    if private is None:
        private = cwd / ".grok-radar" / "private"
    return Vault(public, private)


def _guard_for(vault: Vault, config) -> CostGuard:
    return CostGuard(vault, probe_cap=config.probe_cap, cumulative_cap=config.cumulative_cap)


def _emit(document: dict, guard: CostGuard, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True))
        return
    print(f"adapter: {document['adapter']}")
    print(f"model: {document['model']}")
    print(f"observation: vault://public/{document['id']}")
    print(f"cost_usd: {document['cost_usd']}")
    print(f"spent_usd: {format_usd(guard.spent())}")
    print(f"cumulative_cap_usd: {format_usd(guard.cumulative_cap)}")
    print(f"summary: {document['summary']}")


def _example(args) -> int:
    config = load_example_config()
    vault = _vault_for(args, config)
    guard = _guard_for(vault, config)
    document = run_probe(
        load_bundled_example(),
        MockAdapter(),
        vault,
        guard,
        allow_live=False,
    )
    _emit(document, guard, as_json=args.json)
    return 0


def _probe(args) -> int:
    if args.live_search:
        return _live_search(args)
    if args.dry_run:
        raise RadarError("--dry-run is only valid with --live-search")
    if not args.fixture:
        raise RadarError("probe requires --fixture, or --live-search with --topic and --question")
    config = load_config()
    if args.adapter:
        config = replace(config, adapter=args.adapter)
    vault = _vault_for(args, config)
    guard = _guard_for(vault, config)
    topic, question, posts = read_bundle_file(Path(args.fixture))
    document = run_probe(
        ProbeRequest(topic=topic, question=question, posts=posts),
        build_adapter(config),
        vault,
        guard,
        allow_live=bool(args.allow_live or config.allow_live),
    )
    _emit(document, guard, as_json=args.json)
    return 0


def _live_search(args) -> int:
    if not args.topic or not args.question:
        raise RadarError("--live-search requires --topic and --question")
    if args.fixture:
        raise RadarError("--live-search does not take --fixture")
    config = load_config()
    vault = _vault_for(args, config)
    guard = _guard_for(vault, config)
    timeout = args.timeout if args.timeout is not None else http_timeout_seconds()
    result = run_search(
        topic=args.topic,
        question=args.question,
        adapter=XaiApiAdapter(model=config.model, timeout=timeout),
        vault=vault,
        guard=guard,
        allow_live=bool(args.allow_live or config.allow_live),
        dry_run=bool(args.dry_run),
        now=utc_now(),
    )
    if args.json or args.dry_run:
        printable = dict(result)
        if printable.get("summary"):
            printable["summary_display"] = display_summary(str(printable["summary"]))
        print(json.dumps(printable, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print("adapter: xai_api")
        print("tools: web_search,x_search")
        print(f"probe_id: {result['probe_id']}")
        print(f"estimate_usd: {result['estimate_usd']}")
        print(f"spent_usd: {format_usd(guard.spent())}")
        print(f"candidates: {len(result.get('candidate_ids') or [])}")
        if result.get("summary"):
            print(f"summary: {display_summary(str(result['summary']))}")
    return 0


def _inbox(args) -> int:
    config = load_example_config()
    vault = _vault_for(args, config)
    rows = list_candidates(vault)
    if args.json if hasattr(args, "json") else False:
        print(json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    if not rows:
        print("candidates: 0")
        return 0
    for document in rows:
        print(
            f"{document['id']}  {document.get('source_url', '')}  "
            f"@{document.get('author_handle', '')}  {document.get('source_date', '')}"
        )
    return 0


def _promote(args) -> int:
    config = load_example_config()
    vault = _vault_for(args, config)
    document = promote(vault, args.id, _review_from(args))
    print(f"promoted: vault://public/{document['id']}")
    return 0


def _official(args) -> int:
    config = load_example_config()
    vault = _vault_for(args, config)
    document = add_official(vault, url=args.url, topic=args.topic, review=_review_from(args))
    print(f"official: vault://public/{document['id']}")
    return 0


def _w50(args) -> int:
    config = load_example_config()
    vault = _vault_for(args, config)
    path = write_w50(vault, Path(args.out), week=args.week)
    print(f"wrote: {path}")
    return 0


def _vault_get(args) -> int:
    config = load_config()
    vault = _vault_for(args, config)
    scope, document_id = parse_address(args.address)
    document = vault.get(scope, document_id)
    print(json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _cost(args) -> int:
    config = load_config()
    guard = _guard_for(_vault_for(args, config), config)
    print(f"spent_usd: {format_usd(guard.spent())}")
    print(f"probe_cap_usd: {format_usd(guard.probe_cap)}")
    print(f"cumulative_cap_usd: {format_usd(guard.cumulative_cap)}")
    print(f"remaining_usd: {format_usd(guard.remaining())}")
    print(f"hard_probe_cap_usd: {format_usd(HARD_PROBE_CAP)}")
    print(f"hard_cumulative_cap_usd: {format_usd(HARD_CUMULATIVE_CAP)}")
    return 0


def _mcp_list(_args) -> int:
    for name in readonly_tools():
        print(name)
    return 0


def _mcp_check(args) -> int:
    assert_readonly(args.tool)
    print("read")
    return 0


def _mcp_serve(args) -> int:
    from grok_radar.mcp_stdio import serve

    config = load_example_config()
    vault = _vault_for(args, config)
    serve(vault, sys.stdin.buffer, sys.stdout.buffer)
    return 0
