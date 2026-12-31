import type { WindowData } from "./draft";
import type { Actor, Move } from "./draft-simulation";

// Completed games only. Actor identities are stable when the first-pick side swaps.
export function seriesInputs(ids:string[], actor:Actor, own:WindowData, rival:WindowData,
  eligible:Set<string>, open:Set<string>, used:Set<string>, games:{moves:Move[]}[], first:Actor) {
  function profile(scope:WindowData, roles:Set<string>, us:boolean) {
    const lanes = scope.tables.filter(t=>t.metric==="role_pool" && t.group && roles.has(t.group))
      .map(t=>t.rows.filter(r=>r.champion_id && r.positive.games>0));
    const prior=games.map(g=>{
      const side=g.moves.filter(m=>(m.actor===actor)===us);
      return {
        bans:side.filter(m=>m.kind==="Ban").map(m=>m.id),
        picks:side.filter(m=>m.kind==="Pick").map(m=>m.id),
        same:g.moves.find(m=>m.kind==="Pick")?.actor===first,
      };
    });
    const denom=prior.length+1;
    return (id:string)=>{
      const bans=prior.map(g=>g.bans.indexOf(id));
      const last=bans.at(-1)??-1;
      const signals=[
        bans.filter(i=>i>=3).length/denom, bans.filter(i=>i>=0 && i<3).length/denom,
        Number(last>=0), Number(last>=3),
        prior.filter((g,i)=>g.same && bans[i]>=3).length/denom,
      ];
      const depth=[0,0,0,0,0];
      for(const lane of lanes){
        const support=lane.find(r=>r.champion_id===id)?.positive.games;
        if(!support)continue;
        const left=lane.filter(r=>!used.has(r.champion_id!));
        const mass=left.reduce((v,r)=>v+r.positive.games,0);
        const stronger=left.filter(r=>r.positive.games>support).length;
        const depleted=lane.filter(r=>used.has(r.champion_id!) && r.positive.games>=support).length;
        const champions=new Set(lane.map(r=>r.champion_id));
        const late=prior.filter(g=>g.picks.slice(3).some(c=>champions.has(c))).length;
        const values=[support/(mass+3),1/(1+stronger),Number(stronger===0),
          depleted/(1+depleted),late/denom];
        values.forEach((v,i)=>{depth[i]=Math.max(depth[i],v)});
      }
      return [...signals,...depth];
    };
  }
  const ours=profile(own,eligible,true),theirs=profile(rival,open,false);
  return ids.map(id=>[...ours(id),...theirs(id)]);
}
