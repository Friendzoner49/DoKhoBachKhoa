// Star ratings for pre-order dishes (12/12/2026). The desktop app decides WHO may be
// asked and WHEN (linked customers whose dish invoice the owner marked paid, 30-60 min
// later, never at night -- shop.core.ratings) and POSTs those jobs to /notify/rating.
// This file stores the jobs, sends each when due (the cron, every 10 minutes), remembers
// who was asked, records a tap, and lets the app pull the votes.
//
// KV keys:  rjob:<send_at ms, 13 digits>:<dish_key>:<chat_id> -> a job waiting for its time
//           rprompt:<dish_key>:<chat_id>  -> asked (a tap from anyone else is refused)
//           rremind:<due ms, 13 digits>:<dish_key>:<chat_id> -> one polite reminder, 2 days after the
//                                           request, only if the customer has not voted by then
//           rating:<dish_key>:<chat_id>   -> {stars, rated_at}   (latest tap wins)
// Nothing here ever exposes one customer's vote to another: /sync/ratings is behind
// SYNC_SECRET and the site only gets aggregates from the app.
import { telegramApi } from "./telegram.js";

export const RATE_PREFIX = "rate:";
const PROMPT = "rprompt:";
const RATING = "rating:";
const JOB = "rjob:";
const REMIND = "rremind:";
const REMIND_AFTER_MS = 2 * 24 * 60 * 60 * 1000;
const JOB_TTL_SECONDS = 60 * 60 * 24 * 5;
const MAX_CALLBACK_BYTES = 64;
const MAX_SENDS_PER_RUN = 30; // free tier: 50 subrequests per invocation

// Comments (12/12/2026): after a star tap the customer may add a few words, under their first
// name or under a random funny alias. KV: rcomment:<dish>:<chat> -> {text, anon, name, at};
// rcwait:<chat> -> {dish_key, anon, name} = "the next plain text from this chat is the comment".
export const COMMENT_PREFIX = "rcm:";
const COMMENT = "rcomment:";
const COMMENT_WAIT = "rcwait:";
const COMMENT_WAIT_TTL_SECONDS = 60 * 60 * 24;
const MAX_COMMENT_CHARS = 300;
const ANIMALS = [
  "Cừu non", "Cá vàng", "Mèo mướp", "Chó con", "Thỏ trắng", "Gấu trúc", "Vịt con", "Sóc nâu", "Heo con", "Hươu cao cổ",
  "Chim sẻ", "Cú mèo", "Rùa con", "Ếch xanh", "Voi con", "Khỉ con", "Cáo nhỏ", "Hải ly", "Bồ câu", "Ong mật",
  "Bướm vàng", "Kiến thợ", "Cua đỏ", "Tôm hùm", "Lạc đà", "Hà mã", "Sư tử con", "Hổ con", "Dê con", "Gà con",
];
const TRAITS = [
  "vui tính", "ham ăn", "hiền lành", "tò mò", "lém lỉnh", "dễ thương", "mê ngủ", "thích đi chợ", "hay cười", "nhanh nhẹn",
  "biết thưởng thức", "sành ăn", "chăm chỉ", "mơ mộng", "hóm hỉnh", "thân thiện", "yêu bếp", "khó tính", "ngoan ngoãn", "thích khám phá",
  "mê đồ ngon", "lạc quan", "tinh nghịch", "điềm đạm", "đói bụng", "háo hức", "thích sưu tầm", "hào phóng", "nhí nhảnh", "thông thái",
];

function pick(list) {
  const buf = new Uint32Array(1);
  crypto.getRandomValues(buf);
  return list[buf[0] % list.length];
}

// "Cừu non vui tính": random, and different from the aliases already used on this dish.
export function randomAlias(taken = new Set()) {
  let alias = "";
  for (let i = 0; i < 8; i += 1) {
    alias = `${pick(ANIMALS)} ${pick(TRAITS)}`;
    if (!taken.has(alias)) break;
  }
  return alias;
}

// The Telegram first name, safe to show on a public page (no control characters, short).
function publicFirstName(from) {
  const cleaned = String(from?.first_name || "").replace(/[\x00-\x1f\x7f<>]/g, "").trim();
  return [...cleaned].slice(0, 30).join("");
}

export function ratingKeyboard(dishKey) {
  return {
    inline_keyboard: [[1, 2, 3, 4, 5].map((n) => ({ text: "⭐".repeat(1) + n, callback_data: `${RATE_PREFIX}${dishKey}:${n}` }))],
  };
}

export function requestText(dishName) {
  return (
    "Kính chào bạn, shop rất mong được lắng nghe cảm nhận của bạn.\n\n" +
    `Bạn đã có trải nghiệm thế nào với món ${dishName} ạ? Mời bạn bấm số sao bên dưới để chấm giúp shop nhé ` +
    "(1 = chưa hài lòng, 5 = rất hài lòng). Xin chân thành cảm ơn bạn!"
  );
}

