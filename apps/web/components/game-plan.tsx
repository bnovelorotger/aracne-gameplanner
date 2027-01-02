import { useEffect, useMemo, useId, useState } from "react";
import { count, roles, tableOf, type Name, type Pool, type Selection, type WindowData } from "@/lib/draft";
import { matchupPools } from "@/lib/draft-pools";
import { review, type Option } from "@/lib/draft-recommendations";
import type { Plan, Actor, Move } from "@/lib/draft-simulation";

type Brief = { action: string; reason: string; proof: Selection; ownProof?: Selection };

type Props = {
  rival: WindowData;
  own?: WindowData;
  picks: Option[];
  plan: Plan;
  manual: boolean;
  inspect: (selection: Selection) => void;
};

function evidence(scope: WindowData, metric: string, group: string | null = null): Selection[] {
  const table = tableOf(scope, metric, group);
  if (!table?.comparable.games) return [];
  return table.rows
    .filter((row) => row.positive.games > 0)
    .map((row) => ({ scope, table, row }))
    .sort((a, b) => b.row.positive.series - a.row.positive.series || b.row.positive.games - a.row.positive.games);
}

function frequency({ row, table }: Selection): string {
  const games = table.comparable.games;
  return `${row.positive.games}/${games} comparable ${games === 1 ? "game" : "games"} (${row.positive.series} series)`;
}

type Insight = {
  alternative?: string;
  opening?: string[];
  category: "Opening response" | "Flex threats" | "Plan B";
  action: string;
  reason: string;
  links: { selection: Selection; own?: boolean; label?: string }[];
};

const repeated = (s: Selection) => s.row.positive.series >= 2;

function flexThreat(rival: WindowData): Insight | undefined {
  const assignments = new Map<string, Selection[]>();
  for (const role of roles) {
    for (const s of evidence(rival, "role_pool", role).filter(repeated)) {
      const id = s.row.champion_id;
      if (id) assignments.set(id, [...(assignments.get(id) ?? []), s]);
    }
  }
  // Rank by the second role so a large single-role sample cannot dominate.
  const flex = [...assignments.values()].filter((group) => group.length >= 2)
    .map((group) => group.sort((a, b) => b.row.positive.series - a.row.positive.series))
    .sort((a, b) => b[1].row.positive.series - a[1].row.positive.series)[0];
  if (!flex) return;
  const pair = flex.slice(0, 2);
  return {
    category: "Flex threats",
    action: `Keep two answers open for ${pair[0].row.label}`,
    reason: `Recorded assignments: ${pair.map((s) => s.table.group + " (" + count(s.row.positive) + ")").join(" and ")}. Wait for another pick before committing a lane counter.`,
    links: pair.map((selection) => ({ selection, label: selection.table.group + " games" })),
  };
}

function backup(picks: Option[], bans: Selection[], manual: boolean): Insight | undefined {
  const targets = new Set(bans.map((s) => s.row.champion_id));
  for (const ban of bans) {
    const target = picks.find((pick) => pick.id === ban.row.champion_id);
    if (!target) continue;
    for (const role of target.roles) {
      const alternatives = picks.filter((p) => p.id !== target.id && p.roles.includes(role));
      const scope = target.primary?.scope;
      const history = scope ? evidence(scope, "role_pool", role).filter(repeated) : [];
      const viable = history.filter((s) => alternatives.some((p) => p.id === s.row.champion_id));
      const proof = viable.find((s) => !targets.has(s.row.champion_id)) ?? viable[0];
      const alternative = proof?.row.label ?? (manual ? alternatives[0]?.name : undefined);
      if (!alternative) continue;
      return {
        category: "Plan B",
        alternative: proof?.row.champion_id ?? alternatives[0]?.id,
        action: `If they ban ${target.name}, test ${alternative} at ${role}`,
        reason: `They banned ${target.name} in ${frequency(ban)}. ` + (proof
          ? `${alternative} was assigned to ${role} in your drafts (${count(proof.row.positive)}).`
          : `${alternative} is in your declared ${role} pool.`),
        links: [{ selection: ban }, ...(proof ? [{ selection: proof, own: true }] : [])],
      };
    }
  }
}

