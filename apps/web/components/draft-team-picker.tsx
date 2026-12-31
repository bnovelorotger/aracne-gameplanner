import { searchTeams } from "@/lib/draft-history";
import { useId, useState } from "react";
import type { Team } from "@/lib/draft";
import { Crest } from "./draft-art";

function gameLabel(patches: Team["patches"]) {
  const count = patches.reduce((sum, p) => sum + p.games, 0);
  return count === 1 ? "1 game" : count + " games";
}

type Props = {
  side: "Blue" | "Red";
  active: boolean;
  neutral: boolean;
  other: boolean;
  onManual: () => void;
  team?: Team;
  manual: boolean;
  filters: React.ReactNode;
  teams: Team[];
  exclude?: string;
  onSelect: (id: string | null) => void;
  onPerspective: () => void;
};

function ManualPoolButton({ manual, onToggle }: { manual: boolean; onToggle: () => void }) {
  const hint = useId();
  const [visible, setVisible] = useState(false);
  return (
    <div
      className="pool-shortcut"
      onMouseEnter={() => setVisible(true)}
      onMouseLeave={() => setVisible(false)}
    >
      <button
        type="button"
        aria-pressed={manual}
        aria-describedby={hint}
        onFocus={() => setVisible(true)}
        onBlur={() => setVisible(false)}
        onKeyDown={(event) => {
          if (event.key === "Escape") setVisible(false);
        }}
        onClick={() => {
          setVisible(false);
          onToggle();
        }}
      >
        <span aria-hidden="true">{manual ? "✓" : "+"}</span> Manual pool
      </button>
      <div id={hint} role="tooltip" hidden={!visible}>
        Choose your own champions by role instead of using a team’s match history.
      </div>
    </div>
  );
}

export function TeamPicker({
  side,
  active,
  neutral,
  other,
  onManual,
  team,
  manual,
  filters,
  teams,
  exclude,
  onSelect,
  onPerspective,
}: Props) {
  const list = useId();
  const [query, type] = useState("");
  const [open, show] = useState(false);
  const [index, highlight] = useState(-1);
  const term = query.trim().toLowerCase();
  const label = side + " Team";
  const current = other ? "Other team" : (team?.name ?? "");
  const matches = searchTeams(
    teams.filter((t) => t.id !== exclude),
    term,
  );
  const options: { id: string | null; name: string; patches?: Team["patches"] }[] = [
    ...((neutral || active) && "other team".includes(term) ? [{ id: null, name: "Other team" }] : []),
    ...(!term && (team || other) ? [{ id: "", name: "Clear selection" }] : []),
    ...matches,
  ];
  function close() {
    show(false);
    type("");
    highlight(-1);
  }
  function choose(id: string | null) {
    close();
    if (id !== (other ? null : (team?.id ?? ""))) onSelect(id);
  }
  function move(next: number) {
    show(true);
    highlight(next);
    requestAnimationFrame(() =>
      document.getElementById(list + "-" + next)?.scrollIntoView({ block: "nearest" }),
    );
  }
  return (
    <section className="team-choice" data-side={side} data-active={active} aria-label={label + " selection"}>
      {(team || manual) && <span key={team?.id ?? "manual"} className="team-flash" aria-hidden="true" />}
      <div className="team-title">
        <Crest teamId={team?.id} name={team?.name ?? (manual ? "Manual" : side)} />
        <div>
          <strong>{label}</strong>
          <small>
            {neutral ? null : active ? "Your perspective" : team ? "Opponent" : "Opponent · Required"}
          </small>
        </div>
        <button
          type="button"
          className="perspective"
          aria-label={"My team: " + label}
          aria-pressed={active}
          onClick={() => {
            if (!active) onPerspective();
          }}
        >
          {active && <svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true"><path d="m3 8 3 3 7-7" fill="none" stroke="currentColor" strokeWidth="2" /></svg>} My team
        </button>
      </div>
      {filters}
      <div className="team-search">
        <input
          role="combobox"
          name={side.toLowerCase() + "-team"}
          aria-label={label}
          aria-controls={list}
          aria-expanded={open}
          aria-autocomplete="list"
          aria-required="true"
          aria-activedescendant={open && options[index] ? list + "-" + index : undefined}
          autoComplete="off"
          spellCheck={false}
          placeholder={open ? "Type a team name…" : "Search or select team"}
          value={open ? query : current}
          onFocus={() => show(true)}
          onClick={() => show(true)}
          onBlur={close}
          onChange={(e) => {
            type(e.target.value);
            document.getElementById(list)?.scrollTo(0, 0);
            highlight(-1);
            show(true);
          }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (!open && (e.key.length === 1 || e.key === "Backspace") && !e.ctrlKey && !e.metaKey) {
              e.currentTarget.select();
            }
            if (e.key === "Escape") {
              e.preventDefault();
              close();
            }
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              if (options.length)
                move(
                  e.key === "ArrowDown"
                    ? (index + 1) % options.length
                    : index <= 0
                      ? options.length - 1
                      : index - 1,
                );
            }
            if (e.key === "Enter") {
              e.preventDefault();
              if (!open) {
                show(true);
                return;
              }
              const exact = options.filter(
                (t) =>
                  t.name.toLowerCase() === term ||
                  ("acronym" in t && typeof t.acronym === "string" && t.acronym.toLowerCase() === term),
              );
              const item =
                options[index] ??
                (term && options.length === 1 ? options[0] : exact.length === 1 ? exact[0] : null);
              if (item) choose(item.id);
            }
          }}
        />
        <svg aria-hidden="true" className="team-chevron" width="16" height="16" viewBox="0 0 16 16">
          <path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
        </svg>
        <div id={list} role="listbox" aria-label={label + " suggestions"} hidden={!open}>
          {open &&
            options.map((item, i) => (
              <div
                key={item.id === null ? "other" : "team-" + item.id}
                id={list + "-" + i}
                role="option"
                aria-selected={index === i}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => {
                  choose(item.id);
                }}
              >
                {item.patches && <Crest name={item.name} teamId={item.id ?? undefined} />}
                <span>{item.name}</span>
                {item.patches && <small>{gameLabel(item.patches)}</small>}
              </div>
            ))}
          {open && !options.length && (
            <div role="status">No teams found. Try another name or change the filters.</div>
          )}
        </div>
      </div>
      {other && <ManualPoolButton manual={manual} onToggle={onManual} />}
    </section>
  );
}