export function reminderText(dishName) {
  return (
    `Kính chào bạn, shop xin phép nhắc nhẹ một lần cuối về món ${dishName} ạ.\n\n` +
    "Nếu bạn có chút thời gian, mời bạn bấm số sao bên dưới để chia sẻ trải nghiệm giúp shop. " +
    "Nếu bạn đang bận thì không sao cả, bạn cứ bỏ qua tin này ạ. Xin chân thành cảm ơn bạn!"
  );
}

export async function sendRatingRequests(env, messages, { reminder = false } = {}) {
  const tg = telegramApi(env.BOT_TOKEN);
  const results = [];
  for (const m of messages) {
    const base = { chat_id: m.chat_id, dish_key: m.dish_key };
    try {
      if (!m.dish_key || new TextEncoder().encode(`${RATE_PREFIX}${m.dish_key}:5`).length > MAX_CALLBACK_BYTES) {
        throw new Error("Mã món quá dài để làm nút bấm.");
      }
      // Record the prompt BEFORE sending, so a fast tap is never refused.
      if (!reminder) await env.ORDER_KV.put(`${PROMPT}${m.dish_key}:${m.chat_id}`, new Date().toISOString());
      await tg.sendMessage(m.chat_id, reminder ? reminderText(m.dish_name) : requestText(m.dish_name), {
        reply_markup: ratingKeyboard(m.dish_key),
      });
      if (!reminder) {
        // The one and only reminder, due in 2 days (skipped if they vote before then).
        await env.ORDER_KV.put(
          `${REMIND}${String(Date.now() + REMIND_AFTER_MS).padStart(13, "0")}:${m.dish_key}:${m.chat_id}`,
          JSON.stringify({ chat_id: m.chat_id, dish_key: m.dish_key, dish_name: m.dish_name }),
          { expirationTtl: JOB_TTL_SECONDS },
        );
      }
      results.push({ ...base, ok: true });
    } catch (err) {
      if (!reminder) await env.ORDER_KV.delete(`${PROMPT}${m.dish_key}:${m.chat_id}`).catch(() => {});
      results.push({ ...base, ok: false, error: String(err.message || err) });
    }
  }
  return results;
}

// The app hands over jobs (with the time each should go out); nothing is sent here.
export async function storeRatingJobs(env, jobs) {
  const results = [];
  for (const j of jobs) {
    const base = { chat_id: j.chat_id, dish_key: j.dish_key };
    const at = Date.parse(j.send_at);
    if (!j.dish_key || !j.chat_id || !j.dish_name || Number.isNaN(at)) {
      results.push({ ...base, ok: false, error: "Thiếu thông tin hoặc giờ gửi sai." });
      continue;
    }
    try {
      await env.ORDER_KV.put(
        `${JOB}${String(at).padStart(13, "0")}:${j.dish_key}:${j.chat_id}`,
        JSON.stringify({ chat_id: j.chat_id, dish_key: j.dish_key, dish_name: j.dish_name }),
        { expirationTtl: JOB_TTL_SECONDS },
      );
      // The chat counts as asked from now on, whether or not the message has gone out.
      results.push({ ...base, ok: true });
    } catch (err) {
      results.push({ ...base, ok: false, error: String(err.message || err) });
    }
  }
  return results;
}

// Cron: send every job whose time has come. A job is deleted whether the send worked or not
// (a customer who blocked the bot must not be retried every 10 minutes).
export async function runRatingJobs(env, now = Date.now()) {
  const due = [];
  let cursor;
  for (;;) {
    const page = await env.ORDER_KV.list({ prefix: JOB, cursor });
    for (const k of page.keys) due.push(k.name);
    if (page.list_complete || !page.cursor) break;
    cursor = page.cursor;
  }
  due.sort();
  const cutoff = `${JOB}${String(now).padStart(13, "0")}~`;
  const batch = due.filter((name) => name < cutoff).slice(0, MAX_SENDS_PER_RUN);
  let sent = 0;
  for (const name of batch) {
    const raw = await env.ORDER_KV.get(name);
    await env.ORDER_KV.delete(name);
    if (!raw) continue;
    const [r] = await sendRatingRequests(env, [JSON.parse(raw)]);
    if (r.ok) sent += 1;
    else console.error("rating send failed:", r.dish_key, r.error);
  }
  sent += await runRatingReminders(env, now);
  return sent;
}

