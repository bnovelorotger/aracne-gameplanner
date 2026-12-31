import test from "node:test";
import assert from "node:assert/strict";
import { review, canFill, consequence, evidenceFor, alternatives } from "../lib/draft-recommendations.ts";
import { start, commit, blocked, seek, nextTurn } from "../lib/draft-simulation.ts";

function row(champion_id, games, series, roles = ["TOP"]) {
  return { champion_id, positive: { games, series }, partial: { games: 0, series: 0 }, roles };
}
function sample(rows) {
  return {
    patch: "x",
    candidate: { games: 100, series: 35 },
    tables: [{ metric: "pick", group: null, comparable: { games: 80, series: 30 }, rows }],
  };
}
function pool(...roles) {
  return { ids: new Set(roles.flat()), byRole: new Map(roles.map((r, i) => [i, new Set(r)])) };
}
function fixture() {
  return {
    actor: "us",
    kind: "Pick",
    used: new Set(),
    played: [],
    knownEdition: true,
    names: new Map(Array.from("abcdefg", (id) => [id, { id, name: id.toUpperCase() }])),
    own: sample([
      row("c", 5, 3),
      row("d", 5, 2),
      row("b", 5, 3),
      row("a", 2, 2),
      row("e", 8, 1),
      row("f", 4, 4, []),
    ]),
    rival: sample([row("b", 1, 1), row("a", 3, 2), row("g", 6, 4)]),
    pools: { us: pool(["a", "b", "c", "d", "e"], ["f"]), them: pool(["a", "b"], ["g"]) },
  };
}
const ordering = (s) => review(s).options.map((o) => o.id + "." + o.group);
test("pick groups preserve game and series ties, ban turns target the other team independently", () => {
  const s = fixture();
  assert.deepEqual(ordering(s), ["a.shared", "b.repeat", "c.repeat", "d.repeat", "e.example", "f.example"]);
  assert.deepEqual(ordering({ ...s, kind: "Ban" }), ["g.repeat", "a.repeat", "b.example"]);
  assert.deepEqual(ordering({ ...s, actor: "them" }), ["a.shared", "g.repeat", "b.example"]);
  assert.equal(review({ ...s, kind: "Ban", actor: "them" }).focus, "us");
  s.rival.tables[0].comparable.games = 79;
  assert.equal(review(s).options.find((o) => o.id === "a").group, "repeat");
  assert.ok(review({ ...s, kind: "Ban" }).options.every((o) => o.group === "example"));
});
test("unknown strata, missing roles, one series and partial lists cannot drive priorities", () => {
  const s = fixture();
  for (const x of [{ knownEdition: false }, { own: { ...s.own, patch: null } }]) {
    assert.deepEqual(
      ordering({ ...s, ...x }),
      Array.from("abcdef", (id) => id + ".example"),
    );
  }
  const partial = row("g", 0, 0);
  partial.partial = { games: 1, series: 1 };
  s.own.tables[0].rows.push(partial);
  s.pools.us.ids.add("g");
  assert.ok(!review(s).options.some((o) => o.id === "g"));
  assert.equal(evidenceFor(s.own, "g").length, 1);
  s.own.tables[0].comparable.games = 0;
  assert.ok(review(s).options.every((o) => o.group === "example"));
});
test("manual and missing pools have no historical claims and do not upgrade shared picks", () => {
  const s = fixture();
  s.own = undefined;
  assert.ok(review(s).options.every((o) => o.group === "manual" && !o.primary));
  assert.equal(review({ ...s, actor: "them" }).options.find((o) => o.id === "a").group, "repeat");
  s.pools.us = pool();
  assert.deepEqual(ordering(s), []);
  assert.ok(review({ ...s, kind: "Ban" }).options.every((o) => !o.overlap));
});
test("evidence retains ban direction, role and player while ignoring unrelated tables", () => {
  const s = fixture();
  for (const [metric, group] of [
    ["ban_made", null],
    ["ban_faced", null],
    ["role_pool", "TOP"],
    ["player_use", "P"],
    ["pick", "Blue"],
    ["response", "after"],
  ]) {
    s.rival.tables.push({ metric, group, rows: [row("a", 3, 1)] });
  }
  assert.deepEqual(
    evidenceFor(s.rival, "a").map((p) => p.table.metric),
    ["pick", "ban_made", "ban_faced", "role_pool", "player_use", "pick"],
  );
  assert.deepEqual(ordering({ ...s, kind: "Ban" }), ["g.repeat", "a.repeat", "b.example"]);
});
test("only catalog members outside the current prefix and exclusions can reappear on rewind", () => {
  const s = fixture();
  s.names.delete("c");
  const base = { ...start({ side: "Blue", position: "First", format: "BO1" }), excluded: ["g"] };
  const draft = commit(base, { ...nextTurn(base), id: "a" }, new Set(s.names.keys()));
  assert.equal(draft.cursor, 1);
  assert.deepEqual(ordering({ ...s, used: blocked(draft) }), [
    "b.repeat",
    "d.repeat",
    "e.example",
    "f.example",
  ]);
  const state = { ...s, kind: "Ban", used: blocked(seek(draft, 0)) };
  assert.deepEqual(ordering(state), ["a.repeat", "b.example"]);
  const { options } = review(state);
  assert.deepEqual(
    alternatives(options[0], options).items.map((o) => o.id),
    ["b"],
  );
  const rest = review({ ...s, kind: "Ban" }).options;
  assert.equal(alternatives(rest[0], rest).sameRole, false);
});
test("one flex cannot fill two seats and all locked picks must fit", () => {
  const p = pool(["a", "b"], ["a"], ["c"], ["d"], ["e", "f"]);
  const s = fixture();
  s.pools = { us: p, them: p };
  assert.ok(canFill(p, p.ids, new Set(["a", "b"])));
  assert.ok(!canFill(p, p.ids, new Set(["e", "f"])));
  assert.ok(!canFill(p, p.ids, new Set(["g"])));
  const own = consequence(s, "us", "b"),
    peer = consequence(s, "them", "b");
  assert.ok(own.wasPossible && own.possible && own.secured);
  assert.equal(own.after.size, 5);
  assert.equal(peer.possible, false);
  assert.equal(consequence({ ...s, kind: "Ban" }, "us", "b").possible, false);
  assert.equal(p.ids.size, 6);
  const played = [{ actor: "us", kind: "Pick", id: "e" }];
  assert.equal(consequence({ ...s, played, used: new Set(["e"]) }, "us", "f").possible, false);
});

