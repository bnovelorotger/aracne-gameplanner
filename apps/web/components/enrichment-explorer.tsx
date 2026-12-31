"use client";

import { useState } from "react";
import Link from "next/link";
import { rememberOpponent } from "@/lib/draft";
import { duration, formatUtc, GRID_CANONICAL, GRID_HISTORICAL } from "@/lib/api";
import { useApi } from "@/lib/use-api";

type Option = { id: string; name: string };
type RoleCoverage = { calendar_year: number; participations: number; resolved: number; assigned?: number };
type Options = {
  teams: Option[]; champions: Option[]; formats: string[]; players?: Option[];
  played_champions?: Option[]; patches?: string[]; objective_types?: string[];
  facets?: Record<string, Option[]>; evaluated_games?: number;
};
type Context = {
  competition_code?: string; calendar_year?: string;
  scope?: string; season?: string; competition_name?: string; region?: string; subregion?: string;
  tier?: string; category?: string; split?: string; edition?: string; phase?: string; stage_group?: string; round?: string;
};
type Game = Context & {
  id: string; series_id: string; sequence_number: number; competition: string; patch: string | null;
  started_at: string | null; format_label: string | null; duration_seconds: number | null;
  teams?: { name: string; team_id: string; side: string | null; won: boolean | null }[];
};
type Page = {
  items: Game[]; page: number; page_size: number; total: number;
  catalog_games?: number; enriched_games?: number; evaluable_games?: number;
  games_by_enrichment_group?: Record<string, number>;
  coverage_by_calendar_year?: { calendar_year: string; games: number; draft: number; performance: number; objectives: number }[];
};
type Detail = {
  draft: { action_type: string; champion: string | null; team: string; original_sequence: string | null;
    final_player?: string; final_played_role?: string | null; final_assigned_role?: string | null }[];
  performance: {
    team: string; side: string | null; damage_dealt: number | null; damage_taken: number | null;
    total_money_earned: number | null; net_worth: number | null; vision_score: number | null;
    kills: number | null; deaths: number | null;
  }[];
  player_performance: {
    team: string; handle: string; champion?: string | null; damage_dealt: number | null; total_money_earned: number | null;
    vision_score: number | null; damage_share_pct: number | null;
    kills: number | null; deaths: number | null; assists_given: number | null; experience_points: number | null;
    kda: number | null; kill_participation_pct: number | null; gold_share_pct: number | null;
    gold_per_minute: number | null; damage_per_minute: number | null; vision_per_minute: number | null;
    damage_per_money: number | null;
  }[];
  lineup?: {team: string; handle: string; champion: string | null; played_role?: string | null;
    role_status?: string; role_evidence?: string | null; assigned_role?: string | null;
    assignment_status?: string; assignment_method?: string | null; lineup_consistency?: string | null}[];
  metric_version: string;
  objectives: {
    team: string; provider_type: string; completion_count: number | null; count_status: string;
  }[];
  hierarchy: { parent_name: string | null; parent_type: string | null }[];
  provenance: { group_name: string; number: number; observed_at: string; query_version: string }[];
  coverage: { path: string; status: string; row_count: number }[];
  context?: Game;
};
type Series = Context & {
  provider_stage: string; format_label: string | null; team_one_score: number | null; team_two_score: number | null;
  games_with_known_winner: number; games_in_scope: number;
  stage_evidence?: {ancestors: {parent_name: string | null}[]; observed_at: string} | null;
  teams: { id: string; name: string; score_advantage: number | null; observed_wins: number | null }[];
  games: { id: string; sequence_number: number; winner_team_id: string | null; draft_actions: number | null }[];
};

