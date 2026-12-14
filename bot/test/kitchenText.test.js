import { test } from "node:test";
import assert from "node:assert/strict";
import { shortText } from "../src/stock.js";

const toli = { name: "Cơm Nhà Toli", url: "https://www.facebook.com/comnhatoli" };

test("a sold-out dish points to its own kitchen, once per kitchen", () => {
  const text = shortText([
    { item: { name: "Xôi", kitchen: toli }, left: 0 },
    { item: { name: "Chè", kitchen: toli }, left: 0 },
    { item: { name: "Bánh", kitchen: { name: "Bếp Lan" } }, left: 0 },
  ]);
  assert.equal(text.split("facebook.com/comnhatoli").length - 1, 1);
  assert.match(text, /Bếp Lan/);
});

test("no kitchen line when the dish still has seats or has no kitchen", () => {
  assert.doesNotMatch(shortText([{ item: { name: "Xôi", kitchen: toli }, left: 3 }]), /facebook/);
  assert.doesNotMatch(shortText([{ item: { name: "Xôi" }, left: 0 }]), /liên hệ bếp/);
});
