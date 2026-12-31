import test from "node:test";
import assert from "node:assert/strict";
import { schedule } from "../lib/draft-simulation.ts";
import { leaderInputs } from "../lib/standard-leader.ts";

test("ban-only inputs separate received and made bans, late slots and open lanes",()=>{
  const turns=schedule("us");
  const history=turns.slice(0,11).map((t,i)=>({...t,id:String(i)}));
  const table=(metric,slots,group=null)=>({metric,group,rows:[{champion_id:"x",positive:{games:4,series:3},slots}]});
  const own={candidate:{games:15},tables:[table("ban_faced",[1,0,0,1,2]),table("role_pool",null,"MID")]};
  const rival={candidate:{games:15},tables:[table("ban_made",[1,0,1,0,2])]};
  const [x,y]=leaderInputs(["x","y"],turns,history,own,rival,new Set(),new Set(["MID"]));
  assert.equal(x.length,26);
  assert.equal(x[2],.15);
  assert.equal(x[8],.2);
  assert.equal(x[13],.1);
  assert.equal(x[25],0);
  assert.ok(y.every(v=>v===0));
});
