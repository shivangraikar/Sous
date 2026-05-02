"""HydraDB wrapper.

Storage model: one tenant per deployment, one sub-tenant per phone.

Read path: HydraDB's `list_data(kind="memories")` returns shallow records
(memory_id only — `memory_content` stays empty for `infer=False` writes).
The actual stored text comes back via `fetch.content(source_id=...)`. So
reads are two-phase: list source_ids, then fan out fetch.content calls in
parallel via AsyncHydraDB.

Every record is one MemoryItem whose `text` is a one-line JSON object with a
`kind` discriminator. The JSON IS the metadata.

source_id schemes (also used for HydraDB-side upsert dedupe):
  prefs::{phone}                           — single doc
  pantry::{phone}::{slug}                  — one per item
  recipe::{phone}::{cooked_at_iso}         — one per cooked recipe
  turn::{phone}::{ts}::{role}              — append-only conversation turns
  summary::{phone}::{ts}                   — rolling session summaries
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from hydra_db import AsyncHydraDB, HydraDB
from hydra_db.core.api_error import ApiError
from hydra_db.types.memory_item import MemoryItem

from .config import get_settings
from .logging_utils import log_event


_client: HydraDB | None = None
_aclient: AsyncHydraDB | None = None
_tenant_ready = False


def client() -> HydraDB:
    global _client
    if _client is None:
        _client = HydraDB(token=get_settings().hydradb_api_key)
    return _client


def aclient() -> AsyncHydraDB:
    global _aclient
    if _aclient is None:
        _aclient = AsyncHydraDB(token=get_settings().hydradb_api_key)
    return _aclient


def _ensure_tenant() -> None:
    global _tenant_ready
    if _tenant_ready:
        return
    s = get_settings()
    try:
        client().tenant.create(tenant_id=s.hydradb_tenant_id)
        log_event(f"hydra: tenant created {s.hydradb_tenant_id}")
    except ApiError as e:
        if e.status_code not in (409, 400):
            raise
    _tenant_ready = True


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "x"


def _encode(kind: str, **fields: Any) -> str:
    return json.dumps({"kind": kind, **fields}, separators=(",", ":"))


def _decode(content: str | None) -> dict[str, Any]:
    if not content:
        return {}
    s = content.strip()
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        v = json.loads(s[start : end + 1])
        return v if isinstance(v, dict) else {}
    except json.JSONDecodeError:
        return {}


def _add(phone: str, source_id: str, title: str, payload: str) -> None:
    _ensure_tenant()
    s = get_settings()
    client().upload.add_memory(
        memories=[
            MemoryItem(source_id=source_id, title=title, text=payload, infer=False)
        ],
        tenant_id=s.hydradb_tenant_id,
        sub_tenant_id=phone,
        upsert=True,
    )


# ---------- two-phase read ----------

async def _load_records(phone: str, prefix: str | None = None) -> list[dict[str, Any]]:
    """List source_ids under this phone (optionally filtered by prefix), then
    fetch content in parallel and decode each as JSON."""
    _ensure_tenant()
    s = get_settings()
    listing = client().fetch.list_data(
        tenant_id=s.hydradb_tenant_id, sub_tenant_id=phone,
        kind="memories", page_size=100,
    )
    mems = list(getattr(listing, "user_memories", None) or [])
    ids = [m.memory_id for m in mems if (not prefix or m.memory_id.startswith(prefix))]
    if not ids:
        return []

    async def fetch_one(sid: str) -> dict[str, Any]:
        try:
            r = await aclient().fetch.content(
                tenant_id=s.hydradb_tenant_id, sub_tenant_id=phone,
                source_id=sid, mode="content",
            )
            return _decode(r.content)
        except Exception as e:
            log_event(f"hydra fetch.content({sid}) failed: {e!r}")
            return {}

    results = await asyncio.gather(*(fetch_one(sid) for sid in ids))
    return [r for r in results if r]


# ---------- pantry ----------

def upsert_pantry_items(phone: str, items: list[dict[str, Any]],
                        *, source: str = "fridge") -> None:
    """source ∈ {'fridge', 'receipt', 'manual_purchase'}.
    Receipts and manual purchases set last_purchased_at=now and reset est_expiry
    forward; fridge sightings just refresh visual freshness without claiming the
    user just bought it. Shelf life uses vision's estimate, falling back to the
    default per-category table."""
    if not items:
        return
    from .shelf_life import shelf_life_days
    _ensure_tenant()
    s = get_settings()
    now = datetime.now(timezone.utc)
    fresh_purchase = source in {"receipt", "manual_purchase"}
    memories = []
    for it in items:
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        shelf = int(it.get("est_shelf_life_days") or 0) or shelf_life_days(name)
        expiry = now + timedelta(days=shelf)
        payload = _encode(
            "pantry_item",
            name=name,
            qty=str(it.get("qty_estimate") or ""),
            freshness_score=int(it.get("freshness_score_0_to_10") or 9 if fresh_purchase else 5),
            est_shelf_life_days=shelf,
            added_at=now.isoformat(),
            last_purchased_at=now.isoformat() if fresh_purchase else "",
            est_expiry=expiry.isoformat(),
            source=source,
        )
        memories.append(
            MemoryItem(
                source_id=f"pantry::{phone}::{_slug(name)}",
                title=f"Pantry: {name}",
                text=payload,
                infer=False,
            )
        )
    client().upload.add_memory(
        memories=memories,
        tenant_id=s.hydradb_tenant_id,
        sub_tenant_id=phone,
        upsert=True,
    )
    log_event(f"hydra: upserted {len(memories)} pantry items ({source}) for {phone[-4:]}")


def mark_consumed(phone: str, names: list[str]) -> int:
    """Delete pantry items whose slug matches any of the supplied names.
    Returns count actually removed."""
    if not names:
        return 0
    _ensure_tenant()
    s = get_settings()
    removed = 0
    for n in names:
        sid = f"pantry::{phone}::{_slug(n)}"
        try:
            client().upload.delete_memory(
                tenant_id=s.hydradb_tenant_id, sub_tenant_id=phone, memory_id=sid,
            )
            removed += 1
        except Exception as e:
            log_event(f"mark_consumed: {sid} -> {e!r}")
    log_event(f"hydra: marked {removed}/{len(names)} consumed for {phone[-4:]}")
    return removed


async def get_pantry(phone: str) -> list[dict[str, Any]]:
    recs = await _load_records(phone, prefix="pantry::")
    return [r for r in recs if r.get("kind") == "pantry_item"]


# ---------- prefs ----------

def set_prefs(phone: str, *, allergies: list[str] | None = None,
              skill_level: str | None = None, dietary: list[str] | None = None) -> None:
    payload = _encode(
        "prefs",
        allergies=allergies or [],
        skill_level=skill_level or "beginner",
        dietary=dietary or [],
    )
    _add(phone, f"prefs::{phone}", "User prefs", payload)


async def get_prefs(phone: str) -> dict[str, Any]:
    recs = await _load_records(phone, prefix="prefs::")
    for r in recs:
        if r.get("kind") == "prefs":
            return r
    return {"allergies": [], "skill_level": "beginner", "dietary": []}


# ---------- recipes ----------

def add_recipe(phone: str, recipe: dict[str, Any], rating: int | None = None) -> None:
    cooked_at = datetime.now(timezone.utc).isoformat()
    payload = _encode("recipe", recipe=recipe, cooked_at=cooked_at, rating=rating)
    _add(phone, f"recipe::{phone}::{cooked_at}", recipe.get("name", "recipe"), payload)


async def recent_recipes(phone: str, n: int = 5) -> list[dict[str, Any]]:
    recs = await _load_records(phone, prefix="recipe::")
    out = [r for r in recs if r.get("kind") == "recipe"]
    out.sort(key=lambda m: m.get("cooked_at", ""), reverse=True)
    return out[:n]


# ---------- conversation turns ----------

def record_turn(phone: str, role: str, body: str, kind: str = "conv_turn",
                extra: dict[str, Any] | None = None) -> None:
    """Append one conversation turn. role ∈ {'user','assistant','system'}.
    Use kind='image_summary' for vision-extracted snapshots so they're easy
    to surface separately."""
    if not body.strip():
        return
    ts = f"{time.time():.6f}"
    payload = _encode(
        kind,
        role=role,
        body=body[:2000],
        ts=ts,
        **(extra or {}),
    )
    _add(phone, f"turn::{phone}::{ts}::{role}", f"{role} @ {ts}", payload)


async def recent_turns(phone: str, n: int = 30) -> list[dict[str, Any]]:
    recs = await _load_records(phone, prefix="turn::")
    turns = [r for r in recs if r.get("kind") in ("conv_turn", "image_summary")]
    turns.sort(key=lambda m: m.get("ts", ""))
    return turns[-n:]


# ---------- session summaries ----------

def add_summary(phone: str, summary: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    payload = _encode("session_summary", summary=summary, created_at=ts)
    _add(phone, f"summary::{phone}::{ts}", "Session summary", payload)


async def all_summaries(phone: str) -> list[dict[str, Any]]:
    recs = await _load_records(phone, prefix="summary::")
    out = [r for r in recs if r.get("kind") == "session_summary"]
    out.sort(key=lambda m: m.get("created_at", ""))
    return out


async def load_context(phone: str) -> str:
    """One-shot string the LLM sees on every turn: prior summaries +
    recent unsummarized turns. Cheap to inject into a system prompt."""
    summaries, turns = await asyncio.gather(all_summaries(phone), recent_turns(phone, n=20))
    parts: list[str] = []
    if summaries:
        parts.append("PRIOR SESSIONS:")
        for s in summaries[-5:]:  # cap to avoid runaway prompt
            parts.append(f"  - {s.get('summary', '')}")
    if turns:
        parts.append("\nRECENT TURNS:")
        for t in turns:
            tag = "📷" if t.get("kind") == "image_summary" else t.get("role", "?")[:1].upper()
            parts.append(f"  [{tag}] {t.get('body', '')}")
    return "\n".join(parts) if parts else ""


# ---------- pantry-aware: who's expiring soon ----------

def all_user_phones() -> list[str]:
    _ensure_tenant()
    s = get_settings()
    resp = client().tenant.get_sub_tenant_ids(tenant_id=s.hydradb_tenant_id)
    ids = getattr(resp, "sub_tenant_ids", None) or getattr(resp, "ids", None) or []
    return [str(i) for i in ids if i]


async def expiring_soon(phone: str, within_days: int = 3) -> list[dict[str, Any]]:
    cutoff = datetime.now(timezone.utc) + timedelta(days=within_days)
    out: list[dict[str, Any]] = []
    for item in await get_pantry(phone):
        try:
            exp = datetime.fromisoformat(item["est_expiry"])
        except (KeyError, ValueError):
            continue
        if exp <= cutoff:
            out.append(item)
    return out
