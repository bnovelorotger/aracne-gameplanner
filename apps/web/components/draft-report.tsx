"use client";

import { toggleLineup } from "@/lib/draft-history";
import Comparison from "./draft-comparison";
import { ScoutDashboard, rowStats } from "./scout-dashboard";
import { useState, useRef, useEffect, useId, type ReactNode } from "react";
import { Crest, Portrait } from "./draft-art";
import Simulator from "./draft-simulator";
import { PreparationReview } from "./draft-recommendations";
import type { Plan } from "@/lib/draft-simulation";
import {
  count,
  tableOf,
  metricNames,
  roles,
  type Context,
  type Name,
  type Pool,
  type Report,
  type Row,
  type Table,
  type Selection,
  type WindowData,
} from "@/lib/draft";
import { DraftStrip, DraftResult } from "./draft-strip";
import { Drilldown } from "./draft-evidence";

type Inspect = (selection: Selection) => void;

const rankedMetrics = new Set(["pick", "duo", "trio", "composition", "against", "ban_made", "ban_faced"]);

type Dated = Pick<Row, "label" | "latest_game">;
function recentFirst(a: Dated, b: Dated) {
  const time = (r: Dated) => (r.latest_game ? Date.parse(r.latest_game) : -Infinity);
  return time(b) - time(a) || a.label.localeCompare(b.label);
}

const total = (v: number[]) => v.reduce((sum, n) => sum + n, 0);
function meanSlot(v?: number[] | null) {
  return v && total(v) ? v.reduce((sum, n, i) => sum + n * (i + 1), 0) / total(v) : Infinity;
}
function DetailRow({ scope, table, row, inspect }: Selection & { inspect: Inspect }) {
  const action = table.metric.startsWith("ban_") ? "Ban" : "Pick";
  const selection = { scope, table, row };
  const stats = rowStats(selection);
  const composition = table.metric === "composition";
  const names = row.label.split(composition ? " · " : " + ");
  const combo = !!row.members?.length;
  const members = names
    .map((label, i) => ({
      name: composition ? label.slice(label.indexOf(" ") + 1) : label,
      role: composition ? label.split(" ")[0] : combo ? stats.position?.split(" / ")[i] : stats.position,
      values: combo ? row.member_slots?.[i] : stats.slots,
      index: i,
    }))
    .sort((a, b) => meanSlot(a.values) - meanSlot(b.values));
  return (
    <tr>
      <td>
        <button className="di-link sc-combo" onClick={() => inspect(selection)}>
          {members.map(({ name, role }, i) => (
            <span className="sc-member" key={name}>
              <Portrait name={name} />
              <span>
                {name}
                {i === members.length - 1 ? " ↗" : ""}
              </span>
              {role && <small>{role}</small>}
            </span>
          ))}
        </button>
      </td>
      <td>{row.positive.games}</td>
      <td>{row.positive.series}</td>
      <td className="sc-pr" title={stats.pickLabel}>
        {stats.pr ?? "—"}
      </td>
      <td className="sc-wr" title={stats.winLabel}>
        {stats.wr ?? "—"}
      </td>
      <td className="sc-br" title={stats.banLabel}>
        {stats.br ?? "—"}
      </td>
      <td className="sc-slots" data-caption={action === "Ban" ? "Team ban slots" : "Pick order"}>
        {members.map(({ name, values }) => {
          const n = values ? total(values) : 0;
          return (
            <span key={name} className="sc-slot-line">
              {combo && <small>{name}</small>}
              <span className="sc-five" aria-label={name + " · " + action + " order"}>
                {[0, 1, 2, 3, 4].map((i) => {
                  const value = values?.[i];
                  const rate = n && value != null ? Math.round((value * 1000) / n) / 10 + "%" : "—";
                  return (
                    <span
                      key={i}
                      title={
                        name +
                        " · " +
                        action +
                        " " +
                        (i + 1) +
                        " · " +
                        (n
                          ? value + " of " + n + " verified games at this turn (" + rate + ")"
                          : "Order unavailable")
                      }
                    >
                      <b>{value ?? "—"}</b>
                      <small>{rate}</small>
                    </span>
                  );
                })}
              </span>
            </span>
          );
        })}
      </td>
    </tr>
  );
}

