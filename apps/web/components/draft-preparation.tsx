"use client";

import { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { RecoveryContext, useRecovery, WorkspaceRecovery } from "./workspace-recovery";
import { usePathname, useSearchParams } from "next/navigation";
import type { Plan } from "@/lib/draft-simulation";
import { GRID_CANONICAL } from "@/lib/api";
import {
  allHistory,
  inLeague,
  latestCompetition,
  leagueLabel,
  inScope,
  teamMenu,
  patchSelectionLabel,
} from "@/lib/draft-history";
import {
  clearPrefill,
  opponentPrefill,
  readDraft,
  roles,
  type Context,
  type HistoryFilter,
  type Edition,
  type Name,
  type Options,
  type Pool,
  type Report,
  type Team,
} from "@/lib/draft";
import { TeamBadges } from "./draft-art";
import { TeamPicker } from "./draft-team-picker";
import { SampleFilters } from "./draft-history-filters";
import ReportView from "./draft-report";
import { useDraftRead } from "./draft-evidence";

type Invalidate = (message: string) => void;

function RequestState({ error, retry, children }: { error?: string; retry: () => void; children: string }) {
  return (
    <div className="di-card">
      {error ? (
        <p role="alert">
          {error} <button onClick={retry}>Retry</button>
        </p>
      ) : (
        <p className="pending" role="status">
          {children}
        </p>
      )}
    </div>
  );
}

function ManualEditor({
  champions,
  pool,
  update,
}: {
  champions: Name[];
  pool: Pool;
  update: (pool: Pool) => void;
}) {
  return (
    <fieldset className="di-manual">
      <legend>Manual champion pool · This session only</legend>
      <p>
        These are your declarations. They have no recorded games or series. A champion can appear in several
        roles.
      </p>
      <div className="di-fields">
        {roles.map((role) => {
          const selected = pool[role] ?? [];
          return (
            <div key={role}>
              <label>
                {role}
                <select
                  value=""
                  onChange={(event) => {
                    const choice = champions.find((c) => c.id === event.target.value);
                    if (choice) update({ ...pool, [role]: [...selected, choice] });
                  }}
                >
                  <option value="">Add champion</option>
                  {champions
                    .filter((c) => !selected.some((s) => s.id === c.id))
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                </select>
              </label>
              {selected.map((c) => (
                <button
                  key={c.id}
                  aria-label={`Remove ${c.name} from ${role}`}
                  onClick={() => update({ ...pool, [role]: selected.filter((s) => s.id !== c.id) })}
                >
                  {c.name} ×
                </button>
              ))}
            </div>
          );
        })}
      </div>
    </fieldset>
  );
}

function defaultPatch(team?: Team) {
  const available = team?.patches ?? [];
  const known = available.find((p) => p.patch !== null && p.latest);
  return known ? [known.patch] : available.length === 1 ? [available[0].patch] : [];
}

function contextFor(edition: Edition, team?: Team): Context {
  return {
    category: null,
    competition: edition.competition,
    calendar_year: edition.calendar_year,
    season: edition.season,
    rival_id: team?.id ?? "",
    own_id: null,
    patches: defaultPatch(team),
    date_from: null,
    date_to: null,
    history_side: null,
    format_label: null,
    rival_lineup: null,
    own_lineup: null,
  };
}

function initial(options: Options) {
  const p = opponentPrefill();
  const match = options.editions.find(
    (e) =>
      p &&
      e.competition === p.competition_code &&
      e.season === p.season &&
      String(e.calendar_year) === String(p.calendar_year) &&
      e.teams.some((t) => t.id === p.team && t.patches.some((x) => x.patch === p.patch)),
  );
  const edition = match ?? options.editions[0];
  const team = match?.teams.find((t) => t.id === p?.team);
  const ctx = contextFor(edition, team);
  if (!match && GRID_CANONICAL) Object.assign(ctx, allHistory, { patches: null });
  if (options.editions.every((e) => String(e.calendar_year) === e.season)) ctx.calendar_year = null;
  if (p && team?.patches.some((x) => x.patch === p.patch)) ctx.patches = [p.patch];
  if (ctx.competition) {
    ctx.own_scope = ctx.rival_scope = { competition: ctx.competition };
    ctx.competition = null;
  }
  return { ctx, unavailable: !!p && !match };
}

const pages = ["Matchup", "Report", "Draft"] as const;
const paths = ["/draft/preparation", "/draft/preparation?view=report", "/draft/simulator"] as const;
type Step = 0 | 1 | 2;

function PageTurn({ step, pending }: { step: Step; pending: boolean }) {
  return (
    <div className="page-turn" data-pending={pending} aria-hidden="true">
      <div className="turn-card">
        <div className="turn-back" />
        <div className="turn-face">
          <small>0{step + 1}</small>
          <strong>{pages[step]}</strong>
        </div>
      </div>
    </div>
  );
}

function Result({
  ctx,
  manual,
  invalidate,
  change,
  practice,
}: {
  ctx: Context;
  practice: { catalog: Name[]; plan: Plan; step: Step; started: boolean };
  manual: Pool | null;
  invalidate: Invalidate;
  change: (patch: Partial<Context>) => void;
}) {
  const [teamIndex, setTeam] = useState(0);
  const [view, setView] = useState("Champions");
  const { result, error, retry } = useDraftRead<Report>("preparation", ctx, invalidate);
  const recovery = useRecovery();
  const changed = !!(result && recovery?.stamp && result.stamp !== recovery.stamp);
  useLayoutEffect(() => {
    if (changed) invalidate("The catalog changed. Reload to prepare again.");
    else if (result) recovery?.rememberStamp(result.stamp);
  }, [changed, result, recovery, invalidate]);
  useEffect(() => {
    if (!GRID_CANONICAL || !result) return;
    const controller = new AbortController();
    let checking = false;
    async function check() {
      if (checking || document.hidden) return;
      checking = true;
      try {
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(60000)]);
        const fresh = await readDraft<Report>("preparation", JSON.stringify(ctx), signal);
        if (!controller.signal.aborted && fresh.stamp !== result?.stamp)
          invalidate("The catalog changed. Reload to prepare again.");
      } catch {
        if (!controller.signal.aborted)
          invalidate("Private access could not be verified. Reload to check access.");
      } finally {
        checking = false;
      }
    }
    const timer = setInterval(check, 120000);
    window.addEventListener("focus", check);
    document.addEventListener("visibilitychange", check);
    return () => {
      controller.abort();
      clearInterval(timer);
      window.removeEventListener("focus", check);
      document.removeEventListener("visibilitychange", check);
    };
  }, [ctx, invalidate, result]);
  if (changed) return null;
  return (
    <>
      {!error && <PageTurn key={practice.step} step={practice.step} pending={practice.step !== 0 && !result} />}
      {result ? (
        <ReportView
          key={result.stamp}
          {...{ teamIndex, setTeam, view, setView }}
          report={result}
          manual={manual}
          invalidate={invalidate}
          change={change}
          practice={practice}
        />
      ) : practice.step !== 0 && (
        <RequestState error={error} retry={retry}>
          Resolving active drafts and player bindings…
        </RequestState>
      )}
    </>
  );
}

