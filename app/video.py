"""PixVerse video generation via GMI Cloud's request-queue API.

POST  {GMI_VIDEO_BASE}/requests           -> { request_id }
GET   {GMI_VIDEO_BASE}/requests/{id}      -> { status, outcome: { video_url } }

Auth: Authorization: Bearer GMI_API_KEY.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from .config import get_settings
from .demo_data import DEMO_SHOWCASE_RECIPE
from .logging_utils import log_event


_DONE = {"success", "finished", "completed"}
_FAIL = {"failed", "error", "cancelled"}


def beauty_shot_prompt(recipe_name: str) -> str:
    return (
        f"Cinematic beauty shot of {recipe_name}, plated on a warm modern kitchen "
        "counter, golden-hour light, photorealistic, shallow depth of field, "
        "food photography, slow push-in, 4k."
    )


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {get_settings().gmi_api_key}",
        "Content-Type": "application/json",
    }


async def submit(prompt: str) -> str:
    s = get_settings()
    body = {
        "model": s.pixverse_model_id,
        "payload": {
            "prompt": prompt,
            "negative_prompt": "blurry, low quality, distorted, text, watermark",
            "duration": str(s.pixverse_duration_seconds),  # enum: "5" | "8" | "10"
            "aspect_ratio": s.pixverse_aspect_ratio,
            "quality": "1080p",
            "style": "none",
            "thinking_type": "auto",
            "generate_audio_switch": False,
            "generate_multi_clip_switch": False,
        },
    }
    async with httpx.AsyncClient(timeout=30.0) as c:
        r = await c.post(f"{s.gmi_video_base}/requests", headers=_headers(), json=body)
        r.raise_for_status()
        data = r.json()
    request_id = (
        data.get("request_id")
        or data.get("requestId")
        or (data.get("data") or {}).get("request_id")
        or data.get("id")
    )
    if not request_id:
        raise RuntimeError(f"video submit returned no request id: {data!r}")
    log_event(f"video: submitted request {request_id}")
    return str(request_id)


async def wait_for(request_id: str, *, timeout_s: int = 180, poll_s: float = 3.0) -> str:
    s = get_settings()
    url = f"{s.gmi_video_base}/requests/{request_id}"
    deadline = asyncio.get_event_loop().time() + timeout_s
    async with httpx.AsyncClient(timeout=20.0) as c:
        while True:
            r = await c.get(url, headers=_headers())
            r.raise_for_status()
            data = r.json()
            status = str(data.get("status") or (data.get("data") or {}).get("status") or "").lower()
            if status in _DONE:
                outcome = data.get("outcome") or (data.get("data") or {}).get("outcome") or {}
                video_url = outcome.get("video_url") or outcome.get("videoUrl")
                if not video_url:
                    media = outcome.get("media_urls") or outcome.get("mediaUrls") or []
                    if media and isinstance(media[0], dict):
                        video_url = media[0].get("url")
                    elif media and isinstance(media[0], str):
                        video_url = media[0]
                if not video_url:
                    raise RuntimeError(f"video succeeded but no url: {data!r}")
                log_event(f"video: ready {request_id}")
                return str(video_url)
            if status in _FAIL:
                raise RuntimeError(f"video generation failed: {data!r}")
            if asyncio.get_event_loop().time() >= deadline:
                raise TimeoutError(f"video {request_id} not ready after {timeout_s}s")
            await asyncio.sleep(poll_s)


async def generate_for_recipe(recipe: dict[str, Any]) -> str:
    s = get_settings()
    name = recipe.get("name", "the dish")

    if s.demo_mode and s.demo_video_url and name == DEMO_SHOWCASE_RECIPE["name"]:
        log_event("video: DEMO_MODE shortcut, returning cached url")
        return s.demo_video_url

    rid = await submit(beauty_shot_prompt(name))
    return await wait_for(rid)
