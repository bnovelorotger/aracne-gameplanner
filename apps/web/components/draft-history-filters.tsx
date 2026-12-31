import { useState, type ReactNode } from "react";
import type { Context, Edition, Team, WindowData } from "@/lib/draft";
import { inLeague, patchSelectionLabel, toggleLineup } from "@/lib/draft-history";
import { useDraftRead } from "./draft-evidence";

type Choices = NonNullable<WindowData["lineup_choices"]>;
type Props = {
  ctx: Context;
  own?: Team;
  rival: Team;
  change: (patch: Partial<Context>) => boolean;
  invalidate: (message: string) => void;
};

function orderLineups(rows: Choices) {
  const time = (row: Choices[number]) => {
    const value = Date.parse(row.latest_game ?? "");
    return Number.isFinite(value) ? value : -Infinity;
  };
  const choices = [...rows].sort((a, b) => time(b) - time(a));
  const [first, second] = choices;
  const dated = first && Number.isFinite(time(first));
  const tied = dated && second && time(first) === time(second);
  return { choices, latest: dated && !tied ? first : null, tied };
}

function Lineups({ ctx, own, rival, change, invalidate }: Props) {
  const { result, error, retry } = useDraftRead<{ origin: string; own: Choices; rival: Choices }>(
    "lineups", { ...ctx, own_lineup: null, rival_lineup: null }, invalidate,
  );
  if (error) return <p role="alert">{error} <button onClick={retry}>Retry</button></p>;
  if (!result) return <p role="status">Loading lineups…</p>;
  const menus = { own: orderLineups(result.own), rival: orderLineups(result.rival) };
  const latestOwn = own && menus.own.latest;
  const latestRival = menus.rival.latest;
  const unavailable = [
    ...(own && !latestOwn ? [menus.own.tied ? "Latest lineups tied for " + own.name : "No dated lineup for " + own.name] : []),
    ...(!latestRival ? [menus.rival.tied ? "Latest lineups tied for " + rival.name : "No dated lineup for " + rival.name] : []),
  ];
  const matches = (selection: string[][] | null, row: Choices[number]) =>
    selection?.length === 1 && JSON.stringify(selection[0]) === JSON.stringify(row.lineup_ids);
  const pressed = !!latestRival && matches(ctx.rival_lineup, latestRival)
    && (!own || (!!latestOwn && matches(ctx.own_lineup, latestOwn)));
  return <>
    <div className="recent-editions">
      <button type="button" aria-pressed={pressed} disabled={unavailable.length > 0}
        onClick={() => {
          if (!latestRival || (own && !latestOwn)) return;
          change({
            own_lineup: pressed || !latestOwn ? null : [latestOwn.lineup_ids],
            rival_lineup: pressed ? null : [latestRival.lineup_ids],
          });
        }}>
        Latest lineups
      </button>
      {unavailable.length > 0 && <small>{unavailable.join(" · ")}</small>}
    </div>
    <div className="sample-columns">
    {(["own", "rival"] as const).map(side => {
      const team = side === "own" ? own : rival;
      if (!team) return null;
      const key = side === "own" ? "own_lineup" : "rival_lineup";
      const selected = ctx[key];
      const { choices, latest } = menus[side];
      return <section key={side} aria-label={team.name + " lineups"}>
        <h3>{team.name}</h3>
        {!choices.length ? <p>No complete lineup in this sample.</p> : <>
          <button aria-pressed={!selected} onClick={() => change({ [key]: null })}>All lineups</button>
          <div className="roster-list">
            {choices.map((row) => <button key={JSON.stringify(row.lineup_ids)}
              aria-pressed={selected?.some(ids => JSON.stringify(ids) === JSON.stringify(row.lineup_ids)) ?? false}
              onClick={() => change({ [key]: toggleLineup(selected, row.lineup_ids) })}>
              {row.label}
              <small>{row === latest && "Latest · "}{row.positive.games} {row.positive.games === 1 ? "game" : "games"} · {row.positive.series} series</small>
            </button>)}
          </div>
        </>}
      </section>;
    })}
    </div>
  </>;
}

