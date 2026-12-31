/** Scouting v2. Both surfaces evaluate the same history and draft prefix. */
import type { Name, Selection, WindowData } from "./draft";
import type { Actor, Kind, Move } from "./draft-simulation";
import type { Pools, TeamPool } from "./draft-pools";

export type ReviewState = {
  actor: Actor;
  kind: Kind;
  pools: Pools;
  names: Map<string, Name>;
  used: Set<string>;
  played: Move[];
  rival: WindowData;
  own?: WindowData;
  knownEdition: boolean;
  /** Research override. Products use the defaults for the turn kind. */
  weights?: ScoreWeights;
};

/** Additive priority weights. `rate` is the focus team's recency-weighted pick share. */
export type ScoreWeights = {
  rate: number;
  pairs: number;
  advantage: number;
  performance: number;
  shared: number;
  history: number;
  dependence: number;
  scarcity: number;
  exposure: number;
};
/** Raw base terms before weighting. `shared` is 1 when both teams repeatedly pick the champion. */
export type ScoreTerms = {
  rate: number;
  pairs: number;
  advantage: number;
  performance: number;
  shared: number;
};
export const PICK_WEIGHTS: Readonly<ScoreWeights> = Object.freeze({
  rate: 1,
  pairs: 1,
  advantage: 1,
  performance: 0.2,
  shared: 0.12,
  history: 0,
  dependence: 0,
  scarcity: 0,
  exposure: 0,
});
/** ban-scoring-v2. The four factor weights are heuristic and not statistically calibrated. */
export const BAN_WEIGHTS: Readonly<ScoreWeights> = Object.freeze({
  ...PICK_WEIGHTS,
  shared: -0.06,
  history: 0.35,
  dependence: 0.25,
  scarcity: 0.1,
  exposure: 0.2,
});
/** ban-scoring-v1, the pick-based ban score before the four factors. Kept for comparisons. */
export const LEGACY_BAN_WEIGHTS: Readonly<ScoreWeights> = Object.freeze({
  ...BAN_WEIGHTS,
  history: 0,
  dependence: 0,
  scarcity: 0,
  exposure: 0,
});
export type Group = "shared" | "repeat" | "manual" | "example";
export type Option = Name & {
  group: Group;
  cleanRank?: number;
  primary?: Selection;
  overlap: boolean;
  repeatedBoth: boolean;
  roles: string[];
  gaps: string[];
  priority?: number;
  banFactors?: BanFactors;
  terms?: ScoreTerms;
};

function picks(scope?: WindowData) {
  const table = scope?.tables.find((t) => t.metric === "pick" && t.group === null);
  const map = new Map<string, Selection>();
  if (scope && table)
    for (const row of table.rows) {
      if (row.champion_id && row.positive.games) map.set(row.champion_id, { scope, table, row });
    }
  return map;
}

export function limitations(proof: Selection, knownEdition: boolean) {
  const { scope, table, row } = proof;
  const gaps: string[] = [];
  if (!scope.reference_patch && (!knownEdition || !scope.patch))
    gaps.push("select one competition, season and known patch");
  if (
    !scope.candidate.games ||
    !table.comparable.games ||
    5 * table.comparable.games < 4 * scope.candidate.games
  )
    gaps.push("under 80% comparable coverage");
  if (row.positive.series < 2) gaps.push("fewer than two supporting series");
  if (!row.roles.length) gaps.push("no consistent role assignment");
  return gaps;
}
export function rolesFor(pool: TeamPool, id: string) {
  return [...pool.byRole].filter(([, members]) => members.has(id)).map(([role]) => role);
}
const rank: Record<Group, number> = { shared: 0, repeat: 1, manual: 2, example: 3 };
const lexical = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
function compare(a: Option, b: Option) {
  if (
    a.priority != null &&
    b.priority != null &&
    rank[a.group] < 2 &&
    rank[b.group] < 2 &&
    a.priority !== b.priority
  )
    return b.priority - a.priority;
  const order = rank[a.group] - rank[b.group];
  if (order) return order;
  if (a.group === "shared" || a.group === "repeat") {
    const x = a.primary!.row.positive,
      y = b.primary!.row.positive;
    if (x.games !== y.games) return y.games - x.games;
    if (x.series !== y.series) return y.series - x.series;
  }
  return lexical(a.name.toLowerCase(), b.name.toLowerCase()) || lexical(a.id, b.id);
}

export type BanFactors = {
  history?: number;
  dependence?: number;
  scarcity?: number;
  exposure?: number;
};

