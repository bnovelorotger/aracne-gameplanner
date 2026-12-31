/** In this practice sequence, actor A picks first on either map side. */
export type Actor = "us" | "them";
export type Side = "Blue" | "Red" | "Undecided";
export type Kind = "Pick" | "Ban";
type Block = { kind: Kind; order: string };
type PracticePack = { version: string; blocks: readonly Block[] };
export const practice: PracticePack = {
  version: "T1.v1",
  blocks: [
    { kind: "Ban", order: "ABABAB" },
    { kind: "Pick", order: "ABBAAB" },
    { kind: "Ban", order: "BABA" },
    { kind: "Pick", order: "BAAB" },
  ],
};
export type Turn = { actor: Actor; kind: Kind; slot: number; phase: number };
export type Move = Turn & { id: string };
type Board = {
  side: Side;
  first: Actor | null;
  excluded: string[];
  moves: Move[];
  cursor: number;
};
export type Series = {
  bestOf: 3 | 5;
  fearless: boolean;
  games: (Board & { winner: Actor })[];
  winner?: Actor;
};
export type Draft = Board & { series?: Series; singleFearless?: boolean; formatPending?: boolean };
export function seriesLocks(draft: Draft) {
  const result = new Map<string, number>();
  if (draft.series?.fearless)
    draft.series.games.forEach((g, i) => {
      for (const m of g.moves) if (m.kind === "Pick") result.set(m.id, i + 1);
    });
  return result;
}
export function score(series: Series, actor: Actor) {
  return series.games.filter(g => g.winner === actor).length + Number(series.winner === actor);
}
export function finishGame(d: Draft, winner: Actor): Draft {
  const s = d.series;
  if (!s || s.winner || d.cursor !== turnCount) return d;
  if (score(s, winner) + 1 > s.bestOf / 2) return { ...d, series: { ...s, winner } };
  const { side, first, excluded, moves, cursor } = d;
  const games = [...s.games, { side, first, excluded, moves, cursor, winner }];
  return { side, first: blueActor(side), excluded: [], moves: [], cursor: 0, series: { ...s, games } };
}
export function reopenGame(d: Draft, index: number): Draft {
  const s = d.series;
  if (!s) return d;
  const game = s.games[index];
  if (!game) return d;
  const { side, first, excluded, moves, cursor } = game;
  return { side, first, excluded, moves, cursor, series: { ...s, games: s.games.slice(0,index), winner: undefined } };
}
export type Variant = Draft & { name: string; parent: string | null; fork: number };
export type Plan = { side: string; position: string; format: string };
export const other = (actor: Actor): Actor => (actor === "us" ? "them" : "us");
export const opposite = (side: Side): Side =>
  side === "Blue" ? "Red" : side === "Red" ? "Blue" : "Undecided";

export function schedule(first: Actor, pack = practice): Turn[] {
  const turns: Turn[] = [];
  pack.blocks.forEach(({ kind, order }, phase) => {
    for (const letter of order) {
      const actor = letter === "A" ? first : other(first);
      const slot = 1 + turns.filter((t) => t.actor === actor && t.kind === kind).length;
      turns.push({ actor, kind, slot, phase: phase + 1 });
    }
  });
  return turns;
}
export const turnCount = schedule("us").length;
export function blueActor(side: string): Actor | null {
  return side === "Red" ? "them" : side === "Blue" ? "us" : null;
}

