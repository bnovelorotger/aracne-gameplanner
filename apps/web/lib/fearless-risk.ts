import type { WindowData } from "./draft";
import type { Move, Turn } from "./draft-simulation";

type Profile = Map<string, Map<string, number>>;
function profile(scope: WindowData): Profile {
  const lanes: Profile = new Map();
  for (const t of scope.tables) if (t.metric === "role_pool" && t.group) {
    const lane = new Map<string,number>();
    for (const r of t.rows) if (r.champion_id) lane.set(r.champion_id,r.positive.series);
    lanes.set(t.group,lane);
  }
  return lanes;
}

function depth(lanes: Profile, roles: Set<string>, used: Set<string>, id: string) {
  let best = [0,0,0,0,0,0];
  for (const role of roles) {
    const lane = lanes.get(role), count = lane?.get(id) ?? 0;
    if (!lane || count < 2) continue;
    let base=0, mass=0, square=0, n=0;
    for (const [c,w] of lane) if (w >= 2) {
      base+=w;
      if (!used.has(c)) { mass+=w; square+=w*w; n++; }
    }
    const hhi=square/(mass*mass);
    const values=[count/mass,count/(mass+3),1/n,hhi,1-mass/base,hhi];
    const first=values.findIndex((v,i)=>v!==best[i]);
    if (first>=0 && values[first]>best[first]) best=values;
  }
  return best;
}

// Even a malformed or cross-mode response cannot replace the standard leader.
export function validRiskOrder(order: number[], size: number, hybrid: boolean, specialist = false) {
  if (order.length !== size || new Set(order).size !== size ||
      !order.every(i=>Number.isInteger(i) && i>=0 && i<size)) return false;
  if (!hybrid) return true;
  return (specialist || order[0] === 0) && order.slice(4).every((v,i)=>v>order[i+3]);
}

// F4 and standard S2 input order matches FULL in fearless_fit. Only the completed prefix and prior games are known.
export function riskInput(ids: string[], turns: Turn[], at: number, own: WindowData, rival: WindowData,
  open: Set<string>, eligible: Set<string>, used: Set<string>, games: {moves:Move[]}[]) {
  const turn=turns[at];
  if (!ids.length || turn?.kind!=="Pick") return null;
  const future=turns.slice(at+1), end=future.findIndex(t=>t.actor===turn.actor && t.kind==="Pick");
  if (end<1) return null;
  const actions=future.slice(0,end).filter(t=>t.actor!==turn.actor);
  if (!actions.length) return null;
  const p=actions.filter(t=>t.kind==="Pick").length, b=actions.length-p;
  const ours=profile(own), theirs=profile(rival);
  const table=(s:WindowData,m:string)=>new Map(s.tables.find(t=>t.metric===m && t.group===null)?.rows.map(r=>[r.champion_id,r]));
  const picks=table(rival,"pick"), bans=table(rival,"ban_made"), faced=table(own,"ban_faced");
  const early=games.flatMap(g=>g.moves.filter(m=>m.actor!==turn.actor && m.kind==="Pick").slice(0,2));
  const rows=ids.map(id=>{
    const x=[0,0,0,0];
    for (const t of actions) {
      const pick=t.kind==="Pick", i=pick?0:2, r=(pick?picks:bans).get(id);
      if (!r || r.positive.series<2 || r.weighted_rate==null || (pick && !r.roles.some(role=>open.has(role)))) continue;
      x[i]+=r.weighted_rate;
      x[i+1]+=r.weighted_rate*(r.slots?.[t.slot-1]??0)/(r.positive.games+3);
    }
    const d=depth(theirs,open,used,id), u=depth(ours,eligible,used,id);
    const flex=[...theirs.values()].filter(l=>(l.get(id)??0)>=2).length;
    let favored=0;
    for (const r of open) {
      const lane=theirs.get(r);
      if (lane?.has(id)) favored+=early.filter(m=>lane.has(m.id)).length;
    }
    const earlier=games.filter(g=>g.moves.some(m=>m.id===id && m.actor!==turn.actor && m.kind==="Ban")).length;
    const left=games.filter(g=>!g.moves.some(m=>m.id===id)).length;
    const denom=games.length+3;
    return [...x,...d.slice(1,5).map(v=>v*p),flex*p,open.size,
      b*(faced.get(id)?.positive.games??0)/(3+own.candidate.games),b*u[2],b*u[4],b*eligible.size,
      b*earlier/denom,p*favored/denom,left/denom];
  });
  return {pick:p>0,ban:b>0,rows};
}
