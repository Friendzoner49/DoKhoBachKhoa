// "Gửi hóa đơn" from the owner's phone (12/12/2026). The desktop app pushes the finalized,
// not-yet-sent invoices (text already built by the app) into ONE KV key; the admin picks one in
// the bot, confirms, and the Worker sends it to that customer's own chat(s) itself -- so it
// works while the PC is off. The app later pulls the list of sent ids and marks them.
// Admin only, checked again inside every callback. callback_data carries ids + a content
// version only (<= 64 bytes); a button from an older list is refused.
const SNAPSHOT_KEY = "adm:invoices";
const SENT_KEY = "adm:invsent";
const KEEP_SENT_MS = 30 * 24 * 60 * 60 * 1000;
const MAX_ITEMS = 40;
export const INVOICE_SELECT = "iv:";
export const INVOICE_CONFIRM = "ic:";
export const INVOICE_CANCEL = "ix";

const isAdminId = (env, id) => Boolean(env.ADMIN_CHAT_ID) && String(id) === env.ADMIN_CHAT_ID;
const versionOf = (items) => {
  let h = 5381;
  for (const ch of JSON.stringify(items)) h = ((h * 33) ^ ch.codePointAt(0)) >>> 0;
  return h.toString(36);
};
const money = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ".");

async function readJson(env, key, fallback) {
  const raw = await env.ORDER_KV.get(key);
  return raw ? JSON.parse(raw) : fallback;
}

// App -> Worker. Replaces the whole list. Returns how many entries were accepted.
export async function storeInvoiceSnapshot(env, items) {
  const clean = items
    .filter(
      (i) =>
        Number.isInteger(i?.id) &&
        typeof i.text === "string" &&
        i.text.length > 0 &&
        i.text.length <= 3800 &&
        Array.isArray(i.chat_ids) &&
        i.chat_ids.length > 0,
    )
    .slice(0, MAX_ITEMS)
    .map((i) => ({
      id: i.id,
      name: String(i.name || "").slice(0, 40),
      total: Number.isFinite(i.total) ? i.total : 0,
      chat_ids: i.chat_ids.map(String),
      text: i.text,
    }));
  await env.ORDER_KV.put(SNAPSHOT_KEY, JSON.stringify({ ver: versionOf(clean), items: clean }));
  return clean.length;
}

// Worker -> app: ids already sent from the phone.
export async function listSentInvoices(env) {
  return readJson(env, SENT_KEY, []);
}

async function sentIds(env, now = Date.now()) {
  return (await listSentInvoices(env)).filter((e) => e.ts > now - KEEP_SENT_MS);
}

const label = (i) => `#${i.id} · ${i.name || "khách"} · ${money(i.total)} ₽`;

// Buttons for the invoices not yet sent (optionally only those of one Telegram chat).
export async function sendInvoiceList(env, tg, chatId, onlyChat) {
  const { ver, items } = await readJson(env, SNAPSHOT_KEY, { ver: "", items: [] });
  const done = new Set((await sentIds(env)).map((e) => e.id));
  const open = items.filter((i) => !done.has(i.id) && (!onlyChat || i.chat_ids.includes(String(onlyChat))));
  if (open.length === 0) {
    if (!onlyChat) {
      await tg.sendMessage(
        chatId,
        "Không có hóa đơn nào đang chờ gửi. (App cần được mở một lần để cập nhật danh sách hóa đơn mới.)",
      );
    }
    return 0;
  }
  const keyboard = open.map((i) => [{ text: label(i).slice(0, 60), callback_data: `${INVOICE_SELECT}${i.id}:${ver}` }]);
  await tg.sendMessage(chatId, "🧾 Chọn hóa đơn muốn gửi cho khách (sẽ hỏi lại trước khi gửi):", {
    reply_markup: { inline_keyboard: keyboard },
  });
  return open.length;
}

function parseData(data, prefix) {
  const [id, ver] = data.slice(prefix.length).split(":");
  return { id: Number(id), ver };
}

async function answer(tg, query, text) {
  try {
    await tg.answerCallbackQuery(query.id, text ? { text, show_alert: true } : {});
  } catch (_err) {
    // expired -- harmless
  }
}

export async function handleInvoiceTap(query, ctx) {
  const { tg, env } = ctx;
  if (!isAdminId(env, query.from?.id)) {
    await answer(tg, query);
    return;
  }
  const chatId = query.message?.chat?.id;
  if (query.data === INVOICE_CANCEL) {
    await answer(tg, query, "Đã hủy, chưa làm gì.");
    if (chatId != null) await tg.editMessageText(chatId, query.message.message_id, "Đã hủy, chưa làm gì.").catch(() => {});
    return;
  }
  const confirming = query.data.startsWith(INVOICE_CONFIRM);
  const { id, ver } = parseData(query.data, confirming ? INVOICE_CONFIRM : INVOICE_SELECT);
  const snapshot = await readJson(env, SNAPSHOT_KEY, { ver: "", items: [] });
  const item = snapshot.items.find((i) => i.id === id);
  if (!item || snapshot.ver !== ver) {
    await answer(tg, query, "Danh sách đã cũ, gõ /hoadon để xem lại.");
    return;
  }
  if ((await sentIds(env)).some((e) => e.id === id)) {
    await answer(tg, query, "Hóa đơn này đã gửi rồi.");
    return;
  }
  if (!confirming) {
    await answer(tg, query);
    await tg.sendMessage(chatId, `Gửi hóa đơn ${label(item)} cho khách?\n\n${item.text}`, {
      reply_markup: {
        inline_keyboard: [
          [
            { text: "✅ Gửi", callback_data: `${INVOICE_CONFIRM}${id}:${ver}` },
            { text: "⏹ Hủy", callback_data: INVOICE_CANCEL },
          ],
        ],
      },
    });
    return;
  }
  // Mark first: a double tap must never send twice (a failed send is retried by /hoadon).
  const results = [];
  let ok = 0;
  for (const chat of item.chat_ids) {
    try {
      await tg.sendMessage(chat, item.text);
      ok += 1;
    } catch (err) {
      results.push(String(err.message || err));
    }
  }
  if (ok > 0) {
    const kept = await sentIds(env);
    await env.ORDER_KV.put(SENT_KEY, JSON.stringify([...kept, { id, ts: Date.now() }]));
  }
  await answer(tg, query);
  const text =
    ok > 0
      ? `✅ Đã gửi hóa đơn ${label(item)} cho khách.`
      : `⚠️ Không gửi được hóa đơn ${label(item)}: ${results[0] || "không rõ lý do"}`;
  if (chatId != null) await tg.editMessageText(chatId, query.message.message_id, text).catch(() => tg.sendMessage(chatId, text));
}
