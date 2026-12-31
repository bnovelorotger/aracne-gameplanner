"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { DATA_ORIGIN, GRID_CATALOG, GRID_CATALOG_DEMO, GRID_DATA, duration, formatUtc, type Filters, type MatchPage } from "@/lib/api";
import {
  initialSearch, matchRequest, readMatchSearch, searchParams, withMatchSearch, type MatchSearch,
} from "@/lib/match-search";
import { useApi } from "@/lib/use-api";

const filtersPath = `/filters?data_origin=${DATA_ORIGIN}`;
const selects = [
  ["team", "Team", "teams"],
  ["opponent", "Opponent", "teams"],
  ["player", "Player", "players"],
  ["competition", "Competition", "competitions"],
  ["winner", "Winner", "teams"],
  ["loser", "Losing team", "teams"],
  ["champion", "Champion", "champions"],
  ["patch", "Patch", "patches"],
  ["series_result", "Series result", "series_results"],
] as const;
const ranges = [
  ["Total kills", "min_total_kills", "max_total_kills", false, false],
  ["Absolute final gold difference", "min_absolute_gold_difference", "max_absolute_gold_difference", false, false],
  ["Selected team final gold difference", "min_gold_difference", "max_gold_difference", true, true],
  ["Selected team towers", "min_towers", "max_towers", true, false],
  ["Selected team dragons", "min_dragons", "max_dragons", true, false],
] as const;
const controlLabel = "block text-xs text-slate-400";
const secondaryButton = "rounded-lg border border-[#1b2b3d] px-3 py-2 text-sm disabled:opacity-40";

export default function MatchExplorer() {
  const historySearch = useSearchParams().toString();
  const [privateQuery, setPrivateQuery] = useState(initialSearch);
  const search = GRID_CATALOG ? searchParams(privateQuery).toString() : historySearch;
  const filters = useApi<Filters>(filtersPath);
  return <ExplorerQuery key={search} search={search} filterState={filters} applyPrivate={setPrivateQuery} />;
}

