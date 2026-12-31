import { Crest, Portrait } from "./draft-art";
import type { DraftTurn, Name } from "@/lib/draft";

export function DraftStrip({
  draft,
  highlights,
  opposing,
}: {
  draft: DraftTurn[];
  highlights?: number[];
  opposing?: number[];
}) {
  // When side is absent keep the two action owners distinct without assigning a map side.
  const first = new Set([1, 3, 5, 7, 10, 11, 14, 16, 18, 19]);
  const known = draft.every((t) => t.side != null);
  const items = draft.map((turn, i) => ({ ...turn, number: i + 1 }));
  return (
    <div className="sc-strip" aria-label="Draft by side">
      {(["blue", "red"] as const).map((side, i) => {
        const label = known
          ? side === "blue"
            ? "Blue side"
            : "Red side"
          : i === 0
            ? "First pick"
            : "Second pick";
        const turns = items.filter((t) => (known ? t.side === side : first.has(t.number) === (i === 0)));
        return (
          <div className="sc-half" key={side} data-side={known ? side : "unknown"}>
            <b>{label}</b>
            {(["ban", "pick"] as const).map((kind) => (
              <div key={kind} className="sc-turn-row" role="list" aria-label={label + " " + kind + "s"}>
                {turns
                  .filter((t) => t.kind === kind)
                  .map(({ champion, side, number }, slot) => {
                    const title = [
                      label,
                      kind + " " + (slot + 1),
                      champion ?? "Unknown champion",
                      "Turn " + number,
                    ].join(" · ");
                    const selected = highlights?.includes(number);
                    const trigger = opposing?.includes(number);
                    return (
                      <span
                        key={number}
                        role="listitem"
                        className="sc-turn"
                        title={title}
                        aria-label={title + (selected ? " · Highlighted" : trigger ? " · Opposing pick" : "")}
                        data-side={side ?? "unknown"}
                        data-kind={kind}
                        data-turn={number}
                        data-trigger={!!trigger}
                        data-response={!!selected}
                      >
                        <Portrait name={champion ?? "?"} />
                      </span>
                    );
                  })}
              </div>
            ))}
          </div>
        );
      })}
    </div>
  );
}
export function DraftResult({
  team,
  result,
}: {
  team: Name;
  result: { opponent: Name; won: boolean | null; side?: string | null };
}) {
  return (
    <div className="sc-versus" aria-live="polite">
      <span>
        <Crest name={team.name} teamId={team.id} />
        <span>
          {team.name}
          <small className="sc-map-side" data-side={result.side}>
            {result.side === "red" ? "Red side" : result.side === "blue" ? "Blue side" : "Unknown side"}
          </small>
          {result.won == null ? (
            <small>Result unknown</small>
          ) : (
            <strong className={result.won ? "sc-won" : "sc-lost"}>{result.won ? "Won" : "Lost"}</strong>
          )}
        </span>
      </span>
      <small>vs</small>
      <span>
        <Crest name={result.opponent.name} teamId={result.opponent.id} />
        {result.opponent.name}
      </span>
    </div>
  );
}
