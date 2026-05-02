"""Photon (Spectrum) messaging client.

Auth scheme is documented: `Authorization: Basic base64(projectId:projectSecret)`.
The exact send-message path is not fully specified in public docs we could fetch,
so the path is treated as a constant here and easy to adjust in one place once
verified against your Photon project. The webhook parser is intentionally
defensive about field names.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any

import httpx

from .config import get_settings
from .logging_utils import log_outbound


@dataclass
class InboundMessage:
    from_number: str
    body: str
    media_urls: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


def _auth_header() -> str:
    s = get_settings()
    token = base64.b64encode(f"{s.photon_project_id}:{s.photon_project_secret}".encode()).decode()
    return f"Basic {token}"


def parse_inbound(payload: dict[str, Any]) -> InboundMessage | None:
    """Pull (from, body, media[]) out of a Photon webhook payload.

    Photon may wrap the message under `data`, `message`, or `event`; field names
    seen across SMS gateways vary (`from`/`sender`/`from_number`,
    `body`/`text`/`content`, `attachments`/`media`/`media_urls`). We try them
    in order and accept the first match.
    """
    msg = payload.get("data") or payload.get("message") or payload.get("event") or payload
    if not isinstance(msg, dict):
        return None

    from_number = (
        msg.get("from")
        or msg.get("from_number")
        or msg.get("sender")
        or msg.get("sender_number")
        or (msg.get("user") or {}).get("phone")
        or ""
    )
    body = msg.get("body") or msg.get("text") or msg.get("content") or ""

    raw_media = (
        msg.get("attachments")
        or msg.get("media")
        or msg.get("media_urls")
        or msg.get("attachment_urls")
        or []
    )
    media_urls: list[str] = []
    for m in raw_media:
        if isinstance(m, str):
            media_urls.append(m)
        elif isinstance(m, dict):
            url = m.get("url") or m.get("media_url") or m.get("href")
            if url:
                media_urls.append(url)

    if not from_number:
        return None
    return InboundMessage(from_number=str(from_number), body=str(body), media_urls=media_urls, raw=payload)


async def send_text(phone: str, body: str) -> None:
    s = get_settings()
    log_outbound(phone, body)
    async with httpx.AsyncClient(timeout=15.0) as c:
        r = await c.post(
            f"{s.photon_api_base}/v1/messages",
            headers={"Authorization": _auth_header(), "Content-Type": "application/json"},
            json={"to": phone, "from": s.photon_from_number, "body": body},
        )
        r.raise_for_status()


async def send_media(phone: str, body: str, media_url: str) -> None:
    s = get_settings()
    log_outbound(phone, body, media_url=media_url)
    async with httpx.AsyncClient(timeout=30.0) as c:
        r = await c.post(
            f"{s.photon_api_base}/v1/messages",
            headers={"Authorization": _auth_header(), "Content-Type": "application/json"},
            json={
                "to": phone,
                "from": s.photon_from_number,
                "body": body,
                "media_urls": [media_url],
            },
        )
        r.raise_for_status()


async def download_media(media_url: str) -> bytes:
    """Download media from a Photon-hosted URL using project Basic auth."""
    async with httpx.AsyncClient(timeout=30.0) as c:
        r = await c.get(media_url, headers={"Authorization": _auth_header()})
        r.raise_for_status()
        return r.content
