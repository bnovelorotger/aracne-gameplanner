"use client";
import { useEffect, useId, useState } from "react";
import {
  tableOf,
  type WindowData,
  type Outcome,
  type Name,
  type Pool,
  type Row,
  type Selection,
  type Report,
} from "@/lib/draft";
import { matchupPools } from "@/lib/draft-pools";
import { knownDraftEdition, openingBanOrder } from "@/lib/ban-clean";
import { useBanReview } from "./use-ban-review";
import { review, type Option } from "@/lib/draft-recommendations";
import type { Plan } from "@/lib/draft-simulation";
import { Crest, Portrait } from "./draft-art";
import GamePlan, { smallSample } from "./game-plan";
import "./scout.css";

type Props = {
  rival: WindowData;
  own?: WindowData;
  manual: Pool | null;
  catalog: Name[];
  plan: Plan;
  inspect: (s: Selection) => void;
  report: Report;
};
const pct = (n: number, d: number) => (d ? Math.round((n * 1000) / d) / 10 + "%" : "—");
export function resultText(r?: Outcome | null) {
  return r?.wins == null ? "Result unavailable" : pct(r.wins, r.outcomes) + " · " + r.wins + "/" + r.outcomes;
}
export function rowStats(selection?: Selection) {
  if (!selection) return {};
  const { scope, table, row } = selection;
  const banned = table.metric === "ban_made" || table.metric === "ban_faced";
  const against = table.metric === "against" || table.metric === "ban_made";
  const combo = !!row.members?.length;
  const picks = banned ? tableOf(scope, against ? "against" : "pick", table.group) : table;
  const bans = tableOf(scope, against ? "ban_made" : "ban_faced", table.group);
  const pick = banned ? picks?.rows.find((r) => r.champion_id === row.champion_id) : row;
  const banGames = combo
    ? row.member_ban_games
    : banned
      ? row.positive.games
      : (bans?.rows.find((r) => r.champion_id === row.champion_id)?.positive.games ?? 0);
  const assignment = Object.entries(row.splits ?? {})
    .filter(([key]) => key !== "Unresolved")
    .sort((a, b) => b[1].games - a[1].games)[0]?.[0];
  return {
    position: combo ? assignment : pick?.roles.join(" / "),
    games: row.positive.games,
    slots: row.slots,
    series: row.positive.series,
    pickRate: picks?.comparable.games ? (pick?.positive.games ?? 0) / picks.comparable.games : null,
    winRate: row.record?.wins != null && row.record.outcomes ? row.record.wins / row.record.outcomes : null,
    banRate: bans?.comparable.games && banGames != null ? banGames / bans.comparable.games : null,
    pr: picks && pct(pick?.positive.games ?? 0, picks.comparable.games),
    wr: row.record?.wins != null ? pct(row.record.wins, row.record.outcomes) : undefined,
    br: bans && banGames != null ? pct(banGames, bans.comparable.games) : undefined,
    pickLabel: combo ? "Picked together" : against ? "Picked against this team" : "Picked by this team",
    banLabel: combo
      ? "At least one member banned against this team"
      : against
        ? "Banned by this team"
        : "Banned against this team",
    winLabel: banned
      ? "Team wins when banned"
      : against
        ? "Team wins against this pick"
        : "Team wins with this pick",
  };
}

function StatHead({ label = "Champion" }: { label?: string }) {
  return (
    <div className="sc-columns sc-head">
      <span>{label}</span>
      <span>Games</span>
      <span>Series</span>
      <span title="Pick rate">P/R</span>
      <span title="Win rate">W/R</span>
      <span title="Ban rate">B/R</span>
    </div>
  );
}

