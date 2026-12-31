import { roles, tableOf, type WindowData, type Selection } from "@/lib/draft";
import type { Actor } from "@/lib/draft-simulation";
import type { Pools } from "@/lib/draft-pools";
export function championStats(scope?: WindowData) {
  const picks = scope && tableOf(scope, "pick"),
    bans = scope && tableOf(scope, "ban_faced");
  const index = (table?: typeof picks) => new Map(table?.rows.map((r) => [r.champion_id, r]));
  const picked = index(picks),
    banned = index(bans);
  return (id: string) => {
    const pick = picked.get(id),
      ban = banned.get(id),
      rec = pick?.record;
    return {
      pick: picks?.comparable.games ? (pick?.positive.games ?? 0) / picks.comparable.games : null,
      win: rec?.outcomes && rec.wins != null ? rec.wins / rec.outcomes : null,
      ban: bans?.comparable.games ? (ban?.positive.games ?? 0) / bans.comparable.games : null,
      evidence: scope && picks && pick?.positive.games ? { scope, table: picks, row: pick } : null,
      received: scope && bans && ban?.positive.games ? { scope, table: bans, row: ban } : null,
    };
  };
}

export function Sample({
  actor,
  pools,
  stats,
  inspect,
}: {
  actor: Actor;
  pools: Pools;
  stats: ReturnType<ReturnType<typeof championStats>>;
  inspect: (s: Selection) => void;
}) {
  const rate = (v: number | null) => (v == null ? "—" : Math.round(v * 1000) / 10 + "%");
  const item = (label: string, v: number | null, proof?: Selection | null) =>
    proof ? (
      <button
        title={
          pools[actor].label +
          " · " +
          label +
          " · " +
          proof.row.positive.games +
          "/" +
          proof.table.comparable.games +
          " games · " +
          proof.row.positive.series +
          "/" +
          proof.table.comparable.series +
          " series · Open evidence"
        }
        onClick={() => inspect(proof)}
      >
        {rate(v)}
      </button>
    ) : (
      <span>{rate(v)}</span>
    );
  return (
    <div className="dw-rates">
      <strong title={pools[actor].label}>{pools[actor].label}</strong>
      <span>{stats.evidence?.row.positive.games ?? (stats.pick === 0 ? 0 : "—")}</span>
      <span>{stats.evidence?.row.positive.series ?? (stats.pick === 0 ? 0 : "—")}</span>
      {item("Picks", stats.pick, stats.evidence)}
      {item("Wins", stats.win)}
      {item("Bans received", stats.ban, stats.received)}
    </div>
  );
}
export function BoardRole({ id, pools, actor }: { id: string; pools: Pools; actor: Actor }) {
  const lanes = roles.filter((r) => pools[actor].byRole.get(r)?.has(id));
  return lanes.length ? (
    <small title={lanes.join(" / ")}>{lanes.length > 1 ? "Flex · " + lanes.length : lanes[0]}</small>
  ) : null;
}
