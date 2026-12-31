"use client";

import { useLayoutEffect, useSyncExternalStore, useState, useEffect, useRef, useId } from "react";
import {
  roles,
  type Name,
  type Pool,
  type Report,
  type Selection,
  type WindowData,
} from "@/lib/draft";
import {
  blocked,
  changeOrder,
  commit,
  nextTurn,
  opposite,
  prefix,
  schedule,
  seriesLocks,
  reopenGame,
  seek,
  start,
  turnCount,
  type Actor,
  type Draft,
  type Plan,
  type Side,
} from "@/lib/draft-simulation";
import { useRecovery } from "./workspace-recovery";
import { matchupPools, type TeamPool } from "@/lib/draft-pools";
import { knownDraftEdition } from "@/lib/ban-clean";
import { useBanReview } from "./use-ban-review";
import { DraftPlaybook } from "./draft-playbook";
import { DraftInsights } from "./game-plan";
import { phaseAdvice, selectionAdvice } from "@/lib/draft-advice";
import { TurnReview } from "./draft-recommendations";
import { Crest, Lane, Portrait, teamInitials } from "./draft-art";
import { indicators } from "@/lib/draft-indicators";
import { ChampionContext, HistoryDetail, LiveAnalysis, DraftRecap } from "./draft-intelligence";
import { SeriesPanel } from "./draft-series";
import { reserve, seriesOutlook } from "@/lib/fearless-reserve";
import { championStats, Sample, BoardRole } from "./draft-workspace";
import "./draft-simulator.css";
import "./draft-visual.css";

const desktop = "(min-width: 861px)";
function subscribeLayout(change: () => void) {
  const media = window.matchMedia(desktop);
  media.addEventListener("change", change);
  return () => media.removeEventListener("change", change);
}

function remaining(team: TeamPool, role: string, used: Set<string>) {
  const pool = team.byRole.get(role);
  if (!pool?.size) return "—";
  return `${[...pool].filter((id) => !used.has(id)).length}/${pool.size}`;
}

function RolePool({ selectedRole, pool, side, filter, used, wide }: {
  selectedRole?: string;
  pool: TeamPool;
  side: Side;
  filter: (role: string) => void;
  used: ReturnType<typeof blocked>;
  wide: boolean;
}) {
  return (
    <div className={"role-pool sim-" + side}>
      <div
        className="sim-caption"
        title="Open / pool by role. Flex picks can appear in several roles."
      >
        {wide ? pool.label : "Open / pool by role"}
      </div>
      <div className="sim-roles">
        {roles.map((role) => (
          <button
            key={role}
            aria-pressed={selectedRole === role}
            title={pool.label + " · " + role}
            aria-label={`Filter ${pool.label} ${role}`}
            onClick={() => filter(role)}
          >
            <Lane role={role} />
            <strong>{remaining(pool, role, used)}</strong>
          </button>
        ))}
      </div>
    </div>
  );
}

