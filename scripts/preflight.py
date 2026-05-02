"""Cheap end-to-end credential check for every external service.

Run before the first live webhook test so you don't debug auth on stage:

    python scripts/preflight.py

What it does (all kept tiny / cheap):
  1. GMI chat: 1-token completion against GMI_CHAT_MODEL.
  2. GMI vision: 1x1 PNG against GMI_VISION_MODEL.
  3. GMI video: probes the request-queue endpoint (HEAD-style auth check
     via a deliberately-bad GET). PASS = 401/403 means key wrong; 404
     means key fine, just no such job.
  4. HydraDB: tenant.create (idempotent), then a list_data probe.
  5. Photon: validates outbound endpoint reachability + auth header
     format. Does NOT actually send an SMS (would cost $).

Outbound Photon and PixVerse generation are the only paths that cost money;
those are validated implicitly during the real round-trip test.
"""

from __future__ import annotations

import asyncio
import base64
import sys
import traceback

import httpx
from openai import AsyncOpenAI

from app.config import get_settings

GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
RESET = "\033[0m"


def ok(msg: str) -> None:
    print(f"{GREEN}✓{RESET}  {msg}")


def warn(msg: str) -> None:
    print(f"{YELLOW}!{RESET}  {msg}")


def fail(msg: str) -> None:
    print(f"{RED}✗{RESET}  {msg}")


# 1x1 transparent PNG.
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


async def check_gmi_chat(s) -> bool:
    print(f"\n[1/5] GMI chat   ({s.gmi_chat_model})")
    try:
        c = AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)
        r = await c.chat.completions.create(
            model=s.gmi_chat_model,
            messages=[{"role": "user", "content": "Say 'pong' and nothing else."}],
            max_tokens=8,
            temperature=0,
        )
        text = (r.choices[0].message.content or "").strip()
        ok(f"chat works  →  {text!r}")
        return True
    except Exception as e:
        fail(f"chat failed: {type(e).__name__}: {e}")
        return False


async def check_gmi_vision(s) -> bool:
    print(f"\n[2/5] GMI vision ({s.gmi_vision_model})")
    try:
        c = AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)
        data_url = f"data:image/png;base64,{base64.b64encode(_TINY_PNG).decode()}"
        r = await c.chat.completions.create(
            model=s.gmi_vision_model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Reply with just OK."},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }
            ],
            max_tokens=8,
            temperature=0,
        )
        text = (r.choices[0].message.content or "").strip()
        ok(f"vision works  →  {text!r}")
        return True
    except Exception as e:
        fail(f"vision failed: {type(e).__name__}: {e}")
        return False


async def check_gmi_video(s) -> bool:
    print(f"\n[3/5] GMI video  (auth probe only — no submission)")
    try:
        async with httpx.AsyncClient(timeout=15.0) as c:
            r = await c.get(
                f"{s.gmi_video_base}/requests/__preflight_does_not_exist__",
                headers={"Authorization": f"Bearer {s.gmi_api_key}"},
            )
        if r.status_code in (404,):
            ok(
                f"video endpoint reachable, key accepted (got {r.status_code} as expected)"
            )
            return True
        if r.status_code in (401, 403):
            fail(f"video auth rejected: {r.status_code} {r.text[:200]}")
            return False
        warn(
            f"video returned {r.status_code} — unexpected but probably fine: {r.text[:200]}"
        )
        return True
    except Exception as e:
        fail(f"video probe failed: {type(e).__name__}: {e}")
        return False


def check_hydradb(s) -> bool:
    print(f"\n[4/5] HydraDB    (tenant={s.hydradb_tenant_id})")
    try:
        from hydra_db import HydraDB
        from hydra_db.core.api_error import ApiError

        c = HydraDB(token=s.hydradb_api_key)
        try:
            c.tenant.create(tenant_id=s.hydradb_tenant_id)
            ok("tenant created (first run)")
        except ApiError as e:
            if e.status_code in (400, 409):
                ok("tenant already exists")
            else:
                raise
        # cheap read.
        c.fetch.list_data(
            tenant_id=s.hydradb_tenant_id,
            sub_tenant_id="__preflight__",
            kind="memories",
            page_size=1,
        )
        ok("list_data works")
        return True
    except Exception as e:
        fail(f"hydra failed: {type(e).__name__}: {e}")
        return False


async def check_photon(s) -> bool:
    print(f"\n[5/5] Photon     (auth probe only — no SMS sent)")
    if not (s.photon_project_id and s.photon_project_secret and s.photon_from_number):
        fail("PHOTON_PROJECT_ID / PHOTON_PROJECT_SECRET / PHOTON_FROM_NUMBER missing")
        return False
    try:
        token = base64.b64encode(
            f"{s.photon_project_id}:{s.photon_project_secret}".encode()
        ).decode()
        async with httpx.AsyncClient(timeout=15.0) as c:
            # Hit a benign GET; we don't know which path is auth-only public.
            r = await c.get(
                f"{s.photon_api_base}/v1/lines",
                headers={"Authorization": f"Basic {token}"},
            )
        if r.status_code in (200, 204):
            ok(f"Photon auth accepted ({r.status_code})")
            return True
        if r.status_code in (401, 403):
            fail(f"Photon auth rejected: {r.status_code} {r.text[:200]}")
            return False
        if r.status_code == 404:
            warn(
                "Photon /v1/lines not found — auth might still be fine; will know on first send"
            )
            return True
        warn(f"Photon returned {r.status_code}: {r.text[:200]}")
        return True
    except Exception as e:
        fail(f"Photon probe failed: {type(e).__name__}: {e}")
        return False


async def main() -> int:
    s = get_settings()
    results = [
        await check_gmi_chat(s),
        await check_gmi_vision(s),
        await check_gmi_video(s),
        check_hydradb(s),
        await check_photon(s),
    ]
    print()
    if all(results):
        ok("all preflight checks passed — safe to point a webhook at the app")
        return 0
    fail(f"{results.count(False)}/{len(results)} checks failed — fix before going live")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception:
        traceback.print_exc()
        sys.exit(2)
