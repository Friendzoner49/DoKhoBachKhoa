// "Mở bán lại" a closed pre-order dish from the owner's phone (12/12/2026, /mobanlai).
// Two effects of one confirmation:
//  1. LIVE: a Worker-side override (KV "adm:reopened") that the bot's order checks and the public
//     website (via GET /stock) apply on top of the published catalog, so the dish lights up at once;
//  2. BOOKS: a command for the desktop app (adminQueue.js), which reopens the dish in its own
//     database. After the app acked it AND the owner published the site, the override is dropped
//     (the catalog then says the same), so a later pause/edit in the app is never overruled.
// Admin only, re-checked in every callback; callback_data = indexes + a content version.
import { queueCommand } from "./adminQueue.js";

const LIST_KEY = "adm:reopenable";
const OVERRIDE_KEY = "adm:reopened";
const KEEP_MS = 30 * 24 * 60 * 60 * 1000;
const SPB_OFFSET_H = 3; // Saint Petersburg, no daylight saving
export const REOPEN_DISH = "rp:";
export const REOPEN_DEADLINE = "rt:";
export const REOPEN_QTY = "rq:";
export const REOPEN_CONFIRM = "rc:";
const QTYS = ["u", "5", "10", "15", "20", "30"]; // "u" = unlimited

const isAdminId = (env, id) => Boolean(env.ADMIN_CHAT_ID) && String(id) === env.ADMIN_CHAT_ID;
const versionOf = (x) => {
  let h = 5381;
  for (const ch of JSON.stringify(x)) h = ((h * 33) ^ ch.codePointAt(0)) >>> 0;
  return h.toString(36);
};
async function readJson(env, key, fallback) {
  const raw = await env.ORDER_KV.get(key);
  return raw ? JSON.parse(raw) : fallback;
}

// App -> Worker: active dishes that are past their order deadline.
export async function storeReopenable(env, dishes) {
  const clean = dishes
    .filter((d) => d && typeof d.name === "string" && Array.isArray(d.sizes) && d.sizes.length > 0)
    .slice(0, 12)
    .map((d) => ({
      name: d.name.slice(0, 40),
      sizes: d.sizes.slice(0, 8).map((s) => ({ code: String(s.code), name: String(s.name || "").slice(0, 30) })),
    }));
  await env.ORDER_KV.put(LIST_KEY, JSON.stringify({ ver: versionOf(clean), dishes: clean }));
  return clean.length;
}

