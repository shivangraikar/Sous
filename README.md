# Sous

An SMS-based AI sous chef. The whole product is a phone number: text it a fridge photo, get recipe suggestions, pick one, get an AI-generated beauty-shot video plus full steps, and ask cooking questions mid-cook. No app, no website. A daily 9am job nags you about pantry items going off.

## Stack

- **FastAPI** (Python 3.11) — webhook receiver + background workers
- **Photon / Spectrum** — SMS / iMessage / RCS gateway
- **GMI Cloud** — OpenAI-compatible LLM + vision (chat completions)
- **PixVerse** — recipe beauty-shot videos (via GMI Cloud's request-queue API)
- **HydraDB** — persistent per-user pantry, prefs, recipes
- **APScheduler** — daily 9am freshness sweep

## Architecture

```
   ┌─────────────┐  webhook   ┌─────────────────────┐  send_text/media
   │   Phone     │──────────▶ │  POST /webhooks/    │ ◀──────────────────┐
   │ SMS/iMsg/   │            │   photon-inbound    │                    │
   │   RCS       │ ◀──────────│   (FastAPI bg task) │                    │
   └─────────────┘  reply     └──────────┬──────────┘                    │
                                         │                               │
                          ┌──────────────┼─────────────────┐             │
                          ▼              ▼                 ▼             │
                   ┌────────────┐ ┌────────────┐  ┌──────────────┐       │
                   │ vision.py  │ │ intent.py  │  │  scheduler   │       │
                   │ (GMI v.l)  │ │ (tools)    │  │ APScheduler  │       │
                   └─────┬──────┘ └─────┬──────┘  │ daily 9am    │       │
                         │              │         └──────┬───────┘       │
                         │              ▼                │               │
                         │      ┌─────────────┐          │               │
                         │      │ recipes.py  │          │               │
                         │      │ (GMI chat)  │          │               │
                         │      └─────┬───────┘          │               │
                         │            │                  │               │
                         │            ▼                  │               │
                         │     ┌─────────────┐           │               │
                         │     │  video.py   │──┐        │               │
                         │     │ (PixVerse)  │  │        │               │
                         │     └─────────────┘  │        │               │
                         │                      │        │               │
                         ▼                      ▼        ▼               │
                   ┌──────────────────────────────────────────┐          │
                   │              memory.py                   │          │
                   │ HydraDB (sub_tenant_id = phone)          │          │
                   │ pantry / prefs / recipes / conv_memory   │          │
                   └──────────────────────────────────────────┘          │
                                          │                              │
                                          └─────── messaging.py ─────────┘
                                                  (Photon REST)
```

## Layout

```
app/
  main.py            # FastAPI: /healthz + /webhooks/photon-inbound, dispatch
  messaging.py       # Photon client (send_text, send_media, download_media)
  intent.py          # function-calling router (7 tools) + cheap regex shortcuts
  vision.py          # GMI vision: photo → strict-JSON pantry items
  recipes.py         # GMI chat: pantry+prefs → 3 recipes (json_object)
  video.py           # PixVerse submit + poll, beauty-shot prompt
  memory.py          # HydraDB wrapper, one sub-tenant per phone
  scheduler.py       # APScheduler daily 9am freshness sweep
  state.py           # in-process state machine
  config.py          # pydantic-settings env loader
  logging_utils.py   # clean stdout: 📥 / 📤 / · for live demos
  demo_data.py       # cached fridge + showcase recipe for DEMO_MODE
seed_demo.py         # pre-load demo user/pantry; print fridge sha256
demo.md              # 60-second judge-facing demo flow
```

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # fill in real credentials
uvicorn app.main:app --reload --port 8000
```

Expose to Photon webhooks during dev with `ngrok http 8000` and set the resulting URL as the inbound webhook in your Photon project.

## Env

See `.env.example` for the full list. Minimum to demo end-to-end:

| Var                       | Why                                              |
|---------------------------|--------------------------------------------------|
| `PHOTON_PROJECT_ID`/`PHOTON_PROJECT_SECRET` | Basic auth for inbound + outbound  |
| `PHOTON_FROM_NUMBER`      | Provisioned sender on your Photon project        |
| `GMI_API_KEY`             | Vision + chat + video                            |
| `GMI_VISION_MODEL`        | Any vision-capable model id from GMI's catalog   |
| `GMI_CHAT_MODEL`          | Chat model for intent + recipe gen               |
| `PIXVERSE_MODEL_ID`       | Video model id from GMI's video catalog          |
| `HYDRADB_API_KEY`         | Memory                                           |
| `DEMO_MODE` + `DEMO_FRIDGE_HASH` + `DEMO_VIDEO_URL` | Sub-15s demo path  |

## Demo

```bash
python seed_demo.py +1XXXYOURDEMO ./demo_fridge.jpg
# Copy the printed DEMO_FRIDGE_HASH into .env, set DEMO_MODE=true,
# set DEMO_VIDEO_URL to a pre-rendered PixVerse mp4.
```

Then follow `demo.md` on stage.

## Integration assumptions

A few details aren't in the public docs we could fetch and are isolated so they're easy to fix:

- **Photon send endpoint**: assumed `POST {PHOTON_API_BASE}/v1/messages` with JSON `{to, from, body, media_urls}`. Auth is the documented `Basic base64(projectId:projectSecret)`. Adjust `app/messaging.py` once verified against your Photon project.
- **Photon webhook payload**: `parse_inbound` tries common field names (`from`/`sender`, `body`/`text`, `attachments`/`media`/`media_urls`) so it works against most plausible shapes — adjust if your project uses something exotic.
- **PixVerse model id**: not in the public catalog page we fetched. Set `PIXVERSE_MODEL_ID` to whatever GMI's console shows.
- **HydraDB SDK**: built against the installed `hydra-db-python` v0.1.x surface (`upload.add_memory`, `fetch.list_data`, `recall.recall_preferences`, `tenant.get_sub_tenant_ids`). The newer docs describe `client.user_memory.add` etc. — different naming, same concepts. If you bump the SDK, update `app/memory.py`.

## Milestones

- [x] **M1** — scaffold + SMS echo round-trip
- [x] **M2** — vision intake + HydraDB pantry write
- [x] **M3** — recipe suggestion via intent routing + retrieval
- [x] **M4** — PixVerse video on recipe pick
- [x] **M5** — daily freshness sweep + matcha easter egg + seed_demo + demo.md

## Stretch (not built)

- Weekly restock list (Sunday 6pm)
- Multi-user household: link two phones to one pantry
- Voice notes via GMI speech model
