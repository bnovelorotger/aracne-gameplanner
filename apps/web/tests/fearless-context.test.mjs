import test from "node:test";
import assert from "node:assert/strict";
import { seriesInputs } from "../lib/fearless-context.ts";

test("series evidence respects team identity on side changes and excludes spent alternatives",()=>{
  const move=(actor,kind,id)=>({actor,kind,id});
  const games=[{moves:[
    ...["a","b","c"].map(id=>move("them","Ban",id)),move("us","Ban","x"),
    move("them","Pick","z"),move("them","Ban","x2")
  ]}];
  const scope={tables:[{metric:"role_pool",group:"MID",rows:["x","spent","weak"].map((id,i)=>
    ({champion_id:id,positive:{games:[4,8,2][i]}}))}]};
  const roles=new Set(["MID"]);
  const inputs=first=>seriesInputs(["x","x2"],"us",scope,scope,roles,new Set(),new Set(["spent"]),games,first);
  const [ours,theirs]=inputs("us");
  assert.equal(ours.length,20);
  assert.deepEqual(ours.slice(0,5),[0,.5,1,0,0]);
  assert.deepEqual(ours.slice(5,10),[4/9,1,1,.5,0]);
  assert.deepEqual(theirs.slice(10),[.5,0,1,1,0,0,0,0,0,0]);
  assert.equal(inputs("them")[1][14],.5);
});
