"""GMI Cloud vision: fridge/pantry photo → structured pantry items."""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from openai import AsyncOpenAI

from .config import get_settings
from .demo_data import DEMO_PANTRY
from .logging_utils import log_event


VISION_SYSTEM = (
    "You are a kitchen inventory expert. Look at this fridge/pantry photo and "
    "return JSON only matching this schema, no prose:\n"
    '{ "items": [ { "name": str, "qty_estimate": str, '
    '"est_shelf_life_days": int, "freshness_score_0_to_10": int, "notes": str } ] }\n'
    "Be conservative on shelf life. If uncertain, lower the freshness_score."
)


RECEIPT_SYSTEM = (
    "You are reading a grocery receipt. Return JSON only:\n"
    '{ "items": [ { "name": str, "qty_estimate": str } ] }\n'
    "Rules:\n"
    "- name: clean human food name. Expand abbreviations (e.g. 'GV WHL MLK' -> "
    "'whole milk', 'TLPA FILT' -> 'tilapia fillet'). Lowercase, no SKU codes.\n"
    "- qty_estimate: what was bought (e.g. '1 gallon', '2 lb', '1 carton', '6 ct'). "
    "If unknown, use '1'.\n"
    "- skip non-food lines: tax, total, subtotal, discount, bag fee, deposits.\n"
    "- if the photo isn't a grocery receipt or you can't read it, return "
    '{ "items": [] }.'
)


def _client() -> AsyncOpenAI:
    s = get_settings()
    return AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)


def image_hash(image_bytes: bytes) -> str:
    return hashlib.sha256(image_bytes).hexdigest()


async def extract_pantry(image_bytes: bytes, mime: str = "image/jpeg") -> list[dict[str, Any]]:
    s = get_settings()

    if s.demo_mode and s.demo_fridge_hash and image_hash(image_bytes) == s.demo_fridge_hash:
        log_event("vision: DEMO_MODE cache hit on fridge hash")
        return list(DEMO_PANTRY)

    data_url = f"data:{mime};base64,{base64.b64encode(image_bytes).decode()}"
    resp = await _client().chat.completions.create(
        model=s.gmi_vision_model,
        messages=[
            {"role": "system", "content": VISION_SYSTEM},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Extract the pantry items as JSON."},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ],
        response_format={"type": "json_object"},
        temperature=0.1,
    )
    raw = resp.choices[0].message.content or "{}"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = json.loads(_extract_json_block(raw) or "{}")
    items = parsed.get("items") or []
    log_event(f"vision: extracted {len(items)} items")
    return items


async def extract_receipt(image_bytes: bytes, mime: str = "image/jpeg") -> list[dict[str, Any]]:
    """Receipt → list of {name, qty_estimate}. No freshness/shelf-life from vision —
    those come from the default shelf-life table since receipts don't show condition."""
    s = get_settings()
    if s.demo_mode and s.demo_fridge_hash and image_hash(image_bytes) == s.demo_fridge_hash:
        log_event("vision: DEMO_MODE cache hit on receipt hash")
        return [{"name": it["name"], "qty_estimate": it.get("qty_estimate", "1")} for it in DEMO_PANTRY]

    data_url = f"data:{mime};base64,{base64.b64encode(image_bytes).decode()}"
    resp = await _client().chat.completions.create(
        model=s.gmi_vision_model,
        messages=[
            {"role": "system", "content": RECEIPT_SYSTEM},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Extract the line items from this receipt as JSON."},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ],
        response_format={"type": "json_object"},
        temperature=0.0,
    )
    raw = resp.choices[0].message.content or "{}"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = json.loads(_extract_json_block(raw) or "{}")
    items = parsed.get("items") or []
    log_event(f"vision: receipt parsed -> {len(items)} items")
    return items


def _extract_json_block(text: str) -> str | None:
    """Last-ditch: pull the first {...} block if the model wrapped its JSON in prose."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    return text[start : end + 1]
