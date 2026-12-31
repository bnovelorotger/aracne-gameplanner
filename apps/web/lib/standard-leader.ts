import type { WindowData } from "./draft";
import type { Move, Turn } from "./draft-simulation";

// Only completed prefix moves and prior aggregate tables are available here.
export function leaderInputs(ids:string[], turns:Turn[], played:Move[], own:WindowData,
  rival:WindowData, open:Set<string>, eligible:Set<string>) {
  const turn=turns[played.length];
  const future=turns.slice(played.length+1);
  const end=future.findIndex(t=>t.actor===turn.actor && t.kind==="Pick");
  const slots=future.slice(0,end).filter(t=>t.actor!==turn.actor && t.kind==="Pick").map(t=>t.slot);
  const rows=(s:WindowData,metric:string,group:string|null=null)=>
    s.tables.find(t=>t.metric===metric && t.group===group)?.rows ?? [];
  const table=(s:WindowData,m:string)=>new Map(rows(s,m).map(r=>[r.champion_id,r]));
  const known=(s:WindowData,roles:Set<string>,us:boolean)=>{
    const laneRows=s.tables.filter(t=>t.metric==="role_pool" && t.group && roles.has(t.group));
    const picks=table(s,"pick"),against=table(s,"against"),bans=table(s,"ban_made"),faced=table(s,"ban_faced");
    const chosen=new Set(played.filter(t=>t.kind==="Pick" && (t.actor===turn.actor)===us).map(t=>t.id));
    const pairs=new Map<string,number>();
    for(const r of rows(s,"duo")){
      const m=r.members;
      if(!m || m.length!==2 || r.positive.series<2)continue;
      for(const i of [0,1])if(chosen.has(m[i]))pairs.set(m[1-i],(pairs.get(m[1-i])??0)+r.positive.games);
    }
    const games=s.candidate.games+5;
    return (id:string)=>{
      const pick=picks.get(id),ban=bans.get(id),received=faced.get(id),opponent=against.get(id);
      const late=(x:typeof pick)=>(x?.slots?.[3]??0)+(x?.slots?.[4]??0);
      const lane=Math.max(0,...laneRows.map(t=>t.rows.find(r=>r.champion_id===id)?.positive.games??0));
      return [late(ban)/games,late(ban)/(3+(ban?.positive.games??0)),
        late(received)/games,late(received)/(3+(received?.positive.games??0)),
        (received?.positive.games??0)/games,(ban?.positive.games??0)/games,
        pick?.weighted_rate??0,late(pick)/games,lane/games,(pairs.get(id)??0)/games,
        (opponent?.positive.games??0)/games,late(opponent)/games,
        slots.reduce((n,k)=>n+(pick?.slots?.[k-1]??0),0)/games];
    };
  };
  const us=known(own,eligible,true),them=known(rival,open,false);
  return ids.map(id=>[...us(id),...them(id)]);
}