const controls = [
  ["team_id", "Team", "teams"],
  ["opponent_id", "Opponent", "teams"],
  ["player_id", "Player", "players"],
  ["champion_id", "Champion played", "played_champions"],
  ["pick", "Team pick", "champions"],
  ["ban", "Team ban", "champions"],
  ["opponent_pick", "Opponent pick", "champions"],
  ["opponent_ban", "Opponent ban", "champions"],
] as const;
const contextControls = [
  ["scope", "Competition scope"], ["region", "Region"], ["subregion", "Subregion"], ["tier", "Competitive tier"],
  ["category", "Category"], ["competition_code", "Competition"], ["calendar_year", "Calendar year"],
  ["season", "Competitive season"],
  ["split", "Split"], ["edition", "Edition"], ["phase", "Phase"], ["stage_group", "Group"], ["round", "Round"],
] as const;
const stats = [
  ["min_team_damage", "Minimum team damage", "1"],
  ["min_player_gold", "Minimum individual earned gold", "1"],
  ["min_player_dpm", "Minimum player damage per minute", "any"],
  ["min_vision", "Minimum team vision score", "any"],
] as const;
const rangeOptions = {
  game: [
    ["duration_seconds", "Duration (seconds)"], ["total_kills", "Total kills"],
    ["absolute_gold_difference", "Absolute final gold difference"], ["absolute_kill_difference", "Absolute kill difference"],
    ["absolute_tower_difference", "Absolute tower difference"], ["absolute_dragon_difference", "Absolute dragon difference"],
  ],
  team: [
    ["total_money_earned", "Earned gold"], ["net_worth", "Net worth"], ["kills", "Kills"], ["deaths", "Deaths"],
    ["damage_dealt", "Damage dealt"], ["vision_score", "Vision score"], ["towers", "Towers"], ["dragons", "Dragons"],
  ],
  player: [
    ["kills", "Kills"], ["deaths", "Deaths"], ["assists_given", "Assists"], ["total_money_earned", "Earned gold"],
    ["damage_dealt", "Damage dealt"], ["vision_score", "Vision score"], ["experience_points", "Experience"],
    ["kda", "KDA"], ["kill_participation_pct", "Kill participation (%)"], ["gold_share_pct", "Gold share (%)"],
    ["damage_share_pct", "Damage share (%)"], ["gold_per_minute", "Gold per minute"],
    ["damage_per_minute", "Damage per minute"], ["vision_per_minute", "Vision per minute"],
    ["damage_per_money", "Damage per earned gold"],
  ],
} as const;
const number = (value: number | null) => value === null ? "Unknown" : value.toLocaleString("en-GB");
const input = "mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-2 text-sm text-slate-100";
const playedRoles = [["TOP", "Top"], ["JUNGLE", "Jungle"], ["MID", "Mid"], ["BOTTOM", "Bottom"], ["SUPPORT", "Support"]] as const;
const roleEvidence = {provider_observed: "Provider observed", external_verified: "External verified", inferred_validated: "Validated inference"};
const assignmentMethods = {GRID_PROFILE_PROPAGATION: "GRID profile", LINEUP_REMAINING_ROLE: "Remaining lineup role"};
const roleStatus = { ambiguous: "Role ambiguous", conflict: "Role conflict", not_applicable: "Role not applicable" };

function stageText(context: Context) {
  return [...new Set([context.scope === "international" ? "International" : context.region,
    context.subregion, context.tier, context.split, context.phase, context.stage_group, context.round])]
    .filter(value => value && value !== "Unknown" && value !== "Not applicable").join(" · ");
}

