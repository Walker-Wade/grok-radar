"""Read-only MCP server over stdio for the public vault.

Speaks the MCP stdio framing (Content-Length headers plus one JSON-RPC body).
The four tools are vault_search, vault_get, vault_list_entities, and
vault_read_claims. Private receipts and the cost ledger are not exposed.
"""

from __future__ import annotations

import json
import sys
from typing import BinaryIO

from grok_radar import __version__
from grok_radar.errors import RadarError, VaultError
from grok_radar.vault import ID_RE, Vault, parse_address

PROTOCOL = "2024-11-05"
TOOLS = ("vault_search", "vault_get", "vault_list_entities", "vault_read_claims")
MAX_MESSAGE = 1_000_000


def tool_specs() -> list[dict]:
    return [
        {
            "name": "vault_search",
            "description": "Search public observations by topic, question, summary, or claim text.",
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["query"],
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 200},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                },
            },
        },
        {
            "name": "vault_get",
            "description": "Fetch one public document by vault://public/<id>.",
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["address"],
                "properties": {"address": {"type": "string"}},
            },
        },
        {
            "name": "vault_list_entities",
            "description": "List public entity ids. kind is observation, topic, claim, or post.",
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind"],
                "properties": {
                    "kind": {"type": "string", "enum": ["observation", "topic", "claim", "post"]},
                },
            },
        },
        {
            "name": "vault_read_claims",
            "description": "Read claim and issue text stored on public observations.",
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "observation_id": {"type": "string"},
                },
            },
        },
    ]


def serve(vault: Vault, stdin: BinaryIO, stdout: BinaryIO) -> None:
    while True:
        message = read_message(stdin)
        if message is None:
            return
        if not isinstance(message, dict):
            continue
        if "id" not in message:
            continue
        response = handle(vault, message)
        write_message(stdout, response)


def handle(vault: Vault, message: dict) -> dict:
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    try:
        if method == "initialize":
            result = {
                "protocolVersion": PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "grok-radar", "version": __version__},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": tool_specs()}
        elif method == "tools/call":
            result = _call_tool(vault, params)
        else:
            return _error(request_id, -32601, "method not found")
    except RadarError as exc:
        return _result(request_id, _tool_error(str(exc)))
    return _result(request_id, result)


def _call_tool(vault: Vault, params: dict) -> dict:
    name = params.get("name")
    arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    if name not in TOOLS:
        raise RadarError(f"MCP tool is not allowed: {name}")
    if name == "vault_search":
        payload = vault_search(vault, str(arguments.get("query", "")), arguments.get("limit", 20))
    elif name == "vault_get":
        payload = vault_get(vault, str(arguments.get("address", "")))
    elif name == "vault_list_entities":
        payload = vault_list_entities(vault, str(arguments.get("kind", "")))
    else:
        observation_id = arguments.get("observation_id")
        payload = vault_read_claims(
            vault, observation_id if isinstance(observation_id, str) else None
        )
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, sort_keys=True)}], "isError": False}


def _tool_error(message: str) -> dict:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _observations(vault: Vault) -> list[dict]:
    found = []
    for path in sorted(vault.public_root.glob("obs_*.json")):
        if path.is_symlink() or not path.is_file():
            continue
        document_id = path.stem
        if not ID_RE.fullmatch(document_id):
            continue
        try:
            document = vault.get("public", document_id)
        except VaultError:
            continue
        if isinstance(document, dict) and document.get("schema_version") == "radar.observation.v1":
            found.append(document)
    return found


def vault_search(vault: Vault, query: str, limit: object = 20) -> dict:
    needle = query.strip().casefold()
    if not needle or len(needle) > 200:
        raise RadarError("query must be 1 to 200 characters")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        limit = 20
    matches = []
    for document in _observations(vault):
        haystack = " ".join(
            [
                str(document.get("topic", "")),
                str(document.get("question", "")),
                str(document.get("summary", "")),
                " ".join(str(claim.get("text", "")) for claim in document.get("claims") or []),
            ]
        ).casefold()
        if needle in haystack:
            summary = str(document.get("summary", ""))
            matches.append(
                {
                    "id": document.get("id"),
                    "topic": document.get("topic"),
                    "snippet": summary[:240],
                }
            )
        if len(matches) >= limit:
            break
    return {"matches": matches}


def vault_get(vault: Vault, address: str) -> dict:
    scope, document_id = parse_address(address)
    if scope != "public":
        raise RadarError("the vault MCP server only reads the public vault")
    return vault.get("public", document_id)


def vault_list_entities(vault: Vault, kind: str) -> dict:
    if kind not in {"observation", "topic", "claim", "post"}:
        raise RadarError("kind must be observation, topic, claim, or post")
    entities: list[str] = []
    seen: set[str] = set()
    for document in _observations(vault):
        values: list[str] = []
        if kind == "observation":
            values = [str(document.get("id", ""))]
        elif kind == "topic":
            values = [str(document.get("topic", ""))]
        elif kind == "claim":
            values = [str(claim.get("id", "")) for claim in document.get("claims") or []]
        else:
            values = [str(post_id) for post_id in document.get("post_ids") or []]
        for value in values:
            if value and value not in seen:
                seen.add(value)
                entities.append(value)
    return {"kind": kind, "entities": entities}


def vault_read_claims(vault: Vault, observation_id: str | None) -> dict:
    issues = []
    for document in _observations(vault):
        if observation_id and document.get("id") != observation_id:
            continue
        for claim in document.get("claims") or []:
            if not isinstance(claim, dict):
                continue
            issues.append(
                {
                    "confidence": claim.get("confidence"),
                    "id": claim.get("id"),
                    "observation_id": document.get("id"),
                    "supporting_post_ids": claim.get("supporting_post_ids") or [],
                    "text": claim.get("text"),
                    "topic": document.get("topic"),
                }
            )
    return {"issues": issues}


def read_message(stream: BinaryIO) -> dict | None:
    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if line == b"":
            return None
        if line in (b"\r\n", b"\n"):
            break
        decoded = line.decode("utf-8", errors="replace")
        if ":" in decoded:
            key, value = decoded.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    try:
        length = int(headers.get("content-length", "0"))
    except ValueError as exc:
        raise RadarError("MCP message has a bad Content-Length") from exc
    if length <= 0 or length > MAX_MESSAGE:
        raise RadarError("MCP message is empty or too large")
    body = stream.read(length)
    if len(body) != length:
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise RadarError("MCP message is not JSON") from exc
    if not isinstance(payload, dict):
        raise RadarError("MCP message must be an object")
    return payload


def write_message(stream: BinaryIO, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    stream.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii"))
    stream.write(body)
    stream.flush()


def _result(request_id: object, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def main(argv: list[str] | None = None) -> int:
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(prog="grok-radar-mcp")
    parser.add_argument("--public-root", required=True)
    parser.add_argument("--private-root", required=True)
    args = parser.parse_args(argv)
    vault = Vault(Path(args.public_root), Path(args.private_root))
    serve(vault, sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
