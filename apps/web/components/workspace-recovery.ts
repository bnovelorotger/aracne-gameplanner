"use client";

import { createContext, useContext } from "react";
import type { Context, Options, Pool } from "@/lib/draft";
import type { Draft } from "@/lib/draft-simulation";

type Setup = {
  ctx: Context;
  applied: Context | null;
  mode: "team" | "other" | "manual";
  pool: Pool;
  plan: "Blue" | "Red" | null;
  position: string;
  format: string;
  recent: boolean;
  started: boolean;
};

type Board = {
  draft: Draft;
};

// Owned by one mounted Preparation. Never store reports, options, or credentials.
export class WorkspaceRecovery {
  setup?: Setup;
  board?: Board;
  stamp?: string;

  rememberSetup(setup: Setup) {
    this.setup = setup;
  }

  rememberBoard(board: Board) {
    this.board = board;
  }

  rememberStamp(stamp: string) {
    this.stamp = stamp;
  }

  discardBoard() {
    this.board = undefined;
    this.stamp = undefined;
  }

  clear() {
    this.setup = undefined;
    this.discardBoard();
  }

  compatible(options: Options) {
    if (!this.setup) return true;
    const { ctx, pool } = this.setup;
    const teams = new Set(options.editions.flatMap((e) => e.teams.map((t) => t.id)));
    if ([ctx.rival_id, ctx.own_id].some((id) => id && !teams.has(id))) return false;
    const ids = new Set(options.champions.map((c) => c.id));
    if (Object.values(pool).flat().some((c) => !ids.has(c.id))) return false;
    if (!this.board) return true;
    const {draft} = this.board;
    return [draft, ...(draft.series?.games ?? [])].every(game =>
      game.moves.every(move => ids.has(move.id)) && game.excluded.every(id => ids.has(id)),
    );
  }
}

export const RecoveryContext = createContext<WorkspaceRecovery | null>(null);
export const useRecovery = () => useContext(RecoveryContext);
