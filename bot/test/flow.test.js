// End-to-end tests driving the actual Worker entry point (src/index.js)
// through handlers.js, orderStore.js and telegram.js -- the files the
// pure-function tests in cart.test.js / catalog.test.js / orderParser.test.js
// never touch. No real network and no real Cloudflare: `fetch` is
// stubbed, and ORDER_KV is a plain Map with the 3 methods the code uses.
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";

const CATALOG = {
  updated_at: "2026-10-19T00:00:00Z",
  currency: "RUB",
  items: [
    { code: "BUN01", name: "Bún khô", unit: "gói", price: 161 },
    { code: "BADAV1", name: "Bánh Đa Nem Vuông Thanh Thủy", unit: "gói", price: 120 },
  ],
};

const WEBSITE_ORDER_TEXT = [
  "Đơn đặt hàng từ website:",
  "BUN01 x2 — Bún khô",
  "BADAV1 x1 — Bánh Đa Nem Vuông Thanh Thủy",
  "—",
  "Tổng ước tính: 442 ₽",
].join("\n");

function makeKv() {
  const store = new Map();
  return {
    async get(key) {
      return store.has(key) ? store.get(key) : null;
    },
    async put(key, value) {
      store.set(key, value);
    },
    async delete(key) {
      store.delete(key);
    },
    // Minimal stand-in for Cloudflare KV's list({prefix}) -- no
    // pagination (tests never need more than a handful of keys), just
    // enough shape (`keys`, `list_complete`) for onlineOrdersSync.js.
    async list({ prefix = "" } = {}) {
      const keys = [...store.keys()].filter((k) => k.startsWith(prefix)).map((name) => ({ name }));
      return { keys, list_complete: true, cursor: undefined };
    },
    _store: store,
  };
}

function makeEnv(overrides = {}) {
  return {
    BOT_TOKEN: "test-token",
    WEBHOOK_SECRET: "test-secret",
    CATALOG_URL: "https://example.test/products.json",
    SITE_BASE_URL: "https://example.test/",
    CONTACT_URL: "https://t.me/sellertest",
    ORDER_KV: makeKv(),
    ...overrides,
  };
}

function stubFetch(calls, telegramReplies = {}) {
  let nextMessageId = 1;
  return async (url, init) => {
    const href = typeof url === "string" ? url : url.toString();
    if (href.includes("example.test/products.json")) {
      return new Response(JSON.stringify(CATALOG), { status: 200 });
    }
    // Telegram's binary file-download endpoint (/file/bot<token>/...) --
    // a different URL shape from the JSON Bot API below, used by
    // getFile/downloadFile for "/hangve" (lần 20).
    if (href.includes("/file/bot")) {
      calls.push({ method: "downloadFile", url: href });
      const bytes = telegramReplies.downloadFile?.bytes || new Uint8Array([0xff, 0xd8, 0xff, 1, 2, 3]);
      return new Response(bytes, { status: 200 });
    }
    if (href.includes("api.telegram.org")) {
      const method = href.split("/").pop();
      // sendPhotoUpload (lần 21) posts multipart/form-data, not JSON --
      // flatten it into a plain object for assertions, keeping the
      // photo Blob itself so a test can check its size/bytes.
      let body;
      if (init?.body instanceof FormData) {
        body = {};
        for (const [key, value] of init.body.entries()) body[key] = value;
      } else {
        body = init?.body ? JSON.parse(init.body) : {};
      }
      calls.push({ method, body });
      const reply = telegramReplies[method];
      if (reply?.throw) {
        return new Response(JSON.stringify({ ok: false, description: reply.description }), { status: 400 });
      }
      const result = method === "sendMessage" ? { message_id: nextMessageId++ } : reply?.result || {};
      return new Response(JSON.stringify({ ok: true, result }), { status: 200 });
    }
    throw new Error(`Unexpected fetch: ${href}`);
  };
}

function telegramUpdate(overrides) {
  return { update_id: 1, ...overrides };
}

function post(env, update, secret = "test-secret") {
  return worker.fetch(
    new Request("https://example.test/", {
      method: "POST",
      headers: { "X-Telegram-Bot-Api-Secret-Token": secret, "content-type": "application/json" },
      body: JSON.stringify(update),
    }),
    env,
    {},
  );
}

function getSyncOrders(env, secret, since) {
  const qs = since ? `?since=${encodeURIComponent(since)}` : "";
  return worker.fetch(
    new Request(`https://example.test/sync/orders${qs}`, {
      method: "GET",
      headers: secret != null ? { "X-Sync-Secret": secret } : {},
    }),
    env,
    {},
  );
}

function getSyncPhotos(env, secret, since) {
  const qs = since ? `?since=${encodeURIComponent(since)}` : "";
  return worker.fetch(
    new Request(`https://example.test/sync/photos${qs}`, {
      method: "GET",
      headers: secret != null ? { "X-Sync-Secret": secret } : {},
    }),
    env,
    {},
  );
}

function postChannelAnnounce(env, secret, body) {
  return worker.fetch(
    new Request("https://example.test/channel/announce", {
      method: "POST",
      headers: {
        ...(secret != null ? { "X-Sync-Secret": secret } : {}),
        "content-type": "application/json",
      },
      body: JSON.stringify(body),
    }),
    env,
    {},
  );
}

function postNotifyArrival(env, secret, body) {
  return worker.fetch(
    new Request("https://example.test/notify/arrival", {
      method: "POST",
      headers: {
        ...(secret != null ? { "X-Sync-Secret": secret } : {}),
        "content-type": "application/json",
      },
      body: JSON.stringify(body),
    }),
    env,
    {},
  );
}

test("a wrong webhook secret is rejected with 403 and never calls Telegram", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv();
  const res = await post(env, telegramUpdate({ message: { chat: { id: 1 }, text: "/start", from: { id: 1 } } }), "wrong");
  assert.equal(res.status, 403);
  assert.equal(calls.length, 0);
});

test("a missing WEBHOOK_SECRET fails closed (never silently accepts)", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ WEBHOOK_SECRET: undefined });
  const res = await post(env, telegramUpdate({ message: { chat: { id: 1 }, text: "/start", from: { id: 1 } } }));
  assert.equal(res.status, 403);
  assert.equal(calls.length, 0);
});

test("/start gives the customer a persistent web_app keyboard button, not a menu", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv();
  await post(env, telegramUpdate({ message: { chat: { id: 1 }, text: "/start", from: { id: 1 } } }));
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.ok(sent);
  assert.equal(sent.body.reply_markup.keyboard[0][0].web_app.url, env.SITE_BASE_URL);
});

test("the order button stays open (is_persistent), has a plain big label, and /start explains the 3 steps", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv();
  await post(env, telegramUpdate({ message: { chat: { id: 1 }, text: "/start", from: { id: 1 } } }));
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.equal(sent.body.reply_markup.is_persistent, true);
  assert.match(sent.body.reply_markup.keyboard[0][0].text, /ĐẶT HÀNG/);
  assert.ok(sent.body.reply_markup.input_field_placeholder);
  assert.match(sent.body.text, /3 BƯỚC/);
  assert.match(sent.body.text, /Không thấy nút/);
});

test("plain text that isn't the website's order format also gets the website keyboard", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv();
  await post(env, telegramUpdate({ message: { chat: { id: 1 }, text: "Tôi muốn đặt 2 chai nước mắm", from: { id: 1 } } }));
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.ok(sent.body.reply_markup.keyboard[0][0].web_app.url);
});

test("an unrecognized callback_query (from a message sent before this bot stopped having menus) gets the keyboard too", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv();
  await post(env, telegramUpdate({ callback_query: { id: "cb1", data: "cat:0", message: { chat: { id: 1 } }, from: { id: 1 } } }));
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.ok(sent.body.reply_markup.keyboard[0][0].web_app.url);
});

test("/myid and /contact reply without ever fetching the catalog", async (t) => {
  const calls = [];
  const fetchStub = async (url, init) => {
    const href = typeof url === "string" ? url : url.toString();
    if (href.includes("products.json")) throw new Error("should not fetch the catalog for /myid or /contact");
    if (href.includes("api.telegram.org")) {
      calls.push(JSON.parse(init?.body || "{}"));
      return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
    }
    throw new Error(`unexpected fetch ${href}`);
  };
  t.mock.method(globalThis, "fetch", fetchStub);
  const env = makeEnv();
  const res1 = await post(env, telegramUpdate({ message: { chat: { id: 42 }, text: "/myid", from: { id: 42 } } }));
  assert.equal(res1.status, 200);
  assert.ok(calls.some((c) => c.text.includes("42")));

  const res2 = await post(env, telegramUpdate({ message: { chat: { id: 42 }, text: "/contact", from: { id: 42 } } }));
  assert.equal(res2.status, 200);
  assert.ok(calls.some((c) => c.text.includes(env.CONTACT_URL)));
});

// How the owner gets CHANNEL_CHAT_ID (lần 21): a channel has no
// in-channel /myid (channel posts never reach this bot's handler, and
// posting there would notify every subscriber) -- forwarding one post
// into the bot's private chat is the private alternative.
test("the admin forwarding a channel post to the bot's private chat replies with that channel's id", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const res = await post(
    env,
    telegramUpdate({
      message: {
        chat: { id: 999 },
        from: { id: 999 },
        forward_origin: { type: "channel", chat: { id: -1001234567890, title: "Đồ khô Bách Khoa" }, date: 1 },
      },
    }),
  );
  assert.equal(res.status, 200);
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.match(sent.body.text, /-1001234567890/);
  assert.match(sent.body.text, /Đồ khô Bách Khoa/);
});

test("the admin forwarding a channel post via the older forward_from_chat field also works", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await post(
    env,
    telegramUpdate({
      message: {
        chat: { id: 999 },
        from: { id: 999 },
        forward_from_chat: { type: "channel", id: -1009876543210, title: "Đồ khô Bách Khoa" },
      },
    }),
  );
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.match(sent.body.text, /-1009876543210/);
});

test("a customer forwarding a channel post (seasonal-product announcement) gets the order keyboard, not a raw chat id", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" }); // customer chat id (42) is NOT the admin
  await post(
    env,
    telegramUpdate({
      message: {
        chat: { id: 42 },
        from: { id: 42 },
        forward_origin: { type: "channel", chat: { id: -1001234567890, title: "Đồ khô Bách Khoa" }, date: 1 },
      },
    }),
  );
  const sent = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === 42);
  assert.ok(sent.body.reply_markup.keyboard, "should get the normal order keyboard, not a channel-id reply");
  assert.doesNotMatch(sent.body.text, /-1001234567890/);
});

