// "Ghi thanh toán" from the owner's phone (12/12/2026, /thanhtoan). The ledger lives only in the
// desktop app, so the bot never writes money itself: the admin picks a customer's unpaid invoices and
// confirms; the Worker queues ONE command; the app applies it the next time it syncs (re-checking
// every amount against its own books, idempotent by command id) and acks the result, which the Worker
// relays to the admin. Admin only, re-checked in every callback; callback_data = ids + a content
// version (<= 64 bytes); a button from an older list is refused.
import { listCommands, queueCommand, removeCommands } from "./adminQueue.js";
import { markReopenAcked } from "./adminReopen.js";

const DEBTS_KEY = "adm:debts";
const MAX_CUSTOMERS = 40;
export const PAY_CUSTOMER = "dp:";
export const PAY_INVOICE = "di:";
export const PAY_CONFIRM = "dy:";

const isAdminId = (env, id) => Boolean(env.ADMIN_CHAT_ID) && String(id) === env.ADMIN_CHAT_ID;
const money = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
const versionOf = (x) => {
  let h = 5381;
  for (const ch of JSON.stringify(x)) h = ((h * 33) ^ ch.codePointAt(0)) >>> 0;
  return h.toString(36);
};
async function readJson(env, key, fallback) {
  const raw = await env.ORDER_KV.get(key);
  return raw ? JSON.parse(raw) : fallback;
}

// App -> Worker: customers with unpaid invoices. Replaces the whole list.
export async function storeDebtSnapshot(env, customers) {
  const clean = customers
    .filter((c) => Number.isInteger(c?.id) && Array.isArray(c.invoices) && c.invoices.length > 0)
    .slice(0, MAX_CUSTOMERS)
    .map((c) => ({
      id: c.id,
      name: String(c.name || "").slice(0, 40),
      invoices: c.invoices
        .filter((i) => Number.isInteger(i?.id) && Number.isInteger(i.remaining) && i.remaining > 0)
        .slice(0, 12)
        .map((i) => ({ id: i.id, remaining: i.remaining })),
    }))
    .filter((c) => c.invoices.length > 0);
  await env.ORDER_KV.put(DEBTS_KEY, JSON.stringify({ ver: versionOf(clean), customers: clean }));
  return clean.length;
}

export const listPayCommands = listCommands;

// App -> Worker after applying: drop those commands and tell the admin what happened.
export async function ackPayCommands(env, tg, results) {
  const done = new Set(results.map((r) => String(r.id)));
  const okIds = new Set(results.filter((r) => r.ok).map((r) => String(r.id)));
  for (const cmd of await listCommands(env)) {
    if (cmd.type === "reopen" && okIds.has(cmd.id)) await markReopenAcked(env, cmd.codes);
  }
  await removeCommands(env, done);
  if (env.ADMIN_CHAT_ID) {
    for (const r of results) {
      try {
        await tg.sendMessage(env.ADMIN_CHAT_ID, String(r.text || (r.ok ? "✅ Đã ghi thanh toán." : "⚠️ Chưa ghi được thanh toán.")).slice(0, 500));
      } catch (_err) {
        // the admin chat is unreachable -- the app still has the result
      }
    }
  }
  return results.length;
}

async function snapshot(env) {
  return readJson(env, DEBTS_KEY, { ver: "", customers: [] });
}

export async function sendDebtList(env, tg, chatId) {
  const { ver, customers } = await snapshot(env);
  if (customers.length === 0) {
    await tg.sendMessage(chatId, "Không có khách nào đang nợ hóa đơn. (App cần được mở một lần để cập nhật danh sách.)");
    return 0;
  }
  const keyboard = customers.map((c) => {
    const total = c.invoices.reduce((s, i) => s + i.remaining, 0);
    return [{ text: `${c.name || "khách"} · nợ ${money(total)} ₽`.slice(0, 60), callback_data: `${PAY_CUSTOMER}${c.id}:${ver}` }];
  });
  await tg.sendMessage(chatId, "💰 Khách nào vừa trả tiền? (sẽ hỏi lại trước khi ghi)", { reply_markup: { inline_keyboard: keyboard } });
  return customers.length;
}