function Workspace({ options, invalidate }: { options: Options; invalidate: Invalidate }) {
  const simulator = usePathname() === "/draft/simulator";
  const recovery = useRecovery();
  const [saved] = useState(() => recovery?.setup);
  const [started, markStarted] = useState(saved?.started ?? false);
  const discard = () => {
    if (
      started &&
      !window.confirm(
        "Change the matchup? This will clear the current draft and series.",
      )
    )
      return false;
    recovery?.discardBoard();
    markStarted(false);
    return true;
  };
  const [start] = useState(() => initial(options));
  const report = useSearchParams().get("view") === "report";
  const [ctx, set] = useState(saved?.ctx ?? start.ctx);
  const [mode, setMode] = useState<"team" | "other" | "manual">(saved?.mode ?? "team");
  const manual = mode === "manual";
  const [pool, edit] = useState<Pool>(saved?.pool ?? {});
  const [applied, apply] = useState<Context | null>(saved?.applied ?? null);
  const [plan, planSide] = useState<"Blue" | "Red" | null>(saved?.plan ?? null);
  const [position, planPosition] = useState(saved?.position ?? "Undecided");
  const [format, planFormat] = useState(saved?.format ?? "Undecided");
  const scoped = inScope(options.editions, ctx);
  const [recent, setRecent] = useState(saved?.recent ?? false);
  useLayoutEffect(() => {
    recovery?.rememberSetup({ ctx, mode, pool, applied, plan, position, format, recent, started });
  }, [recovery, ctx, mode, pool, applied, plan, position, format, recent, started]);
  const rivalEditions = inLeague(scoped, ctx.rival_scope);
  const ownEditions = inLeague(scoped, ctx.own_scope);
  const teams = teamMenu(rivalEditions),
    ownTeams = teamMenu(ownEditions);
  const rival = teams.find((t) => t.id === ctx.rival_id),
    own = ownTeams.find((t) => t.id === ctx.own_id);
  const lastRival = latestCompetition(rivalEditions, ctx.rival_id, ctx.rival_scope);
  const lastOwn = latestCompetition(ownEditions, ctx.own_id, ctx.own_scope);
  const canNarrow = !!lastRival && (!ctx.own_id || !!lastOwn);
  const separateYear = options.editions.some((e) => String(e.calendar_year) !== e.season);
  const years = Array.from(new Set(options.editions.map((e) => e.calendar_year)));
  const seasons = Array.from(
    new Set(inScope(options.editions, { ...ctx, season: null }).map((e) => e.season)),
  )
    .sort()
    .reverse();
  const sample: Context = {
    ...ctx,
    reference_patch: null,
    own_scope: own ? (recent ? lastOwn : ctx.own_scope) : null,
    rival_scope: recent ? lastRival : ctx.rival_scope,
  };
  const patchEditions = recent ? inLeague(rivalEditions, lastRival) : rivalEditions;
  const patchTeam = recent ? teamMenu(patchEditions).find(t => t.id === ctx.rival_id) : rival;
  const latest = patchTeam?.patches.find((p) => p.patch && p.latest);
  const latestEdition = patchEditions.find((e) =>
    e.teams.some(
      (t) =>
        t.id === ctx.rival_id &&
        t.patches.some((p) => p.patch === latest?.patch && p.latest === latest?.latest),
    ),
  );
  useEffect(() => {
    clearPrefill();
  }, []);
  const change = (patch: Partial<Context>) => {
    if (!discard()) return false;
    const next = { ...ctx, ...patch };
    next.reference_patch = null;
    // A replacement team may have played only some of the previous team's competitions.
    for (const side of ["own", "rival"] as const) {
      const id = next[`${side}_id`];
      const key = `${side}_scope` as const;
      const scope = next[key];
      if (!id || id === ctx[`${side}_id`] || !scope?.competitions) continue;
      const codes = scope.competitions.filter(code =>
        inLeague(scoped, scope).some(e => e.competition === code && e.teams.some(t => t.id === id)),
      );
      next[key] = codes.length === 1 ? { tier: scope.tier, competition: codes[0] } : { ...scope, competitions: codes };
    }
    if ("rival_scope" in patch || "own_scope" in patch || "own_id" in patch || "rival_id" in patch) {
      if (recent) {
        next.patches = null;
        next.own_lineup = next.rival_lineup = null;
      }
      setRecent(false);
    }
    set(next);
    apply(null);
    return true;
  };
  function changeScope(part: Partial<HistoryFilter>) {
    const next = { ...ctx, ...part };
    for (const key of ["own_scope", "rival_scope"] as const) {
      const scope = next[key];
      if (scope?.competitions) next[key] = { tier: scope.tier };
    }
    const available = inScope(options.editions, next);
    const menu = teamMenu(inLeague(available, next.rival_scope));
    const opponent = menu.find((t) => t.id === ctx.rival_id);
    const patches = ctx.patches?.filter((p) => opponent?.patches.some((x) => x.patch === p));
    change({
      ...next,
      rival_id: opponent?.id ?? "",
      own_id: teamMenu(inLeague(available, next.own_scope)).some((t) => t.id === ctx.own_id)
        ? ctx.own_id
        : null,
      patches: patches?.length ? patches : null,
      rival_lineup: null,
      own_lineup: null,
    });
  }
  function selectRival(id: string) {
    const t = teams.find((team) => team.id === id);
    change({
      rival_id: id,
      patches: ctx.patches === null || !ctx.rival_scope?.competition || !ctx.season ? null : defaultPatch(t),
      rival_lineup: null,
      own_lineup: null,
    });
  }
  // Before perspective is confirmed the context stores Blue in own_id and Red in rival_id.
  const ownSlot = plan ?? "Blue";
  function perspective(side: "Blue" | "Red", other = false) {
    if (side === ownSlot) {
      if (other) {
        if (!change({ own_id: null, own_lineup: null })) return;
        setMode("other");
      }
      planSide(side);
      return;
    }
    if (manual) {
      planSide(side);
      return;
    }
    const patches = ctx.patches?.filter((p) => own?.patches.some((x) => x.patch === p));
    if (
      change({
        own_scope: ctx.rival_scope,
        rival_scope: ctx.own_scope,
        own_id: other ? null : (rival?.id ?? null),
        rival_id: own?.id ?? "",
        rival_lineup: null,
        own_lineup: null,
        patches: ctx.patches === null ? null : patches?.length ? patches : defaultPatch(own),
      })
    ) {
      setMode(other ? "other" : "team");
      planSide(side);
    }
  }
  function picker(side: "Blue" | "Red") {
    const ownField = side === ownSlot;
    const league = (ownField ? ctx.own_scope : ctx.rival_scope) ?? {};
    const codes = (tier?: string | null) =>
      Array.from(new Set(inLeague(scoped, { tier }).map((e) => e.competition))).sort();
    function updateLeague(tier: string | null, code?: string | null) {
      const competition = code && codes(tier).includes(code) ? code : null;
      const scope = { tier, competition };
      const menu = teamMenu(inLeague(scoped, scope));
      change(
        ownField
          ? {
              own_scope: scope,
              own_lineup: null,
              own_id: menu.some((t) => t.id === ctx.own_id) ? ctx.own_id : null,
            }
          : {
              rival_scope: scope,
              rival_lineup: null,
              rival_id: menu.some((t) => t.id === ctx.rival_id) ? ctx.rival_id : "",
              patches: null,
            },
      );
    }

    return (
      <TeamPicker
        side={side}
        active={side === plan}
        neutral={!plan}
        team={ownField ? own : rival}
        other={ownField && mode !== "team"}
        manual={ownField && manual}
        onManual={() => {
          if (change({ own_lineup: null })) setMode(manual ? "other" : "manual");
        }}
        exclude={ownField ? rival?.id : own?.id}
        teams={ownField ? ownTeams : teams}
        filters={
          <div className="league-fields">
            <label>
              League category
              <select
                aria-label={side + " League category"}
                value={league.tier ?? ""}
                onChange={(e) => updateLeague(e.target.value || null, league.competition)}
              >
                <option value="">All tiers</option>
                {["Tier 1", "Tier 2", "Tier 3"].map((t) => (
                  <option key={t} disabled={!codes(t).length}>
                    {t}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Competition
              <select
                aria-label={side + " Competition"}
                value={league.competitions ? "__multiple" : league.competition ?? ""}
                onChange={(e) => updateLeague(league.tier ?? null, e.target.value || null)}
              >
                <option value="">All competitions</option>
                {league.competitions && <option disabled value="__multiple">{league.competitions.length} competitions</option>}
                {codes(league.tier).map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </label>
          </div>
        }
        onPerspective={() => perspective(side)}
        onSelect={(id) => {
          if (id === null) perspective(side, true);
          else if (!ownField) selectRival(id);
          else if (change({ own_id: id || null, own_lineup: null })) setMode("team");
        }}
      />
    );
  }
  const opponent = plan ? rival : undefined;
  const hint = !plan
    ? own && rival
      ? "Choose My team on your side to continue."
      : null
    : !own && mode === "team"
      ? "Select your team or choose Other team to continue."
      : !rival
        ? "Select the opposing team to continue."
        : null;
  const blocked = !plan || !!hint || ctx.patches?.length === 0 || (recent && !canNarrow);
  const step: Step = !applied ? 0 : simulator ? 2 : report ? 1 : 0;
  function navigate(target: Step) {
    if (target === step || (target !== 0 && blocked)) return;
    if (target === 2) markStarted(true);
    if (!applied) {
      if (simulator || report) window.history.replaceState(null, "", paths[0]);
      apply(sample);
    }
    window.history.pushState(null, "", paths[target]);
    window.scrollTo(0, 0);
  }
  return (
    <>
      <header className={step === 1 ? "work-head report-head" : "work-head di-between"}>
        <h1 aria-live="polite">{["Matchup", "Opponent Report", "Draft"][step]}</h1>
        {applied && step === 1 && (
          <div className="brief">
            <b>
              {manual ? "Manual team" : (own?.name ?? "Other team")} vs {rival?.name}
            </b>
            <small>
              {[
                ...new Set([
                  ...(own ? [leagueLabel(applied.own_scope)] : []),
                  leagueLabel(applied.rival_scope),
                ]),
              ].join(" / ")}{" "}
              · {ctx.season ?? "All seasons"} · {patchSelectionLabel(ctx.patches)} · {plan} side{position !== "Undecided" && " · " + position + " pick"}
              {format !== "Undecided" && " · " + format}
            </small>
          </div>
        )}
        <nav aria-label="Gameplanner">
          <ol>
            {pages.map((item, i) => (
              <li key={item}>
                <button
                  type="button"
                  aria-current={step === i ? "step" : undefined}
                  disabled={i !== 0 && blocked}
                  title={i !== 0 && blocked ? hint ?? "Complete the matchup to continue." : undefined}
                  onClick={() => navigate(i as Step)}
                >
                  0{i + 1} {item}
                </button>
              </li>
            ))}
          </ol>
        </nav>
        {step === 1 && (
          <button className="di-primary" onClick={() => navigate(2)}>Open Draft</button>
        )}
      </header>
      {simulator && !applied && <p>Choose an opponent to practice a game or series.</p>}
      <section
        hidden={step !== 0}
        className="di-card di-setup"
        aria-label="Matchup context"
      >
        {start.unavailable && !ctx.rival_id && (
          <p role="status">The original game context is unavailable. Select an edition and opponent.</p>
        )}
        <div className="match-sides">
          {picker("Blue")}
          <span className="versus">VS</span>
          {picker("Red")}
        </div>
        {hint && (
          <p className="match-hint" role="status">
            {hint}
          </p>
        )}
        <div className="match-actions">
          <button className="di-primary" disabled={blocked} onClick={() => navigate(1)}>
            Analyze {opponent?.name ?? "opponent"}
          </button>
          <button disabled={blocked} onClick={() => navigate(2)}>
            Open draft{opponent && ` vs ${opponent.name}`}
          </button>
        </div>
        <details className="history-filters">
          <summary>
            More filters ·{" "}
            {[
              recent && "Latest competitions",
              (ctx.own_lineup || ctx.rival_lineup) && "Lineups",
              !recent && (ctx.own_scope?.competitions || ctx.rival_scope?.competitions) && "Competitions",
              ctx.season ?? "All seasons",
              ctx.calendar_year && separateYear ? ctx.calendar_year : null,
              opponent && ctx.patches && patchSelectionLabel(ctx.patches),
            ]
              .filter(Boolean)
              .join(" · ")}
          </summary>
          <div className="match-settings">
            <section className="match-plan" aria-labelledby="plan-heading">
              <h2 id="plan-heading">Match plan</h2>
              <div className="di-fields">
                <label>
                  Planned pick position
                  <select value={position} onChange={(e) => planPosition(e.target.value)}>
                    <option>Undecided</option>
                    <option>First</option>
                    <option>Second</option>
                  </select>
                </label>
                <label>
                  Planned series
                  <select value={format} onChange={(e) => planFormat(e.target.value)}>
                    <option>Undecided</option>
                    <option>BO1</option>
                    <option>BO3</option>
                    <option>BO5</option>
                  </select>
                </label>
              </div>
            </section>
            <section aria-labelledby="history-heading">
              <h2 id="history-heading">Match history</h2>
              <div className="di-fields">
                <label>
                  Season
                  <select
                    value={ctx.season ?? ""}
                    onChange={(e) => changeScope({ season: e.target.value || null })}
                  >
                    <option value="">All seasons</option>
                    {seasons.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </label>
                {separateYear && (
                  <label>
                    Calendar year
                    <select
                      value={ctx.calendar_year ?? ""}
                      onChange={(e) =>
                        changeScope({
                          calendar_year: e.target.value ? Number(e.target.value) : null,
                          season: null,
                          competition: null,
                        })
                      }
                    >
                      <option value="">All years</option>
                      {years.map((y) => (
                        <option key={y}>{y}</option>
                      ))}
                    </select>
                  </label>
                )}
              </div>
            </section>
          </div>
          {plan && rival && (
            <SampleFilters ctx={sample} editions={scoped} recent={recent}
              own={own} rival={rival} change={change} invalidate={invalidate}
              latestControl={
                <div className="recent-editions">
                  <button
                    aria-pressed={recent}
                    disabled={!canNarrow}
                    onClick={() => {
                      if (change({ patches: null, reference_patch: null, own_lineup: null, rival_lineup: null }))
                        setRecent(!recent);
                    }}
                  >
                    Latest competitions
                  </button>
                  <small>
                    {canNarrow
                      ? [
                          own && own.name + " · " + leagueLabel(lastOwn),
                          rival.name + " · " + leagueLabel(lastRival),
                        ]
                          .filter(Boolean)
                          .join(" / ")
                      : "No dated competition available"}
                  </small>
                </div>
              }
              patches={<>
                <div className="di-flex">
                  <button
                    aria-pressed={ctx.patches === null}
                    onClick={() => change({ patches: null, own_lineup: null, rival_lineup: null })}
                  >
                    All patches
                  </button>
                  {latest && latestEdition && (
                    <button
                      aria-pressed={ctx.patches?.length === 1 && ctx.patches[0] === latest.patch}
                      onClick={() => change({ patches: [latest.patch], own_lineup: null, rival_lineup: null })}
                    >
                      Latest sample · {latestEdition.competition} {latestEdition.season} · {latest.patch}
                    </button>
                  )}
                  <span>
                    {ctx.patches === null
                      ? (patchTeam?.patches.length ?? 0) + " patch groups"
                      : patchSelectionLabel(ctx.patches)}
                  </span>
                </div>
                <div className="patch-options">
                  {patchTeam?.patches.map((p) => (
                    <button
                      key={p.patch ?? "?"}
                      aria-pressed={ctx.patches?.includes(p.patch) ?? false}
                      onClick={() => {
                        const patches = ctx.patches?.includes(p.patch)
                          ? ctx.patches.filter((v) => v !== p.patch)
                          : [...(ctx.patches ?? []), p.patch];
                        change({ patches: patches.length ? patches : null, own_lineup: null, rival_lineup: null });
                      }}
                    >
                      {p.patch ?? "Unknown patch"} · {p.games}
                    </button>
                  ))}
                </div>
              </>}
            />
          )}
          <div className="filter-footer">
            <button
              type="button"
              onClick={() =>
                change({
                  ...allHistory,
                  own_scope: null,
                  rival_scope: null,
                  date_from: null,
                  date_to: null,
                  patches: null,
                  own_lineup: null,
                  rival_lineup: null,
                })
              }
            >
              Reset filters
            </button>
          </div>
        </details>
        {manual && <ManualEditor pool={pool} champions={options.champions} update={edit} />}
        {ctx.rival_lineup && (
          <button onClick={() => change({ rival_lineup: null })}>Clear opponent lineup filter ×</button>
        )}
        {ctx.own_lineup && (
          <button onClick={() => change({ own_lineup: null })}>Clear our lineup filter ×</button>
        )}
      </section>
      {applied && plan && (
        <Result
          practice={{
            catalog: options.champions,
            plan: { side: plan, position, format },
            step,
            started,
          }}
          ctx={applied}
          manual={manual ? pool : null}
          invalidate={invalidate}
          change={(patch) => {
            if (!discard()) return;
            const next = { ...ctx, ...patch };
            set(next);
            apply({ ...applied, ...patch });
          }}
        />
      )}
    </>
  );
}

function Load({ invalidate }: { invalidate: Invalidate }) {
  const { result, error, retry } = useDraftRead<Options>("options", {}, invalidate);
  const recovery = useRecovery();
  const incompatible = !!(result && recovery && !recovery.compatible(result));
  useLayoutEffect(() => {
    if (incompatible) invalidate("The available teams or champions changed. Start a new matchup.");
  }, [incompatible, invalidate]);
  if (incompatible) return null;
  if (!result) return <RequestState {...{ error, retry }}>Loading competitions and teams…</RequestState>;
  return result.editions.length ? (
    <TeamBadges options={result}>
      <Workspace options={result} invalidate={invalidate} />
    </TeamBadges>
  ) : (
    <p role="status">No eligible games are available in this data mode.</p>
  );
}

const idleMinutes = 15;
const idleMessage = "Workspace paused";

function ClosedWorkspace({ message, reload, restart }: { message: string; reload: () => void; restart?: () => void }) {
  const idle = message === idleMessage;
  return (
    <section className="workspace-closed" aria-labelledby="workspace-title">
      <div role="alert">
        <svg aria-hidden="true" width="48" height="48" viewBox="0 0 48 48" fill="none" stroke="currentColor"
          strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="24" cy="24" r="22" fill="currentColor" fillOpacity=".08" strokeOpacity=".35" />
          {idle ? <>
            <circle cx="24" cy="24" r="12" />
            <path d="M24 16v8l5 3" />
          </> : <>
            <rect x="14" y="21" width="20" height="14" rx="3" />
            <path d="M18 21v-4a6 6 0 0 1 12 0v4M24 27v2" />
          </>}
        </svg>
        <h1 id="workspace-title">{idle ? idleMessage : "Workspace closed"}</h1>
        <p>{idle
          ? `After ${idleMinutes} minutes of inactivity, Aracne paused this workspace. Resume to check access again.`
          : message}</p>
        {idle && restart && <p>Your work is held in this tab only. Closing or refreshing it will discard your progress.</p>}
      </div>
      <button type="button" className="di-primary" onClick={reload}>{restart ? "Resume workspace" : "Reload workspace"}</button>
      {restart && <button className="workspace-restart" type="button" onClick={restart}>Start over</button>}
    </section>
  );
}

export default function Preparation() {
  const [recovery] = useState(() => GRID_CANONICAL ? new WorkspaceRecovery() : null);
  useEffect(() => {
    if (!recovery) return;
    function protect(event: BeforeUnloadEvent) {
      const board = recovery?.board;
      if (!board || !(board.draft.moves.length || board.draft.series?.games.length ||
        board.draft.excluded.length)) return;
      event.preventDefault();
      event.returnValue = true;
    }
    window.addEventListener("beforeunload", protect);
    return () => window.removeEventListener("beforeunload", protect);
  }, [recovery]);
  const [closed, close] = useState("");
  const [expiring, warn] = useState(false);
  const [renewal, renew] = useState(0);
  const invalidate = useCallback((message: string) => {
    clearPrefill();
    recovery?.clear();
    warn(false);
    close(message);
  }, [recovery]);
  useEffect(() => {
    if (!GRID_CANONICAL || closed) return;
    let timer: ReturnType<typeof setTimeout>;
    let warning: ReturnType<typeof setTimeout>;
    function schedule() {
      clearTimeout(timer);
      clearTimeout(warning);
      warning = setTimeout(() => warn(true), (idleMinutes - 1) * 60_000);
      timer = setTimeout(() => {
        clearPrefill();
        warn(false);
        close(idleMessage);
      }, idleMinutes * 60_000);
    }
    function reset() {
      warn(false);
      schedule();
    }
    schedule();
    window.addEventListener("pointerdown", reset);
    window.addEventListener("keydown", reset);
    return () => {
      clearTimeout(timer);
      clearTimeout(warning);
      window.removeEventListener("pointerdown", reset);
      window.removeEventListener("keydown", reset);
    };
  }, [closed, renewal]);
  return (
    <div className="di di-stack">
      {closed ? (
        <ClosedWorkspace message={closed} reload={() => close("")}
          restart={closed === idleMessage && recovery?.setup ? () => {
            if (!window.confirm("Discard this matchup and series?")) return;
            recovery.clear();
            window.history.replaceState(null, "", paths[0]);
            close("");
          } : undefined}
        />
      ) : (
        <RecoveryContext.Provider value={recovery}>
          <Load invalidate={invalidate} />
        </RecoveryContext.Provider>
      )}
      {expiring && !closed && (
        <aside role="status" className="workspace-warning">
          <strong>Workspace pauses in less than a minute.</strong>
          <button type="button" onClick={() => { warn(false); renew((n) => n + 1); }}>Stay active</button>
        </aside>
      )}
    </div>
  );
}