test("a website order message replaces the pending order and prompts for a phone confirmation in the SAME reply -- no extra /cart step", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv();
  const chatId = 7;

  await post(env, telegramUpdate({ message: { chat: { id: chatId }, from: { id: chatId }, text: WEBSITE_ORDER_TEXT } }));

  assert.deepEqual(JSON.parse(env.ORDER_KV._store.get(`order:${chatId}`)), { BUN01: 2, BADAV1: 1 });
  const sent = calls.filter((c) => c.method === "sendMessage");
  assert.equal(sent.length, 2, "order summary, then the phone/skip confirmation, in the same reply");
  assert.ok(sent[0].body.text.includes("BUN01 x2 — Bún khô"));
  assert.deepEqual(
    sent[0].body.reply_markup,
    { remove_keyboard: true },
    "the order button must not be usable while this order sits unconfirmed",
  );
  const buttons = sent[1].body.reply_markup.inline_keyboard.flat();
  assert.ok(buttons.some((b) => b.callback_data === "checkout:skip"));
  assert.ok(buttons.some((b) => b.callback_data === "checkout:phone"));
});

test("sending the same website order twice does not double the quantities", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv();
  const chatId = 13;

  await post(env, telegramUpdate({ message: { chat: { id: chatId }, from: { id: chatId }, text: WEBSITE_ORDER_TEXT } }));
  await post(env, telegramUpdate({ message: { chat: { id: chatId }, from: { id: chatId }, text: WEBSITE_ORDER_TEXT } }));

  assert.deepEqual(JSON.parse(env.ORDER_KV._store.get(`order:${chatId}`)), { BUN01: 2, BADAV1: 1 });
});

test("a code the catalog no longer has is reported as dropped, not silently ignored", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv();
  const text = ["BUN01 x1 — Bún khô", "GONE01 x1 — Đã ngừng bán", "—", "Tổng ước tính: 161 ₽"].join("\n");
  await post(env, telegramUpdate({ message: { chat: { id: 20 }, from: { id: 20 }, text } }));
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.ok(sent.body.text.includes("GONE01"));
});

test("checkout keeps the order and tells the customer, if the admin send fails (admin never pressed /start)", async (t) => {
  const calls = [];
  const fetchStub = async (url, init) => {
    const href = typeof url === "string" ? url : url.toString();
    if (href.includes("products.json")) return new Response(JSON.stringify(CATALOG), { status: 200 });
    if (href.includes("api.telegram.org")) {
      const method = href.split("/").pop();
      const body = init?.body ? JSON.parse(init.body) : {};
      calls.push({ method, body });
      if (method === "sendMessage" && body.chat_id === "999") {
        return new Response(JSON.stringify({ ok: false, description: "chat not found" }), { status: 400 });
      }
      return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
    }
    throw new Error(`Unexpected fetch: ${href}`);
  };
  t.mock.method(globalThis, "fetch", fetchStub);
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 8;
  await env.ORDER_KV.put(`order:${chatId}`, JSON.stringify({ BUN01: 1 }));

  await post(
    env,
    telegramUpdate({
      message: { chat: { id: chatId }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: chatId, first_name: "Khach" } },
    }),
  );

  assert.ok(env.ORDER_KV._store.has(`order:${chatId}`), "a failed admin send must not lose the customer's order");
  const toCustomer = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === chatId);
  assert.ok(toCustomer, "the customer must still get a reply when the admin send fails");
  assert.ok(toCustomer.body.text.includes(env.CONTACT_URL));
});

test("checkout with no ADMIN_CHAT_ID configured gives the customer a fallback instead of silently failing", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv(); // no ADMIN_CHAT_ID
  const chatId = 9;
  await env.ORDER_KV.put(`order:${chatId}`, JSON.stringify({ BUN01: 1 }));

  await post(
    env,
    telegramUpdate({
      message: { chat: { id: chatId }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: chatId, first_name: "Khach" } },
    }),
  );

  const fallback = calls.find((c) => c.method === "sendMessage" && c.body.text.includes(env.CONTACT_URL));
  assert.ok(fallback);
});

function webAppUpdate(chatId, lines) {
  return telegramUpdate({
    message: {
      chat: { id: chatId },
      from: { id: chatId, first_name: "Khach" },
      web_app_data: { data: JSON.stringify({ lines }), button_text: "🛒 Đặt hàng" },
    },
  });
}

test("a Mini App order (web_app_data) still asks for a phone confirmation the first time, same as a website-text order", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 30;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 2 }]));

  assert.deepEqual(JSON.parse(env.ORDER_KV._store.get(`order:${chatId}`)), { BUN01: 2 });
  const confirmMsg = calls.find(
    (c) => c.method === "sendMessage" && c.body.chat_id === chatId && c.body.reply_markup?.inline_keyboard,
  );
  assert.ok(confirmMsg, "expected the inline phone/skip confirmation");
  assert.ok(!calls.some((c) => c.method === "sendMessage" && c.body.chat_id === "999"), "must not forward before the phone question is answered");
});

test("tapping '📞 Gửi kèm số điện thoại' brings up a one-button reply keyboard to actually share the contact, and strips the confirm buttons", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 35;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 1 }]));
  calls.length = 0;

  await post(
    env,
    telegramUpdate({
      callback_query: {
        id: "cb-phone",
        data: "checkout:phone",
        message: { chat: { id: chatId }, message_id: 2 },
        from: { id: chatId, first_name: "Khach" },
      },
    }),
  );

  assert.ok(
    !calls.some((c) => c.method === "sendMessage" && c.body.chat_id === "999"),
    "must not forward yet -- still waiting for the actual contact share",
  );
  const sent = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === chatId);
  assert.ok(sent.body.reply_markup.keyboard.some((row) => row.some((btn) => btn.request_contact)));
  assert.ok(
    calls.some((c) => c.method === "editMessageReplyMarkup"),
    "the confirm buttons must be stripped so a double-tap can't fire checkout twice",
  );
});

test("tapping '✅ Gửi đơn, chỉ liên hệ qua Telegram' checks out immediately, same as typing the old skip text", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 36;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 1 }]));
  calls.length = 0;

  await post(
    env,
    telegramUpdate({
      callback_query: {
        id: "cb-skip",
        data: "checkout:skip",
        message: { chat: { id: chatId }, message_id: 2 },
        from: { id: chatId, first_name: "Khach" },
      },
    }),
  );

  const toAdmin = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === "999");
  assert.ok(toAdmin, "checkout:skip must forward the order to the admin");
  assert.ok(!env.ORDER_KV._store.has(`order:${chatId}`));
});

test("once a customer has answered the phone question, later Mini App orders forward with zero prompts", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 31;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 1 }]));
  await post(
    env,
    telegramUpdate({
      message: { chat: { id: chatId }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: chatId, first_name: "Khach" } },
    }),
  );
  calls.length = 0; // only care about what happens from here on

  await post(env, webAppUpdate(chatId, [{ code: "BADAV1", qty: 3 }]));

  const toAdmin = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === "999");
  assert.ok(toAdmin, "the second order must reach the admin with no extra round trip");
  assert.ok(toAdmin.body.text.includes("BADAV1 x3"));
  const toCustomer = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === chatId);
  assert.ok(!toCustomer.body.reply_markup.keyboard.some((row) => row.some((btn) => btn.request_contact)), "must not ask again");
  assert.ok(toCustomer.body.reply_markup.keyboard[0][0].web_app, "the order button must come back for next time");
  assert.ok(
    toCustomer.body.text.includes("BADAV1 x3"),
    "this confirmation is the customer's ONLY look at the order (no prompt happened in between), so it must show what was actually sent",
  );
});

test("a remembered customer's auto-forward still reports a dropped (discontinued) code, not just a bare confirmation", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 34;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 1 }]));
  await post(
    env,
    telegramUpdate({
      message: { chat: { id: chatId }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: chatId, first_name: "Khach" } },
    }),
  );
  calls.length = 0;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 1 }, { code: "GONE01", qty: 2 }]));

  const toCustomer = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === chatId);
  assert.ok(toCustomer.body.text.includes("BUN01"));
  assert.ok(toCustomer.body.text.includes("GONE01"));
});

test("/doisdt forgets the remembered answer so the next order asks again", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 32;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 1 }]));
  await post(
    env,
    telegramUpdate({
      message: { chat: { id: chatId }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: chatId, first_name: "Khach" } },
    }),
  );
  await post(env, telegramUpdate({ message: { chat: { id: chatId }, text: "/doisdt", from: { id: chatId } } }));
  calls.length = 0;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 1 }]));

  const toCustomer = calls.find(
    (c) => c.method === "sendMessage" && c.body.chat_id === chatId && c.body.reply_markup?.inline_keyboard,
  );
  assert.ok(toCustomer, "must ask again after /doisdt");
  assert.ok(
    !calls.some((c) => c.method === "sendMessage" && c.body.chat_id === "999"),
    "must not forward before re-answering",
  );
});

test("malformed web_app_data data falls back to the website keyboard instead of throwing", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv();
  const res = await post(
    env,
    telegramUpdate({
      message: { chat: { id: 33 }, from: { id: 33 }, web_app_data: { data: "not json", button_text: "x" } },
    }),
  );
  assert.equal(res.status, 200);
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.ok(sent.body.reply_markup.keyboard[0][0].web_app.url);
});

test("sharing a phone number includes it in the order sent to the admin, and clears the pending order", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 10;
  await env.ORDER_KV.put(`order:${chatId}`, JSON.stringify({ BUN01: 1 }));

  await post(
    env,
    telegramUpdate({
      message: {
        chat: { id: chatId },
        from: { id: chatId, first_name: "Khach" },
        contact: { phone_number: "+79990001122", user_id: chatId },
      },
    }),
  );

  const toAdmin = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === "999");
  assert.ok(toAdmin.body.text.includes("SĐT: +79990001122"));
  assert.ok(!env.ORDER_KV._store.has(`order:${chatId}`));
});

test("/xoatinnhan (admin only) batch-deletes tracked admin-chat messages and reports how many", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });

  // A couple of order forwards land in the admin's chat...
  await post(env, webAppUpdate(999, [{ code: "BUN01", qty: 1 }]));
  await post(
    env,
    telegramUpdate({ message: { chat: { id: 999 }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: 999, first_name: "Admin" } } }),
  );
  calls.length = 0;

  await post(env, telegramUpdate({ message: { chat: { id: 999 }, text: "/xoatinnhan", from: { id: 999 } } }));

  const deleteCall = calls.find((c) => c.method === "deleteMessages");
  assert.ok(deleteCall, "expected a deleteMessages call");
  assert.equal(deleteCall.body.chat_id, 999);
  assert.ok(deleteCall.body.message_ids.length > 0);
  const confirm = calls.find((c) => c.method === "sendMessage" && c.body.text.includes("Đã dọn"));
  assert.ok(confirm);
});