function ReadRow({ scope, table, row, inspect }: Selection & { inspect: Inspect }) {
  const e = table.comparable;
  const n = row.positive;
  const percentage = e.games ? Math.round((n.games * 100) / e.games) : null;
  const rolesText = row.roles.length ? row.roles.join(" / ") : "Unknown";
  return (
    <tr>
      <td>
        <button className="di-link" onClick={() => inspect({ scope, table, row })}>
          {row.champion_id && <Portrait name={row.label.split(" · ").at(-1) ?? row.label} />}
          {row.label} ↗
        </button>

        {["first_team_pick", "first_global_pick", "player_use", "role_pool"].includes(table.metric) && (
          <>
            <small>
              {row.players.join(", ") || "Final player unknown"} · Assigned {rolesText}
            </small>
            {row.roles.length > 1 && <small className="di-cyan">Observed flex · Check role samples</small>}
          </>
        )}
        {table.metric === "lineup" && n.series >= 2 && <small>Repeated across series</small>}
      </td>
      <td>
        {e.games ? (
          <>
            <b>{n.games}</b> / {e.games}
          </>
        ) : (
          "—"
        )}
      </td>
      <td>
        {e.series ? (
          <>
            <b>{n.series}</b> / {e.series}
          </>
        ) : (
          "—"
        )}
      </td>
      <td>
        {percentage === null ? (
          "—"
        ) : (
          <>
            {percentage}%
            <span className="di-bar">
              <i style={{ width: percentage + "%" }} />
            </span>
          </>
        )}
      </td>
    </tr>
  );
}

const columns = {
  games: "Games",
  series: "Series",
  pickRate: "P/R",
  winRate: "W/R",
  banRate: "B/R",
} as const;
const phases = {
  first: "1",
  second: "2",
  third: "3",
  fourth: "4",
  last: "5",
  early: "1–3",
  late: "4–5",
} as const;
type SortKey = keyof typeof columns | keyof typeof phases;
type Ordering = { key: SortKey; direction: "ascending" | "descending" };

function rankingValue(selection: Selection, key: SortKey) {
  const { row } = selection;
  if (key === "games" || key === "series") return row.positive[key];
  const stats = rowStats(selection);
  if (key !== "pickRate" && key !== "winRate" && key !== "banRate") {
    const vectors = row.member_slots ?? (stats.slots ? [stats.slots] : []);
    const values = vectors
      .filter((v) => total(v) > 0)
      .map((v) => {
        const hits =
          key === "early"
            ? total(v.slice(0, 3))
            : key === "late"
              ? total(v.slice(3))
              : v[Number(phases[key]) - 1];
        return selection.table.metric.startsWith("ban_") ? hits / total(v) : hits;
      });
    return values.length ? Math.max(...values) : null;
  }
  return stats[key] ?? null;
}

