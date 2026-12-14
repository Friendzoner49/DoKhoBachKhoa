// One button menu for the owner (12/12/2026): /menu (and /start in the admin chat) shows every
// admin function as a button with a count of what is waiting, so no command has to be remembered.
// Admin only, re-checked in the callback.
import { listCommands } from "./adminQueue.js";

export const MENU_PREFIX = "am:";

const isAdminId = (env, id) => Boolean(env.ADMIN_CHAT_ID) && String(id) === env.ADMIN_CHAT_ID;

async function count(env, key, pick) {
  try {
    const raw = await env.ORDER_KV.get(key);
    return raw ? pick(JSON.parse(raw)) : 0;
  } catch (_err) {
    return 0;
  }
}

export async function sendAdminMenu(env, tg, chatId) {
  const sent = new Set(
    JSON.parse((await env.ORDER_KV.get("adm:invsent")) || "[]").map((e) => e.id),
  );
  const [invoices, debts, dishes, queued] = await Promise.all([
    count(env, "adm:invoices", (s) => s.items.filter((i) => !sent.has(i.id)).length),
    count(env, "adm:debts", (s) => s.customers.length),
    count(env, "adm:reopenable", (s) => s.dishes.length),
    listCommands(env).then((q) => q.length).catch(() => 0),
  ]);
  const badge = (n) => (n > 0 ? ` (${n})` : "");
  const keyboard = [
    [{ text: `🧾 Gửi hóa đơn cho khách${badge(invoices)}`, callback_data: `${MENU_PREFIX}inv` }],
    [{ text: `💰 Ghi khách đã trả tiền${badge(debts)}`, callback_data: `${MENU_PREFIX}pay` }],
    [{ text: `🔁 Mở bán lại món${badge(dishes)}`, callback_data: `${MENU_PREFIX}reo` }],
    [{ text: "🧹 Dọn tin nhắn cũ", callback_data: `${MENU_PREFIX}clean` }],
  ];
  const lines = ["📋 Việc của chủ shop — bấm nút để làm:"];
  if (queued > 0) lines.push(`⏳ ${queued} lệnh đang chờ app xử lý (mở app là tự ghi).`);
  lines.push("Số trong ngoặc là số việc đang chờ. Danh sách do app cập nhật mỗi lần mở app.");
  await tg.sendMessage(chatId, lines.join("\n"), { reply_markup: { inline_keyboard: keyboard } });
}

// `actions`: { inv, pay, reo, clean } each (chatId) => Promise, supplied by handlers.js.
export async function handleMenuTap(query, ctx, actions) {
  const { tg, env } = ctx;
  try {
    await tg.answerCallbackQuery(query.id);
  } catch (_err) {
    // expired -- harmless
  }
  if (!isAdminId(env, query.from?.id)) return;
  const chatId = query.message?.chat?.id;
  const action = actions[query.data.slice(MENU_PREFIX.length)];
  if (chatId != null && action) await action(chatId);
}