function Board({
  selectedRole,
  wide,
  preview,
  actor,
  pools,
  side,
  draft,
  names,
  filter,
}: {
  wide: boolean;
  selectedRole?: string;
  preview?: Name;
  actor: Actor;
  pools: Record<Actor, TeamPool>;
  side: Side;
  draft: Draft;
  names: Map<string, Name>;
  filter: (role: string) => void;
}) {
  const pool = pools[actor];
  const [expanded, expand] = useState(false);
  const label = `${actor === "us" ? "Ours" : "Rival"} · ${side === "Undecided" ? "Side open" : side}`;
  const turn = nextTurn(draft);
  const moves = prefix(draft).filter((m) => m.actor === actor);

  return (
    <section
      className={"sim-team sim-" + side}
      aria-label={actor === "us" ? "Our board" : "Opponent board"}
      data-active={turn?.actor === actor}
    >
      <button
        className="team-toggle"
        aria-label={`Lineup for ${pool.label} · ${label}`}
        aria-expanded={expanded}
        onClick={() => expand(!expanded)}
      >
        <Crest teamId={pool.teamId} name={pool.label} />
        <span>
          <small className="sim-tag">{label}</small>
          <b>{pool.label}</b>
          <small>
            {moves.filter((m) => m.kind === "Ban").length} bans ·{" "}
            {moves.filter((m) => m.kind === "Pick").length} picks
            {turn?.actor === actor && ` · ${turn.kind} ${turn.slot}`} {expanded ? "▴" : "▾"}
          </small>
        </span>
      </button>
      <div className="team-detail" data-open={expanded}>
        <div className="sim-tag">{label}</div>
        <h3>
          <Crest teamId={pool.teamId} name={pool.label} />
          {pool.label}
        </h3>
        <p className="dw-source">{pool.source}</p>
        {(["Ban", "Pick"] as const).map((kind) => (
          <div key={kind}>
            <div className="sim-caption">
              {kind}s · {moves.filter((m) => m.kind === kind).length}/5
            </div>
            <ol className={"sim-slots sim-" + kind}>
              {Array.from({ length: 5 }, (_, i) => {
                const move = moves.find((m) => m.kind === kind && m.slot === i + 1);
                const active = turn?.kind === kind && turn.slot === i + 1 && turn.actor === actor;
                const champ = move ? names.get(move.id) : active ? preview : undefined;
                return (
                  <li
                    key={i}
                    title={champ?.name}
                    data-action={active ? kind[0] + (i + 1) : undefined}
                    data-side={side}
                    data-preview={!!champ && !move}
                    aria-current={active ? "step" : undefined}
                  >
                    <b>{i + 1}</b>
                    {champ ? (
                      <>
                        <Portrait name={champ.name} />
                        <span>{champ.name}</span>
                        {kind === "Pick" && <BoardRole actor={actor} id={champ.id} pools={pools} />}
                      </>
                    ) : active ? (
                      <span className="slot-action">{kind} {i + 1}</span>
                    ) : null}
                  </li>
                );
              })}
            </ol>
          </div>
        ))}
        {!wide && <RolePool {...{ pool, side, filter, wide, selectedRole }} used={blocked(draft)} />}
      </div>
    </section>
  );
}
type Props = {
  report: Report;
  rival: WindowData;
  own?: WindowData;
  manual: Pool | null;
  plan: Plan;
  catalog: Name[];
  inspect: (selection: Selection) => void;
};
type Filter = Actor | "both" | "any";