function Ranking({ scope, table, inspect, heading, breakdown }: {
  scope: WindowData;
  table: Table;
  inspect: Inspect;
  heading?: ReactNode;
  breakdown?: ReactNode;
}) {
  const sortId = useId();
  const [sort, order] = useState<Ordering[]>([]);
  const [lane, setLane] = useState("");
  const ranked = rankedMetrics.has(table.metric);
  const ban = table.metric.startsWith("ban_");
  const action = ban ? "ban" : "pick";
  const label = ban ? "Team ban slots" : "Pick order";
  function matches(row: Row) {
    if (!lane) return true;
    if (table.metric === "composition")
      return row.label.split(" · ").some((part) => part.startsWith(lane + " "));
    if (row.members?.length)
      return Object.keys(row.splits ?? {}).some((key) => key.split(" / ").includes(lane));
    return rowStats({ scope, table, row }).position?.split(" / ").includes(lane);
  }
  const ordered = ranked
    ? table.rows
        .filter((r) => r.positive.games > 0 && matches(r))
        .map((row) => ({ row, values: sort.map(({ key }) => rankingValue({ scope, table, row }, key)) }))
        .sort((a, b) => {
          for (const [i, rule] of sort.entries()) {
            const x = a.values[i],
              y = b.values[i];
            if (x === y) continue;
            if (x == null || y == null) return x == null ? 1 : -1;
            return rule.direction === "ascending" ? x - y : y - x;
          }
          return (
            (!sort.length ? b.row.positive.games - a.row.positive.games : 0) || recentFirst(a.row, b.row)
          );
        })
        .slice(0, 10)
        .map((item) => item.row)
    : table.metric === "lineup"
      ? [...table.rows].sort(recentFirst)
      : table.rows;
  function sortable(key: SortKey, label: string, description = label) {
    const index = sort.findIndex((item) => item.key === key);
    const active = sort[index]?.direction;
    const hint =
      key in phases
        ? (ban ? "Share of verified " : "Games with verified ") + action + "s in this turn or phase. "
        : "";
    return (
      <button
        type="button"
        className="sc-sort"
        aria-label={description}
        title={hint + description + " · Ascending / descending / remove"}
        data-order={active}
        aria-describedby={sortId + key}
        onClick={() =>
          order(
            !active
              ? [...sort, { key, direction: "ascending" }]
              : active === "ascending"
                ? sort.map((item) => (item.key === key ? { ...item, direction: "descending" } : item))
                : sort.filter((item) => item.key !== key),
          )
        }
      >
        {label}
        <span hidden id={sortId + key}>
          {active ? "Priority " + (index + 1) + ", " + active : "Add as next sorting priority"}
        </span>
        <span aria-hidden="true">
          {active === "ascending" ? "↑" : active === "descending" ? "↓" : "↕"}
          {active && sort.length > 1 && <sup>{index + 1}</sup>}
        </span>
      </button>
    );
  }
  return (
    <section className="di-ranking">
      <div className="di-flex sc-ranking-head">
        {heading}
        <h3>
          {metricNames[table.metric]}
          {ranked && " · Top 10"}
          {table.group && table.metric !== "player_use" ? ` · ${table.group}` : ""}
        </h3>
        <span>{count(table.comparable)} comparable</span>
        {ranked && (
          <div className="sc-tools">
            {breakdown}
            {sort.length > 0 && (
              <button className="di-link" onClick={() => order([])}>
                Reset sort
              </button>
            )}
            <select
              aria-label="Lane"
              value={lane}
              onChange={(event) => setLane(event.target.value)}
              title={ban ? "Lane observed in separate picks" : "Filter rows by assigned lane"}
            >
              <option value="">Lane · All</option>
              {roles.map((role) => (
                <option key={role} value={role}>
                  {role}
                </option>
              ))}
            </select>
          </div>
        )}
        {table.small_sample && <em>Small sample</em>}
        {table.partial_coverage && ["pick", "ban_made", "ban_faced"].includes(table.metric) && (
          <em>Incomplete coverage</em>
        )}
      </div>
      {!ordered.length ? (
        <p>No comparable observations for this measure.</p>
      ) : (
        <table className={ranked ? "sc-detail" : undefined}>
          <thead>
            <tr>
              <th>{ranked ? "Champion" : "Evidence"}</th>
              {ranked ? (
                <>
                  {(Object.keys(columns) as (keyof typeof columns)[]).map((k) => (
                    <th key={k} aria-sort={sort[0]?.key === k ? sort[0].direction : "none"}>
                      {sortable(k, columns[k])}
                    </th>
                  ))}
                  <th aria-sort={sort[0] && sort[0].key in phases ? sort[0].direction : "none"}>
                    <div className="sc-slot-head">
                      <span
                        title={
                          "Games above, share of this champion’s verified " +
                          action +
                          (ban ? "s below. Sort by share." : "s below. Sort by games.")
                        }
                      >
                        {label}
                      </span>
                      {sortable("early", "1–3", "Early " + action + "s (1–3)")}
                      {sortable("late", "4–5", "Late " + action + "s (4–5)")}
                    </div>
                    {ban && (
                      <small>{table.metric === "ban_made" ? "Selected team bans" : "Opponent bans"}</small>
                    )}
                    {table.metric === "against" && <small>Opponent picks</small>}
                    {sort.some((r) => r.key in phases) && table.rows.some((r) => r.members?.length) && (
                      <small>Highest member count</small>
                    )}
                    <span className="sc-phases">
                      {sortable("first", "1", "First " + action + " (1)")}
                      {sortable("second", "2", "Second " + action + " (2)")}
                      {sortable("third", "3", "Third " + action + " (3)")}
                      {sortable("fourth", "4", "Fourth " + action + " (4)")}
                      {sortable("last", "5", "Last " + action + " (5)")}
                    </span>
                  </th>
                </>
              ) : (
                <>
                  <th>Games</th>
                  <th>Series</th>
                  <th>Share</th>
                </>
              )}
            </tr>
          </thead>
          <tbody>
            {ordered.map((row) =>
              ranked ? (
                <DetailRow key={row.selector} {...{ scope, table, row, inspect }} />
              ) : (
                <ReadRow key={row.selector} {...{ scope, table, row, inspect }} />
              ),
            )}
          </tbody>
        </table>
      )}
    </section>
  );
}

