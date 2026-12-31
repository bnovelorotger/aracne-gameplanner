"use client";

import { knownDraftEdition, openingBanOrder } from "@/lib/ban-clean";
import { useBanReview } from "./use-ban-review";
import { Crest, Portrait } from "./draft-art";
import { useRef, useState } from "react";
import {
  count,
  historyLabel,
  metricNames,
  tableOf,
  type Name,
  type Pool,
  type Report,
  type Selection,
  type WindowData,
} from "@/lib/draft";
import { matchupPools } from "@/lib/draft-pools";
import {
  review,
  alternatives,
  consequence,
  evidenceFor,
  type Group,
  type ReviewState,
} from "@/lib/draft-recommendations";
import type { Actor, Kind } from "@/lib/draft-simulation";
import "./draft-recommendations.css";

type Base = { report: Report; rival: WindowData; own?: WindowData; inspect: (s: Selection) => void };
type Props = Base & Omit<ReviewState, "knownEdition"> & { stage?: (id: string) => void; selected?: string };
const groups: Record<Group, string> = {
  shared: "Repeated by both",
  repeat: "Repeated pick",
  manual: "Declared",
  example: "Example only",
};

export function PreparationReview({
  manual,
  catalog,
  position,
  ...base
}: Base & { manual: Pool | null; catalog: Name[]; position: string }) {
  const [selected, select] = useState<{ actor: Actor; kind: Kind; id: string }>();
  const opener = useRef<HTMLButtonElement | null>(null);
  const pools = matchupPools(base.rival, base.own, manual);
  const names = new Map(catalog.map((c) => [c.id, c]));
  const knownEdition = knownDraftEdition(base.report.context);
  const initial = { kind:"Ban" as const, pools,names,knownEdition,used:new Set<string>(),played:[],
    own:base.own,rival:base.rival };
  const banReviews = {
    us:useBanReview({...initial, actor:"us"},base.report,openingBanOrder(position,"us"))!,
    them:useBanReview({...initial,actor:"them"},base.report,openingBanOrder(position,"them"))!,
  };
  const teams = (["us", "them"] as const).map((actor) => ({
    actor,
    team: pools[actor],
    lists: (["Pick", "Ban"] as const).map((kind) => {
      const state: ReviewState = {
        actor,
        kind,
        pools,
        names,
        knownEdition,
        used: new Set(),
        played: [],
        own: base.own,
        rival: base.rival,
      };
      return { state, analysis: kind === "Ban" ? banReviews[actor] : review(state) };
    }),
  }));
  const detail = teams
    .find((t) => t.actor === selected?.actor)
    ?.lists.find((l) => l.state.kind === selected?.kind);
  return (
    <section className="di-stack" aria-label="Draft priorities">
      <div className="dp-grid">
        {teams.map(({ actor, team, lists }) => (
          <article key={actor} className="di-card dp-team" data-team={actor}>
            <div className="dp-heading">
              <Crest name={team.label} teamId={team.teamId} />
              <div>
                <small>{actor === "us" ? "Our team" : "Opponent"}</small>
                <h3>{team.label}</h3>
              </div>
            </div>
            <div className="dp-lists">
              {lists.map(({ state, analysis }) => {
                const { kind } = state;
                const { options, focus } = analysis;
                const scope = analysis.scopes[focus];
                const sample = scope && tableOf(scope, "pick")?.small_sample;
                return (
                  <section key={kind} aria-label={team.label + " · " + kind}>
                    <h4>{kind === "Pick" ? "Picks" : "Bans " + (banReviews[actor].banMode ?? "")}</h4>
                    {!options.length && <small>No picks recorded for {pools[focus].label}.</small>}
                    {options.slice(0, 3).map((o) => (
                      <button
                        type="button"
                        className="dp-option"
                        key={o.id}
                        aria-label={"Review " + o.name}
                        aria-expanded={
                          selected?.actor === actor && selected.kind === kind && selected.id === o.id
                        }
                        onClick={(e) => {
                          opener.current = e.currentTarget;
                          select({ actor, kind, id: o.id });
                        }}
                      >
                        <Portrait name={o.name} />
                        <span>
                          <b>{o.name}</b>
                          <small>{o.roles.join(" / ") || "—"}</small>
                        </span>
                        <small
                          title={
                            o.primary
                              ? pools[focus].label + " · " + count(o.primary.row.positive)
                              : groups[o.group]
                          }
                        >
                          {o.group === "example"
                            ? "Example"
                            : o.group === "manual"
                              ? "Manual"
                              : o.group === "shared"
                                ? "Shared"
                                : o.primary?.row.positive.games + " G"}
                        </small>
                      </button>
                    ))}
                    {!!options.length && (
                      <div className="dp-foot">
                        <small>
                          {sample ? "Small sample" : options[0].group === "manual" ? "Manual pool" : ""}
                        </small>
                        <button
                          type="button"
                          className="di-link"
                          onClick={(e) => {
                            opener.current = e.currentTarget;
                            select({ actor, kind, id: options[0].id });
                          }}
                        >
                          View all ({options.length}) ↗
                        </button>
                      </div>
                    )}
                  </section>
                );
              })}
            </div>
          </article>
        ))}
      </div>
      {detail && selected && (
        <section
          className="di-card dr"
          key={selected.actor + selected.kind + selected.id}
          aria-label="Priority details"
        >
          <div className="di-between">
            <h3>
              {pools[selected.actor].label} · {selected.kind} priorities
            </h3>
            <button
              type="button"
              ref={(el) => {
                if (el && !el.dataset.ready) {
                  el.dataset.ready = "true";
                  el.focus();
                  el.closest("section")?.scrollIntoView({ block: "start" });
                }
              }}
              onClick={() => {
                select(undefined);
                opener.current?.focus();
              }}
            >
              Close
            </button>
          </div>
          {selected.actor === "them" && (
            <p>
              Likely {selected.kind.toLowerCase()}s ·{" "}
              {detail.analysis.likely.map((r) => r.label).join(" · ") || "Limited history"}
            </p>
          )}
          <Options
            state={detail.state}
            analysis={detail.analysis}
            inspect={base.inspect}
            selected={selected.id}
          />
        </section>
      )}
    </section>
  );
}