function StatRow({
  name,
  selection,
  inspect,
  roles,
}: {
  name: string;
  selection?: Selection;
  inspect: Props["inspect"];
  roles?: string[];
}) {
  const stats = rowStats(selection);
  const sparse = selection && smallSample(selection);
  const position = stats.position || roles?.join(" / ") || "—";
  return (
    <button
      className="sc-item sc-stat sc-columns"
      disabled={!selection}
      onClick={() => selection && inspect(selection)}
    >
      <span className="sc-line">
        <span className="sc-icons">
          {name.split(" + ").map((n) => (
            <Portrait key={n} name={n} />
          ))}
        </span>
        <span className="sc-champ">
          {name}
          <small
            title="Position based on recorded picks or declared roles"
            aria-label={"Position " + position}
          >
            {position}
          </small>
        </span>
      </span>
      <span className="sc-games" data-sparse={sparse} title={sparse ? "Small sample · fewer than 10 games or 3 series" : "Games"}>
        {stats.games ?? "—"}
      </span>
      <span title="Series">{stats.series ?? "—"}</span>
      <span className="sc-rates">
        <strong className="sc-pr" title={stats.pickLabel}>
          {stats.pr ?? "—"}
        </strong>
        <strong className="sc-wr" title={selection ? selection.scope.team.name + " · " + stats.winLabel : stats.winLabel}>
          {stats.wr ?? "—"}
        </strong>
        <strong className="sc-br" title={stats.banLabel}>
          {stats.br ?? "—"}
        </strong>
      </span>
    </button>
  );
}
function Legend({ label, hint }: { label: string; hint: string }) {
  const id = useId();
  const [visible, show] = useState(false);
  useEffect(() => {
    if (!visible) return;
    const dismiss = (e: KeyboardEvent) => {
      if (e.key === "Escape") show(false);
    };
    document.addEventListener("keydown", dismiss);
    return () => document.removeEventListener("keydown", dismiss);
  }, [visible]);
  return (
    <span
      onPointerEnter={(e) => {
        if (e.pointerType === "mouse") show(true);
      }}
      onPointerLeave={(e) => {
        if (e.pointerType === "mouse") show(false);
      }}
    >
      <button
        type="button"
        aria-describedby={id}
        onFocus={() => show(true)}
        onClick={() => show(true)}
        onBlur={() => show(false)}
      >
        {label}
      </button>
      <span id={id} role="tooltip" hidden={!visible}>
        {hint}
      </span>
    </span>
  );
}
function Radar({ scope }: { scope: WindowData }) {
  const axes = scope.axes ?? [];
  const ready = axes.length >= 3 && axes.every((a) => a.overall != null);
  const wins = ready && axes.every((a) => a.victories != null);
  function point(i: number, r: number) {
    const theta = (2 * Math.PI * i) / axes.length;
    return [190 + r * Math.sin(theta), 124 - r * Math.cos(theta)];
  }
  const shape = (value: (i: number) => number) =>
    axes.map((_, i) => point(i, value(i) * 0.88).join(",")).join(" ");
  if (!ready)
    return (
      <div className="sc-fallback">
        <div className="sc-results">
          <strong>{scope.record?.wins != null ? pct(scope.record.wins, scope.record.outcomes) : "—"}</strong>
          <span>Win rate</span>
        </div>
        {["pick", "ban_made", "first_team_pick"].map((m, i) => {
          const table = tableOf(scope, m)!;
          const r = table.rows.find((x) => x.positive.games);
          if (!r) return null;
          const share = pct(r.positive.games, table.comparable.games);
          return (
            <div key={m} className="sc-meter">
              <span>{["Most picked", "Most banned", "First team pick"][i]}</span>
              <b>{r.label}</b>
              <strong>{share}</strong>
              <i style={{ width: share }} />
            </div>
          );
        })}
        <small>Radar unavailable · Insufficient data for a complete profile.</small>
      </div>
    );
  return (
    <>
      <svg
        className="sc-radar"
        viewBox="0 0 380 250"
        role="img"
        aria-label={
          "Team identity" +
          (wins ? " and winning profile" : "") +
          " · peer percentiles. " +
          axes.map((a) => a.name + " " + a.overall + (wins ? " / " + a.victories : "")).join(", ")
        }
      >
        {[25, 50, 75, 100].map((n) => (
          <polygon key={n} points={shape(() => n)} fill="none" stroke="var(--stroke)" />
        ))}
        {axes.map((a, i) => {
          const [x, y] = point(i, 88),
            [tx, ty] = point(i, 110);
          return (
            <g key={a.name}>
              <line x1="190" y1="124" x2={x} y2={y} stroke="var(--stroke)" />
              <text
                x={Math.abs(x - 190) > 70 ? x + (x > 190 ? 9 : -9) : tx}
                y={ty + 4}
                textAnchor={Math.abs(x - 190) > 70 ? (x > 190 ? "start" : "end") : "middle"}
                fill={a.highlighted ? "#66e0c3" : "currentColor"}
              >
                {a.name}
                {a.highlighted ? " ✦" : ""}
              </text>
            </g>
          );
        })}
        <polygon points={shape((i) => axes[i].overall!)} stroke="#b7a0ff" fill="#b7a0ff35" strokeWidth="2" />
        {wins && (
          <polygon
            points={shape((i) => axes[i].victories!)}
            stroke="#66e0c3"
            fill="#66e0c322"
            strokeDasharray="5 3"
            strokeWidth="2"
          />
        )}
      </svg>
      <div className="sc-legend">
        <Legend label="Team identity" hint="Typical performance in all selected games." />
        {wins ? (
          <Legend label="Winning profile" hint="Typical performance in victories only." />
        ) : (
          <span>More wins needed</span>
        )}
      </div>
    </>
  );
}
export function ScoutDashboard({ rival, own, manual, inspect, report, plan, catalog }: Props) {
  const pools = matchupPools(rival, own, manual);
  const ctx = report.context;
  const state = {
    actor: "us" as const,
    pools,
    names: new Map(catalog.map((c) => [c.id, c])),
    used: new Set<string>(),
    played: [],
    rival,
    own,
    knownEdition: knownDraftEdition(ctx),
  };
  const picks = review({ ...state, kind: "Pick" }).options;
  const banReview = useBanReview({ ...state, kind: "Ban" }, report, openingBanOrder(plan.position,"us"))!;
  const bans = banReview.options;
  const rows = (metric: string) => tableOf(rival, metric)?.rows.filter((r) => r.positive.games) ?? [];
  const versus = rows("against").filter((r) =>
    r.record?.outcomes && r.record.wins != null && r.record.lower != null && r.record.upper != null,
  );
  const best = [...versus].sort((a, b) => b.record!.lower! - a.record!.lower!);
  const worst = [...versus].sort((a, b) => a.record!.upper! - b.record!.upper!);
  const strongest = best.filter((r) => r.record!.lower! > 0.5);
  const weakest = worst.filter((r) => r.record!.upper! < 0.5);
  const opportunities = worst.filter(
    (r) => pools.us.ids.size && r.champion_id && !pools.us.ids.has(r.champion_id) && r.record!.upper! < 0.5,
  );
  const combos = [...rows("duo"), ...rows("trio")].sort(
    (a, b) => b.positive.games - a.positive.games || b.positive.series - a.positive.series,
  );
  const duo = combos.filter((r) => r.members?.length === 2);
  const trio = combos.filter((r) => r.members?.length === 3);
  const mix = [...duo.slice(0, 2), ...trio.slice(0, 1)];
  function list(metric: string, items: Row[], limit = 3) {
    if (!items.length) return <small>Insufficient evidence</small>;
    return (
      <>
        {metric !== "first_team_pick" && (
          <StatHead
            label={metric === "ban_made" ? "Made" : metric === "ban_faced" ? "Received" : "Champion"}
          />
        )}
        {items.slice(0, limit).map((r) => {
          const table = tableOf(rival, r.members?.length === 3 ? "trio" : metric)!;
          if (metric !== "first_team_pick")
            return (
              <StatRow
                name={r.label}
                selection={{ scope: rival, table, row: r }}
                inspect={inspect}
                key={r.selector}
              />
            );
          return (
            <button
              className="sc-item"
              key={r.selector}
              onClick={() => inspect({ scope: rival, table, row: r })}
            >
              <span className="sc-icons">
                {r.label.split(" + ").map((n) => (
                  <Portrait key={n} name={n} />
                ))}
              </span>
              <span>{r.label}</span>
              <b>{pct(r.positive.games, table.comparable.games)}</b>
            </button>
          );
        })}
      </>
    );
  }
  function choices(items: Option[]) {
    if (!items.length)
      return (
        <small>
          {pools.us.ids.size ? "No eligible picks" : "Select a team or declare a pool to see your picks."}
        </small>
      );
    return (
      <>
        <StatHead />
        {items.slice(0, 3).map((o) => (
          <StatRow key={o.id} name={o.name} roles={o.roles} selection={o.primary} inspect={inspect} />
        ))}
      </>
    );
  }
  return (
    <div className="sc-board">
      <GamePlan rival={rival} own={own} picks={picks} plan={plan} manual={!!manual} inspect={inspect} />
      <div className="sc-grid">
        <section className="sc-box sc-picks">
          <h3>Suggested picks</h3>
          {own || manual ? <small>{own ? `Our picks · ${own.team.name}` : "Manual pool · No recorded results"}</small> : null}
          {choices(picks)}
          {!!opportunities.length && (
            <>
              <h4>Training opportunities</h4>
              <small>Outside your recorded pool · Rival win rate against</small>
              {list("against", opportunities, 2)}
            </>
          )}
        </section>
        <section className="sc-box sc-results-card">
          <h3>Rival wins most against</h3>
          <small title={!strongest.length ? "Exploratory results only" : undefined}>{rival.team.name} wins</small>
          {list(
            "against",
            strongest.length ? strongest : best.filter((r) => r.record!.wins! * 2 > r.record!.outcomes),
          )}
        </section>
        <section className="sc-box sc-results-card">
          <h3>Rival wins least against</h3>
          <small title={!weakest.length ? "Exploratory results only" : undefined}>{rival.team.name} wins</small>
          {list(
            "against",
            weakest.length ? weakest : worst.filter((r) => r.record!.wins! * 2 < r.record!.outcomes),
          )}
        </section>
        <aside className="sc-box sc-profile">
          <div className="sc-heading">
            <Crest teamId={rival.team.id} name={rival.team.name} />
            <div>
              <h2>{rival.team.name}</h2>
              <small>
                {plan.side === "Blue" ? "Red" : "Blue"} side
                {plan.format !== "Undecided" && " · " + plan.format}
              </small>
            </div>
          </div>
          <Radar scope={rival} />
        </aside>
        <section className="sc-box sc-pairs">
          <h3>Rival combinations</h3>
          <small>{rival.team.name}</small>
          {list("duo", mix)}
        </section>
        <section className="sc-box sc-ban-targets" data-ban-mode={banReview.banMode}>
          <h3>Suggested bans</h3>
          <small>Rival picks · {rival.team.name}</small>
          {bans.length ? choices(bans) : <small>No eligible bans</small>}
          {banReview.banMode === "B12" && <small>Targets rival picks while protecting your champion pool.</small>}
        </section>
        <section className="sc-box sc-ban-history">
          <h3>Ban history</h3>
          <small>{rival.team.name} · Bans made and received</small>
          <div className="sc-bans">
            <div>
              {!rows("ban_made").length && <small>Made · </small>}
              {list("ban_made", rows("ban_made"))}
            </div>
            <div>
              {!rows("ban_faced").length && <small>Received · </small>}
              {list("ban_faced", rows("ban_faced"))}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