const views: Record<string, string[]> = {
  Champions: ["pick"],
  Duos: ["duo"],
  Trios: ["trio"],
  Compositions: ["composition"],
  "Played against": ["against"],
  "Bans made": ["ban_made"],
  "Bans received": ["ban_faced"],
  Pools: ["role_pool", "player_use"],
};

function TeamCard({
  opponent,
  scope,
  active,
  select,
}: {
  opponent: boolean;
  scope: WindowData;
  active: boolean;
  select: () => void;
}) {
  const role = opponent ? "Opponent" : "Our team";
  return (
    <section className={`di-card team-sample ${opponent ? "theirs" : "ours"} ${active ? "di-active" : ""}`}>
      <button className="di-name" aria-pressed={active} aria-label={scope.team.name} onClick={select}>
        <span className="eyebrow">{role}</span>
        <Crest teamId={scope.team.id} name={scope.team.name} />
        <b>{scope.team.name}</b>
        <strong>{count(scope.candidate)}</strong>
      </button>
    </section>
  );
}

function PageControls({
  page,
  total,
  go,
  label,
}: {
  page: number;
  total: number;
  go: (p: number) => void;
  label: string;
}) {
  if (total <= 5) return null;
  return (
    <div className="sc-pages">
      <button aria-label={"Previous " + label} disabled={!page} onClick={() => go(page - 1)}>
        ←
      </button>
      <small aria-live="polite">
        {page * 5 + 1}–{Math.min(total, page * 5 + 5)} / {total}
      </small>
      <button aria-label={"Next " + label} disabled={(page + 1) * 5 >= total} onClick={() => go(page + 1)}>
        →
      </button>
    </div>
  );
}