function EvidenceLine({ proof, inspect }: { proof: Selection; inspect: Base["inspect"] }) {
  const { table, row } = proof;
  const label =
    table.metric === "player_use"
      ? row.label
      : [metricNames[table.metric], table.group].filter(Boolean).join(" · ");
  return (
    <button className="dr-proof" onClick={() => inspect(proof)}>
      <b>{label} ↗</b>
      <span>
        {row.positive.games ? count(row.positive) + " / " + count(table.comparable) : "Partial evidence only"}
        {!!row.partial.games && <small>Partial lists · {count(row.partial)}</small>}
        {table.small_sample && <small>Small sample</small>}
        {table.partial_coverage && <small>Partial coverage</small>}
      </span>
    </button>
  );
}

function Impact({
  state,
  side,
  id,
  inspect,
}: {
  state: ReviewState;
  side: Actor;
  id: string;
  inspect: Base["inspect"];
}) {
  const pool = state.pools[side],
    scope = side === "us" ? state.own : state.rival;
  if (!scope && !pool.ids.size) return null;
  const result = consequence(state, side, id);
  const list = (ids: Iterable<string>) =>
    Array.from(ids, (x) => state.names.get(x)?.name).join(", ") || "None open";
  const proofs = scope ? evidenceFor(scope, id) : [];
  const main = proofs.filter(
    (p) => !p.table.group && ["pick", "ban_made", "ban_faced"].includes(p.table.metric),
  );
  const extra = proofs.filter((p) => !main.includes(p));
  const pickTable = scope && tableOf(scope, "pick");
  const link = (proof: Selection) => <EvidenceLine key={proof.row.selector} {...{ proof, inspect }} />;
  return (
    <article>
      <h3>
        {pool.label} · {state.actor === side ? "Acting" : "Opposing"} team
      </h3>
      {scope && pickTable ? (
        <>
          <small>
            {count(scope.candidate)} in scope · {scope.candidate.games - pickTable.comparable.games} games
            excluded from pick counts
          </small>
          {main.map(link)}
          {!main.some((p) => p.table.metric === "pick") && <p>No documented pick in this sample.</p>}
          <details>
            <summary>Players, roles, draft order & filters</summary>
            {extra.length ? extra.map(link) : <p>No further evidence for this champion.</p>}
            <small>Window checks · Counts may overlap</small>
            <small>
              {Object.entries(scope.exclusions)
                .map(([field, n]) => field.replaceAll("_", " ") + " " + n)
                .join(" · ")}
            </small>
          </details>
        </>
      ) : (
        <p>Manual pool · Declared roles only. No historical counts.</p>
      )}
      {pool.ids.size ? (
        <>
          <p>
            <strong>
              {result.before.size} → {result.after.size} open
            </strong>{" "}
            ·{" "}
            {result.secured
              ? "Secured by this pick"
              : result.before.has(id)
                ? "Removed from pool"
                : "Outside this pool"}
          </p>
          {result.roles
            .filter((r) => r.known && (r.before.includes(id) || r.after.length === 1))
            .map((r) => (
              <small key={r.role}>
                {r.role} · {r.before.length} → {r.after.length} · {list(r.after)}
              </small>
            ))}
          <small className={result.possible ? "di-cyan" : "dr-warning"}>
            {result.possible
              ? "Five distinct roles still covered"
              : result.wasPossible
                ? "Loses five-role coverage"
                : "Five-role coverage undocumented"}{" "}
            · Includes locked picks
          </small>
          <details>
            <summary>All remaining choices</summary>
            <p>Before · {list(result.before)}</p>
            <p>After · {list(result.after)}</p>
            {result.roles.map((r) => (
              <p key={r.role}>
                {r.role} · {r.known ? list(r.after) : "Unknown"}
              </p>
            ))}
          </details>
        </>
      ) : (
        <p>No documented pool for this sample.</p>
      )}
    </article>
  );
}