function ExplorerQuery({ search, filterState, applyPrivate }: {
  search: string;
  filterState: ReturnType<typeof useApi<Filters>>;
  applyPrivate: (query: MatchSearch) => void;
}) {
  const router = useRouter();
  const applied = readMatchSearch(new URLSearchParams(search));
  const [draft, setDraft] = useState(applied);
  const matchState = useApi<MatchPage>(matchRequest(applied));
  const filters = filterState.status === "success" ? filterState.data : undefined;
  const page = matchState.status === "success" ? matchState.data : undefined;
  const listSearch = GRID_CATALOG ? new URLSearchParams() : searchParams(applied);

  function update(key: keyof MatchSearch, value: string) {
    setDraft(current => {
      const next = { ...current, [key]: value };
      if ((!next.player && !next.champion) || (next.participant_scope === "team" && !next.team)
        || (next.participant_scope === "opponent" && !next.opponent)) next.participant_scope = "any";
      if (!next.team) {
        for (const [, low, high, requiresTeam] of ranges) {
          if (requiresTeam) { next[low] = ""; next[high] = ""; }
        }
      }
      return next;
    });
  }

  function navigate(query: MatchSearch) {
    const next = searchParams(query);
    if (next.toString() === search) {
      setDraft(query);
      return;
    }
    if (GRID_CATALOG) applyPrivate(query);
    else router.push(withMatchSearch("/explorer", next), { scroll: false });
  }

  return (
    <div className="p-4 sm:p-7 xl:p-10">
      <header className="mb-7 flex flex-wrap items-end justify-between gap-5">
        <div>
          <div className="eyebrow">Competitive data workspace</div>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">Match Explorer</h1>
          <p className="mt-2 text-sm text-slate-400">Search individual games across competitive series.</p>
        </div>
        <div className={`rounded-full border px-3 py-1.5 text-xs font-semibold ${GRID_DATA ? "border-cyan-300/30 bg-cyan-300/10 text-cyan-200" : "border-amber-300/30 bg-amber-300/10 text-amber-200"}`}>
          {GRID_CATALOG_DEMO ? "REAL DATA DEMO" : GRID_CATALOG ? "PRIVATE CATALOG" : GRID_DATA ? "PRIVATE GRID PILOT" : "SYNTHETIC DEMO"}
        </div>
      </header>

      <div className="grid gap-5 xl:grid-cols-[285px_minmax(0,1fr)]">
        <form className="panel h-fit rounded-2xl p-4" onSubmit={event => {
          event.preventDefault();
          navigate({ ...draft, page: "1" });
        }}>
          <div className="mb-4 flex items-center justify-between">
            <h2 className="font-semibold">Filters</h2>
            <button type="button" className="text-sm text-cyan-300" onClick={() => navigate(initialSearch)}>
              Reset all
            </button>
          </div>
          <div className="space-y-3">
            <label className={controlLabel}>
              Global search
              <input className="mt-1" maxLength={100} value={draft.q}
                placeholder="Team, player, competition" onChange={event => update("q", event.target.value)} />
            </label>
            {selects.map(([key, label, optionsKey]) => {
              const options = filters?.[optionsKey] ?? [];
              const selected = draft[key];
              return (
                <label key={key} className={controlLabel}>
                  {label}
                  <select className="mt-1" value={selected} onChange={event => update(key, event.target.value)}>
                    <option value="">Any</option>
                    {selected && !options.includes(selected) ? <option value={selected}>{selected}</option> : null}
                    {options.map(option => <option key={option} value={option}>{option}</option>)}
                  </select>
                </label>
              );
            })}
            <label className={controlLabel}>
              Participation team
              <select className="mt-1" value={draft.participant_scope}
                disabled={!draft.player && !draft.champion}
                onChange={event => update("participant_scope", event.target.value)}>
                <option value="any">Any team</option>
                <option value="team" disabled={!draft.team}>Selected team</option>
                <option value="opponent" disabled={!draft.opponent}>Selected opponent</option>
                <option value="winner">Winning team</option>
                <option value="loser">Losing team</option>
              </select>
            </label>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-1">
              <label className={controlLabel}>
                From date (UTC)
                <input className="mt-1" type="date" value={draft.date_from}
                  onChange={event => update("date_from", event.target.value)} />
              </label>
              <label className={controlLabel}>
                To date (UTC)
                <input className="mt-1" type="date" value={draft.date_to}
                  onChange={event => update("date_to", event.target.value)} />
              </label>
            </div>
            <details>
              <summary className="cursor-pointer rounded text-sm text-cyan-200">Performance and objectives</summary>
              <div className="mt-3 space-y-3">
                <label className={controlLabel}>
                  Game number within series
                  <input className="mt-1" type="number" min={1} value={draft.game_number}
                    onChange={event => update("game_number", event.target.value)} />
                </label>
                <label className={controlLabel}>
                  Final result condition
                  <select className="mt-1" value={draft.final_condition}
                    onChange={event => update("final_condition", event.target.value)}>
                    <option value="">Any</option>
                    <option value="winner_less_gold">Winner earned less gold</option>
                    <option value="winner_fewer_kills">Winner recorded fewer kills</option>
                    <option value="winner_fewer_dragons">Winner recorded fewer dragons</option>
                  </select>
                </label>
                {ranges.map(([label, low, high, requiresTeam, signed]) => (
                  <fieldset key={low} disabled={requiresTeam && !draft.team}>
                    <legend className="text-xs text-slate-400">{label}</legend>
                    <div className="mt-1 grid grid-cols-2 gap-3">
                      <input type="number" aria-label={`Minimum ${label.toLowerCase()}`} placeholder="Min"
                        min={signed ? undefined : 0} value={draft[low]}
                        onChange={event => update(low, event.target.value)} />
                      <input type="number" aria-label={`Maximum ${label.toLowerCase()}`} placeholder="Max"
                        min={signed ? undefined : 0} value={draft[high]}
                        onChange={event => update(high, event.target.value)} />
                    </div>
                  </fieldset>
                ))}
                {!draft.team && <p className="text-xs text-slate-400">Choose a team to use team-specific ranges.</p>}
                <p className="text-xs text-slate-400">These are final values. Unknown totals are excluded from confirmed results.</p>
              </div>
            </details>
            <div className="grid grid-cols-2 gap-3">
              <label className={controlLabel}>
                Min seconds
                <input className="mt-1" type="number" min={0} value={draft.min_duration}
                  onChange={event => update("min_duration", event.target.value)} />
              </label>
              <label className={controlLabel}>
                Max seconds
                <input className="mt-1" type="number" min={0} value={draft.max_duration}
                  onChange={event => update("max_duration", event.target.value)} />
              </label>
            </div>
          </div>
          {filterState.status === "error" ? (
            <p role="alert" className="mt-3 text-sm text-red-200">Filter options unavailable. {filterState.message}</p>
          ) : null}
          <button type="submit" className="mt-5 w-full rounded-lg bg-cyan-300 px-4 py-2.5 text-sm font-bold text-slate-950">
            Apply filters
          </button>
        </form>

        <section aria-label="Match results" className="panel min-w-0 overflow-hidden rounded-2xl">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1b2b3d] px-5 py-4">
            <div role="status">
              {page ? (
                <>
                  <strong>{page.total} {page.total === 1 ? "match" : "matches"}</strong>
                  {page.total_pages ? <span className="ml-2 text-xs text-slate-400">Page {page.page} of {page.total_pages}</span> : null}
                  {page.filter_coverage ? (
                    <p className="mt-1 text-xs text-slate-300">
                      {page.filter_coverage.evaluable_games} of {page.filter_coverage.candidate_games} candidate games evaluable
                      {" · "}{page.filter_coverage.unknown_games} with insufficient data
                    </p>
                  ) : null}
                </>
              ) : null}
            </div>
            <div className="flex flex-wrap gap-2">
              <select aria-label="Sort field" value={draft.sort} onChange={event => update("sort", event.target.value)} className="w-auto">
                <option value="date">Date</option><option value="duration">Duration</option><option value="competition">Competition</option>
                <option value="total_kills">Total kills</option>
                <option value="absolute_gold_difference">Absolute final gold difference</option>
              </select>
              <select aria-label="Sort order" value={draft.order} onChange={event => update("order", event.target.value)} className="w-auto">
                <option value="desc">Descending</option><option value="asc">Ascending</option>
              </select>
              <button type="button" className={secondaryButton} onClick={() => navigate({
                ...applied, sort: draft.sort, order: draft.order, page: "1",
              })}>Sort</button>
              <select aria-label="Results per page" className="w-auto" value={applied.page_size}
                onChange={event => navigate({ ...applied, page: "1", page_size: event.target.value })}>
                <option value="5">5 per page</option><option value="20">20 per page</option><option value="50">50 per page</option>
              </select>
            </div>
          </div>
          {matchState.status === "loading" ? (
            <p role="status" className="p-10 text-center text-sm text-slate-400">Loading indexed matches…</p>
          ) : matchState.status === "error" ? (
            <p role="alert" className="m-5 rounded-xl border border-red-400/30 bg-red-400/10 p-4 text-sm text-red-200">
              Unable to load matches. {matchState.message}
            </p>
          ) : (
            <MatchResults page={matchState.data} search={listSearch} />
          )}
          <div className="flex justify-end gap-2 border-t border-[#1b2b3d] p-4">
            <button type="button" className={secondaryButton} disabled={!page || page.page <= 1}
              onClick={() => page && navigate({ ...applied, page: String(page.page - 1) })}>Previous</button>
            <button type="button" className={secondaryButton} disabled={!page || page.page >= page.total_pages}
              onClick={() => page && navigate({ ...applied, page: String(page.page + 1) })}>Next</button>
          </div>
        </section>
      </div>
    </div>
  );
}

