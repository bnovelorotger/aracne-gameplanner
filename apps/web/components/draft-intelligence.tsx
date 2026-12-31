import { useBanReview } from "./use-ban-review";
import { useEffect, useState } from "react";
import { leaderInputs } from "@/lib/standard-leader";
import { riskInput, validRiskOrder } from "@/lib/fearless-risk";
import type { Series } from "@/lib/draft-simulation";
import { readDraft, roles, tableOf, type Table, type WindowData, type Name, type Report, type Selection } from "@/lib/draft";
import { locks, roleProjection, versus } from "@/lib/draft-intelligence";
import { canFill, consequence, review, rolesFor, type ReviewState } from "@/lib/draft-recommendations";
import { other, type Actor, type Turn } from "@/lib/draft-simulation";
import { Lane, Portrait } from "./draft-art";
import { pressure, responses, pickRisk, strategicCosts } from "@/lib/draft-awareness";
import "./draft-intelligence.css";
import type { Outlook } from "@/lib/fearless-reserve";
import { ReserveCoverage, ReserveHint } from "./fearless-reserve";
import reserveStyles from "./fearless.module.css";

type Props = {
  fearless?: boolean;
  standardHybrid?: boolean;
  riskHistory?: Series['games'];
  costLimits?: readonly [number, number] | null;
  urgencyWeights?: readonly number[] | null;
  state: ReviewState & Turn;
  analysis: ReturnType<typeof review>;
  stage: (id: string) => void;
};
const teams = ["us", "them"] as const;
function Choices({ items, stage }: { items: Name[]; stage: Props["stage"] }) {
  return items.length ? (
    <div className="di03-choices">
      {items.map(c => (
        <button key={c.id} aria-label={"Inspect " + c.name} onClick={() => stage(c.id)}>
          <Portrait name={c.name} />{c.name}
        </button>
      ))}
    </div>
  ) : <small>Insufficient history</small>;
}

const pct = (share: number) => Math.round(share * 100) + "%";

function RoleLabel({ value }: { value?: string }) {
  if (!value) return null;
  return <>{value.split(" / ").map(part => roles.includes(part) ? <Lane key={part} role={part}/> : part)}</>;
}

function Share({ pool }: { pool: ReturnType<typeof pressure> }) {
  if (!pool) return null;
  const before = pct(pool.share), after = pct(pool.after);
  return <b data-low={pool.reliable && pool.after < .4} title={pool.reliable ? "Historical share left" : "Small sample"}>
    {before !== after && before + " → "}{after}{!pool.reliable && "*"}
  </b>;
}

const time = (stamp?: string | null) => stamp ? Date.parse(stamp) : -Infinity;
const rosterKey = (ids: string[]) => JSON.stringify([...ids].sort());
function PlayerPools({ scope, state, selected }: {
  scope?: WindowData; state: ReviewState; selected?: Name;
}) {
  const [key, choose] = useState("");
  // Only offer lineups represented in the active sample, including report filters.
  const lineups = ((scope && tableOf(scope,"lineup")?.rows) ?? [])
    .filter(r => r.lineup_ids?.length === 5 && new Set(r.lineup_ids).size === 5)
    .sort((a,b) => time(b.latest_game) - time(a.latest_game) || b.positive.games - a.positive.games);
  const lineup = lineups.find(r => rosterKey(r.lineup_ids) === key) ?? lineups[0];
  if (!scope || !lineup) return <small>No complete lineup in scope</small>;
  const tables = scope.tables.filter(t => t.metric === "role_player" && t.group && roles.includes(t.group));
  const players = lineup.lineup_ids.map(id => {
    const matches = tables.filter(t => t.rows[0]?.player_id === id);
    // Prefer the assignment observed on the lineup date, then the best-supported role in scope.
    const dated = (t: Table) => !!lineup.latest_game && t.rows.some(r => r.latest_game === lineup.latest_game);
    const table = matches.sort((a,b) => Number(dated(b)) - Number(dated(a)) ||
      b.comparable.games - a.comparable.games)[0];
    const pool = pressure(table, state.used, state.names, selected?.id);
    return { id, pool, role: table?.group, name: table?.rows[0].players[0] };
  }).sort((a,b) => roles.indexOf(a.role ?? "") - roles.indexOf(b.role ?? ""));
  return <>
    <select aria-label={scope.team.name + " lineup"} value={rosterKey(lineup.lineup_ids)}
      onChange={e => choose(e.target.value)} disabled={lineups.length === 1}>
      {lineups.map((r,i) => {
        const value = rosterKey(r.lineup_ids);
        return <option key={value} value={value}>
          {i === 0 && r.latest_game ? "Latest · " : ""}{r.latest_game?.slice(0,10) ?? "Undated"} · {r.label}
        </option>;
      })}
    </select>
    <div className="player-pools">
      {players.map(p => <div key={p.id} title={p.name ?? "No player role data"}>
        {p.role && <Lane role={p.role}/>}
        <span>{p.name ?? "—"}</span>
        {p.pool ? <Share pool={p.pool}/> : <b>—</b>}
      </div>)}
    </div>
  </>;
}

