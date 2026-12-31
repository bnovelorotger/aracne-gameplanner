export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
export const GRID_PILOT = process.env.NEXT_PUBLIC_NEXUS_DATA_MODE === "grid-match-pilot";
export const GRID_CANONICAL = process.env.NEXT_PUBLIC_NEXUS_DATA_MODE === "grid-canonical-history";
export const GRID_HISTORICAL = GRID_CANONICAL || process.env.NEXT_PUBLIC_NEXUS_DATA_MODE === "grid-historical-enrichment";
export const GRID_ENRICHMENT_PILOT = GRID_HISTORICAL
  || process.env.NEXT_PUBLIC_NEXUS_DATA_MODE === "grid-enrichment-pilot";
export const GRID_CATALOG_DEMO = process.env.NEXT_PUBLIC_NEXUS_DATA_MODE === "grid-catalog-demo";
export const GRID_CATALOG = GRID_CATALOG_DEMO || process.env.NEXT_PUBLIC_NEXUS_DATA_MODE === "grid-catalog";
export const GRID_DATA = GRID_PILOT || GRID_CATALOG || GRID_ENRICHMENT_PILOT;
export const DATA_ORIGIN = GRID_DATA ? "real" : "synthetic";

export type Team = {
  id: string; name: string; acronym: string | null; won: boolean | null; side: string | null;
  score?: number | null; stats?: Record<string, number | null> | null;
};
export type Match = {
  id: string; external_id: string; sequence_number: number; started_at: string | null;
  duration_seconds: number | null; patch: string | null; status: string; data_origin: "synthetic" | "real";
  tournament: {id: string; name: string; region: string | null};
  series: {id: string; external_id: string; best_of: number | null; score: Array<number | null>};
  teams: Team[]; winner_team_id: string | null;
};
export type MatchPage = {
  items: Match[]; page: number; page_size: number; total: number; total_pages: number;
  filter_coverage?: {candidate_games: number; evaluable_games: number; unknown_games: number} | null;
};
export type Filters = {
  teams: string[];
  players: string[];
  competitions: string[];
  champions: string[];
  patches: string[];
  data_origins: string[];
  series_results: string[];
};

const utcDateTime = new Intl.DateTimeFormat("en-GB", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
});

export function formatUtc(timestamp: string | null, fallback = "Date unavailable") {
  return timestamp ? `${utcDateTime.format(new Date(timestamp))} UTC` : fallback;
}

export async function fetchApi<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, { signal, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `API returned ${response.status}.`);
  }
  return response.json();
}

export function duration(seconds: number | null) {
  if (seconds === null) return "Not available";
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

export function matchTeams(match: Match) {
  return [...match.teams].sort((a, b) => Number(Boolean(b.won)) - Number(Boolean(a.won)));
}

