import test from "node:test";
import assert from "node:assert/strict";
import { blocked, changeOrder, commit, decode, encode, finishGame, nextTurn, reopenGame, schedule, score, seek, seriesLocks, start } from "../lib/draft-simulation.ts";
import { pressure, responses, urgency, pickRisk, strategicCosts } from "../lib/draft-awareness.ts";
import { canFill } from "../lib/draft-recommendations.ts";
import { roleProjection } from "../lib/draft-intelligence.ts";

const ids = new Set(Array.from({length:80}, (_,i)=>String(i)));
const names = new Map([...ids].map(id=>[id,{id,name:"C"+id}]));
const snapshot = d => ({...d, name:"Series",parent:null,fork:0});
function complete(d) {
  let game = changeOrder(d,"us",ids);
  for (const id of ids) {
    if (!nextTurn(game)) break;
    game = commit(game,{...nextTurn(game),id},ids);
  }
  assert.equal(game.cursor,20);
  return game;
}
const initial = start({side:"Red",position:"First",format:"BO5"});
test("Fearless locks both teams' picks through a five-game series and validates saved branches",()=>{
  assert.equal(initial.series.fearless,true);
  let d = {...initial,excluded:["79"]};
  assert.equal(finishGame(d,"us"),d);
  for (let i=0;i<5;i++){
    assert.equal(seriesLocks(d).size,i*10);
    if (i) {
      assert.equal(d.first,"them");
      assert.equal(d.excluded.length,0);
      assert.ok(!blocked(d).has("0"));
      const ordered=changeOrder(d,"them",ids);
      assert.equal(commit(ordered,{...nextTurn(ordered),id:"6"},ids),ordered);
    }
    d=finishGame(complete(d),i%2?"them":"us");
  }
  assert.equal(score(d.series,"us"),3);
  assert.equal(d.series.winner,"us");
  assert.equal(finishGame(d,"them"),d);
  assert.equal(seek(d,19).series.winner,undefined);
  const raw=encode([snapshot(d)]);
  const restored=decode(raw,ids)[0];
  assert.deepEqual(restored.series,d.series);
  const branch=reopenGame(restored,1);
  assert.equal(seriesLocks(branch).size,10);
  assert.equal(branch.series.winner,undefined);
  assert.equal(branch.cursor,20);
  const fake=JSON.parse(raw);
  fake.variants[0].series.games[1].choices[0]="6";
  assert.throws(()=>decode(JSON.stringify(fake),ids));
});
test("standard BO3 restores the whole roster, stops at two wins and accepts legacy single games",()=>{
  const start3=start({side:"Blue",position:"Second",format:"BO3"});
  assert.equal(start3.series.fearless,true);
  const standard={...start3,series:{...start3.series,fearless:false}};
  const one=finishGame(complete(standard),"them");
  assert.equal(blocked(one).size,0);
  assert.equal(finishGame(complete(one),"them").series.winner,"them");
  const single=start({side:"Blue",position:"First",format:"BO1"});
  assert.equal(decode(encode([snapshot(single)]),ids)[0].series,undefined);
});
const row=(id,games,rate)=>({champion_id:id,positive:{games,series:3},weighted_rate:rate,roles:["MID"]});
test("weighted pool, real alternative depth and assignment conflicts",()=>{
  const t={metric:"role_pool",group:"MID",comparable:{games:20,series:10},rows:[row("1",16,.7),row("2",4,.3)]};
  const p=pressure(t,new Set(["1"]),names,"2");
  assert.equal(p.share,.3);
  assert.equal(p.after,0);
  assert.equal(p.repeated,1);
  assert.equal(pressure(undefined,new Set(),names),null);
  const pool={byRole:new Map([["MID",new Set(["1","2"])],["TOP",new Set(["1"])]])};
  const scope={tables:[t,{...t,group:"TOP",rows:[row("1",4,.2)]}]};
  assert.equal(roleProjection(pool,["1"],new Set(),names,scope).flex[0].distribution[0].share,.8);
  assert.equal(roleProjection(pool,["1","2"],new Set(),names,scope).flex.length,0);
});
test("waiting for a consecutive pick has no exposure, rival picks and bans add urgency",()=>{
  const turns=schedule("us");
  const list=at=>urgency([{id:"1",roles:["MID"]}],turns,at,{tables:["pick","ban_made"].map(metric=>({
    metric,group:null,rows:[row("1",10,.25)]}))},new Set(["MID"]),new Map([["MID",2]]));
  assert.equal(list(9)[0].label,"Can wait");
  assert.equal(list(6)[0].label,"Secure now");
  assert.ok(list(10)[0].signals.includes("Ban"));
  assert.deepEqual(list(19),[]);
});
test("only adjacent matching blocks count, unavailable replies disappear, unknown outcomes excluded",()=>{
  const turns=schedule("us"),moves=turns.slice(0,7).map((t,i)=>({...t,id:String(i)}));
  const table={metric:"response",opposing_turns:[7],response_turns:[8,9],draft_indices:[0,1],rows:[row("7",2,.2)]};
  const draft=moves.map(m=>({champion:"C"+m.id})).concat({champion:"C7"});
  const scope={tables:[table],drafts:[draft,draft],draft_results:[{won:true},{won:null}]};
  const read=used=>responses(scope,"them",moves,turns,names,new Set(used));
  assert.equal(read([]).rows[0].outcomes,1);
  assert.equal(read(["7"]).rows.length,0);
  moves[6].id="12";
  assert.equal(read([]),null);
});

