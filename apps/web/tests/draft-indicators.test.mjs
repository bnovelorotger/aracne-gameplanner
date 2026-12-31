import { test } from "node:test";
import assert from "node:assert/strict";
import { indicators } from "../lib/draft-indicators.ts";
function table(metric, games, n, group = null) {
  return { metric, group, comparable: { games }, rows: [{ champion_id: "a", positive: { games: n } }] };
}
const us = { tables: [table("pick", 9, 2), table("ban_faced", 7, 1)] };
const them = {
  tables: [
    table("pick", 11, 4),
    table("ban_faced", 8, 5),
    table("role_pool", 6, 2, "TOP"),
    table("role_pool", 7, 2, "MID"),
  ],
};
const read = (kind, actor) => indicators({ kind, actor }, "them", { us, them });
test("ban statistics follow the target using independent denominators", () => {
  const active = read("Ban", "us");
  assert.deepEqual(
    active.stats.map((s) => s.value("a")),
    ["4/11", "5/8"],
  );
  assert.deepEqual(
    [...active.byRole.get("a")],
    [
      ["TOP", 2],
      ["MID", 2],
    ],
  );
  assert.deepEqual(
    read("Ban", "them").stats.map((s) => s.value("a")),
    ["2/9", "1/7"],
  );
});
test("picks follow board order and unavailable samples remain unknown", () => {
  assert.deepEqual(
    read("Pick", "us").stats.map((s) => s.value("a")),
    ["4/11", "2/9"],
  );
  const empty = indicators(null, "us", { them, us: undefined });
  assert.deepEqual(
    empty.stats.map((s) => s.value("other")),
    ["—", "0/11"],
  );
  assert.equal(indicators(null, "us", { us: { tables: [table("pick", 0, 0)] } }).stats[0].value("a"), "—");
});
