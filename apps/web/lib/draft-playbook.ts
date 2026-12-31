import type { Name, WindowData } from "./draft";
import type { Actor, Move, Turn } from "./draft-simulation";
import type { Pools } from "./draft-pools";

export type PlaybookBoard = {
  turn: Turn;
  turns: Turn[];
  played: Move[];
  pools: Pools;
  used: Set<string>;
  names: Map<string, Name>;
  own?: WindowData;
  rival: WindowData;
};

export function playbookContext(board: PlaybookBoard, actor: Actor) {
  const { turn, played, turns } = board;
  const ban = turn.phase === 1 && actor === "them";
  const against = (turn.phase === 2 && actor === "them") || (turn.phase === 4 && actor === "us");
  const pending = turns.slice(played.length).filter(t =>
    t.actor === actor && t.kind === (ban ? "Ban" : "Pick"));
  const anchors = turn.phase === 1 || (turn.phase === 4 && !against) ? [] :
    played.filter(m => m.kind === "Pick" && (against ? m.actor !== actor : m.actor === actor))
      .reverse().flatMap(m => board.names.get(m.id) ?? []);
  const late = turn.phase >= 3;
  const start = pending[0]?.slot;
  const end = turn.phase === 1 && !ban ? 1 : late ? 5 : 3;
  const title = ban ? "Opening bans" : turn.phase === 1 ? "First pick"
    : late ? "Late picks" : "First rotation";
  return { ban, against, anchors, start, end, title, next: pending[0] };
}

export type Pattern = Name & { games: number; slots: number[] };

// One verified draft per game. Count occurrences only in remaining team slots.
// The role control filters candidates by their recorded pool, not historical game seats.
export function playbookRows(board: PlaybookBoard, actor: Actor, anchor: Name | undefined, role: string) {
  const scope = actor === "us" ? board.own : board.rival;
  const { ban, against, start, end } = playbookContext(board, actor);
  const rows = new Map<string, Pattern>();
  const lookup = new Map([...board.names.values()].map(c => [c.name, c]));
  const pool = board.pools[actor];
  let games = 0;
  if (scope && start && start <= end) {
    scope.drafts?.forEach((draft, index) => {
      const side = scope.draft_results?.[index]?.side;
      if (!side) return;
      const actions = draft.flatMap((t,i) => t.side === side && t.kind === (ban ? "ban" : "pick")
        ? [{ champion:t.champion, i }] : []);
      const window = actions.slice(start - 1, end);
      if (window.length !== end - start + 1 || window.some(t => !t.champion)) return;
      const at = anchor ? draft.findIndex(t => t.kind === "pick" && t.champion === anchor.name &&
        t.side && (against ? t.side !== side : t.side === side)) : -1;
      if (anchor && (at < 0 || at >= window[0].i)) return;
      games++;
      window.forEach(({champion}, slot) => {
        const c = champion && lookup.get(champion);
        if (!c || board.used.has(c.id)) return;
        if (role && !pool.byRole.get(role)?.has(c.id) &&
          !(ban && board.pools.us.byRole.get(role)?.has(c.id))) return;
        const row = rows.get(c.id) ?? {...c, games:0, slots:[0,0,0,0,0]};
        row.games++;
        row.slots[start + slot - 1]++;
        rows.set(c.id,row);
      });
    });
  }
  return { games, rows: [...rows.values()].sort((a,b) => b.games-a.games || a.name.localeCompare(b.name)) };
}
