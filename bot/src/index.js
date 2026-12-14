import { sendArrivalMessages } from "./arrivalNotify.js";
import { listComments, listRatings, runRatingJobs, storeRatingJobs } from "./dishRatings.js";
import { handleUpdate } from "./handlers.js";
import { listSyncOrders } from "./onlineOrdersSync.js";
import { BLOB_PREFIX, listSupplierPhotos } from "./supplierPhotoSync.js";
import { runPickupReminders } from "./pickupReminders.js";
import { telegramApi } from "./telegram.js";
import { fetchCatalogFull } from "./catalog.js";
import { overridePatch, storeReopenable } from "./adminReopen.js";
import { liveRemaining } from "./stock.js";
export { StockCounter } from "./stockCounter.js";
import { listSentInvoices, storeInvoiceSnapshot } from "./adminInvoices.js";
import { ackPayCommands, listPayCommands, storeDebtSnapshot } from "./adminPayments.js";

function escapeHtml(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// First line bold, the rest plain; everything HTML-escaped (the text comes
// from the app, but never trust it to be markup-safe).
export function boldFirstLineHtml(text) {
  const [first, ...rest] = text.split("\n");
  return [`<b>${escapeHtml(first)}</b>`, ...rest.map(escapeHtml)].join("\n");
}

// "Thư mời" post: **text** becomes bold (the owner types it in the app's editor).
export function boldMarkupHtml(text) {
  return escapeHtml(text).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
}

export default {
  // Cron Trigger (wrangler.toml [triggers]) -- automatic "chưa tới nhận
  // hàng" reminders, see pickupReminders.js.
  async scheduled(_event, env, ctx) {
    // The cron ticks every 10 minutes (05:00-18:50 UTC = 08:00-21:50 Saint Petersburg): rating
    // jobs go out on every tick; the pickup reminders keep their old hourly 06:00-17:00 UTC window.
    const at = new Date(_event.scheduledTime ?? Date.now());
    ctx.waitUntil(runRatingJobs(env, at.getTime()));
    if (at.getUTCMinutes() < 10 && at.getUTCHours() >= 6 && at.getUTCHours() <= 17) {
      ctx.waitUntil(runPickupReminders(env, telegramApi(env.BOT_TOKEN)));
    }
  },

  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    // Read by the public website: portions left of limited dishes. No secret
    // (nothing but item codes and counts), CORS open for the GitHub Pages site.
    if (url.pathname === "/stock" && request.method === "GET") {
      const headers = { "content-type": "application/json", "access-control-allow-origin": "*", "cache-control": "no-store" };
      try {
        // Many visitors at once (a flash sale): one count per 2 seconds per data centre is enough
        // for display; the real limit is enforced atomically when an order is sent (stock.js).
        const cache = typeof caches !== "undefined" ? caches.default : null;
        const hit = cache ? await cache.match(request.url) : null;
        if (hit) return new Response(hit.body, { status: 200, headers });
        const { items, overrides } = await fetchCatalogFull(env);
        const remaining = await liveRemaining(env, items);
        // dishes reopened from the owner's phone: the website lights them up from this
        const patches = Object.fromEntries(Object.entries(overrides).map(([code, o]) => [code, overridePatch(o)]));
        const body = JSON.stringify({ remaining, overrides: patches });
        if (cache) ctx.waitUntil(cache.put(request.url, new Response(body, { headers: { "cache-control": "public, max-age=2" } })));
        return new Response(body, { status: 200, headers });
      } catch (err) {
        console.error("stock failed:", err);
        return new Response(JSON.stringify({ error: "unavailable" }), { status: 502, headers });
      }
    }

    // Pulled by the desktop app, not Telegram -- a completely separate
    // route/secret from the webhook below (see CLAUDE.md section 7,
    // lần 13). Checked by pathname before anything else so it never
    // falls through to the webhook's Telegram-update parsing.
    if (url.pathname === "/sync/orders") {
      if (request.method !== "GET") {
        return new Response("Method Not Allowed", { status: 405 });
      }
      const got = request.headers.get("X-Sync-Secret");
      if (!env.SYNC_SECRET || got !== env.SYNC_SECRET) {
        // A query-string secret would show up in `wrangler tail` logs
        // and browser history -- header only.
        return new Response("Forbidden", { status: 403 });
      }
      const since = url.searchParams.get("since") || undefined;
      const orders = await listSyncOrders(env, since);
      return new Response(JSON.stringify({ orders }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }

    // Supplier-invoice photos sent via "/hangve" in the group (lần 20)
    // -- same auth, same pull-not-push shape as /sync/orders above
    // (SYNC_SECRET is shared between the two; one credential for
    // "the desktop app talks to this Worker", not a separate one per
    // endpoint).
    if (url.pathname === "/sync/photos") {
      if (request.method !== "GET") {
        return new Response("Method Not Allowed", { status: 405 });
      }
      const got = request.headers.get("X-Sync-Secret");
      if (!env.SYNC_SECRET || got !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      const since = url.searchParams.get("since") || undefined;
      const photos = await listSupplierPhotos(env, since);
      return new Response(JSON.stringify({ photos }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }

    // Pushed BY the desktop app ("Duyệt đợt hàng" -> "📢 Đăng thông báo hàng về
    // lên kênh"): a TEXT-ONLY post to the public channel. The first line is
    // shown bold (like the owner's usual "Đơn đầu tháng … đã về!!!" posts).
    // Same SYNC_SECRET auth and CHANNEL_CHAT_ID as /channel/announce.
    if (url.pathname === "/channel/text") {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", { status: 405 });
      }
      const got = request.headers.get("X-Sync-Secret");
      if (!env.SYNC_SECRET || got !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      if (!env.CHANNEL_CHAT_ID) {
        return new Response(JSON.stringify({ error: "CHANNEL_CHAT_ID chưa được cài đặt trên Worker." }), {
          status: 500,
          headers: { "content-type": "application/json" },
        });
      }
      let body;
      try {
        body = await request.json();
      } catch (_err) {
        return new Response("Bad Request", { status: 400 });
      }
      if (typeof body.text !== "string" || !body.text.trim() || body.text.length > 3500) {
        return new Response("Bad Request", { status: 400 });
      }
      try {
        await telegramApi(env.BOT_TOKEN).sendMessage(env.CHANNEL_CHAT_ID, boldFirstLineHtml(body.text), {
          parse_mode: "HTML",
        });
      } catch (err) {
        console.error("channel/text failed:", err);
        return new Response(JSON.stringify({ error: String(err.message || err) }), {
          status: 502,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "content-type": "application/json" } });
    }

    // Raw bytes of a "/hangve" PDF (see supplierPhotoSync.js): streamed
    // straight from KV, no CPU spent encoding it.
    if (url.pathname === "/sync/photo-blob") {
      if (request.method !== "GET") {
        return new Response("Method Not Allowed", { status: 405 });
      }
      const got = request.headers.get("X-Sync-Secret");
      if (!env.SYNC_SECRET || got !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      const key = url.searchParams.get("key") || "";
      if (!key.startsWith(BLOB_PREFIX)) {
        return new Response("Bad Request", { status: 400 });
      }
      const stream = await env.ORDER_KV.get(key, { type: "stream" });
      if (!stream) return new Response("Not Found", { status: 404 });
      return new Response(stream, { status: 200, headers: { "content-type": "application/pdf" } });
    }

    // Pushed BY the desktop app after it rendered a "/hangve" PDF to a
    // sharp image: posts it back into the SUPPLIER GROUP (only that chat
    // is allowed -- never an arbitrary chat_id) as a reply to the PDF.
    if (url.pathname === "/hangve/reply") {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", { status: 405 });
      }
      const got = request.headers.get("X-Sync-Secret");
      if (!env.SYNC_SECRET || got !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      let body;
      try {
        body = await request.json();
      } catch (_err) {
        return new Response("Bad Request", { status: 400 });
      }
      if (!body.imageBase64 || !env.SUPPLIER_GROUP_CHAT_ID || String(body.chat_id) !== env.SUPPLIER_GROUP_CHAT_ID) {
        return new Response("Bad Request", { status: 400 });
      }
      try {
        const binary = atob(body.imageBase64);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
        const extra = body.caption ? { caption: body.caption } : {};
        if (body.reply_to_message_id) extra.reply_to_message_id = body.reply_to_message_id;
        await telegramApi(env.BOT_TOKEN).sendDocumentUpload(
          env.SUPPLIER_GROUP_CHAT_ID,
          bytes,
          body.filename || "hoa-don.png",
          extra,
        );
      } catch (err) {
        console.error("hangve/reply failed:", err);
        return new Response(JSON.stringify({ error: String(err.message || err) }), {
          status: 502,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "content-type": "application/json" } });
    }

    // Pushed BY the desktop app ("Món ăn" -> "📣 Đăng thư mời vào nhóm"): the
    // "Thư mời thưởng món" post (text + the dishes' photos) to ONE fixed group,
    // DISH_GROUP_CHAT_ID -- never a chat id taken from the request. Nothing is
    // posted by itself: only this button reaches it.
    if (url.pathname === "/group/post") {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", { status: 405 });
      }
      const got = request.headers.get("X-Sync-Secret");
      if (!env.SYNC_SECRET || got !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      if (!env.DISH_GROUP_CHAT_ID) {
        return new Response(JSON.stringify({ error: "DISH_GROUP_CHAT_ID chưa được cài đặt trên Worker." }), {
          status: 500,
          headers: { "content-type": "application/json" },
        });
      }
      let body;
      try {
        body = await request.json();
      } catch (_err) {
        return new Response("Bad Request", { status: 400 });
      }
      const images = Array.isArray(body.images) ? body.images : [];
      if (
        typeof body.text !== "string" ||
        !body.text.trim() ||
        body.text.length > 3500 ||
        images.length > 10 ||
        images.some((im) => !im || typeof im.imageBase64 !== "string" || !im.imageBase64)
      ) {
        return new Response("Bad Request", { status: 400 });
      }
      try {
        const tg = telegramApi(env.BOT_TOKEN);
        const html = boldMarkupHtml(body.text);
        const files = images.map((im, i) => {
          const binary = atob(im.imageBase64);
          const bytes = new Uint8Array(binary.length);
          for (let j = 0; j < binary.length; j++) bytes[j] = binary.charCodeAt(j);
          return { bytes, filename: im.filename || `mon${i + 1}.jpg` };
        });
        // A photo caption holds at most 1024 characters; longer text goes as its own message.
        const captionFits = html.length <= 1024;
        // A group split into topics needs the topic's id (DISH_GROUP_THREAD_ID), else the post lands in "General".
        const thread = env.DISH_GROUP_THREAD_ID ? { message_thread_id: env.DISH_GROUP_THREAD_ID } : {};
        const extra = { ...(captionFits ? { caption: html, parse_mode: "HTML", show_caption_above_media: true } : {}), ...thread };
        const sentIds = [];
        if (files.length === 1) {
          sentIds.push((await tg.sendPhotoUpload(env.DISH_GROUP_CHAT_ID, files[0].bytes, files[0].filename, extra)).message_id);
        } else if (files.length > 1) {
          const album = await tg.sendMediaGroupUpload(env.DISH_GROUP_CHAT_ID, files, extra);
          for (const m of Array.isArray(album) ? album : []) sentIds.push(m.message_id);
        }
        if (files.length === 0 || !captionFits) {
          sentIds.push((await tg.sendMessage(env.DISH_GROUP_CHAT_ID, html, { parse_mode: "HTML", ...thread })).message_id);
        }
        // Remember which messages belong to this one post, so "/xoa" on any of them removes them all
        // (an album is several messages). Kept 3 days: Telegram only lets the bot delete within 48h.
        const ids = sentIds.filter((id) => id != null);
        if (ids.length > 1 && env.ORDER_KV) {
          for (const id of ids) {
            await env.ORDER_KV.put(`grppost:${id}`, JSON.stringify(ids), { expirationTtl: 259200 }).catch(() => {});
          }
        }
      } catch (err) {
        console.error("group/post failed:", err);
        return new Response(JSON.stringify({ error: String(err.message || err) }), {
          status: 502,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "content-type": "application/json" } });
    }

    // Pushed BY the desktop app (lần 21, seasonal products) to announce
    // a limited-time item on the public channel ("Đồ khô Bách Khoa").
    // Same SYNC_SECRET auth as the two pull routes above -- one
    // credential for "the app talks to this Worker". The app sends the
    // already-formatted caption and the image's raw bytes (base64) --
    // NOT a public URL: sendPhoto-by-URL would race GitHub Pages'
    // deploy delay right after "Cập nhật website giá", and silently
    // show a stale cached photo after a re-post with a swapped image.
    // This route doesn't touch the catalog or KV at all, just relays
    // the upload to Telegram.
    if (url.pathname === "/channel/announce") {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", { status: 405 });
      }
      const got = request.headers.get("X-Sync-Secret");
      if (!env.SYNC_SECRET || got !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      if (!env.CHANNEL_CHAT_ID) {
        return new Response(JSON.stringify({ error: "CHANNEL_CHAT_ID chưa được cài đặt trên Worker." }), {
          status: 500,
          headers: { "content-type": "application/json" },
        });
      }
      let body;
      try {
        body = await request.json();
      } catch (_err) {
        return new Response("Bad Request", { status: 400 });
      }
      if (!body.imageBase64 || !body.caption) {
        return new Response("Bad Request", { status: 400 });
      }
      try {
        const binary = atob(body.imageBase64);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
        const tg = telegramApi(env.BOT_TOKEN);
        await tg.sendPhotoUpload(env.CHANNEL_CHAT_ID, bytes, body.filename || "product.jpg", {
          caption: body.caption,
        });
      } catch (err) {
        console.error("channel/announce sendPhoto failed:", err);
        return new Response(JSON.stringify({ error: String(err.message || err) }), {
          status: 502,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }

    // Pushed BY the desktop app (request 25/10/2026) once the owner
    // links a closed order batch to the supplier invoice(s) that
    // fulfil it -- "hàng đã về" DMs, one per customer, each only
    // listing that customer's own lines (CLAUDE.md section 6's privacy
    // rule -- shop.core.arrival_notify builds the text, this route
    // never sees the catalog or anyone else's order). Same SYNC_SECRET
    // auth as the other app<->Worker routes above.
    // Star ratings of pre-order dishes (12/12/2026): the app POSTs who to ask, and pulls the
    // votes. Same SYNC_SECRET as the other app<->Worker routes.
    if (url.pathname === "/notify/rating" || url.pathname === "/sync/ratings") {
      const isPush = url.pathname === "/notify/rating";
      if (request.method !== (isPush ? "POST" : "GET")) {
        return new Response("Method Not Allowed", { status: 405 });
      }
      if (!env.SYNC_SECRET || request.headers.get("X-Sync-Secret") !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      let payload;
      if (isPush) {
        let body;
        try {
          body = await request.json();
        } catch (_err) {
          return new Response("Bad Request", { status: 400 });
        }
        if (!Array.isArray(body.jobs)) return new Response("Bad Request", { status: 400 });
        payload = { results: await storeRatingJobs(env, body.jobs) };
      } else {
        payload = { ratings: await listRatings(env), comments: await listComments(env) };
      }
      return new Response(JSON.stringify(payload), { status: 200, headers: { "content-type": "application/json" } });
    }

    // Invoices the owner can send from the phone (12/12/2026): the app pushes the list and pulls
    // the ids already sent. Same SYNC_SECRET as the other app<->Worker routes.
    if (url.pathname === "/sync/invoices" || url.pathname === "/sync/invoice-sent") {
      const isPush = url.pathname === "/sync/invoices";
      if (request.method !== (isPush ? "POST" : "GET")) {
        return new Response("Method Not Allowed", { status: 405 });
      }
      if (!env.SYNC_SECRET || request.headers.get("X-Sync-Secret") !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      let payload;
      if (isPush) {
        let body;
        try {
          body = await request.json();
        } catch (_err) {
          return new Response("Bad Request", { status: 400 });
        }
        if (!Array.isArray(body.items)) return new Response("Bad Request", { status: 400 });
        payload = { stored: await storeInvoiceSnapshot(env, body.items) };
        if (Array.isArray(body.debts)) payload.debts = await storeDebtSnapshot(env, body.debts);
        if (Array.isArray(body.reopenable)) payload.reopenable = await storeReopenable(env, body.reopenable);
      } else {
        payload = { sent: await listSentInvoices(env) };
      }
      return new Response(JSON.stringify(payload), { status: 200, headers: { "content-type": "application/json" } });
    }

    // Payments the owner confirmed in the bot (/thanhtoan): the app pulls them, books them in the
    // ledger and acks the result. Same SYNC_SECRET.
    if (url.pathname === "/sync/commands" || url.pathname === "/sync/commands/ack") {
      const isAck = url.pathname === "/sync/commands/ack";
      if (request.method !== (isAck ? "POST" : "GET")) {
        return new Response("Method Not Allowed", { status: 405 });
      }
      if (!env.SYNC_SECRET || request.headers.get("X-Sync-Secret") !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      let payload;
      if (isAck) {
        let body;
        try {
          body = await request.json();
        } catch (_err) {
          return new Response("Bad Request", { status: 400 });
        }
        if (!Array.isArray(body.results)) return new Response("Bad Request", { status: 400 });
        payload = { acked: await ackPayCommands(env, telegramApi(env.BOT_TOKEN), body.results) };
      } else {
        payload = { commands: await listPayCommands(env) };
      }
      return new Response(JSON.stringify(payload), { status: 200, headers: { "content-type": "application/json" } });
    }

    if (url.pathname === "/notify/arrival") {
      if (request.method !== "POST") {
        return new Response("Method Not Allowed", { status: 405 });
      }
      const got = request.headers.get("X-Sync-Secret");
      if (!env.SYNC_SECRET || got !== env.SYNC_SECRET) {
        return new Response("Forbidden", { status: 403 });
      }
      let body;
      try {
        body = await request.json();
      } catch (_err) {
        return new Response("Bad Request", { status: 400 });
      }
      if (!Array.isArray(body.messages)) {
        return new Response("Bad Request", { status: 400 });
      }
      const results = await sendArrivalMessages(env, body.messages);
      return new Response(JSON.stringify({ results }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }

    if (request.method !== "POST") {
      // Visiting the Worker's URL directly (e.g. a health check) --
      // never a real Telegram update.
      return new Response("OK", { status: 200 });
    }

    // Telegram echoes back whatever secret_token was set on
    // setWebhook, on every request -- rejects anything else before it
    // touches the catalog fetch or KV. Fail CLOSED: a forgotten
    // WEBHOOK_SECRET must reject every request, not silently accept
    // them (that would let anyone spam the admin / burn the KV write
    // quota by POSTing fake updates straight to the Worker's public
    // URL). See README.md step 6.
    const got = request.headers.get("X-Telegram-Bot-Api-Secret-Token");
    if (!env.WEBHOOK_SECRET || got !== env.WEBHOOK_SECRET) {
      return new Response("Forbidden", { status: 403 });
    }

    let update;
    try {
      update = await request.json();
    } catch (_err) {
      return new Response("Bad Request", { status: 400 });
    }

    try {
      await handleUpdate(update, env);
    } catch (err) {
      // Telegram retries webhook deliveries that don't return 200, so
      // a bug here must never turn into a retry storm -- log and still
      // answer OK.
      console.error("handleUpdate failed:", err);
    }

    return new Response("OK", { status: 200 });
  },
};
