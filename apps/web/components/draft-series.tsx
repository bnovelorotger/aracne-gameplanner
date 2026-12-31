import { useState } from "react";
import type { Name } from "@/lib/draft";
import type { Pools } from "@/lib/draft-pools";
import { blueActor, finishGame, prefix, score, turnCount, type Actor, type Draft, type Series } from "@/lib/draft-simulation";
import { Portrait } from "./draft-art";
import "./draft-series.css";

export function SeriesPanel({ draft, series, pools, names, open, toggle, review, inspect, change }: {
  draft: Draft; series: Series; pools: Pools; names: Map<string, Name>;
  open: boolean; toggle: (value:boolean)=>void; review?: number;
  inspect: (index?:number)=>void; change: (draft: Draft)=>void;
}) {
  const [expanded, expand] = useState<number[]>([]);
  const current = series.games.length;
  const games = [...series.games, {...draft,winner:series.winner}];
  const label = (actor:Actor)=>pools[actor].label;
  const pending = draft.cursor===turnCount && !series.winner && review===undefined;
  function faces(g:Draft, actor:Actor, kind:"Pick"|"Ban") {
    const moves=prefix(g).filter(m=>m.actor===actor && m.kind===kind);
    return <span className={"sg-faces sg-"+kind}>
      {Array.from({length:5},(_,i)=>{
        const m=moves[i];
        if (!m) return <span key={i} className="sg-empty"/>;
        const name = names.get(m.id)?.name ?? "Unknown";
        return <span key={i} title={kind+" "+m.slot+" · "+name}>
          <Portrait name={name}/><span className="sr-only">{name}</span>
        </span>;
      })}
    </span>;
  }
  function reset() {
    if (!window.confirm("Start a new series? This clears all games in this series.")) return;
    expand([]);
    change({side:draft.side,first:blueActor(draft.side),excluded:[],moves:[],cursor:0,
      series:{bestOf:series.bestOf,fearless:series.fearless,games:[]}});
  }
  return <section className="sg" aria-label="Series">
    <button className="sg-score" aria-label="Series overview" aria-expanded={open} onClick={()=>toggle(!open)}>
      <b>Series</b><span>{label("us")}</span><strong>{score(series,"us")}–{score(series,"them")}</strong><span>{label("them")}</span>
      <small>{series.winner?"Final":"Game "+(current+1)+" · Live"}</small>{open?"▴":"▾"}
    </button>
    {open && <div className="series-panel sg-overview">
      {pending && <div className="sg-head">
        <b>Game {current+1} · Who won?</b>
        {(["us","them"] as const).map(actor=><button key={actor} className="di-primary"
          onClick={()=>change(finishGame(draft,actor))}>{label(actor)} won</button>)}
      </div>}
      <div className="sg-row sg-label"><span>Game</span><span>{label("us")}</span><span>Score</span><span>{label("them")}</span></div>
      {games.map((g,i)=>{
        const live=!g.winner;
        const wins=games.slice(0,i+1).filter(x=>x.winner==="us").length;
        const result=live?"Live":g.winner==="us"?"W":"L";
        const shown=expanded.includes(i);
        return <div key={i} className="sg-line">
          <button className="sg-row" aria-label={"Game "+(i+1)}
            title={g.winner?label(g.winner)+" won · Open practice draft":"Return to live draft"}
            aria-current={(review===i || (live && review===undefined)) || undefined}
            onClick={()=>inspect(live?undefined:i)}>
            <strong>Game {i+1} <b data-result={g.winner}>{result}</b></strong>
            {faces(g,"us","Pick")}
            <b>{wins}–{i+(live?0:1)-wins}</b>{faces(g,"them","Pick")}
          </button>
          <button className="sg-more" aria-label={"Game "+(i+1)+" bans"} aria-expanded={shown}
            onClick={()=>expand(shown?expanded.filter(n=>n!==i):[...expanded,i])}>{shown?"−":"+"}</button>
          {shown && <div className="sg-row sg-expanded"><small>Bans</small>{faces(g,"us","Ban")}<span/>{faces(g,"them","Ban")}</div>}
        </div>;
      })}
      <div className="sg-footer">
        {series.winner && <button onClick={()=>change({...draft,series:{...series,winner:undefined}})}>Correct result</button>}
        {(!!current || !!series.winner) && <button onClick={reset}>New series</button>}
      </div>
    </div>}
  </section>;
}