test("/xoatinnhan does nothing (just the usual keyboard) for anyone other than the admin", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });

  await post(env, telegramUpdate({ message: { chat: { id: 5 }, text: "/xoatinnhan", from: { id: 5 } } }));

  assert.ok(!calls.some((c) => c.method === "deleteMessages"));
});

test("GET /sync/orders rejects a missing or wrong secret, and never touches KV", async (t) => {
  const env = makeEnv({ SYNC_SECRET: "sync-secret" });
  const noSecretRes = await getSyncOrders(env, null);
  assert.equal(noSecretRes.status, 403);
  const wrongSecretRes = await getSyncOrders(env, "nope");
  assert.equal(wrongSecretRes.status, 403);
});

test("GET /sync/orders fails closed when SYNC_SECRET isn't configured at all", async (t) => {
  const env = makeEnv(); // no SYNC_SECRET
  const res = await getSyncOrders(env, "anything");
  assert.equal(res.status, 403);
});

function supplierPhotoUpdate(chatId, caption, { date = 1_761_000_000, fileUniqueId = "l1", asDocument = false } = {}) {
  return telegramUpdate({
    message: {
      chat: { id: chatId, type: "supergroup" },
      from: { id: chatId, first_name: "Quan ly" },
      date,
      caption,
      ...(asDocument
        ? { document: { file_id: "doc1", file_unique_id: fileUniqueId, mime_type: "image/jpeg" } }
        : {
            photo: [
              { file_id: "small", file_unique_id: "s1", width: 90, height: 90 },
              { file_id: "large", file_unique_id: fileUniqueId, width: 1600, height: 1200 },
            ],
          }),
    },
  });
}

test("a photo with \"/hangve\" caption in the supplier group is saved and acknowledged", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls, { getFile: { result: { file_path: "photos/file_1.jpg" } } }));
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555", SYNC_SECRET: "sync-secret" });

  await post(env, supplierPhotoUpdate(555, "/hangve đợt về 25/10, thiếu BUN01"));

  // Used the LARGEST photo size, not the thumbnail.
  const getFileCall = calls.find((c) => c.method === "getFile");
  assert.equal(getFileCall.body.file_id, "large");
  const downloadCall = calls.find((c) => c.method === "downloadFile");
  assert.ok(downloadCall.url.includes("photos/file_1.jpg"));

  const sent = calls.find((c) => c.method === "sendMessage");
  assert.ok(sent.body.text.includes("Đã nhận ảnh"));

  const res = await getSyncPhotos(env, "sync-secret");
  const { photos } = await res.json();
  assert.equal(photos.length, 1);
  assert.equal(photos[0].note, "đợt về 25/10, thiếu BUN01");
  assert.ok(photos[0].data); // base64 bytes present
});

test("the supplier group bot stays silent for anything that isn't a /hangve photo (no customer-facing replies)", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555" });

  // Plain chat text -- must NOT get the usual "sendWelcome" keyboard;
  // this is an internal group, not a customer-facing chat.
  await post(env, telegramUpdate({ message: { chat: { id: 555 }, text: "họp lúc 3h nhé", from: { id: 1 } } }));
  assert.equal(calls.length, 0);

  // A photo with no caption, or a caption that isn't the command.
  await post(env, supplierPhotoUpdate(555, undefined));
  await post(env, supplierPhotoUpdate(555, "ảnh vui thôi"));
  assert.equal(calls.length, 0);
});

test("GET /sync/photos rejects a missing or wrong secret", async (t) => {
  const env = makeEnv({ SYNC_SECRET: "sync-secret" });
  assert.equal((await getSyncPhotos(env, null)).status, 403);
  assert.equal((await getSyncPhotos(env, "nope")).status, 403);
});

test("GET /sync/photos with since only returns strictly newer photos", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls, { getFile: { result: { file_path: "p.jpg" } } }));
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555", SYNC_SECRET: "sync-secret" });

  // Keys are built from the message's own `date` (see supplierPhotoSync.js),
  // so distinct dates -- not a real-time sleep -- is what makes the
  // ordering deterministic here.
  await post(env, supplierPhotoUpdate(555, "/hangve first", { date: 1_761_000_000, fileUniqueId: "f1" }));
  const firstKey = (await (await getSyncPhotos(env, "sync-secret")).json()).photos[0].key;
  await post(env, supplierPhotoUpdate(555, "/hangve second", { date: 1_761_000_100, fileUniqueId: "f2" }));

  const onlyNew = (await (await getSyncPhotos(env, "sync-secret", firstKey)).json()).photos;
  assert.deepEqual(
    onlyNew.map((p) => p.note),
    ["second"],
  );
});

test("the SAME Telegram webhook redelivery (same message) overwrites one KV entry, not two", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls, { getFile: { result: { file_path: "p.jpg" } } }));
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555", SYNC_SECRET: "sync-secret" });

  const update = supplierPhotoUpdate(555, "/hangve retry test", { date: 1_761_000_200, fileUniqueId: "same-file" });
  await post(env, update);
  await post(env, update); // Telegram retries on a timeout -- identical update_id/message

  const { photos } = await (await getSyncPhotos(env, "sync-secret")).json();
  assert.equal(photos.length, 1);
});

test("/hangve sent as a File (document) is accepted, not just Photo", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls, { getFile: { result: { file_path: "d.jpg" } } }));
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555", SYNC_SECRET: "sync-secret" });

  await post(env, supplierPhotoUpdate(555, "/hangve as file", { asDocument: true }));

  const { photos } = await (await getSyncPhotos(env, "sync-secret")).json();
  assert.equal(photos.length, 1);
});

test("/hangve sent as a HEIC file is rejected with a clear reply, not silently saved as unreadable", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555" });

  await post(
    env,
    telegramUpdate({
      message: {
        chat: { id: 555, type: "supergroup" },
        from: { id: 555 },
        date: 1_761_000_500,
        caption: "/hangve iphone file",
        document: { file_id: "heic1", file_unique_id: "h1", mime_type: "image/heic" },
      },
    }),
  );

  assert.equal(calls.filter((c) => c.method === "getFile").length, 0); // never even tried to download it
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.ok(sent.body.text.includes("Gửi dạng Ảnh"));
});

test("/hangve with no photo or document attached gets an explicit reply, not silence", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555" });

  await post(
    env,
    telegramUpdate({
      message: { chat: { id: 555, type: "supergroup" }, from: { id: 555 }, date: 1_761_000_300, text: "/hangve quên gửi ảnh" },
    }),
  );

  const sent = calls.find((c) => c.method === "sendMessage");
  assert.ok(sent);
  assert.ok(sent.body.text.includes("Chưa thấy ảnh"));
});

test("a group the bot is a member of (not the supplier group) stays silent except /myid -- e.g. Telegram's own \"bot added\" service message", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555" }); // a DIFFERENT group, id 777, is not this one

  // Telegram's "bot was added to group" service message has no .text.
  await post(
    env,
    telegramUpdate({
      message: { chat: { id: 777, type: "group" }, from: { id: 1 }, date: 1_761_000_400, new_chat_members: [{ id: 999 }] },
    }),
  );
  assert.equal(calls.length, 0);

  // Ordinary group chatter must not get the customer welcome keyboard.
  await post(
    env,
    telegramUpdate({ message: { chat: { id: 777, type: "group" }, from: { id: 1 }, date: 1_761_000_401, text: "ai đi lấy hàng hôm nay" } }),
  );
  assert.equal(calls.length, 0);

  // /myid still works, so the owner can find a NEW group's chat id.
  await post(env, telegramUpdate({ message: { chat: { id: 777, type: "group" }, from: { id: 1 }, date: 1_761_000_402, text: "/myid" } }));
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.ok(sent.body.text.includes("777"));
});

test("a checkout writes a sync record the app can pull, independent of whether the admin Telegram send succeeds", async (t) => {
  const calls = [];
  const fetchStub = async (url, init) => {
    const href = typeof url === "string" ? url : url.toString();
    if (href.includes("products.json")) return new Response(JSON.stringify(CATALOG), { status: 200 });
    if (href.includes("api.telegram.org")) {
      const method = href.split("/").pop();
      const body = init?.body ? JSON.parse(init.body) : {};
      calls.push({ method, body });
      if (method === "sendMessage" && body.chat_id === "999") {
        return new Response(JSON.stringify({ ok: false, description: "chat not found" }), { status: 400 });
      }
      return new Response(JSON.stringify({ ok: true, result: { message_id: 1 } }), { status: 200 });
    }
    throw new Error(`Unexpected fetch: ${href}`);
  };
  t.mock.method(globalThis, "fetch", fetchStub);
  const env = makeEnv({ ADMIN_CHAT_ID: "999", SYNC_SECRET: "sync-secret" });
  const chatId = 40;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 2 }]));
  await post(
    env,
    telegramUpdate({ message: { chat: { id: chatId }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: chatId, first_name: "Khach" } } }),
  );

  const res = await getSyncOrders(env, "sync-secret");
  assert.equal(res.status, 200);
  const { orders } = await res.json();
  assert.equal(orders.length, 1);
  assert.equal(orders[0].telegram_chat_id, chatId);
  assert.deepEqual(orders[0].lines, [{ code: "BUN01", qty: 2, name: "Bún khô", price: 161 }]);
  assert.equal(orders[0].total_estimated, 322);
});

test("after a completed order, the order button's URL carries a reorder shortcut for that same customer only", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 50;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 2 }, { code: "BADAV1", qty: 1 }]));
  await post(
    env,
    telegramUpdate({ message: { chat: { id: chatId }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: chatId, first_name: "Khach" } } }),
  );
  calls.length = 0;

  await post(env, telegramUpdate({ message: { chat: { id: chatId }, text: "/start", from: { id: chatId } } }));
  const sent = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === chatId);
  const url = new URL(sent.body.reply_markup.keyboard[0][0].web_app.url);
  assert.equal(url.searchParams.get("last"), "BUN01:2,BADAV1:1");
  // Not "hay mua" yet -- that needs a SECOND separate order with the
  // same code (see orderHistory.js's MIN_ORDERS_FOR_TOP), so one order
  // alone must not carry a `top` hint.
  assert.equal(url.searchParams.get("top"), null);

  // A different, brand-new customer must not see any of this.
  const other = await post(env, telegramUpdate({ message: { chat: { id: 51 }, text: "/start", from: { id: 51 } } }));
  assert.equal(other.status, 200);
  const sentOther = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === 51);
  assert.equal(sentOther.body.reply_markup.keyboard[0][0].web_app.url, env.SITE_BASE_URL);
});

