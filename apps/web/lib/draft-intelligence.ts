import type { Name, WindowData } from "./draft";
import type { TeamPool } from "./draft-pools";
import type { Actor, Move } from "./draft-simulation";

// Keep every legal assignment of the locked picks, including unresolved flexes.
export function roleProjection(pool: TeamPool, picks: string[], used: Set<string>, names: Map<string, Name>, scope?: WindowData) {
  const lanes = [...pool.byRole];
  const assignments: number[][] = [];
  function place(taken: number[]) {
    if (taken.length === picks.length) {
      assignments.push(taken);
      return;
    }
    lanes.forEach(([, ids], lane) => {
      if (!taken.includes(lane) && ids.has(picks[taken.length])) place([...taken, lane]);
    });
  }
  place([]);
  const weights = picks.map(id => lanes.map(([role]) => {
    const row = scope?.tables.find(t => t.metric === "role_pool" && t.group === role)
      ?.rows.find(r => r.champion_id === id);
    return row?.positive.games ?? 0;
  }));
  const mass = assignments.map(a => a.reduce((p,lane,i) => p * weights[i][lane], 1));
  const total = mass.reduce((a,b) => a+b,0);
  const flex = picks.flatMap((id, i) => {
    const possible = [...new Set(assignments.map(a => lanes[a[i]][0]))];
    const distribution = possible.map(role => {
      const weight = mass.reduce((sum,w,k) => sum + (lanes[assignments[k][i]][0] === role ? w : 0), 0);
      return { role, share: total ? weight / total : null };
    });
    return possible.length > 1 ? [{ id, possible, distribution }] : [];
  });
  const rows = lanes.map(([role, members], i) => {
    const count = assignments.filter(a => a.includes(i)).length;
    const status = !assignments.length || !members.size ? "Unknown"
      : !count ? "Open" : count === assignments.length ? "Filled" : "Flex";
    const available = [...members].filter(id => !used.has(id) && names.has(id));
    return { role, status, available, total: members.size };
  });
  return { rows, flex };
}

// One game per aligned draft/result. Only count actual opposing picks with a known outcome.
export function versus(scope: WindowData | undefined, champion: string, opponent: string) {
  if (scope?.matchup_counts) {
    const counts = scope.matchup_counts[champion]?.[opponent];
    return counts ? { games: counts[0], wins: counts[1] } : null;
  }
  let wins = 0, games = 0;
  scope?.drafts?.forEach((draft, index) => {
    const result = scope.draft_results?.[index];
    if (!result || result.won == null || !["red", "blue"].includes(result.side ?? "")) return;
    const other = result.side === "red" ? "blue" : "red";
    if (!draft.some(t => t.kind === "pick" && t.side === result.side && t.champion === champion) ||
        !draft.some(t => t.kind === "pick" && t.side === other && t.champion === opponent)) return;
    games++;
    if (result.won) wins++;
  });
  return games ? { games, wins } : null;
}

export function locks(played: Move[], actor: Actor) {
  return played.filter(m => m.kind === "Pick" && m.actor === actor).map(m => m.id);
}