function useRiskOrder(route: 'standard-risk' | 'fearless-risk', payload: string | null) {
  const [result, setResult] = useState<{route:string; payload:string; order:number[]; leader?:string}>();
  useEffect(() => {
    if (!payload) return;
    const controller = new AbortController();
    readDraft<{origin:string; order:number[]; leader?:string}>(route,payload,controller.signal)
      .then(({order,leader}) => {
        if (!controller.signal.aborted && Array.isArray(order)) setResult({route,payload,order,leader});
      })
      .catch(() => { if (!controller.signal.aborted) setResult(undefined); });
    return () => controller.abort();
  },[route,payload]);
  return result?.route === route && result.payload === payload ? result : undefined;
}

type BoardData = Pick<ReviewState, "played" | "names" | "pools" | "used" | "own" | "rival">;
const phases = ["", "Opening bans", "First picks", "Second bans", "Final picks"];

export function DraftRecap({ board, advice }: { board: BoardData; advice?: React.ReactNode }) {
  const { played, pools, names, used } = board;
  return <details className="di03-live">
    <summary><strong>Live Draft Analysis</strong>Draft complete · Check final assignments
      <b className="di03-expand">Details</b></summary>
    <div className="live-cards">
      {teams.map(actor => {
        const ids = locks(played, actor);
        const team = roleProjection(pools[actor], ids, used, names, actor === "us" ? board.own : board.rival);
        return <section key={actor} data-team={actor}>
          <b>{pools[actor].label}</b>
          <div className="live-lineup">{ids.map(id => {
            const name = names.get(id)?.name;
            return name && <span key={id}><Portrait name={name}/>{name}</span>;
          })}</div>
          {team.flex.map(f => <small key={f.id}>{names.get(f.id)?.name} · <RoleLabel value={f.possible.join(" / ")}/></small>)}
          {!team.flex.length && <small>{team.rows.every(r => r.status === "Filled")
            ? "Five roles covered in the pool" : "Check assignments outside the recorded pool"}</small>}
        </section>;
      })}
      <section><b>Review</b>{advice || <span>Confirm lane assignments before recording the result.</span>}</section>
    </div>
  </details>;
}