function MatchResults({ page, search }: { page: MatchPage; search: URLSearchParams }) {
  if (!page.items.length) {
    return (
      <p className="p-10 text-center text-sm text-slate-400">
        {page.total ? "This page has no matches. Use Previous or reset the filters."
          : GRID_CATALOG ? "No verified matches satisfy this filter set." : "No matches satisfy this filter set."}
      </p>
    );
  }

  return (
    <div className="overflow-x-auto" role="region" aria-label="Match table scroll area" tabIndex={0}>
      <table className="w-full min-w-[790px] border-collapse text-sm">
        <caption className="sr-only">Individual games matching the applied filters</caption>
        <thead>
          <tr className="text-left text-[11px] uppercase tracking-wider text-slate-400">
            {["Match", "Competition", "Winner", "Duration", "Patch", "Source"].map(label => (
              <th key={label} scope="col" className="px-5 py-3 font-medium">{label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {page.items.map(match => {
            const teams = match.teams.map(team => team.acronym ?? team.name);
            const winner = match.teams.find(team => team.id === match.winner_team_id);
            return (
              <tr key={match.id} className="border-t border-[#152235] hover:bg-cyan-300/[.035]">
                <td className="px-5 py-4">
                  <Link href={withMatchSearch(`/matches/${match.id}`, search)} className="font-semibold hover:text-cyan-300">
                    {teams.join(" vs ")} · Game {match.sequence_number}
                  </Link>
                  <div className="mt-1 text-xs text-slate-400">{formatUtc(match.started_at)}</div>
                </td>
                <td className="px-5 py-4">
                  <Link href={withMatchSearch(`/series/${match.series.id}`, search)} className="hover:text-cyan-300">
                    {match.tournament.name}
                  </Link>
                  {match.series.best_of === null ? null : <div className="text-xs text-slate-400">BO{match.series.best_of}</div>}
                </td>
                <td className="px-5 py-4">{winner ? (winner.acronym ?? winner.name) : "Unknown"}</td>
                <td className="px-5 py-4 font-mono text-xs">{duration(match.duration_seconds)}</td>
                <td className="px-5 py-4">{match.patch ?? "Unknown"}</td>
                <td className={`px-5 py-4 text-xs font-bold ${match.data_origin === "real" ? "text-cyan-200" : "text-amber-200"}`}>
                  {match.data_origin === "real" ? "GRID" : "DEMO"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
