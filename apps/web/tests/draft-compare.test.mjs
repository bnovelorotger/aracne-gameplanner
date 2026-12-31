import test from "node:test";
import assert from "node:assert/strict";
import { timing, entries, contested, pressure, banRate, sharedPriority } from "../lib/draft-compare.ts";
test("ban columns sort raw rates across the list and keep missing values last", () => {
  const picks = new Map([
    ["a", { id: "a", rate: 0.1112, win: null }],
    ["b", { id: "b", rate: 0.1111, win: 0 }],
    ["c", { id: "c", rate: 0.2, win: 0.6 }],
  ]);
  const bans = new Map([["a", { rate: 0.7 }], ["b", { rate: 0.2 }], ["c", { rate: 0.4 }]]);
  const order = (key, direction = "ascending") =>
    pressure(picks, bans, key && { key, direction }).map(({ pick }) => pick.id).join("");
  assert.equal(order(), "cab");
  assert.equal(order("pick"), "bac");
  assert.equal(order("win"), "bca");
  assert.equal(order("win", "descending"), "cba");
  assert.equal(order("ban"), "bca");
  assert.equal(order("ban", "descending"), "acb");
});

test("team timing excludes unverified picks and preserves zero", () => {
  assert.equal(timing([0, 0, 0, 0, 0]), null);
  assert.equal(timing(null), null);
  assert.deepEqual(timing([1, 1, 2, 1, 0]), { total: 5, first: 0.2, middle: 0.6, late: 0.2, early: 0.8 });
});
test("shared and ban priority consider both independent frequencies", () => {
  const build = (x, y) =>
    new Map([
      ["x", { id: "x", rate: x }],
      ["y", { id: "y", rate: y }],
    ]);
  const a = build(0.35, 0.05),
    b = build(0.32, 0.45);
  assert.equal(contested(a, b)[0].a.id, "x");
  assert.equal(pressure(a, b)[0].pick.id, "x");
  assert.equal(sharedPriority(0, 0), 0);
  assert.equal(banRate(b, { comparable: { games: 0 } }, "z"), null);
  assert.equal(banRate(b, { comparable: { games: 4 } }, "z"), 0);
});
test("manual champions remain unscored and can cover multiple lanes", () => {
  const list = [{ name: "Example", id: "x" }];
  const a = entries(undefined, undefined, { MID: list, TOP: list });
  assert.equal(a.get("x").rate, null);
  assert.deepEqual(a.get("x").roles, ["MID", "TOP"]);
});