type Analysis = ReturnType<typeof review> & {banMode?: string};
function Options({
  state,
  analysis,
  inspect,
  stage,
  selected,
}: Pick<Props, "inspect" | "stage" | "selected"> & { state: ReviewState; analysis: Analysis }) {
  const { options, focus, secondary } = analysis;
  const [choice, choose] = useState(selected);
  const item = options.find((o) => o.id === choice) ?? options[0];
  if (!item)
    return (
      <p>
        No further choices documented for {state.pools[focus].label}. You can still browse open champions in
        practice.
      </p>
    );
  const fallback = alternatives(item, options);
  const owner = state.pools[focus].label;
  const reason = item.cleanRank
    ? "B12 #" + item.cleanRank + " · Ranked for rival pick potential and own-pool protection." +
      (!item.primary ? " No opponent pick recorded in this sample." : item.gaps.length ? " Limited evidence: " + item.gaps.join(", ") : "")
    : item.group === "manual"
      ? "Declared in the manual pool. No frequency available."
      : item.group === "example"
        ? "Example only · " + item.gaps.join(" · ")
        : state.kind === "Ban"
          ? "Remove a repeated pick from " + owner + ". Bans faced are context only."
          : item.group === "shared"
            ? "Both teams repeatedly picked this champion. Taking it removes a shared option."
            : owner + " picked this champion across multiple series.";
  return (
    <>
      <div className="dr-options" role="group" aria-label="Open candidates">
        {options.map((o) => (
          <button
            key={o.id}
            aria-label={"Review " + o.name}
            aria-pressed={o === item}
            data-group={o.group}
            onClick={() => choose(o.id)}
          >
            <small>{groups[o.group]}</small>
            <b>{o.name}</b>
            <small>{o.primary ? count(o.primary.row.positive) : o.roles.join(" / ")}</small>
          </button>
        ))}
      </div>
      <div className="di-between">
        <div>
          <h2 aria-live="polite">
            {item.name} · {item.roles.join(" / ") || "Role unknown"}
          </h2>
          <p>{reason}</p>
          {item.banFactors && (
            <small>
              {[
                ["Ban history", item.banFactors.history],
                ["Player reliance", item.banFactors.dependence],
                ["Limited substitutes", item.banFactors.scarcity],
                ["Early pick risk", item.banFactors.exposure],
              ]
                .filter(([, v]) => v != null)
                .map(([label, v]) => label + " " + Math.round(Number(v) * 100) + "/100")
                .join(" · ")}
            </small>
          )}
          {item.overlap && item.group !== "shared" && (
            <p className="dr-warning">
              Also removes an option for {state.pools[secondary].label} ·{" "}
              {item.repeatedBoth ? "Repeated by both" : "Pool overlap"}
            </p>
          )}
        </div>
        {stage && (
          <button className="di-primary" disabled={selected === item.id} onClick={() => stage(item.id)}>
            {selected === item.id ? "Staged " : "Stage "}
            {item.name}
          </button>
        )}
      </div>
      <div className="dr-impact">
        {[focus, secondary].map((side) => (
          <Impact key={side} {...{ state, side, inspect }} id={item.id} />
        ))}
      </div>
      <h3>{fallback.sameRole ? "Alternatives in the same role" : "Other open pool choices"}</h3>
      <div className="dr-alternatives">
        {fallback.items.length ? (
          fallback.items.map((o) => (
            <button key={o.id} onClick={() => choose(o.id)}>
              {o.name} · {groups[o.group]}
            </button>
          ))
        ) : (
          <span>No documented alternative remains.</span>
        )}
      </div>
    </>
  );
}