type ContextField = "Patches" | "Competitions" | "Lineups";

export function SampleFilters(props: Props & {
  editions: Edition[];
  recent: boolean;
  latestControl: ReactNode;
  patches: ReactNode;
}) {
  const { ctx, own, rival, editions, change, recent } = props;
  const [active, setActive] = useState<ContextField | null>(null);
  const count = (ctx.own_lineup?.length ?? 0) + (ctx.rival_lineup?.length ?? 0);
  const codes = [...new Set([ctx.own_scope, ctx.rival_scope].flatMap(scope =>
    scope?.competitions ?? (scope?.competition ? [scope.competition] : []),
  ))];
  const values = {
    Patches: patchSelectionLabel(ctx.patches),
    Competitions: recent ? "Latest competitions" : codes.length > 2
      ? codes.length + " competitions" : codes.join(" · ") || "All competitions",
    Lineups: count ? count + (count === 1 ? " lineup" : " lineups") : "All lineups",
  };
  function field(name: ContextField) {
    return <label>
      {name}
      <button type="button" className="context-trigger" id={"context-" + name}
        aria-label={name} aria-describedby={"value-" + name}
        aria-expanded={active === name} aria-controls="context-options"
        onClick={() => setActive(active === name ? null : name)}>
        <span id={"value-" + name}>{values[name]}</span>
        <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16">
          <path d="M3 6l5 5 5-5" fill="none" stroke="currentColor" strokeWidth="2" />
        </svg>
      </button>
    </label>;
  }
  return <section className="match-context" aria-labelledby="context-heading"
    onKeyDown={event => {
      if (event.key === "Escape" && active) {
        document.getElementById("context-" + active)?.focus();
        setActive(null);
      }
    }}>
    <h2 id="context-heading">Matchup Context</h2>
    <div className="match-settings">
      <div className="di-fields">{field("Patches")}{field("Competitions")}</div>
      {field("Lineups")}
    </div>
    <div id="context-options" hidden={!active} role="region"
      aria-labelledby={active ? "context-" + active : undefined}>
      {active === "Patches" && props.patches}
      {active === "Lineups" && <Lineups {...props} />}
      {active === "Competitions" && <>
        {props.latestControl}
      <div className="sample-columns">
        {(["own", "rival"] as const).map(side => {
          const team = side === "own" ? own : rival;
          if (!team) return null;
          const key = side === "own" ? "own_scope" : "rival_scope";
          const scope = ctx[key];
          const codes = [...new Set(editions.filter(e => (!scope?.tier || scope.tier === e.tier)
            && e.teams.some(t => t.id === team.id)).map(e => e.competition))].sort();
          const selected = recent ? [] : scope?.competitions ?? (scope?.competition ? [scope.competition] : []);
          const update = (values: string[]) => {
            const next = {
              tier: scope?.tier,
              competition: values.length === 1 ? values[0] : null,
              competitions: values.length > 1 ? values : null,
            };
            if (side === "own") return change({ own_scope: next, own_lineup: null });
            const available = inLeague(editions, next).flatMap(e =>
              e.teams.find(t => t.id === team.id)?.patches.map(p => p.patch) ?? [],
            );
            const kept = ctx.patches?.filter(patch => available.includes(patch));
            const patches = kept?.length ? kept : null;
            change({
              rival_scope: next, patches, rival_lineup: null,
              own_lineup: patches?.length === ctx.patches?.length ? ctx.own_lineup : null,
            });
          };
          return <section key={side} aria-label={team.name + " competitions"}>
            <h3>{team.name}</h3>
            <div className="di-flex">
              <button aria-pressed={!recent && !selected.length} onClick={() => update([])}>All</button>
              {codes.map(code => <button key={code} aria-pressed={selected.includes(code)}
                onClick={() => update(selected.includes(code) ? selected.filter(c => c !== code) : [...selected, code])}>{code}</button>)}
            </div>
          </section>;
        })}
      </div>
      </>}
    </div>
  </section>;
}