test("a code only becomes a \"hay mua\" (top) hint after a SECOND separate order containing it", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const chatId = 52;

  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 1 }]));
  await post(env, telegramUpdate({ message: { chat: { id: chatId }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: chatId } } }));
  await post(env, webAppUpdate(chatId, [{ code: "BUN01", qty: 1 }]));
  calls.length = 0;

  await post(env, telegramUpdate({ message: { chat: { id: chatId }, text: "/start", from: { id: chatId } } }));
  const sent = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === chatId);
  const url = new URL(sent.body.reply_markup.keyboard[0][0].web_app.url);
  assert.equal(url.searchParams.get("top"), "BUN01");
});

test("GET /sync/orders with since only returns strictly newer orders", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999", SYNC_SECRET: "sync-secret" });

  await post(env, webAppUpdate(41, [{ code: "BUN01", qty: 1 }]));
  await post(env, telegramUpdate({ message: { chat: { id: 41 }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: 41 } } }));

  const first = await (await getSyncOrders(env, "sync-secret")).json();
  assert.equal(first.orders.length, 1);
  const cursor = first.orders[0].key;

  await post(env, webAppUpdate(42, [{ code: "BADAV1", qty: 1 }]));
  await post(env, telegramUpdate({ message: { chat: { id: 42 }, text: "Bỏ qua, chỉ dùng Telegram", from: { id: 42 } } }));

  const second = await (await getSyncOrders(env, "sync-secret", cursor)).json();
  assert.equal(second.orders.length, 1);
  assert.equal(second.orders[0].telegram_chat_id, 42);
});

// Seasonal products pushed from the app (lần 21) -- the app sends an
// already-formatted caption + public image URL, this route just
// relays to sendPhoto on CHANNEL_CHAT_ID. Same SYNC_SECRET as the two
// pull routes above.
// A tiny base64 payload stands in for "the product photo's bytes" --
// these tests only care that it round-trips through the Worker to
// sendPhotoUpload, not that it's a real JPEG.
const SAMPLE_IMAGE_BASE64 = btoa("fake-jpeg-bytes");

test("POST /channel/announce rejects a missing or wrong secret", async (t) => {
  const env = makeEnv({ SYNC_SECRET: "sync-secret", CHANNEL_CHAT_ID: "@dokhobachkhoa" });
  const body = { code: "RUOU01", caption: "hi", imageBase64: SAMPLE_IMAGE_BASE64, filename: "RUOU01.jpg" };
  assert.equal((await postChannelAnnounce(env, null, body)).status, 403);
  assert.equal((await postChannelAnnounce(env, "nope", body)).status, 403);
});

test("POST /channel/announce fails clearly when CHANNEL_CHAT_ID isn't configured", async (t) => {
  const env = makeEnv({ SYNC_SECRET: "sync-secret" });
  const res = await postChannelAnnounce(env, "sync-secret", {
    code: "RUOU01",
    caption: "hi",
    imageBase64: SAMPLE_IMAGE_BASE64,
    filename: "RUOU01.jpg",
  });
  assert.equal(res.status, 500);
});

test("POST /channel/announce uploads the given caption and image bytes to CHANNEL_CHAT_ID", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "sync-secret", CHANNEL_CHAT_ID: "@dokhobachkhoa" });

  const res = await postChannelAnnounce(env, "sync-secret", {
    code: "RUOU01",
    caption: "🆕 Rượu Vodka\n1.070 RUB",
    imageBase64: SAMPLE_IMAGE_BASE64,
    filename: "RUOU01.jpg",
  });
  assert.equal(res.status, 200);

  const sendPhoto = calls.find((c) => c.method === "sendPhoto");
  assert.equal(sendPhoto.body.chat_id, "@dokhobachkhoa");
  assert.match(sendPhoto.body.caption, /Rượu Vodka/);
  assert.ok(sendPhoto.body.photo instanceof Blob);
  assert.equal(await sendPhoto.body.photo.text(), "fake-jpeg-bytes");
});

test("POST /channel/announce surfaces a Telegram send failure as a distinct status", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls, { sendPhoto: { throw: true, description: "wrong chat id" } }));
  const env = makeEnv({ SYNC_SECRET: "sync-secret", CHANNEL_CHAT_ID: "@dokhobachkhoa" });

  const res = await postChannelAnnounce(env, "sync-secret", {
    code: "RUOU01",
    caption: "hi",
    imageBase64: SAMPLE_IMAGE_BASE64,
    filename: "RUOU01.jpg",
  });
  assert.equal(res.status, 502);
});

function postGroup(env, secret, body) {
  return worker.fetch(
    new Request("https://example.test/group/post", {
      method: "POST",
      headers: { ...(secret != null ? { "X-Sync-Secret": secret } : {}), "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
    env,
    {},
  );
}

test("POST /group/post needs the secret and DISH_GROUP_CHAT_ID", async () => {
  const body = { text: "THƯ MỜI", images: [] };
  const env = makeEnv({ SYNC_SECRET: "sync-secret" });
  assert.equal((await postGroup(env, null, body)).status, 403);
  assert.equal((await postGroup(env, "sync-secret", body)).status, 500);
});

test("POST /group/post sends one photo with the text as its caption, always to DISH_GROUP_CHAT_ID", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "sync-secret", DISH_GROUP_CHAT_ID: "-1001" });
  const res = await postGroup(env, "sync-secret", {
    chat_id: "-999",
    text: "**THƯ MỜI**\nmón",
    images: [{ imageBase64: SAMPLE_IMAGE_BASE64, filename: "a.jpg" }],
  });
  assert.equal(res.status, 200);
  const photo = calls.find((c) => c.method === "sendPhoto");
  assert.equal(photo.body.chat_id, "-1001");
  assert.match(photo.body.caption, /<b>THƯ MỜI<\/b>/);
  assert.equal(calls.filter((c) => c.method === "sendMessage").length, 0);
});

test("POST /group/post sends several photos as one album, caption on the first", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "sync-secret", DISH_GROUP_CHAT_ID: "-1001" });
  const img = { imageBase64: SAMPLE_IMAGE_BASE64, filename: "a.jpg" };
  const res = await postGroup(env, "sync-secret", { text: "THƯ MỜI\nmón", images: [img, img] });
  assert.equal(res.status, 200);
  const album = calls.find((c) => c.method === "sendMediaGroup");
  assert.equal(album.body.chat_id, "-1001");
  const media = JSON.parse(album.body.media);
  assert.equal(media.length, 2);
  assert.match(media[0].caption, /THƯ MỜI/);
  assert.equal(media[1].caption, undefined);
  assert.equal(await album.body.photo1.text(), "fake-jpeg-bytes");
});

test("POST /group/post with a too-long text sends it as its own message after the photos", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "sync-secret", DISH_GROUP_CHAT_ID: "-1001" });
  const res = await postGroup(env, "sync-secret", {
    text: "THƯ MỜI\n" + "x".repeat(1200),
    images: [{ imageBase64: SAMPLE_IMAGE_BASE64, filename: "a.jpg" }],
  });
  assert.equal(res.status, 200);
  assert.equal(calls.find((c) => c.method === "sendPhoto").body.caption, undefined);
  assert.equal(calls.filter((c) => c.method === "sendMessage").length, 1);
});

test("POST /group/post without photos is a plain text message; a Telegram failure is a 502", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "sync-secret", DISH_GROUP_CHAT_ID: "-1001" });
  assert.equal((await postGroup(env, "sync-secret", { text: "THƯ MỜI", images: [] })).status, 200);
  assert.equal(calls.filter((c) => c.method === "sendMessage").length, 1);
  t.mock.restoreAll();
  t.mock.method(globalThis, "fetch", stubFetch([], { sendMessage: { throw: true, description: "bad chat" } }));
  assert.equal((await postGroup(env, "sync-secret", { text: "THƯ MỜI", images: [] })).status, 502);
});

// "Hàng đã về" DMs (request 25/10/2026) -- the app builds each
// customer's own text (shop.core.arrival_notify) and POSTs a batch;
// this route is a thin relay, so these tests focus on auth/shape, not
// message content (arrivalNotify.test.js covers per-chat behavior).

test("POST /notify/arrival rejects a missing or wrong secret", async (t) => {
  const env = makeEnv({ SYNC_SECRET: "sync-secret" });
  const body = { messages: [{ chat_id: "111", text: "hi" }] };
  assert.equal((await postNotifyArrival(env, null, body)).status, 403);
  assert.equal((await postNotifyArrival(env, "nope", body)).status, 403);
});

test("POST /notify/arrival rejects a body without a messages array", async (t) => {
  const env = makeEnv({ SYNC_SECRET: "sync-secret" });
  assert.equal((await postNotifyArrival(env, "sync-secret", {})).status, 400);
});

test("POST /notify/arrival relays each message and reports per-chat results", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "sync-secret" });

  const res = await postNotifyArrival(env, "sync-secret", {
    messages: [
      { chat_id: "111", text: "Hàng của bạn: Bún khô x2" },
      { chat_id: "222", text: "Hàng của bạn: Mắm Chinsu x1" },
    ],
  });

  assert.equal(res.status, 200);
  const data = await res.json();
  assert.deepEqual(
    data.results.map((r) => [r.chat_id, r.ok]),
    [
      ["111", true],
      ["222", true],
    ],
  );
  const sent = calls.filter((c) => c.method === "sendMessage");
  assert.equal(sent.length, 2);
  assert.equal(sent[0].body.chat_id, "111");
  assert.match(sent[0].body.text, /Bún khô/);
});

// ---- "/hangve" with a PDF scan: stored raw, served by /sync/photo-blob, image posted back via /hangve/reply ----

function pdfUpdate(chatId, caption) {
  return telegramUpdate({
    message: {
      message_id: 77,
      chat: { id: chatId, type: "supergroup" },
      from: { id: chatId },
      date: 1_761_000_900,
      caption,
      document: { file_id: "pdf1", file_unique_id: "p1", mime_type: "application/pdf" },
    },
  });
}

test("/hangve with a PDF is accepted, kept as raw bytes, and the group is told the sharp image comes after app sync", async (t) => {
  const calls = [];
  const pdfBytes = new Uint8Array([0x25, 0x50, 0x44, 0x46, 1, 2, 3]);
  t.mock.method(
    globalThis,
    "fetch",
    stubFetch(calls, { getFile: { result: { file_path: "d.pdf" } }, downloadFile: { bytes: pdfBytes } }),
  );
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555", SYNC_SECRET: "sync-secret" });

  await post(env, pdfUpdate(555, "/hangve pdf test"));

  assert.ok(calls.find((c) => c.method === "sendMessage").body.text.includes("PDF"));
  const { photos } = await (await getSyncPhotos(env, "sync-secret")).json();
  assert.equal(photos.length, 1);
  assert.equal(photos[0].mime, "application/pdf");
  assert.equal(photos[0].data, undefined); // no base64 -- raw blob instead
  assert.equal(photos[0].reply_chat_id, "555");
  assert.equal(photos[0].reply_to_message_id, 77);

  const blobRes = await worker.fetch(
    new Request(`https://example.test/sync/photo-blob?key=${encodeURIComponent(photos[0].blob)}`, {
      headers: { "X-Sync-Secret": "sync-secret" },
    }),
    env,
  );
  assert.equal(blobRes.status, 200);
  assert.deepEqual(new Uint8Array(await blobRes.arrayBuffer()), pdfBytes);
});

