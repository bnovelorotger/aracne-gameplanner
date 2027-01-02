"use client";

import { useLoading, DialogLoading } from "@/components/loading-bar";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { formatUtc, GRID_CANONICAL } from "@/lib/api";
import {
  count,
  historyLabel,
  DraftError,
  metricNames,
  readDraft,
  type Report,
  type Selection,
  type Evidence,
} from "@/lib/draft";
import { DraftStrip, DraftResult } from "./draft-strip";
import { Portrait } from "./draft-art";
import { PilotDetail, SeriesPanel } from "./enrichment-explorer";

export function useDraftRead<T extends { origin: string }>(
  path: string,
  input: unknown,
  invalidate: (message: string) => void,
  skip = false,
) {
  const body = JSON.stringify(input);
  const [attempt, retry] = useState(0);
  const key = path + body + attempt;
  const [state, set] = useState<{ key: string; result?: T; error?: string }>();
  useLoading(!skip && state?.key !== key);
  useEffect(() => {
    if (skip) return;
    const controller = new AbortController();
    // The local proxy allows 120 seconds for a cold canonical catalog.
    // Give initial preparation room under contention within the 90s gateway limit.
    // The independent access recheck keeps its stricter deadline.
    const timeoutMs = GRID_CANONICAL && path === "options" ? 115_000
      : GRID_CANONICAL && path === "preparation" ? 85_000 : 60_000;
    const timeout = setTimeout(() => {
      controller.abort();
      set({ key, error: "The request timed out. Please retry." });
    }, timeoutMs);
    readDraft<T>(path, body, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) set({ key, result });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof DraftError && [403, 404, 409, 410, 503].includes(error.status)) {
          invalidate(error.message);
        } else {
          set({
            key,
            error: error instanceof DraftError ? error.message : "The data service is unavailable.",
          });
        }
      })
      .finally(() => clearTimeout(timeout));
    return () => {
      clearTimeout(timeout);
      controller.abort();
    };
  }, [body, key, invalidate, path, skip]);
  return { ...(state?.key === key ? state : {}), retry: () => retry((n) => n + 1) };
}

export function Drilldown({
  selection,
  report,
  close,
  invalidate,
}: {
  selection: Selection;
  report: Report;
  close: () => void;
  invalidate: (message: string) => void;
}) {
  const { scope, table, row } = selection;
  const ref = useRef<HTMLDialogElement>(null);
  const bans = table.metric.startsWith("ban_");
  const [page, setPage] = useState(1);
  const [detail, open] = useState<{ game?: string; series?: string }>({});
  const { result, error, retry } = useDraftRead<Evidence>(
    "evidence",
    {
      context: report.context,
      stamp: report.stamp,
      selector: row.selector,
      subset: "complete",
      page,
      page_size: 10,
    },
    invalidate,
    report.aggregate_only,
  );
  useEffect(() => {
    const dialog = ref.current!;
    const trigger = document.activeElement;
    dialog.showModal();
    return () => {
      dialog.close();
      if (trigger instanceof HTMLElement) trigger.focus({ preventScroll: true });
    };
  }, []);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [detail, page]);
  return (
    <dialog
      className="di-dialog ev-dialog"
      ref={ref}
      aria-labelledby="drill-title"
      onCancel={(event) => {
        event.preventDefault();
        if (detail.game || detail.series) open({});
        else close();
      }}
    >
      <header>
        <DialogLoading />
        <div>
          <span className="eyebrow">
            {scope.team.name} / {historyLabel(report.context, scope)} / {metricNames[table.metric]}
          </span>
          <h2 id="drill-title" ref={heading} tabIndex={-1}>
            {row.label}
          </h2>
        </div>
        <button type="button" onClick={close}>
          Close
        </button>
      </header>
      {report.aggregate_only ? (
        <div className="ev-summary">
          <div><strong>{count(row.positive)}</strong><small>Supporting games and series</small></div>
          <div><strong>{count(table.comparable)}</strong><small>Comparable sample</small></div>
          <p>Public view · Individual match replays are private.</p>
        </div>
      ) : detail.game || detail.series ? (
        <>
          <button className="di-link" onClick={() => open({})}>
            ← Back to evidence
          </button>
          {detail.series ? (
            <SeriesPanel id={detail.series} openGame={(game) => open({ game })} />
          ) : (
            <PilotDetail id={detail.game!} preparing openSeries={(series) => open({ series })} />
          )}
        </>
      ) : (
        <>
          {error ? (
            <p role="alert">
              {error} <button onClick={retry}>Retry</button>
            </p>
          ) : !result ? (
            <p role="status">Checking supporting games…</p>
          ) : (
            <>
              <div className="ev-summary">
                <div>
                  <strong role="status">{count(result.total)}</strong>
                  <small>{GRID_CANONICAL ? "Complete drafts" : "Synthetic · Complete drafts"}</small>
                </div>
                {result.turn_counts.length > 0 && (
                  <div className="ev-counts">
                    <div>
                      <b>{bans ? "Ban order" : "Pick order"}</b>
                      {[1, 2, 3, 4, 5].map((i) => (
                        <small key={i}>{i}</small>
                      ))}
                    </div>
                    {result.turn_counts.map(({ champion, counts }, index) => (
                      <div key={index}>
                        <span>
                          <Portrait name={champion} />
                          {champion}
                        </span>
                        {counts.map((n, i) => (
                          <b
                            key={i}
                            title={
                              champion +
                              " · " +
                              (bans ? "Ban" : "Pick") +
                              " " +
                              (i + 1) +
                              " · " +
                              n +
                              " games"
                            }
                          >
                            {n}
                          </b>
                        ))}
                      </div>
                    ))}
                  </div>
                )}
              </div>
              {!result.items.length && <p>No complete draft matches this selection.</p>}
              <ol className="ev-games">
                {result.items.map((item) => (
                  <li key={item.game_id}>
                    <div className="sc-replay">
                      <DraftStrip draft={item.draft} highlights={item.highlights} />
                      <DraftResult
                        team={scope.team}
                        result={{
                          opponent: { name: item.opponent, id: item.opponent_id },
                          side: item.side,
                          won: item.won ?? null,
                        }}
                      />
                    </div>
                    <div className="ev-meta">
                      <small>
                        {[
                          item.competition,
                          "Game " + item.sequence_number,
                          item.patch && "Patch " + item.patch,
                          formatUtc(item.started_at),
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </small>
                      {GRID_CANONICAL ? (
                        <div className="di-flex">
                          <button onClick={() => open({ game: item.game_id })}>Open game</button>
                          <button onClick={() => open({ series: item.series_id })}>Open series</button>
                        </div>
                      ) : (
                        <div className="di-flex">
                          <Link
                            target="_blank"
                            rel="noopener"
                            href={`/matches/${encodeURIComponent(item.game_id)}`}
                          >
                            Open game ↗
                          </Link>
                          <Link
                            target="_blank"
                            rel="noopener"
                            href={`/series/${encodeURIComponent(item.series_id)}`}
                          >
                            Open series ↗
                          </Link>
                        </div>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
              {result.total.games > result.page_size && (
                <nav className="di-flex" aria-label="Evidence pages">
                  <button disabled={page === 1} onClick={() => setPage(page - 1)}>
                    Previous
                  </button>{" "}
                  Page {page}
                  <button
                    disabled={page * result.page_size >= result.total.games}
                    onClick={() => setPage(page + 1)}
                  >
                    Next
                  </button>
                </nav>
              )}
            </>
          )}
        </>
      )}
    </dialog>
  );
}
