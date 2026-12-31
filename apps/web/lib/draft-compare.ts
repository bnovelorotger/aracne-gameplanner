import type { Pool, Selection, Table, WindowData } from "./draft";

export const lowBanLimit = 0.1;
export function timing(slots?: number[] | null) {
  if (!slots || slots.length !== 5) return null;
  const [first, second, third, fourth, fifth] = slots;
  const total = first + second + third + fourth + fifth;
  return total
    ? {
        total,
        first: first / total,
        middle: (second + third) / total,
        late: (fourth + fifth) / total,
        early: (first + second + third) / total,
      }
    : null;
}
export function sharedPriority(a: number, b: number) {
  return a + b ? (2 * a * b) / (a + b) : 0;
}
export type Entry = {
  id: string;
  name: string;
  roles: string[];
  proof?: Selection;
  rate: number | null;
  win: number | null;
  order: ReturnType<typeof timing>;
};
export function entries(scope?: WindowData, table?: Table, manual?: Pool) {
  const map = new Map<string, Entry>();
  if (scope && table) {
    for (const row of table.rows) {
      const id = row.champion_id;
      if (!id || !row.positive.games) continue;
      const rec = row.record;
      map.set(id, {
        id,
        name: row.label,
        roles: row.roles,
        proof: { scope, table, row },
        rate: table.comparable.games ? row.positive.games / table.comparable.games : null,
        win: rec?.outcomes && rec.wins != null ? rec.wins / rec.outcomes : null,
        order: timing(row.slots),
      });
    }
  }
  for (const [role, list] of Object.entries(manual ?? {}))
    for (const { id, name } of list) {
      const entry = map.get(id) ?? { id, name, roles: [] as string[], rate: null, win: null, order: null };
      if (!entry.roles.includes(role)) entry.roles.push(role);
      map.set(id, entry);
    }
  return map;
}
export function banRate(bans: Map<string, Entry>, table: Table | undefined, id: string) {
  if (!table?.comparable.games) return null;
  return bans.get(id)?.rate ?? 0;
}
export function byFrequency(a: Entry, b: Entry) {
  return (
    (b.rate ?? 0) - (a.rate ?? 0) ||
    (b.proof?.row.latest_game ?? "").localeCompare(a.proof?.row.latest_game ?? "") ||
    a.name.localeCompare(b.name)
  );
}
export function contested(ours: Map<string, Entry>, theirs: Map<string, Entry>) {
  return [...theirs.values()]
    .flatMap((b) => {
      const a = ours.get(b.id);
      return a
        ? [{ a, b, score: a.rate === null ? (b.rate ?? 0) : sharedPriority(a.rate, b.rate ?? 0) }]
        : [];
    })
    .sort((x, y) => y.score - x.score || byFrequency(x.b, y.b));
}
export type BanSort = { key: "pick" | "win" | "ban"; direction: "ascending" | "descending" };

export function pressure(picks: Map<string, Entry>, bans: Map<string, Entry>, sort?: BanSort) {
  const value = ({ pick, ban }: { pick: Entry; ban: Entry }) =>
    sort?.key === "ban" ? ban.rate : sort?.key === "win" ? pick.win : pick.rate;
  return [...picks.values()]
    .flatMap((pick) => {
      const ban = bans.get(pick.id);
      return ban ? [{ pick, ban, score: (pick.rate ?? 1) * (ban.rate ?? 0) }] : [];
    })
    .sort((x, y) => {
      if (sort) {
        const a = value(x);
        const b = value(y);
        if (a == null && b != null) return 1;
        if (b == null && a != null) return -1;
        if (a != null && b != null && a !== b) return sort.direction === "ascending" ? a - b : b - a;
      }
      return y.score - x.score || byFrequency(x.ban, y.ban);
    });
}