function TurnCards({state, analysis, selected, stage, turns, hint, projections}: Pick<Props, "state" | "analysis" | "stage"> & {
  selected?: Name; turns: Turn[]; hint: React.ReactNode; projections: Record<Actor, ReturnType<typeof roleProjection>>;
}) {
  const {pools, names, used, played, kind} = state;
  const {focus, scopes} = analysis;
  const remaining = turns.slice(played.length + 1);
  const next = remaining[0];
  const nextPick = remaining.find(t => t.kind === "Pick");

  const candidates = [...new Map([...analysis.priorities, ...analysis.options].map(c => [c.id,c])).values()]
    .filter(c => !used.has(c.id)).slice(0,3);
  const list: Name[] = selected && !candidates.some(c => c.id === selected.id)
    ? [selected, ...candidates.slice(0,2)] : candidates;
  function preview(c?: Name) {
    // Compare the same role across both teams, prioritizing the affected team's unfilled lanes.
    const lanes = [focus, other(focus)].flatMap(team => projections[team].rows
      .filter(r => r.status !== "Filled" && (!c || r.available.includes(c.id)))
      .sort((a,b) => Number(a.status !== "Open") - Number(b.status !== "Open") || a.available.length - b.available.length));
    const role = lanes.find(l => l.total)?.role;
    return teams.map(team => {
      const row = projections[team].rows.find(r => r.role === role);
      const effect = c && consequence(state, team, c.id);
      // If neither team has a relevant lane, compare whole pools on both sides.
      const before = role ? row?.available : effect && [...effect.before];
      const available = before?.filter(id => id !== c?.id) ?? [];
      const scope = scopes[team];
      const table = scope && (role ? tableOf(scope, "role_pool", role) : tableOf(scope, "pick"));
      const weight = pressure(table, used, names, c?.id);
      const secured = effect?.secured && c;
      const known = role ? row?.total : pools[team].ids.size;
      const count = secured ? "Picked" : !known || !before ? "—" : row?.status === "Filled" ? "Filled"
        : before.length + (available.length !== before.length ? " → " + available.length : "");
      const fit = effect?.wasPossible && !effect.possible ? "Check role coverage"
        : secured ? rolesFor(pools[team], secured.id).join(" / ") || "Role unverified"
        : row?.status === "Flex" ? "Flex" : row?.status === "Unknown" ? "Role unverified" : null;
      const backup = !secured && row?.status === "Open" && available.length === 1 && names.get(available[0]);
      return {team,role: role ?? (c ? "All roles" : undefined),count,fit,weight,backup,secured};
    });
  }
  const current = preview(selected);
  return <>
    <div className="live-head">
      {selected && <Portrait name={selected.name}/>}
      <b>{selected ? kind + " preview · " + selected.name : phases[state.phase]}</b>
      <span>{hint}</span>
    </div>
    <div className="live-cards">
      {current.map(({team, role, count, fit, weight, backup, secured}) =>
        <section key={team} data-team={team}>
          <b>{team === "us" ? "Our options" : "Rival options"} · {pools[team].label}</b>
          <div><strong>{count}</strong> {!secured && <RoleLabel value={role}/>} {fit && <RoleLabel value={fit}/>}</div>
          {!secured && weight && <>
            <div className="live-meter"><div style={{width:pct(weight.share)}}/><div style={{width:pct(weight.after)}}/></div>
            <small>Pool left · {pct(weight.share)}{weight.after !== weight.share && " → " + pct(weight.after)}{!weight.reliable && " · Small sample"}</small>
          </>}
          {backup && <small>Last option in pool · {backup.name}</small>}
        </section>)}
      <section><b>{next ? "Up next" : "Last pick"}</b>
        <div>{next ? pools[next.actor].label + " · " + next.kind + " " + next.slot : "Verify the final lane assignments."}</div>
        {nextPick && nextPick !== next && <small>Next pick · {pools[nextPick.actor].label}</small>}
        {kind === "Ban" && <small>{remaining.filter(t => t.phase === state.phase).length} bans left in this phase after this turn</small>}
      </section>
    </div>
    {list.length > 0 && <details className="live-more live-compare">
      <summary>Compare options · {list.length}</summary>
      <div className="live-row live-labels"><b>{kind}</b><b>Our pool</b><b>Rival pool</b></div>
      {list.map(c => {
        const impact = preview(c);
        return <div key={c.id} className="live-row" data-current={c.id === selected?.id}>
          <button aria-label={"Preview " + c.name} aria-pressed={c.id === selected?.id} onClick={() => stage(c.id)}>
            <Portrait name={c.name}/><span>{c.name}<small><RoleLabel value={impact[0].role}/></small></span>
          </button>
          {impact.map(({team,count,weight,fit,secured,backup}) => <div data-team={team} key={team}>
            <b>{count}</b>{!secured && weight && <small>{pct(weight.after)}{!weight.reliable && "*"}</small>}
            <small>{fit ? <RoleLabel value={fit}/> : backup && "Only " + backup.name}</small>
          </div>)}
        </div>;
      })}
    </details>}
  </>;
}

