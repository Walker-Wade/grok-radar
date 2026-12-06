"""Chinese weekly draft from reviewed public observations."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from grok_radar.errors import RadarError
from grok_radar.vault import Vault

MIN_CONCLUSIONS = 5
_VERIFICATION_ZH = {
    "verified": "已核实",
    "partial": "部分核实",
    "unverified": "未核实",
}


def reviewed_observations(vault: Vault) -> list[dict]:
    found = []
    for path in sorted(vault.public_root.glob("obs_*.json")):
        if path.is_symlink() or not path.is_file():
            continue
        document = vault.get("public", path.stem)
        if document.get("schema_version") != "radar.observation.v1":
            continue
        if document.get("review_status") == "reviewed":
            found.append(document)
    # Newest source first; the id keeps equal dates in a stable order.
    found.sort(key=lambda item: (str(item.get("source_date") or ""), str(item.get("id"))), reverse=True)
    return found


def render_w50(observations: list[dict], *, week: str = "W50") -> str:
    if len(observations) < MIN_CONCLUSIONS:
        raise RadarError(
            f"W50 draft needs at least {MIN_CONCLUSIONS} reviewed observations, found {len(observations)}"
        )
    lines = [
        f"# {week} 周报草稿",
        "",
        "本草稿只根据已审阅的公开观察记录整理，尚未对外发布。来源日期按 UTC 记。",
        "",
    ]
    for index, document in enumerate(observations, start=1):
        url = str(document.get("source_url") or "").strip()
        handle = str(document.get("author_handle") or "").strip()
        confidence = _confidence(document)
        summary = str(document.get("summary") or "").strip()
        topic = str(document.get("topic") or "未命名主题")
        title = str(document.get("title") or "").strip() or topic
        date = str(document.get("source_date") or "").strip() or "日期未核实"
        link = f"[{url}]({url})" if url else "（这条观察记录没有来源链接）"
        if document.get("source_kind") == "official":
            who = "官方页面"
        else:
            who = f"@{handle}" if handle else (urlparse(url).netloc or "未知作者")
        status = _VERIFICATION_ZH.get(str(document.get("verification") or ""), "尚未核实")
        tip = str(document.get("action_tip") or "").strip() or (
            f"把「{topic}」的这条来源记入本周实验笔记，下次探测前先打开链接核对它是否仍然有效。"
        )
        lines.extend(
            [
                f"## 结论 {index}：{title}",
                "",
                summary,
                "",
                f"- 来源：{link}（{who}）",
                f"- 来源日期：{date}",
                f"- 核验状态：{status}",
                f"- 置信度：{confidence:.2f}",
                f"- 可执行建议：{tip}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def write_w50(vault: Vault, path: Path, *, week: str = "W50") -> Path:
    text = render_w50(reviewed_observations(vault), week=week)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _confidence(document: dict) -> float:
    claims = document.get("claims") or []
    if isinstance(claims, list):
        for claim in claims:
            if isinstance(claim, dict) and isinstance(claim.get("confidence"), (int, float)):
                value = float(claim["confidence"])
                if 0 <= value <= 1:
                    return value
    raw = document.get("confidence")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and 0 <= float(raw) <= 1:
        return float(raw)
    return 0.60
