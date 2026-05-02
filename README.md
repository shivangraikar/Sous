# Sous

An SMS-based AI sous chef. The whole product is a phone number: text it a fridge photo, get recipe suggestions back, pick one, get an AI-generated beauty-shot video plus full steps. No app, no website.

## Stack

- **FastAPI** (Python 3.11) — webhook receiver + background workers
- **Photon / Spectrum** — SMS / iMessage / RCS gateway
- **GMI Cloud** — OpenAI-compatible LLM + vision
- **PixVerse** (via GMI Cloud video API) — recipe beauty-shot videos
- **HydraDB** — persistent per-user pantry, recipes, conversation memory
- **APScheduler** — daily 9am freshness sweep

## Layout

```
app/
  main.py            # FastAPI: /healthz + /webhooks/photon-inbound
  messaging.py       # Photon client (send_text, send_media, download_media)
  state.py           # in-process per-user state machine
  config.py          # env-driven settings
  logging_utils.py   # clean stdout logs for live demos
```

Modules added in later milestones: `intent.py`, `vision.py`, `recipes.py`, `video.py`, `memory.py`, `scheduler.py`.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # fill in real credentials
uvicorn app.main:app --reload --port 8000
```

Expose to Photon webhooks during dev with `ngrok http 8000` and set the resulting URL as the inbound webhook in your Photon project.

## Env

See `.env.example` for the full list. Required for milestone 1 (SMS echo): `PHOTON_PROJECT_ID`, `PHOTON_PROJECT_SECRET`, `PHOTON_FROM_NUMBER`.

## Integration assumptions

A few details are not in the public docs we could fetch and are isolated so they're easy to fix:

- **Photon send endpoint**: assumed `POST {PHOTON_API_BASE}/v1/messages` with JSON `{to, from, body, media_urls}`. Auth is the documented `Basic base64(projectId:projectSecret)`. Adjust `app/messaging.py` if your project uses a different path.
- **Photon webhook payload**: the inbound parser tries common field names (`from`/`sender`, `body`/`text`, `attachments`/`media`/`media_urls`) so it works against most plausible shapes.
- **PixVerse model id**: not listed publicly. Set `PIXVERSE_MODEL_ID` to the value shown in your GMI Cloud video catalog.

## Milestones

- [x] **M1** — scaffold + SMS echo round-trip
- [ ] **M2** — vision intake + HydraDB pantry write
- [ ] **M3** — recipe suggestion via intent routing + retrieval
- [ ] **M4** — PixVerse video on recipe pick
- [ ] **M5** — daily freshness sweep + matcha easter egg + seed_demo + demo.md
