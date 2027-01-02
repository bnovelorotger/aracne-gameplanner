import type { Name, Table, WindowData } from "./draft";
import type { Actor, Move, Turn } from "./draft-simulation";
import type { Option } from "./draft-recommendations";
import type { TeamPool } from "./draft-pools";

export function pressure(table: Table | undefined, used: Set<string>, names: Map<string, Name>, preview?: string) {
  if (!table?.comparable.games) return null;
  let total = 0, open = 0, projected = 0, repeated = 0;
  for (const r of table.rows) {
    if (!r.champion_id || !r.positive.games) continue;
    const weight = r.weighted_rate ?? r.positive.games / table.comparable.games;
    total += weight;
    if (used.has(r.champion_id) || !names.has(r.champion_id)) continue;
    open += weight;
    if (r.positive.series >= 2) repeated++;
    if (r.champion_id !== preview) projected += weight;
  }
  if (!total) return null;
  const reliable = table.comparable.series >= 3 && table.comparable.games >= 10;
  return { share: open / total, after: projected / total, repeated, reliable };
}

function evidence(scope: WindowData | undefined, metric: string) {
  return new Map(scope?.tables.find(t => t.metric === metric && t.group === null)?.rows
    .filter(r => r.positive.series >= 2).map(r => [r.champion_id, r]));
}

// Evaluate the cost of waiting through the opposing actions before our next pick.
export function urgency(options: Option[], turns: Turn[], at: number, enemy: WindowData | undefined,
  open: Set<string>, depth: Map<string, number>, weights?: readonly number[] | null) {
  const actor = turns[at]?.actor;
  const future = turns.slice(at + 1);
  const end = future.findIndex(t => t.actor === actor && t.kind === "Pick");
  if (turns[at]?.kind !== "Pick" || end < 0 || !enemy) return [];
  const window = future.slice(0, end).filter(t => t.actor !== actor);
  const picks = evidence(enemy,"pick"), bans = evidence(enemy,"ban_made");
  return options.flatMap(o => {
    if (o.group === "example" || !o.roles.some(r => depth.has(r))) return [];
    let risk = 0;
    const terms = [0, 0, 0, 0];
    const signals = new Set<string>();
    for (const t of window) {
      const row = (t.kind === "Pick" ? picks : bans).get(o.id);
      if (!row || (t.kind === "Pick" && !row.roles.some(r => open.has(r)))) continue;
      const slot = row.slots?.[t.slot - 1];
      const rate = row.weighted_rate;
      if (rate == null) continue;
      risk += rate * (slot == null ? 1 : 1 + slot / (row.positive.games + 3));
      const i = t.kind === "Pick" ? 0 : 2;
      terms[i] += rate;
      terms[i + 1] += rate * (slot ?? 0) / (row.positive.games + 3);
      signals.add(t.kind);
    }
    const scarce = o.roles.some(r => (depth.get(r) ?? Infinity) <= 2);
    // The fitted slopes rank exposure only. The coaching labels retain the v1 cost index.
    terms.push(scarce ? terms.reduce((a,b) => a+b, 0) : 0);
    if (scarce) risk *= 1.5;
    const rankScore = weights ? terms.reduce((n,x,i) => n+x*weights[i],0) : risk;
    return [{ ...o, risk, rankScore, scarce, signals: [...signals], actions: window.length,
      label: risk >= 0.3 ? "Secure now" : risk > 0 ? "Consider" : window.length ? "Limited evidence" : "Can wait" }];
  }).sort((a,b) => b.rankScore - a.rankScore || b.risk - a.risk);
}

// Retain urgency() as the reproducible study baseline. Only role eligibility,
// never our scarcity multiplier or fitted interaction, enters opponent exposure.
export function pickRisk(options: Option[], turns: Turn[], at: number, enemy: WindowData | undefined,
  open: Set<string>, eligible: Set<string>, weights?: readonly number[] | null) {
  const depth = new Map([...eligible].map(role => [role, Infinity]));
  return urgency(options,turns,at,enemy,open,depth,weights)
    .map(({id,name,actions,signals,rankScore}) => ({id,name,actions,signals,rankScore}));
}

