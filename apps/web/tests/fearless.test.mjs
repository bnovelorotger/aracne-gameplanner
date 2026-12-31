import test from "node:test";
import assert from "node:assert/strict";
import { seriesOutlook, horizon, matchSeats, reserve, lostGroups } from "../lib/fearless-reserve.ts";
import { start, commit, finishGame, nextTurn, changeOrder, reopenGame, seek, seriesLocks } from "../lib/draft-simulation.ts";

const roles=["TOP","JUNGLE","MID","BOTTOM","SUPPORT"];
const ids=new Set(Array.from({length:80},(_,i)=>String(i)));

test("matching keeps mandatory picks and never spends flexes or shared champions twice",()=>{
  const sets=[new Set(["a","b"]),new Set(["a"])];
  assert.equal(matchSeats(sets,["a"]),0);
  assert.equal(matchSeats(sets,["c"]),null);
  assert.equal(matchSeats(sets,["a","a"]),null);
  assert.equal(matchSeats([...sets,...sets],[]),2);
});

test("series bounds, scarce pools, temporary bans, bilateral picks and pure previews",()=>{
  const draft={...start({format:"BO5"}),series:{bestOf:5,fearless:true,
    games:[{winner:"us",moves:[]},{winner:"them",moves:[]}]}};
  assert.deepEqual(horizon(draft.series),{min:2,max:3});
  const byRole=new Map(roles.map((r,i)=>[r,new Set([0,5,10,15].map(n=>String(i+n)))]));
  const pool={byRole,ids};
  const scope={tables:roles.map(role=>({metric:"role_pool",group:role,
    comparable:{games:12,series:5},rows:[...byRole.get(role)].map((champion_id,i)=>({
      champion_id,positive:{series:i===3?1:2}}))}))};
  const args=[draft,{us:pool,them:pool},{us:scope,them:scope},ids];
  const initial=reserve(...args);
  assert.equal(initial.teams[0].lanes[3].low,0);
  assert.equal(initial.teams[0].gap,0);
  assert.equal(initial.gap,15);
  const ban=reserve(...args,{id:"3",actor:"us",kind:"Ban"});
  const pick=reserve(...args,{id:"3",actor:"us",kind:"Pick"});
  for(const i of [0,1]){
    assert.equal(ban.teams[i].lanes[3].current.length,2);
    assert.equal(ban.teams[i].lanes[3].future.length,3);
    assert.equal(pick.teams[i].lanes[3].future.length,2);
    assert.equal(pick.teams[i].lanes[3].low,i ? -1 : 0);
  }
  const view=seriesOutlook(initial,pick,"Test");
  assert.equal(view.games,2);
  assert.equal(view.warning.actor,"them");
  assert.equal(view.warning.level,"short");
  assert.equal(view.teams[0].lanes[3].level,"tight");
  assert.equal(view.teams[1].lanes[3].count,2);
  assert.equal(seriesOutlook(initial,ban).warning,undefined);
  assert.equal(seriesOutlook({...initial,max:1}),null);
  assert.equal(seriesOutlook(null),null);
  const sparse={...pick,teams:pick.teams.map(t=>({...t,lanes:t.lanes.map(r=>({...r,thin:true}))}))};
  assert.equal(seriesOutlook(initial,sparse).risk,false);
  assert.deepEqual(reserve(...args),initial);
  assert.equal(reserve(draft,args[1],{us:{tables:[]},them:scope},ids).gap,null);
  assert.deepEqual(lostGroups(undefined,"3",new Set()),[null,null]);
});

for (const bestOf of [3,5]) for(const fearless of [true,false]){
  test("BO"+bestOf+" · "+(fearless?"bilateral":"standard")+" · archive and overwrite",()=>{
    let draft={...start({format:"BO"+bestOf,side:"Blue",position:"First"}),series:{bestOf,fearless,games:[]}};
    for(let n=0;n<bestOf;n++){
      draft=changeOrder(draft,n%2?"them":"us",ids);
      for(const id of ids){
        if(!nextTurn(draft)) break;
        draft=commit(draft,{...nextTurn(draft),id},ids);
      }
      assert.equal(draft.cursor,20);
      draft=finishGame(draft,n%2?"them":"us");
    }
    assert.equal(draft.series.winner,"us");
    const branch=seek(reopenGame(draft,0),19);
    const changed=commit(branch,{...nextTurn(branch),id:"79"},ids);
    assert.equal(changed.series.games.length,0);
    assert.equal(seriesLocks(draft).size,fearless?(bestOf-1)*10:0);
    assert.equal(seriesLocks(finishGame(changed,"them")).has("79"),fearless);
    assert.equal(draft.series.games[0].moves[19].id,"19");
  });
}