// Bounded adjustments to the existing pick-based score. Missing evidence adds no term.
function banFactors(state: ReviewState, target: WindowData, pick: Selection, id: string): BanFactors {
  const acting = state.actor === "us" ? state.own : state.rival;
  function rate(window: WindowData | undefined, metric: string) {
    const table = window?.tables.find((t) => t.metric === metric && t.group === null);
    if (
      !window ||
      !table?.comparable ||
      table.comparable.series < 3 ||
      table.comparable.games < 10 ||
      table.comparable.games < 0.8 * window.candidate.games
    )
      return;
    const row = table.rows.find((r) => r.champion_id === id);
    if (!row || row.positive.series < 2) return;
    return row.weighted_rate ?? row.positive.games / table.comparable.games;
  }
  const made = rate(acting, "ban_made"),
    received = rate(target, "ban_faced");
  const history = made == null ? received : received == null ? made : 0.6 * made + 0.4 * received;
  let weight = 0,
    dependence = 0,
    scarcity = 0;
  for (const t of target.tables) {
    if (t.metric !== "role_player" || t.comparable.series < 3 || t.comparable.games < 10) continue;
    const games = t.rows.find((r) => r.champion_id === id && r.positive.series >= 2)?.positive.games;
    if (!games) continue;
    const alternatives = t.rows.filter(
      (r) =>
        r.champion_id &&
        r.champion_id !== id &&
        r.positive.series >= 2 &&
        state.names.has(r.champion_id) &&
        !state.used.has(r.champion_id),
    );
    const replacement = alternatives.reduce((best, r) => Math.max(best, r.positive.games), 0);
    weight += games;
    dependence += (games * games) / (t.comparable.games + 5);
    scarcity += (games * games) / (games + replacement + 5);
  }
  const { slots, record } = pick.row;
  const n = slots?.reduce((a, b) => a + b, 0) ?? 0;
  // Early availability matters most when the target often locks it before the second ban phase.
  const exposure =
    slots && n && record?.lower != null
      ? ((slots[0] + slots[1] + slots[2]) / (n + 5)) * record.lower
      : undefined;
  return {
    history,
    dependence: weight ? dependence / weight : undefined,
    scarcity: weight ? scarcity / weight : undefined,
    exposure,
  };
}

export function review(state: ReviewState) {
  const { actor, kind, pools, names, used, knownEdition } = state;
  const w = state.weights ?? (kind === "Pick" ? PICK_WEIGHTS : BAN_WEIGHTS);
  const opposite = actor === "us" ? "them" : "us";
  const focus: Actor = kind === "Pick" ? actor : opposite;
  const secondary: Actor = kind === "Pick" ? opposite : actor;
  const scopes = { us: state.own, them: state.rival };
  const main = picks(scopes[focus]),
    other = picks(scopes[secondary]);
  const options: Option[] = [];
  const locked = new Set(state.played.filter((m) => m.actor === focus && m.kind === "Pick").map((m) => m.id));
  const links = scopes[focus]?.tables.find((t) => t.metric === "duo")?.rows ?? [];
  const pressure = scopes[secondary]?.tables.find((t) => t.metric === "against")?.rows ?? [];
  const threats = new Map(pressure.map((r) => [r.champion_id, r.record]));
  const pairs = new Map<string, number>();
  for (const row of links) {
    if (row.positive.series < 2 || !row.members?.some((i) => locked.has(i))) continue;
    for (const id of row.members) pairs.set(id, Math.max(pairs.get(id) ?? 0, row.weighted_rate ?? 0));
  }
  for (const id of pools[focus].ids) {
    const ref = names.get(id);
    if (!ref || used.has(id)) continue;
    const primary = main.get(id),
      peer = other.get(id);
    // A historical window with missing evidence is never a manual declaration.
    if (scopes[focus] && !primary) continue;
    const gaps = primary ? limitations(primary, knownEdition) : [];
    const repeatedBoth = !!(primary && !gaps.length && peer && !limitations(peer, knownEdition).length);
    const group: Group = !primary
      ? "manual"
      : gaps.length
        ? "example"
        : kind === "Pick" && repeatedBoth
          ? "shared"
          : "repeat";
    const history = primary?.row.weighted_rate;
    const faced = threats.get(id);
    const advantage = faced?.upper == null ? 0 : Math.max(0, 0.5 - faced.upper);
    const factors =
      kind === "Ban" && primary && !gaps.length ? banFactors(state, primary.scope, primary, id) : undefined;
    const adjustment = factors
      ? w.history * (factors.history ?? 0) +
        w.dependence * (factors.dependence ?? 0) +
        w.scarcity * (factors.scarcity ?? 0) +
        w.exposure * (factors.exposure ?? 0)
      : 0;
    // Same addition order as v1 and v2, so default priorities and ties are unchanged.
    const terms: ScoreTerms | undefined =
      history == null
        ? undefined
        : {
            rate: history,
            pairs: pairs.get(id) ?? 0,
            advantage,
            performance: primary?.row.record?.lower ?? 0,
            shared: repeatedBoth ? 1 : 0,
          };
    const priority = terms
      ? terms.rate * w.rate +
        adjustment +
        terms.pairs * w.pairs +
        terms.advantage * w.advantage +
        terms.performance * w.performance +
        (terms.shared ? w.shared : 0)
      : undefined;
    options.push({
      priority,
      banFactors: factors,
      terms,
      ...ref,
      group,
      primary,
      repeatedBoth,
      overlap: pools[secondary].ids.has(id),
      roles: rolesFor(pools[focus], id),
      gaps,
    });
  }
  options.sort(compare);
  const habits = scopes[actor]?.tables.find(
    (t) => t.metric === (kind === "Pick" ? "pick" : "ban_made") && t.group === null,
  );
  const slot = state.played.filter((m) => m.actor === actor && m.kind === kind).length;
  function tendency(row: Selection["row"]) {
    const sample = row.positive.games;
    const slotShare = row.slots?.[slot];
    return (row.weighted_rate ?? 0) * (slotShare == null ? 1 : 1 + slotShare / (sample + 3));
  }
  const likely =
    habits?.rows
      .filter((r) => r.champion_id && !used.has(r.champion_id) && r.positive.series >= 2)
      .sort((a, b) => tendency(b) - tendency(a))
      .slice(0, 3) ?? [];
  // Simulator turn intent is distinct from the tactical rankings used in Scouting.
  const trends =
    actor === "them"
      ? likely.flatMap((row) => {
          const ref = row.champion_id && names.get(row.champion_id);
          return ref ? [{ ...ref, games: row.positive.games }] : [];
        })
      : [];
  const priorities = trends.length
    ? trends
    : options.filter((o) => o.group === "repeat" || o.group === "shared");
  return { focus, secondary, scopes, options, likely, trends, priorities } as const;
}

