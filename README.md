# Sous

An iMessage-based AI sous chef. The whole product is a phone number: text it a photo of your **grocery receipt**, it stocks your pantry with per-item expiry dates (LLM-estimated), suggests recipes that prioritize what's about to go bad, and texts back an AI-generated video of the finished dish. Persistent memory across sessions — it remembers your allergies, your purchases, every recipe you've cooked, and what you said yesterday. A daily 9am job nags you about items going off.

## Demo

📹 **Watch it run end-to-end:** [`https://drive.google.com/file/d/1OhRKxS8wdGCeXlPzSV1oe-ksM-7pBClR/view?usp=sharing`](https://drive.google.com/file/d/1OhRKxS8wdGCeXlPzSV1oe-ksM-7pBClR/view?usp=sharing)

Real iMessage round-trip: receipt photo in → pantry stocked with expiry dates → freshness-first recipe suggestions → AI-generated dish video back as MMS.

## Stack

- **FastAPI** (Python 3.11) — webhook receiver + background workers + intent dispatch
- **Photon Spectrum-TS** — iMessage transport via a small Node sidecar (`bridge/`) that streams inbound and handles outbound
- **GMI Cloud** — OpenAI-compatible LLM + vision (`openai/gpt-4o-mini` works for both)
- **PixVerse v5.6 t2v** — recipe beauty-shot videos (via GMI's request-queue API)
- **HydraDB** — persistent per-user pantry, prefs, recipes, conversation turns, rolling session summaries
- **APScheduler** — daily 9am freshness sweep

## Architecture

```
   ┌─────────────┐                  ┌─────────────────────┐
   │  iPhone     │                  │  bridge/index.mjs   │
   │  iMessage   │  Photon stream   │  (Node, Spectrum-TS)│
   │             │ ◀──────────────▶ │  /send /send_media  │
   └─────────────┘                  └──────────┬──────────┘
                                               │ HTTP localhost
                                               ▼
                                  ┌─────────────────────────┐
                                  │  POST /webhooks/        │
                                  │   photon-inbound        │ ◀── /healthz
                                  │  (FastAPI bg task)      │
                                  └────────────┬────────────┘
                                               │
                ┌──────────┬───────────────────┼───────────────────┬─────────────┐
                ▼          ▼                   ▼                   ▼             ▼
        ┌────────────┐ ┌──────────┐  ┌───────────────┐  ┌─────────────┐  ┌──────────────┐
        │ vision.py  │ │intent.py │  │ shelf_life.py │  │ recipes.py  │  │  scheduler   │
        │ receipt    │ │ tools +  │  │ LLM batch +   │  │ pantry-     │  │ APScheduler  │
        │ → items    │ │ regex    │  │ static table  │  │ aware gen   │  │ daily 9am    │
        └─────┬──────┘ └─────┬────┘  └───────┬───────┘  └──────┬──────┘  └──────┬───────┘
              │              │               │                 │                │
              │              │               │                 ▼                │
              │              │               │          ┌─────────────┐         │
              │              │               │          │  video.py   │         │
              │              │               │          │ (PixVerse)  │         │
              │              │               │          └─────────────┘         │
              ▼              ▼               ▼                                   ▼
        ┌──────────────────────────────────────────────────────────────────────────┐
        │                              memory.py                                   │
        │  HydraDB (sub_tenant_id = phone)                                         │
        │  pantry_item / prefs / recipe / conv_turn / image_summary / summary      │
        └──────────────────────────────────────────────────────────────────────────┘
                                               ▲
                                               │
                                       ┌────────────┐
                                       │summarize.py│
                                       │ rolls every│
                                       │ ~6 turns   │
                                       └────────────┘
```

## Layout

```
app/
  main.py            # FastAPI: /healthz + /webhooks/photon-inbound, dispatch loop
  messaging.py       # outbound -> bridge HTTP; inbound parser
  intent.py          # function-calling router (10 tools) + regex shortcuts
  vision.py          # receipt extract + (legacy) fridge extract
  shelf_life.py      # LLM batch shelf-life + static fallback table
  recipes.py         # urgency-ranked pantry → 3 recipes; expiring-item annotations
  video.py           # PixVerse submit + poll, beauty-shot prompt
  memory.py          # HydraDB wrapper, two-phase read (list + fetch.content)
  summarize.py       # rolling session summaries every ~6 turns
  scheduler.py       # APScheduler daily 9am freshness sweep
  state.py           # in-process per-user state machine
  config.py          # pydantic-settings env loader
  logging_utils.py   # clean stdout: 📥 / 📤 / · for live demos
  demo_data.py       # cached pantry + showcase recipe for DEMO_MODE

bridge/
  index.mjs          # Spectrum-TS sidecar: iMessage stream <-> FastAPI
  package.json

scripts/
  preflight.py       # 5-call credential check before going live

seed_demo.py         # pre-load pantry + print receipt sha256 for DEMO_MODE
demo.md              # 90-second judge demo script
```

## Run locally (two processes)

```bash
# 1. Python app (terminal A)
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # fill in real credentials
PYTHONPATH=. uvicorn app.main:app --reload --port 8000

# 2. Spectrum-TS bridge (terminal B)
cd bridge && npm install
set -a; source ../.env; set +a    # exports PHOTON_PROJECT_ID etc. to the child
node index.mjs
```

The bridge subscribes to the Photon iMessage stream via Spectrum-TS, POSTs every inbound message to `http://127.0.0.1:8000/webhooks/photon-inbound`, and exposes `POST /send` + `POST /send_media` so the Python app's outbound calls go through the same Spectrum client. **Add a user (name + email + phone) in the Photon dashboard** for every iPhone that should be able to text the bot.

## Preflight

Before pointing real iMessages at the app, validate every external credential in ~10s:

```bash
PYTHONPATH=. python scripts/preflight.py
```

Five checks: GMI chat completions, GMI vision, GMI video request-queue, HydraDB tenant + list, Photon Basic-auth host. All five must be green before going live.

## Env

See `.env.example` for the full list. Minimum to demo end-to-end:

| Var                                                 | Why                                                                    |
| --------------------------------------------------- | ---------------------------------------------------------------------- |
| `PHOTON_PROJECT_ID` / `PHOTON_PROJECT_SECRET`       | Spectrum-TS auth (Basic)                                               |
| `PHOTON_FROM_NUMBER`                                | Provisioned iMessage line on your Photon project                       |
| `GMI_API_KEY`                                       | Vision + chat + video (one key)                                        |
| `GMI_VISION_MODEL`                                  | `openai/gpt-4o-mini` (or any vision-capable from `GET /v1/models`)     |
| `GMI_CHAT_MODEL`                                    | `openai/gpt-4o-mini` works as a single-model setup                     |
| `PIXVERSE_MODEL_ID`                                 | `pixverse-v5.6-t2v` (the `-transition` variant needs start+end frames) |
| `HYDRADB_API_KEY`                                   | Memory (one tenant, one sub-tenant per phone)                          |
| `BRIDGE_URL`                                        | `http://127.0.0.1:8001` (sidecar)                                      |
| `DEMO_MODE` + `DEMO_FRIDGE_HASH` + `DEMO_VIDEO_URL` | Pre-rendered video shortcut for stage                                  |

## Conversation memory

Every inbound text and outbound reply is recorded as a `conv_turn` under the user's `sub_tenant_id`. Image attachments produce an `image_summary` turn that names what was extracted. Every ~6 turns, `summarize.maybe_summarize` folds the latest run into a `session_summary` record. On every request, the LLM gets:

- the last 5 session summaries,
- the last 20 raw turns (capped),
- the user's prefs (allergies, diet, skill),
- the urgency-sorted pantry,
- recent cooked recipes.

So tomorrow's session continues today's conversation — it remembers your sesame allergy, that you cooked the egg scramble, and that the spinach was bought May 2.

## Freshness-aware suggestions

1. Receipts go through GMI vision → list of `{name, qty}`.
2. `shelf_life.batch_estimate(names)` asks the chat model for shelf life days for every line item in one call. Static category table fills any gaps.
3. Items are upserted with `last_purchased_at = now`, `est_expiry = now + shelf_life`.
4. On `cook`, pantry is sorted by `est_expiry` ascending and items are tagged `🔴 USE FIRST` (≤3d) or `🟡` (≤7d) in the LLM prompt; the system prompt requires at least 2 of 3 suggestions to use a 🔴 item if any exist.
5. After the LLM returns, each recipe is post-annotated with which expiring items it actually uses, and the SMS reply leads with `⚠️ Use soon: spinach (~2d left, bought May 2)` plus per-recipe `uses: 🔴 spinach (~2d)` tags so the user can connect each suggestion to a specific past purchase.

## Intent tools

`intent.py` routes inbound text via GMI function-calling, with cheap regex shortcuts for the dead-obvious cases:

- `intake_pantry_photo` — ask the user for a receipt
- `record_purchase` — "I bought milk and bread today" → upsert with today's date
- `mark_consumed` — "I used up the spinach" → delete from pantry
- `whats_expiring` — "what's going off?" → flagged list with dates
- `suggest_recipes` — `cook`/`hungry`/`recipe` → 3 freshness-aware ideas
- `pick_recipe` — `1`/`2`/`3` → recipe steps + PixVerse video MMS
- `cooking_assist` — mid-cook questions, answered with active recipe + memory in context
- `set_prefs` — allergies, diet, skill
- `log_rating` — 1-5 stars on a recipe
- `easter_egg_matcha` — say "matcha", get a matcha latte-art video

## Demo

```bash
PYTHONPATH=. python seed_demo.py +1XXXYOURDEMO ./demo_receipt.jpg
# Copy the printed DEMO_FRIDGE_HASH into .env, set DEMO_MODE=true,
# set DEMO_VIDEO_URL to a pre-rendered PixVerse mp4.
```

Then follow `demo.md` on stage.

## Milestones

- [x] **M1** — scaffold + SMS echo round-trip
- [x] **M2** — vision intake + HydraDB pantry write
- [x] **M3** — recipe suggestion via intent routing + retrieval
- [x] **M4** — PixVerse video on recipe pick
- [x] **M5** — daily freshness sweep + matcha easter egg + seed_demo + demo.md
- [x] **M6** — Spectrum-TS Node sidecar (replaces Photon REST send/inbound)
- [x] **M7** — conversation memory + rolling summaries; contextual returning-user greeting
- [x] **M8** — receipts (not fridge photos) as the primary intake; LLM-batched shelf-life estimation; freshness-first ranking surfaced in replies; `record_purchase` / `mark_consumed` / `whats_expiring` intents

## Stretch (not built)

- Weekly restock list (Sunday 6pm) based on consumption velocity
- Multi-user household: link two phones to one pantry
- Voice notes via GMI speech model