export default function Simulator({ report, rival, own, manual, plan, catalog, inspect }: Props) {
  const names = new Map(catalog.map((c) => [c.id, c]));
  const ids = new Set(names.keys());
  const pools = matchupPools(rival, own, manual);
  const [query, search] = useState("");
  const [role, chooseRole] = useState("");
  const [pool, choosePool] = useState<Filter>("any");

  const [selected, select] = useState("");
  const [editing, exclude] = useState(false);
  const recovery = useRecovery();
  const [live, setLive] = useState<Draft>(() => recovery?.board?.draft ?? start(plan));
  useLayoutEffect(() => { recovery?.rememberBoard({draft:live}); }, [live,recovery]);
  const [review, setReview] = useState<number>();
  const [copies, setCopies] = useState<Record<number,Draft>>({});
  const draft = review===undefined ? live : copies[review];
  const reviewing = review===undefined && !!live.series?.winner;
  function update(next:Draft) {
    if (review===undefined) setLive(next);
    else setCopies(prev=>({...prev,[review]:next}));
  }
  const [seriesOpen, setSeriesOpen] = useState(!!live.series?.winner);
  const series = draft.series;
  const fearless = series?.fearless ?? draft.singleFearless ?? true;
  const reserveInputs = [draft, pools, {us: own, them: rival}, ids] as const;
  const capacity = reserve(...reserveInputs);
  const inherited = seriesLocks(draft);
  const wide = useSyncExternalStore(subscribeLayout, () => window.matchMedia(desktop).matches, () => false);
  const [view, show] = useState<"Champions" | "Intel">("Champions");
  const [available, onlyOpen] = useState(false);
  const [sort, sortBy] = useState("name");
  const [recommended, restrict] = useState(false);
  const workspace = useRef<HTMLDivElement>(null);
  const gallery = useRef<HTMLDivElement>(null);
  const seriesBox = useRef<HTMLDivElement>(null);
  const liveControls = useRef<(() => void) | null>(null);
  function toBoard() {
    requestAnimationFrame(()=>{
      workspace.current?.focus({preventScroll:true});
      workspace.current?.scrollIntoView({block:"start"});
    });
  }
  function original(index:number) {
    return index===live.series?.games.length
      ? {...live,series:{...live.series,winner:undefined}}
      : reopenGame(live,index);
  }
  function openGame(index?:number) {
    if (index!==review) {
      if (review===undefined) {
        const scroll=gallery.current?.scrollTop ?? 0;
        liveControls.current=()=>{
          select(selected);exclude(editing);search(query);chooseRole(role);choosePool(pool);
          onlyOpen(available);sortBy(sort);show(view);restrict(recommended);
          requestAnimationFrame(()=>gallery.current?.scrollTo(0,scroll));
        };
      }
      clear();
      exclude(false);
      if (index===undefined) {
        liveControls.current?.();
        liveControls.current=null;
      } else if (!copies[index]) {
        setCopies({...copies,[index]:original(index)});
      }
      setReview(index);
    }
    setSeriesOpen(index===undefined && !!live.series?.winner);
    toBoard();
  }

  const searchField = useRef<HTMLInputElement>(null);
  const stagedFrom = useRef<HTMLButtonElement | null>(null);
  const desktopAction = useRef<HTMLButtonElement>(null);
  const tilePrefix = useId();
  const missing = [draft.formatPending && "format", draft.side === "Undecided" && "your side", !draft.first && "first pick"].filter(Boolean);
  const ready = missing.length === 0;
  const setupHint = useId();
  useEffect(() => {
    if (!selected) return;
    const button = desktopAction.current;
    if (!wide && button) {
      // Keep a full row of champions above the mobile preview, even on short screens.
      const board = workspace.current?.querySelector(".sim-board");
      const card = button.closest(".choice-card");
      if (board && card && board.getBoundingClientRect().bottom > card.getBoundingClientRect().top) {
        board.scrollIntoView({ block: "start" });
      }
    }
    const rect = button?.getBoundingClientRect();
    if (rect && (rect.top < 0 || rect.bottom > window.innerHeight)) {
      button?.scrollIntoView({ block: "nearest" });
    }
  }, [selected, wide]);
  useEffect(() => {
    gallery.current?.scrollTo(0, 0);
  }, [pool, role, query, sort, available, recommended]);
  const turn = nextTurn(draft);
  const turns = ready && draft.first ? schedule(draft.first) : [];
  const played = prefix(draft);
  const used = blocked(draft);
  const chosen = names.get(selected);
  const [first, second] = draft.side === "Red" ? (["them", "us"] as const) : (["us", "them"] as const);

  const reason = (id: string) => {
    if (inherited.has(id)) return "Fearless · Game " + inherited.get(id);
    const m = played.find((m) => m.id === id);
    return m
      ? `${m.kind === "Pick" ? "Picked" : "Banned"} · ${pools[m.actor].label}`
      : draft.excluded.includes(id)
        ? "Excluded"
        : null;
  };
  const membership = (actor: Actor, id: string) =>
    role ? pools[actor].byRole.get(role)?.has(id) : pools[actor].ids.has(id);
  const poolMatch = (id: string) => {
    if (pool === "both") return membership("us", id) && membership("them", id);
    if (pool === "any") return !role || membership("us", id) || membership("them", id);
    return membership(pool, id);
  };
  const { focus, stats, byRole } = indicators(turn, first, { us: own, them: rival });
  const samples = { us: championStats(own), them: championStats(rival) };
  const context = report.context;
  const knownEdition = knownDraftEdition(context);
  const state = turn && !editing ? { ...turn, pools, names, used, played, rival, own, knownEdition, turns } : null;
  const analysis = useBanReview(state,report,1,!!series?.games.length);
  function stage(id: string) {
    search("");
    chooseRole("");
    choosePool("any");
    restrict(false);
    select(id);
  }
  const ranked = new Map(analysis?.priorities.map((o, i) => [o.id, i]));
  const options = catalog
    .filter(
      (c) =>
        c.name.toLowerCase().includes(query.trim().toLowerCase()) &&
        poolMatch(c.id) &&
        (editing || !available || !used.has(c.id)) &&
        (!analysis || !recommended || ranked.has(c.id)),
    )
    .sort((a, b) => {
      const fallback = a.name.localeCompare(b.name, "en");
      if (sort === "priority")
        return (ranked.get(a.id) ?? Infinity) - (ranked.get(b.id) ?? Infinity) || fallback;
      if (sort === "pick" || sort === "win" || sort === "ban")
        return (samples[focus](b.id)[sort] ?? -1) - (samples[focus](a.id)[sort] ?? -1) || fallback;
      return fallback;
    });
  const assigned = byRole.get(selected);
  const total = assigned ? [...assigned.values()].reduce((a, b) => a + b, 0) : 0;
  const sideOf = (actor: Actor) => (actor === "us" ? draft.side : opposite(draft.side));
  const statLabel = (item: (typeof stats)[number]) =>
    item.metric === "ban_faced" ? "Bans faced" : turn?.kind === "Ban" ? "Picks" : actorLabel(item.actor);
  function actorLabel(actor: Actor) {
    return actor === "us" ? "Ours" : "Rival";
  }
  function clear() {
    search("");
    choosePool("any");
    chooseRole("");
    onlyOpen(false);
    restrict(false);
    sortBy("name");
    show("Champions");

    select("");
  }
  function apply() {
    if (!turn || !chosen) return;
    const next = commit(draft, { ...turn, id: chosen.id }, ids);
    if (next !== draft) {
      update(next);
      if (next.cursor === 20) show("Champions");
      select("");
      search("");
    }
  }
  function block(id: string) {
    if (draft.moves.length || inherited.has(id)) return;
    update({
      ...draft,
      excluded: draft.excluded.includes(id)
        ? draft.excluded.filter((x) => x !== id)
        : [...draft.excluded, id],
    });
  }
  function filterRole(actor: Actor) {
    return (next: string) => {
      const reset = pool === actor && role === next;
      clear();
      if (!reset) {
        choosePool(actor);
        chooseRole(next);
      }
      searchField.current?.focus();
    };
  }
  function board(actor: Actor) {
    return (
      <Board
        key={actor}
        {...{ actor, draft, names }}
        preview={editing ? undefined : chosen}
        pools={pools}
        side={actor === "us" ? draft.side : opposite(draft.side)}
        wide={wide}
        selectedRole={pool === actor ? role : undefined} filter={filterRole(actor)}
      />
    );
  }
  const badges = {
    us: teamInitials(pools.us.label),
    them: teamInitials(pools.them.label),
  };
  const brief = (item: (typeof stats)[number]) => {
    if (turn?.kind === "Ban") return item.metric === "pick" ? "P" : "BF";
    return badges.us === badges.them ? actorLabel(item.actor) : badges[item.actor];
  };
  const confirmation = (
    <button
      ref={desktopAction}
      className="di-primary confirm-choice" data-action={turn?.kind}
      disabled={!chosen || used.has(selected)}
      onClick={(event) => {
        apply();
        if (event.detail === 0) searchField.current?.focus();
      }}
    >
      {chosen ? `${turn?.kind} ${chosen.name}` : "Select a champion"}
    </button>
  );
  const outlook = seriesOutlook(capacity,
    capacity && capacity.max>1 && turn?.kind==="Pick" && chosen && !used.has(chosen.id)
      ? reserve(...reserveInputs,{...turn,id:chosen.id}) : undefined, chosen?.name);
  const tip = !editing && phaseAdvice(draft, state, analysis?.options ?? [], capacity, names);
  const advice = tip && (
    <span className="phase-advice" aria-live="polite">
      <b>{tip.title}</b> {tip.text}
    </span>
  );
  const reviewPanel = turn && analysis && (
    <TurnReview
      analysis={analysis}
      knownEdition={knownEdition}
      expanded={view === "Intel"}
      expand={(open) => show(open ? "Intel" : "Champions")}
      {...{ report, rival, own, pools, inspect, used, names, played }}
      actor={turn.actor}
      kind={turn.kind}
      selected={selected}
      stage={stage}
    />
  );
  const scenarios = turn && analysis && draft.first && (
    <DraftInsights {...{ rival, own, catalog, manual, inspect, knownEdition, played, used }}
      first={draft.first} />
  );
  const preview = chosen && state && turn && (
    <section key={chosen.id} className="sim-dock choice-card" aria-label="Champion preview" data-previewing="true">
      <div className="choice-body">
        <div className="dw-chosen">
          <Portrait name={chosen.name} />
          <div>
            <span className="sr-only">Champion Intelligence</span>
            <strong>{chosen.name}</strong>
            <small
              title={
                assigned
                  ? [...assigned]
                      .map(
                        ([r, n]) =>
                          r + " " + n + "/" + total + " (" + Math.round((100 * n) / total) + "%)",
                      )
                      .join(" · ")
                  : undefined
              }
            >
              {manual && pools.us.ids.has(chosen.id) ? "Manual · " : ""}
              {roles
                .filter(
                  (r) =>
                    pools.us.byRole.get(r)?.has(chosen.id) || pools.them.byRole.get(r)?.has(chosen.id),
                )
                .join(" / ") || "Role unknown"}
            </small>
          </div>
        </div>
        <div className="dw-breakdown">
          <div className="dw-rates">
            <span>History ↗</span>
            <span>Games</span>
            <span>Series</span>
            <span>P/R</span>
            <span>W/R</span>
            <span>B/R</span>
          </div>
          {[first, second].map((actor) => (
            <Sample key={actor} {...{ actor, pools, inspect }} stats={samples[actor](chosen.id)} />
          ))}
        </div>
        <p className="choice-impact">{selectionAdvice(state, chosen)}</p>
        <details className="choice-more">
          <summary>More details</summary>
          <div className="choice-extra">
            {analysis && (samples.us(chosen.id).evidence || samples.them(chosen.id).evidence) &&
              <HistoryDetail {...{ analysis, chosen }} />}
            {analysis && <ChampionContext {...{ state, analysis, chosen, inspect, stage }} />}
          </div>
        </details>
      </div>
      <div className="choice-actions">
        <button aria-label="Cancel preview" onClick={() => select("")}>Cancel</button>
        {confirmation}
      </div>
    </section>
  );
  const active = editing ? null : turn;
  return (
    <div
      className="di-stack sim"
      ref={workspace} tabIndex={-1}
      onKeyDown={(event) => {
        if (!chosen || !turn || editing || !(event.target instanceof HTMLButtonElement)) return;
        const source = event.target.closest(".sim-choices, .rec-strip");
        if (
          source &&
          event.key === "Tab" &&
          !event.shiftKey &&
          event.target.getAttribute("aria-pressed") === "true"
        ) {
          event.preventDefault();
          stagedFrom.current = event.target;
          const confirm = desktopAction.current;
          if (confirm) {
            const rect = confirm.getBoundingClientRect();
            confirm.focus({ preventScroll: rect.top >= 0 && rect.bottom <= window.innerHeight });
          }
        } else if (event.key === "Escape" && (source || event.target.matches(".confirm-choice"))) {
          event.preventDefault();
          select("");
          if (!source) {
            const previous = stagedFrom.current;
            if (previous?.isConnected && previous.getAttribute("aria-pressed") === "true") previous.focus();
            else searchField.current?.focus();
          }
        }
      }}
    >
      {review!==undefined && <div className="sg-practice">
        <strong>Game {review+1} · Practice</strong>
        <button onClick={()=>{update(original(review));clear();exclude(false);}}>Restore original</button>
        <button className="di-primary" onClick={()=>openGame()}>{live.series?.winner?"Return to series":"Return to live draft"}</button>
      </div>}
      <div className="dw-tools" hidden={reviewing}>
        <div className="dw-config">
          <label data-required={!!draft.formatPending}>
            Format
            <select aria-label="Format" required aria-describedby={draft.formatPending ? setupHint : undefined}
              value={draft.formatPending ? "" : series?.bestOf ?? 1} disabled={review!==undefined || !!series?.games.length}
              onChange={(e) => {
                const size = Number(e.target.value);
                update({ ...draft, formatPending: false, singleFearless: size === 1 ? fearless : undefined, series: size === 1 ? undefined : {
                  bestOf: size === 5 ? 5 : 3, fearless, games: [],
                } });
                setSeriesOpen(false);
              }}>
              <option value="" disabled>Choose format</option>
              <option value="1">BO1</option><option value="3">BO3</option><option value="5">BO5</option>
            </select>
          </label>
          <label data-required={draft.side === "Undecided"}>
            Our side
            <select aria-label="Our map side" required value={draft.side === "Undecided" ? "" : draft.side}
              aria-describedby={draft.side === "Undecided" ? setupHint : undefined}
              onChange={(e) => update({ ...draft, side: e.target.value as Side })}>
              <option value="" disabled>Choose side</option>
              <option>Blue</option><option>Red</option>
            </select>
          </label>
          <label data-required={!draft.first}>
            First pick
            <select aria-label="First pick" required aria-describedby={!draft.first ? setupHint : undefined}
              title="Changing first pick restarts this game"
              value={draft.first ?? ""}
              onChange={(e) => {
                if (draft.moves.length && !window.confirm("Change first pick and restart this game?")) return;
                update(changeOrder(draft, e.target.value as Actor, ids));
                select("");
                exclude(false);
              }}>
              <option value="" disabled>Choose first pick</option>
              <option value="us">{pools.us.label}</option>
              <option value="them">{pools.them.label}</option>
            </select>
          </label>
        </div>
        <label className="series-mode">
          Mode
          <select aria-label="Draft mode" value={fearless ? "Fearless" : "Standard"}
            disabled={review!==undefined || !!series?.games.length}
            onChange={(e) => {
              const enabled = e.target.value === "Fearless";
              update(series ? { ...draft, series: { ...series, fearless: enabled } }
                : { ...draft, singleFearless: enabled });
            }}>
            <option>Fearless</option>
            <option>Standard</option>
          </select>
        </label>
        <div className="di-flex dw-actions">
          <button aria-label="Swap sides" title="Swap sides" disabled={draft.side === "Undecided"}
            onClick={() => update({ ...draft, side: opposite(draft.side) })}>
            <span className="dw-wide">Swap sides</span><span className="dw-narrow" aria-hidden="true">⇄</span>
          </button>
          <button
            aria-label="Undo" title="Undo"
            disabled={!draft.cursor}
            onClick={() => {
              update(seek(draft, draft.cursor - 1));
              select("");
            }}
          >
            <span className="dw-wide">Undo</span><span className="dw-narrow" aria-hidden="true">↶</span>
          </button>
          <button
            aria-label="Redo" title="Redo"
            disabled={draft.cursor === draft.moves.length}
            onClick={() => {
              update(seek(draft, draft.cursor + 1));
              select("");
            }}
          >
            <span className="dw-wide">Redo</span><span className="dw-narrow" aria-hidden="true">↷</span>
          </button>
          <button
            onClick={() => {
              if (
                (draft.moves.length || draft.excluded.length) &&
                !window.confirm("Reset all turns and exclusions?")
              )
                return;
              update({ ...seek(draft,0), moves: [], excluded: [] });
              clear();
              exclude(false);
            }}
          >
            Reset draft
          </button>
          <button
            title={
              draft.moves.length ? "Reset the draft to edit exclusions" : "Exclude champions from both teams"
            }
            aria-pressed={editing}
            disabled={draft.moves.length > 0}
            onClick={() => {
              clear();
              exclude(!editing);
            }}
          >
            {editing ? "Return to turns" : `Exclusions · ${draft.excluded.length}`}
          </button>
        </div>
      </div>
      {!ready && !editing && (
        <div className="dw-hint" id={setupHint} role="status">
          <strong>Draft setup</strong>
          <span>Choose {missing.length > 1 ? missing.slice(0, -1).join(", ") + " and " : ""}{missing.at(-1)} to start.</span>
        </div>
      )}
      <div className="dw-stage" data-view={view} hidden={reviewing}>
        <div className="sr-only draft-status" role="status" aria-atomic="true">
          {active ? `${actorLabel(active.actor)} · ${sideOf(active.actor)} · ${pools[active.actor].label} · ${active.kind} ${active.slot} · Turn ${draft.cursor + 1} / ${turnCount}`
            : editing ? "Set manual exclusions" : ready ? "Draft complete" : ""}
        </div>
        <div className="sim-board">
          {board(first)}
          {board(second)}
          <section className="sim-pool" aria-label="Champion selection">
            <div className="dw-tabs">
              {(["Champions", "Intel"] as const).map((tab) => (
                <button
                  key={tab}
                  disabled={tab === "Intel" && !analysis}
                  aria-pressed={tab === view}
                  onClick={() => show(tab)}
                >
                  {tab}
                </button>
              ))}
            </div>
            {(!wide || view === "Intel") && reviewPanel}
            {!wide && view === "Intel" && scenarios}

            <div className="dw-catalog" hidden={view === "Intel" && !!analysis}>
              <div className="sim-filters">
                <label>
                  <span className="sr-only">Search champions</span>
                  <input
                    type="search"
                    ref={searchField}
                    value={query}
                    placeholder="Find a champion"
                    onChange={(e) => {
                      search(e.target.value);
                      select("");
                    }}
                  />
                </label>
                <label>
                  <span className="sr-only">Pool</span>
                  <select
                    value={pool}
                    onChange={(e) => {
                      choosePool(e.target.value as Filter);
                      select("");
                    }}
                  >
                    <option value="any">All pools</option>
                    <option value="us">Ours</option>
                    <option value="them">Opponent</option>
                    <option value="both">Shared</option>
                  </select>
                </label>
                <label>
                  <span className="sr-only">Role</span>
                  <select
                    value={role}
                    onChange={(e) => {
                      chooseRole(e.target.value);
                      select("");
                    }}
                  >
                    <option value="">All roles</option>
                    {roles.map((r) => (
                      <option key={r}>{r}</option>
                    ))}
                  </select>
                </label>
                <select aria-label="Order champions" value={sort} onChange={(e) => sortBy(e.target.value)}>
                  <option value="name">A–Z</option>
                  <option value="pick">Pickrate</option>
                  <option value="win">Winrate</option>
                  <option value="ban">Banrate</option>
                  <option value="priority">Draft priority</option>
                </select>
              </div>
              <div className="dw-filter-row">
                {!editing && (
                  <>
                    <button aria-pressed={available} onClick={() => onlyOpen(!available)}>
                      Available only
                    </button>
                    {analysis && (
                      <button
                        aria-pressed={recommended}
                        onClick={() => restrict(!recommended)}
                        title={
                          analysis.trends.length ? "Likely opponent actions" : "Supported priorities only"
                        }
                      >
                        {analysis.trends.length ? "Likely" : "Recommended"}
                      </button>
                    )}
                  </>
                )}
                <button className="di-link" onClick={clear} aria-label="Clear filters">
                  Clear
                </button>
              </div>
              <div className="stat-key">
                <strong>
                  {turn?.kind === "Ban" ? "Target" : "Pick roles"} · {pools[focus].label}
                </strong>
                <small>
                  {options.length} champions · {turn?.kind === "Ban" ? "Bans received" : "Observed picks"}
                  {stats.some((item) => item.table?.small_sample) && " · Small sample"}
                </small>
              </div>
              {editing && <p>Toggle champions to exclude them from both teams before the first turn.</p>}
              <div ref={gallery} className="sim-choices" role="group" aria-label="Practice choices">
                {options.map((c) => {
                  const info = reason(c.id);
                  const counts = byRole.get(c.id);
                  const peak = counts ? Math.max(...counts.values()) : 0;
                  const lanes = roles.filter((r) => pools[focus].byRole.get(r)?.has(c.id));
                  const state = info?.split(" · ")[0] ?? "available";
                  const ours = pools.us.ids.has(c.id);
                  const rivalMember = pools.them.ids.has(c.id);
                  const badge = ours && rivalMember ? "Both" : ours ? "Ours" : rivalMember ? "Rival" : null;
                  const description = [
                    badge === "Both"
                      ? "Both pools"
                      : ours
                        ? "Our pool"
                        : rivalMember
                          ? "Rival pool"
                          : "Outside both pools",
                    info,
                    lanes.join(", "),
                    ...stats.map((item) => statLabel(item) + " " + item.value(c.id)),
                  ]
                    .filter(Boolean)
                    .join(" · ");
                  return (
                    <button
                      key={c.id}
                      aria-label={c.name}
                      data-state={state}
                      data-side={
                        info && played.find((m) => m.id === c.id)
                          ? sideOf(played.find((m) => m.id === c.id)!.actor)
                          : undefined
                      }
                      data-ours={ours ? draft.side : undefined}
                      data-rival={rivalMember ? opposite(draft.side) : undefined}
                      title={c.name + " · " + description}
                      aria-describedby={tilePrefix + c.id}
                      aria-pressed={editing ? !!info : c.id === selected}
                      disabled={inherited.has(c.id) || (!editing && (!ready || !!info))}
                      onClick={() => (editing ? block(c.id) : select(c.id))}
                    >
                      <span id={tilePrefix + c.id} hidden>
                        {description}
                      </span>
                      <span className="tile-art">
                        <Portrait name={c.name} />
                        {badge && (
                          <span className="pool-badge" aria-hidden="true">
                            {badge}
                          </span>
                        )}
                        {info && (
                          <span className="tile-state">
                            {state === "Banned" ? "⊘" : state === "Picked" ? "✓" : "×"} {state}
                          </span>
                        )}
                        {selected === c.id && !editing && <span className="tile-check">✓</span>}
                      </span>
                      <b>{c.name}</b>
                      <span className="tile-lanes sr-only">
                        {lanes.length
                          ? lanes.map((r) => (
                              <Lane key={r} role={r} main={!!peak && counts?.get(r) === peak} />
                            ))
                          : "—"}
                        {manual && pools.us.ids.has(c.id) && <small>Manual</small>}
                      </span>
                      <span className="tile-values sr-only">
                        {stats.map((item) => (
                          <span key={item.actor + item.metric} data-side={sideOf(item.actor)}>
                            {brief(item)} {item.value(c.id)}
                          </span>
                        ))}
                      </span>
                    </button>
                  );
                })}
              </div>
              {!options.length && (
                <p role="status">
                  {recommended
                    ? "No recommendations match these filters."
                    : "No matching champions. Clear filters or review the recorded pool."}
                </p>
              )}
            </div>
          </section>
          {wide && (
            <aside className="draft-rail" aria-label="Draft insights">
              <div className="rail-stack">
                {view !== "Intel" && reviewPanel}
                {scenarios}
                {[first, second].map((actor) => (
                  <RolePool key={actor} pool={pools[actor]} side={sideOf(actor)}
                    selectedRole={pool === actor ? role : undefined} filter={filterRole(actor)} {...{ used, wide }} />
                ))}
              </div>
              {preview}
            </aside>
          )}
        </div>
        {!wide && preview}
        {!editing && ready && draft.cursor === turnCount && (
          <DraftRecap board={{played, pools, names, used, own, rival}} advice={advice}/>
        )}
        {state && analysis && (
          <LiveAnalysis outlook={outlook} advice={advice} report={report} later={!!series?.games.length} {...{ state, analysis, stage, turns, inspect }} next={turns[draft.cursor + 1]} selected={chosen}
            fearless={!!capacity}
            standardHybrid={report.origin === "real" && !manual && !draft.series?.fearless && report.standard_hybrid}
            riskHistory={report.origin === "real" && !manual && report.fearless_risk && draft.series?.fearless
              ? draft.series.games : undefined}
            costLimits={report.origin === "real" && !manual
              ? (draft.series?.fearless ? report.fearless_cost_limits : report.cost_limits) : null}
            urgencyWeights={report.origin === "real" && own && !draft.series?.fearless ? report.urgency_weights : null} />
        )}
        {(editing || (!chosen && ready && !turn)) && (
          <div className="sim-dock">
            <small>
              {editing
                ? "Exclusions apply to both teams"
                : review!==undefined ? "Practice complete · Undo a turn or reset to try another draft."
                : series ? <button onClick={() => {
                  setSeriesOpen(true);
                  requestAnimationFrame(()=>seriesBox.current?.querySelector<HTMLButtonElement>(".sg-head button")?.focus());
                }}>
                  {"Record result →"}</button>
                : "Draft complete"}
            </small>
          {editing && (
            <button
              className="di-primary"
              onClick={() => {
                exclude(false);
                clear();
              }}
            >
              Finish exclusions
            </button>
          )}
          </div>
        )}
      </div>
      {!reviewing && state && turn && <DraftPlaybook board={{...state, turn}} inspect={inspect}/>}
      {live.series && <div ref={seriesBox} className="sg-box">
        <SeriesPanel draft={live} series={live.series} {...{pools,names,review}} open={seriesOpen} toggle={setSeriesOpen}
          inspect={openGame} change={next=>{
            if (!next.series?.games.length || live.series?.winner) setCopies({});
            setLive(next);
            clear();
            exclude(false);
            liveControls.current=null;
            setReview(undefined);
            setSeriesOpen(!!next.series?.winner);
            toBoard();
          }}/>
      </div>}
    </div>
  );
}