export function LiveAnalysis({ outlook, advice, report, later, state, analysis, stage, next, selected, turns, inspect, urgencyWeights, costLimits, fearless, riskHistory, standardHybrid }: Props & {
  outlook:Outlook|null; advice?: React.ReactNode; report: Report; later: boolean; next?: Turn; selected?: Name; turns: Turn[]; inspect: (s: Selection) => void;
}) {
  const { pools, used, played, names } = state;
  const [coverage, setCoverage] = useState<"Teams"|"Players"|"Fearless">("Teams");
  const players = coverage==="Players";
  const future = coverage==="Fearless" && !!outlook;
  const warning = outlook && (outlook.warning || outlook.jointLoss);
  function project(actor: Actor) {
    const scope = analysis.scopes[actor];
    const projection = roleProjection(pools[actor], locks(played, actor), used, names, scope);
    return { ...projection, rows: projection.rows.map(r => ({
      ...r, pool: pressure(scope && tableOf(scope,"role_pool",r.role), used, names, selected?.id),
    })) };
  }
  const projections = { us: project("us"), them: project("them") };
  const shared = analysis.options.filter(o => o.overlap);
  const contested = roles.map((role, i) => {
    const a = projections.us.rows[i], b = projections.them.rows[i];
    const both = shared.filter(o => a.available.includes(o.id) && b.available.includes(o.id));
    return { role, both, open: a.status === "Open" && b.status === "Open" };
  }).filter(r => r.open && r.both.length).sort((a,b) => a.both.length - b.both.length)[0];
  const enemy = other(state.actor);
  const eligible = (actor: Actor) => new Set(projections[actor].rows
    .filter(r => r.status === "Open" || r.status === "Flex").map(r => r.role));
  const risks = pickRisk(analysis.options,turns,played.length,analysis.scopes[enemy],
    eligible(enemy),eligible(state.actor),urgencyWeights);
  const baseline = risks.filter(r => r.rankScore > 0);
  const ownScope = analysis.scopes[state.actor], rivalScope = analysis.scopes[enemy];
  const hybrid = !fearless && standardHybrid && !!urgencyWeights;
  const history = hybrid ? [] : fearless ? riskHistory : undefined;
  const input = history && ownScope && rivalScope
    ? riskInput(baseline.map(r=>r.id),turns,played.length,ownScope,rivalScope,eligible(enemy),
        eligible(state.actor),used,history) : null;
  const game = fearless && riskHistory ? riskHistory.length + 1 : undefined;
  const branch = game === 1 ? "opener" : game && input?.pick && !input.ban ? "refit" : undefined;
  const extra = (hybrid || branch) && input && ownScope && rivalScope
    ? leaderInputs(baseline.map(r=>r.id),turns,played,ownScope,rivalScope,eligible(enemy),eligible(state.actor))
    : undefined;
  const full = input && JSON.stringify({...input,extra,game});
  // Numeric payloads are ASCII. Keep S2 and F4 available within the gateway's 64 KiB limit.
  const payload = full && full.length > 65536 ? JSON.stringify(input) : full;
  const response = useRiskOrder(hybrid ? "standard-risk" : "fearless-risk", payload);
  const mode = input?.pick ? input.ban ? "mixed" : "pick" : "ban";
  const specialist = !!extra && payload === full && response?.leader === (hybrid ? mode : branch);
  const ranked = response && (response.leader === undefined || specialist)
    && validRiskOrder(response.order,baseline.length,!!hybrid,specialist);
  const exposed = ranked ? response.order.map(i=>baseline[i]) : baseline;
  const leaderLabel = mode === "ban" ? "Ban only" : mode === "pick" ? "Pick only" : "Mixed";
  const fearlessLabel = specialist
    ? "Fearless · #1 " + (branch === "opener" ? "S3" : "F6 Pick") + " · #2–3 Pick + Ban"
    : "Fearless · Pick + Ban";
  const costs = strategicCosts(pools[state.actor],analysis.scopes[state.actor],names,used,
    new Set(locks(played,state.actor)),eligible(state.actor),canFill,costLimits);
  const immediate = exposed[0];

  const windowSize = risks[0]?.actions;
  const riskHint = state.kind === "Ban" ? "Available on pick turns"
    : !turns.slice(played.length+1).some(t => t.actor === state.actor && t.kind === "Pick") ? "Final pick for this team"
    : windowSize === 0 ? "Consecutive picks · No rival action"
    : !immediate ? "Insufficient rival evidence"
    : windowSize + " rival actions before next pick · " + (ranked
      ? hybrid ? "#1 " + (specialist ? leaderLabel : "Historical") + " · #2–3 Pick + Ban" : fearlessLabel
      : urgencyWeights ? "Historical signals" : "Heuristic");
  const riskIndex = exposed.findIndex(r => r.id === selected?.id);
  const selectedCost = costs?.find(c => c.id === selected?.id);
  const probe = selected && state.kind === "Pick" && next?.actor === enemy && next.kind === "Pick"
    ? [...played, { id:selected.id, actor:state.actor, phase:state.phase, kind:state.kind, slot:state.slot }] : played;
  const responder = probe === played ? state.actor : enemy;
  const reply = responses(analysis.scopes[responder],responder,probe,turns,names,
    selected ? new Set([...used,selected.id]) : used);
  const vulnerable = teams.flatMap(actor => projections[actor].rows.flatMap(r =>
    r.status === "Open" && r.pool?.reliable && r.pool.share < .4
      ? [{actor,role:r.role,share:r.pool.share}] : [])).sort((a,b) => a.share-b.share)[0];
  const thin = teams.flatMap(actor => projections[actor].rows
    .filter(r => r.status === "Open" && r.available.length <= 1)
    .map(r => ({ ...r, actor }))).sort((a,b) => a.available.length - b.available.length)[0];
  const effects = selected ? teams.map(actor => ({ actor, ...consequence(state, actor, selected.id) })) : [];
  const loss = effects.find(e => e.wasPossible && !e.possible);
  const message = loss ? pools[loss.actor].label + " would lose role coverage"
    : vulnerable ? <>{pools[vulnerable.actor].label} <Lane role={vulnerable.role}/> · {pct(vulnerable.share)} left</>
    : thin ? <>{pools[thin.actor].label} <Lane role={thin.role}/> · {thin.available.length} left</>
    : contested ? <><Lane role={contested.role}/> · {contested.both.length} shared</>
    : shared.length ? shared.length + " shared"
    : !pools.us.ids.size ? "Our pool unavailable" : "No shared picks remaining";
  return (
    <details className="di03-live">
      <summary>
        <strong className="live-title">Live Draft Analysis</strong>
        {!loss && warning ? <ReserveHint data={outlook} pools={pools}/> : loss || selected || !advice ? (
          <span className="phase-advice" aria-live="polite"><b>{phases[state.phase]}</b>
            {loss || !selected ? message : <>{selected.name} · {
              selectedCost && state.kind === "Ban" ? "Strategic cost · " + selectedCost.label :
              reply?.rows[0] ? "Observed reply · " + reply.rows[0].name : message}</>}
          </span>
        ) : advice}
        {outlook?.risk && <span className={reserveStyles.marker}
          title="Check future options in Role coverage · Fearless">◆ Fearless</span>}
        <b className="di03-expand">Details</b>
      </summary>
      <TurnCards {...{state,analysis,selected,stage,turns,projections}} hint={
        loss ? message : reply?.rows[0] ? "Observed reply · " + reply.rows[0].name + " · " + reply.rows[0].row.positive.games + " games"
        : selected && selectedCost && state.kind === "Ban" ? <>Strategic cost · {selectedCost.label} <Lane role={selectedCost.role}/></>
        : immediate && state.phase === 2 ? "At risk before next pick · " + immediate.name
        : selected ? advice || message : message
      }/>
      <details className="live-more coverage" open={state.phase >= 3 || !!loss || !!outlook?.risk}>
        <summary>Role coverage</summary>
        <div className="coverage-controls" role="group" aria-label="Coverage view">
          <button aria-pressed={!players && !future} onClick={() => setCoverage("Teams")}>Teams</button>
          <button aria-pressed={players} onClick={() => setCoverage("Players")}>Players</button>
          {outlook && <button aria-pressed={future} onClick={()=>setCoverage("Fearless")}>Fearless</button>}
          <small>{future ? <>Unspent{outlook.champion && " after "+outlook.champion} · Up to {outlook.games} more {outlook.games===1?"game":"games"}</>
            : players ? "Player pools in scope" : "Available · Pool left"}</small>
        </div>
        {future ? <ReserveCoverage data={outlook} pools={pools}/> : <>
        <div className="di03-columns">
          {teams.map(actor => {
            const team = projections[actor], effect = effects.find(e => e.actor === actor);
            return <section key={actor} data-team={actor}>
              <b>{pools[actor].label}</b>
              <div hidden={players}>
                <div className="di03-lanes">
                  {team.rows.map((r,i) => {
                    const after = effect?.roles[i].after.length;
                    return <div key={r.role} data-status={r.status} title={r.role + " · " + r.status}>
                      <Lane role={r.role}/>
                      <span>{r.status === "Filled" ? "✓" : r.total ? r.available.length : "—"}
                        {r.status !== "Filled" && after !== undefined && after !== r.available.length && " → " + after}
                      </span>
                      {r.status !== "Filled" && <Share pool={r.pool}/>}
                    </div>;
                  })}
                </div>
                {team.flex.map(f => <small key={f.id}>{names.get(f.id)?.name} · Flex {f.distribution.map(d =>
                  <span key={d.role}> <Lane role={d.role}/>{d.share === null ? "" : pct(d.share)}</span>)}</small>)}
                {effect?.wasPossible && !effect.possible && <small>Role coverage lost</small>}
              </div>
              <div hidden={!players}>
                <PlayerPools scope={analysis.scopes[actor]} state={state} selected={selected}/>
              </div>
            </section>;
          })}
        </div>
        {!players && shared.length > 0 && <div className="coverage-shared">
          <b>Shared {contested && <Lane role={contested.role}/>}</b>
          <Choices items={(contested?.both ?? shared).slice(0,3)} stage={stage} />
        </div>}
        </>}
      </details>
      <details className="live-more">
        <summary>Evidence</summary>
      <div className="di03-columns aware-tactics">
        <small className="pool-key">Counts show available champions. % = historical pick share left. * Small sample. Player roles use assignments in scope, prioritizing the lineup date, then games played.</small>
        <section className="aware-risk" aria-label="Pick Risk">
          <b>Pick Risk · {pools[state.actor].label}</b>
          <small title={riskHint}>{riskHint.split(" · ")[0]}</small>

          {exposed.slice(0,3).map((o,i) => <button key={o.id} onClick={() => stage(o.id)}
            aria-pressed={selected?.id === o.id}>
            <span>#{i+1}</span><Portrait name={o.name}/>{o.name}
            <b>{fearless && o.signals.length===2 ? "Pick / Ban" : "Rival "+o.signals.join(" / ").toLowerCase()}</b></button>)}
        </section>
        <section className="aware-cost" aria-label="Strategic Cost">
          <b>Strategic Cost · {pools[state.actor].label}</b>
          {!costs ? <small>Coverage unverified</small> : !costs.length && <small>No open roles</small>}
          {costs?.slice(0,3).map(o => <button key={o.id} onClick={() => stage(o.id)}
            aria-pressed={selected?.id === o.id} data-level={o.level}>
            <Portrait name={o.name}/><span>{o.name}<small><Lane role={o.role}/> {o.level===3 ? "Breaks role coverage"
              : o.backups + (o.repeated ? " repeated" : fearless && costLimits ? " observed" : "") + (o.backups===1 ? " backup" : " backups")}
              {o.share!==null && " · " + pct(o.share) + " of pool"}</small></span>
            <b>{o.label}</b></button>)}
        </section>
        {selected && <div className="aware-preview" aria-live="polite">
          <strong>{selected.name}</strong>
          <span>Pick Risk · {riskIndex>=0 ? "#"+(riskIndex+1)+" of "+exposed.length :
            immediate ? "Insufficient evidence" : riskHint}</span>
          <span>Strategic Cost · {selectedCost ? <>{selectedCost.label} <Lane role={selectedCost.role}/></> : "Unverified"}</span>
        </div>}
        <section className="aware-replies">
          <b>Observed responses · {pools[responder].label}</b>
          {reply ? <><small>{reply.table.group} · {reply.table.comparable.games} games</small>
            {reply.rows.slice(0,3).map(({id,name,row,wins,outcomes}) => <button key={id}
              onClick={() => inspect({scope:reply.scope,table:reply.table,row})}>
              <Portrait name={name}/>{name}
              <small>{row.positive.games} games · {row.positive.series} series</small>
              <b>{outcomes ? pct(wins/outcomes) + " W/R · " + wins + "/" + outcomes : "—"} ↗</b>
            </button>)}
            {!reply.rows.length && <small>Recorded picks unavailable</small>}</>
            : <small>No exact adjacent pick block in this sample</small>}
        </section>
      </div>
      {next && selected && <NextOptions {...{ state, next, selected,report,later }} />}
    </details>
    </details>
  );
}

