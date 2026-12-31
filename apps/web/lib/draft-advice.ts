import { tableOf, type Name } from "./draft";
import { locks, roleProjection } from "./draft-intelligence";
import { type Option, type ReviewState } from "./draft-recommendations";
import { type Draft, nextTurn, turnCount } from "./draft-simulation";
import type { Reserve } from "./fearless-reserve";

// One coaching prompt per turn. Keep historical assignments distinct from locked lanes.
export function phaseAdvice(draft: Draft, state: ReviewState | null, options: Option[],
  reserve: Reserve | null, names: Map<string, Name>) {
  const turn = nextTurn(draft);
  const name = (id: string) => names.get(id)?.name;
  if (!turn || !state) {
    if (draft.cursor !== turnCount || !reserve || reserve.max < 2) return;
    // Bans reset between games. Only previous picks consume future capacity.
    const lane = reserve.teams.find(t => t.actor === "us")?.lanes
      .filter(r => r.known && r.initial.length > r.future.length && r.future.length)
      .sort((a,b) => a.future.length - b.future.length)[0];
    return lane
      ? { title: "Next game", text: `Revisit ${lane.role}: ${lane.future.slice(0, 2).map(name).join(" or ")} after bans reset.` }
      : { title: "Next game", text: "Plan replacements for both teams' picks if the series continues. Bans reset." };
  }
  const { pools, used, played, own, rival } = state;
  const ours = locks(played, "us");
  const theirs = locks(played, "them");
  const repeated = options.filter(o => !used.has(o.id) && o.primary && o.primary.row.positive.series >= 2);
  if (turn.phase === 1) {
    if (turn.actor === "them") {
      const risk = tableOf(rival, "ban_made")?.rows.find(r => r.champion_id &&
        pools.us.ids.has(r.champion_id) && !used.has(r.champion_id) && r.positive.series >= 2);
      if (risk) return { title: "Protect your pool", text: `Prepare a backup for ${risk.label}. Banned by them in ${risk.positive.series} series.` };
    } else {
      const target = pools.us.ids.size && repeated.find(o => !pools.us.ids.has(o.id));
      if (target) return { title: "Ban target", text: `Review ${target.name}. They picked it in ${target.primary!.row.positive.series} series. Outside your recorded pool.` };
    }
    return { title: "Opening bans", text: "Compare their priority picks with your planned opener before banning." };
  }
  if (turn.phase === 2) {
    const scope = turn.actor === "us" ? own : rival;
    const locked = turn.actor === "us" ? ours : theirs;
    const pair = scope && tableOf(scope, "duo")?.rows.find(r => r.positive.series >= 2 &&
      r.members?.length === 2 && r.members.some(id => locked.includes(id)) &&
      r.members.some(id => names.has(id) && !used.has(id)));
    if (pair) return { title: turn.actor === "us" ? "Pair with your pick" : "Prepare a reply",
      text: `${pair.label} played together in ${pair.positive.series} series.` };
    const shared = repeated.find(o => o.repeatedBoth);
    if (shared) return { title: "Contested pick", text: `Plan who gets ${shared.name}. Both teams picked it across multiple series.` };
    return { title: "Opening picks", text: "Check their first rotation before committing both roles." };
  }
  const us = roleProjection(pools.us, ours, used, names, own);
  const them = roleProjection(pools.them, theirs, used, names, rival);
  const open = (team: typeof us) => team.rows.filter(r => r.status === "Open" && r.available.length)
    .sort((a, b) => a.available.length - b.available.length);
  if (turn.phase === 3) {
    const attack = turn.actor === "us";
    const lane = open(attack ? them : us)[0];
    if (lane) {
      const target = lane.available.find(id => !attack || !pools.us.ids.has(id));
      return { title: `${attack ? "Rival" : "Our"} ${lane.role}`,
        text: `${lane.available.length}/${lane.total} recorded options open. ` +
          (attack ? target ? `Check a ban on ${name(target)}.` : "Check the cost to your own pool."
            : `Prepare a fallback if they ban ${name(target!)}.`) };
    }
    return { title: "Second bans", text: "Check unresolved flex roles before targeting a lane." };
  }
  const flex = them.flex[0];
  if (flex) return { title: "Rival flex", text: `${name(flex.id)} can still fit ${flex.possible.join(" or ")}. Keep both matchups in mind.` };
  const lane = open(us)[0];
  if (lane) return { title: `Cover ${lane.role}`, text: `Compare remaining options against their picks: ${lane.available.slice(0, 2).map(name).join(" / ")}.` };
  const remaining = open(them)[0];
  if (remaining) return { title: "Final response", text: `Check ${remaining.role} into your lineup. They still have ${remaining.available.length} recorded options.` };
  return { title: "Final picks", text: "Confirm lane assignments and check your engage and damage mix." };
}

// Use the confirmed prefix only. Counts describe the loaded pools, not playable limits.
export function selectionAdvice(state: ReviewState, chosen: Name) {
  const { pools, actor, kind, played, used, own, rival, names } = state;
  if (used.has(chosen.id)) return "Unavailable for this turn.";
  if (kind === "Ban") {
    const impact = (team: "us" | "them") => {
      const lane = [...pools[team].byRole].filter(([, ids]) => ids.has(chosen.id))
        .map(([role, ids]) => ({ role, count: [...ids].filter(id => !used.has(id) && names.has(id)).length }))
        .sort((a, b) => a.count - b.count)[0];
      if (!lane) return null;
      return `${team === "us" ? "Our" : "Rival"} ${lane.role} ${lane.count}→${lane.count - 1}`;
    };
    const changes = [impact("us"), impact("them")].filter(Boolean);
    return changes.length ? `Open picks · ${changes.join(" · ")}` : "Removed for both sides this game. No role data.";
  }

  const team = actor === "us" ? own : rival;
  const allies = locks(played, actor);
  const duo = team && tableOf(team, "duo")?.rows.filter(row =>
    row.members?.includes(chosen.id) && row.members.some(id => allies.includes(id)) &&
    row.positive.games > 0).sort((a,b) => b.positive.games - a.positive.games)[0];
  const partner = duo?.members?.find(id => allies.includes(id));
  const note = partner && duo && names.has(partner)
    ? `With ${names.get(partner)!.name} in ${duo.positive.games} games`
    : pools[actor === "us" ? "them" : "us"].ids.has(chosen.id)
      ? (actor === "us" ? "Denies a rival pick" : "Denies one of our picks")
      : allies.length ? "No recorded pairing" : "Opening pick";
  return note;
}
