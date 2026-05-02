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
    "(sorted by urgency — items tagged 🔴 USE FIRST are going off in ≤3 days, 🟡 "
    "in ≤7 days), dietary prefs, skill level, and recent cooked recipes, suggest "
    "exactly 3 recipes. AT LEAST TWO of the three suggestions MUST use a 🔴 item "
    "as a key ingredient if any 🔴 items exist. Return JSON only:\n"
    '{ "recipes": [ { "name": str, "time_min": int, "difficulty": str, '
    '"key_ingredients_used": [str], "one_line_pitch": str, "full_steps": [str] } ] }\n'
    "Tone: friendly, mobile-formatted (short lines, emoji ok). Respect allergies "
    "and dietary prefs strictly — never include them as ingredients."
)


def _client() -> AsyncOpenAI:
    s = get_settings()
    return AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)


def _summarize_pantry(items: list[dict[str, Any]]) -> str:
    if not items:
        return "(empty)"
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)

    def days_left(it: dict[str, Any]) -> float:
        try:
            return (datetime.fromisoformat(it.get("est_expiry", "")) - now).total_seconds() / 86400
        except (ValueError, TypeError):
            return 999.0

    rows = []
    for it in sorted(items, key=days_left):
        d = days_left(it)
        tag = "🔴 USE FIRST" if d <= 3 else ("🟡" if d <= 7 else "  ")
        rows.append(
            f"{tag} {it.get('name')} ({it.get('qty', '')}); "
            f"~{int(max(0, d))}d left; expires {it.get('est_expiry', '')[:10]}"
        )
    return "\n".join(rows)


def _summarize_recent(rs: list[dict[str, Any]]) -> str:
    if not rs:
        return "(none yet)"
    return "; ".join(r.get("recipe", {}).get("name", "?") for r in rs)


async def suggest(phone: str) -> list[dict[str, Any]]:
    import asyncio as _asyncio
    pantry, prefs, recents, ctx = await _asyncio.gather(
        memory.get_pantry(phone),
        memory.get_prefs(phone),
        memory.recent_recipes(phone, n=5),
        memory.load_context(phone),
    )

    user_msg = (
        f"PANTRY:\n{_summarize_pantry(pantry)}\n\n"
        f"PREFS — allergies: {', '.join(prefs.get('allergies', [])) or 'none'}; "
        f"skill: {prefs.get('skill_level', 'beginner')}; "
        f"diet: {', '.join(prefs.get('dietary', [])) or 'omnivore'}.\n\n"
        f"RECENT: {_summarize_recent(recents)}\n\n"
        f"{ctx}\n\n"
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

    # Annotate each recipe with which expiring items it uses, so the
    # formatter can surface "uses 🔴 spinach (~3d left)" inline.
    _annotate_expiring(recipes, pantry)
    log_event(f"recipes: {len(recipes)} suggested for {phone[-4:]}")
    return recipes[:3]


def _annotate_expiring(recipes: list[dict[str, Any]], pantry: list[dict[str, Any]]) -> None:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)

    def days_left(it: dict[str, Any]) -> float:
        try:
            return (datetime.fromisoformat(it.get("est_expiry", "")) - now).total_seconds() / 86400
        except (ValueError, TypeError):
            return 999.0

    pantry_by_name = {str(p.get("name", "")).lower(): p for p in pantry}
    for r in recipes:
        used: list[dict[str, Any]] = []
        for ing in r.get("key_ingredients_used") or []:
            ing_lc = str(ing).lower()
            # Match either direction: pantry name in ingredient string, or vice versa.
            for name_lc, item in pantry_by_name.items():
                if name_lc and (name_lc in ing_lc or ing_lc in name_lc):
                    d = days_left(item)
                    if d <= 7:
                        used.append({
                            "name": item.get("name"),
                            "days_left": int(max(0, round(d))),
                            "est_expiry": item.get("est_expiry", "")[:10],
                            "last_purchased_at": item.get("last_purchased_at", "")[:10],
                            "urgent": d <= 3,
                        })
                    break
        # Dedupe by name.
        seen = set()
        r["expiring_used"] = [u for u in used if not (u["name"] in seen or seen.add(u["name"]))]


def format_suggestions(recipes: list[dict[str, Any]]) -> str:
    if not recipes:
        return "Hmm, I couldn't put together 3 ideas — try another receipt?"

    # Lead with a "use first" summary if any recipe targets urgent items.
    urgent_pool: dict[str, dict[str, Any]] = {}
    for r in recipes:
        for u in r.get("expiring_used") or []:
            if u.get("urgent"):
                urgent_pool[u["name"]] = u
    lines: list[str] = []
    if urgent_pool:
        urgents = ", ".join(
            f"{u['name']} (~{u['days_left']}d left"
            + (f", bought {u['last_purchased_at']}" if u.get("last_purchased_at") else "")
            + ")"
            for u in urgent_pool.values()
        )
        lines.append(f"⚠️ Use soon: {urgents}\n")

    lines.append("Here's what I'd cook:")
    for i, r in enumerate(recipes, 1):
        time = r.get("time_min", "?")
        lines.append(f"{i}) {r.get('name', '?')} · {time} min")
        lines.append(f"   {r.get('one_line_pitch', '')}")
        used = r.get("expiring_used") or []
        if used:
            tags = ", ".join(
                f"{'🔴' if u['urgent'] else '🟡'} {u['name']} (~{u['days_left']}d)"
                for u in used
            )
            lines.append(f"   uses: {tags}")
    lines.append("\nReply 1, 2, or 3 to pick.")
    return "\n".join(lines)


def format_recipe(recipe: dict[str, Any]) -> str:
    steps = recipe.get("full_steps") or []
    out = [f"🍳 {recipe.get('name', '')}", ""]
    for i, step in enumerate(steps, 1):
        out.append(f"{i}. {step}")
    out.append("\nText 'next step' or ask anything (temp, swaps, timing).")
    return "\n".join(out)