export function TurnReview(
  props: Props & {
    analysis: Analysis;
    expanded: boolean;
    expand: (open: boolean) => void;
    knownEdition: boolean;
  },
) {
  const { report, actor, kind, pools, played, selected, stage, inspect, rival } = props;
  const { analysis, expanded, expand } = props;
  const state = props;
  const clean = analysis.banMode === "B12";
  const supported = clean ? analysis.options : analysis.options.filter((o) => o.group === "repeat" || o.group === "shared");
  const leader = supported[0];
  const tied = clean ? supported.slice(0, 1) : supported.filter(
    (o) =>
      o.priority === leader.priority &&
      o.group === leader.group &&
      o.primary?.row.positive.games === leader.primary?.row.positive.games &&
      o.primary?.row.positive.series === leader.primary?.row.positive.series,
  );

  const scope = analysis.scopes[analysis.focus];
  const compact = stage && !expanded;
  const trends = analysis.trends;
  const action = kind === "Pick" ? "picks" : "bans";
  const heading = trends.length
    ? "Likely opponent " + action
    : actor === "them"
      ? "Opponent " + action + " · Alternatives"
      : kind === "Ban"
        ? "Suggested bans"
        : "Suggested picks";
  const shortlist = trends.length
    ? trends.map((t) => ({ ...t, detail: t.games + (kind === "Ban" ? " bans" : " picks") }))
    : analysis.options.slice(0, 6).map((o) => ({
        id: o.id,
        name: o.name,
        detail:
          (o.cleanRank ? "#" + o.cleanRank : o.group === "example" ? "Example" : groups[o.group]) +
          (o.primary ? " " + o.primary.row.positive.games + "/" + o.primary.table.comparable.games : ""),
      }));
  const sample = trends.length
    ? tableOf(rival, kind === "Ban" ? "ban_made" : "pick")
    : scope && tableOf(scope, "pick");
  return (
    <section className="di-card dr" data-ban-mode={analysis.banMode} aria-label="Draft recommendations">
      <div className="di-between">
        {compact ? (
          <strong className={leader || trends.length ? "" : "dr-warning"}>
            {heading}
            {!trends.length && !leader && (analysis.options.length ? " · Examples only" : " · No evidence")}
            {sample?.small_sample && " · Small sample"}
          </strong>
        ) : (
          <div>
            <h3>
              {kind} review · {pools[actor].label} {analysis.banMode}
            </h3>
            <p>
              {leader ? (
                <>
                  <strong>
                    {tied.length > 3 ? tied.length + " tied" : tied.map((o) => o.name).join(" / ")}
                  </strong>{" "}
                  · {groups[leader.group]} · {pools[analysis.focus].label} ·{" "}
                  {leader.primary ? count(leader.primary.row.positive) : "No recorded pick"}
                  {tied.length > 1 ? " each" : ""} · {supported.length} {clean ? "ranked" : "supported"}
                </>
              ) : analysis.options.length ? (
                "No supported priority · Examples or declared choices only"
              ) : (
                "No further choices documented"
              )}
              {scope && tableOf(scope, "pick")?.small_sample && " · Small sample"}
            </p>
          </div>
        )}
        {stage && (
          <button aria-expanded={expanded} onClick={() => expand(!expanded)}>
            {expanded ? "Hide recommendations" : "Review options"}
          </button>
        )}
      </div>
      {actor === "them" && expanded && (
        <div className="sc-opponent">
          <span>
            <b>Likely {kind === "Pick" ? "picks" : "bans"}</b>{" "}
            {analysis.likely.map((r) => r.label + " (" + r.positive.games + ")").join(" · ") ||
              "Limited history"}
          </span>
          <span>
            <b>Biggest threats</b>{" "}
            {supported
              .slice(0, 3)
              .map((o) => o.name)
              .join(" · ") || "Insufficient evidence"}
          </span>
        </div>
      )}
      {stage && shortlist.length > 0 && (
        <div className="rec-strip" aria-label="Turn shortlist">
          {shortlist.map((o) => (
            <button
              key={o.id}
              aria-label={"Preview " + o.name}
              aria-pressed={selected === o.id}
              onClick={() => stage(o.id)}
            >
              <Portrait name={o.name} />
              <span>
                <b>{o.name}</b>
                <small>{o.detail}</small>
              </span>
            </button>
          ))}
        </div>
      )}
      {expanded && (
        <>
          <small>
            {historyLabel(report.context, rival)} · {kind === "Ban" ? "Target" : "Pick pool"} ·{" "}
            {pools[analysis.focus].label}
          </small>
          <small>
            {report.context.date_from ?? "Start"} – {report.context.date_to ?? "Latest"} UTC ·{" "}
            {report.context.format_label ?? "All formats"} · {report.context.history_side ?? "All sides"}
            {(report.context.rival_lineup || report.context.own_lineup) && " · Lineup filtered"}
          </small>
          <details>
            <summary>How these options are ordered</summary>
            <p>
              {clean && "B12 ranks three bans using rival and own pick estimates. Critical options are excluded. "}
              Likely opponent actions use repeated picks or bans and their frequency at this slot. Tactical
              priority combines recent use, reference patch support, shared picks, results and pairs with
              locked champions. Bans also consider historical bans, player reliance, available replacements
              and early pick risk. These are scouting signals, not forecasts.
            </p>
            <p>
              Supported picks need a known reference patch, an assigned role, two series and 80% comparable
              coverage. Examples and manual declarations are shown separately.
            </p>
            <p>
              Counts show supporting games and series / comparable games and series. Fewer than ten comparable
              games or three series is a small sample. Missing observations remain unknown. Roles and players
              are historical. Flex picks occupy one seat. Tournament eligibility and effectiveness are
              unverified.
            </p>
          </details>
          <Options
            key={JSON.stringify([actor, kind, played, selected])}
            {...{ state, analysis, inspect, stage, selected }}
          />
        </>
      )}
    </section>
  );
}