test("POST /hangve/reply only posts into the supplier group and needs the secret", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SUPPLIER_GROUP_CHAT_ID: "555", SYNC_SECRET: "sync-secret" });
  const send = (secret, chatId) =>
    worker.fetch(
      new Request("https://example.test/hangve/reply", {
        method: "POST",
        headers: { "X-Sync-Secret": secret, "content-type": "application/json" },
        body: JSON.stringify({ chat_id: chatId, imageBase64: btoa("png"), filename: "a.png", reply_to_message_id: 77 }),
      }),
      env,
    );
  assert.equal((await send("wrong", "555")).status, 403);
  assert.equal((await send("sync-secret", "123")).status, 400); // some other chat: refused
  assert.equal((await send("sync-secret", "555")).status, 200);
  const doc = calls.find((c) => c.method === "sendDocument");
  assert.equal(doc.body.chat_id, "555");
  assert.equal(doc.body.reply_to_message_id, "77");
});

// ---- POST /channel/text: text-only channel post, first line bold, HTML-escaped ----

test("POST /channel/text posts the text to the channel with the first line bold and everything escaped", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ CHANNEL_CHAT_ID: "-100123", SYNC_SECRET: "sync-secret" });
  const send = (secret, body) =>
    worker.fetch(
      new Request("https://example.test/channel/text", {
        method: "POST",
        headers: { "X-Sync-Secret": secret, "content-type": "application/json" },
        body: JSON.stringify(body),
      }),
      env,
    );
  assert.equal((await send("wrong", { text: "hi" })).status, 403);
  assert.equal((await send("sync-secret", { text: "   " })).status, 400);
  assert.equal((await send("sync-secret", { text: "Đơn <b>x</b> đã về!!!\nTrân trọng & cảm ơn" })).status, 200);
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.equal(sent.body.chat_id, "-100123");
  assert.equal(sent.body.parse_mode, "HTML");
  assert.equal(sent.body.text, "<b>Đơn &lt;b&gt;x&lt;/b&gt; đã về!!!</b>\nTrân trọng &amp; cảm ơn");
});

// ---- Owner <-> customer relay (21/11/2026, relay.js) ----

function namedOrderUpdate(chatId, from, lines) {
  return telegramUpdate({
    message: {
      chat: { id: chatId },
      from,
      web_app_data: { data: JSON.stringify({ lines }), button_text: "🛒 Đặt hàng" },
    },
  });
}

async function checkout(env, chatId, from) {
  await post(env, namedOrderUpdate(chatId, from, [{ code: "BUN01", qty: 1 }]));
  await post(
    env,
    telegramUpdate({
      callback_query: { id: `cb-${chatId}`, data: "checkout:skip", message: { chat: { id: chatId }, message_id: 1 }, from },
    }),
  );
}

function relayIdFor(env, chatId) {
  for (const [key, value] of env.ORDER_KV._store) {
    if (key.startsWith("relay:999:") && JSON.parse(value).chatId === chatId) return Number(key.split(":")[2]);
  }
  return null;
}

function adminReply(replyToId, text) {
  return telegramUpdate({
    message: { chat: { id: 999 }, from: { id: 999 }, message_id: 5000, text, reply_to_message: { message_id: replyToId } },
  });
}

test("the order sent to the owner carries the customer's full name as a tappable mention", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const from = { id: 1000000001, first_name: "Trần 🌼", last_name: "Văn Mẫu" };
  await checkout(env, 51, from);

  const toAdmin = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === "999");
  assert.ok(toAdmin.body.text.includes("Khách: Trần 🌼 Văn Mẫu (id 1000000001)"));
  assert.ok(toAdmin.body.text.includes("Trả lời (Reply)"));
  const [mention] = toAdmin.body.entities;
  assert.equal(mention.type, "text_mention");
  assert.equal(mention.user.id, 1000000001);
  assert.equal(toAdmin.body.text.slice(mention.offset, mention.offset + mention.length), "Trần 🌼 Văn Mẫu");
  // The customer's own confirmation has no owner-only hint.
  const toCustomer = calls.filter((c) => c.method === "sendMessage" && c.body.chat_id === 51).pop();
  assert.ok(!toCustomer.body.text.includes("Trả lời (Reply)"));
});

test("the owner's reply to an order reaches THAT customer only", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await checkout(env, 61, { id: 61, first_name: "An" });
  await checkout(env, 62, { id: 62, first_name: "Bình" });
  calls.length = 0;

  await post(env, adminReply(relayIdFor(env, 61), "Chiều mai 18h lấy hàng ở 705 nhé"));

  const sends = calls.filter((c) => c.method === "sendMessage");
  const toA = sends.find((c) => c.body.chat_id === 61);
  assert.equal(toA.body.text, "💬 Người bán:\nChiều mai 18h lấy hàng ở 705 nhé");
  assert.ok(!sends.some((c) => c.body.chat_id === 62), "customer B must never receive A's reply");
  assert.ok(sends.some((c) => String(c.body.chat_id) === "999" && c.body.text === "✅ Đã gửi cho An."));
});

test("a customer replying with a number that matches an owner message id never pulls another customer's chat", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await checkout(env, 71, { id: 71, first_name: "An" });
  const mappedId = relayIdFor(env, 71);
  calls.length = 0;

  await post(
    env,
    telegramUpdate({
      message: { chat: { id: 72 }, from: { id: 72, first_name: "Bình" }, message_id: 9, text: "alo", reply_to_message: { message_id: mappedId } },
    }),
  );

  const sends = calls.filter((c) => c.method === "sendMessage");
  assert.ok(!sends.some((c) => c.body.chat_id === 71), "nothing may be relayed to customer A");
  // B's own text simply goes to the owner, like any customer message.
  assert.ok(sends.some((c) => c.body.chat_id === "999" && c.body.text.includes("💬 Tin nhắn từ Bình")));
});

test("a customer's free text reaches the owner, and the owner's reply comes back to that customer", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await post(
    env,
    telegramUpdate({ message: { chat: { id: 81 }, from: { id: 81, first_name: "Hoa", username: "hoa99" }, message_id: 3, text: "Còn bánh gối không ạ?" } }),
  );
  const toAdmin = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === "999");
  assert.ok(toAdmin.body.text.startsWith("💬 Tin nhắn từ Hoa (@hoa99):\nCòn bánh gối không ạ?"));
  const ack = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === 81);
  assert.ok(ack.body.text.startsWith("Đã chuyển tin nhắn cho người bán"));
  assert.ok(ack.body.reply_markup.keyboard[0][0].web_app.url, "the 🛒 button must stay");
  calls.length = 0;

  await post(env, adminReply(relayIdFor(env, 81), "Còn bạn nhé"));
  assert.ok(calls.some((c) => c.method === "sendMessage" && c.body.chat_id === 81 && c.body.text === "💬 Người bán:\nCòn bạn nhé"));
});

test("a photo from the owner is copied to the customer", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await checkout(env, 91, { id: 91, first_name: "An" });
  calls.length = 0;
  await post(
    env,
    telegramUpdate({ message: { chat: { id: 999 }, from: { id: 999 }, message_id: 77, photo: [{ file_id: "p" }], reply_to_message: { message_id: relayIdFor(env, 91) } } }),
  );
  const copy = calls.find((c) => c.method === "copyMessage");
  assert.deepEqual([copy.body.chat_id, copy.body.from_chat_id, copy.body.message_id], [91, 999, 77]);
});

test("a reply to an unknown or expired message tells the owner in plain Vietnamese", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await post(env, adminReply(424242, "alo"));
  const sends = calls.filter((c) => c.method === "sendMessage");
  assert.equal(sends.length, 1);
  assert.equal(sends[0].body.chat_id, 999);
  assert.ok(sends[0].body.text.startsWith("Không tìm thấy khách của tin này"));
});

test("a customer who blocked the bot gives the owner a clear message, not a crash", async (t) => {
  const calls = [];
  const base = stubFetch(calls);
  t.mock.method(globalThis, "fetch", async (url, init) => {
    const body = init?.body && typeof init.body === "string" ? JSON.parse(init.body) : {};
    if (String(url).endsWith("/sendMessage") && body.chat_id === 101 && String(body.text).startsWith("💬 Người bán")) {
      return new Response(JSON.stringify({ ok: false, description: "Forbidden: bot was blocked by the user" }), { status: 403 });
    }
    return base(url, init);
  });
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await checkout(env, 101, { id: 101, first_name: "An" });
  calls.length = 0;
  const res = await post(env, adminReply(relayIdFor(env, 101), "alo"));
  assert.equal(res.status, 200);
  assert.ok(calls.some((c) => c.method === "sendMessage" && c.body.chat_id === 999 && c.body.text.startsWith("Không gửi được cho An")));
});

test("if Telegram rejects the tappable name, the order still reaches the owner as plain text", async (t) => {
  const calls = [];
  const base = stubFetch(calls);
  t.mock.method(globalThis, "fetch", async (url, init) => {
    const body = init?.body && typeof init.body === "string" ? JSON.parse(init.body) : {};
    if (String(url).endsWith("/sendMessage") && body.entities) {
      return new Response(JSON.stringify({ ok: false, description: "Bad Request: can't parse entities" }), { status: 400 });
    }
    return base(url, init);
  });
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await checkout(env, 111, { id: 111, first_name: "An" });
  const toAdmin = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === "999");
  assert.ok(toAdmin && !toAdmin.body.entities);
  assert.ok(!env.ORDER_KV._store.has("order:111"), "checkout completed");
});

// --- Limited portions (26/11/2026) -----------------------------------------
const DISH = { code: "XOI", name: "Xôi xéo", unit: "xuất", price: 300, remaining: 8, stock_after: 1000 };

function stubDish(calls) {
  const base = stubFetch(calls);
  return async (url, init) =>
    String(url).includes("products.json")
      ? new Response(JSON.stringify({ items: [DISH] }), { status: 200 })
      : base(url, init);
}

