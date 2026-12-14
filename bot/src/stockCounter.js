// Strongly consistent portion counter (Durable Object, SQLite-backed, free plan: 100k requests/day).
// Workers KV is only eventually consistent and a read-change-write of one key loses updates, so two
// people ordering the last portions at the same moment could both succeed. Here every request is
// handled one at a time: the check and the record happen in one synchronous step (no await between
// them), so "ai nhanh tay hơn" is decided exactly once.
//
// Rows (ts, code, qty) = portions taken by accepted orders; only rows newer than the catalog's
// "stock_after" count (the app owns the count up to that moment), same rule as stock.js's KV version.
const KEEP_MS = 14 * 24 * 60 * 60 * 1000;

// `sql` = { exec(query, ...params) -> { toArray() } } (Durable Object storage.sql, or a test adapter).
export function createCounter(sql) {
  sql.exec("CREATE TABLE IF NOT EXISTS taken (ts INTEGER NOT NULL, code TEXT NOT NULL, qty INTEGER NOT NULL)");
  sql.exec("CREATE INDEX IF NOT EXISTS taken_code ON taken (code, ts)");
  sql.exec("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)");

  const seeded = () => sql.exec("SELECT v FROM meta WHERE k = 'seeded'").toArray().length > 0;
  const takenOf = (code, after) =>
    Number(sql.exec("SELECT COALESCE(SUM(qty), 0) AS n FROM taken WHERE code = ? AND ts > ?", code, after).toArray()[0].n);
  const leftOf = (l) => Math.max(0, l.remaining - takenOf(l.code, l.stock_after));

  return {
    handle(op) {
      if (op.type === "seed") {
        // One-time import of what the old KV counter had, so a sale in progress keeps its count.
        if (!seeded()) {
          for (const e of op.rows || []) sql.exec("INSERT INTO taken (ts, code, qty) VALUES (?, ?, ?)", e.ts, e.code, e.qty);
          sql.exec("INSERT INTO meta (k, v) VALUES ('seeded', '1')");
        }
        return { ok: true };
      }
      if (!seeded()) return { needSeed: true };
      if (op.type === "left") {
        const left = {};
        for (const l of op.items) left[l.code] = leftOf(l);
        return { left };
      }
      if (op.type === "reserve") {
        const ts = op.ts;
        const wanted = new Map();
        for (const l of op.lines) {
          const w = wanted.get(l.code) || { ...l, qty: 0 };
          w.qty += l.qty;
          wanted.set(l.code, w);
        }
        const short = [];
        for (const w of wanted.values()) {
          const left = leftOf(w);
          if (w.qty > left) short.push({ code: w.code, left });
        }
        if (short.length > 0) return { short };
        sql.exec("DELETE FROM taken WHERE ts < ?", ts - KEEP_MS);
        for (const w of wanted.values()) sql.exec("INSERT INTO taken (ts, code, qty) VALUES (?, ?, ?)", ts, w.code, w.qty);
        return { short: [] };
      }
      throw new Error("unknown op");
    },
  };
}

export class StockCounter {
  constructor(ctx) {
    this.counter = createCounter(ctx.storage.sql);
  }

  async fetch(request) {
    const op = await request.json();
    return new Response(JSON.stringify(this.counter.handle(op)), { headers: { "content-type": "application/json" } });
  }
}