function PoolColumn({ scope, role, inspect }: { scope: WindowData; role: string; inspect: Inspect }) {
  const [player, setPlayer] = useState("");
  const [page, go] = useState(0);
  const players = scope.tables
    .filter((t) => t.metric === "role_player" && t.group === role && t.rows.length)
    .sort((a, b) => b.comparable.games - a.comparable.games);
  const table = player
    ? players.find((t) => t.rows[0].player_id === player)
    : tableOf(scope, "role_pool", role);
  return (
    <section className="di-card sc-pool">
      <h3>{role}</h3>
      {players.length > 1 ? (
        <select
          aria-label={role + " player"}
          value={player}
          onChange={(e) => {
            setPlayer(e.target.value);
            go(0);
          }}
        >
          <option value="">All players</option>
          {players.map((t) => (
            <option key={t.rows[0].player_id} value={t.rows[0].player_id!}>
              {t.rows[0].players[0]} · {t.comparable.games}
            </option>
          ))}
        </select>
      ) : (
        <div className="sc-player">{players[0]?.rows[0].players[0] ?? "No assigned player"}</div>
      )}
      {table && (
        <>
          <small>{count(table.comparable)}</small>
          <div className="sc-pool-head">
            <span>Champion</span>
            <span>Games</span>
            <span>Series</span>
            <span>P/R</span>
            <span>W/R</span>
          </div>
          {table.rows.slice(page * 5, page * 5 + 5).map((row) => {
            const stats = rowStats({ scope, table, row });
            return (
              <button
                className="sc-pool-pick"
                key={row.selector}
                onClick={() => inspect({ scope, table, row })}
              >
                <span className="sc-pool-name">
                  <Portrait name={row.label} />
                  {row.label}
                </span>
                <b>{row.positive.games}</b>
                <span>{row.positive.series}</span>
                <span className="sc-pr">{stats.pr ?? "—"}</span>
                <span className="sc-wr">{stats.wr ?? "—"}</span>
                <span className="sc-partners">
                  {row.partners?.map(({ names, games }) => (
                    <span
                      key={names.length}
                      title={row.label + " + " + names.join(" + ") + " · " + games + " games"}
                    >
                      {names.length === 1 ? "Duo" : "Trio"}
                      {names.map((name) => (
                        <span key={name} aria-label={name}>
                          <Portrait name={name} />
                        </span>
                      ))}{" "}
                      ×{games}
                    </span>
                  ))}
                </span>
              </button>
            );
          })}
          <PageControls {...{ page, go, total: table.rows.length, label: role + " picks" }} />
        </>
      )}
    </section>
  );
}

function Pools({ scope, inspect }: { scope: WindowData; inspect: Inspect }) {
  return (
    <div className="di-stack">
      <div className="di-between">
        <h2>{scope.team.name}</h2>
        <small>Games by assigned role · Most played first</small>
      </div>
      <div className="sc-pools">
        {roles.map((role) => (
          <PoolColumn {...{ role, scope, inspect }} key={role} />
        ))}
      </div>
    </div>
  );
}

function Drop({
  label,
  active,
  children,
  end = false,
}: {
  label: string;
  active: boolean;
  children: React.ReactNode;
  end?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    function outside(e: PointerEvent) {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  function close() {
    setOpen(false);
    trigger.current?.focus();
  }
  return (
    <div
      ref={root}
      className={"sc-drop" + (end ? " sc-end" : "")}
      onKeyDown={(e) => {
        if (e.key === "Escape") close();
      }}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false);
      }}
    >
      <button
        type="button"
        ref={trigger}
        aria-expanded={open}
        aria-controls={id}
        aria-pressed={active}
        onClick={() => setOpen(!open)}
      >
        {label} <span aria-hidden="true">⌄</span>
      </button>
      {open && (
        <div
          id={id}
          className="sc-options"
          onClick={(e) => {
            if ((e.target as HTMLElement).closest("button")) close();
          }}
        >
          {children}
        </div>
      )}
    </div>
  );
}

function ResponseBlock({ scope, table, inspect }: { scope: WindowData; table: Table; inspect: Inspect }) {
  const [index, show] = useState(0);
  const games = table.draft_indices ?? [];
  const draft = scope.drafts?.[games[index]];
  const result = scope.draft_results?.[games[index]];
  return (
    <div className="sc-block">
      {draft && (
        <div className="sc-replay">
          <DraftStrip draft={draft} highlights={table.response_turns} opposing={table.opposing_turns} />
          {games.length > 1 && (
            <div className="sc-pages">
              <button aria-label="Previous draft" disabled={!index} onClick={() => show(index - 1)}>
                ‹
              </button>
              <small aria-live="polite">
                {index + 1}/{games.length}
              </small>
              <button
                aria-label="Next draft"
                disabled={index + 1 >= games.length}
                onClick={() => show(index + 1)}
              >
                ›
              </button>
            </div>
          )}
          {result && <DraftResult team={scope.team} result={result} />}
        </div>
      )}
      <details>
        <summary>
          {table.group} · {count(table.comparable)}
        </summary>
        <Ranking scope={scope} table={table} inspect={inspect} />
      </details>
    </div>
  );
}

