import { API_URL, GRID_CANONICAL } from "./api";

export type Name = { id: string; name: string };
export type Patch = string | null;
export type Team = Name & {
  acronym?: string | null;
  patches: { patch: Patch; games: number; latest: string | null }[];
};
export type Edition = {
  tier?: string | null;
  edition?: string | null;
  category: string;
  calendar_year: number;
  season: string;
  competition: string;
  teams: Team[];
  formats: string[];
};
export type Options = { origin: string; editions: Edition[]; champions: Name[] };
export type HistoryFilter = {
  category: string | null;
  calendar_year: number | null;
  competition: string | null;
  season: string | null;
};
export type LeagueScope = {
  competitions?: string[] | null;
  tier?: string | null;
  competition?: string | null;
  season?: string | null;
  calendar_year?: number | null;
  edition?: string | null;
};
export type Context = HistoryFilter & {
  own_scope?: LeagueScope | null;
  rival_scope?: LeagueScope | null;
  reference_patch?: string | null;
  rival_id: string;
  own_id: string | null;
  patches: Patch[] | null;
  date_from: string | null;
  date_to: string | null;
  format_label: string | null;
  history_side: string | null;
  rival_lineup: string[][] | null;
  own_lineup: string[][] | null;
};
export type Support = { games: number; series: number };
export type Outcome = {
  games: number;
  wins: number | null;
  outcomes: number;
  lower: number | null;
  upper: number | null;
};
export type Axis = {
  name: string;
  overall: number | null;
  victories: number | null;
  games: number;
  wins: number;
  highlighted: boolean;
};
export type Row = {
  partners?: { names: string[]; games: number }[] | null;
  latest_game?: string | null;
  member_slots?: number[][] | null;
  member_ban_games?: number | null;
  record?: Outcome | null;
  members?: string[];
  splits?: Record<string, Outcome>;
  weighted_rate?: number | null;
  selector: string;
  label: string;
  champion_id: string | null;
  role: string | null;
  player_id: string | null;
  positive: Support;
  partial: Support;
  players: string[];
  roles: string[];
  lineup_ids: string[];
  slots: number[] | null;
};
export type Table = {
  opposing_block?: string[];
  draft_indices?: number[];
  response_turns?: number[];
  opposing_turns?: number[];
  before?: boolean;
  replay?: { series: number; baseline_hits: number; recent_hits: number; use_recent: boolean } | null;
  metric: string;
  group: string | null;
  comparable: Support;
  rows: Row[];
  small_sample: boolean;
  partial_coverage: boolean;
};
export type DraftTurn = { champion: string | null; kind: "pick" | "ban"; side: "blue" | "red" | null };
export type BanHistory = {
  games: number;
  counts: Record<string, Record<string, Record<string, number>>>;
};
export type WindowData = {
  matchup_counts?: Record<string, Record<string, [number, number]>>;
  ban_history?: BanHistory | null;
  draft_results?: { side?: string | null; opponent: Name; won: boolean | null }[];
  drafts?: DraftTurn[][];
  lineup_choices?: Pick<Row, "label" | "latest_game" | "positive" | "lineup_ids">[];
  combined?: boolean;
  reference_patch?: string | null;
  axes?: Axis[];
  record?: Outcome | null;
  team: Name;
  patch: Patch;
  all_patches: boolean;
  candidate: Support;
  earliest: string | null;
  latest: string | null;
  tables: Table[];
  exclusions: Record<string, number>;
};
export type Report = {
  aggregate_only?: boolean;
  ban_b12?: boolean;
  ban_meta?: BanHistory | null;
  cost_limits?: [number, number] | null;
  standard_hybrid?: boolean;
  fearless_risk?: boolean;
  fearless_cost_limits?: [number, number] | null;
  urgency_weights?: [number, number, number, number, number] | null;
  origin: string;
  context: Context;
  stamp: string;
  combined?: WindowData[];
  windows: WindowData[];
};
export type Selection = { scope: WindowData; table: Table; row: Row };
export type Example = {
  draft: DraftTurn[];
  highlights: number[];
  opponent_id: string;
  won?: boolean | null;
  game_id: string;
  competition: string | null;
  season: string | null;
  patch: Patch;
  series_id: string;
  sequence_number: number;
  started_at: string | null;
  format_label: string | null;
  opponent: string;
  side: string | null;
  order: number | null;
  player: string | null;
  assigned_role: string | null;
  played_role: string | null;
  assignment_method: string | null;
  lineup_consistency: string | null;
};
export type Evidence = {
  turn_counts: { champion: string; counts: number[] }[];
  origin: string;
  total: Support;
  items: Example[];
  page_size: number;
};
export type Pool = Record<string, Name[]>;
export const roles = ["TOP", "JUNGLE", "MID", "BOTTOM", "SUPPORT"];
export const metricNames: Record<string, string> = {
  duo: "Duos",
  trio: "Trios",
  against: "Opponent picks",
  pick: "Picks",
  ban_made: "Bans made",
  ban_faced: "Bans received",
  first_team_pick: "Team opener",
  first_global_pick: "First overall",
  player_use: "Player picks",
  role_pool: "Assigned role",
  role_player: "Player pool",
  lineup: "Lineups",
  composition: "Compositions",
  response: "Pick block",
  head_to_head: "Direct meetings",
};
export const count = (s: Support) => `${s.games} ${s.games === 1 ? "game" : "games"} · ${s.series} series`;
export const tableOf = (w: WindowData, metric: string, group: string | null = null) =>
  w.tables.find((t) => t.metric === metric && t.group === group);

export function historyLabel(ctx: Context, scope: WindowData) {
  const local = scope.team.id === ctx.rival_id ? ctx.rival_scope : ctx.own_scope;
  return [
    local?.tier ?? ctx.category,
    local?.edition,
    local?.competitions?.join(", ") ?? local?.competition ?? ctx.competition ?? "All competitions",
    local?.season ?? ctx.season ?? "All seasons",
    ctx.calendar_year && String(ctx.calendar_year) !== ctx.season ? "Year " + ctx.calendar_year : null,
    scope.combined
      ? "Combined patches"
      : scope.all_patches
        ? "All patches"
        : "Patch " + (scope.patch ?? "unknown"),
  ]
    .filter(Boolean)
    .join(" · ");
}

export class DraftError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function readDraft<T extends { origin: string }>(
  route: string,
  body: string,
  signal: AbortSignal,
) {
  const prefix = GRID_CANONICAL ? "enrichment" : "demo";
  const response = await fetch(`${API_URL}/${prefix}/draft/v1/${route}`, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body,
    signal,
  });
  const result = await response.json().catch(() => null);
  if (!response.ok)
    throw new DraftError(
      response.status,
      typeof result?.detail === "string" ? result.detail : "Check the selected filters and try again.",
    );
  if (result?.origin !== (GRID_CANONICAL ? "real" : "synthetic")) {
    throw new DraftError(403, "Data mode mismatch. Reload the workspace.");
  }
  return result as T;
}

type Prefill = {
  team: string;
  competition_code?: string;
  season?: string;
  calendar_year?: string;
  patch: Patch;
};
let pending: Prefill | undefined;
export function rememberOpponent(team: string, game: Omit<Prefill, "team">) {
  pending = {
    team,
    competition_code: game.competition_code,
    season: game.season,
    calendar_year: game.calendar_year,
    patch: game.patch,
  };
}
export function opponentPrefill() {
  return pending;
}
export function clearPrefill() {
  pending = undefined;
}
