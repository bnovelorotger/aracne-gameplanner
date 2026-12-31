"use client";

import { useEffect, useState } from "react";
import { readDraft, type Report } from "@/lib/draft";
import { banBoard, cleanOptions } from "@/lib/ban-clean";
import { locks, roleProjection } from "@/lib/draft-intelligence";
import { strategicCosts } from "@/lib/draft-awareness";
import { canFill, review, type ReviewState } from "@/lib/draft-recommendations";

export function useBanReview(state: ReviewState | null, report: Report, openingOrder = 1, later = false): (ReturnType<typeof review> & {banMode?:string}) | null {
  const analysis = state && review(state);
  const real = state && state.kind === "Ban" && report.origin === "real";
  const levels = new Map<string, number>();
  if (real && analysis) {
    const pool = state.pools[state.actor], scope = analysis.scopes[state.actor];
    const locked = locks(state.played, state.actor);
    const rows = roleProjection(pool,locked,state.used,state.names,scope).rows;
    const eligible = new Set(rows.filter(r=>r.status==="Open" || r.status==="Flex").map(r=>r.role));
    const costs = strategicCosts(pool,scope,state.names,state.used,new Set(locked),eligible,canFill,report.cost_limits);
    for (const c of costs ?? []) levels.set(c.id,c.level);
  }
  const board = real && analysis && report.ban_b12 && !later
    ? banBoard(state,analysis.options,levels,report.ban_meta,openingOrder) : null;
  const payload = board?.options.length ? board.payload : null;
  const [response,setResponse] = useState<{payload:string; stamp:string; order:unknown}>();
  const stamp = report.stamp;
  useEffect(()=>{
    if (!payload) return;
    const controller = new AbortController();
    readDraft<{origin:string;model:string;order:unknown}>("ban-clean",payload,controller.signal)
      .then(result=>{
        if (!controller.signal.aborted) setResponse({payload,stamp,order:result.model==="B12"?result.order:null});
      })
      .catch(()=>{if (!controller.signal.aborted) setResponse({payload,stamp,order:null});});
    return ()=>controller.abort();
  },[payload,stamp]);
  if (!analysis || !real) return analysis;
  const current = response?.payload===payload && response.stamp===stamp;
  const ranked = board && current ? cleanOptions(board,response.order) : null;
  // Never bring a Critical champion back while waiting or when the model is unavailable.
  const options = ranked ?? analysis.options.filter(o=>levels.get(o.id)!==3);
  const priorities = analysis.trends.length ? analysis.trends : ranked ?? options.filter(o=>o.group==="repeat");
  return { ...analysis, options, priorities,
    banMode: ranked ? "B12" : payload && !current ? "B6 · Loading B12" : "B6" };
}
