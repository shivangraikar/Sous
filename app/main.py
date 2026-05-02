from __future__ import annotations

from fastapi import BackgroundTasks, FastAPI, Request

from . import memory, messaging, state, vision
from .config import get_settings
from .logging_utils import log_event, log_inbound, setup_logging


setup_logging(get_settings().log_level)
app = FastAPI(title="Sous", version="0.2.0")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhooks/photon-inbound")
async def photon_inbound(request: Request, bg: BackgroundTasks) -> dict[str, str]:
    payload = await request.json()
    msg = messaging.parse_inbound(payload)
    if msg is None:
        log_event(f"unparseable webhook: {payload!r}")
        return {"status": "ignored"}
    log_inbound(msg.from_number, msg.body, len(msg.media_urls))
    bg.add_task(_handle, msg)
    return {"status": "accepted"}


async def _handle(msg: messaging.InboundMessage) -> None:
    st = state.get(msg.from_number)

    if msg.media_urls:
        await messaging.send_text(msg.from_number, "👀 looking at your fridge...")
        await _ingest_photos(msg)
        st.stage = state.Stage.ONBOARDED
        return

    if st.stage is state.Stage.NEW:
        st.stage = state.Stage.ONBOARDED
        await messaging.send_text(
            msg.from_number,
            "👋 I'm Sous, your pocket sous chef. Snap a photo of your fridge or pantry "
            "and I'll suggest things to cook. Tell me about allergies or diet anytime.",
        )
        return

    # Milestone 3 will replace this with intent routing.
    await messaging.send_text(msg.from_number, f"echo: {msg.body}")


async def _ingest_photos(msg: messaging.InboundMessage) -> None:
    all_items: list[dict] = []
    for url in msg.media_urls:
        try:
            blob = await messaging.download_media(url)
            items = await vision.extract_pantry(blob)
            all_items.extend(items)
        except Exception as e:
            log_event(f"vision/download failed for {url}: {e!r}")

    if not all_items:
        await messaging.send_text(
            msg.from_number,
            "I couldn't read that one — try a brighter, closer shot of the open fridge?",
        )
        return

    memory.upsert_pantry_items(msg.from_number, all_items)
    summary = ", ".join(i["name"] for i in all_items[:8])
    extra = "" if len(all_items) <= 8 else f" (+{len(all_items) - 8} more)"
    await messaging.send_text(
        msg.from_number,
        f"✅ Got it: {summary}{extra}.\nText 'cook' anytime and I'll suggest 3 recipes.",
    )
