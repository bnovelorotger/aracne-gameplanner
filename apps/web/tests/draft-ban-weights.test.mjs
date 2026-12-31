import test from "node:test";
import assert from "node:assert/strict";
import { review, BAN_WEIGHTS, LEGACY_BAN_WEIGHTS, PICK_WEIGHTS } from "../lib/draft-recommendations.ts";
import { rank, observedPool } from "../../../scripts/draft_ban_ranker.mjs";

const table = (metric, rows, group = null) => ({ metric, group, comparable: { games: 40, series: 15 }, rows });
function row(champion_id, games, series, extra = {}) {
  return { champion_id, positive: { games, series }, partial: { games: 0, series: 0 }, roles: ["TOP"], ...extra };
}
function windowOf(id, rows, extra = []) {
  return { team: { id, name: id }, patch: "x", reference_patch: "x", candidate: { games: 50, series: 20 }, tables: [table("pick", rows), ...extra] };
}
function fixture() {
  const rival = windowOf(
    "R",
    [
      row("a", 12, 6, { weighted_rate: 0.3, slots: [3, 2, 1, 4, 2], record: { lower: 0.45 } }),
      row("b", 9, 5, { weighted_rate: 0.25, slots: [1, 1, 1, 3, 3], record: { lower: 0.3 } }),
      row("c", 6, 4, { weighted_rate: 0.2, slots: [0, 1, 2, 2, 1], record: { lower: 0.2 } }),
    ],
    [table("ban_faced", [row("c", 10, 6)]), table("role_player", [row("a", 10, 5), row("b", 3, 2)], "TOP")],
  );
  const own = windowOf("U", [row("d", 8, 4, { weighted_rate: 0.3 })], [table("ban_made", [row("b", 14, 7)])]);
  const pool = (ids) => ({ ids: new Set(ids), byRole: new Map([["TOP", new Set(ids)]]) });
  return {
    actor: "us",
    kind: "Ban",
    used: new Set(),
    played: [],
    knownEdition: false,
    names: new Map(Array.from("abcde", (id) => [id, { id, name: id.toUpperCase() }])),
    own,
    rival,
    pools: { us: pool(["d"]), them: pool(["a", "b", "c"]) },
  };
}
const ids = (s) => review(s).options.map((o) => o.id);
const dot = (terms, w) =>
  terms.rate * w.rate + terms.pairs * w.pairs + terms.advantage * w.advantage + terms.performance * w.performance +
  (terms.shared ? w.shared : 0);

test("default weights reproduce the explicit v2 ban and pick presets", () => {
  const s = fixture();
  const implicit = review(s).options.map((o) => [o.id, o.priority]);
  assert.deepEqual(review({ ...s, weights: BAN_WEIGHTS }).options.map((o) => [o.id, o.priority]), implicit);
  const pick = { ...s, kind: "Pick", actor: "them" };
  assert.deepEqual(
    review({ ...pick, weights: PICK_WEIGHTS }).options.map((o) => [o.id, o.priority]),
    review(pick).options.map((o) => [o.id, o.priority]),
  );
  assert.ok(Object.isFrozen(BAN_WEIGHTS) && Object.isFrozen(LEGACY_BAN_WEIGHTS) && Object.isFrozen(PICK_WEIGHTS));
});

test("priorities decompose into traceable terms and the four ban factors", () => {
  const s = fixture();
  for (const o of review(s).options.filter((x) => x.priority != null)) {
    const f = o.banFactors ?? {};
    const factors =
      BAN_WEIGHTS.history * (f.history ?? 0) +
      BAN_WEIGHTS.dependence * (f.dependence ?? 0) +
      BAN_WEIGHTS.scarcity * (f.scarcity ?? 0) +
      BAN_WEIGHTS.exposure * (f.exposure ?? 0);
    assert.ok(Math.abs(o.priority - (dot(o.terms, BAN_WEIGHTS) + factors)) < 1e-12);
  }
  const legacy = review({ ...s, weights: LEGACY_BAN_WEIGHTS }).options;
  for (const o of legacy.filter((x) => x.priority != null)) assert.ok(Math.abs(o.priority - dot(o.terms, LEGACY_BAN_WEIGHTS)) < 1e-12);
  assert.ok(legacy.find((o) => o.id === "a").banFactors.dependence > 0);
});

test("factor weights move ban order while missing evidence and used champions stay neutral", () => {
  const s = fixture();
  assert.equal(ids({ ...s, weights: LEGACY_BAN_WEIGHTS })[0], "a");
  // b: own bans 14/40 only. c: bans received 10/40 only. a: no ban evidence at all.
  const history = { ...LEGACY_BAN_WEIGHTS, history: 50 };
  const options = review({ ...s, weights: history }).options;
  assert.deepEqual(options.map((o) => o.id), ["b", "c", "a"]);
  assert.deepEqual(options.map((o) => o.banFactors.history), [0.35, 0.25, undefined]);
  s.used.add("b");
  assert.deepEqual(ids({ ...s, weights: history }), ["c", "a"]);
});

test("the study bridge ranks with the shared engine and target perspective", () => {
  const s = fixture();
  const pools = { us: observedPool(s.own), them: observedPool(s.rival) };
  assert.deepEqual([...pools.them.ids].sort(), ["a", "b", "c"]);
  const result = rank({ key: "k", names: ["a", "b", "c", "d", "e"], used: [], played: [], acting: s.own, target: s.rival });
  assert.deepEqual(result.rankings.heuristic, ids({ ...s, pools }));
  assert.deepEqual(result.rankings.legacy, ids({ ...s, pools, weights: LEGACY_BAN_WEIGHTS }));
  assert.ok(result.features.every((f) => f.terms === null || typeof f.terms.rate === "number"));
  assert.equal(result.target_picks.length, 3);
  const zero = Object.fromEntries(Object.keys(BAN_WEIGHTS).map((k) => [k, 0]));
  const tied = rank({ key: "k", names: ["a", "b", "c"], used: ["b"], played: [], acting: s.own, target: s.rival, variants: { zero } });
  assert.deepEqual(tied.rankings.zero, ["a", "c"]);
});
