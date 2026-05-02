# Sous — 60-second judge demo

**Setup (do once, before stepping on stage):**

```bash
# 1. Boot the app (Railway / Fly / local + ngrok).
uvicorn app.main:app --port 8000

# 2. Pre-seed the demo user + fridge state.
python seed_demo.py +1XXXYOURDEMOPHONE ./demo_fridge.jpg
# Copy the printed DEMO_FRIDGE_HASH into .env, set DEMO_MODE=true,
# set DEMO_VIDEO_URL to a pre-rendered PixVerse mp4.

# 3. Have the Photon project's webhook pointed at /webhooks/photon-inbound.
# 4. Open a terminal showing `tail -f` of the app stdout. Pretty logs land here.
```

---

## On stage (60 seconds)

| t        | You do                                          | Sous replies                                                                    |
|----------|-------------------------------------------------|---------------------------------------------------------------------------------|
| 0:00     | Show the audience: "the entire product is a phone number." Hold up phone. | — |
| 0:05     | Text the demo number: "hi"                      | 👋 onboarding greeting (instant)                                                 |
| 0:10     | Send the demo fridge photo                       | 👀 looking at your fridge... → ✅ Got it: eggs, spinach, feta, ... (1–2 s, DEMO_MODE) |
| 0:25     | Text: "what should I cook"                      | 🧑‍🍳 thinking... → 3 numbered ideas (notice spinach-first, freshness-aware)      |
| 0:38     | Text: "1"                                        | 🎬 plating it up... → full numbered steps → MMS video of the dish (DEMO_MODE = instant) |
| 0:52     | Text: "what temp for the pan?"                  | Brief, in-context cooking-assist reply (LLM with active recipe)                  |
| 0:58     | Optional: text "matcha"                          | 🍵 matcha mode → cached matcha latte-art video                                   |

**Closing line:** "No app, no signup. Pantry, recipes, cooking help, and AI video — all in the texts you already send."

---

## Backup demo paths

- **If video gen is slow / fails:** the steps reply still arrives; the bot apologizes and the demo flow continues.
- **If Photon webhook drops:** `/healthz` returns 200; mention the architecture and walk through `tail -f` logs of any earlier round-trip.
- **If HydraDB times out:** vision still parses; we can't suggest recipes without retrieval, but onboarding + photo intake + matcha all still work.

## What to point at while running

1. The terminal: `📥` and `📤` lines show every round-trip.
2. The diversity of channels — same phone number works across SMS, iMessage, RCS via Photon.
3. The freshness-first prompt logic: spinach (score 4) drives the top suggestion.
