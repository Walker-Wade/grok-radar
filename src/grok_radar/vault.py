"""Two vault roots, addressed only by id.

Public and private roots are resolved directories that must not be the same
path and must not contain each other. Callers pass an id. They never pass a
filesystem path.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from grok_radar.errors import VaultError

SCOPES = ("public", "private")
ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,80}$")
LEDGER_NAME = "_cost_ledger.jsonl"


class Vault:
    def __init__(self, public_root: Path, private_root: Path) -> None:
        public = Path(public_root).expanduser().resolve()
        private = Path(private_root).expanduser().resolve()
        if public == private or _inside(public, private) or _inside(private, public):
            raise VaultError("public and private vault roots must be separate directories")
        public.mkdir(parents=True, exist_ok=True)
        private.mkdir(parents=True, exist_ok=True)
        self.public_root = public
        self.private_root = private

    def put(self, scope: str, document: dict) -> str:
        if not isinstance(document, dict) or not isinstance(document.get("id"), str):
            raise VaultError("document id is not addressable")
        path = self._target(scope, document["id"])
        if path.is_symlink():
            raise VaultError("id escapes the vault root")
        payload = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        tmp = path.with_name(f".{document['id']}.json.tmp")
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
        return document["id"]

    def get(self, scope: str, document_id: str) -> dict:
        found = self.maybe_get(scope, document_id)
        if found is None:
            raise VaultError(f"not found in {scope} vault: {document_id}")
        return found

    def maybe_get(self, scope: str, document_id: str) -> dict | None:
        path = self._target(scope, document_id)
        if path.is_symlink():
            raise VaultError("id escapes the vault root")
        if not path.is_file():
            return None
        real = path.resolve()
        if real.parent != self._root(scope):
            raise VaultError("id escapes the vault root")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError as exc:
            raise VaultError("id escapes the vault root") from exc
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            try:
                data = json.loads(handle.read())
            except json.JSONDecodeError as exc:
                raise VaultError(f"document is not JSON: {document_id}") from exc
        if not isinstance(data, dict):
            raise VaultError(f"document is not an object: {document_id}")
        return data

    def ledger_path(self) -> Path:
        return self.private_root / LEDGER_NAME

    def parse_address(self, value: str) -> tuple[str, str]:
        return parse_address(value)

    def _root(self, scope: str) -> Path:
        if scope == "public":
            return self.public_root
        if scope == "private":
            return self.private_root
        raise VaultError("scope must be public or private")

    def _target(self, scope: str, document_id: str) -> Path:
        if not isinstance(document_id, str) or not ID_RE.fullmatch(document_id):
            raise VaultError("id is not addressable")
        root = self._root(scope)
        path = root / f"{document_id}.json"
        if path.parent != root:
            raise VaultError("id escapes the vault root")
        return path


def parse_address(value: str) -> tuple[str, str]:
    if not isinstance(value, str):
        raise VaultError("address must be vault://public/<id> or vault://private/<id>")
    if value.startswith("vault://"):
        rest = value[len("vault://") :]
        scope, separator, document_id = rest.partition("/")
        if not separator or not document_id or "/" in document_id:
            raise VaultError("address must be vault://public/<id> or vault://private/<id>")
        if scope not in SCOPES:
            raise VaultError("scope must be public or private")
        if not ID_RE.fullmatch(document_id):
            raise VaultError("id is not addressable")
        return scope, document_id
    raise VaultError("address must be vault://public/<id> or vault://private/<id>")


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return child != parent