function dishOrder(chatId, qty) {
  return telegramUpdate({
    message: {
      chat: { id: chatId },
      from: { id: chatId, first_name: "Khach" },
      web_app_data: { data: JSON.stringify({ lines: [{ code: "XOI", qty }] }) },
    },
  });
}

async function stockOf(env) {
  const res = await worker.fetch(new Request("https://example.test/stock"), env, {});
  assert.equal(res.headers.get("access-control-allow-origin"), "*");
  return (await res.json()).remaining;
}

test("an order of 2 portions leaves 6, and more than what is left is refused", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubDish(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await env.ORDER_KV.put("customer:1", JSON.stringify({ phone: null }));
  await env.ORDER_KV.put("customer:2", JSON.stringify({ phone: null }));
  // Already counted by the app (not newer than stock_after): ignored.
  await env.ORDER_KV.put("stock:recent", JSON.stringify([{ ts: 900, code: "XOI", qty: 3 }]));

  await post(env, dishOrder(1, 2));
  assert.deepEqual(await stockOf(env), { XOI: 6 });

  calls.length = 0;
  await post(env, dishOrder(2, 7));
  const texts = calls.filter((c) => c.method === "sendMessage");
  assert.equal(texts.length, 1);
  assert.equal(texts[0].body.chat_id, 2);
  assert.match(texts[0].body.text, /chỉ còn 6 suất/);
  const recorded = [...env.ORDER_KV._store.keys()].filter((k) => k.startsWith("sync:"));
  assert.equal(recorded.length, 1);
});

test("a dish is refused after its deadline and accepted before it", async (t) => {
  const calls = [];
  const deadline = (ms) => new Date(Date.now() + ms).toISOString();
  let item = { ...DISH, deadline: deadline(-60_000) };
  const base = stubFetch(calls);
  t.mock.method(globalThis, "fetch", async (url, init) =>
    String(url).includes("products.json")
      ? new Response(JSON.stringify({ items: [item] }), { status: 200 })
      : base(url, init),
  );
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  await env.ORDER_KV.put("customer:1", JSON.stringify({ phone: null }));
  const recorded = () => [...env.ORDER_KV._store.keys()].filter((k) => k.startsWith("sync:")).length;

  await post(env, dishOrder(1, 1));
  assert.match(calls.at(-1).body.text, /quá hạn đặt/);
  assert.equal(recorded(), 0);

  item = { ...DISH, deadline: deadline(60_000) };
  await post(env, dishOrder(1, 1));
  assert.equal(recorded(), 1);
});

test("a customer's emoji reaction is reported to the owner only; removals and the owner's own stay silent", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999" });
  const reaction = (user, oldR, newR) =>
    post(env, telegramUpdate({ message_reaction: { chat: { id: user.id }, message_id: 5, user, old_reaction: oldR, new_reaction: newR } }));
  await reaction({ id: 111, first_name: "Lan", username: "lan_v" }, [], [{ type: "emoji", emoji: "👍" }]);
  const sent = calls.filter((c) => c.method === "sendMessage");
  assert.equal(sent.length, 1);
  assert.equal(String(sent[0].body.chat_id), "999");
  assert.match(sent[0].body.text, /👍 Lan \(@lan_v\)/);
  await reaction({ id: 111, first_name: "Lan" }, [{ type: "emoji", emoji: "👍" }], []);
  await reaction({ id: 999, first_name: "Chu" }, [], [{ type: "emoji", emoji: "❤" }]);
  assert.equal(calls.filter((c) => c.method === "sendMessage").length, 1);
});

test("star rating: only an asked chat can vote, the vote is stored and the app can pull it", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "s3" });
  const call = (path, init) => worker.fetch(new Request("https://w.test" + path, init), env);
  const hdr = { "X-Sync-Secret": "s3", "content-type": "application/json" };
  assert.equal((await call("/sync/ratings", { headers: { "X-Sync-Secret": "bad" } })).status, 403);

  const res = await call("/notify/rating", {
    method: "POST", headers: hdr,
    body: JSON.stringify({ jobs: [{ chat_id: 111, dish_key: "XOI1", dish_name: "Xôi xéo", send_at: new Date(Date.now() + 3600e3).toISOString() }] }),
  });
  assert.deepEqual((await res.json()).results, [{ chat_id: 111, dish_key: "XOI1", ok: true }]);
  // Queued, not sent: the customer hears nothing before the scheduled time.
  const runCron = async (when) => {
    const waits = [];
    await worker.scheduled({ scheduledTime: when }, env, { waitUntil: (p) => waits.push(p) });
    await Promise.all(waits);
  };
  await runCron(Date.now());
  assert.ok(!calls.some((c) => c.method === "sendMessage"));
  await runCron(Date.now() + 2 * 3600e3);
  const sent = calls.find((c) => c.method === "sendMessage");
  assert.match(sent.body.text, /trải nghiệm thế nào với món Xôi xéo/);
  await runCron(Date.now() + 3 * 3600e3);
  assert.equal(calls.filter((c) => c.method === "sendMessage").length, 1, "a job is sent once");
  assert.match(sent.body.text, /Kính chào bạn/);
  await runCron(Date.now() + 25 * 3600e3);
  assert.equal(calls.filter((c) => c.method === "sendMessage").length, 1, "no reminder before 2 days");
  await runCron(Date.now() + 2 * 24 * 3600e3 + 3 * 3600e3);
  const reminders = calls.filter((c) => c.method === "sendMessage");
  assert.equal(reminders.length, 2);
  assert.match(reminders[1].body.text, /nhắc nhẹ một lần cuối/);
  await runCron(Date.now() + 5 * 24 * 3600e3);
  assert.equal(calls.filter((c) => c.method === "sendMessage").length, 2, "the reminder is the last message");
  assert.equal(sent.body.reply_markup.inline_keyboard[0].length, 5);
  assert.ok(sent.body.reply_markup.inline_keyboard[0].every((b) => new TextEncoder().encode(b.callback_data).length <= 64));

  const tap = (chatId, data) =>
    post(env, telegramUpdate({ callback_query: { id: "cb", data, message: { chat: { id: chatId, type: "private" }, message_id: 7 }, from: { id: chatId } } }));
  await tap(222, "rate:XOI1:5"); // never asked: refused
  await tap(111, "rate:XOI1:4");
  const ratings = (await (await call("/sync/ratings", { headers: hdr })).json()).ratings;
  assert.equal(ratings.length, 1);
  assert.deepEqual([ratings[0].dish_key, ratings[0].chat_id, ratings[0].stars], ["XOI1", "111", 4]);
  assert.ok(!calls.some((c) => c.method === "sendMessage" && /Đặt hàng/.test(JSON.stringify(c.body))), "must not fall through to the welcome keyboard");
});


test("no reminder is sent to a customer who already rated", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "s3" });
  const hdr = { "X-Sync-Secret": "s3", "content-type": "application/json" };
  await worker.fetch(new Request("https://w.test/notify/rating", {
    method: "POST", headers: hdr,
    body: JSON.stringify({ jobs: [{ chat_id: 111, dish_key: "XOI1", dish_name: "Xôi xéo", send_at: new Date(Date.now() - 1000).toISOString() }] }),
  }), env);
  const runCron = async (when) => {
    const waits = [];
    await worker.scheduled({ scheduledTime: when }, env, { waitUntil: (p) => waits.push(p) });
    await Promise.all(waits);
  };
  await runCron(Date.now());
  await post(env, telegramUpdate({ callback_query: { id: "cb", data: "rate:XOI1:5", message: { chat: { id: 111, type: "private" }, message_id: 7 }, from: { id: 111 } } }));
  await runCron(Date.now() + 3 * 24 * 3600e3);
  assert.equal(calls.filter((c) => c.method === "sendMessage").length, 1, "only the request, no reminder");
});


test("rating comment: asked chat only, named or anonymous alias, text never becomes an order", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "s3" });
  const call = (path, init) => worker.fetch(new Request("https://w.test" + path, init), env);
  const hdr = { "X-Sync-Secret": "s3", "content-type": "application/json" };
  await call("/notify/rating", {
    method: "POST", headers: hdr,
    body: JSON.stringify({ jobs: [{ chat_id: 111, dish_key: "XOI1", dish_name: "Xôi xéo", send_at: new Date(Date.now() - 1000).toISOString() }] }),
  });
  const waits = [];
  await worker.scheduled({ scheduledTime: Date.now() }, env, { waitUntil: (p) => waits.push(p) });
  await Promise.all(waits);
  const tap = (chatId, data, from = {}) =>
    post(env, telegramUpdate({ callback_query: { id: "cb", data, message: { chat: { id: chatId, type: "private" }, message_id: 7 }, from: { id: chatId, ...from } } }));
  const say = (chatId, text) => post(env, telegramUpdate({ message: { message_id: 50, chat: { id: chatId, type: "private" }, from: { id: chatId }, text } }));
  const sentTexts = () => calls.filter((c) => c.method === "sendMessage").map((c) => c.body.text);

  await tap(111, "rate:XOI1:5", { first_name: "Lan" });
  const offer = calls.filter((c) => c.method === "editMessageText").at(-1);
  const labels = offer.body.reply_markup.inline_keyboard.flat().map((b) => b.text);
  assert.ok(labels.some((l) => /hiện tên Lan/.test(l)) && labels.some((l) => /ẩn danh/.test(l)));
  assert.ok(offer.body.reply_markup.inline_keyboard.flat().every((b) => new TextEncoder().encode(b.callback_data).length <= 64));

  // Not asked about this dish: refused, nothing stored
  await tap(222, "rcm:XOI1:a");
  await say(222, "ngon lắm");
  assert.equal((await (await call("/sync/ratings", { headers: hdr })).json()).comments.length, 0);

  // Anonymous: random alias "<animal> <trait>", never the first name
  await tap(111, "rcm:XOI1:a", { first_name: "Lan" });
  const prompt = calls.filter((c) => c.method === "editMessageText").at(-1).body.text;
  const alias = /dưới tên "([^"]+)"/.exec(prompt)[1];
  assert.ok(alias.split(" ").length >= 3 && !/Lan/.test(prompt), alias);
  const before = sentTexts().length;
  await say(111, "Xôi ngon, BUN01 x2");  // would be an order if it were not a comment
  const stored = (await (await call("/sync/ratings", { headers: hdr })).json()).comments;
  assert.deepEqual([stored[0].dish_key, stored[0].chat_id, stored[0].anon, stored[0].name, stored[0].text], ["XOI1", "111", true, alias, "Xôi ngon, BUN01 x2"]);
  assert.equal(sentTexts().length, before + 1);
  assert.match(sentTexts().at(-1), /Cảm ơn bạn rất nhiều/);
  // The waiting is over: the next text is treated normally again (not a second comment)
  await say(111, "chào shop");
  assert.equal((await (await call("/sync/ratings", { headers: hdr })).json()).comments.length, 1);
});