function Patterns({ scope, inspect }: { scope: WindowData; inspect: Inspect }) {
  const [query, search] = useState("");
  const [page, go] = useState(0);
  const [before, setBefore] = useState(false);
  const blocks = scope.tables
    .filter(
      (t) =>
        t.metric === "response" &&
        !!t.before === before &&
        t.group?.toLowerCase().includes(query.trim().toLowerCase()),
    )
    .sort((a, b) => b.comparable.games - a.comparable.games);
  return (
    <section className="di-stack">
      <article className="di-card">
        <div className="di-between">
          <h3>{scope.team.name} · Responses</h3>
          <input
            type="search"
            aria-label="Search opposing picks"
            placeholder="Search opposing picks"
            value={query}
            onChange={(e) => {
              search(e.target.value);
              go(0);
            }}
          />
        </div>
        <div className="di-between sc-sequence">
          <div className="di-tabs">
            {[false, true].map((value) => (
              <button
                key={String(value)}
                aria-pressed={before === value}
                onClick={() => {
                  setBefore(value);
                  go(0);
                }}
              >
                {value ? "Picked Before" : "Picked After"}
              </button>
            ))}
          </div>
          <small>
            {before ? (
              <>
                <b className="sc-answer-key">Team pick</b> → <b className="sc-trigger-key">Opposing pick</b>
              </>
            ) : (
              <>
                <b className="sc-trigger-key">Opposing pick</b> → <b className="sc-answer-key">Team pick</b>
              </>
            )}
          </small>
        </div>
        {!blocks.length && <small>No matching draft sequences.</small>}
        {blocks.slice(page * 5, page * 5 + 5).map((t) => (
          <ResponseBlock key={t.rows[0].selector} scope={scope} table={t} inspect={inspect} />
        ))}
        <PageControls {...{ page, go, total: blocks.length, label: "response blocks" }} />
      </article>
    </section>
  );
}

