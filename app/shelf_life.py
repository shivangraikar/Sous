"""Shelf-life estimation.

Two paths:
  1. `batch_estimate(names)` — async LLM call that estimates shelf life for an
     arbitrary list of grocery item names in one shot. Receipts go through
     this, since 'GV WHL MLK 2%' or 'kimchi 16oz' won't match a static table.
  2. `shelf_life_days(name)` — fast static lookup, used as a fallback when
     the LLM call fails or skips an item.

Days are 'days from purchase before it spoils, assuming proper storage
(refrigerated for perishables, room temp for shelf-stable)'.
"""

from __future__ import annotations

import json
from typing import Any

from openai import AsyncOpenAI

from .config import get_settings
from .logging_utils import log_event


DEFAULT_DAYS = 14

# (keywords, days)
TABLE: list[tuple[tuple[str, ...], int]] = [
    # protein, fast spoiling
    (("chicken", "fish", "salmon", "tilapia", "cod", "shrimp", "scallop"), 2),
    (("beef", "pork", "lamb", "ground meat", "ground beef"), 4),
    (("turkey", "ham", "salami", "deli", "bacon", "sausage"), 5),
    # dairy
    (("milk", "cream", "half-and-half", "buttermilk"), 7),
    (("yogurt", "yoghurt", "sour cream", "cottage cheese"), 14),
    (("cheese", "cheddar", "mozzarella", "feta", "parmesan", "brie"), 21),
    (("butter", "ghee"), 60),
    (("egg", "eggs"), 21),
    # produce — leafy / berries / soft
    (("spinach", "lettuce", "kale", "arugula", "mixed greens", "salad mix"), 4),
    (("strawberr", "blueberr", "raspberr", "blackberr", "berries"), 5),
    (("tomato", "cucumber", "zucchini", "bell pepper", "pepper", "avocado", "mushroom"), 7),
    (("banana",), 5),
    (("apple", "orange", "lemon", "lime", "pear", "grape"), 14),
    (("carrot", "celery", "broccoli", "cauliflower", "cabbage"), 14),
    # produce — root / hardy
    (("potato", "onion", "garlic", "ginger", "sweet potato"), 30),
    # bread / bakery
    (("bread", "tortilla", "bun", "bagel", "wrap", "pita"), 7),
    # pantry / dry
    (("pasta", "rice", "flour", "sugar", "salt", "oats", "cereal"), 365),
    (("canned", "beans", "soup", "tuna", "chickpea"), 365),
    # condiments / oils
    (("oil", "vinegar"), 365),
    (("sauce", "ketchup", "mustard", "mayo", "ranch", "salsa", "dressing", "syrup", "jam", "jelly"), 180),
    # frozen — assume kept frozen
    (("frozen",), 90),
]


def shelf_life_days(name: str) -> int:
    n = (name or "").lower()
    if not n:
        return DEFAULT_DAYS
    for keys, days in TABLE:
        if any(k in n for k in keys):
            return days
    return DEFAULT_DAYS


_BATCH_SYSTEM = (
    "You are a food-safety expert. For each grocery item, estimate the number "
    "of days from purchase before it spoils, assuming PROPER STORAGE "
    "(refrigerated for perishables, frozen if labeled frozen, room temp for "
    "shelf-stable). Be conservative — when in doubt, err shorter. Return JSON "
    "only:\n"
    '{ "estimates": [ { "name": <string, exactly as provided>, "days": <int> } ] }\n'
    "Include every item from the input. No prose."
)


async def batch_estimate(names: list[str]) -> dict[str, int]:
    """One LLM call per receipt. Returns {name: days}. Names not in the
    response fall back to `shelf_life_days(name)` at the call site."""
    if not names:
        return {}
    s = get_settings()
    client = AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)
    user = "Items:\n" + "\n".join(f"- {n}" for n in names)
    try:
        resp = await client.chat.completions.create(
            model=s.gmi_chat_model,
            messages=[
                {"role": "system", "content": _BATCH_SYSTEM},
                {"role": "user", "content": user},
            ],
            response_format={"type": "json_object"},
            temperature=0.1,
            max_tokens=1500,
        )
        raw = resp.choices[0].message.content or "{}"
        parsed = json.loads(raw)
        out: dict[str, int] = {}
        for est in parsed.get("estimates") or []:
            n = str(est.get("name") or "").strip()
            try:
                d = int(est.get("days"))
            except (TypeError, ValueError):
                continue
            if n and 1 <= d <= 1000:
                out[n] = d
        log_event(f"shelf_life: LLM estimated {len(out)}/{len(names)} items")
        return out
    except Exception as e:
        log_event(f"shelf_life batch_estimate failed: {e!r}")
        return {}