// The single reminder, 2 days after the request: sent only if the customer has not voted.
async function runRatingReminders(env, now) {
  const names = [];
  let cursor;
  for (;;) {
    const page = await env.ORDER_KV.list({ prefix: REMIND, cursor });
    for (const k of page.keys) names.push(k.name);
    if (page.list_complete || !page.cursor) break;
    cursor = page.cursor;
  }
  names.sort();
  const cutoff = `${REMIND}${String(now).padStart(13, "0")}~`;
  let sent = 0;
  for (const name of names.filter((n) => n < cutoff).slice(0, MAX_SENDS_PER_RUN)) {
    const raw = await env.ORDER_KV.get(name);
    await env.ORDER_KV.delete(name);
    if (!raw) continue;
    const entry = JSON.parse(raw);
    if (await env.ORDER_KV.get(`${RATING}${entry.dish_key}:${entry.chat_id}`)) continue; // already voted
    const [r] = await sendRatingRequests(env, [entry], { reminder: true });
    if (r.ok) sent += 1;
  }
  return sent;
}

// A star tap. Refused unless the tapper's own chat was asked about this dish (a forwarded
// or stale button cannot vote for someone else).
export async function handleRatingTap(query, ctx) {
  const { tg, env } = ctx;
  const answer = async (text) => {
    try {
      await tg.answerCallbackQuery(query.id, text ? { text } : {});
    } catch (_err) {
      // expired -- harmless
    }
  };
  const match = /^rate:(.+):([1-5])$/.exec(query.data || "");
  const chatId = query.message?.chat?.id;
  if (!match || chatId == null || String(query.from?.id) !== String(chatId) || query.message?.chat?.type !== "private") {
    await answer("Nút này không còn dùng được.");
    return;
  }
  const [, dishKey, stars] = match;
  if (!(await env.ORDER_KV.get(`${PROMPT}${dishKey}:${chatId}`))) {
    await answer("Lời mời chấm sao này đã hết hạn.");
    return;
  }
  await env.ORDER_KV.put(`${RATING}${dishKey}:${chatId}`, JSON.stringify({ stars: Number(stars), rated_at: new Date().toISOString() }));
  await answer("Cảm ơn bạn đã chấm sao!");
  const thanks = `Cảm ơn bạn! Bạn đã chấm ${stars} ⭐ cho món này.`;
  try {
    if (await env.ORDER_KV.get(`${COMMENT}${dishKey}:${chatId}`)) {
      await tg.editMessageText(chatId, query.message.message_id, thanks);
      return;
    }
    const name = publicFirstName(query.from);
    const rows = [];
    if (name) rows.push([{ text: `✍️ Viết nhận xét (hiện tên ${name})`, callback_data: `${COMMENT_PREFIX}${dishKey}:n` }]);
    rows.push([{ text: "🙈 Viết nhận xét ẩn danh", callback_data: `${COMMENT_PREFIX}${dishKey}:a` }]);
    rows.push([{ text: "Bỏ qua", callback_data: `${COMMENT_PREFIX}${dishKey}:x` }]);
    await tg.editMessageText(
      chatId,
      query.message.message_id,
      `${thanks}\n\nBạn có muốn để lại vài lời nhận xét không ạ? Nhận xét sẽ hiện công khai trên website để các bạn đến sau tham khảo.`,
      { reply_markup: { inline_keyboard: rows } },
    );
  } catch (_err) {
    // stale -- the vote is already saved
  }
}

// A tap on "viết nhận xét" / "ẩn danh" / "bỏ qua". Same checks as a star tap: it must be the
// customer's own private chat and that chat must have been asked about this dish (= bought it).
export async function handleCommentChoice(query, ctx) {
  const { tg, env } = ctx;
  const answer = async (text) => {
    try {
      await tg.answerCallbackQuery(query.id, text ? { text } : {});
    } catch (_err) {
      // expired -- harmless
    }
  };
  const match = /^rcm:(.+):([nax])$/.exec(query.data || "");
  const chatId = query.message?.chat?.id;
  if (!match || chatId == null || String(query.from?.id) !== String(chatId) || query.message?.chat?.type !== "private") {
    await answer("Nút này không còn dùng được.");
    return;
  }
  const [, dishKey, choice] = match;
  const show = async (text, extra) => {
    try {
      await tg.editMessageText(chatId, query.message.message_id, text, extra);
    } catch (_err) {
      // stale
    }
  };
  if (choice === "x") {
    await env.ORDER_KV.delete(`${COMMENT_WAIT}${chatId}`).catch(() => {});
    await answer();
    await show("Cảm ơn bạn đã chấm sao! Hẹn bạn lần sau ạ.");
    return;
  }
  if (!(await env.ORDER_KV.get(`${PROMPT}${dishKey}:${chatId}`))) {
    await answer("Lời mời này đã hết hạn.");
    return;
  }
  if (await env.ORDER_KV.get(`${COMMENT}${dishKey}:${chatId}`)) {
    await answer("Bạn đã gửi nhận xét cho món này rồi ạ.");
    return;
  }
  let name;
  if (choice === "a") {
    const taken = new Set();
    const page = await env.ORDER_KV.list({ prefix: `${COMMENT}${dishKey}:` });
    for (const k of page.keys) {
      const raw = await env.ORDER_KV.get(k.name);
      if (raw) taken.add(JSON.parse(raw).name);
    }
    name = randomAlias(taken);
  } else {
    name = publicFirstName(query.from);
    if (!name) {
      await answer("Không đọc được tên của bạn, mời chọn ẩn danh nhé.");
      return;
    }
  }
  await env.ORDER_KV.put(`${COMMENT_WAIT}${chatId}`, JSON.stringify({ dish_key: dishKey, anon: choice === "a", name }), {
    expirationTtl: COMMENT_WAIT_TTL_SECONDS,
  });
  await answer();
  await show(
    `Mời bạn gõ nhận xét và gửi vào đây (tối đa ${MAX_COMMENT_CHARS} chữ). Nhận xét sẽ hiện trên website dưới tên "${name}".`,
    { reply_markup: { inline_keyboard: [[{ text: "⏹ Thoát", callback_data: `${COMMENT_PREFIX}${dishKey}:x` }]] } },
  );
}