export default function ReportView({
  teamIndex,
  setTeam,
  view,
  setView,
  report,
  manual,
  invalidate,
  change,
  practice,
}: {
  teamIndex: number;
  setTeam: (i: number) => void;
  view: string;
  setView: (v: string) => void;
  practice: { catalog: Name[]; plan: Plan; step: 0 | 1 | 2; started: boolean };
  report: Report;
  manual: Pool | null;
  invalidate: (message: string) => void;
  change: (patch: Partial<Context>) => void;
}) {
  const [selection, inspect] = useState<Selection>();
  const [requestedGroup, split] = useState("");
  const windows = report.combined?.length ? report.combined : report.windows;
  const [rival, own] = windows;
  const scope = windows[teamIndex];
  const grouped = ["Champions", "Played against", "Bans made", "Bans received"].includes(view);
  const hasUnknown = scope.tables.some(
    (t) => views[view]?.includes(t.metric) && t.group === "Unknown side" && t.comparable.games > 0,
  );
  const group = requestedGroup === "Unknown side" && !hasUnknown ? "" : requestedGroup;
  const tables = scope.tables.filter(
    (t) => views[view]?.includes(t.metric) && (!grouped || t.group === (group || null)),
  );

  const breakdown = grouped && (
    <select
      aria-label="Break down observations"
      value={group}
      onChange={(event) => split(event.target.value)}
    >
      <option value="">All observations</option>
      {[
        "Blue",
        "Red",
        ...(hasUnknown ? ["Unknown side"] : []),
        "First pick",
        "Second pick",
      ].map((g) => (
        <option key={g}>{g}</option>
      ))}
    </select>
  );
  const meeting = tableOf(scope, "head_to_head");
  const lineupKey = teamIndex === 0 ? "rival_lineup" : "own_lineup";
  const lineups = [...(scope.lineup_choices ?? tableOf(scope, "lineup")?.rows ?? [])].sort(recentFirst);
  const selected = report.context[lineupKey];
  const patternViews = ["Responses", "Draft priorities"];
  const comparing = !!(manual || own);
  return (
    <>
      {(practice.started || practice.step === 2) && (
        <div hidden={practice.step !== 2}>
          <Simulator
            report={report}
            rival={rival}
            own={own}
            manual={manual}
            plan={practice.plan}
            catalog={practice.catalog}
            inspect={inspect}
          />
        </div>
      )}
      <div hidden={practice.step !== 1} className="di-stack" data-perspective={practice.plan.side}>
        <ScoutDashboard
          {...{ rival, own, manual, inspect, report }}
          plan={practice.plan}
          catalog={practice.catalog}
        />
        <div className="di-between sc-detail-heading">
          <h2 className="sc-detail-title">Detailed statistics</h2>
          {meeting?.rows[0] && (
            <button
              className="sc-meetings"
              onClick={() => inspect({ scope, table: meeting, row: meeting.rows[0] })}
            >
              Direct meetings · {count(meeting.rows[0].positive)} ↗
            </button>
          )}
        </div>
        <div className={own ? "di-pair" : ""}>
          {windows.map((w, i) => (
            <TeamCard
              opponent={i === 0}
              key={w.team.id}
              scope={w}
              active={teamIndex === i}
              select={() => {
                setTeam(i);
                if (requestedGroup === "Unknown side") split("");
                if (view === "Compare") setView("Champions");
              }}
            />
          ))}
        </div>
        <div className="di-tabs sc-nav" aria-label="Analysis views">
          {[...Object.keys(views), ...(comparing ? ["Compare"] : [])].map((label) => (
            <button
              key={label}
              aria-pressed={label === view}
              onClick={() => {
                setView(label);
                split("");
              }}
            >
              {label}
            </button>
          ))}
          <Drop label="Draft patterns" active={patternViews.includes(view)}>
            {patternViews.map((name) => (
              <button
                key={name}
                aria-pressed={name === view}
                onClick={() => {
                  setView(name);
                  split("");
                }}
              >
                {name}
              </button>
            ))}
          </Drop>
          <Drop label={selected ? "Observed lineup · " + selected.length : "Observed lineup"} active={!!selected} end>
            <button aria-pressed={!selected} onClick={() => selected && change({ [lineupKey]: null })}>
              All lineups
            </button>
            {lineups.map((r) => (
              <button
                key={r.lineup_ids.join(",")}
                aria-pressed={selected?.some(ids => JSON.stringify(ids) === JSON.stringify(r.lineup_ids)) ?? false}
                onClick={() => {
                  change({ [lineupKey]: toggleLineup(selected, r.lineup_ids) });
                }}
              >
                {r.label}
                <small>{count(r.positive)}</small>
              </button>
            ))}
            {!lineups.length && <small>No complete five-player roster in this sample.</small>}
          </Drop>
        </div>
        {view === "Pools" ? (
          <Pools key={scope.team.id} scope={scope} inspect={inspect} />
        ) : view === "Responses" ? (
          <Patterns scope={scope} inspect={inspect} key={scope.team.id} />
        ) : view === "Draft priorities" ? (
          <PreparationReview position={practice.plan.position} {...{ report, rival, own, manual, inspect }} catalog={practice.catalog} />
        ) : view === "Compare" ? (
          <Comparison {...{ rival, own, manual, inspect }} />
        ) : (
          <div className="di-grid sc-full">
            <article className="di-card">
              {(!scope.candidate.games || !tables.length) && (
                <div className="di-between">
                  <h2>{scope.team.name}</h2>
                  {breakdown}
                </div>
              )}
              {!scope.candidate.games ? (
                <p role="status">No games match this window. Review the date, category and roster filters.</p>
              ) : !tables.length ? (
                <p role="status">No comparable evidence for this selection.</p>
              ) : (
                tables.map((table, i) => (
                  <Ranking
                    key={scope.team.id + table.metric + group + i}
                    heading={i === 0 && <h2>{scope.team.name}</h2>}
                    breakdown={i === 0 && breakdown}
                    scope={scope}
                    table={table}
                    inspect={inspect}
                  />
                ))
              )}
            </article>
          </div>
        )}
      </div>
      {selection && (
        <Drilldown
          selection={selection}
          report={report}
          close={() => inspect(undefined)}
          invalidate={invalidate}
        />
      )}
    </>
  );
}
