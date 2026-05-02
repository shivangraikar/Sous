"""Tiny LLM-backed conversation summarizer.

Run after every K user-assistant exchanges to compress raw turns into a
single rolling-summary record on HydraDB. Future sessions load summaries
plus recent unsummarized turns to reconstruct context.
"""

from __future__ import annotations

from openai import AsyncOpenAI

from . import memory
from .config import get_settings
from .logging_utils import log_event


SUMMARIZE_EVERY = 6  # roughly every 3 user msgs + 3 bot replies


SYS = (
    "You compress recent Sous (SMS sous chef) conversation turns into a single, "
    "third-person summary that captures: who the user is, what's in their pantry, "
    "what they cooked, what they liked or disliked, allergies, mid-cook questions, "
    "and any pending threads. 3-5 sentences. No fluff."
)


def _client() -> AsyncOpenAI:
    s = get_settings()
    return AsyncOpenAI(api_key=s.gmi_api_key, base_url=s.gmi_api_base)


async def maybe_summarize(phone: str) -> None:
    """Idempotent: if there are >= SUMMARIZE_EVERY turns newer than the last
    summary, fold them into a new summary record."""
    summaries = await memory.all_summaries(phone)
    last_cutoff = summaries[-1].get("created_at", "") if summaries else ""
    turns = await memory.recent_turns(phone, n=50)
    new_turns = [t for t in turns if t.get("ts", "") > last_cutoff]
    if len(new_turns) < SUMMARIZE_EVERY:
        return

    transcript = "\n".join(
        f"[{t.get('role', '?')[:1].upper()}] {t.get('body', '')}" for t in new_turns
    )
    prior = "\n".join(s.get("summary", "") for s in summaries[-3:])
    user_msg = (
        ("PRIOR SUMMARY:\n" + prior + "\n\n" if prior else "")
        + "NEW TURNS:\n" + transcript
        + "\n\nWrite the updated 3-5 sentence summary."
    )
    s = get_settings()
    try:
        resp = await _client().chat.completions.create(
            model=s.gmi_chat_model,
            messages=[
                {"role": "system", "content": SYS},
                {"role": "user", "content": user_msg},
            ],
            temperature=0.3,
            max_tokens=300,
        )
        summary = (resp.choices[0].message.content or "").strip()
        if summary:
            memory.add_summary(phone, summary)
            log_event(f"summary: wrote one for {phone[-4:]} ({len(new_turns)} turns folded)")
    except Exception as e:
        log_event(f"summarize failed: {e!r}")
