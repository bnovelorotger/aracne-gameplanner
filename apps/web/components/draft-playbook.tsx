import { useState } from "react";
import { roles, tableOf, type Name, type Selection } from "@/lib/draft";
import { playbookContext, playbookRows, type PlaybookBoard } from "@/lib/draft-playbook";
import { Lane, Portrait } from "./draft-art";
import "./draft-playbook.css";

type Props = { board: PlaybookBoard; inspect: (s: Selection) => void };
const teams = ["us","them"] as const;
const phases = ["", "Openers & bans", "First rotation", "Pairings", "Closing picks"];

export function DraftPlaybook({board, inspect}: Props) {
  const [visited, visit] = useState(false);
  if (board.rival.matchup_counts) return null;
  return <details className="draft-book" onToggle={e => { if (e.currentTarget.open) visit(true); }}>
    <summary><b>Our options</b><span>Opponent tendencies</span><small>{phases[board.turn.phase]}</small></summary>
    {visited && <Patterns key={JSON.stringify([board.turn,board.played,board.pools.us.teamId,board.pools.them.teamId])}
      board={board} inspect={inspect}/>}
  </details>;
}

function Patterns({board, inspect}: Props) {
  const [role, filter] = useState("");
  const [anchors, choose] = useState<Record<string,string>>({});
  const [detail, expand] = useState("");
  const [practice, rehearse] = useState(false);
  const [first, setFirst] = useState("");
  const [replies, setReplies] = useState<Record<string,string>>({});
  const panels = teams.map(actor => {
    const scope = actor === "us" ? board.own : board.rival;
    const context = playbookContext(board,actor);
    const bot = board.pools[actor].byRole.get("BOTTOM");
    const preferred = board.turn.phase === 3 && context.anchors.find(c => bot?.has(c.id));
    let anchor = anchors[actor] === "" ? undefined :
      context.anchors.find(c => c.id === anchors[actor]) ?? (preferred || context.anchors[0]);
    let data = playbookRows(board,actor,anchor,role);
    if (anchor && !data.games && anchors[actor] === undefined) {
      // Show the general rotation under its own label if no paired sample exists.
      anchor = undefined;
      data = playbookRows(board,actor,anchor,role);
    }
    const table = scope && tableOf(scope,context.ban ? "ban_made" : "pick");
    return {actor, scope, table, anchor, ...context, ...data};
  });
  const sequence = panels.filter(p => p.next && p.rows.length)
    .sort((a,b) => board.turns.indexOf(a.next!) - board.turns.indexOf(b.next!));
  const lead = sequence[0]?.rows.slice(0,3).find(c => c.id === first);
  const answer = lead && sequence[1]?.rows.filter(c => c.id !== first).slice(0,3).find(c => c.id === replies[first]);
  const canPractice = sequence.length === 2 && sequence[0].rows.some(a => sequence[1].rows.some(b => a.id !== b.id));
  const active = practice && canPractice;
  function reset() { setFirst(""); setReplies({}); expand(""); }
  const action = (c: Name, index: number) => {
    const p = sequence[index];
    return <span data-team={p.actor}><Portrait name={c.name}/>{p.next!.kind} {p.next!.slot} · {c.name}</span>;
  };
  return <div className="book-body">
    <div className="book-bar">
      <div role="group" aria-label="Playbook role">
        <button aria-pressed={!role} onClick={() => {filter(""); reset();}}>All</button>
        {roles.map(r => <button key={r} title={r} aria-label={r} aria-pressed={role === r}
          onClick={() => {filter(role === r ? "" : r); reset();}}><Lane role={r}/></button>)}
      </div>
      {canPractice && <button aria-pressed={active} onClick={() => rehearse(!practice)}>
        {active ? "Exit rehearsal" : "Rehearse"}</button>}
    </div>
    <div className="book-panels">
      {panels.map(p => {
        const {actor,scope,table,anchor,games,ban,next,start,end} = p;
        const second = sequence[1] === p;
        const selected = second ? answer : lead;
        const rows = p.rows.filter(c => !active || !second || c.id !== lead?.id).slice(0,3);
        const expanded = !active && rows.find(c => detail === actor + c.id);
        const evidence = expanded && table?.rows.find(r => r.champion_id === expanded.id);
        return <section key={actor} data-team={actor}>
          <div className="book-title">
            <b>{active && (second ? "2 · " : "1 · ")}{board.pools[actor].label}</b>
            {p.anchors.length && next && next.slot <= end ?
              <select aria-label={board.pools[actor].label + " context"} value={anchor?.id ?? ""}
                onChange={e => {choose({...anchors,[actor]:e.target.value}); reset();}}>
                {p.anchors.map(c => <option key={c.id} value={c.id}>{p.against ? "After" : "With"} {c.name}</option>)}
                <option value="">{p.title}</option>
              </select> : <small>{p.title}</small>}
          </div>
          {!next || !start || start > end ? <small>Rotation complete</small> :
            !scope ? <small>No team history</small> : !games ? <small>No matching drafts</small> :
            !rows.length ? <small>No available matches</small> :
            rows.map(c => {
              const peak = Math.max(...c.slots);
              const slot = c.slots.flatMap((n,i) => n === peak ? [i+1] : []).join("/");
              const timing = c.slots.flatMap((n,i) => n ? [(ban ? "Ban " : "Pick ")+(i+1)+" · "+n] : []).join(" / ");
              return <button className="book-row" key={c.id} title={active ? undefined : timing}
                aria-label={c.name + " · " + c.games + "/" + games + " games · " + timing}
                aria-expanded={active ? undefined : expanded === c}
                aria-pressed={active ? selected?.id === c.id : undefined}
                disabled={active && second && !lead}
                onClick={() => {
                  if (!active) expand(expanded === c ? "" : actor + c.id);
                  else if (second) setReplies({...replies,[first]:c.id});
                  else setFirst(c.id);
                }}>
                <Portrait name={c.name}/><b>{c.name}</b>
                <span className="book-count" data-thin={games < 10} title={games < 10 ? "Small sample" : "Games"}>{c.games}/{games}</span>
                <span className="book-barline"><i style={{width:100*c.games/games+"%"}}/></span>
                <strong>{Math.round(100*c.games/games)}%</strong>
                {!active && <small>{start === end ? "" : (ban ? "B" : "P") + slot} {expanded === c ? "⌃" : "⌄"}</small>}
              </button>;
            })}
          {expanded && <div className="book-timing">
            <b>{expanded.name}</b>
            {expanded.slots.map((count,i) => count > 0 && <span key={i}>{ban ? "Ban" : "Pick"} {i+1} · <b>{count}</b></span>)}
            {scope && table && evidence && <button onClick={() => inspect({scope,table,row:evidence})}>
              Full history ↗</button>}
          </div>}
        </section>;
      })}
    </div>
    {active && <div className="book-line" aria-live="polite">
      <b>Rehearsal</b>
      {lead ? <>{action(lead,0)} → {answer ? action(answer,1) : "Choose a reply"}</>
        : "Choose a " + sequence[0].next!.kind.toLowerCase() + " for " + board.pools[sequence[0].actor].label}
    </div>}
  </div>;
}