// Remove a champion without locking it. Full coverage requires distinct champions
// and a legal assignment for every pick already committed, including flexes.
export function strategicCosts(pool: TeamPool, scope: WindowData | undefined, names: Map<string,Name>,
  used: Set<string>, locked: Set<string>, eligible: Set<string>,
  canFill: (pool: TeamPool, open: Set<string>, locked: Set<string>) => boolean,
  limits?: readonly [number, number] | null) {
  const available = new Set([...pool.ids].filter(id => !used.has(id) && names.has(id)));
  if (!canFill(pool,available,locked)) return null;
  const lanes = [...pool.byRole].filter(([role]) => eligible.has(role)).map(([role,ids]) => {
    const members = [...ids].filter(id => available.has(id));
    const table = scope?.tables.find(t => t.metric === "role_pool" && t.group === role);
    const weighted = table?.rows.every(r => r.weighted_rate != null);
    const weights = new Map(table?.rows.map(r => [r.champion_id,weighted ? r.weighted_rate! : r.positive.games]));
    const repeated = new Set(table?.rows.filter(r => r.positive.series >= 2).map(r => r.champion_id));
    const mass = members.reduce((sum,id) => sum+(weights.get(id) ?? 0),0);
    const reliable = table && table.comparable.games >= 10 && table.comparable.series >= 3;
    return {role,members,weights,mass,repeated,reliable};
  });
  return [...available].flatMap(id => {
    const cases = lanes.filter(l => l.members.includes(id)).map(l => {
      const others = l.members.filter(x => x !== id);
      const backups = l.reliable ? others.filter(x => l.repeated.has(x)).length : others.length;
      const share = l.reliable && l.mass && l.weights.has(id) ? l.weights.get(id)! / l.mass : null;
      const level = backups <= 1 || (share ?? 0) >= .5 ? 2 : backups <= 3 || (share ?? 0) >= .25 ? 1 : 0;
      return {role:l.role,backups,share,repeated:!!l.reliable,level};
    }).sort((a,b) => b.level-a.level || (b.share ?? 0)-(a.share ?? 0) || a.backups-b.backups);
    if (!cases.length) return [];
    const after = new Set(available);
    after.delete(id);
    // At most four other champions can occupy the remaining roles.
    const replaceable = lanes.filter(l => l.members.includes(id)).every(l => l.members.length >= 6);
    // Keep the flex role selected during replay. Apply the new bands only after role selection.
    const lane = cases[0];
    const adjusted = !!limits && lane.repeated;
    const band = adjusted ? (lane.backups <= limits[0] ? 2 : lane.backups <= limits[1] ? 1 : 0) : lane.level;
    const level = replaceable || canFill(pool,after,locked) ? band : 3;
    return [{...names.get(id)!,...lane,adjusted,level,label:["Low","Medium","High","Critical"][level]}];
  }).sort((a,b) => b.level-a.level || Number(b.adjusted)-Number(a.adjusted) ||
    (a.adjusted ? a.backups-b.backups : 0) ||
    (b.share ?? 0)-(a.share ?? 0) || a.backups-b.backups ||
    a.name.localeCompare(b.name));
}

// Exact adjacent pick blocks, in order, within the same phase. Match by aligned draft index.
export function responses(scope: WindowData | undefined, actor: Actor, moves: Move[], turns: Turn[],
  names: Map<string,Name>, used: Set<string>) {
  if (!scope) return null;
  const lookup = new Map([...names.values()].map(n => [n.name, n.id]));
  for (const table of scope.tables) {
    const source = table.opposing_turns, answer = table.response_turns;
    if (table.metric !== "response" || table.before || !source?.length || !answer?.length ||
      (!table.opposing_block?.length && !table.draft_indices?.length) || source.at(-1)! > moves.length || answer.at(-1)! <= moves.length ||
      !answer.every(i => turns[i-1]?.actor === actor && turns[i-1]?.kind === "Pick") ||
      !source.every(i => moves[i-1]?.actor !== actor && moves[i-1]?.kind === "Pick")) continue;
    const sample = scope.drafts?.[table.draft_indices?.[0] ?? -1];
    if (!source.every((i,j) => (table.opposing_block?.[j] ?? sample?.[i-1]?.champion) === names.get(moves[i-1].id)?.name)) continue;
    const rows = table.rows.flatMap(row => {
      const id = row.champion_id ?? lookup.get(row.label);
      const ref = id && names.get(id);
      if (!ref || used.has(ref.id)) return [];
      const outcomes = (table.draft_indices ?? []).flatMap(index => {
        const draft = scope.drafts?.[index], won = scope.draft_results?.[index]?.won;
        return won != null && answer.some(i => draft?.[i-1]?.champion === ref.name) ? [won] : [];
      });
      return [{...ref, row, wins: outcomes.filter(Boolean).length, outcomes: outcomes.length}];
    }).sort((a,b) => b.row.positive.games - a.row.positive.games || b.row.positive.series - a.row.positive.series);
    return { scope, table, rows };
  }
  return null;
}