function openingReply(own: WindowData | undefined, opener: string, position: Plan["position"]) {
  if (!own) return;
  const replies: { proof: Selection; block: string; opening: string[] }[] = [];
  for (const table of own.tables) {
    if (table.metric !== "response" || table.before !== false || !table.comparable.games) continue;
    const turns = table.opposing_turns ?? [];
    // The first team picks on turn 7. The second team's opening block is turns 8 and 9.
    const first = turns.length === 1 && turns[0] === 7;
    const second = turns.length === 2 && turns[0] === 8 && turns[1] === 9;
    if (!(first && position !== "First") && !(second && position !== "Second")) continue;
    const draft = own.drafts?.[table.draft_indices?.[0] ?? -1];
    const block = table.opposing_block ?? turns.map((turn) => draft?.[turn - 1]?.champion);
    if (block[0] !== opener || block.some((name) => !name)) continue;
    for (const row of table.rows) {
      if (row.positive.series >= 2) replies.push({ proof: { scope: own, table, row }, opening: block.map(String), block: block.join(" + ") });
    }
  }
  return replies.sort((a, b) => b.proof.row.positive.series - a.proof.row.positive.series ||
    b.proof.row.positive.games - a.proof.row.positive.games)[0];
}

function priorities({ rival, own, picks, plan, manual }: Omit<Props, "inspect" | "plan"> & { plan: Pick<Plan, "position"> }) {
  const items: Brief[] = [];
  const shared = picks.find((pick) => pick.repeatedBoth && pick.primary);
  const contested = shared && evidence(rival, "pick").find((s) => s.row.champion_id === shared.id);
  if (shared?.primary && contested && repeated(contested)) {
    const action = plan.position === "First"
      ? `Test ${shared.name} as your first pick`
      : plan.position === "Second"
        ? `Plan a two-pick reply if they take ${shared.name}`
        : `Decide who gets ${shared.name} in each pick order`;
    items.push({
      action,
      reason: `You picked ${shared.name} in ${frequency(shared.primary)}. They picked it in ${frequency(contested)}.`,
      proof: contested,
      ownProof: shared.primary,
    });
  }

  const pool = new Map(picks.map((pick) => [pick.id, pick]));
  const bans = evidence(rival, "ban_made").filter(repeated);
  const denial = bans.find(({ row }) => row.champion_id && pool.has(row.champion_id) && row.champion_id !== shared?.id);
  if (denial) {
    const pick = pool.get(denial.row.champion_id!)!;
    const role = pick.roles.length === 1 ? pick.roles[0].toLowerCase().replace("bottom", "bot") + " " : "";
    items.push({
      action: `Prepare a ${role}backup for ${pick.name}`,
      reason: `They banned ${pick.name} in ${frequency(denial)}. ${manual
        ? "It is in your declared pool."
        : "It is in your recorded pool."}`,
      proof: denial,
      ownProof: pick.primary,
    });
  }

  const pairs = evidence(rival, "duo");
  const openers = evidence(rival, "first_team_pick");
  const pair = pairs.find(repeated);
  const opener = openers.find((s) => repeated(s) && s.row.champion_id !== shared?.id);
  if (pair) {
    items.push({
      action: `Rehearse splitting ${pair.row.label}`,
      reason: `They paired them in ${frequency(pair)}. Check the pick order for a chance to take one away.`,
      proof: pair,
    });
  }
  if (opener) {
    items.push({
      action: `Prepare a reply to ${opener.row.label}`,
      reason: `It was their first team pick in ${frequency(opener)}. Compare their next picks before choosing a response.`,
      proof: opener,
    });
  }
  if (!items.length) {
    const example = openers[0] ?? pairs[0] ?? evidence(rival, "pick")[0];
    if (example) {
      items.push({
        action: `Review ${example.row.label} before committing a ban`,
        reason: `${example.table.metric === "first_team_pick" ? "Their first team pick" : "Observed"} in ${frequency(example)}. Check the draft order before treating it as a pattern.`,
        proof: example,
      });
    }
  }
  const main = items.slice(0, 3);
  const insights: Insight[] = [];
  const global = plan.position === "Second"
    ? evidence(rival, "first_global_pick").find(repeated) : undefined;
  const start = global ?? openers.find((s) => repeated(s) && !main.some((item) => item.proof === s));
  if (start) {
    const reply = openingReply(own, start.row.label, plan.position);
    const context = `They took ${start.row.label} ${global ? "first overall" : "with their first pick"} in ${frequency(start)}.`;
    insights.push(reply ? {
      category: "Opening response",
      opening: reply.opening,
      action: `Test ${reply.proof.row.label} into ${reply.block}`,
      reason: `${context} Your next picks included ${reply.proof.row.label} after ${reply.block} in ${frequency(reply.proof)}.`,
      links: [{ selection: start }, { selection: reply.proof, own: true }],
    } : {
      category: "Opening response",
      action: global ? `Prepare a two-pick reply to ${start.row.label}` : `Rehearse their ${start.row.label} opener`,
      reason: context + " " +
        (global ? "Test a direct answer alongside a priority pick." : "Compare the next picks and decide what to secure before their next turn."),
      links: [{ selection: start }],
    });
  }
  const flex = flexThreat(rival);
  const fallback = backup(picks, denial ? [denial, ...bans.filter((s) => s !== denial)] : bans, manual);
  if (flex) insights.push(flex);
  if (fallback) insights.push(fallback);
  return { items: main, insights };
}

