import type { WindowData } from "./draft";
import type { Pools } from "./draft-pools";
import type { Actor, Draft, Kind, Series } from "./draft-simulation";

const sides = ["us", "them"] as const;
type Scopes = { us?: WindowData; them: WindowData };
type Scenario = { id: string; actor: Actor; kind: Kind };

export function horizon(s: Series) {
  const wins = s.games.filter(g => g.winner === "us").length;
  return s.winner ? { min: 0, max: 0 } : {
    min: Math.ceil(s.bestOf / 2) - Math.max(wins, s.games.length - wins),
    max: s.bestOf - s.games.length,
  };
}

// A champion can cover one seat across the entire series, including both teams.
// Insert mandatory picks first. Augmenting paths can move them but never drop them.
export function matchSeats(seats: Set<string>[], required: string[]) {
  const occupied = new Map<number,string>();
  function place(id: string, visited: Set<number>): boolean {
    return seats.some((seat,i) => {
      if (!seat.has(id) || visited.has(i)) return false;
      visited.add(i);
      const old = occupied.get(i);
      if (old !== undefined && !place(old,visited)) return false;
      occupied.set(i,id);
      return true;
    });
  }
  if (new Set(required).size !== required.length || !required.every(id => place(id,new Set()))) return null;
  for (const id of new Set(seats.flatMap(set => [...set]))) {
    if (occupied.size === seats.length) break;
    if (!required.includes(id)) place(id,new Set());
  }
  return seats.length - occupied.size;
}

export function reserve(draft: Draft, pools: Pools, scopes: Scopes, catalog: Set<string>, preview?: Scenario) {
  const s = draft.series;
  if (!s?.fearless || s.winner) return null;
  const {min,max} = horizon(s);
  const moves: Scenario[] = draft.moves.slice(0,draft.cursor);
  if (preview) moves.push(preview);
  const taken = new Set(s.games.flatMap(g => g.moves.filter(m => m.kind === "Pick").map(m => m.id)));
  const picks = moves.filter(m => m.kind === "Pick");
  const spent = new Set([...taken,...picks.map(m => m.id)]);
  const used = new Set([...spent,...draft.excluded,...moves.map(m => m.id)]);
  function team(actor: Actor) {
    const pool = pools[actor], scope = scopes[actor];
    const locked = picks.filter(m => m.actor === actor).map(m => m.id);
    const manual = !scope && pool.ids.size > 0;
    const rows = [...pool.byRole].map(([role, members]) => {
      const table = scope?.tables.find(t => t.metric === "role_pool" && t.group === role);
      const seen = [...members].filter(id => catalog.has(id) && pool.ids.has(id));
      const known = manual ? seen.length > 0 : !!table?.comparable.games && !!seen.length;
      const repeated = new Set(table?.rows.filter(r => r.positive.series >= 2).map(r => r.champion_id));
      const initial = seen.filter(id => manual || repeated.has(id));
      const future = initial.filter(id => !spent.has(id));
      const current = future.filter(id => !used.has(id));
      const committed = locked.filter(id => members.has(id));
      return {role,known,initial,current,future,committed,seen,
        thin: !!table && (table.comparable.games < 10 || table.comparable.series < 3),
        seats: Array.from({length:max},(_,i) => new Set(i ? future : [...current,...committed]))};
    });
    // If a flex could occupy this seat, report both bounds on nominal demand.
    const assignments = rows.map(r => new Set(r.committed));
    const feasible = matchSeats(assignments,locked) !== null;
    const lanes = rows.map((r,i) => {
      const mustFill = feasible && matchSeats(assignments.filter((_,j) => j !== i),locked) === null;
      const canFill = feasible && r.committed.some(id =>
        matchSeats(assignments.filter((_,j) => j !== i),locked.filter(x => x !== id)) !== null);
      const margin = r.future.length - max;
      return {...r,low:margin+Number(mustFill),high:margin+Number(canFill)};
    });
    const seats = rows.flatMap(r => r.seats);
    const complete = feasible && rows.every(r => r.known);
    const gap = complete ? matchSeats(seats,locked) : null;
    return {actor,lanes,locked,manual,complete,gap,seats};
  }
  const teams = sides.map(team);
  const gap = teams.every(t => t.complete)
    ? matchSeats(teams.flatMap(t => t.seats),picks.map(m => m.id)) : null;
  const shared = teams.every(t => t.complete) ? [...new Set(teams[0].lanes.flatMap(r => r.future))]
    .filter(id => teams[1].lanes.some(r => r.future.includes(id))).length : null;
  return {teams,min,max,gap,shared,spent,used};
}

export type Reserve = NonNullable<ReturnType<typeof reserve>>;

export function lostGroups(scope: WindowData | undefined, id: string, spent: Set<string>) {
  return ["duo","trio"].map(metric => {
    const table = scope?.tables.find(t => t.metric === metric && t.group === null);
    return table?.comparable.games ? table.rows.filter(r => r.positive.series >= 2 &&
      r.members?.includes(id) && r.members.every(c => !spent.has(c))).length : null;
  });
}

// Bans and exclusions expire. Only distinct unspent picks count toward future maps.
export function seriesOutlook(before: Reserve | null, preview?: Reserve | null, champion?: string) {
  if (!before || before.max < 2) return null;
  const data = preview ?? before;
  const games = data.max - 1;
  const reliable = (t:Reserve["teams"][number]) =>
    t.complete && t.lanes.every(r=>!r.thin);
  function futureGap(snapshot:Reserve) {
    if (!snapshot.teams.every(reliable)) return null;
    return matchSeats(snapshot.teams.flatMap(t=>t.lanes.flatMap(r=>r.seats.slice(1))),[]);
  }
  const gap = futureGap(data);
  const oldGap = preview ? futureGap(before) : gap;
  const teams = data.teams.map((team,i)=>({
    actor:team.actor, manual:team.manual,
    lanes:team.lanes.map((r,j)=>{
      const old = before.teams[i].lanes[j];
      const count = r.known ? r.future.length : null;
      const changed = !!preview && old.future.length > r.future.length;
      // Use the optimistic bound: a flex assignment alone must not trigger an alert.
      const level = !team.complete || r.thin || r.high>0 ? null : r.high<0 ? "short" : "tight";
      return {role:r.role,count,changed,level,thin:r.thin,needed:r.future.length-r.high};
    })
  }));
  const risks = teams.flatMap(t=>t.lanes.filter(r=>r.level).map(r=>({...r,actor:t.actor})));
  const warning = risks.filter(r=>r.changed)
    .sort((a,b)=>Number(b.level==="short")-Number(a.level==="short") ||
      Number(b.actor==="us")-Number(a.actor==="us"))[0];
  const jointLoss = gap!==null && oldGap!==null && gap>oldGap;
  return {teams,games,gap,warning,jointLoss,champion:preview?champion:undefined,
    risk:risks.length>0 || !!gap};
}

export type Outlook = NonNullable<ReturnType<typeof seriesOutlook>>;