test("fitted urgency changes rank while retaining the original cost labels",()=>{
  const scope={tables:[{group:null,metric:"pick",rows:[
    {...row("1",20,.2),slots:[0,0,20,0,0]}, {...row("2",20,.1),slots:[15,5,0,0,0]}]}]};
  const run=weights=>urgency(["1","2"].map(id=>({id,roles:["MID"]})),schedule("us"),6,
    scope,new Set(["MID"]),new Map([["MID",3]]),weights);
  assert.equal(run()[0].id,"1");
  const ranked=run([1,8,2,4,0]);
  assert.equal(ranked[0].id,"2");
  assert.equal(ranked[0].label,run()[1].label);
  assert.ok(Math.abs(ranked[0].rankScore-(.2+8*2/23))<1e-10);
});

test("exposure excludes the scarcity interaction and respects consecutive picks",()=>{
  const rank=i=>pickRisk([{id:"1",roles:["MID"]}],schedule("us"),i,
    {tables:[{group:null,metric:"pick",rows:[row("1",20,.2)]}]},
    new Set(["MID"]),new Set(["MID"]),[1,2,3,4,50]);
  assert.equal(rank(6)[0].rankScore,.4);
  assert.equal(rank(9)[0].actions,0);
  assert.deepEqual(rank(19),[]);
});
test("cost respects flex conflicts, history, locks and unavailable coverage",()=>{
  const byRole=new Map(["TOP","JUNGLE","MID","BOTTOM","SUPPORT"].map((r,i)=>[r,new Set([String(i)])]));
  byRole.get("JUNGLE").add("0");
  byRole.get("TOP").add("1");
  for (const id of ["5","6","7","8"]) byRole.get("MID").add(id);
  const pool={byRole,ids:new Set([...byRole.values()].flatMap(s=>[...s]))};
  const scope={tables:[{metric:"role_pool",group:"MID",comparable:{series:10,games:20},
    rows:["2","5","6","7","8"].map((id,i)=>row(id,i?2:12,i?.1:.6))}]};
  const cost=(used,locked=[])=>strategicCosts(pool,scope,names,new Set(used),new Set(locked),
    new Set(byRole.keys()),canFill);
  assert.equal(cost([]).find(r=>r.id==="1").label,"Critical");
  assert.equal(cost([]).find(r=>r.id==="2").label,"High");
  assert.equal(cost([]).find(r=>r.id==="5").label,"Low");
  assert.equal(cost(["0"]),null);
  assert.equal(cost(["0"],["0"]).some(r=>r.id==="0"),false);
  assert.equal(cost(["5","6","7","8"]).find(r=>r.id==="2").label,"Critical");
});
test("cost bands count other repeated options and keep thin and manual fallbacks",()=>{
  const byRole=new Map(["TOP","JUNGLE","MID","BOTTOM","SUPPORT"].map((r,i)=>[r,new Set([String(i)])]));
  const pool={byRole,ids:new Set(["0","1","2","3","4"])};
  const rows=[row("2",100,.9)];
  for(let i=5;i<=12;i++){
    const id=String(i);
    byRole.get("MID").add(id);
    pool.ids.add(id);
    rows.push({...row(id,2,.01),positive:{games:2,series:i===12?1:2}});
  }
  const sample={tables:[{group:"MID",metric:"role_pool",comparable:{games:120,series:50},rows}]};
  const candidate=(n,scope,limits)=>strategicCosts(pool,scope,names,
    new Set(rows.slice(n+1,8).map(r=>r.champion_id)),new Set(),new Set(byRole.keys()),canFill,limits)
    .find(o=>o.id==="2");
  for(const [n,label] of [[0,"High"],[3,"High"],[4,"Medium"],[6,"Medium"],[7,"Low"]]){
    const c=candidate(n,sample,[3,6]);
    assert.equal(c.backups,n);
    assert.equal(c.label,label);
  }
  assert.equal(candidate(7,sample,null).label,"High");
  assert.equal(candidate(3,null,[3,6]).label,"Low");
  sample.tables[0].comparable.series=2;
  assert.equal(candidate(3,sample,[3,6]).label,"Low");
  assert.equal(candidate(3,sample,[3,6]).adjusted,false);
  assert.equal(strategicCosts(pool,sample,names,new Set(),new Set(),new Set(byRole.keys()),canFill,[3,6])
    .find(c=>c.id==="0").label,"Critical");
});