export function smallSample({ row, table }: Selection) {
  return table.small_sample || row.positive.series < 3 || row.positive.games < 10;
}

function EvidenceLink({ selection, own, inspect, label = own ? "Our games" : "Rival games" }: {
  label?: string;
  selection: Selection;
  own?: boolean;
  inspect: Props["inspect"];
}) {
  const sparse = smallSample(selection);
  const partial = selection.table.partial_coverage;
  const note = [sparse && "Small sample", partial && "Partial coverage"].filter(Boolean).join(" · ");
  return (
    <button
      type="button"
      data-sparse={sparse}
      data-partial={partial}
      title={note || undefined}
      aria-label={[`View ${label.toLowerCase()} for ${selection.row.label}`, note].filter(Boolean).join(". ")}
      onClick={() => inspect(selection)}
    >
      {label}
    </button>
  );
}

function SampleGuide() {
  const [visible, show] = useState(false);
  const help = useId();
  useEffect(() => {
    if (!visible) return;
    const dismiss = (event: KeyboardEvent) => {
      if (event.key === "Escape") show(false);
    };
    document.addEventListener("keydown", dismiss);
    return () => document.removeEventListener("keydown", dismiss);
  }, [visible]);
  return (
    <span
      className="sc-info"
      role="group"
      aria-label="Sample guide"
      aria-describedby={help}
      tabIndex={0}
      onPointerEnter={(event) => { if (event.pointerType === "mouse") show(true); }}
      onPointerLeave={(event) => { if (event.pointerType === "mouse") show(false); }}
      onPointerDown={(event) => {
        if (event.pointerType !== "mouse") {
          event.currentTarget.focus({ preventScroll: true });
          show(true);
        }
      }}
      onFocus={() => show(true)}
      onBlur={() => show(false)}
    >
      <span aria-hidden="true">i</span>
      <span className="sc-guide" id={help} role="tooltip" hidden={!visible}>
        The total covers all selected rival games.
        <br />• Small sample — fewer than 10 games or 3 series for this row or link.
        <br /><u>Partial coverage</u> — some games could not be compared for this metric.
      </span>
    </span>
  );
}