async function answer(tg, query, text) {
  try {
    await tg.answerCallbackQuery(query.id, text ? { text, show_alert: true } : {});
  } catch (_err) {
    // expired -- harmless
  }
}

export async function handlePayTap(query, ctx) {
  const { tg, env } = ctx;
  if (!isAdminId(env, query.from?.id)) {
    await answer(tg, query);
    return;
  }
  const chatId = query.message?.chat?.id;
  const data = query.data;
  const kind = [PAY_CUSTOMER, PAY_INVOICE, PAY_CONFIRM].find((p) => data.startsWith(p));
  const parts = data.slice(kind.length).split(":");
  const customerId = Number(parts[0]);
  const which = kind === PAY_CUSTOMER ? null : parts[1]; // an invoice id, or "a" = all of them
  const ver = parts[kind === PAY_CUSTOMER ? 1 : 2];
  const snap = await snapshot(env);
  const customer = snap.customers.find((c) => c.id === customerId);
  if (!customer || snap.ver !== ver) {
    await answer(tg, query, "Danh sách đã cũ, gõ /thanhtoan để xem lại.");
    return;
  }
  if (kind === PAY_CUSTOMER) {
    await answer(tg, query);
    const keyboard = customer.invoices.map((i) => [
      { text: `Hóa đơn #${i.id} · ${money(i.remaining)} ₽`, callback_data: `${PAY_INVOICE}${customerId}:${i.id}:${ver}` },
    ]);
    if (customer.invoices.length > 1) {
      const total = customer.invoices.reduce((s, i) => s + i.remaining, 0);
      keyboard.push([{ text: `Trả hết · ${money(total)} ₽`, callback_data: `${PAY_INVOICE}${customerId}:a:${ver}` }]);
    }
    keyboard.push([{ text: "⏹ Hủy", callback_data: "ix" }]);
    await tg.sendMessage(chatId, `${customer.name} trả tiền hóa đơn nào?`, { reply_markup: { inline_keyboard: keyboard } });
    return;
  }
  const picked = which === "a" ? customer.invoices : customer.invoices.filter((i) => String(i.id) === which);
  if (picked.length === 0) {
    await answer(tg, query, "Danh sách đã cũ, gõ /thanhtoan để xem lại.");
    return;
  }
  const total = picked.reduce((s, i) => s + i.remaining, 0);
  const what = picked.map((i) => `#${i.id}`).join(", ");
  if (kind === PAY_INVOICE) {
    await answer(tg, query);
    await tg.sendMessage(chatId, `Ghi ${customer.name} đã trả ${money(total)} ₽ (hóa đơn ${what})?`, {
      reply_markup: {
        inline_keyboard: [
          [
            { text: "✅ Ghi", callback_data: `${PAY_CONFIRM}${customerId}:${which}:${ver}` },
            { text: "⏹ Hủy", callback_data: "ix" },
          ],
        ],
      },
    });
    return;
  }
  // Confirmed. The id is deterministic, so a double tap queues one command only.
  const id = `${customerId}:${which}:${ver}`;
  const fresh = await queueCommand(env, {
    id,
    type: "pay",
    customer_id: customerId,
    name: customer.name,
    invoices: picked.map((i) => ({ id: i.id, amount: i.remaining })),
    total,
    ts: Date.now(),
  });
  if (!fresh) {
    await answer(tg, query, "Đã ghi nhận lệnh này rồi, chờ app xử lý.");
    return;
  }
  await answer(tg, query);
  const text = `📝 Đã nhận lệnh: ${customer.name} trả ${money(total)} ₽ (hóa đơn ${what}). App sẽ ghi vào sổ khi được mở, bot sẽ nhắn kết quả.`;
  if (chatId != null) await tg.editMessageText(chatId, query.message.message_id, text).catch(() => tg.sendMessage(chatId, text));
}
