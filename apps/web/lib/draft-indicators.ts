import type { WindowData } from "./draft";
import type { Actor, Turn } from "./draft-simulation";

export function indicators(
  turn: Turn | null | undefined,
  first: Actor,
  scopes: Record<Actor, WindowData | undefined>,
) {
  const focus: Actor = turn?.kind === "Ban" ? (turn.actor === "us" ? "them" : "us") : (turn?.actor ?? "us");
  const columns: [Actor, string][] =
    turn?.kind === "Ban"
      ? [
          [focus, "pick"],
          [focus, "ban_faced"],
        ]
      : [
          [first, "pick"],
          [first === "us" ? "them" : "us", "pick"],
        ];
  const stats = columns.map(([actor, metric]) => {
    const table = scopes[actor]?.tables.find((t) => t.metric === metric && t.group === null);
    const rows = new Map(table?.rows.map((r) => [r.champion_id, r.positive.games]));
    return {
      actor,
      metric,
      table,
      value: (id: string) =>
        table?.comparable.games ? `${rows.get(id) ?? 0}/${table.comparable.games}` : "—",
    };
  });
  const byRole = new Map<string, Map<string, number>>();
  for (const t of scopes[focus]?.tables ?? []) {
    if (t.metric !== "role_pool" || !t.group) continue;
    for (const row of t.rows) {
      if (!row.champion_id || !row.positive.games) continue;
      const counts = byRole.get(row.champion_id) ?? new Map<string, number>();
      counts.set(t.group, row.positive.games);
      byRole.set(row.champion_id, counts);
    }
  }
  return { focus, stats, byRole };
}
