// Ban study bridge. Reads one JSON state per stdin line and writes one ranking per stdout line.
// It runs the shared product engine, so Scouting, Draft and the study rank with identical code.
// Inputs stay in memory. Nothing is written to disk.
import { createInterface } from "node:readline";
import { pathToFileURL } from "node:url";
import { BAN_WEIGHTS, LEGACY_BAN_WEIGHTS, review } from "../apps/web/lib/draft-recommendations.ts";

const ROLES = ["TOP", "JUNGLE", "MID", "BOTTOM", "SUPPORT"];
export const PRESETS = { legacy: LEGACY_BAN_WEIGHTS, heuristic: BAN_WEIGHTS };

const table = (w, metric, group = null) => w?.tables.find((t) => t.metric === metric && t.group === group);

// Mirrors matchupPools in apps/web/lib/draft-pools.ts for observed windows. That module uses
// bundler-style imports that Node cannot resolve, and pool-builder tests cover the equivalence.
export function observedPool(scope) {
  const ids = new Set();
  const byRole = new Map();
  for (const row of table(scope, "pick")?.rows ?? []) if (row.champion_id && row.positive.games) ids.add(row.champion_id);
  for (const role of ROLES) {
    const members = new Set();
    for (const row of table(scope, "role_pool", role)?.rows ?? [])
      if (row.champion_id && row.positive.games) members.add(row.champion_id);
    byRole.set(role, members);
  }
  return { ids, byRole, teamId: scope?.team?.id, label: scope?.team?.name ?? "", source: "study" };
}

export function rank(input) {
  const names = new Map(input.names.map((id) => [id, { id, name: id }]));
  const pools = { us: observedPool(input.acting), them: observedPool(input.target) };
  const base = {
    actor: "us",
    kind: "Ban",
    pools,
    names,
    used: new Set(input.used),
    played: input.played,
    own: input.acting,
    rival: input.target,
    knownEdition: false,
  };
  const variants = { ...PRESETS, ...(input.variants ?? {}) };
  const rankings = {};
  let features = [];
  for (const [name, weights] of Object.entries(variants)) {
    const { options } = review({ ...base, weights });
    rankings[name] = options.map((o) => o.id);
    if (name === "heuristic")
      features = options.map((o) => ({
        id: o.id,
        group: o.group,
        terms: o.terms ?? null,
        factors: o.banFactors ?? null,
      }));
  }
  // Target perspective, used only to measure pick and ban overlap.
  const picks = review({ ...base, actor: "them", kind: "Pick", weights: undefined }).options.map((o) => o.id);
  return { key: input.key, rankings, features, target_picks: picks.slice(0, input.pick_k ?? 3) };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
  for await (const line of lines) {
    if (!line.trim()) continue;
    let result;
    try {
      result = rank(JSON.parse(line));
    } catch (error) {
      result = { error: String(error?.message ?? error).slice(0, 200) };
    }
    process.stdout.write(JSON.stringify(result) + "\n");
  }
}
