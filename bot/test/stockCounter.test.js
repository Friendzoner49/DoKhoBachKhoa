// The portion counter: check and record are one atomic step (Durable Object), so concurrent
// orders for the last portions cannot both succeed.
import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { createCounter } from "../src/stockCounter.js";
import { liveRemaining, reserveLines } from "../src/stock.js";

function makeEnv(legacyRows = []) {
  const db = new DatabaseSync(":memory:");
  const counter = createCounter({ exec: (q, ...p) => {
      const rows = db.prepare(q).all(...p); // runs now, like Durable Object storage.sql
      return { toArray: () => rows };
    } });
  const kv = new Map(legacyRows.length ? [["stock:recent", JSON.stringify(legacyRows)]] : []);
  return {
    ORDER_KV: { get: async (k) => (kv.has(k) ? kv.get(k) : null), put: async (k, v) => kv.set(k, v) },
    STOCK_COUNTER: {
      idFromName: (n) => n,
      get: () => ({
        // a real Durable Object answers one request at a time; the stub does the same
        fetch: async (_url, init) => new Response(JSON.stringify(counter.handle(JSON.parse(init.body)))),
      }),
    },
  };
}
const line = (qty, over = {}) => ({ code: "XOI1", qty, item: { code: "XOI1", name: "Xôi", remaining: 3, stock_after: 1000, ...over } });

test("two simultaneous orders for the last portions: exactly one wins", async () => {
  const env = makeEnv();
  const results = await Promise.all([reserveLines(env, [line(2)], 5000), reserveLines(env, [line(2)], 5001)]);
  assert.deepEqual(results.map((r) => r.length).sort(), [0, 1]);
  assert.equal(results.find((r) => r.length).at(0).left, 1);
  assert.deepEqual(await liveRemaining(env, [line(1).item]), { XOI1: 1 });
});

test("one order is checked as a whole: nothing is taken when any line is short", async () => {
  const env = makeEnv();
  const bun = { code: "BUN", qty: 1, item: { code: "BUN", name: "Bún", remaining: 0, stock_after: 1000 } };
  const short = await reserveLines(env, [line(2), bun], 5000);
  assert.deepEqual(short.map((s) => s.code), ["BUN"]);
  assert.deepEqual(await liveRemaining(env, [line(1).item]), { XOI1: 3 });
});

test("portions taken before the catalog's stock_after are not counted twice", async () => {
  const env = makeEnv();
  await reserveLines(env, [line(3)], 500); // older than stock_after = 1000: the app already counted it
  assert.deepEqual(await liveRemaining(env, [line(1).item]), { XOI1: 3 });
});

test("a sale in progress keeps its count when the counter is first used", async () => {
  const env = makeEnv([{ ts: 4000, code: "XOI1", qty: 2 }]);
  assert.deepEqual(await liveRemaining(env, [line(1).item]), { XOI1: 1 });
  assert.equal((await reserveLines(env, [line(2)], 5000)).length, 1);
});

test("without the binding the old KV counter still works", async () => {
  const env = makeEnv();
  delete env.STOCK_COUNTER;
  assert.equal((await reserveLines(env, [line(2)], 5000)).length, 0);
  assert.equal((await reserveLines(env, [line(2)], 5001)).length, 1);
});