export function evidenceFor(scope: WindowData, id: string): Selection[] {
  const result: Selection[] = [];
  for (const table of scope.tables) {
    if (
      table.group !== null &&
      !["role_pool", "player_use"].includes(table.metric) &&
      !(table.metric === "pick" && ["First pick", "Second pick", "Blue", "Red"].includes(table.group))
    )
      continue;
    if (
      ![
        "pick",
        "ban_made",
        "ban_faced",
        "first_team_pick",
        "first_global_pick",
        "role_pool",
        "player_use",
      ].includes(table.metric)
    )
      continue;
    for (const row of table.rows) {
      if (row.champion_id === id && (row.positive.games || row.partial.games))
        result.push({ scope, table, row });
    }
  }
  return result;
}

export function alternatives(option: Option, options: Option[]) {
  const rest = options.filter((o) => o.id !== option.id);
  const shared = rest.filter((o) => o.roles.some((r) => option.roles.includes(r)));
  return { sameRole: !!shared.length, items: shared.length ? shared : rest };
}

// Reachable five-seat masks. A locked pick must occupy one seat, an open champion may be skipped.
// Each champion is processed once, even when it has edges to several roles.
export function canFill(pool: TeamPool, open: Set<string>, locked: Set<string>): boolean {
  if (pool.byRole.size !== 5 || locked.size > 5) return false;
  const roles = [...pool.byRole.values()];
  let masks = new Set([0]);
  for (const id of new Set([...locked, ...open])) {
    const next = locked.has(id) ? new Set<number>() : new Set(masks);
    for (const mask of masks)
      for (let i = 0; i < 5; i++) {
        if (!(mask & (1 << i)) && roles[i].has(id)) next.add(mask | (1 << i));
      }
    if (!next.size) return false;
    masks = next;
  }
  return masks.has(31);
}

export function consequence(state: ReviewState, actor: Actor, id: string) {
  const pool = state.pools[actor];
  const before = new Set([...pool.ids].filter((x) => state.names.has(x) && !state.used.has(x)));
  const after = new Set(before);
  after.delete(id);
  const locks = new Set(state.played.filter((m) => m.actor === actor && m.kind === "Pick").map((m) => m.id));
  const wasPossible = canFill(pool, before, locks);
  const secured = state.actor === actor && state.kind === "Pick";
  if (secured) locks.add(id);
  const possible = canFill(pool, after, locks);
  const roles = [...pool.byRole].map(([role, members]) => {
    const available = [...members].filter((x) => before.has(x));
    return { role, known: members.size > 0, before: available, after: available.filter((x) => x !== id) };
  });
  return { before, after, roles, wasPossible, possible, secured };
}
