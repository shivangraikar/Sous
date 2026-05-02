from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, Request
from openai import AsyncOpenAI

from . import intent, memory, messaging, recipes, scheduler, shelf_life, state, summarize, video, vision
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


app = FastAPI(title="Sous", version="0.6.0", lifespan=lifespan)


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


async def _say(phone: str, body: str, media_url: str | None = None) -> None:
    """Single chokepoint for outbound — keeps logging, sending, and turn-recording in sync."""
    if media_url:
        await messaging.send_media(phone, body, media_url)
    else:
        await messaging.send_text(phone, body)
    try:
        memory.record_turn(phone, "assistant", body + (f"  [media: {media_url}]" if media_url else ""))
    except Exception as e:
        log_event(f"record assistant turn failed: {e!r}")


async def _handle(msg: messaging.InboundMessage) -> None:
    phone = msg.from_number
    st = state.get(phone)

    # Record the inbound turn first.
    if msg.body:
        try:
            memory.record_turn(phone, "user", msg.body)
        except Exception as e:
            log_event(f"record user turn failed: {e!r}")

    if msg.media_urls or msg.media_blobs:
        await _say(phone, "🧾 reading your receipt...")
        await _ingest_photos(msg)
        st.stage = state.Stage.ONBOARDED
        asyncio.create_task(summarize.maybe_summarize(phone))
        return

    body = (msg.body or "").strip()
    if st.stage is state.Stage.NEW and not body:
        return

    if st.stage is state.Stage.NEW:
        await _greet(phone, body)
        st.stage = state.Stage.ONBOARDED
        # If the user already said something actionable ("cook", "matcha", a
        # number), keep going — don't make them re-send.
        if not body:
            return

    decision = await intent.classify(body, has_active_suggestions=bool(st.last_suggestions))
    log_event(f"intent: {decision.tool} args={decision.args}")
    await _dispatch(msg, decision)
    asyncio.create_task(summarize.maybe_summarize(phone))


async def _dispatch(msg: messaging.InboundMessage, decision: intent.Intent) -> None:
    phone = msg.from_number
    st = state.get(phone)

    if decision.tool == "suggest_recipes":
        if not await memory.get_pantry(phone):
            await _say(phone, "Snap your latest grocery receipt first 🧾 and I'll suggest 3 recipes that use it up.")
            return
        await _say(phone, "🧑‍🍳 thinking up 3 ideas...")
        rs = await recipes.suggest(phone)
        st.last_suggestions = rs
        st.stage = state.Stage.AWAITING_PICK
        await _say(phone, recipes.format_suggestions(rs))
        return

    if decision.tool == "pick_recipe":
        idx = int(decision.args.get("index", 0)) - 1
        if not (0 <= idx < len(st.last_suggestions)):
            await _say(phone, "Pick 1, 2, or 3 from the list above 🙂")
            return
        st.active_recipe = st.last_suggestions[idx]
        st.stage = state.Stage.COOKING
        memory.add_recipe(phone, st.active_recipe)
        await _say(phone, "🎬 plating it up — generating a quick video...")
        await _say(phone, recipes.format_recipe(st.active_recipe))
        try:
            video_url = await video.generate_for_recipe(st.active_recipe)
            await _say(
                phone,
                f"Here's how it'll look 👇  ({st.active_recipe.get('name', '')})",
                media_url=video_url,
            )
        except Exception as e:
            log_event(f"video gen failed: {e!r}")
            await _say(phone, "(couldn't render the video this time — steps above are good to go)")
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
        await _say(phone, "Got it — noted for next suggestions 👍")
        return

    if decision.tool == "intake_pantry_photo":
        await _say(phone, "Snap a photo of your grocery receipt and I'll stock your pantry 🧾")
        return

    if decision.tool == "record_purchase":
        items = decision.args.get("items") or []
        if not items:
            await _say(phone, "What did you buy? Tell me the items, or text me a photo of the receipt 🧾")
            return
        names_for_est = [str(i.get("name") or "") for i in items]
        estimates = await shelf_life.batch_estimate(names_for_est)
        for it in items:
            n = str(it.get("name") or "")
            it["est_shelf_life_days"] = estimates.get(n) or shelf_life.shelf_life_days(n)
        memory.upsert_pantry_items(phone, items, source="manual_purchase")
        names = ", ".join(i.get("name", "") for i in items[:6])
        await _say(phone, f"Logged 🛒 {names}. Tracking expiry from today.")
        return

    if decision.tool == "mark_consumed":
        names = decision.args.get("items") or []
        if not names:
            await _say(phone, "Which items did you finish?")
            return
        n = memory.mark_consumed(phone, names)
        await _say(phone, f"✅ removed {n} from your pantry. RIP {', '.join(names[:5])}.")
        return

    if decision.tool == "whats_expiring":
        await _whats_expiring(phone)
        return

    if decision.tool == "log_rating":
        rating = int(decision.args.get("rating", 0))
        await _say(phone, f"Logged {rating}/5 — thanks for the feedback! ⭐")
        return

    if decision.tool == "easter_egg_matcha":
        await _matcha(phone)
        return

    await _say(phone, "Hmm, didn't catch that. Try 'what should I cook'?")