const pad = (n) => String(n).padStart(2, "0");
// The closing moments offered as buttons, in Saint Petersburg time.
export function deadlinePresets(now = Date.now()) {
  const spb = (offsetDays) => new Date(now + SPB_OFFSET_H * 3600e3 + offsetDays * 86400e3);
  const make = (offsetDays, hour, label) => {
    const d = spb(offsetDays);
    const date = `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
    const time = `${pad(hour)}:00`;
    const iso = `${date}T${time}:00+03:00`;
    return { label: `${label} ${time}`, date, time, iso, ms: Date.parse(iso) };
  };
  return [make(0, 21, "Hôm nay"), make(1, 12, "Ngày mai"), make(1, 20, "Ngày mai"), make(2, 20, "2 ngày nữa")].map((p, i) => ({ ...p, index: i })).filter((p) => p.ms > now + 10 * 60e3);
}

// ---- the live override ----
export async function markReopenAcked(env, codes) {
  const all = await readJson(env, OVERRIDE_KEY, {});
  const now = Date.now();
  for (const code of codes || []) if (all[code]) all[code].acked_at = now;
  await env.ORDER_KV.put(OVERRIDE_KEY, JSON.stringify(all));
}

// Overrides still in force for a catalog published at `catalogUpdatedMs`.
export async function effectiveOverrides(env, catalogUpdatedMs, now = Date.now()) {
  const all = await readJson(env, OVERRIDE_KEY, {});
  const live = {};
  for (const [code, o] of Object.entries(all)) {
    if (o.ts < now - KEEP_MS) continue;
    if (o.acked_at && Number.isFinite(catalogUpdatedMs) && catalogUpdatedMs > o.acked_at) continue; // the catalog has it now
    live[code] = o;
  }
  return live;
}

// What an override changes on a catalog item (also what the website receives).
export function overridePatch(o) {
  const patch = { sale_until: o.sale_until, deadline: o.deadline, in_stock: true };
  if (o.limit) Object.assign(patch, { stock_limit: o.limit, remaining: o.limit, stock_after: o.since });
  return patch;
}

export function applyOverrides(items, overrides) {
  return items.map((item) => {
    const o = overrides[item.code];
    if (!o || !item.sale_until) return item;
    const merged = { ...item, ...overridePatch(o) };
    delete merged.in_stock; // in stock = the key is simply absent
    if (!o.limit) for (const k of ["stock_limit", "remaining", "stock_after"]) delete merged[k];
    return merged;
  });
}

// ---- the admin dialogue ----
async function answer(tg, query, text) {
  try {
    await tg.answerCallbackQuery(query.id, text ? { text, show_alert: true } : {});
  } catch (_err) {
    // expired -- harmless
  }
}

export async function sendReopenList(env, tg, chatId) {
  const { ver, dishes } = await readJson(env, LIST_KEY, { ver: "", dishes: [] });
  if (dishes.length === 0) {
    await tg.sendMessage(chatId, "Không có món nào đã hết hạn đặt để mở bán lại. (App cần được mở một lần để cập nhật danh sách.)");
    return 0;
  }
  const keyboard = dishes.map((d, i) => [{ text: `🔁 ${d.name}`.slice(0, 60), callback_data: `${REOPEN_DISH}${i}:${ver}` }]);
  await tg.sendMessage(chatId, "Mở bán lại món nào?", { reply_markup: { inline_keyboard: keyboard } });
  return dishes.length;
}

export async function handleReopenTap(query, ctx) {
  const { tg, env } = ctx;
  if (!isAdminId(env, query.from?.id)) {
    await answer(tg, query);
    return;
  }
  const chatId = query.message?.chat?.id;
  const kind = [REOPEN_DISH, REOPEN_DEADLINE, REOPEN_QTY, REOPEN_CONFIRM].find((p) => query.data.startsWith(p));
  const parts = query.data.slice(kind.length).split(":");
  const idx = Number(parts[0]);
  const ver = parts[parts.length - 1];
  const list = await readJson(env, LIST_KEY, { ver: "", dishes: [] });
  const dish = list.dishes[idx];
  const stale = async () => answer(tg, query, "Danh sách đã cũ, gõ /mobanlai để xem lại.");
  if (!dish || list.ver !== ver) return stale();
  const presets = deadlinePresets();

  if (kind === REOPEN_DISH) {
    await answer(tg, query);
    const keyboard = presets.map((p) => [{ text: p.label, callback_data: `${REOPEN_DEADLINE}${idx}:${p.index}:${ver}` }]);
    keyboard.push([{ text: "⏹ Hủy", callback_data: "ix" }]);
    await tg.sendMessage(chatId, `${dish.name}: nhận đặt đến lúc nào? (giờ Saint Petersburg)`, { reply_markup: { inline_keyboard: keyboard } });
    return;
  }
  const preset = presets.find((p) => String(p.index) === parts[1]);
  if (!preset) return answer(tg, query, "Mốc giờ này đã qua, gõ /mobanlai để chọn lại.");
  if (kind === REOPEN_DEADLINE) {
    await answer(tg, query);
    const keyboard = [QTYS.slice(0, 3), QTYS.slice(3)].map((row) =>
      row.map((q) => ({ text: q === "u" ? "Không giới hạn" : `${q} suất`, callback_data: `${REOPEN_QTY}${idx}:${preset.index}:${q}:${ver}` })),
    );
    keyboard.push([{ text: "⏹ Hủy", callback_data: "ix" }]);
    await tg.sendMessage(chatId, "Số suất cho mỗi cỡ?", { reply_markup: { inline_keyboard: keyboard } });
    return;
  }
  const q = parts[2];
  if (!QTYS.includes(q)) return stale();
  const limit = q === "u" ? null : Number(q);
  const sizes = dish.sizes.map((s) => s.name || s.code).join(", ");
  const summary = `${dish.name} (${sizes}): nhận đặt đến ${preset.label}, ${limit ? `${limit} suất mỗi cỡ` : "không giới hạn suất"}`;
  if (kind === REOPEN_QTY) {
    await answer(tg, query);
    await tg.sendMessage(chatId, `Mở bán lại ngay? ${summary}`, {
      reply_markup: {
        inline_keyboard: [
          [
            { text: "✅ Mở bán", callback_data: `${REOPEN_CONFIRM}${idx}:${preset.index}:${q}:${ver}` },
            { text: "⏹ Hủy", callback_data: "ix" },
          ],
        ],
      },
    });
    return;
  }
  // Confirmed: live override first (so the web lights up now), then the command for the app.
  const now = Date.now();
  const codes = dish.sizes.map((s) => s.code);
  const cmdId = `r:${idx}:${preset.index}:${q}:${ver}`;
  const fresh = await queueCommand(env, {
    id: cmdId,
    type: "reopen",
    name: dish.name,
    codes,
    sale_until: preset.date,
    sale_until_time: preset.time,
    limit,
    ts: now,
  });
  if (!fresh) return answer(tg, query, "Đã mở bán lại rồi, chờ app ghi vào sổ.");
  const all = await readJson(env, OVERRIDE_KEY, {});
  for (const code of codes) {
    all[code] = { sale_until: preset.date, sale_until_time: preset.time, deadline: preset.iso, limit, since: now, ts: now };
  }
  await env.ORDER_KV.put(OVERRIDE_KEY, JSON.stringify(all));
  await answer(tg, query);
  const text = `✅ Đã mở bán lại: ${summary}. Web và bot nhận đặt ngay. App sẽ ghi vào sổ khi được mở; sau đó nhớ bấm "Cập nhật website giá".`;
  if (chatId != null) await tg.editMessageText(chatId, query.message.message_id, text).catch(() => tg.sendMessage(chatId, text));
}