test("adaptive priorities react to a locked pair, exclusions and opponent habits", () => {
  const s = fixture();
  s.own.reference_patch = "x";
  s.knownEdition = false;
  for (const r of s.own.tables[0].rows) r.weighted_rate = r.champion_id === "d" ? 0.6 : 0.1;
  s.own.tables.push({
    metric: "duo",
    rows: [{ members: ["b", "c"], positive: { series: 3 }, weighted_rate: 0.8 }],
  });
  assert.equal(review(s).options[0].id, "d");
  s.played = [{ actor: "us", kind: "Pick", id: "b" }];
  s.used.add("b");
  assert.equal(review(s).options[0].id, "c");
  s.actor = "them";
  s.used.add("a");
  assert.deepEqual(
    review(s).likely.map((r) => r.champion_id),
    ["g"],
  );
});

test("ban factors respect actor, player, alternative availability and missing evidence", () => {
  const s = fixture();
  s.kind = "Ban";
  const g = s.rival.tables[0].rows[2];
  Object.assign(g, { weighted_rate: 0.1, slots: [2, 1, 1, 0, 2], record: { lower: 0.4 } });
  const base = review(s).options.find((o) => o.id === "g");
  assert.equal(base.banFactors.history, undefined);
  assert.equal(base.banFactors.dependence, undefined);
  assert.equal(base.banFactors.exposure, (4 / 11) * 0.4);
  const table = (metric, rows) => ({ metric, group: null, comparable: { games: 100, series: 40 }, rows });
  s.own.tables.push(table("ban_made", [row("g", 20, 10)]));
  s.rival.tables.push(table("ban_faced", [row("g", 10, 8)]), table("role_player", [g, row("a", 12, 5)]));
  const candidate = () => review(s).options.find((o) => o.id === "g");
  assert.equal(candidate().banFactors.history, 0.16);
  assert.equal(candidate().banFactors.dependence, 6 / 105);
  assert.ok(candidate().priority > base.priority);
  const scarcity = candidate().banFactors.scarcity;
  s.used.add("a");
  assert.ok(candidate().banFactors.scarcity > scarcity);
  assert.equal(review({ ...s, kind: "Pick" }).options[0].banFactors, undefined);
});

test("live priorities distinguish tactical turns from opponent habits and skip unavailable champions", () => {
  const s = fixture();
  s.rival.tables.push({
    metric: "ban_made",
    group: null,
    rows: [
      { ...row("c", 7, 3), weighted_rate: 0.1 },
      { ...row("d", 6, 4), weighted_rate: 0.09, slots: [6, 0, 0, 0, 0] },
    ],
  });
  const ids = (actor, kind) => review({ ...s, actor, kind }).priorities.map((o) => o.id);
  assert.deepEqual(ids("us", "Pick"), ["a", "b", "c", "d"]);
  assert.deepEqual(ids("us", "Ban").sort(), ["a", "g"]);
  assert.deepEqual(ids("them", "Ban"), ["d", "c"]);
  assert.deepEqual(ids("them", "Pick").sort(), ["a", "g"]);
  s.used.add("d");
  assert.deepEqual(ids("them", "Ban"), ["c"]);
  s.used.add("c");
  assert.equal(review({ ...s, actor: "them", kind: "Ban" }).trends.length, 0);
});
