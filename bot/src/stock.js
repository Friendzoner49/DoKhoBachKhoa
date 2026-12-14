// Limited portions of a dish. The published catalog says how many were left
// when the app published ("remaining") and up to which moment orders are
// already counted ("stock_after", ms). Only portions ordered after that are
// subtracted here; the app stays the owner of the real count.
//
// They are kept in ONE KV key, so neither checkout nor the public /stock page
// needs a KV list() (free plan: ~1000 a day, shared with the app's sync).
const RECENT_KEY = "stock:recent";
const KEEP_MS = 14 * 24 * 60 * 60 * 1000;

const isLimited = (item) => Number.isFinite(item.remaining) && Number.isFinite(item.stock_after);

async function readRecent(env) {
  const raw = await env.ORDER_KV.get(RECENT_KEY);
  return raw ? JSON.parse(raw) : [];
}

// ---- strongly consistent path (Durable Object binding STOCK_COUNTER, see stockCounter.js) ----
async function callCounter(env, op) {
  const stub = env.STOCK_COUNTER.get(env.STOCK_COUNTER.idFromName("stock"));
  const ask = async () => (await stub.fetch("https://counter/op", { method: "POST", body: JSON.stringify(op) })).json();
  let reply = await ask();
  if (reply.needSeed) {
    // first use: carry over what the old KV counter holds, once
    await stub.fetch("https://counter/op", { method: "POST", body: JSON.stringify({ type: "seed", rows: await readRecent(env) }) });
    reply = await ask();
  }
  return reply;
}

// Atomic check + record of one order's limited dishes. -> lines that ask for more than is left
// ([] = the portions are now yours). Without the binding it falls back to the old KV counter.
export async function reserveLines(env, lines, now = Date.now()) {
  if (!env.STOCK_COUNTER) {
    const short = await shortLines(env, lines);
    if (short.length === 0) await recordTaken(env, lines, now).catch((err) => console.error("stock record failed:", err));
    return short;
  }
  const limited = lines.filter((l) => isLimited(l.item));
  if (limited.length === 0) return [];
  try {
    const reply = await callCounter(env, {
      type: "reserve",
      ts: now,
      lines: limited.map((l) => ({ code: l.code, qty: l.qty, remaining: l.item.remaining, stock_after: l.item.stock_after })),
    });
    const left = Object.fromEntries((reply.short || []).map((s) => [s.code, s.left]));
    return limited.filter((l) => l.code in left).map((l) => ({ ...l, left: left[l.code] }));
  } catch (err) {
    // Counter unreachable: let the order through (the owner still confirms every order by hand).
    console.error("stock reserve failed:", err);
    return [];
  }
}

// Called once per accepted order, for its limited dishes only.
export async function recordTaken(env, lines, now = Date.now()) {
  const taken = lines.filter((l) => isLimited(l.item)).map((l) => ({ ts: now, code: l.code, qty: l.qty }));
  if (taken.length === 0) return;
  const kept = (await readRecent(env)).filter((e) => e.ts > now - KEEP_MS);
  await env.ORDER_KV.put(RECENT_KEY, JSON.stringify([...kept, ...taken]));
}

// -> { CODE: portions left } for the limited items only.
export async function liveRemaining(env, items) {
  const limited = items.filter(isLimited);
  if (limited.length === 0) return {};
  if (env.STOCK_COUNTER) {
    const reply = await callCounter(env, {
      type: "left",
      items: limited.map((i) => ({ code: i.code, remaining: i.remaining, stock_after: i.stock_after })),
    });
    return reply.left;
  }
  const recent = await readRecent(env);
  const left = {};
  for (const item of limited) {
    const taken = recent
      .filter((e) => e.code === item.code && e.ts > item.stock_after)
      .reduce((sum, e) => sum + e.qty, 0);
    left[item.code] = Math.max(0, item.remaining - taken);
  }
  return left;
}

// The lines of an order that ask for more than is left. If the count can't be
// read, let the order through: the owner still confirms every order by hand.
export async function shortLines(env, lines) {
  let left;
  try {
    left = await liveRemaining(env, lines.map((l) => l.item));
  } catch (err) {
    console.error("stock check failed:", err);
    return [];
  }
  return lines.filter((l) => l.code in left && l.qty > left[l.code]).map((l) => ({ ...l, left: left[l.code] }));
}

// For each sold-out dish, point late customers to the kitchen that cooks it (once per kitchen).
function kitchenLines(short) {
  const seen = new Set();
  const lines = [];
  for (const { item, left } of short) {
    const k = item.kitchen;
    if (left > 0 || !k || !k.name || seen.has(k.name)) continue;
    seen.add(k.name);
    lines.push(k.url ? `${k.name}: ${k.url}` : k.name);
  }
  return lines.length ? ["", "Món đã hết suất, bạn liên hệ bếp để đặt thêm:", ...lines] : [];
}

export function shortText(short) {
  const rows = short.map(({ item, left }) =>
    left > 0 ? `• ${item.name}: chỉ còn ${left} suất` : `• ${item.name}: đã hết suất`,
  );
  return [
    "Rất tiếc, đơn chưa được gửi vì không đủ số suất:",
    ...rows,
    "",
    'Bấm "🛒 Đặt hàng" để chọn lại số lượng.',
    ...kitchenLines(short),
  ].join("\n");
}

// Dishes whose order deadline (published with its UTC offset) has passed, e.g.
// a Mini App opened before the deadline and sent after it.
export function closedLines(lines, now = Date.now()) {
  return lines.filter((l) => l.item.deadline && now >= Date.parse(l.item.deadline));
}

export function closedText(closed) {
  const rows = closed.map(({ item }) => {
    const [, month, day] = item.deadline.slice(0, 10).split("-");
    return `• ${item.name}: đã hết hạn đặt lúc ${item.deadline.slice(11, 16)} ngày ${day}/${month}`;
  });
  return ["Rất tiếc, đơn chưa được gửi vì đã quá hạn đặt:", ...rows, "", 'Bấm "🛒 Đặt hàng" để chọn lại.'].join("\n");
}