test("rating comment: links refused, /command cancels, skip button, first-name choice", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "s3" });
  const call = (path, init) => worker.fetch(new Request("https://w.test" + path, init), env);
  const hdr = { "X-Sync-Secret": "s3", "content-type": "application/json" };
  await call("/notify/rating", {
    method: "POST", headers: hdr,
    body: JSON.stringify({ jobs: [{ chat_id: 111, dish_key: "XOI1", dish_name: "Xôi xéo", send_at: new Date(Date.now() - 1000).toISOString() }] }),
  });
  const waits = [];
  await worker.scheduled({ scheduledTime: Date.now() }, env, { waitUntil: (p) => waits.push(p) });
  await Promise.all(waits);
  const tap = (data, from = {}) =>
    post(env, telegramUpdate({ callback_query: { id: "cb", data, message: { chat: { id: 111, type: "private" }, message_id: 7 }, from: { id: 111, ...from } } }));
  const say = (text) => post(env, telegramUpdate({ message: { message_id: 50, chat: { id: 111, type: "private" }, from: { id: 111 }, text } }));
  const comments = async () => (await (await call("/sync/ratings", { headers: hdr })).json()).comments;

  await tap("rate:XOI1:4", { first_name: "Lan" });
  await tap("rcm:XOI1:x");
  await say("sau đó nhắn bình thường");
  assert.equal((await comments()).length, 0, "skip stores nothing and starts no waiting");

  await tap("rcm:XOI1:n", { first_name: "Lan" });
  await say("xem thêm ở https://spam.example");
  assert.equal((await comments()).length, 0, "a link is refused");
  assert.ok(calls.some((c) => c.method === "sendMessage" && /không đăng được đường link/.test(c.body.text)));
  await say("a".repeat(301));
  assert.equal((await comments()).length, 0, "too long is refused");
  await say("/contact");  // a command leaves comment mode
  await say("rất ngon");
  assert.equal((await comments()).length, 0);

  await tap("rcm:XOI1:n", { first_name: "Lan" });
  await say("  Rất   ngon,\nsẽ ủng hộ tiếp ");
  const [c] = await comments();
  assert.deepEqual([c.anon, c.name, c.text], [false, "Lan", "Rất ngon, sẽ ủng hộ tiếp"]);
  // A second star tap does not wipe it, and does not offer to comment again
  await tap("rate:XOI1:5", { first_name: "Lan" });
  assert.equal((await comments()).length, 1);
  assert.ok(!calls.filter((c2) => c2.method === "editMessageText").at(-1).body.reply_markup);
});


// ---- "Gửi hóa đơn" from the owner's phone (12/12/2026) ----
const INVOICE_ITEMS = [
  { id: 16, name: "An", total: 450, chat_ids: [111], text: "🧾 Hóa đơn #16\nTổng: 450 ₽" },
  { id: 17, name: "Binh", total: 90, chat_ids: [222], text: "🧾 Hóa đơn #17\nTổng: 90 ₽" },
];
function pushInvoices(env, items = INVOICE_ITEMS) {
  return worker.fetch(
    new Request("https://example.test/sync/invoices", {
      method: "POST",
      headers: { "X-Sync-Secret": "sync-secret", "content-type": "application/json" },
      body: JSON.stringify({ items }),
    }),
    env,
    {},
  );
}
const invTap = (env, data, fromId = 999, msgChat = 999) =>
  post(env, telegramUpdate({ callback_query: { id: "cb", data, message: { chat: { id: msgChat, type: "private" }, message_id: 5 }, from: { id: fromId } } }));
const invEnv = () => makeEnv({ ADMIN_CHAT_ID: "999", SYNC_SECRET: "sync-secret" });

test("/hoadon lists unsent invoices as short buttons for the admin only", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  assert.equal((await pushInvoices(env)).status, 200);
  await post(env, telegramUpdate({ message: { message_id: 1, chat: { id: 111, type: "private" }, from: { id: 111 }, text: "/hoadon" } }));
  assert.ok(!calls.some((c) => JSON.stringify(c.body).includes("Chọn hóa đơn")), "a customer never sees the list");
  await post(env, telegramUpdate({ message: { message_id: 2, chat: { id: 999, type: "private" }, from: { id: 999 }, text: "/hoadon" } }));
  const list = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === 999 && c.body.reply_markup);
  const buttons = list.body.reply_markup.inline_keyboard.flat();
  assert.equal(buttons.length, 2);
  assert.ok(buttons.every((b) => Buffer.byteLength(b.callback_data) <= 64));
});

test("sending an invoice needs the admin's second tap and goes only to that customer", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  await pushInvoices(env);
  const { ver } = JSON.parse(env.ORDER_KV._store.get("adm:invoices"));
  await invTap(env, `iv:16:${ver}`);
  assert.ok(!calls.some((c) => c.method === "sendMessage" && String(c.body.chat_id) === "111"), "nothing sent before the confirmation");
  await invTap(env, `ic:16:${ver}`);
  const sent = calls.filter((c) => c.method === "sendMessage" && String(c.body.chat_id) === "111");
  assert.equal(sent.length, 1);
  assert.match(sent[0].body.text, /Hóa đơn #16/);
  assert.ok(!calls.some((c) => c.method === "sendMessage" && String(c.body.chat_id) === "222"));
  await invTap(env, `ic:16:${ver}`); // double tap
  assert.equal(calls.filter((c) => c.method === "sendMessage" && String(c.body.chat_id) === "111").length, 1);
  const sync = await worker.fetch(new Request("https://example.test/sync/invoice-sent", { headers: { "X-Sync-Secret": "sync-secret" } }), env, {});
  assert.deepEqual((await sync.json()).sent.map((e) => e.id), [16]);
});

test("a forged or stale invoice button sends nothing", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  await pushInvoices(env);
  const { ver } = JSON.parse(env.ORDER_KV._store.get("adm:invoices"));
  await invTap(env, `ic:16:${ver}`, 111, 111); // a customer pressing a forged button
  await invTap(env, "ic:16:oldver"); // admin, stale list
  await invTap(env, `ic:99:${ver}`); // admin, unknown invoice
  assert.ok(!calls.some((c) => c.method === "sendMessage"));
});

test("the invoice routes refuse a wrong sync secret", async () => {
  const env = invEnv();
  const res = await worker.fetch(new Request("https://example.test/sync/invoices", { method: "POST", headers: { "X-Sync-Secret": "nope" }, body: "{}" }), env, {});
  assert.equal(res.status, 403);
});

test("tapping \"Đã lấy\" offers that customer's invoice", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  await pushInvoices(env);
  await env.ORDER_KV.put("pickup:7", JSON.stringify({ chat_id: "111", label: "An", notified_at: 1 }));
  await invTap(env, "pk:7");
  const offer = calls.find((c) => c.method === "sendMessage" && c.body.chat_id === 999 && c.body.reply_markup);
  assert.equal(offer.body.reply_markup.inline_keyboard.flat().length, 1, "only that customer's invoice");
});


// ---- "Ghi thanh toán" from the owner's phone (12/12/2026) ----
const DEBTS = [{ id: 5, name: "An", invoices: [{ id: 16, remaining: 450 }, { id: 18, remaining: 100 }] }, { id: 6, name: "Binh", invoices: [{ id: 17, remaining: 90 }] }];
const pushDebts = (env, debts = DEBTS) =>
  worker.fetch(new Request("https://example.test/sync/invoices", { method: "POST", headers: { "X-Sync-Secret": "sync-secret", "content-type": "application/json" }, body: JSON.stringify({ items: [], debts }) }), env, {});
const getCmds = async (env) =>
  (await (await worker.fetch(new Request("https://example.test/sync/commands", { headers: { "X-Sync-Secret": "sync-secret" } }), env, {})).json()).commands;

test("/thanhtoan: customer -> invoice -> confirm queues exactly one command", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  await pushDebts(env);
  const { ver } = JSON.parse(env.ORDER_KV._store.get("adm:debts"));
  await post(env, telegramUpdate({ message: { message_id: 2, chat: { id: 999, type: "private" }, from: { id: 999 }, text: "/thanhtoan" } }));
  const list = calls.find((c) => c.method === "sendMessage" && c.body.reply_markup);
  const all = [list.body.reply_markup.inline_keyboard.flat()].flat();
  assert.equal(all.length, 2);
  assert.ok(all.every((b) => Buffer.byteLength(b.callback_data) <= 64));
  await invTap(env, `dp:5:${ver}`);
  await invTap(env, `di:5:16:${ver}`);
  assert.deepEqual(await getCmds(env), [], "nothing queued before the confirmation");
  await invTap(env, `dy:5:16:${ver}`);
  await invTap(env, `dy:5:16:${ver}`); // double tap
  const cmds = await getCmds(env);
  assert.equal(cmds.length, 1);
  assert.deepEqual(cmds[0].invoices, [{ id: 16, amount: 450 }]);
  assert.equal(cmds[0].customer_id, 5);
  await invTap(env, `dy:5:a:${ver}`); // "pay everything" is a different command
  assert.equal((await getCmds(env)).length, 2);
});

test("forged, stale or unknown payment buttons queue nothing", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  await pushDebts(env);
  const { ver } = JSON.parse(env.ORDER_KV._store.get("adm:debts"));
  await invTap(env, `dy:5:16:${ver}`, 111, 111); // a customer
  await invTap(env, "dy:5:16:oldver");
  await invTap(env, `dy:5:99:${ver}`); // invoice not owed
  await invTap(env, `dy:77:a:${ver}`); // unknown customer
  assert.deepEqual(await getCmds(env), []);
});

test("acking a command removes it and tells the admin the result", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  await pushDebts(env);
  const { ver } = JSON.parse(env.ORDER_KV._store.get("adm:debts"));
  await invTap(env, `dy:6:17:${ver}`);
  const [cmd] = await getCmds(env);
  const res = await worker.fetch(new Request("https://example.test/sync/commands/ack", { method: "POST", headers: { "X-Sync-Secret": "sync-secret" }, body: JSON.stringify({ results: [{ id: cmd.id, ok: true, text: "✅ Đã ghi 90 ₽" }] }) }), env, {});
  assert.equal(res.status, 200);
  assert.deepEqual(await getCmds(env), []);
  assert.ok(calls.some((c) => c.method === "sendMessage" && String(c.body.chat_id) === "999" && /Đã ghi 90/.test(c.body.text)));
  const bad = await worker.fetch(new Request("https://example.test/sync/commands", { headers: { "X-Sync-Secret": "x" } }), env, {});
  assert.equal(bad.status, 403);
});


