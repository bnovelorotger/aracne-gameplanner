import test from "node:test";
import assert from "node:assert/strict";
import { locks, roleProjection, versus } from "../lib/draft-intelligence.ts";

test("flex assignments respect other picks and remove blocked champions from depth", () => {
  const pool = { byRole: new Map([
    ["TOP", new Set(["a", "b"])], ["MID", new Set(["a", "c"])], ["SUPPORT", new Set()],
  ]) };
  const names = new Map(["a","b","c"].map(id => [id, { id }]));
  const first = roleProjection(pool, ["a"], new Set(["a", "c"]), names);
  assert.deepEqual(first.rows.map(r => r.status), ["Flex","Flex","Unknown"]);
  assert.deepEqual(first.rows[1].available, []);
  assert.deepEqual(first.flex[0].possible, ["TOP", "MID"]);
  const second = roleProjection(pool, ["a", "b"], new Set(["a","b"]), names);
  assert.deepEqual(second.flex, []);
  assert.deepEqual(second.rows.map(r => r.status), ["Filled","Filled","Unknown"]);
  assert.ok(roleProjection(pool, ["unknown"], new Set(), names).rows.every(r => r.status === "Unknown"));
  assert.deepEqual(locks([{kind:"Ban",actor:"us",id:"a"},{kind:"Pick",actor:"them",id:"b"},
    {kind:"Pick",actor:"us",id:"c"}], "us"), ["c"]);
});

test("opposing results require aligned sides, outcomes and actual picks", () => {
  const pick = (champion, side) => ({ kind: "pick", champion, side });
  const a = pick("A","blue"), b = pick("B","red");
  const scope = {
    drafts: [[a,b], [a,b], [a,b], [a,b], [a,{...b,kind:"ban"}], [a,pick("B","blue")],
      [pick("A","red"),pick("B","blue")], [a,b]],
    draft_results: [
      {side:"blue",won:true},{side:"red",won:true},{side:null,won:false},{side:"blue",won:null},
      {side:"blue",won:true},{side:"blue",won:true},{side:"red",won:false},
    ]
  };
  assert.deepEqual(versus(scope,"A","B"), {games:2,wins:1});
  assert.equal(versus(scope,"A","C"),null);
  assert.equal(versus(undefined,"A","B"),null);
});
