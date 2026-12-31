"use client";

import { formatUtc } from "@/lib/api";
import { useApi } from "@/lib/use-api";

type Coverage = {
  provider: string;
  data_origin: string;
  entity_type: string;
  record_count: number;
  earliest_at: string | null;
  latest_at: string | null;
  completeness_ratio: number | null;
  notes: string | null;
  calculated_at: string;
};

const verifiedMetrics: Record<string, string> = {
  duration: "Duration",
  patch: "Patch",
  players: "Complete player lineups",
  champions: "Complete champion lineups",
};

export default function CoveragePage() {
  const result = useApi<Coverage[]>("/coverage");
  return (
    <div className="p-5 sm:p-10">
      <h1 className="text-3xl font-semibold">Data Coverage</h1>
      <p className="mt-2 text-sm text-slate-400">Coverage ratios describe only the metric listed on each card.</p>
      {result.status === "loading" ? (
        <p role="status" className="mt-8 text-slate-400">Loading coverage…</p>
      ) : result.status === "error" ? (
        <p role="alert" className="mt-8 text-red-200">Unable to load coverage. {result.message}</p>
      ) : result.data.length ? (
        <div className="mt-8 grid gap-4">
          {result.data.map(row => (
            <article key={`${row.provider}-${row.entity_type}`} className="panel rounded-2xl p-6">
              <div className="text-xs font-bold uppercase text-amber-200">{row.data_origin} · {row.provider}</div>
              <h2 className="mt-3 text-xl font-semibold">
                {verifiedMetrics[row.entity_type] ?? `${row.record_count} ${row.entity_type}`}
              </h2>
              <dl className="mt-5 grid gap-3 text-sm sm:grid-cols-3">
                <div><dt className="text-slate-400">Earliest</dt><dd>{formatUtc(row.earliest_at, "Not available")}</dd></div>
                <div><dt className="text-slate-400">Latest</dt><dd>{formatUtc(row.latest_at, "Not available")}</dd></div>
                <div>
                  <dt className="text-slate-400">{verifiedMetrics[row.entity_type] ? "Verified coverage" : "Known patch ratio"}</dt>
                  <dd>{row.completeness_ratio === null ? "Not available" : `${Math.round(row.completeness_ratio * 100)}%`}</dd>
                </div>
              </dl>
              <p className="mt-5 border-t border-[#1b2b3d] pt-4 text-xs text-slate-400">
                Updated {formatUtc(row.calculated_at)}{row.notes ? ` · ${row.notes}` : ""}
              </p>
            </article>
          ))}
        </div>
      ) : <p className="mt-8 text-slate-400">No coverage has been recorded.</p>}
    </div>
  );
}
