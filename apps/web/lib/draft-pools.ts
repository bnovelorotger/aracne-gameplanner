import { roles, tableOf, count, type Pool, type WindowData } from "./draft";
import type { Actor } from "./draft-simulation";

export type TeamPool = {
  teamId?: string;
  label: string;
  source: string;
  ids: Set<string>;
  byRole: Map<string, Set<string>>;
};
export type Pools = Record<Actor, TeamPool>;

function team(scope?: WindowData, manual?: Pool | null): TeamPool {
  const byRole = new Map<string, Set<string>>();
  const ids = new Set<string>();
  if (scope) {
    for (const row of tableOf(scope, "pick")?.rows ?? []) {
      if (row.champion_id && row.positive.games) ids.add(row.champion_id);
    }
  }
  for (const role of roles) {
    const members = new Set<string>();
    if (scope) {
      for (const row of tableOf(scope, "role_pool", role)?.rows ?? []) {
        if (row.champion_id && row.positive.games) members.add(row.champion_id);
      }
    } else {
      for (const c of manual?.[role] ?? []) {
        members.add(c.id);
        ids.add(c.id);
      }
    }
    byRole.set(role, members);
  }
  return {
    byRole,
    ids,
    teamId: scope?.team.id,
    label: scope?.team.name ?? (manual ? "Manual team" : "Our team"),
    source: scope
      ? count(tableOf(scope, "pick")!.comparable) + " · Observed picks"
      : manual
        ? "Manual pool"
        : "No pool provided",
  };
}

export function matchupPools(rival: WindowData, own?: WindowData, manual?: Pool | null): Pools {
  return { us: team(own, manual), them: team(rival) };
}
