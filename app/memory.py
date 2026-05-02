"""HydraDB wrapper.

Storage model: one tenant per deployment (`HYDRADB_TENANT_ID`), one sub-tenant
per phone (so per-user data is naturally isolated). Every record is a
`MemoryItem` with `infer=False` (we control the text exactly) and a `kind`
discriminator stuffed into `document_metadata` JSON for filtered retrieval.

Source-id schemes:
  prefs::{phone}                    — single doc, upserted
  pantry::{phone}::{slug}           — one per item, upsert dedupes
  recipe::{phone}::{cooked_at_iso}  — one per cooked recipe
  conv::{phone}::{ts}::{role}       — append-only
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from hydra_db import HydraDB
from hydra_db.core.api_error import ApiError
from hydra_db.types.content_filter import ContentFilter
from hydra_db.types.memory_item import MemoryItem

from .config import get_settings
from .logging_utils import log_event


_client_singleton: HydraDB | None = None
_tenant_ready = False


def client() -> HydraDB:
    global _client_singleton
    if _client_singleton is None:
        _client_singleton = HydraDB(token=get_settings().hydradb_api_key)
    return _client_singleton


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


def _meta(kind: str, **extra: Any) -> str:
    return json.dumps({"kind": kind, **extra})


def _parse_meta(s: str | None) -> dict[str, Any]:
    if not s:
        return {}
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return {}


# ---------- pantry ----------

def upsert_pantry_items(phone: str, items: list[dict[str, Any]]) -> None:
    if not items:
        return
    _ensure_tenant()
    s = get_settings()
    now = datetime.now(timezone.utc)
    memories = []
    for it in items:
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        shelf = int(it.get("est_shelf_life_days") or 7)
        expiry = now + timedelta(days=shelf)
        meta = _meta(
            "pantry_item",
            name=name,
            qty=str(it.get("qty_estimate") or ""),
            freshness_score=int(it.get("freshness_score_0_to_10") or 5),
            est_shelf_life_days=shelf,
            added_at=now.isoformat(),
            est_expiry=expiry.isoformat(),
        )
        text = (
            f"Pantry item: {name} ({it.get('qty_estimate', '')}); "
            f"freshness {it.get('freshness_score_0_to_10', '?')}/10; "
            f"~{shelf}d shelf life; expires {expiry.date().isoformat()}."
        )
        memories.append(
            MemoryItem(
                source_id=f"pantry::{phone}::{_slug(name)}",
                title=f"Pantry: {name}",
                text=text,
                infer=False,
                document_metadata=meta,
            )
        )
    client().upload.add_memory(
        memories=memories,
        tenant_id=s.hydradb_tenant_id,
        sub_tenant_id=phone,
        upsert=True,
    )
    log_event(f"hydra: upserted {len(memories)} pantry items for {phone[-4:]}")


def get_pantry(phone: str) -> list[dict[str, Any]]:
    _ensure_tenant()
    s = get_settings()
    resp = client().fetch.list_data(
        tenant_id=s.hydradb_tenant_id,
        sub_tenant_id=phone,
        kind="memories",
        page_size=200,
    )
    out: list[dict[str, Any]] = []
    for src in getattr(resp, "sources", None) or getattr(resp, "memories", None) or []:
        meta = _parse_meta(getattr(src, "document_metadata", None))
        if meta.get("kind") != "pantry_item":
            continue
        out.append(meta)
    return out


# ---------- prefs ----------

def set_prefs(phone: str, *, allergies: list[str] | None = None,
              skill_level: str | None = None, dietary: list[str] | None = None) -> None:
    _ensure_tenant()
    s = get_settings()
    prefs = {
        "allergies": allergies or [],
        "skill_level": skill_level or "beginner",
        "dietary": dietary or [],
    }
    text = (
        f"User prefs — allergies: {', '.join(prefs['allergies']) or 'none'}; "
        f"skill: {prefs['skill_level']}; diet: {', '.join(prefs['dietary']) or 'omnivore'}."
    )
    client().upload.add_memory(
        memories=[
            MemoryItem(
                source_id=f"prefs::{phone}",
                title="User prefs",
                text=text,
                infer=False,
                document_metadata=_meta("prefs", **prefs),
            )
        ],
        tenant_id=s.hydradb_tenant_id,
        sub_tenant_id=phone,
        upsert=True,
    )


def get_prefs(phone: str) -> dict[str, Any]:
    _ensure_tenant()
    s = get_settings()
    resp = client().fetch.list_data(
        tenant_id=s.hydradb_tenant_id, sub_tenant_id=phone, kind="memories", page_size=200,
    )
    for src in getattr(resp, "sources", None) or getattr(resp, "memories", None) or []:
        meta = _parse_meta(getattr(src, "document_metadata", None))
        if meta.get("kind") == "prefs":
            return meta
    return {"allergies": [], "skill_level": "beginner", "dietary": []}


# ---------- recipes ----------

def add_recipe(phone: str, recipe: dict[str, Any], rating: int | None = None) -> None:
    _ensure_tenant()
    s = get_settings()
    cooked_at = datetime.now(timezone.utc).isoformat()
    text = f"Cooked: {recipe.get('name', 'unknown')} — {recipe.get('one_line_pitch', '')}"
    client().upload.add_memory(
        memories=[
            MemoryItem(
                source_id=f"recipe::{phone}::{cooked_at}",
                title=recipe.get("name", "recipe"),
                text=text,
                infer=False,
                document_metadata=_meta("recipe", recipe=recipe, cooked_at=cooked_at, rating=rating),
            )
        ],
        tenant_id=s.hydradb_tenant_id,
        sub_tenant_id=phone,
        upsert=True,
    )


def recent_recipes(phone: str, n: int = 5) -> list[dict[str, Any]]:
    _ensure_tenant()
    s = get_settings()
    resp = client().fetch.list_data(
        tenant_id=s.hydradb_tenant_id, sub_tenant_id=phone, kind="memories", page_size=200,
    )
    out: list[dict[str, Any]] = []
    for src in getattr(resp, "sources", None) or getattr(resp, "memories", None) or []:
        meta = _parse_meta(getattr(src, "document_metadata", None))
        if meta.get("kind") == "recipe":
            out.append(meta)
    out.sort(key=lambda m: m.get("cooked_at", ""), reverse=True)
    return out[:n]


# ---------- pantry-aware: who's expiring soon ----------

def all_user_phones() -> list[str]:
    """List every sub-tenant id under our tenant — i.e. every onboarded phone."""
    _ensure_tenant()
    s = get_settings()
    resp = client().tenant.get_sub_tenant_ids(tenant_id=s.hydradb_tenant_id)
    ids = getattr(resp, "sub_tenant_ids", None) or getattr(resp, "ids", None) or []
    return [str(i) for i in ids if i]


def expiring_soon(phone: str, within_days: int = 3) -> list[dict[str, Any]]:
    cutoff = datetime.now(timezone.utc) + timedelta(days=within_days)
    out: list[dict[str, Any]] = []
    for item in get_pantry(phone):
        try:
            exp = datetime.fromisoformat(item["est_expiry"])
        except (KeyError, ValueError):
            continue
        if exp <= cutoff:
            out.append(item)
    return out
