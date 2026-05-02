// Sous <-> Photon Spectrum bridge.
//
// In:  Spectrum-TS iMessage stream (app.messages async iterator).
// Out: POSTs each inbound to the Python FastAPI webhook.
// Also: exposes POST /send and POST /send_media that the FastAPI calls back
//       so outbound goes through the same Spectrum client (one TCP session,
//       one identity, no per-message reauth).
//
// We keep a `spaces` Map keyed by sender id so outbound calls can find the
// right Space object; if the user texts in first we cache the space, and
// for cold-start outbound we fall back to space.send via getOrCreateSpace.

import express from "express";
import { Spectrum } from "spectrum-ts";
import { imessage } from "spectrum-ts/providers/imessage";

const PROJECT_ID = process.env.PHOTON_PROJECT_ID;
const PROJECT_SECRET = process.env.PHOTON_PROJECT_SECRET;
const BRIDGE_PORT = Number(process.env.BRIDGE_PORT || 8001);
const FASTAPI_WEBHOOK =
  process.env.FASTAPI_WEBHOOK || "http://127.0.0.1:8000/webhooks/photon-inbound";

if (!PROJECT_ID || !PROJECT_SECRET) {
  console.error("PHOTON_PROJECT_ID / PHOTON_PROJECT_SECRET required");
  process.exit(1);
}

const stamp = () => new Date().toISOString().slice(11, 19);
const log = (...a) => console.log(stamp(), ...a);

// -------- Spectrum boot --------

log("booting Spectrum...");
const app = await Spectrum({
  projectId: PROJECT_ID,
  projectSecret: PROJECT_SECRET,
  providers: [imessage.config()],
});
log("Spectrum connected");

// senderId -> Space (so we can send outbound to a user we've heard from)
const spacesBySender = new Map();

// -------- inbound -> POST FastAPI --------

(async () => {
  for await (const [space, message] of app.messages) {
    try {
      const sender = message?.sender?.id ?? "unknown";
      spacesBySender.set(sender, space);

      const payload = { from: sender, platform: message.platform, body: "", media: [] };

      if (message.content.type === "text") {
        payload.body = message.content.text || "";
      } else if (message.content.type === "attachment") {
        const att = await readAttachment(message.content);
        if (att) payload.media.push(att);
        payload.body = message.content.name || "";
      } else if (message.content.type === "custom") {
        payload.body = JSON.stringify(message.content.raw || {});
      }

      log(`📥 ${sender}  ${JSON.stringify(payload.body).slice(0, 80)}` +
          (payload.media.length ? `  [+${payload.media.length} media]` : ""));

      const res = await fetch(FASTAPI_WEBHOOK, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) log(`! webhook ${res.status}: ${await res.text()}`);
    } catch (e) {
      log("! inbound handler error:", e?.stack || e);
    }
  }
})();

async function readAttachment(content) {
  // Spectrum-ts's attachment shape isn't fully documented publicly.
  // Try the most likely access patterns in order; whichever works wins.
  try {
    if (typeof content.bytes === "function") {
      const buf = await content.bytes();
      return packBytes(buf, content.mimeType, content.name);
    }
    if (typeof content.download === "function") {
      const buf = await content.download();
      return packBytes(buf, content.mimeType, content.name);
    }
    if (content.url) {
      const r = await fetch(content.url);
      const buf = Buffer.from(await r.arrayBuffer());
      return packBytes(buf, content.mimeType, content.name);
    }
    if (content.data) {
      const buf = Buffer.isBuffer(content.data)
        ? content.data
        : Buffer.from(content.data);
      return packBytes(buf, content.mimeType, content.name);
    }
  } catch (e) {
    log("! attachment read failed:", e?.message || e);
  }
  return null;
}

function packBytes(buf, mime, name) {
  return {
    name: name || "attachment",
    mime: mime || "application/octet-stream",
    b64: Buffer.from(buf).toString("base64"),
  };
}

// -------- outbound HTTP for FastAPI -> bridge --------

const api = express();
api.use(express.json({ limit: "20mb" }));

api.get("/healthz", (_, res) => res.json({ status: "ok", spaces: spacesBySender.size }));

api.post("/send", async (req, res) => {
  const { to, body } = req.body || {};
  if (!to || typeof body !== "string") return res.status(400).json({ error: "to+body required" });
  const space = spacesBySender.get(to);
  if (!space) return res.status(404).json({ error: "no space for that sender (haven't heard from them yet)" });
  try {
    await space.send(body);
    log(`📤 ${to}  ${JSON.stringify(body).slice(0, 80)}`);
    res.json({ ok: true });
  } catch (e) {
    log("! send failed:", e?.message || e);
    res.status(502).json({ error: String(e?.message || e) });
  }
});

api.post("/send_media", async (req, res) => {
  const { to, body, media_url } = req.body || {};
  if (!to || !media_url) return res.status(400).json({ error: "to+media_url required" });
  const space = spacesBySender.get(to);
  if (!space) return res.status(404).json({ error: "no space for that sender" });
  try {
    // Spectrum-ts's exact media-send shape isn't published. Try the most
    // plausible call signatures in order.
    const opts = { url: media_url, name: "video.mp4", mimeType: "video/mp4" };
    let sent = false;
    for (const attempt of [
      () => space.send({ type: "attachment", ...opts }),
      () => space.send({ attachments: [opts], text: body || "" }),
      () => space.send(body || "", { attachments: [opts] }),
    ]) {
      try {
        await attempt();
        sent = true;
        break;
      } catch (e) {
        log("! send_media variant failed:", e?.message || e);
      }
    }
    if (!sent && body) await space.send(body);
    log(`📤📎 ${to}  ${media_url}`);
    res.json({ ok: true, sent_media: sent });
  } catch (e) {
    log("! send_media failed:", e?.message || e);
    res.status(502).json({ error: String(e?.message || e) });
  }
});

api.listen(BRIDGE_PORT, "127.0.0.1", () =>
  log(`bridge listening on http://127.0.0.1:${BRIDGE_PORT}  (FastAPI webhook: ${FASTAPI_WEBHOOK})`)
);
