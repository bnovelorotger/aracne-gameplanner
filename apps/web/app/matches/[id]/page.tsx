"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { use } from "react";
import ExplorerBackLink from "@/components/explorer-back-link";
import { duration, formatUtc, matchTeams, type Match } from "@/lib/api";
import { withMatchSearch } from "@/lib/match-search";
import { useApi } from "@/lib/use-api";

type Detail = Match & {
  players: Array<{
    id: string;
    team_id: string | null;
    handle: string;
    role: string | null;
    champion: string | null;
    kills: number | null;
    deaths: number | null;
    assists: number | null;
  }>;
  provenance: { provider: string; updated_at: string };
};

export default function MatchDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const search = useSearchParams().toString();
  const result = useApi<Detail>(`/matches/${encodeURIComponent(id)}`);
  return (
    <div className="p-5 sm:p-10">
      <ExplorerBackLink />
      {result.status === "loading" ? (
        <p role="status" className="mt-8 text-slate-400">Loading match…</p>
      ) : result.status === "error" ? (
        <p role="alert" className="mt-8 text-red-200">Unable to load match. {result.message}</p>
      ) : (
        <MatchContent match={result.data} search={search} />
      )}
    </div>
  );
}

function MatchContent({ match, search }: { match: Detail; search: string }) {
  const teams = matchTeams(match);
  const groups = teams.map(team => ({
    id: team.id,
    name: team.name,
    players: match.players.filter(player => player.team_id === team.id),
  }));
  const unassigned = match.players.filter(player => !teams.some(team => team.id === player.team_id));
  if (unassigned.length) groups.push({ id: "", name: "Team unknown", players: unassigned });
  return (
    <>
      <header className="mt-8">
        <div className="eyebrow">{match.tournament.name} · Game {match.sequence_number}</div>
        <h1 className="mt-3 text-3xl font-semibold">{teams.map(team => team.name).join(" vs ")}</h1>
        <p className="mt-2 text-sm text-slate-400">
          {formatUtc(match.started_at)} · {duration(match.duration_seconds)} · Patch {match.patch ?? "unknown"}
        </p>
        <Link href={withMatchSearch(`/series/${match.series.id}`, search)} className="mt-3 inline-block text-sm text-cyan-300">
          View series
        </Link>
      </header>
      <div className="mt-8 grid gap-4 md:grid-cols-2">
        {teams.map(team => (
          <section key={team.id} className={`panel rounded-2xl p-6 ${team.won ? "border-cyan-400/50" : ""}`}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-xs text-slate-400">{team.side ?? "Side unknown"}</div>
                <h2 className="mt-1 text-xl font-semibold">{team.name}</h2>
              </div>
              <span className={team.won ? "text-emerald-300" : "text-slate-400"}>
                {team.won === null ? "Result unknown" : team.won ? "VICTORY" : "DEFEAT"}
              </span>
            </div>
            <h3 className="mt-6 text-sm font-medium">Final team totals</h3>
            <dl className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3">
              {Object.entries(team.stats ?? {}).map(([key, value]) => (
                <div key={key}>
                  <dt className="text-xs uppercase text-slate-400">{key === "gold" ? "Gold earned" : key}</dt>
                  <dd className="mt-1 font-mono">{value ?? "Unknown"}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
      </div>
      <section className="panel mt-5 rounded-2xl p-6">
        <h2 className="font-semibold">Player statistics</h2>
        {groups.map(group => (
          <PlayerTable key={group.id} name={group.name} players={group.players} />
        ))}
      </section>
      <p className="mt-5 break-words rounded-xl border border-amber-300/20 bg-amber-300/5 p-4 text-sm text-amber-100">
        <strong>Provenance:</strong> {match.data_origin === "synthetic" ? "Synthetic demo" : "Provider data"} · {match.provenance.provider}
        {" · "}External ID {match.external_id} · Updated {formatUtc(match.provenance.updated_at)}
      </p>
    </>
  );
}


function PlayerTable({ name, players }: { name: string; players: Detail["players"] }) {
  return (
    <div className="mt-5">
      <h3 className="mb-2 text-sm font-medium text-slate-300">{name}</h3>
      {players.length ? (
        <div className="overflow-x-auto" role="region" aria-label={`${name} player statistics`} tabIndex={0}>
          <table className="w-full min-w-[500px] text-sm">
            <caption className="sr-only">{name} final player statistics</caption>
            <thead className="text-left text-xs text-slate-400">
              <tr>{["Player", "Role", "Champion", "Kills", "Deaths", "Assists"].map(label => (
                <th key={label} scope="col" className="py-2">{label}</th>
              ))}</tr>
            </thead>
            <tbody>
              {players.map(player => (
                <tr key={player.id} className="border-t border-[#1b2b3d]">
                  <th scope="row" className="py-3 text-left font-medium">{player.handle}</th>
                  <td>{player.role ?? "Unknown"}</td>
                  <td>{player.champion ?? "Unknown"}</td>
                  <td>{player.kills ?? "Unknown"}</td>
                  <td>{player.deaths ?? "Unknown"}</td>
                  <td>{player.assists ?? "Unknown"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="text-sm text-slate-400">Player statistics are unavailable.</p>}
    </div>
  );
}
