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


def _extract_json_block(text: str) -> str | None:
    """Last-ditch: pull the first {...} block if the model wrapped its JSON in prose."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    return text[start : end + 1]
