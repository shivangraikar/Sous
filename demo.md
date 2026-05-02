# Sous — judge demo (~90 seconds)

> The pitch in one line: _"Sous is a phone number. Text it your grocery receipt — it tracks expiry, suggests recipes that use up what's going off first, and texts back an AI-generated video of the dish."_

---

## Setup (do once, before stage time)

```bash
# 1. venv + deps already installed.
source .venv/bin/activate

# 2. Two terminals, both running the whole demo.
#    Terminal A:
PYTHONPATH=. uvicorn app.main:app --port 8000 --reload

#    Terminal B (after sourcing the env):
cd bridge && set -a; source ../.env; set +a; node index.mjs

# 3. Confirm the phone you'll demo from is added in the Photon dashboard
#    (Project → Users) with name + email + phone.
```

**Optional (for the smoothest stage run):**

```bash
# Pre-render the showcase video so the pick step plays instantly.
PYTHONPATH=. python seed_demo.py +1<your-phone> ./demo_receipt.jpg
# Copy the printed DEMO_FRIDGE_HASH into .env, then:
#   DEMO_MODE=true
#   DEMO_VIDEO_URL=<a pre-generated PixVerse mp4 url>
```

---

## On stage (90 seconds)

| t    | You do                                                              | What lands on the phone                                                                                          | What's actually happening                                                                                                      |
| ---- | ------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| 0:00 | Hold up your phone. _"The whole product is a phone number. Watch."_ | —                                                                                                                | —                                                                                                                              |
| 0:05 | iMessage **+1 (857) 366-3829** with `hi`                            | `👋 I'm Sous, your pocket sous chef. Snap a photo of your latest grocery receipt...`                             | First contact, in-memory state initialized                                                                                     |
| 0:12 | Send a real grocery receipt photo                                   | `🧾 reading your receipt...` then `🛒 Stocked: whole milk, eggs, spinach, ... I'll track expiry from today.`     | GMI vision → LLM batch shelf-life estimation → HydraDB upsert with `last_purchased_at=now`                                     |
| 0:35 | `what's expiring?`                                                  | `⚠️ Use these soon: • spinach — expires May 5 • basil — expires May 6 ...`                                       | Reads pantry, filters by expiry ≤5d                                                                                            |
| 0:48 | `cook`                                                              | `⚠️ Use soon: spinach (~2d left, bought May 2)` then 3 numbered recipes, each with `uses: 🔴 spinach (~2d)` tags | Pantry sorted by urgency, 🔴 USE FIRST tagged in the LLM prompt; recipes annotated post-hoc with which expiring items they use |
| 1:00 | `1`                                                                 | `🎬 plating it up...` then full recipe steps then an MMS video of the finished dish                              | PixVerse v5.6-t2v call (~30-60s; DEMO_MODE shortcut < 5s)                                                                      |
| 1:25 | (optional) `I used up the spinach`                                  | `✅ removed 1 from your pantry. RIP spinach.`                                                                    | Hydra delete by source_id                                                                                                      |
| 1:30 | (optional) `matcha`                                                 | matcha latte-art video                                                                                           | Easter egg, cached video URL                                                                                                   |

**Closing line (10s):** _"It remembers everything across sessions — your prefs, your pantry, every recipe you've cooked. No app, no signup. Just the texts you already send."_

---

## What to point at while it runs

1. **Terminal A** (uvicorn): `📥 / 📤` lines for every round-trip; `vision: receipt parsed -> N items`; `shelf_life: LLM estimated N/N items`; `hydra: upserted N pantry items (receipt)`; `summary: wrote one for ...`.
2. **The `uses: 🔴 X (~2d)` tags** in the recipe reply — that's the freshness-first ranking visible to the user.
3. **The `bought May 2` reference** — proves the bot remembers the purchase date, not just current state.

---

## What happens if something breaks

- **Vision can't read the receipt:** bot replies _"try a flatter, well-lit shot"_. Send a clearer one or fall back to manual: text `I bought milk, eggs, spinach`. Hits the `record_purchase` intent and produces the same pantry state.
- **PixVerse is slow / fails:** the recipe **steps still arrive**; the bot apologizes with one line. Demo continues.
- **HydraDB ingestion lag (~3s):** wait the few seconds between the `🛒 Stocked` reply and `cook`. If you rush it, items may be missing.
- **Bridge disconnects:** Ctrl-C and re-run `node index.mjs`. iMessage queues; nothing is lost.

---

## What's persistent vs. ephemeral

| Persistent (HydraDB, survives restarts)           | Ephemeral (in-process, lost on restart)            |
| ------------------------------------------------- | -------------------------------------------------- |
| Pantry items + `last_purchased_at` + `est_expiry` | Active recipe / current pick                       |
| User prefs (allergies, diet, skill)               | Last suggestions (regenerated on next `cook`)      |
| Recipe history                                    | Stage machine (rebuilt from HydraDB on first turn) |
| Conversation turns + rolling summaries            | —                                                  |

---

## One-liner architecture for the judges

> _"Spectrum-TS sidecar streams iMessages → Python FastAPI runs vision (GMI/gpt-4o-mini) on receipts, LLM-estimates shelf life, persists everything to HydraDB sub-tenants per phone, surfaces the urgency-ranked pantry to the recipe LLM, and PixVerse generates the dish video. Zero frontend."_