export function start(plan: Plan): Draft {
  return {
    formatPending: false,
    ...(plan.format === "BO3" || plan.format === "BO5"
      ? { series: { bestOf: plan.format === "BO3" ? 3 as const : 5 as const, fearless: true, games: [] } }
      : {}),
    side: plan.side === "Blue" || plan.side === "Red" ? plan.side : "Undecided",
    first: plan.position === "First" ? "us" : plan.position === "Second" ? "them" : blueActor(plan.side),
    excluded: [],
    moves: [],
    cursor: 0,
  };
}
export function prefix(draft: Draft, at = draft.cursor) {
  return draft.moves.slice(0, at);
}
export function blocked(draft: Draft, at = draft.cursor) {
  return new Set([...seriesLocks(draft).keys(), ...draft.excluded, ...prefix(draft, at).map((m) => m.id)]);
}
export function nextTurn(draft: Draft): Turn | undefined {
  return draft.formatPending || draft.side === "Undecided" ? undefined : scheduledTurn(draft);
}
function scheduledTurn(draft: Draft) {
  return draft.first && !draft.series?.winner ? schedule(draft.first)[draft.cursor] : undefined;
}
function appendMove(draft: Draft, move: Move, catalog: ReadonlySet<string>, turn?: Turn): Draft {
  if (
    !turn ||
    turn.actor !== move.actor ||
    turn.kind !== move.kind ||
    turn.slot !== move.slot ||
    turn.phase !== move.phase ||
    !catalog.has(move.id) ||
    blocked(draft).has(move.id)
  )
    return draft;
  return { ...draft, moves: [...prefix(draft), { ...turn, id: move.id }], cursor: draft.cursor + 1 };
}
export function commit(draft: Draft, move: Move, catalog: ReadonlySet<string>): Draft {
  return appendMove(draft, move, catalog, nextTurn(draft));
}
export function seek(draft: Draft, cursor: number): Draft {
  return Number.isInteger(cursor) && cursor >= 0 && cursor <= draft.moves.length
    ? { ...draft, cursor, ...(draft.series?.winner && cursor !== draft.cursor ? { series: { ...draft.series, winner: undefined } } : {}) }
    : draft;
}
export function changeOrder(draft: Draft, first: Actor, catalog: ReadonlySet<string>): Draft {
  if (first === draft.first) return draft;
  let branch: Draft = { ...seek(draft, 0), first, cursor: 0, moves: [] };
  for (const move of prefix(draft)) {
    const after = commit(branch, move, catalog);
    if (after === branch) break;
    branch = after;
  }
  return branch;
}
export function diverge(a: Draft, b: Draft, at = turnCount): number | null {
  const left = prefix(a, Math.min(at, a.cursor)),
    right = prefix(b, Math.min(at, b.cursor));
  for (let i = 0; i < Math.max(left.length, right.length); i++) {
    if (
      left[i]?.id !== right[i]?.id ||
      left[i]?.actor !== right[i]?.actor ||
      left[i]?.kind !== right[i]?.kind
    )
      return i + 1;
  }
  return null;
}

export const storageKey = "nexus.synthetic.single-game.v1";
export const maxVariants = 24;
const version = "synthetic-companion-v1";
export function encode(variants: Variant[]) {
  // Explicit projection. Only the demo calls this function. Turn metadata is reconstructed on read.
  return JSON.stringify({
    version,
    pack: practice.version,
    variants: variants.map((v) => ({
      name: v.name,
      parent: v.parent,
      fork: v.fork,
      side: v.side,
      first: v.first,
      formatPending: v.formatPending,
      singleFearless: v.singleFearless,
      excluded: v.excluded,
      cursor: v.cursor,
      choices: v.moves.map((m) => m.id),
      series: v.series && {
        bestOf: v.series.bestOf, fearless: v.series.fearless, winner: v.series.winner,
        games: v.series.games.map(g => ({
          winner: g.winner, first: g.first, side: g.side, excluded: g.excluded, choices: g.moves.map(m => m.id),
        })),
      },
    })),
  });
}

const validName = (v: unknown): v is string =>
  typeof v === "string" && v.length > 0 && v.trim() === v && v.length <= 48;
