"""Lightweight Telegram Bot API reporter for scheduled harvest & ops run summaries.

Pure stdlib + `httpx` (complies with `.importlinter`: `app.ops` depends on no business modules).
"""

from __future__ import annotations

import html
import logging
import os
from typing import Any

import httpx

log = logging.getLogger(__name__)
TELEGRAM_API_BASE = "https://api.telegram.org/bot{token}/sendMessage"
_MAX_CHUNK_CHARS = 3900


def split_telegram_chunks(text: str, *, limit: int = _MAX_CHUNK_CHARS) -> list[str]:
    """Split a long report along newline boundaries so Telegram never rejects >4096 char messages."""
    clean = (text or "").strip()
    if not clean:
        return []
    if len(clean) <= limit:
        return [clean]
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in clean.splitlines():
        add_len = len(line) + (1 if cur else 0)
        if cur and cur_len + add_len > limit:
            chunks.append("\n".join(cur))
            cur = [line[:limit]]
            cur_len = len(cur[0])
        elif not cur and len(line) > limit:
            for i in range(0, len(line), limit):
                chunks.append(line[i : i + limit])
            cur = []
            cur_len = 0
        else:
            cur.append(line)
            cur_len += add_len
    if cur:
        chunks.append("\n".join(cur))
    return chunks


async def send_telegram_message(
    text: str,
    *,
    bot_token: str | None = None,
    chat_id: str | None = None,
    parse_mode: str | None = "HTML",
    disable_web_page_preview: bool = True,
    timeout_seconds: float = 20.0,
    transport: Any = None,
) -> bool:
    """Send `text` via Telegram Bot `sendMessage`. Returns False cleanly on missing config or HTTP failure."""
    token = (bot_token if bot_token is not None else os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    target_chat = (chat_id if chat_id is not None else os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not target_chat:
        log.info("telegram_notify skipped: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is empty")
        return False

    chunks = split_telegram_chunks(text)
    if not chunks:
        return False

    url = TELEGRAM_API_BASE.format(token=token)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout_seconds) as client:
            for chunk in chunks:
                payload: dict[str, Any] = {
                    "chat_id": target_chat,
                    "text": chunk,
                    "disable_web_page_preview": disable_web_page_preview,
                }
                if parse_mode:
                    payload["parse_mode"] = parse_mode
                resp = await client.post(url, json=payload)
                if resp.status_code != 200 or not (resp.json() or {}).get("ok"):
                    # Retry once as plain text if HTML entity escaping tripped Telegram parser.
                    if parse_mode:
                        plain_payload = {
                            "chat_id": target_chat,
                            "text": html.unescape(chunk),
                            "disable_web_page_preview": disable_web_page_preview,
                        }
                        resp2 = await client.post(url, json=plain_payload)
                        if resp2.status_code == 200 and (resp2.json() or {}).get("ok"):
                            continue
                    log.warning("telegram sendMessage failed (%s): %s", resp.status_code, resp.text[:240])
                    return False
        return True
    except Exception as exc:
        log.warning("telegram sendMessage error: %s", exc)
        return False
