"""Messaging shim.

Outbound goes through the local Spectrum-TS Node sidecar (`bridge/`) instead
of Photon REST, because Photon's iMessage send/receive is SDK-only. The
sidecar is also the source of inbound: it streams from Photon and POSTs each
message to /webhooks/photon-inbound in a stable shape:

    { "from": "<sender_id>", "body": "<text>", "media": [
        { "name": "...", "mime": "image/jpeg", "b64": "<base64>" } ] }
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
    media_blobs: list[tuple[bytes, str]] = field(default_factory=list)  # (bytes, mime)
    raw: dict[str, Any] = field(default_factory=dict)


def parse_inbound(payload: dict[str, Any]) -> InboundMessage | None:
    """Bridge always POSTs the canonical shape; tolerate a couple variants too."""
    msg = payload.get("data") or payload.get("message") or payload
    if not isinstance(msg, dict):
        return None

    from_number = (
        msg.get("from")
        or msg.get("from_number")
        or msg.get("sender")
        or (msg.get("user") or {}).get("phone")
        or ""
    )
    body = msg.get("body") or msg.get("text") or msg.get("content") or ""

    blobs: list[tuple[bytes, str]] = []
    urls: list[str] = []
    for m in msg.get("media") or msg.get("attachments") or []:
        if isinstance(m, dict) and m.get("b64"):
            try:
                blobs.append((base64.b64decode(m["b64"]), m.get("mime") or "image/jpeg"))
            except Exception:
                pass
        elif isinstance(m, dict) and m.get("url"):
            urls.append(m["url"])
        elif isinstance(m, str):
            urls.append(m)

    if not from_number:
        return None
    return InboundMessage(
        from_number=str(from_number),
        body=str(body),
        media_urls=urls,
        media_blobs=blobs,
        raw=payload,
    )


async def send_text(phone: str, body: str) -> None:
    log_outbound(phone, body)
    s = get_settings()
    async with httpx.AsyncClient(timeout=15.0) as c:
        r = await c.post(f"{s.bridge_url}/send", json={"to": phone, "body": body})
        r.raise_for_status()


async def send_media(phone: str, body: str, media_url: str) -> None:
    log_outbound(phone, body, media_url=media_url)
    s = get_settings()
    async with httpx.AsyncClient(timeout=30.0) as c:
        r = await c.post(
            f"{s.bridge_url}/send_media",
            json={"to": phone, "body": body, "media_url": media_url},
        )
        r.raise_for_status()


async def download_media(media_url: str) -> bytes:
    """Plain HTTP fetch — used only when an inbound carries a URL instead of bytes."""
    async with httpx.AsyncClient(timeout=30.0) as c:
        r = await c.get(media_url)
        r.raise_for_status()
        return r.content
