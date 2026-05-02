"""Recipe suggestion: build prompt with HydraDB-retrieved context, parse JSON."""

from __future__ import annotations

import json
from typing import Any

from openai import AsyncOpenAI

from . import memory
from .config import get_settings
from .logging_utils import log_event


SYSTEM = (
    "You are Sous, a warm, concise AI sous chef. Given the user's current pantry "
    "(with freshness scores and expiry dates), dietary prefs, skill level, and "
    "recent cooked recipes, suggest exactly 3 recipes. Prioritize items with "
    "freshness_score ≤ 4. Return JSON only:\n"
    '{ "recipes": [ { "name": str, "time_min": int, "difficulty": str, '
    '"key_ingredients_used": [str], "one_line_pitch": str, "full_steps": [str] } ] }\n'
    "Tone: friendly, mobile-formatted (short lines, emoji ok)."
)


def _client() -> AsyncOpenAI:
    s = get_settings()
    return AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)


def _summarize_pantry(items: list[dict[str, Any]]) -> str:
    if not items:
        return "(empty)"
    rows = []
    for it in sorted(items, key=lambda x: x.get("freshness_score", 5)):
        rows.append(
            f"- {it.get('name')} ({it.get('qty', '')}); "
            f"freshness {it.get('freshness_score', '?')}/10; "
            f"expires {it.get('est_expiry', '')[:10]}"
        )
    return "\n".join(rows)


def _summarize_recent(rs: list[dict[str, Any]]) -> str:
    if not rs:
        return "(none yet)"
    return "; ".join(r.get("recipe", {}).get("name", "?") for r in rs)


async def suggest(phone: str) -> list[dict[str, Any]]:
    pantry = memory.get_pantry(phone)
    prefs = memory.get_prefs(phone)
    recents = memory.recent_recipes(phone, n=5)

    user_msg = (
        f"PANTRY:\n{_summarize_pantry(pantry)}\n\n"
        f"PREFS — allergies: {', '.join(prefs.get('allergies', [])) or 'none'}; "
        f"skill: {prefs.get('skill_level', 'beginner')}; "
        f"diet: {', '.join(prefs.get('dietary', [])) or 'omnivore'}.\n\n"
        f"RECENT: {_summarize_recent(recents)}\n\n"
        "Suggest 3 recipes now."
    )
    s = get_settings()
    resp = await _client().chat.completions.create(
        model=s.gmi_chat_model,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        response_format={"type": "json_object"},
        temperature=0.7,
    )
    raw = resp.choices[0].message.content or "{}"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = {}
    recipes = parsed.get("recipes") or []
    log_event(f"recipes: {len(recipes)} suggested for {phone[-4:]}")
    return recipes[:3]


def format_suggestions(recipes: list[dict[str, Any]]) -> str:
    if not recipes:
        return "Hmm, I couldn't put together 3 ideas — try another fridge photo?"
    lines = ["Here's what I'd cook:"]
    for i, r in enumerate(recipes, 1):
        time = r.get("time_min", "?")
        lines.append(f"{i}) {r.get('name', '?')} · {time} min")
        lines.append(f"   {r.get('one_line_pitch', '')}")
    lines.append("\nReply 1, 2, or 3 to pick.")
    return "\n".join(lines)


def format_recipe(recipe: dict[str, Any]) -> str:
    steps = recipe.get("full_steps") or []
    out = [f"🍳 {recipe.get('name', '')}", ""]
    for i, step in enumerate(steps, 1):
        out.append(f"{i}. {step}")
    out.append("\nText 'next step' or ask anything (temp, swaps, timing).")
    return "\n".join(out)
