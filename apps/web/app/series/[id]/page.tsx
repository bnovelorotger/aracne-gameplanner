"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { use } from "react";
import ExplorerBackLink from "@/components/explorer-back-link";
import { GRID_CATALOG_DEMO, duration, formatUtc, type Match, type Team } from "@/lib/api";
import { withMatchSearch } from "@/lib/match-search";
import { useApi } from "@/lib/use-api";

type Series = {
  start_time: string;
  best_of: number | null;
  data_origin: string;
  tournament: { name: string };
  teams: Team[];
  games: Match[];
};

export default function SeriesPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const search = useSearchParams().toString();
  const result = useApi<Series>(`/series/${encodeURIComponent(id)}`);
  return (
    <div className="p-5 sm:p-10">
      <ExplorerBackLink />
      {result.status === "loading" ? (
        <p role="status" className="mt-8 text-slate-400">Loading series…</p>
      ) : result.status === "error" ? (
        <p role="alert" className="mt-8 text-red-200">Unable to load series. {result.message}</p>
      ) : (
        <SeriesContent series={result.data} search={search} />
      )}
    </div>
  );
}

function SeriesContent({ series, search }: { series: Series; search: string }) {
  return (
    <>
      <header className="mt-8">
        <div className="eyebrow">Series detail{series.best_of === null ? "" : ` · BO${series.best_of}`}</div>
        <h1 className="mt-3 text-3xl font-semibold">{series.teams.map(team => team.name).join(" vs ")}</h1>
        <p className="mt-2 text-slate-400">
          {series.tournament.name} · {formatUtc(series.start_time)}
          {series.data_origin === "synthetic" ? " · Synthetic demo" : ""}
        </p>
      </header>
      <div className="mt-7 grid gap-4 sm:grid-cols-2">
        {series.teams.map(team => (
          <div key={team.id} className={`panel rounded-2xl p-6 ${team.won ? "border-cyan-400/50" : ""}`}>
            <div className="text-sm text-slate-400">
              {team.won === null ? "Result unknown" : team.won ? "Series winner" : "Runner-up"}
            </div>
            <div className="mt-2 flex items-center justify-between">
              <span className="text-xl font-semibold">{team.name}</span>
              <span className="text-4xl font-light text-cyan-200">{team.score ?? "—"}</span>
            </div>
          </div>
        ))}
      </div>
      <section className="panel mt-5 rounded-2xl p-6">
        <h2 className="font-semibold">Games</h2>
        {GRID_CATALOG_DEMO && <p className="mt-2 text-sm text-slate-400">Only games included in this demo sample are shown. The score above is for the full series.</p>}
        {series.games.length ? (
          <ul className="mt-4 space-y-2">
            {series.games.map(game => (
              <li key={game.id}>
                <Link href={withMatchSearch(`/matches/${game.id}`, search)}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#1b2b3d] p-4 hover:border-cyan-400/40">
                  <span>Game {game.sequence_number}</span>
                  <span className="text-sm text-slate-400">{duration(game.duration_seconds)} · {game.patch ?? "Patch unknown"}</span>
                </Link>
              </li>
            ))}
          </ul>
        ) : <p className="mt-3 text-sm text-slate-400">Games are unavailable for this series.</p>}
      </section>
    </>
  );
}