function NextOptions({ state, next, selected,report,later }: Pick<Props, "state"> & { next: Turn; selected: Name; report:Report; later:boolean }) {
  const projected = useBanReview({
    ...state, ...next,
    used: new Set([...state.used, selected.id]),
    played: [...state.played, { actor: state.actor, kind: state.kind, id: selected.id, slot: state.slot, phase: state.phase }],
  }, report, 1, later)!;
  return (
    <div className="di03-next">
      <b>After {selected.name} · {state.pools[next.actor].label} · {next.kind} {next.slot}</b>
      {projected.priorities.slice(0,3).map(c => <span key={c.id}><Portrait name={c.name} />{c.name}</span>)}
      {!projected.priorities.length && <small>Insufficient history</small>}
    </div>
  );
}

export function ChampionContext({ state, analysis, stage, chosen, inspect }: Props & {
  chosen: Name; inspect: (s: Selection) => void;
}) {
  const { focus, scopes, options } = analysis;
  const { names, played, pools } = state;
  const scope = scopes[focus];
  const lanes = rolesFor(pools[focus], chosen.id);
  const alternatives = options.filter(o => o.id !== chosen.id && o.roles.some(r => lanes.includes(r)));
  const allies = locks(played, focus);
  const duos = scope && tableOf(scope, "duo");
  const pairs = duos?.rows.filter(r => r.members?.includes(chosen.id) &&
    r.members.some(id => allies.includes(id)) && r.positive.games)
    .sort((a,b) => b.positive.games - a.positive.games) ?? [];
  const rivals = locks(played, other(focus)).flatMap(id => {
    const n = names.get(id);
    const record = n && versus(scope, chosen.name, n.name);
    return n && record ? [{ ...n, ...record }] : [];
  }).sort((a,b) => b.games - a.games);
  const together = scope && duos ? pairs.map(row => {
    const partner = names.get(row.members!.find(id => id !== chosen.id)!);
    const rec = row.record;
    return <button key={row.selector} className="di-link" onClick={() => inspect({ scope, table: duos, row })}>
      With {partner?.name} · {rec?.outcomes && rec.wins != null
        ? rec.wins + "/" + rec.outcomes + " wins" : row.positive.games + " games"} ↗
    </button>;
  }) : [];
  const against = rivals.map(r => <span key={r.id}>vs {r.name} · {r.wins}/{r.games} wins</span>);
  return (
    <div className="di03-context">
      <b>{pools[focus].label} · {state.kind === "Ban" ? "Ban target" : "Picking"}</b>
      {together[0]}
      {against[0]}
      {(together.length > 1 || against.length > 1) && (
        <details className="di03-history">
          <summary>More matchups</summary>
          {together.slice(1)}
          {against.slice(1)}
        </details>
      )}
      {!pairs.length && !rivals.length && <small>{!scope ? "No team history" : played.some(m => m.kind === "Pick")
        ? "No matching games with these picks" : "No picks locked yet"}</small>}
      <small>{alternatives.length ? "Same role" : "Other options"}</small>
      <Choices items={(alternatives.length ? alternatives : options.filter(o => o.id !== chosen.id)).slice(0,2)} stage={stage} />
    </div>
  );
}

export function HistoryDetail({ analysis, chosen }: Pick<Props,"analysis"> & { chosen: Name }) {
  return (
    <details className="di03-history">
      <summary>Pick order &amp; players</summary>
      {teams.map(actor => {
        const scope = analysis.scopes[actor];
        const row = scope && tableOf(scope,"pick")?.rows.find(r => r.champion_id === chosen.id);
        if (!scope || !row?.positive.games) return null;
        return (
          <div key={actor}>
            <b>{scope.team.name}</b>
            <span>{row.slots?.map((n,i) => "#" + (i+1) + " · " + n).join("　") || "Order unknown"}</span>
            <small>{row.players.join(", ") || "Players unknown"}</small>
          </div>
        );
      })}
    </details>
  );
}