export default function GamePlan(props: Props) {
  const { items, insights } = priorities(props);
  const { rival, inspect } = props;
  return (
    <section className="sc-box sc-plan" aria-labelledby="game-plan">
      <div className="sc-plan-heading">
        <h2 id="game-plan">Game Plan</h2>
        <span className="sc-scope">
          {rival.team.name} · {count(rival.candidate)} in scope
          <SampleGuide />
        </span>
      </div>
      {items.length ? (
        <ol>
          {items.map(({ action, reason, proof, ownProof }, i) => (
            <li key={action}>
              <span aria-hidden="true">0{i + 1}</span>
              <div>
                <strong>{action}</strong>
                <p>{reason}</p>
                <div className="sc-proof">
                  <EvidenceLink selection={proof} inspect={inspect} />
                  {ownProof && <EvidenceLink selection={ownProof} own inspect={inspect} />}
                </div>
              </div>
            </li>
          ))}
        </ol>
      ) : (
        <p>No comparable drafts for this plan. Broaden the filters in Matchup.</p>
      )}
      {insights.length > 0 && (
        <details className="sc-insights">
          <summary>More insights <span>{insights.length}</span></summary>
          <div className="sc-insight-grid">
            {insights.map(({ category, action, reason, links }) => (
              <article key={category}>
                <h3>{category}</h3>
                <strong>{action}</strong>
                <p>{reason}</p>
                <div className="sc-proof">
                  {links.map((link, index) => <EvidenceLink key={index} {...link} inspect={inspect} />)}
                </div>
              </article>
            ))}
          </div>
        </details>
      )}
    </section>
  );
}

export function DraftInsights({ rival, own, catalog, manual, inspect, knownEdition, first, played, used }:
  Pick<Props, "rival" | "own" | "inspect"> & {
    catalog: Name[];
    manual: Pool | null;
    knownEdition: boolean;
    first: Actor;
    played: Move[];
    used: ReadonlySet<string>;
  }) {
  // Start with the same pre-draft evidence as Report, then match the visible turn prefix.
  const { insights, names } = useMemo(() => {
    const names = new Map(catalog.map((c) => [c.id, c]));
    const picks = review({
      actor: "us", kind: "Pick", pools: matchupPools(rival, own, manual), names,
      used: new Set<string>(), played: [], rival, own, knownEdition,
    }).options;
    const plan = { position: first === "us" ? "First" : "Second" };
    return { names, insights: priorities({ rival, own, picks, manual: !!manual, plan }).insights };
  }, [rival, own, catalog, manual, knownEdition, first]);
  const relevant = insights.flatMap((item) => {
    const target = item.links[0].selection.row.champion_id;
    if (!target) return [];
    const move = played.find((m) => m.id === target && m.actor === "them");
    if (item.category === "Plan B") {
      if ((used.has(target) && move?.kind !== "Ban") || !item.alternative || used.has(item.alternative)) return [];
      if (!move && played.length >= 16) return [];
    } else {
      if (used.has(target) && move?.kind !== "Pick") return [];
      if (item.category === "Opening response") {
        const opening = played.slice(first === "them" ? 6 : 7, first === "them" ? 7 : 9);
        if (played.length >= (first === "them" ? 9 : 11) || (opening.length && opening[0].id !== target)) return [];
        const reply = item.links[1]?.selection.row.champion_id;
        if (reply && used.has(reply)) return [];
        if (item.opening?.some((name, i) => opening[i] && names.get(opening[i].id)?.name !== name)) return [];
        if (item.opening?.some((name, i) => !opening[i] && used.has(catalog.find((c) => c.name === name)?.id ?? ""))) return [];
      }
    }
    return [{ ...item, active: !!move }];
  }).sort((a, b) => Number(b.active) - Number(a.active));
  if (!relevant.length) return null;
  return (
    <section className="draft-notes" aria-label="Game Plan">
      <h3>Game Plan</h3>
      {relevant.map(({ category, action, reason, links, active }) => (
        <details key={category} data-active={active}>
          <summary>{category}{active && " \u00b7 In play"}<span>{action}</span></summary>
          <p>{reason}</p>
          <div className="sc-proof">
            {links.map((link, index) => <EvidenceLink key={index} {...link} inspect={inspect} />)}
          </div>
        </details>
      ))}
    </section>
  );
}
