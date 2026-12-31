import { test } from "node:test";
import assert from "node:assert/strict";
import {
  blocked,
  changeOrder,
  commit,
  decode,
  diverge,
  encode,
  nextTurn,
  opposite,
  prefix,
  schedule,
  seek,
  start,
} from "../lib/draft-simulation.ts";

const catalog = new Set(Array.from({ length: 24 }, (_, i) => String(i)));
const initial = start({ side: "Red", position: "First", format: "BO3" });
const play = (draft, id) => commit(draft, { ...nextTurn(draft), id: String(id) }, catalog);
const full = [...catalog].slice(0, 20).reduce(play, initial);

test("T1 alternates in four blocks, independent of side, with five slots per kind and actor", () => {
  for (const first of /** @type {const} */ (["us", "them"])) {
    const turns = schedule(first);
    assert.equal(
      turns.map((t) => (t.actor === first ? "A" : "B")).join(""),
      "ABABAB" + "ABBAAB" + "BABA" + "BAAB",
    );
    assert.equal(turns.map((t) => t.kind[0]).join(""), "BBBBBBPPPPPPBBBBPPPP");
    for (const actor of ["us", "them"])
      for (const kind of ["Ban", "Pick"])
        assert.deepEqual(
          turns.filter((t) => t.kind === kind && t.actor === actor).map((t) => t.slot),
          [1, 2, 3, 4, 5],
        );
  }
  assert.equal(full.cursor, 20);
  assert.equal(play(full, 21), full);
  assert.equal(nextTurn({ ...initial, side: opposite(initial.side) }).actor, "us");
  assert.equal(opposite("Undecided"), "Undecided");
});

test("rejects illegal transitions without changing the board", () => {
  const move = { ...nextTurn(initial), id: "1" };
  for (const bad of [{ actor: "them" }, { kind: "Pick" }, { phase: 4 }, { slot: 2 }, { id: "unknown" }]) {
    assert.equal(commit(initial, { ...move, ...bad }, catalog), initial);
  }
  const blue = start({ side: "Blue", position: "Undecided", format: "BO5" });
  assert.equal(nextTurn(blue).actor, "us");
  const undecided = start({ side: "Undecided", position: "Undecided", format: "BO5" });
  assert.equal(commit(undecided, move, catalog), undecided);
  const excluded = { ...initial, excluded: ["1"] };
  assert.equal(commit(excluded, move, catalog), excluded);
  for (const n of [1, 6, 8, 13, 16, 19]) {
    const partial = seek(full, n);
    assert.equal(play(partial, n - 1), partial);
    assert.equal(play(partial, 0), partial);
  }
  for (const bad of [-1, 1.5, 21]) assert.equal(seek(full, bad), full);
});

test("rewind and rebranch retain the sibling, exclude the suffix and compare at equal turns", () => {
  const base = seek(full, 7);
  assert(!blocked(base).has("7"));
  assert.deepEqual(prefix(seek(base, 20)), full.moves);
  const branch = play(base, 23);
  assert.equal(branch.cursor, 8);
  assert.equal(branch.moves.length, 8);
  assert.equal(full.moves[7].id, "7");
  assert.equal(diverge(full, branch), 8);
  assert.equal(diverge(full, branch, 7), null);
  assert.equal(diverge(full, base), 8);
  assert.equal(changeOrder(full, "them", catalog).cursor, 0);
  assert.equal(changeOrder(full, "us", catalog), full);
  assert.equal(diverge(branch, play(base, 22)), 8);
});

test("versioned snapshots rebind only valid choices, tolerate missing parents and preserve redo", () => {
  const a = {
    ...seek(full, 4),
    name: "A",
    fork: 0,
    parent: null,
    excluded: ["22"],
    team: "ignored",
    stamp: "ignored",
  };
  const data = encode([a, { ...a, name: "B", parent: "A", fork: 4 }]);
  assert(!data.includes("ignored"));
  assert.equal(decode(data, catalog)[1].parent, "A");
  const parsed = JSON.parse(data);
  parsed.variants.shift();
  const [orphan] = decode(JSON.stringify(parsed), catalog);
  assert.equal(orphan.parent, null);
  assert.equal(orphan.cursor, 4);
  assert.deepEqual(orphan.moves, full.moves);
  const legacy = JSON.parse(data);
  legacy.variants[0].first = null;
  assert.equal(decode(JSON.stringify(legacy), catalog)[0].first, "them");
  for (const bad of [
    { choices: ["0", "0"] },
    { first: "invalid" },
    { first: null, side: "Undecided" },
    { cursor: 21 },
    { cursor: 1.5 },
    { name: "" },
    { excluded: ["1"] },
    { side: "green" },
    { choices: ["missing"] },
  ]) {
    const corrupted = JSON.parse(data);
    Object.assign(corrupted.variants[0], bad);
    assert.throws(() => decode(JSON.stringify(corrupted), catalog));
  }
  for (const bad of [
    "{",
    "null",
    encode([a, a]),
    data.replace("T1.v1", "T2.v1"),
    data.replace("synthetic-companion-v1", "obsolete"),
  ]) {
    assert.throws(() => decode(bad, catalog));
  }
});
