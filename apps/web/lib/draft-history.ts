import type { Edition, LeagueScope, HistoryFilter, Patch, Team } from "./draft";

export const allHistory: HistoryFilter = {
  category: null,
  season: null,
  competition: null,
  calendar_year: null,
};

export function patchSelectionLabel(patches: Patch[] | null) {
  if (patches === null) return "All patches";
  if (patches.length > 3) return patches.length + " patches";
  return patches.map((patch) => patch ?? "Unknown patch").join(", ") || "Select a patch";
}

export function inScope(editions: Edition[], filters: HistoryFilter) {
  return editions.filter(
    (e) =>
      (filters.category === null || e.category === filters.category) &&
      (filters.season === null || e.season === filters.season) &&
      (filters.competition === null || e.competition === filters.competition) &&
      (filters.calendar_year === null || e.calendar_year === filters.calendar_year),
  );
}

// Each game has one edition. Merge menu counts by stable ID without mutating the source.
export function teamMenu(editions: Edition[]) {
  const teams = new Map<string, Team>();
  for (const e of editions)
    for (const t of e.teams) {
      const team = teams.get(t.id) ?? {
        id: t.id,
        name: t.name,
        acronym: t.acronym,
        patches: [] as Team["patches"],
      };
      for (const p of t.patches) {
        const same = team.patches.find((x) => x.patch === p.patch);
        if (!same) team.patches.push({ ...p });
        else {
          same.games += p.games;
          if (p.latest && (!same.latest || p.latest > same.latest)) same.latest = p.latest;
        }
      }
      teams.set(team.id, team);
    }
  for (const t of teams.values())
    t.patches.sort(
      (a, b) =>
        (b.latest ?? "").localeCompare(a.latest ?? "") ||
        String(b.patch).localeCompare(String(a.patch), undefined, { numeric: true }),
    );
  return [...teams.values()].sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
}

export function inLeague(editions: Edition[], league?: LeagueScope | null) {
  return editions.filter(
    (e) =>
      (!league?.tier || league.tier === e.tier) &&
      (!league?.competition || league.competition === e.competition) &&
      (!league?.competitions || league.competitions.includes(e.competition)) &&
      (!league?.season || league.season === e.season) &&
      (!league?.calendar_year || league.calendar_year === e.calendar_year) &&
      (!league?.edition || league.edition === e.edition),
  );
}

export function latestCompetition(
  editions: Edition[],
  id: string | null,
  league?: LeagueScope | null,
): LeagueScope | null {
  let last = -Infinity,
    scope: LeagueScope | null = null;
  for (const e of editions) {
    for (const p of e.teams.find((t) => t.id === id)?.patches ?? []) {
      const time = p.latest ? Date.parse(p.latest) : NaN;
      if (time > last) {
        last = time;
        scope = {
          tier: league?.tier,
          competition: e.competition,
          edition: e.edition,
          season: e.season,
          calendar_year: e.calendar_year,
        };
      }
    }
  }
  return scope;
}

export function leagueLabel(scope?: LeagueScope | null) {
  return [
    ...new Set(
      [scope?.tier, scope?.competitions?.join(", ") ?? scope?.competition ?? "All competitions", scope?.edition, scope?.season].filter(Boolean),
    ),
  ].join(" · ");
}

function compactName(value: string) {
  return value
    .normalize("NFD")
    .toLowerCase()
    .replace(/\p{M}/gu, "")
    .replace(/[^\p{L}\p{N}]/gu, "");
}
export function searchTeams(teams: Team[], term: string) {
  const key = compactName(term);
  if (!key) return term ? [] : teams;
  return teams
    .map((team) => {
      const name = compactName(team.name);
      const tokens = team.name.match(/\p{L}+|\d+/gu) ?? [];
      const initials = compactName(tokens.map((t) => (/^\d/.test(t) ? t : t[0])).join(""));
      const alias = compactName(team.acronym ?? "");
      const rank =
        name === key
          ? 0
          : alias === key
            ? 1
            : name.startsWith(key)
              ? 2
              : initials.startsWith(key) || alias.startsWith(key)
                ? 3
                : name.includes(key)
                  ? 4
                  : 5;
      return { team, rank };
    })
    .filter((x) => x.rank < 5)
    .sort((a, b) => a.rank - b.rank)
    .map((x) => x.team);
}

export function toggleLineup(selected: string[][] | null, ids: string[]) {
  const rest = selected?.filter(group => JSON.stringify(group) !== JSON.stringify(ids));
  if (rest && rest.length !== selected?.length) return rest.length ? rest : null;
  return [...(selected ?? []), ids];
}
