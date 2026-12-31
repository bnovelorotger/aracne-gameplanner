import type { BanHistory, Context } from "./draft";
import type { Option, ReviewState } from "./draft-recommendations";

// Both preparation surfaces must use the planned first actor. With no
// plan, each side is a separate hypothetical opening.
export function openingBanOrder(position: string, actor: ReviewState["actor"]): 1 | 2 {
  if (position === "Undecided") return 1;
  return (position === "First") === (actor === "us") ? 1 : 2;
}

export function knownDraftEdition(context: Context) {
  return [
    context.rival_scope?.competition ?? context.competition,
    context.rival_scope?.season ?? context.season,
  ].every(v => !!v && !/^unknown$/i.test(v));
}

// Match scripts/ban_phase.py in candidate order, feature order and float32 precision.
export function banBoard(state: ReviewState, base: Option[], levels: Map<string, number>,
  meta?: BanHistory | null, openingOrder = 1) {
  const { actor, used, names, played } = state;
  const order = played.length ? played.length + 1 : openingOrder;
  const phase = order <= 6 ? 1 : 2;
  const own = (actor === "us" ? state.own : state.rival)?.ban_history;
  const rival = (actor === "us" ? state.rival : state.own)?.ban_history;
  if (!rival?.games || !own?.games || (order > 6 && order < 13) || order > 16) return null;
  const extras = new Set([ ...Object.keys(own.counts.made ?? {}), ...Object.keys(rival.counts.faced ?? {}),
    ...Object.keys(meta?.counts.ban ?? {}) ]);
  const options = [...base];
  for (const o of options) extras.delete(o.id);
  for (const id of [...extras].sort()) {
    const ref = names.get(id);
    if (!ref || used.has(id)) continue;
    options.push({ ...ref, group: "example", roles: [], repeatedBoth: false,
      overlap: state.pools[actor].ids.has(id), gaps: ["No recorded opponent pick in this sample"] });
  }
  function rates(h: BanHistory | null | undefined, key: string, id: string) {
    const slots = h?.counts[key]?.[id] ?? {};
    const denominator = (h?.games ?? 0) + 5;
    let total = 0, same = 0;
    for (const [slot, n] of Object.entries(slots)) {
      total += n;
      if ((Number(slot) <= (key === "pick" ? 12 : 6) ? 1 : 2) === phase) same += n;
    }
    const result = [total / denominator, same / denominator];
    if (key !== "pick") result.push((slots[order] ?? 0) / denominator);
    return result;
  }
  const rows = options.map(({id, group, terms: t, banFactors: f}, i) => {
    const scored = group === "repeat" && t;
    const features = scored ? [t.rate,t.pairs,t.advantage,t.performance,t.shared,
      f?.history ?? 0,f?.dependence ?? 0,f?.scarcity ?? 0,f?.exposure ?? 0] : Array(9).fill(0);
    return [...features, Number(i < base.length), Number(!!scored), ...rates(own,"made",id),
      ...rates(rival,"faced",id), ...rates(rival,"pick",id), ...rates(own,"pick",id),
      ...rates(meta,"ban",id), ...rates(meta,"pick",id)].map(v=> Number(Math.fround(v).toPrecision(9)));
  });
  const costs = options.map(o=>levels.get(o.id) ?? -1);
  return {options, costs, payload: JSON.stringify({phase,rows,costs})};
}

export function cleanOptions(board: NonNullable<ReturnType<typeof banBoard>>, order: unknown) {
  if (!Array.isArray(order) || order.length !== Math.min(3,board.costs.filter(c=>c!==3).length)
    || new Set(order).size !== order.length || order.some(i=>!Number.isInteger(i) || i<0 ||
      i>=board.options.length || board.costs[i]===3)) return null;
  return order.map((i, index): Option=>({...board.options[i],cleanRank:index+1}));
}
