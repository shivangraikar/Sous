"""Intent routing via GMI Cloud function calling.

Cheap shortcuts (regex) handle the dead-obvious cases — picking a number,
matcha easter egg — without burning an LLM call. Everything else goes through
function calling so the LLM can pick from a fixed action set.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from openai import AsyncOpenAI

from .config import get_settings


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "intake_pantry_photo",
            "description": "Tell the user to send a photo of their grocery receipt so we can stock their pantry.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_purchase",
            "description": "User said they bought specific items (without sending a receipt photo). Use this to record the purchase so we can track expiry from today.",
            "parameters": {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "qty_estimate": {"type": "string"},
                            },
                            "required": ["name"],
                        },
                    }
                },
                "required": ["items"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_consumed",
            "description": "User used up or threw out specific pantry items. Remove them from the pantry.",
            "parameters": {
                "type": "object",
                "properties": {
                    "items": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["items"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "whats_expiring",
            "description": "User asked what's about to go bad / expire soon.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "suggest_recipes",
            "description": "User wants recipe ideas based on what's in their pantry.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pick_recipe",
            "description": "User picked a numbered recipe from the previous suggestion list.",
            "parameters": {
                "type": "object",
                "properties": {"index": {"type": "integer", "minimum": 1, "maximum": 3}},
                "required": ["index"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cooking_assist",
            "description": "User is asking a cooking question (next step, temperature, swap, timing).",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "log_rating",
            "description": "User is rating a recipe they cooked.",
            "parameters": {
                "type": "object",
                "properties": {
                    "recipe_name": {"type": "string"},
                    "rating": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["rating"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "easter_egg_matcha",
            "description": "User mentioned matcha — fire the matcha easter egg.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_prefs",
            "description": "User shared dietary prefs, allergies, or skill level.",
            "parameters": {
                "type": "object",
                "properties": {
                    "allergies": {"type": "array", "items": {"type": "string"}},
                    "dietary": {"type": "array", "items": {"type": "string"}},
                    "skill_level": {"type": "string", "enum": ["beginner", "intermediate", "advanced"]},
                },
                "required": [],
            },
        },
    },
]


SYSTEM = (
    "You route user messages for Sous, an SMS sous chef. Pick exactly one tool. "
    "If the user is asking what to cook, use suggest_recipes. If they answered "
    "with just a number 1-3 in context of an earlier list, use pick_recipe. "
    "If they're asking how/when/what-temp during cooking, use cooking_assist. "
    "If they share allergies or dietary info, use set_prefs. Never reply in prose."
)


@dataclass
class Intent:
    tool: str
    args: dict[str, Any]


_PICK_RE = re.compile(r"^\s*([123])\s*[).!]?\s*$")
_MATCHA_RE = re.compile(r"\bmatcha\b", re.IGNORECASE)
_COOK_INTENT_RE = re.compile(
    r"\b(cook|make|recipe|recipes|dinner|lunch|breakfast|hungry|what should i)\b",
    re.IGNORECASE,
)
_EXPIRING_RE = re.compile(
    r"\b(expir|going (off|bad)|going to go|use (up|first)|spoil|about to go)\b",
    re.IGNORECASE,
)


def _client() -> AsyncOpenAI:
    s = get_settings()
    return AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)


async def classify(body: str, has_active_suggestions: bool) -> Intent:
    if _MATCHA_RE.search(body):
        return Intent("easter_egg_matcha", {})
    if has_active_suggestions:
        m = _PICK_RE.match(body)
        if m:
            return Intent("pick_recipe", {"index": int(m.group(1))})
    if _EXPIRING_RE.search(body):
        return Intent("whats_expiring", {})
    if _COOK_INTENT_RE.search(body):
        return Intent("suggest_recipes", {})

    s = get_settings()
    resp = await _client().chat.completions.create(
        model=s.gmi_chat_model,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": body},
        ],
        tools=TOOLS,
        tool_choice="required",
        temperature=0.0,
    )
    msg = resp.choices[0].message
    calls = msg.tool_calls or []
    if not calls:
        return Intent("cooking_assist", {"question": body})
    call = calls[0]
    try:
        args = json.loads(call.function.arguments or "{}")
    except json.JSONDecodeError:
        args = {}
    return Intent(call.function.name, args)
