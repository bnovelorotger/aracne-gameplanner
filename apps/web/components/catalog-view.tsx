"use client";

import { useLoading } from "@/components/loading-bar";

import { Fragment, useEffect, useState, type ReactNode } from "react";
import { fetchApi, formatUtc, GRID_CATALOG_DEMO } from "@/lib/api";

type CatalogStatus = {
  scope: string;
  phase: "inactive" | "active" | "expired" | "revoked" | "closed";
  expires_at: string | null;
  last_success: string | null;
  last_result: "completed" | "partial" | "failed" | null;
  revision: number;
  series: number;
  games: number;
  calendar_2026?: boolean;
};

const catalogNames: Record<string, string> = {
  "worlds-lec-2026-v1": "Worlds and LEC 2026",
  "worlds-lec-2026-v2": "Full Worlds and LEC finals 2026",
  "worlds-lec-2024-v1": "Worlds and LEC finals 2024",
};

export default function CatalogView({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<CatalogStatus | null>();
  useLoading(status === undefined);
  const deadline = status?.phase === "active" ? status.expires_at : null;

  useEffect(() => {
    let active: AbortController | undefined;
    function check() {
      active?.abort();
      const request = new AbortController();
      active = request;
      fetchApi<CatalogStatus>("/catalog/status", request.signal)
        .then(value => {
          if (!request.signal.aborted) setStatus(value);
        })
        .catch(() => {
          if (!request.signal.aborted) setStatus(null);
        });
    }
    check();
    const interval = window.setInterval(check, 30_000);
    window.addEventListener("focus", check);
    return () => {
      active?.abort();
      window.clearInterval(interval);
      window.removeEventListener("focus", check);
    };
  }, []);

  useEffect(() => {
    if (!deadline) return;
    const timeout = window.setTimeout(
      () => setStatus(value => value?.phase === "active" ? { ...value, phase: "expired" } : value),
      Math.max(0, Date.parse(deadline) - Date.now()),
    );
    return () => window.clearTimeout(timeout);
  }, [deadline]);

  if (!status || status.phase !== "active" || !status.series) {
    const message = status === undefined ? "Checking private catalog…"
      : status?.phase === "expired" || status?.phase === "closed" ? "The private catalog has closed."
      : status?.phase === "revoked" ? "Catalog access was revoked."
      : "The private catalog is unavailable.";
    return <p role="status" className="p-6 text-slate-300">{message}</p>;
  }
  return (
    <>
      <div role="status" className="border-b border-cyan-400/20 px-5 py-3 text-xs text-slate-300">
        <strong className="text-cyan-200">{GRID_CATALOG_DEMO ? "Private demo · real GRID data" : "Private GRID catalog"}</strong>
        {" · "}{GRID_CATALOG_DEMO ? `${status.games} sampled games` : status.calendar_2026 ? "League of Legends 2026" : catalogNames[status.scope] ?? status.scope}
        {" · "}Last successful sync {formatUtc(status.last_success, "not yet recorded")}
        {status.expires_at ? ` · Expires ${formatUtc(status.expires_at)}` : " · Frozen snapshot"}
        {status.last_result && status.last_result !== "completed" ? " · Latest sync needs review" : ""}
      </div>
      <Fragment key={`${status.scope}:${status.revision}`}>{children}</Fragment>
    </>
  );
}