async def _greet(phone: str, incoming_body: str) -> None:
    """First-contact greeting. If HydraDB has prior context, generate a
    short 'welcome back' line that references it. Otherwise fall back to
    the cold-start onboarding pitch."""
    ctx, pantry, prefs = await asyncio.gather(
        memory.load_context(phone),
        memory.get_pantry(phone),
        memory.get_prefs(phone),
    )
    has_history = bool(ctx) or bool(pantry) or bool(prefs.get("allergies") or prefs.get("dietary"))
    if not has_history:
        await _say(
            phone,
            "👋 I'm Sous, your pocket sous chef. Snap a photo of your latest grocery "
            "receipt and I'll stock your pantry, track expiry, and suggest recipes that "
            "use up what's going bad first. Tell me about allergies or diet anytime.",
        )
        return

    s = get_settings()
    sys = (
        "You are Sous, an SMS sous chef, greeting a returning user. Write ONE short "
        "SMS line (max ~25 words) that picks up where you left off — reference one "
        "concrete thing from prior context (a recipe they cooked, an ingredient that's "
        "expiring, an allergy noted) and offer a natural next step. Friendly, no fluff, "
        "no 'Welcome back!' boilerplate. Don't repeat the user's incoming message."
    )
    pantry_blurb = ", ".join(i.get("name", "") for i in pantry[:5]) if pantry else "(empty)"
    user_msg = (
        f"PRIOR CONTEXT:\n{ctx or '(none)'}\n\n"
        f"PANTRY (first 5): {pantry_blurb}\n"
        f"PREFS: allergies={prefs.get('allergies', [])}, dietary={prefs.get('dietary', [])}\n\n"
        f"INCOMING (don't echo): {incoming_body!r}"
    )
    try:
        client = AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)
        resp = await client.chat.completions.create(
            model=s.gmi_chat_model,
            messages=[{"role": "system", "content": sys}, {"role": "user", "content": user_msg}],
            temperature=0.6,
            max_tokens=80,
        )
        line = (resp.choices[0].message.content or "").strip()
        if line:
            await _say(phone, line)
            return
    except Exception as e:
        log_event(f"contextual greet failed: {e!r}")
    # Fallback if LLM call failed.
    await _say(phone, "👋 back at it. What's the move — recipe ideas, or update your fridge?")


