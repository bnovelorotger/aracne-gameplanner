import { useState, type ReactNode } from "react";
import { Crest, Portrait } from "./draft-art";
import { tableOf, roles, count, type Selection, type Pool, type WindowData } from "@/lib/draft";
import {
  entries,
  banRate,
  byFrequency,
  pressure,
  contested,
  lowBanLimit,
  type BanSort,
  type Entry,
} from "@/lib/draft-compare";
import "./draft-comparison.css";

type Inspect = (s: Selection) => void;
type Props = { own?: WindowData; rival: WindowData; manual: Pool | null; inspect: Inspect };
const metrics = ["Pickrate", "Winrate", "Early priority"] as const;
type Metric = (typeof metrics)[number];
const pct = (v?: number | null) => (v == null ? "—" : Math.round(v * 1000) / 10 + "%");
const metricValue = (e: Entry, m: Metric) =>
  m === "Pickrate" ? e.rate : m === "Winrate" ? e.win : e.order?.early;
const roleText = (e: Entry) => e.roles.join(" / ");
function sample(e: Entry) {
  return e.proof
    ? count(e.proof.row.positive) + " · " + e.proof.table.comparable.games + " comparable games"
    : "Manual · " + roleText(e);
}
function More({ total, children }: { total: number; children: ReactNode[] }) {
  const [limit, set] = useState(5);
  if (!total) return <p className="cp-empty">No matches in this sample.</p>;
  return (
    <>
      {children.slice(0, limit)}
      {total > 5 && (
        <div className="cp-more">
          <small>
            {Math.min(limit, total)} / {total}
          </small>
          {limit < total && <button onClick={() => set(limit + 5)}>Show more ↓</button>}
          {limit > 5 && <button onClick={() => set(5)}>Collapse ↑</button>}
        </div>
      )}
    </>
  );
}
function Team({ scope, ours = false }: { scope?: WindowData; ours?: boolean }) {
  const name = scope?.team.name ?? "Manual pool";
  return (
    <div className={"cp-team " + (ours ? "ours" : "theirs")}>
      <Crest name={name} teamId={scope?.team.id} />
      <div>
        <small>{ours ? "Your team" : "Opponent"}</small>
        <strong>{name}</strong>
      </div>
    </div>
  );
}
function Wing({
  entry,
  metric,
  inspect,
  ours,
}: {
  entry: Entry;
  metric: Metric;
  inspect: Inspect;
  ours?: boolean;
}) {
  const value = metricValue(entry, metric);
  const secondary = metric === "Pickrate" ? entry.win : entry.rate;
  const { proof } = entry;
  const contents = (
    <>
      <span className="cp-secondary">{pct(secondary)}</span>
      <b>{pct(value)}</b>
      <span className="cp-track">{value != null && <i style={{ width: value * 100 + "%" }} />}</span>
    </>
  );
  return proof ? (
    <button
      className={"cp-wing " + (ours ? "ours" : "theirs")}
      title={sample(entry)}
      aria-label={
        proof.scope.team.name + " · " + entry.name + " · " + metric + " " + pct(value) + " · Open picks"
      }
      onClick={() => inspect(proof)}
    >
      {contents}
    </button>
  ) : (
    <small>Manual · {roleText(entry)}</small>
  );
}
function Contest({
  a,
  b,
  metric,
  inspect,
  brA,
  brB,
}: {
  a: Entry;
  b: Entry;
  metric: Metric;
  inspect: Inspect;
  brA: number | null;
  brB: number | null;
}) {
  const [pinned, pin] = useState(false);
  const [hover, setHover] = useState(false);
  const open = pinned || hover;
  const details = (e: Entry, br: number | null) => [
    e.proof?.row.positive.games,
    e.proof?.row.positive.series,
    pct(e.rate),
    pct(e.win),
    pct(br),
    e.order?.total,
    pct(e.order?.first),
    pct(e.order?.middle),
    pct(e.order?.late),
  ];
  const left = details(a, brA),
    right = details(b, brB);
  return (
    <div
      className="cp-contest"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          pin(false);
          setHover(false);
        }
      }}
    >
      <div className="cp-mirror">
        <Wing entry={a} metric={metric} inspect={inspect} ours />
        <button
          className="cp-champ"
          aria-expanded={open}
          aria-label={a.name + " · Draft timing"}
          onPointerEnter={(e) => {
            if (e.pointerType === "mouse") setHover(true);
          }}
          onPointerLeave={() => setHover(false)}
          onClick={() => {
            setHover(false);
            pin(!pinned);
          }}
        >
          <Portrait name={a.name} />
          <span>
            {a.name}
            <small>{Array.from(new Set([...a.roles, ...b.roles])).join(" / ")}</small>
          </span>
        </button>
        <Wing entry={b} metric={metric} inspect={inspect} />
      </div>
      {open && (
        <div
          className={"cp-breakdown" + (pinned ? " pinned" : "")}
          onMouseEnter={() => setHover(true)}
          onMouseLeave={() => setHover(false)}
        >
          <strong>Draft timing · {a.name}</strong>
          <div>
            <b className="ours">{a.proof?.scope.team.name ?? "Manual"}</b>
            <span>Sample</span>
            <b className="theirs">{b.proof?.scope.team.name}</b>
          </div>
          {[
            "Games",
            "Series",
            "Pickrate",
            "Winrate",
            "Bans received",
            "Verified orders",
            "Pick 1",
            "Picks 2–3",
            "Picks 4–5",
          ].map((label, i) => (
            <div key={label}>
              <b>{left[i] ?? "—"}</b>
              <span>{label}</span>
              <b>{right[i] ?? "—"}</b>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
type Index = Map<string, Entry>;
function BanCard({
  ours,
  picks,
  bans,
  inspect,
  filter,
  ownBan,
}: {
  ours?: boolean;
  picks: Index;
  bans: Index;
  inspect: Inspect;
  filter: (e: Entry) => boolean;
  ownBan: (id: string) => number | null;
}) {
  const [sort, setSort] = useState<BanSort>();
  const rows = pressure(picks, bans, sort).filter((x) => filter(x.pick));
  function header(key: BanSort["key"], label: string) {
    const active = sort?.key === key ? sort.direction : undefined;
    const next = !active ? "ascending" : active === "ascending" ? "descending" : undefined;
    const hint = next ? "Sort " + next : "Restore priority order";
    return (
      <button
        type="button"
        className="cp-sort"
        aria-label={label + (active ? ", " + active : "") + ". " + hint}
        aria-pressed={!!active}
        title={hint}
        onClick={() => setSort(next ? { key, direction: next } : undefined)}
      >
        {label}
        <span aria-hidden="true">{!active ? "↕" : active === "ascending" ? "↑" : "↓"}</span>
      </button>
    );
  }
  return (
    <article className={"di-card cp-ban " + (ours ? "ours" : "theirs")}>
      <h3>{ours ? "Our ban exposure" : "Opponent ban pressure"}</h3>
      <small>{ours ? "Our picks banned by the opponent" : "Their picks banned by other teams"}</small>
      <div className="cp-ban-row cp-label">
        <span>Champion</span>
        {header("pick", "P/R")}
        {header("win", "W/R")}
        {header("ban", ours ? "Rival B/R" : "Faced B/R")}
      </div>
      <More total={rows.length}>
        {rows.map(({ pick, ban }) => {
          const extra = ours ? "" : " · Our ban rate " + pct(ownBan(pick.id));
          const title = sample(ban) + extra;
          const champ = (
            <>
              <Portrait name={pick.name} />
              <span>
                {pick.name}
                <small>{roleText(pick)}</small>
              </span>
            </>
          );
          return (
            <div className="cp-ban-row" key={pick.id}>
              {pick.proof ? (
                <button className="cp-pick" title={sample(pick)} onClick={() => inspect(pick.proof!)}>
                  {champ}
                </button>
              ) : (
                <span title={sample(pick)}>{champ}</span>
              )}
              <span className="sc-pr">{pct(pick.rate)}</span>
              <span className="sc-wr">{pct(pick.win)}</span>
              <button
                className="cp-ban-rate"
                title={title}
                aria-label={pick.name + " · Bans " + pct(ban.rate) + " · " + title}
                onClick={() => inspect(ban.proof!)}
              >
                {pct(ban.rate)}
                <i style={{ width: (ban.rate ?? 0) * 100 + "%" }} />
              </button>
            </div>
          );
        })}
      </More>
    </article>
  );
}
function Lane({
  role,
  own,
  rival,
  manual,
  inspect,
  match,
}: { role: string; match: (name: string) => boolean } & Props) {
  const [players, choose] = useState(["", ""]);
  const [expanded, expand] = useState(false);
  const choices = [own, rival].map(
    (s) =>
      s?.tables.filter((t) => t.metric === "role_player" && t.group === role && t.rows[0]?.player_id) ?? [],
  );
  const pool = (s: WindowData | undefined, i: number) =>
    s
      ? entries(
          s,
          choices[i].find((t) => t.rows[0].player_id === players[i]) ?? tableOf(s, "role_pool", role),
        )
      : entries(undefined, undefined, { [role]: manual?.[role] ?? [] });
  const a = pool(own, 0),
    b = pool(rival, 1);
  const banTable = tableOf(rival, "ban_made"),
    bans = entries(rival, banTable);
  const risk = (e: Entry) => banRate(bans, banTable, e.id);
  const left = [...a.values()].sort(byFrequency),
    right = [...b.values()].sort(byFrequency);
  const groups = [
    contested(a, b).map((pair) => pair.a),
    left.filter((e) => !b.has(e.id)),
    right.filter((e) => !a.has(e.id)),
    left.filter((e) => (risk(e) ?? 1) <= lowBanLimit),
  ].map((list) => list.filter((e) => match(e.name)));
  const [detail, show] = useState("");
  const selected = a.get(detail) ?? b.get(detail);
  return (
    <section className="cp-lane">
      <h4>{role}</h4>
      {choices.map((list, i) =>
        list.length > 1 ? (
          <select
            className={i ? "theirs" : "ours"}
            key={i}
            aria-label={role + (i ? " opponent" : " own") + " player"}
            value={players[i]}
            onChange={(e) => {
              choose(players.map((v, j) => (i === j ? e.target.value : v)));
              show("");
            }}
          >
            <option value="">{i ? "Opponent" : "Our team"} · All</option>
            {list.map((t) => (
              <option key={t.rows[0].player_id} value={t.rows[0].player_id!}>
                {t.rows[0].players[0]} · {t.comparable.games}
              </option>
            ))}
          </select>
        ) : (
          <small key={i} className={i ? "theirs" : "ours"}>
            {list[0]?.rows[0].players[0] ?? (!i && !own ? "Manual pool" : i ? "Opponent" : "Our team")}
          </small>
        ),
      )}
      {groups.map((list, i) => (
        <div className="cp-group" key={i}>
          <small>{["Shared", "Only ours", "Only theirs", "Low ban exposure"][i]}</small>
          <div>
            {list.length ? (
              list.slice(0, expanded ? undefined : 3).map((e) => (
                <button
                  key={e.id}
                  aria-label={e.name + " · " + role}
                  aria-pressed={detail === e.id}
                  title={e.name + " · " + sample(e) + " · Rival bans " + pct(risk(e))}
                  onClick={() => show(detail === e.id ? "" : e.id)}
                >
                  <Portrait name={e.name} />
                </button>
              ))
            ) : (
              <span>—</span>
            )}
          </div>
        </div>
      ))}
      {groups.some((g) => g.length > 3) && (
        <button className="cp-expand" onClick={() => expand(!expanded)}>
          {expanded ? "Show less" : "View all"}
        </button>
      )}
      {selected && match(selected.name) && (
        <div className="cp-selected">
          <strong>{selected.name}</strong>
          <small>Rival bans {pct(risk(selected))}</small>
          {[a.get(detail), b.get(detail)].map((e, i) =>
            e?.proof ? (
              <button key={i} title={sample(e)} onClick={() => inspect(e.proof!)}>
                {e.proof.scope.team.name} · {pct(e.rate)} ↗
              </button>
            ) : e ? (
              <small key={i}>Manual · {role}</small>
            ) : null,
          )}
        </div>
      )}
    </section>
  );
}

export default function Comparison(props: Props) {
  const { own, rival, manual, inspect } = props;
  const [metric, setMetric] = useState<Metric>("Pickrate");
  const [lane, setLane] = useState("");
  const [query, search] = useState("");
  const [group, split] = useState("");
  const key = lane + ":" + group + ":" + query;
  const get = (s: WindowData | undefined, m: string) => s && tableOf(s, m, group || null);
  const index = (s: WindowData | undefined, m: string) => entries(s, get(s, m));
  const ours = entries(own, get(own, "pick"), manual ?? undefined),
    theirs = index(rival, "pick");
  const rivalBans = index(rival, "ban_made"),
    ownBans = index(own, "ban_made");
  const received = index(rival, "ban_faced"),
    oursFaced = index(own, "ban_faced");
  const match = (name: string) => name.toLowerCase().includes(query.trim().toLowerCase());
  const filter = (e: Entry) => match(e.name) && (!lane || e.roles.includes(lane));
  const pairs = contested(ours, theirs).filter(({ a, b }) => filter(a) || filter(b));
  const secondary = metric === "Pickrate" ? "W/R" : "P/R";
  const primary = metric === "Pickrate" ? "P/R" : metric === "Winrate" ? "W/R" : "1–3";
  return (
    <section className="cp" aria-label="Matchup comparison">
      <article className="di-card">
        <div className="cp-tools">
          <h3>Contested champions</h3>
          <div>
            <input
              type="search"
              aria-label="Find champion in comparison"
              value={query}
              onChange={(e) => search(e.target.value)}
              placeholder="Find champion"
            />
            <select aria-label="Compare lane" value={lane} onChange={(e) => setLane(e.target.value)}>
              <option value="">All lanes</option>
              {roles.map((r) => (
                <option key={r}>{r}</option>
              ))}
            </select>
            <select aria-label="Compare observations" value={group} onChange={(e) => split(e.target.value)}>
              <option value="">All observations</option>
              {["Blue", "Red", "First pick", "Second pick", "Unknown side"]
                .filter((g) => [own, rival].some((s) => s && tableOf(s, "pick", g)?.comparable.games))
                .map((g) => (
                  <option key={g}>{g}</option>
                ))}
            </select>
          </div>
        </div>
        <div className="cp-match">
          <Team scope={own} ours />
          <div className="cp-toggle">
            {metrics.map((m) => (
              <button key={m} aria-pressed={metric === m} onClick={() => setMetric(m)}>
                {m}
              </button>
            ))}
          </div>
          <Team scope={rival} />
        </div>
        <div className="cp-mirror cp-label">
          <div className="cp-wing">
            <span className="cp-secondary">{secondary}</span>
            <b>{primary}</b>
            <span />
          </div>
          <span>Champion</span>
          <div className="cp-wing theirs">
            <span className="cp-secondary">{secondary}</span>
            <b>{primary}</b>
            <span />
          </div>
        </div>
        <More total={pairs.length} key={key}>
          {pairs.map(({ a, b }) => (
            <Contest
              key={a.id}
              {...{ a, b, metric, inspect }}
              brA={banRate(oursFaced, get(own, "ban_faced"), a.id)}
              brB={banRate(received, get(rival, "ban_faced"), b.id)}
            />
          ))}
        </More>
        <div className="cp-note">
          <small>
            {metric === "Early priority"
              ? "Picks 1–3 / verified team pick orders"
              : own
                ? "Ranked by shared pick priority"
                : "Manual pool · Ranked by opponent pickrate"}
          </small>
          <small>Champion for timing · Each side for games ↗</small>
        </div>
      </article>
      <div className="cp-bans" key={key}>
        <BanCard
          ours
          picks={ours}
          bans={rivalBans}
          inspect={inspect}
          filter={filter}
          ownBan={(id) => banRate(ownBans, get(own, "ban_made"), id)}
        />
        <BanCard
          picks={theirs}
          bans={received}
          inspect={inspect}
          filter={filter}
          ownBan={(id) => banRate(ownBans, get(own, "ban_made"), id)}
        />
      </div>
      <article className="di-card">
        <div className="cp-tools">
          <h3>Champion pool by lane</h3>
          <small>All observations · Low exposure ≤ {lowBanLimit * 100}% rival bans</small>
        </div>
        <div className="cp-lanes" data-single={!!lane}>
          {roles
            .filter((r) => !lane || r === lane)
            .map((role) => (
              <Lane key={role} {...props} role={role} match={match} />
            ))}
        </div>
      </article>
    </section>
  );
}