const record = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && !!v && !Array.isArray(v);
export function decode(text: string, catalog: ReadonlySet<string>): Variant[] {
  const invalid = new Error("Cannot open this practice library. The original data was left untouched.");
  if (text.length > 500000) throw invalid;
  const raw: unknown = JSON.parse(text);
  if (
    !record(raw) ||
    raw.version !== version ||
    raw.pack !== practice.version ||
    !Array.isArray(raw.variants) ||
    raw.variants.length > maxVariants
  )
    throw invalid;
  const result: Variant[] = [];
  for (const value of raw.variants) {
    if (!record(value)) throw invalid;
    const { name, parent, fork, side, first, excluded, choices, cursor } = value;
    if (
      !validName(name) ||
      result.some((s) => s.name === name) ||
      !(parent === null || validName(parent)) ||
      typeof fork !== "number" ||
      !Number.isInteger(fork) ||
      fork < 0 ||
      fork > turnCount ||
      !(side === "Red" || side === "Blue" || side === "Undecided") ||
      !(first === null || first === "us" || first === "them") ||
      !Array.isArray(excluded) ||
      !excluded.every((x) => typeof x === "string" && catalog.has(x)) ||
      new Set(excluded).size !== excluded.length ||
      !Array.isArray(choices) ||
      choices.length > turnCount ||
      typeof cursor !== "number" ||
      !Number.isInteger(cursor) ||
      cursor < 0 ||
      cursor > choices.length
    )
      throw invalid;
    if (value.formatPending !== undefined && typeof value.formatPending !== "boolean") throw invalid;
    if (value.formatPending && (choices.length || value.series !== undefined)) throw invalid;
    if (value.singleFearless !== undefined && typeof value.singleFearless !== "boolean") throw invalid;
    let draft: Draft = { side, first: first ?? blueActor(side), excluded, moves: [], cursor: 0,
      formatPending: false, singleFearless: value.singleFearless };
    const series = value.series;
    if (series !== undefined) {
      if (!record(series) || (series.bestOf !== 3 && series.bestOf !== 5) ||
        typeof series.fearless !== "boolean" || !Array.isArray(series.games) ||
        series.games.length >= series.bestOf) throw invalid;
      draft.series = { bestOf: series.bestOf, fearless: series.fearless, games: [] };
      for (const g of series.games) {
        if (!record(g) || !Array.isArray(g.choices) || g.choices.length !== turnCount ||
          (g.winner !== "us" && g.winner !== "them") ||
          (g.first !== "us" && g.first !== "them") ||
          !["Undecided","Blue","Red"].includes(String(g.side)) || typeof g.side !== "string" ||
          !Array.isArray(g.excluded) || new Set(g.excluded).size !== g.excluded.length ||
          !g.excluded.every(id => typeof id === "string" && catalog.has(id) && !seriesLocks(draft).has(id))) throw invalid;
        draft = { ...draft, side: g.side as Side, first: g.first, excluded: g.excluded };
        for (const id of g.choices) {
          // Legacy demo variants could record turns before choosing a side.
          const turn = scheduledTurn(draft);
          if (!turn || typeof id !== "string") throw invalid;
          draft = appendMove(draft, { ...turn, id }, catalog, turn);
        }
        if (draft.cursor !== turnCount) throw invalid;
        draft = finishGame(draft, g.winner);
        if (draft.series?.winner) throw invalid;
      }
      if (excluded.some(id => seriesLocks(draft).has(id))) throw invalid;
      draft = { ...draft, side, first: first ?? blueActor(side), excluded };
    }
    for (const id of choices) {
      const turn = scheduledTurn(draft);
      if (!turn || typeof id !== "string") throw invalid;
      const after = appendMove(draft, { ...turn, id }, catalog, turn);
      if (after === draft) throw invalid;
      draft = after;
    }
    if (record(series) && series.winner !== undefined) {
      if ((series.winner !== "us" && series.winner !== "them") || cursor !== turnCount) throw invalid;
      draft = finishGame(draft, series.winner);
      if (!draft.series?.winner) throw invalid;
    }
    result.push({
      ...draft,
      cursor,
      name,
      parent: result.some((s) => s.name === parent) ? parent : null,
      fork,
    });
  }
  return result;
}