async def _cooking_assist(phone: str, question: str) -> None:
    st = state.get(phone)
    if not st.active_recipe:
        await _say(phone, "Pick a recipe first and I'll guide you through it 🍳")
        return
    s = get_settings()
    client = AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)
    sys = (
        "You are Sous, mid-cook. Answer briefly (1-2 SMS lines). Use the recipe "
        "context AND the prior session memory below. If asked for the next step, "
        "give exactly the next uncompleted step. Friendly, no fluff."
    )
    recipe = st.active_recipe
    ctx_recipe = (
        f"Recipe: {recipe.get('name')}\n"
        f"Steps:\n" + "\n".join(f"{i+1}. {s_}" for i, s_ in enumerate(recipe.get("full_steps", [])))
    )
    ctx_memory = await memory.load_context(phone)
    user_msg = f"{ctx_recipe}\n\n{ctx_memory}\n\nQUESTION: {question}"
    resp = await client.chat.completions.create(
        model=s.gmi_chat_model,
        messages=[
            {"role": "system", "content": sys},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.4,
    )
    await _say(phone, (resp.choices[0].message.content or "").strip())


async def _matcha(phone: str) -> None:
    s = get_settings()
    await _say(phone, "🍵 matcha mode 🥰 — pouring you some art...")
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
        await _say(phone, "matcha. always matcha. 💚", media_url=url)
    except Exception as e:
        log_event(f"matcha video failed: {e!r}")
        await _say(phone, "matcha. always matcha. 💚")


async def _whats_expiring(phone: str) -> None:
    items = await memory.expiring_soon(phone, within_days=5)
    if not items:
        await _say(phone, "Nothing's about to go off in your pantry 🌱 (anything within 5 days would be flagged here).")
        return
    items.sort(key=lambda x: x.get("est_expiry", ""))
    lines = ["⚠️ Use these soon:"]
    for it in items[:8]:
        lines.append(f"  • {it.get('name')} — expires {it.get('est_expiry', '')[:10]}")
    lines.append("\nText 'cook' for ideas that use them up.")
    await _say(phone, "\n".join(lines))


async def _ingest_photos(msg: messaging.InboundMessage) -> None:
    """Photo path is now receipts. Each line item becomes a fresh-purchase
    pantry entry with last_purchased_at=now and shelf-life from the default
    table (vision doesn't see freshness on a receipt)."""
    all_items: list[dict] = []
    sources: list[tuple[bytes, str]] = list(msg.media_blobs)
    for url in msg.media_urls:
        try:
            sources.append((await messaging.download_media(url), "image/jpeg"))
        except Exception as e:
            log_event(f"download failed for {url}: {e!r}")
    for blob, mime in sources:
        try:
            items = await vision.extract_receipt(blob, mime=mime)
            all_items.extend(items)
        except Exception as e:
            log_event(f"vision failed: {e!r}")

    if not all_items:
        await _say(
            msg.from_number,
            "Hmm, I couldn't read that as a grocery receipt. Try a flatter, well-lit shot — or text the items you bought.",
        )
        return

    # Receipts don't show condition — let the LLM estimate shelf life per item
    # in one batched call. Static table fills any gaps.
    names = [str(it.get("name") or "") for it in all_items]
    estimates = await shelf_life.batch_estimate(names)
    for it in all_items:
        n = str(it.get("name") or "")
        days = estimates.get(n) or shelf_life.shelf_life_days(n)
        it["est_shelf_life_days"] = days
    memory.upsert_pantry_items(msg.from_number, all_items, source="receipt")
    img_blurb = "User shared a grocery receipt. Items: " + ", ".join(
        f"{i.get('name')}" for i in all_items[:20]
    )
    try:
        memory.record_turn(msg.from_number, "user", img_blurb, kind="image_summary")
    except Exception as e:
        log_event(f"record image_summary failed: {e!r}")

    summary = ", ".join(i["name"] for i in all_items[:8])
    extra = "" if len(all_items) <= 8 else f" (+{len(all_items) - 8} more)"
    await _say(
        msg.from_number,
        f"🛒 Stocked: {summary}{extra}.\nI'll track expiry from today. Text 'cook' for ideas — I'll prioritize what's going off first.",
    )
