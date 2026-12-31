"use client";

import { GRID_CATALOG_DEMO, GRID_DATA } from "@/lib/api";
import { useApi } from "@/lib/use-api";

type Health = { status: string; database: string; mode: string };

export default function StatusPage() {
  const state = useApi<Health>("/health");
  const health = state.status === "success" ? state.data : undefined;
  const summary = [
    { label: "API", value: state.status === "error" ? "Unavailable" : health?.status ?? "Checking" },
    { label: "Database", value: health?.database ?? "Checking" },
    { label: "Environment", value: health?.mode ?? "Checking" },
  ];

  return (
    <div className="p-5 sm:p-10">
      <div className="eyebrow">Platform operations</div>
      <h1 className="mt-3 text-3xl font-semibold">Data Core Status</h1>
      <div className="mt-8 grid gap-4 md:grid-cols-3">
        {summary.map(({ label, value }) => (
          <div key={label} className="panel rounded-2xl p-6">
            <div className="text-xs uppercase tracking-wider text-slate-500">{label}</div>
            <div className={value === "Unavailable" ? "mt-4 text-xl font-semibold text-red-300" : "mt-4 text-xl font-semibold text-emerald-300"}>
              {value}
            </div>
          </div>
        ))}
      </div>
      <section className="panel mt-5 rounded-2xl p-6">
        <h2 className="font-semibold">Data access</h2>
        <ul className="mt-4 space-y-3 text-sm text-slate-400">
          <li>The frontend reads from the internal API.</li>
          <li>{GRID_CATALOG_DEMO ? "This private demo uses a sample of the active GRID catalog in memory."
            : GRID_DATA ? "Private GRID data is stored locally." : "This mode uses isolated synthetic fixtures."}</li>
        </ul>
      </section>
    </div>
  );
}
