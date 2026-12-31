type Identity = { id: string; name: string; competition?: string; year?: number };
export type Badge = {
  name: string;
  image: string;
  light: boolean;
  appearances?: { competition: string; year: number; source: string }[];
};

function key(name: string) {
  return name
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]/gu, "");
}

// A shared name needs independent competition and year evidence, unique within that scope.
function recordIdentity(index: Map<string, string | null>, k: string, id: string) {
  index.set(k, index.has(k) && index.get(k) !== id ? null : id);
}
function scope(k: string, competition: string, year: number) {
  return JSON.stringify([k, competition, year]);
}
export function bindBadges(origin: string, teams: Identity[], badges: Badge[]) {
  const result = new Map<string, Badge>();
  if (origin !== "real") return result;
  const ids = new Map<string, string | null>();
  const scoped = new Map<string, string | null>();
  const names = new Map<string, string | null>();
  const catalog = new Map<string, Badge | null>();
  for (const badge of badges) {
    const k = key(badge.name);
    catalog.set(k, catalog.has(k) ? null : badge);
  }
  for (const { id, name, competition, year } of teams) {
    const k = key(name);
    recordIdentity(ids, k, id);
    if (competition && year) recordIdentity(scoped, scope(k, competition, year), id);
    names.set(id, names.has(id) && names.get(id) !== k ? null : k);
  }
  for (const [id, k] of names) {
    const badge = k && catalog.get(k);
    if (!badge) continue;
    const verified =
      ids.get(k) === id ||
      (Array.isArray(badge.appearances) &&
        badge.appearances.some(
          (a) =>
            a?.source?.startsWith("https://lolesports.com/") &&
            scoped.get(scope(k, a.competition, a.year)) === id,
        ));
    if (verified && /^data:image\/png;base64,[A-Za-z0-9+/]+=*$/.test(badge.image)) result.set(id, badge);
  }
  return result;
}
