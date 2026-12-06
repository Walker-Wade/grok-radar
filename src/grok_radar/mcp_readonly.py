"""Allowlist of public read-only MCP tool names.

Unknown names are denied. Chat, bookmarks, and the home timeline are denied
in this slice even though some of them only read, because they are private
account data. Nothing here opens a connection. Day 4 can attach a transport
behind dispatch_readonly.
"""

from __future__ import annotations

from grok_radar.errors import PolicyError

READONLY_TOOLS = frozenset(
    {
        "get_communities_by_id",
        "get_lists_by_id",
        "get_lists_followers",
        "get_lists_members",
        "get_lists_posts",
        "get_news",
        "get_posts_by_id",
        "get_posts_by_ids",
        "get_posts_counts_recent",
        "get_posts_liking_users",
        "get_posts_quoted_posts",
        "get_posts_reposted_by",
        "get_spaces_by_creator_ids",
        "get_spaces_by_id",
        "get_spaces_by_ids",
        "get_spaces_posts",
        "get_trends_by_woeid",
        "get_users_by_id",
        "get_users_by_username",
        "get_users_by_usernames",
        "get_users_followed_lists",
        "get_users_list_memberships",
        "get_users_owned_lists",
        "get_users_pinned_lists",
        "get_users_posts",
        "search_communities",
        "search_news",
        "search_posts_all",
        "search_spaces",
        "search_users",
    }
)


class McpTransportError(PolicyError):
    """Raised because the read-only transport is not wired yet."""


def readonly_tools() -> tuple[str, ...]:
    return tuple(sorted(READONLY_TOOLS))


def assert_readonly(tool: str) -> None:
    if tool not in READONLY_TOOLS:
        raise PolicyError(f"MCP tool is not allowed: {tool}")


def dispatch_readonly(tool: str, arguments: dict | None = None) -> None:
    """Refuse writes, then refuse to call the network."""
    del arguments
    assert_readonly(tool)
    raise McpTransportError("MCP transport is not part of the Day 1-3 scaffold")
