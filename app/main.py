from __future__ import annotations

from fastapi import BackgroundTasks, FastAPI, Request

from . import messaging, state
from .config import get_settings
from .logging_utils import log_event, log_inbound, setup_logging


setup_logging(get_settings().log_level)
app = FastAPI(title="Sous", version="0.1.0")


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

    if st.stage is state.Stage.NEW:
        st.stage = state.Stage.ONBOARDED
        await messaging.send_text(
            msg.from_number,
            "👋 I'm Sous, your pocket sous chef. Snap a photo of your fridge or pantry "
            "and I'll suggest things to cook. Tell me about allergies or diet anytime.",
        )
        return

    # Milestone 1: echo. Milestones 2+ replace this with intent routing.
    await messaging.send_text(msg.from_number, f"echo: {msg.body}")