function SearchableChoice({label, name, options}: {label:string; name:string; options:Option[]}) {
  const [term, setTerm] = useState("");
  const [selected, choose] = useState("");
  const matches = options.filter(o => o.name.toLowerCase().includes(term.trim().toLowerCase()));
  return <div className="min-w-0 text-sm">
    <label>{label}
      <input type="search" aria-label={`Find ${label.toLowerCase()}`} className={input}
        placeholder={`Search ${options.length.toLocaleString("en-GB")} names`} value={term}
        onChange={event => {setTerm(event.target.value); choose("");}}/>
    </label>
    <select name={name} aria-label={label} className={input} required={!!term.trim()}
      value={term.trim() && matches.length===1 ? matches[0].id : selected}
      onChange={event => {choose(event.target.value); setTerm("");}}>
      <option value="">{term.trim() ? (matches.length ? `Select · ${matches.length} matches` : "No matching names") : `All · ${options.length.toLocaleString("en-GB")}`}</option>
      {matches.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
    </select>
  </div>;
}

export default function EnrichmentExplorer() {
  const [facets, setFacets] = useState<Record<string, string[]>>({});
  const selection = new URLSearchParams(Object.entries(facets).flatMap(([key, values]) =>
    values.map(value => [`ctx_${key}`, value])));
  const options = useApi<Options>("/enrichment/filters");
  const roles = useApi<RoleCoverage[]>(GRID_CANONICAL ? "/enrichment/role-coverage" : null);
  const scopedOptions = useApi<Options>(selection.size ? `/enrichment/filters?${selection}` : null);
  const [query, setQuery] = useState("");
  const [roleAvailability, setRoleAvailability] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string>();
  const [selectedSeries, setSelectedSeries] = useState<string>();
  const [formKey, setFormKey] = useState(0);
  const result = useApi<Page>(`/enrichment/matches?page=${page}&${query}`);
  const choices = options.status === "success" ? options.data : undefined;
  const scopedChoices = selection.size
    ? scopedOptions.status === "success" ? scopedOptions.data : undefined
    : choices;
  return (
    <div className="space-y-5 p-4 sm:p-8">
      <header>
        <h1 className="text-3xl font-semibold">Match Explorer</h1>
        <p className="mt-1 text-slate-400">
          {GRID_CANONICAL ? "Private canonical history · Real data" : GRID_HISTORICAL
            ? "Private historical enrichment · Real data" : "Private historical enrichment pilot · Real data"}
        </p>
      </header>
      {options.status === "loading" && <div role="status" className="panel rounded-xl p-5 text-cyan-200">
        Loading teams, players, champions and competition filters…
      </div>}
      {options.status === "error" && <div role="alert" className="panel rounded-xl p-5">
        Filters unavailable · {options.message} <button type="button" className="text-cyan-200 underline" onClick={()=>window.location.reload()}>Retry</button>
      </div>}
      {choices && <form key={formKey} className="panel grid min-w-0 gap-3 rounded-xl p-4 sm:grid-cols-2 lg:grid-cols-4" onSubmit={event => {
        event.preventDefault();
        const values = new URLSearchParams(selection);
        for (const [key, value] of new FormData(event.currentTarget).entries()) {
          if (typeof value === "string" && value.trim()) values.append(key, value);
        }
        setSelected(undefined);
        setSelectedSeries(undefined);
        setPage(1);
        setQuery(values.toString());
      }}>
        <div className="flex flex-wrap items-center justify-between gap-3 sm:col-span-2 lg:col-span-4">
          <div><h2 className="font-semibold">Explore matches</h2>
          <p className="text-sm text-slate-400">{choices.teams.length} teams · {choices.champions.length} champions
            {choices.players && ` · ${choices.players.length.toLocaleString("en-GB")} players`}</p></div>
          <div className="flex gap-2">
            <button type="button" className="rounded border border-slate-700 px-4 py-2" onClick={() => {
              setFacets({}); setQuery(""); setPage(1); setSelected(undefined); setSelectedSeries(undefined);
              setRoleAvailability(""); setFormKey(current => current + 1);
            }}>Reset filters</button>
            <button type="submit" className="rounded bg-cyan-300 px-4 py-2 font-semibold text-slate-950">Search</button>
          </div>
        </div>
        {controls.slice(0,GRID_HISTORICAL?4:1).map(([name,label,key]) =>
          <SearchableChoice key={name} name={name} label={label} options={choices[key]??[]}/>)}
        {GRID_HISTORICAL && <fieldset className="grid min-w-0 gap-3 sm:col-span-2 sm:grid-cols-2 lg:col-span-4 lg:grid-cols-4">
          <legend className="mb-2 font-semibold">Competitive context</legend>
          <p className="text-sm text-slate-400 sm:col-span-2 lg:col-span-4">Empty lists include all values. Use Ctrl or ⌘ for multiple selections.</p>
          {contextControls.map(([key, label]) => {
            const available = scopedChoices?.facets?.[key] ?? choices?.facets?.[key] ?? [];
            const selectedValues = facets[key] ?? [];
            const invalid = scopedChoices?.facets ? selectedValues.filter(value => !available.some(option => option.id === value)) : [];
            const multiple = ["region", "competition_code", "calendar_year", "season"].includes(key);
            return <label key={key} className="text-sm">{label}
              <select aria-label={label} multiple={multiple} size={multiple ? 3 : undefined} className={input}
                value={multiple ? selectedValues : selectedValues[0] ?? ""}
                onChange={event => {
                  const values = Array.from(event.currentTarget.selectedOptions, option => option.value).filter(Boolean);
                  setFacets(current => ({...current, [key]: values}));
                }}>
                {!multiple && <option value="">{available.length ? `All · ${available.length}` : "No matching options"}</option>}
                {available.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
                {selectedValues.filter(value => !available.some(option => option.id === value))
                  .map(value => <option key={value} value={value}>{value}{invalid.includes(value) ? " (incompatible)" : ""}</option>)}
              </select>
              {!!invalid.length && <span className="text-amber-200">Incompatible with the other selections.</span>}
            </label>;
          })}
          {selection.size > 0 && scopedOptions.status==="loading" && <p role="status" className="text-cyan-200">Updating competition filters…</p>}
          {scopedChoices?.evaluated_games !== undefined &&
            <p className="text-sm text-slate-400">Competitive cohort · {scopedChoices.evaluated_games} games</p>}
        </fieldset>}
        {controls.slice(4).filter(([key]) => GRID_HISTORICAL || ["pick", "ban", "opponent_ban"].includes(key))
          .map(([key, label, values]) => <label key={key} className="text-sm">{label}
          <select name={key} className={input}>
            <option value="">All · {choices[values]?.length ?? "—"}</option>
            {choices?.[values]?.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
          </select>
        </label>)}
        <label className="text-sm">Series format
          <select name="format_label" className={input}>
            <option value="">All formats</option>
            {choices?.formats.map(format => <option key={format}>{format}</option>)}
          </select>
        </label>
        {GRID_HISTORICAL && <>
          {GRID_CANONICAL && <fieldset className="space-y-2 sm:col-span-2 lg:col-span-4">
            <legend className="mb-1 font-semibold">Assigned roles</legend>
            <p className="text-sm text-slate-400">Assignments use dated GRID profiles and, for eligible lineups, the one remaining role.
              Confirmed played roles are recorded separately.</p>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {[["assigned_role", "Assigned role"], ["assigned_opponent_role", "Opponent assigned role"]].map(([name, label]) =>
                <label key={name} className="text-sm">{label}
                  <select aria-label={label} name={name} className={input}
                    disabled={name === "assigned_role" && roleAvailability === "false"}>
                    <option value="">All</option>
                    {playedRoles.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
                  </select>
                </label>
              )}
              <label className="text-sm">Assignment method<select aria-label="Assignment method" name="assignment_method" className={input}
                disabled={roleAvailability === "false"}>
                <option value="">All</option>
                {Object.entries(assignmentMethods).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select></label>
              <label className="text-sm">Assignment availability<select aria-label="Assignment availability" name="assignment_available" className={input}
                value={roleAvailability} onChange={event => setRoleAvailability(event.target.value)}>
                <option value="">All</option><option value="true">Assigned</option><option value="false">Unknown</option>
              </select></label>
              <label className="text-sm">Lineup consistency<select aria-label="Lineup consistency" name="lineup_consistency" className={input}>
                <option value="">All</option><option value="complete">Complete and distinct</option>
                <option value="conflict">Conflict</option><option value="incomplete">Incomplete</option>
                <option value="unresolved">Unresolved</option>
              </select></label>
            </div>
            {roles.status === "success" && <p className="text-sm text-slate-400">
              Assigned roles in the catalog · {roles.data.map(row => `${row.calendar_year} ${(row.assigned ?? 0).toLocaleString("en-GB")}/${row.participations.toLocaleString("en-GB")}`).join(" · ")}
            </p>}
            <details className="text-sm">
              <summary>Confirmed played roles</summary>
              <div className="mt-2 grid gap-2 sm:grid-cols-2">
                <label>Played role<select aria-label="Played role" name="played_role" className={input}>
                  <option value="">All</option>
                  {playedRoles.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
                </select></label>
                <label>Role evidence<select aria-label="Role evidence" name="role_evidence" className={input}>
                  <option value="">All</option>
                  {Object.entries(roleEvidence).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select></label>
              </div>
            </details>
          </fieldset>}
          <label className="text-sm">Patch<select name="patch" className={input}><option value="">All patches</option>
            {choices?.patches?.map(value => <option key={value}>{value}</option>)}</select></label>
          <label className="text-sm">From UTC date<input name="date_from" type="date" className={input} /></label>
          <label className="text-sm">To UTC date<input name="date_to" type="date" className={input} /></label>
          <label className="text-sm">Team side<select name="side" className={input}><option value="">All</option>
            <option value="blue">Blue</option><option value="red">Red</option></select></label>
          <label className="text-sm">Result condition<select name="result_condition" className={input}>
            <option value="">All</option><option value="winner_less_gold">Winner earned less gold</option>
            <option value="loser_more_towers">Loser destroyed more towers</option></select></label>
          <label className="text-sm">Objective type<select name="objective" className={input}><option value="">All</option>
            {choices?.objective_types?.map(value => <option key={value}>{value}</option>)}</select></label>
          <label className="text-sm">Minimum objective count<input name="min_objective" type="number" min={0} className={input} /></label>
          <label className="text-sm">Pick sequence<input name="draft_order" type="number" min={0} max={999} className={input} /></label>
          <label className="text-sm">Ban sequence<input name="ban_order" type="number" min={0} max={999} className={input} /></label>
          <label className="text-sm">Played composition
            <select name="composition" className={input} multiple size={3}>
              {choices?.played_champions?.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
            </select>
          </label>
          {(["pick_more", "ban_more"] as const).map(key => <label key={key} className="text-sm">
            {key === "pick_more" ? "Additional team picks" : "Additional team bans"}
            <select name={key} className={input} multiple size={3}>
              {choices?.champions.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
            </select>
          </label>)}
          <label className="text-sm">Sort<select name="sort" className={input}>
            <option value="date">Date</option><option value="duration">Duration</option><option value="competition">Competition</option>
          </select></label>
          <label className="text-sm">Order<select name="order" className={input}><option value="desc">Descending</option>
            <option value="asc">Ascending</option></select></label>
          <label className="flex min-h-11 items-center gap-2 text-sm"><input name="loser_only" value="true" type="checkbox" className="h-5 w-5" />
            Apply conditions to the losing team
          </label>
          <details className="sm:col-span-2 lg:col-span-4">
            <summary>Game, team and player metric ranges</summary>
            <div className="mt-2 grid gap-3 lg:grid-cols-3">
              {(["game", "team", "player"] as const).map(grain => <MetricRangeFields key={grain} grain={grain} />)}
            </div>
          </details>
        </>}
        {stats.filter(([key]) => GRID_HISTORICAL || key !== "min_player_dpm").map(([key, label, step]) => <label key={key} className="text-sm">{label}
          <input name={key} type="number" min={0} step={step} className={input} />
        </label>)}
        <label className="flex min-h-11 items-center gap-2 text-sm"><input name="winner_only" value="true" type="checkbox" className="h-5 w-5" />
          Apply conditions to the winning team
        </label>
        <button type="submit" className="rounded bg-cyan-300 px-4 py-2 font-semibold text-slate-950">Apply filters</button>
      </form>}
      {selection.size > 0 && scopedOptions.status === "error" && <p role="alert">{scopedOptions.message}</p>}
      <div className="grid gap-5 lg:grid-cols-2">
        <section className="panel space-y-3 rounded-xl p-4" aria-label="Enriched results">
          {result.status === "loading" && <p role="status">Loading matches…</p>}
          {result.status === "error" && <p role="alert">{result.message}</p>}
          {result.status === "success" && <>
            <p role="status">{result.data.total} matching games</p>
            {result.data.evaluable_games !== undefined && <>
              <p className="text-sm text-slate-400">
                Frozen catalog · {result.data.catalog_games?.toLocaleString("en-GB")} games
                {" · "}Enriched scope · {result.data.enriched_games} games
                {" · "}Evaluable for the applied search · {result.data.evaluable_games} games
              </p>
              {result.data.games_by_enrichment_group && <p className="text-sm text-slate-400">
                Draft · {(result.data.games_by_enrichment_group.draft ?? 0).toLocaleString("en-GB")}
                {" · "}Final performance · {(result.data.games_by_enrichment_group.performance ?? 0).toLocaleString("en-GB")}
                {" · "}Objectives · {(result.data.games_by_enrichment_group.objectives ?? 0).toLocaleString("en-GB")}
              </p>}
              {!!result.data.coverage_by_calendar_year?.length && <details className="text-sm text-slate-400">
                <summary>Revision coverage by calendar year</summary>
                <ul className="mt-2 space-y-1">
                  {result.data.coverage_by_calendar_year.map(year =>
                    <li key={year.calendar_year}>
                      {year.calendar_year} · {year.games.toLocaleString("en-GB")} games
                      {" · "}Draft {year.draft} · Performance {year.performance} · Objectives {year.objectives}
                    </li>
                  )}
                </ul>
              </details>}
              {result.data.total === 0 && <p className="text-sm text-slate-400">
                {result.data.evaluable_games === 0
                  ? "No games in this scope have comparable evidence for these conditions."
                  : "No matches among games with comparable evidence."}
              </p>}
            </>}
            <ul className="divide-y divide-slate-800">
              {result.data.items.map(game => <li key={game.id}>
                <button type="button" onClick={() => {setSelected(game.id); setSelectedSeries(undefined);}} aria-pressed={game.id === selected}
                  className="w-full rounded py-3 text-left hover:text-cyan-200 aria-pressed:text-cyan-300">
                  {game.competition_name ?? game.competition}{game.season && game.season !== "Unknown" ? ` ${game.season}` : ""} · Game {game.sequence_number}
                  {game.teams && <span className="block text-sm">{game.teams.map(team =>
                    `${team.name}${team.side ? ` (${team.side})` : ""}${team.won ? " · won" : ""}`).join(" vs ")}</span>}
                  <span className="block text-xs text-slate-400">{stageText(game)}
                    {game.format_label ? ` · ${game.format_label}` : ""}</span>
                  <span className="block text-xs text-slate-400">{formatUtc(game.started_at)} · Patch {game.patch ?? "unknown"} · {duration(game.duration_seconds)}</span>
                </button>
              </li>)}
            </ul>
            <nav aria-label="Results pages" className="flex items-center gap-4">
              <button type="button" disabled={page === 1} onClick={() => setPage(page - 1)} className="min-h-11 rounded px-3 disabled:opacity-40">Previous</button>
              <span>Page {page}</span>
              <button type="button" disabled={page * result.data.page_size >= result.data.total}
                onClick={() => setPage(page + 1)} className="min-h-11 rounded px-3 disabled:opacity-40">Next</button>
            </nav>
          </>}
        </section>
        {selectedSeries ? <SeriesPanel id={selectedSeries} openGame={id => {setSelected(id); setSelectedSeries(undefined);}} />
          : selected ? <PilotDetail id={selected} openSeries={setSelectedSeries} /> :
            <p className="p-4 text-slate-400">Select a game to inspect its draft, statistics and provenance.</p>}
      </div>
    </div>
  );
}

function MetricRangeFields({grain}: {grain: keyof typeof rangeOptions}) {
  const [metric, setMetric] = useState("");
  return <fieldset className="grid gap-2 rounded border border-slate-700 p-3 text-sm">
    <legend className="capitalize">{grain} metric</legend>
    <label>Metric
      <select aria-label={`${grain} metric`} name={`${grain}_metric`} value={metric}
        onChange={event => setMetric(event.target.value)} className={input}>
        <option value="">Select a metric</option>
        {rangeOptions[grain].map(([value,label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </label>
    <div className="grid grid-cols-2 gap-2">
      {(["min","max"] as const).map(bound => <label key={bound}>{bound === "min" ? "Minimum" : "Maximum"}
        <input aria-label={`${grain} ${bound === "min" ? "minimum" : "maximum"}`} name={`${grain}_${bound}`}
          type="number" step="any" min={0} max={2147483647} disabled={!metric} className={input} />
      </label>)}
    </div>
  </fieldset>;
}

export function PilotDetail({ id, openSeries, preparing = false }: { id: string; openSeries: (id: string) => void; preparing?: boolean }) {
  const result = useApi<Detail>(`/enrichment/matches/${encodeURIComponent(id)}`);
  if (result.status === "error") return <p role="alert">{result.message}</p>;
  if (result.status === "loading") return <p role="status">Loading game detail…</p>;
  const data = result.data;
  return <section className="panel space-y-5 rounded-xl p-4" aria-label="Enriched game detail">
    <div><h2 className="text-xl font-semibold">Game detail</h2>
      {data.context && <div>
        <p>{data.context.competition_name ?? data.context.competition} · {stageText(data.context)}</p>
        <p className="text-sm text-slate-400">
          Game {data.context.sequence_number} · {formatUtc(data.context.started_at)}
          {" · "}Patch {data.context.patch ?? "unknown"} · {duration(data.context.duration_seconds)}
        </p>
        {!!data.context.teams?.length && <ul className="mt-1 text-sm">
          {data.context.teams.map(team => <li key={team.team_id}>
            {team.name} · {team.side ?? "Side unknown"} · {team.won === null ? "Result unknown" : team.won ? "Won" : "Lost"}
            {GRID_CANONICAL && !preparing && <Link className="ml-2 inline-block py-2 text-cyan-300"
              href="/draft/preparation" onClick={() => rememberOpponent(team.team_id, data.context!)}>
              Prepare against {team.name} →
            </Link>}
          </li>)}
        </ul>}
        <button type="button" className="mt-2 text-cyan-300" onClick={() => openSeries(data.context!.series_id)}>View series</button>
      </div>}
      {!!data.hierarchy.length && <p className="text-sm text-slate-400">
        {data.hierarchy.map(edge => edge.parent_name ?? "Ancestor name unknown").join(" · ")}
      </p>}
    </div>
    {data.lineup && <details>
      <summary>Observed lineups</summary>
      <ul className="mt-2 space-y-1 text-sm">
        {data.lineup.map(player => <li key={`${player.team}:${player.handle}`}>
          {player.team} · {player.handle} · {player.champion ?? "Unknown champion"}
          {player.assignment_status && <> · {player.assigned_role ? `Assigned ${player.assigned_role}`
            : roleStatus[player.assignment_status as keyof typeof roleStatus] ?? "Role unknown"}
            {player.assignment_method && ` · ${assignmentMethods[player.assignment_method as keyof typeof assignmentMethods]}`}
            {player.lineup_consistency === "conflict" && " · Lineup conflict"}</>}
          {player.played_role && <> · Played {player.played_role}
            {player.role_evidence && ` · ${roleEvidence[player.role_evidence as keyof typeof roleEvidence]}`}</>}
        </li>)}
      </ul>
    </details>}
    <section>
      <h3 className="font-semibold">Draft</h3>
      {data.draft.length ? <ol className="space-y-1 text-sm">
        {data.draft.map((action, index) => <li key={index}>
          {action.original_sequence ?? "—"} · {action.team} · {action.action_type} · {action.champion ?? "Unresolved target"}
          {action.final_player && <span className="block text-slate-400">Final lineup · {action.final_player}
            {action.final_assigned_role ? ` · Assigned ${action.final_assigned_role}` : ""}
            {action.final_played_role ? ` · Played ${action.final_played_role}` : ""}</span>}
        </li>)}
      </ol> : <p className="text-sm text-slate-400">No draft actions available for this game.</p>}
    </section>
    <section>
      <h3 className="font-semibold">Final team performance</h3>
      {data.performance.length ? <ul className="space-y-2 text-sm">
        {data.performance.map(team => <li key={team.team}>{team.team} · {team.side ?? "Side unknown"}
          <span className="block text-slate-400">Damage {number(team.damage_dealt)} · Earned gold {number(team.total_money_earned)}
            {" · "} Net worth {number(team.net_worth)} · Vision {number(team.vision_score)}</span>
          <span className="block text-slate-400">Kills {number(team.kills)} · Deaths {number(team.deaths)} · Damage taken {number(team.damage_taken)}</span>
        </li>)}
      </ul> : <p className="text-sm text-slate-400">Performance group unavailable.</p>}
    </section>
    <details>
      <summary>Final player performance</summary>
      {data.player_performance.length ? <ul className="mt-2 space-y-1 text-sm">
        {data.player_performance.map(player => <li key={`${player.team}:${player.handle}`}>
          {player.team} · {player.handle} · {player.champion ?? "Unknown champion"} · Damage {number(player.damage_dealt)} · Earned gold {number(player.total_money_earned)}
          {" · "} Vision {number(player.vision_score)} · Damage share {number(player.damage_share_pct)}{player.damage_share_pct === null ? "" : "%"}
          <span className="block text-slate-400">
            K / D / A {number(player.kills)} / {number(player.deaths)} / {number(player.assists_given)}
            {" · "} KDA {number(player.kda)} · Experience {number(player.experience_points)}
            {" · "} Damage/min {number(player.damage_per_minute)}
          </span>
        </li>)}
      </ul> : <p className="text-sm text-slate-400">Player performance unavailable.</p>}
      <p className="mt-2 text-xs text-slate-400">Derived metrics · {data.metric_version}</p>
    </details>
    <details>
      <summary>Objective observations</summary>
      {data.objectives.length ? <ul className="mt-2 space-y-1 text-sm">{data.objectives.map((objective, index) =>
        <li key={index}>{objective.team} · {objective.provider_type} · {objective.completion_count ?? objective.count_status}</li>
      )}</ul> : <p className="text-sm text-slate-400">No objective entries available.</p>}
    </details>
    <details>
      <summary>Provenance and field coverage</summary>
      <ul className="mt-2 space-y-1 text-sm">{data.provenance.map(source => <li key={source.group_name}>
        GRID · {source.group_name} · Revision {source.number} · {formatUtc(source.observed_at)}
      </li>)}</ul>
      <p className="mt-2 text-sm text-slate-400">Series-level coverage counts by path and observation status.</p>
      <ul className="mt-2 max-h-52 space-y-1 overflow-y-auto break-all text-xs">
        {data.coverage.map(item => <li key={`${item.path}:${item.status}`}>{item.path} · {item.status} · {item.row_count}</li>)}
      </ul>
    </details>
  </section>;
}

export function SeriesPanel({ id, openGame }: { id: string; openGame: (id: string) => void }) {
  const result = useApi<Series>(`/enrichment/series/${encodeURIComponent(id)}`);
  if (result.status === "loading") return <p role="status">Loading series…</p>;
  if (result.status === "error") return <p role="alert">{result.message}</p>;
  const series = result.data;
  return <section className="panel space-y-3 rounded-xl p-4" aria-label="Enriched series">
    <h2 className="text-xl font-semibold">Series detail</h2>
    <p>{series.competition_name ?? series.provider_stage} · {stageText(series)} · {series.format_label ?? "Format unknown"}</p>
    <p>Official score · {number(series.team_one_score)}–{number(series.team_two_score)}</p>
    <p className="text-sm text-slate-400">Known game results · {series.games_with_known_winner}/{series.games_in_scope}</p>
    {!!series.stage_evidence?.ancestors.length &&
      <p className="text-sm text-slate-400">
        {series.stage_evidence.ancestors.map(edge => edge.parent_name ?? "Ancestor name unknown").join(" · ")}
        {" · "}Observed {formatUtc(series.stage_evidence.observed_at)}
      </p>}
    <ul className="space-y-1 text-sm">{series.teams.map(team => <li key={team.id}>{team.name}
      {" · "}Observed wins {number(team.observed_wins)} · Initial advantage {number(team.score_advantage)}</li>)}</ul>
    <ul className="space-y-2">{series.games.map(game => <li key={game.id}>
      <button type="button" className="text-cyan-300" onClick={() => openGame(game.id)}>
        Game {game.sequence_number} · Draft actions {number(game.draft_actions)}
      </button>
    </li>)}</ul>
  </section>;
}
