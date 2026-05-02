from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, Request
from openai import AsyncOpenAI

from . import intent, memory, messaging, recipes, scheduler, state, video, vision
from .config import get_settings
from .logging_utils import log_event, log_inbound, setup_logging


setup_logging(get_settings().log_level)


@asynccontextmanager
async def lifespan(_: FastAPI):
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown()


app = FastAPI(title="Sous", version="0.5.0", lifespan=lifespan)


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
    log_inbound(msg.from_number, msg.body, len(msg.media_urls) + len(msg.media_blobs))
    bg.add_task(_handle, msg)
    return {"status": "accepted"}


async def _handle(msg: messaging.InboundMessage) -> None:
    st = state.get(msg.from_number)

    if msg.media_urls or msg.media_blobs:
        await messaging.send_text(msg.from_number, "👀 looking at your fridge...")
        await _ingest_photos(msg)
        st.stage = state.Stage.ONBOARDED
        return

    body = (msg.body or "").strip()
    if st.stage is state.Stage.NEW and not body:
        return

    if st.stage is state.Stage.NEW:
        st.stage = state.Stage.ONBOARDED
        await messaging.send_text(
            msg.from_number,
            "👋 I'm Sous, your pocket sous chef. Snap a photo of your fridge or pantry "
            "and I'll suggest things to cook. Tell me about allergies or diet anytime.",
        )
        return

    decision = await intent.classify(body, has_active_suggestions=bool(st.last_suggestions))
    log_event(f"intent: {decision.tool} args={decision.args}")
    await _dispatch(msg, decision)


async def _dispatch(msg: messaging.InboundMessage, decision: intent.Intent) -> None:
    phone = msg.from_number
    st = state.get(phone)

    if decision.tool == "suggest_recipes":
        if not memory.get_pantry(phone):
            await messaging.send_text(phone, "Send me a fridge photo first and I'll suggest 3 recipes 📸")
            return
        await messaging.send_text(phone, "🧑‍🍳 thinking up 3 ideas...")
        rs = await recipes.suggest(phone)
        st.last_suggestions = rs
        st.stage = state.Stage.AWAITING_PICK
        await messaging.send_text(phone, recipes.format_suggestions(rs))
        return

    if decision.tool == "pick_recipe":
        idx = int(decision.args.get("index", 0)) - 1
        if not (0 <= idx < len(st.last_suggestions)):
            await messaging.send_text(phone, "Pick 1, 2, or 3 from the list above 🙂")
            return
        st.active_recipe = st.last_suggestions[idx]
        st.stage = state.Stage.COOKING
        memory.add_recipe(phone, st.active_recipe)
        await messaging.send_text(phone, "🎬 plating it up — generating a quick video...")
        await messaging.send_text(phone, recipes.format_recipe(st.active_recipe))
        try:
            video_url = await video.generate_for_recipe(st.active_recipe)
            await messaging.send_media(
                phone,
                f"Here's how it'll look 👇  ({st.active_recipe.get('name', '')})",
                video_url,
            )
        except Exception as e:
            log_event(f"video gen failed: {e!r}")
            await messaging.send_text(phone, "(couldn't render the video this time — steps above are good to go)")
        return

    if decision.tool == "cooking_assist":
        await _cooking_assist(phone, decision.args.get("question") or msg.body)
        return

    if decision.tool == "set_prefs":
        memory.set_prefs(
            phone,
            allergies=decision.args.get("allergies"),
            dietary=decision.args.get("dietary"),
            skill_level=decision.args.get("skill_level"),
        )
        await messaging.send_text(phone, "Got it — noted for next suggestions 👍")
        return

    if decision.tool == "intake_pantry_photo":
        await messaging.send_text(phone, "Send me a fridge photo and I'll take it from there 📸")
        return

    if decision.tool == "log_rating":
        rating = int(decision.args.get("rating", 0))
        await messaging.send_text(phone, f"Logged {rating}/5 — thanks for the feedback! ⭐")
        return

    if decision.tool == "easter_egg_matcha":
        await _matcha(phone)
        return

    await messaging.send_text(phone, "Hmm, didn't catch that. Try 'what should I cook'?")


async def _cooking_assist(phone: str, question: str) -> None:
    st = state.get(phone)
    if not st.active_recipe:
        await messaging.send_text(phone, "Pick a recipe first and I'll guide you through it 🍳")
        return
    s = get_settings()
    client = AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)
    sys = (
        "You are Sous, mid-cook. Answer the question briefly (1-2 short SMS lines). "
        "Use the recipe context. If asked for the next step, give exactly the next "
        "uncompleted step. Friendly, no fluff."
    )
    recipe = st.active_recipe
    ctx = (
        f"Recipe: {recipe.get('name')}\n"
        f"Steps:\n" + "\n".join(f"{i+1}. {s_}" for i, s_ in enumerate(recipe.get("full_steps", [])))
    )
    resp = await client.chat.completions.create(
        model=s.gmi_chat_model,
        messages=[
            {"role": "system", "content": sys},
            {"role": "user", "content": f"{ctx}\n\nQUESTION: {question}"},
        ],
        temperature=0.4,
    )
    await messaging.send_text(phone, (resp.choices[0].message.content or "").strip())


async def _matcha(phone: str) -> None:
    s = get_settings()
    await messaging.send_text(phone, "🍵 matcha mode 🥰 — pouring you some art...")
    try:
        if s.demo_mode and s.demo_video_url:
            url = s.demo_video_url
            log_event("matcha: DEMO_MODE shortcut")
        else:
            rid = await video.submit(
                "Slow-motion overhead pour of matcha latte art forming a heart on "
                "a ceramic cup, soft daylight, photorealistic, shallow depth of field."
            )
            url = await video.wait_for(rid)
        await messaging.send_media(phone, "matcha. always matcha. 💚", url)
    except Exception as e:
        log_event(f"matcha video failed: {e!r}")
        await messaging.send_text(phone, "matcha. always matcha. 💚")


async def _ingest_photos(msg: messaging.InboundMessage) -> None:
    all_items: list[dict] = []
    sources: list[tuple[bytes, str]] = list(msg.media_blobs)
    for url in msg.media_urls:
        try:
            sources.append((await messaging.download_media(url), "image/jpeg"))
        except Exception as e:
            log_event(f"download failed for {url}: {e!r}")
    for blob, mime in sources:
        try:
            items = await vision.extract_pantry(blob, mime=mime)
            all_items.extend(items)
        except Exception as e:
            log_event(f"vision failed: {e!r}")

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
