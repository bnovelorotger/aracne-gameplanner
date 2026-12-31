import test from "node:test";
import assert from "node:assert/strict";
import {banBoard,cleanOptions,openingBanOrder,knownDraftEdition} from "../lib/ban-clean.ts";

const state = {
  actor:"us",kind:"Ban",played:[],used:new Set(["d"]),
  names:new Map(["a","b","c","d","e"].map(id=>[id,{id,name:id}])),
  pools:{us:{ids:new Set(["b"])}},
  own:{ban_history:{games:5,counts:{made:{a:{1:1,13:2},b:{2:1},d:{3:1}},pick:{a:{7:1}}}}},
  rival:{ban_history:{games:15,counts:{faced:{a:{1:2},c:{1:1}},pick:{a:{7:3,17:1}}}}}
};
const meta={games:35,counts:{ban:{e:{13:1},a:{1:4}},pick:{a:{8:2}}}};
const base=[{id:"a",group:"repeat",terms:{rate:1,pairs:0,advantage:0,performance:0,shared:0}}];

test("BO1 and second phase use the training column order and legal union",()=>{
  const board=banBoard(state,base,new Map([["b",3]]),meta);
  assert.deepEqual(board.options.map(o=>o.id),["a","b","c","e"]);
  assert.deepEqual(board.costs,[-1,3,-1,-1]);
  const {rows,phase}=JSON.parse(board.payload);
  assert.equal(phase,1);
  assert.deepEqual(rows[0].map(Math.fround),[1,0,0,0,0,0,0,0,0,1,1,
    .3,.1,.1,.1,.1,.1,.2,.15,.1,.1,.1,.1,.1,.05,.05].map(Math.fround));
  const later=JSON.parse(banBoard({...state,played:Array(12)},base,new Map(),meta).payload);
  assert.equal(later.phase,2);
  assert.deepEqual(later.rows[0].slice(11,14).map(Math.fround),[.3,.2,.2].map(Math.fround));
  assert.equal(banBoard({...state,actor:"them",pools:{them:{ids:new Set()}}},[],new Map(),null).options.length,0);
  assert.equal(banBoard({...state,own:undefined},base,new Map(),null),null);
});

test("never allow Critical, duplicates, partial or out-of-range server results",()=>{
  const board=banBoard(state,base,new Map([["b",3]]),meta);
  for (const bad of [[1,2,3],[0,2,2],[0,2],[0,2,4],null]) assert.equal(cleanOptions(board,bad),null);
  assert.deepEqual(cleanOptions(board,[2,0,3]).map(o=>o.id),["c","a","e"]);
  assert.deepEqual(cleanOptions({...board,costs:[3,3,3,3]},[]),[]);
});

test("preparation resolves both planned positions and the rival edition consistently",()=>{
  for(const [position,orders] of [["First",[1,2]],["Second",[2,1]],["Undecided",[1,1]]]){
    assert.deepEqual(["us","them"].map(a=>openingBanOrder(position,a)),orders);
  }
  assert.equal(knownDraftEdition({rival_scope:{competition:"X",season:"S"}}),true);
  assert.equal(knownDraftEdition({competition:"X",season:"Unknown"}),false);
  assert.equal(knownDraftEdition({competition:"X",season:"S",rival_scope:{season:"Unknown"}}),false);
  const input=banBoard(state,base,new Map(),meta,openingBanOrder("Second","us"));
  assert.equal(JSON.parse(input.payload).rows[0][13],0);
  assert.equal(JSON.parse(input.payload).rows[1][13],Math.fround(.1).toPrecision(9)*1);
});
