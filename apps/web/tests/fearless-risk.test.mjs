import test from "node:test";
import assert from "node:assert/strict";
import { schedule } from "../lib/draft-simulation.ts";
import { riskInput, validRiskOrder } from "../lib/fearless-risk.ts";

const turns=schedule("us");
const roles=new Set(["TOP"]);
const row={champion_id:"x",positive:{series:3,games:4},weighted_rate:.25,roles:["TOP"]};
const scope={candidate:{games:17},tables:["role_pool","pick","ban_made","ban_faced"].map(metric=>({
  metric,group:metric==="role_pool"?"TOP":null,rows:[row]
}))};
const past=[{moves:[{actor:"them",kind:"Ban",id:"x"}]}];
const build=(at,games=[])=>riskInput(["x"],turns,at,scope,scope,roles,roles,new Set(),games);

test("F4 masks and slot inputs follow the next pick boundary",()=>{
  assert.equal(build(0),null);
  assert.equal(build(19),null);
  assert.equal(build(7),null);
  assert.deepEqual(build(6).rows[0].slice(0,4),[.5,0,0,0]);
  assert.equal(build(6).ban,false);
  assert.equal(build(11).pick,false);
  const mixed=build(10,past);
  assert.ok(mixed.pick && mixed.ban);
  assert.deepEqual(mixed.rows[0],[.5,0,.5,0,1,2,2,0,2,1,.4,2,0,2,.5,0,0]);
  assert.equal(build(10,[{moves:[]}]).rows[0].at(-1),.25);
});

test("standard S2 accepts two replacement choices and preserves the leader and remaining order",()=>{
  assert.equal(validRiskOrder([0,4,3,1,2],5,true),true);
  assert.equal(validRiskOrder([0,1],2,true),true);
  assert.equal(validRiskOrder([1,0,2],3,true),false);
  assert.equal(validRiskOrder([1,0,2],3,false),true);
  assert.equal(validRiskOrder([0,4,3,2,1],5,true),false);
  assert.equal(validRiskOrder([0,1,1],3,true),false);
  assert.equal(validRiskOrder([0,1,4],3,true),false);
  assert.equal(validRiskOrder([0,1],3,true),false);
});

test("S3 allows a new leader but requires a stable tail and unique choices",()=>{
  assert.equal(validRiskOrder([3,4,0,1,2],5,true,true),true);
  assert.equal(validRiskOrder([3,4,0,2,1],5,true,true),false);
  assert.equal(validRiskOrder([1,1],2,true,true),false);
});
