#!/usr/bin/env python3
"""Scan the working tree and every git blob for secrets and bulk post dumps."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SECRET = re.compile(
    r"(xai-|sk-|ghp_|github_pat_)[A-Za-z0-9_\-]{16,}|-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----|AKIA[0-9A-Z]{16}",
    re.IGNORECASE,
)
STATUS_URLS = re.compile(r"https?://(?:www\.)?(?:x|twitter)\.com/[^/\s]+/status/\d+")
SKIP_PARTS = {".git", "__pycache__", ".grok-radar", ".venv", "venv"}
MAX_BYTES = 65_536


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise SystemExit(completed.stderr.strip() or "git failed")
    return completed.stdout


def _scan_text(label: str, text: str, findings: list[str]) -> None:
    if SECRET.search(text):
        findings.append(f"secret pattern in {label}")
    if len(set(STATUS_URLS.findall(text))) >= 3:
        findings.append(f"bulk status urls in {label}")


def scan_worktree(repo: Path, findings: list[str]) -> None:
    for path in repo.rglob("*"):
        if any(part in SKIP_PARTS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.stat().st_size > MAX_BYTES:
            findings.append(f"large file {path.relative_to(repo)}")
            continue
        if path.suffix.lower() not in {".py", ".json", ".md", ".js", ".sh", ".toml", ".txt", ".example"} and path.name != "LICENSE":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeError:
            findings.append(f"non-utf8 {path.relative_to(repo)}")
            continue
        _scan_text(str(path.relative_to(repo)), text, findings)


def scan_history(repo: Path, findings: list[str]) -> int:
    if not (repo / ".git").exists():
        return 0
    commits = [line for line in _git(repo, "rev-list", "--all").splitlines() if line]
    seen: set[str] = set()
    for commit in commits:
        listing = _git(repo, "ls-tree", "-r", "-l", commit)
        for line in listing.splitlines():
            # <mode> <type> <sha> <size>\t<path>
            meta, _, path = line.partition("\t")
            parts = meta.split()
            if len(parts) < 4 or not path:
                continue
            blob, size_text = parts[2], parts[3]
            if blob in seen:
                continue
            seen.add(blob)
            try:
                size = int(size_text)
            except ValueError:
                size = MAX_BYTES + 1
            if size > MAX_BYTES:
                findings.append(f"large blob {path} at {commit[:8]}")
                continue
            show = subprocess.run(
                ["git", "-C", str(repo), "cat-file", "-p", blob],
                check=False,
                capture_output=True,
            )
            if show.returncode != 0:
                findings.append(f"unreadable blob {path} at {commit[:8]}")
                continue
            try:
                text = show.stdout.decode("utf-8")
            except UnicodeError:
                continue
            _scan_text(f"{path}@{commit[:8]}", text, findings)
    return len(commits)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan grok-radar history for private material")
    parser.add_argument("--repo", default=".")
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    findings: list[str] = []
    scan_worktree(repo, findings)
    commits = scan_history(repo, findings)
    if findings:
        print("privacy scan: failed", file=sys.stderr)
        for item in findings:
            print(item, file=sys.stderr)
        return 1
    print(f"privacy scan: clean ({commits} commits)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
