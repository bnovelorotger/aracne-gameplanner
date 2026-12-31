import type { Pools } from "@/lib/draft-pools";
import type { Outlook } from "@/lib/fearless-reserve";
import { Lane } from "./draft-art";
import styles from "./fearless.module.css";

export function ReserveHint({data,pools}:{data:Outlook;pools:Pools}) {
  const {warning:w,champion}=data;
  return <span className={"phase-advice "+styles.hint} aria-live="polite">
    <b>After {champion}</b>
    {w ? <>{pools[w.actor].label} <Lane role={w.role}/> · {w.count} left for {w.needed} {w.needed===1?"slot":"slots"} · {
      w.actor==="us" ? w.level==="short"?"Prepare another pick":"Keep a backup"
      : "Watch their pool"}</> : "Fewer distinct picks for later games · Check role coverage"}
  </span>;
}

export function ReserveCoverage({data,pools}:{data:Outlook;pools:Pools}) {
  return <div className={styles.reserve}>
    <div className="di03-columns">
      {data.teams.map(t=><section key={t.actor} data-team={t.actor}>
        <b>{pools[t.actor].label}</b>
        <div className="di03-lanes">
          {t.lanes.map(r=>{
            const note=r.count===null?"Insufficient history":r.count+" unspent · "+
              (t.manual?"Declared pool":"Picked in at least two series")+
              (r.thin?" · Small sample":r.level==="short"?" · Short":r.level?" · No spare":"");
            return <div key={r.role} data-level={r.level} title={r.role+" · "+note}>
              <Lane role={r.role}/>
              <span>{r.changed && r.count!==null && (r.count+1)+" → "}{r.count??"—"}{r.count!==null && r.thin && "*"}</span>
            </div>;
          })}
        </div>
      </section>)}
    </div>
    {data.gap!==null && data.gap>0 && <small className={styles.hint}>
      {data.gap} more distinct {data.gap===1?"pick":"picks"} needed across both teams if the series goes the distance.
    </small>}
    {data.teams.some(t=>t.lanes.some(r=>r.thin || r.count===null)) &&
      <small>— Unknown · * Limited history</small>}
  </div>;
}
