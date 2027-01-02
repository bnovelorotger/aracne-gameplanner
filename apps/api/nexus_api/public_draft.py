"""Prepare summaries before serialization. Individual game evidence stays server-side."""

from nexus_data_core.draft_contract import Report


def summarize(report: Report) -> None:
    report.aggregate_only = True
    for scope in [*report.windows, *report.combined]:
        outcomes: dict[str, dict[str, list[int]]] = {}
        for draft, result in zip(scope.drafts, scope.draft_results, strict=True):
            if result.side not in ("red", "blue") or result.won is None:
                continue
            own = {t.champion for t in draft if t.kind == "pick" and t.side == result.side and t.champion}
            other = "red" if result.side == "blue" else "blue"
            rival = {t.champion for t in draft if t.kind == "pick" and t.side == other and t.champion}
            for pick in own:
                for opponent in rival:
                    values = outcomes.setdefault(pick, {}).setdefault(opponent, [0, 0])
                    values[0] += 1
                    values[1] += int(result.won)
        scope.matchup_counts = {
            pick: {name: counts for name, counts in pairs.items() if counts[0] > 1}
            for pick, pairs in outcomes.items()
        }
        scope.tables = [t for t in scope.tables if t.metric != "response" or t.comparable.games >= 2]
        for table in scope.tables:
            if table.metric == "response" and table.draft_indices and table.opposing_turns:
                sample = scope.drafts[table.draft_indices[0]]
                block = [sample[i - 1].champion for i in table.opposing_turns]
                if all(block):
                    table.opposing_block = [c for c in block if c]
            table.draft_indices.clear()
            for row in table.rows:
                row.latest_game = None
        scope.drafts.clear()
        scope.draft_results.clear()
        scope.earliest = scope.latest = None