// ---- "Mở bán lại" from the owner's phone (12/12/2026) ----
function reopenStub(calls, catalogUpdatedAt) {
  const base = stubFetch(calls);
  const catalog = {
    updated_at: catalogUpdatedAt,
    currency: "RUB",
    items: [{ code: "BG3", name: "Bánh giò", unit: "set", price: 96, sale_until: "2026-12-01", deadline: "2026-12-01T20:00:00+03:00", group: "Bánh giò", option: "Set 3" }],
  };
  return async (url, init) => {
    const href = typeof url === "string" ? url : url.toString();
    if (href.includes("example.test/products.json")) return new Response(JSON.stringify(catalog), { status: 200 });
    return base(url, init);
  };
}
const pushReopenable = (env) =>
  worker.fetch(new Request("https://example.test/sync/invoices", { method: "POST", headers: { "X-Sync-Secret": "sync-secret", "content-type": "application/json" }, body: JSON.stringify({ items: [], reopenable: [{ name: "Bánh giò", sizes: [{ code: "BG3", name: "Set 3" }] }] }) }), env, {});
const getStock = async (env) => (await worker.fetch(new Request("https://example.test/stock"), env, { waitUntil() {} })).json();

test("/mobanlai: a confirmed reopen lights the dish up at once and queues it for the app", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", reopenStub(calls, "2026-12-02T00:00:00Z"));
  await pushReopenable(env);
  const { ver } = JSON.parse(env.ORDER_KV._store.get("adm:reopenable"));
  assert.deepEqual((await getStock(env)).overrides, {}, "closed before");
  await invTap(env, `rp:0:${ver}`);
  await invTap(env, `rt:0:1:${ver}`);
  await invTap(env, `rq:0:1:10:${ver}`);
  assert.deepEqual(await getCmds(env), [], "nothing happens before the confirmation");
  await invTap(env, `rc:0:1:10:${ver}`);
  await invTap(env, `rc:0:1:10:${ver}`); // double tap
  const cmds = await getCmds(env);
  assert.equal(cmds.length, 1);
  assert.deepEqual([cmds[0].type, cmds[0].codes, cmds[0].limit, cmds[0].sale_until_time], ["reopen", ["BG3"], 10, "12:00"]);
  const stock = await getStock(env);
  assert.ok(Date.parse(stock.overrides.BG3.deadline) > Date.now());
  assert.equal(stock.overrides.BG3.remaining, 10);
  assert.equal(stock.remaining.BG3, 10);
});

test("a reopen override ends once the app booked it and the site was published again", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", reopenStub(calls, "2026-12-02T00:00:00Z"));
  await pushReopenable(env);
  const { ver } = JSON.parse(env.ORDER_KV._store.get("adm:reopenable"));
  await invTap(env, `rc:0:1:u:${ver}`);
  const [cmd] = await getCmds(env);
  await worker.fetch(new Request("https://example.test/sync/commands/ack", { method: "POST", headers: { "X-Sync-Secret": "sync-secret" }, body: JSON.stringify({ results: [{ id: cmd.id, ok: true, text: "✅ ok" }] }) }), env, {});
  assert.ok((await getStock(env)).overrides.BG3, "still lit until the site is published again");
  t.mock.restoreAll();
  t.mock.method(globalThis, "fetch", reopenStub(calls, new Date(Date.now() + 60000).toISOString()));
  assert.deepEqual((await getStock(env)).overrides, {});
});

test("forged or stale reopen buttons change nothing", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", reopenStub(calls, "2026-12-02T00:00:00Z"));
  await pushReopenable(env);
  const { ver } = JSON.parse(env.ORDER_KV._store.get("adm:reopenable"));
  await invTap(env, `rc:0:1:10:${ver}`, 111, 111); // a customer
  await invTap(env, "rc:0:1:10:oldver");
  await invTap(env, `rc:5:1:10:${ver}`); // unknown dish
  await invTap(env, `rc:0:1:99:${ver}`); // quantity not offered
  assert.deepEqual(await getCmds(env), []);
  assert.deepEqual((await getStock(env)).overrides, {});
});


// ---- the owner's button menu (12/12/2026) ----
test("/menu shows every admin function as a button, for the admin only", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  await pushInvoices(env);
  await post(env, telegramUpdate({ message: { message_id: 1, chat: { id: 111, type: "private" }, from: { id: 111 }, text: "/menu" } }));
  assert.ok(!calls.some((c) => c.method === "sendMessage" && /Việc của chủ shop/.test(c.body.text || "")), "a customer never gets the menu");
  await post(env, telegramUpdate({ message: { message_id: 2, chat: { id: 999, type: "private" }, from: { id: 999 }, text: "/menu" } }));
  const menu = calls.find((c) => c.method === "sendMessage" && /Việc của chủ shop/.test(c.body.text || ""));
  const buttons = menu.body.reply_markup.inline_keyboard.flat();
  assert.deepEqual(buttons.map((b) => b.callback_data), ["am:inv", "am:pay", "am:reo", "am:clean"]);
  assert.match(buttons[0].text, /\(2\)/, "shows how many invoices wait");
});

test("a menu button opens that function's own list; a customer's tap does nothing", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  await pushInvoices(env);
  await invTap(env, "am:inv", 111, 111);
  assert.ok(!calls.some((c) => c.method === "sendMessage"));
  await invTap(env, "am:inv");
  assert.ok(calls.some((c) => c.method === "sendMessage" && /Chọn hóa đơn/.test(c.body.text || "")));
  await invTap(env, "am:pay");
  assert.ok(calls.some((c) => c.method === "sendMessage" && /Không có khách nào đang nợ/.test(c.body.text || "")));
});

test("the owner's /start opens the menu before the usual welcome", async (t) => {
  const env = invEnv();
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  await post(env, telegramUpdate({ message: { message_id: 1, chat: { id: 999, type: "private" }, from: { id: 999 }, text: "/start" } }));
  const texts = calls.filter((c) => c.method === "sendMessage").map((c) => c.body.text);
  assert.match(texts[0], /Việc của chủ shop/);
  assert.ok(texts.length >= 2, "the normal welcome still follows");
});

test("/xoa in a group: only the owner, only as a reply to the bot's own message, deletes it", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ ADMIN_CHAT_ID: "999", BOT_TOKEN: "555:abc" });
  const botMsg = { message_id: 70, from: { id: 555, is_bot: true } };
  const send = (fromId, reply) =>
    post(env, telegramUpdate({ message: { chat: { id: -100, type: "supergroup" }, message_id: 5, from: { id: fromId }, date: 1, text: "/xoa@BachHoa705_bot", reply_to_message: reply } }));
  await send(42, botMsg); // not the owner
  assert.equal(calls.filter((c) => c.method === "deleteMessages").length, 0);
  await send(999, { message_id: 71, from: { id: 42, is_bot: false } }); // someone else's message: only the owner's own command goes
  assert.deepEqual(calls.filter((c) => c.method === "deleteMessages").map((c) => c.body.message_ids), [[5]]);
  calls.length = 0;
  await send(999, botMsg);
  const dels = calls.filter((c) => c.method === "deleteMessages");
  assert.deepEqual(dels.map((c) => c.body.message_ids), [[70], [5]]); // the bot's message, then the owner's command
  assert.equal(String(dels[0].body.chat_id), "-100");
});

test("POST /group/post goes into the topic DISH_GROUP_THREAD_ID when set", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "sync-secret", DISH_GROUP_CHAT_ID: "-1001", DISH_GROUP_THREAD_ID: "1234" });
  const img = { imageBase64: SAMPLE_IMAGE_BASE64, filename: "a.jpg" };
  await postGroup(env, "sync-secret", { text: "THƯ MỜI\nmón", images: [img] });
  assert.equal(calls.find((c) => c.method === "sendPhoto").body.message_thread_id, "1234");
  await postGroup(env, "sync-secret", { text: "THƯ MỜI\nmón", images: [img, img] });
  assert.equal(calls.find((c) => c.method === "sendMediaGroup").body.message_thread_id, "1234");
  await postGroup(env, "sync-secret", { text: "THƯ MỜI", images: [] });
  assert.equal(calls.find((c) => c.method === "sendMessage").body.message_thread_id, "1234");
});

test("POST /group/post: **bold** markup becomes <b>, caption sits above the photo", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "sync-secret", DISH_GROUP_CHAT_ID: "-1001" });
  await postGroup(env, "sync-secret", {
    text: "**THƯ MỜI**\n▪ **Xôi** <a>",
    images: [{ imageBase64: SAMPLE_IMAGE_BASE64, filename: "a.jpg" }],
  });
  const photo = calls.find((c) => c.method === "sendPhoto").body;
  assert.equal(photo.caption, "<b>THƯ MỜI</b>\n▪ <b>Xôi</b> &lt;a&gt;");
  assert.equal(photo.show_caption_above_media, "true");
});

test("POST /group/post album: caption above the media is set on every item (Telegram requires it)", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", stubFetch(calls));
  const env = makeEnv({ SYNC_SECRET: "sync-secret", DISH_GROUP_CHAT_ID: "-1001" });
  const img = { imageBase64: SAMPLE_IMAGE_BASE64, filename: "a.jpg" };
  await postGroup(env, "sync-secret", { text: "**THƯ MỜI**\nmón", images: [img, img] });
  const media = JSON.parse(calls.find((c) => c.method === "sendMediaGroup").body.media);
  assert.deepEqual(media.map((m) => m.show_caption_above_media), [true, true]);
  assert.ok(media[0].caption && media[1].caption === undefined);
});

test("/xoa on one photo of a posted album deletes the whole post", async (t) => {
  const calls = [];
  t.mock.method(
    globalThis,
    "fetch",
    stubFetch(calls, { sendMediaGroup: { result: [{ message_id: 70 }, { message_id: 71 }] } }),
  );
  const env = makeEnv({ ADMIN_CHAT_ID: "999", BOT_TOKEN: "555:abc", SYNC_SECRET: "s", DISH_GROUP_CHAT_ID: "-100" });
  const img = { imageBase64: SAMPLE_IMAGE_BASE64, filename: "a.jpg" };
  assert.equal((await postGroup(env, "s", { text: "**THƯ MỜI**\nmón", images: [img, img] })).status, 200);
  calls.length = 0;
  await post(
    env,
    telegramUpdate({
      message: {
        chat: { id: -100, type: "supergroup" }, message_id: 80, from: { id: 999 }, date: 1,
        text: "/xoa@BachHoa705_bot", reply_to_message: { message_id: 71, from: { id: 555, is_bot: true } },
      },
    }),
  );
  const dels = calls.filter((c) => c.method === "deleteMessages").map((c) => c.body.message_ids);
  assert.deepEqual(dels, [[70, 71], [80]]);
});