// Called by handleMessage BEFORE order parsing / relaying. Returns true when the message was
// taken as a comment (or answered as a refused one) so the caller stops. A "/command" cancels
// the waiting and returns false so the command still runs.
export async function handleCommentText(message, ctx) {
  const { tg, env } = ctx;
  const chatId = message.chat.id;
  const raw = await env.ORDER_KV.get(`${COMMENT_WAIT}${chatId}`);
  if (!raw) return false;
  const text = (message.text || "").replace(/\s+/g, " ").trim();
  if (!text) return false;
  if (text.startsWith("/")) {
    await env.ORDER_KV.delete(`${COMMENT_WAIT}${chatId}`).catch(() => {});
    return false;
  }
  const wait = JSON.parse(raw);
  if ([...text].length > MAX_COMMENT_CHARS) {
    await tg.sendMessage(chatId, `Nhận xét dài quá (tối đa ${MAX_COMMENT_CHARS} chữ), bạn rút gọn rồi gửi lại giúp shop nhé.`);
    return true;
  }
  if (/https?:|www\.|t\.me\/|@\w{4,}/i.test(text)) {
    await tg.sendMessage(chatId, "Nhận xét không đăng được đường link hay tên người dùng, bạn gõ lại bằng chữ thường giúp shop nhé.");
    return true;
  }
  if (!(await env.ORDER_KV.get(`${PROMPT}${wait.dish_key}:${chatId}`))) {
    await env.ORDER_KV.delete(`${COMMENT_WAIT}${chatId}`).catch(() => {});
    return false;
  }
  await env.ORDER_KV.put(
    `${COMMENT}${wait.dish_key}:${chatId}`,
    JSON.stringify({ text, anon: Boolean(wait.anon), name: wait.name, at: new Date().toISOString() }),
  );
  await env.ORDER_KV.delete(`${COMMENT_WAIT}${chatId}`).catch(() => {});
  await tg.sendMessage(chatId, `Cảm ơn bạn rất nhiều! Nhận xét của bạn sẽ hiện trên website dưới tên "${wait.name}" ạ.`);
  return true;
}

export async function listComments(env) {
  const out = [];
  let cursor;
  for (;;) {
    const page = await env.ORDER_KV.list({ prefix: COMMENT, cursor });
    for (const k of page.keys) {
      const raw = await env.ORDER_KV.get(k.name);
      if (!raw) continue;
      const rest = k.name.slice(COMMENT.length);
      const cut = rest.lastIndexOf(":");
      out.push({ dish_key: rest.slice(0, cut), chat_id: rest.slice(cut + 1), ...JSON.parse(raw) });
    }
    if (page.list_complete || !page.cursor) break;
    cursor = page.cursor;
  }
  return out;
}

export async function listRatings(env) {
  const out = [];
  let cursor;
  for (;;) {
    const page = await env.ORDER_KV.list({ prefix: RATING, cursor });
    for (const k of page.keys) {
      const raw = await env.ORDER_KV.get(k.name);
      if (!raw) continue;
      const rest = k.name.slice(RATING.length);
      const cut = rest.lastIndexOf(":");
      out.push({ dish_key: rest.slice(0, cut), chat_id: rest.slice(cut + 1), ...JSON.parse(raw) });
    }
    if (page.list_complete || !page.cursor) break;
    cursor = page.cursor;
  }
  return out;
}
