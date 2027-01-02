"""Only disposable synthetic observations and demo fixtures."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from nexus_data_core.draft_contract import Context, EvidenceRequest, Support
from nexus_data_core.draft_preparation import StaleEvidence, evidence, prepare
from nexus_data_core.draft_source import TURN_ORDER, Action, Observation, Seat
from pydantic import ValidationError

PREFIX = "/demo/draft/v1"
CTX = Context(rival_id="A", competition="Cup", season="2025", calendar_year=2026, patches=["x"])


def fixture(game: str, series: str, *, red: bool = True) -> Observation:
    actions = tuple(
        Action(t, kind, i, str(i), f"Choice {i}", str(i)) for i, (kind, t) in enumerate(TURN_ORDER, 1)
    )
    seats = tuple(
        Seat(str(i), f"Player {i}", str(i), r, None, "fixture", "complete_distinct_roles")
        for i, r in zip((7, 10, 11, 18, 19), ("TOP", "JUNGLE", "MID", "BOTTOM", "SUPPORT"), strict=True)
    )
    return Observation(
        game,
        series,
        1,
        datetime(2026, 1, 1, tzinfo=UTC),
        "x",
        "Bo3",
        "A",
        "Team A",
        "B",
        "Team B",
        "red" if red else "blue",
        actions,
        seats,
    )


def test_separate_series_ties_partial_unknown_and_stale_evidence() -> None:
    g = fixture("g1", "s1")
    second = fixture("g2", "s1")
    third = fixture("g3", "s2", red=False)

    def replace(x: Observation, order: int) -> Observation:
        return x._replace(
            actions=tuple(
                a._replace(champion="alternate" + str(order)) if a.order == order else a for a in x.actions
            )
        )

    partial = g._replace(game="g4", series="s3", actions=g.actions[:-2])
    history = [g, replace(second, 10), replace(third, 7), partial]
    report, index = prepare(CTX, history, "synthetic")
    w = report.windows[0]
    picks = next(t for t in w.tables if t.metric == "pick" and not t.group)
    assert w.candidate == Support(games=4, series=3)
    assert picks.comparable == Support(games=3, series=2) and picks.partial_coverage
    tied = [x for x in picks.rows if x.positive.games == 2]
    assert [(x.champion_id, x.positive.series) for x in tied] == [("10", 2), ("7", 1)]
    assert tied[1].partial == Support(games=1, series=1)
    assert tied[1].slots == [2, 0, 0, 0, 0]
    assert next(t for t in w.tables if t.metric == "first_global_pick").comparable.games == 3
    assert next(t for t in w.tables if t.metric == "pick" and t.group == "Red").comparable.games == 2
    query = EvidenceRequest(context=CTX, stamp=report.stamp, selector=tied[1].selector, page_size=1)
    first = evidence(query, report, index)
    assert first.total == Support(games=2, series=1)
    assert first.items[0].game_id == "g1" and first.items[0].played_role is None
    assert first.items[0].assigned_role == "TOP" and first.items[0].side == "red"
    assert evidence(query.model_copy(update={"page": 2}), report, index).items[0].game_id == "g2"
    assert evidence(query.model_copy(update={"page": 3}), report, index).items == []
    assert evidence(query.model_copy(update={"subset": "partial"}), report, index).items[0].game_id == "g4"
    assert (
        evidence(query.model_copy(update={"subset": "comparable"}), report, index).total == picks.comparable
    )
    newer, changed = prepare(CTX, [g._replace(revisions=("rollback",)), *history[1:]], "synthetic")
    with pytest.raises(StaleEvidence):
        evidence(query, newer, changed)


def test_conflicting_or_missing_roles_do_not_erase_picks() -> None:
    game = fixture("g1", "s1")
    conflict = game.seats[0]._replace(consistency="conflict")
    unknown = game.seats[1]._replace(assigned=None)
    game = game._replace(seats=(conflict, unknown, *game.seats[2:]))
    report, index = prepare(CTX, [game], "synthetic")
    tables = report.windows[0].tables
    assert not next(t for t in tables if t.metric == "composition").rows
    assert not any(t.metric == "role_pool" and t.group in ("TOP", "JUNGLE") for t in tables)
    picks = next(t for t in tables if t.metric == "pick" and not t.group)
    assert len(picks.rows) == 5
    row = next(r for r in picks.rows if r.champion_id == "7")
    assert row.roles == []
    item = evidence(
        EvidenceRequest(context=CTX, stamp=report.stamp, selector=row.selector), report, index
    ).items[0]
    assert item.assigned_role == "TOP" and item.lineup_consistency == "conflict"
    assert item.played_role is None
    altered = game._replace(actions=tuple(a._replace(order=10) if a.order == 7 else a for a in game.actions))
    bad, _ = prepare(CTX, [altered], "synthetic")
    assert bad.windows[0].exclusions["unmatched_layout"] == 1
    assert bad.windows[0].tables[0].comparable.games == 0
    assert all(r.partial.games == 1 for r in bad.windows[0].tables[0].rows)


def test_response_blocks_use_ids_and_require_unique_actions() -> None:
    g = fixture("g1", "s1")
    other = g._replace(
        game="g2", actions=tuple(a._replace(champion="same-label") if a.order == 8 else a for a in g.actions)
    )
    duplicate = g._replace(
        game="g3", actions=tuple(a._replace(key="1") if a.order == 8 else a for a in g.actions)
    )
    report, index = prepare(CTX, [g, other, duplicate], "synthetic")
    w = report.windows[0]
    assert w.exclusions["unmatched_layout"] == 1
    blocks = [
        t for t in w.tables if t.metric == "response" and not t.before and t.group and "Choice 8" in t.group
    ]
    assert len(blocks) == 2
    assert {tuple(index[t.rows[0].selector].entry.positive) for t in blocks} == {("g1",), ("g2",)}


def test_multiple_exact_patches_and_independent_meetings() -> None:
    a = fixture("g1", "s1")
    b = a._replace(team="B", opponent="A", name="Team B", side="blue", seats=())
    c = a._replace(game="g2", series="s2", opponent="C", patch=None, start=None)
    ctx = CTX.model_copy(update={"own_id": "B", "history_side": "red", "patches": ["x", None]})
    report, _ = prepare(ctx, [a, b, c], "synthetic")
    assert [w.candidate.games for w in report.windows] == [1, 0, 1, 0]
    assert report.windows[2].earliest is None
    for w in report.windows[:2]:
        meeting = next(t for t in w.tables if t.metric == "head_to_head")
        assert meeting.rows[0].positive == Support(games=1, series=1)
    assert not any(t.metric == "head_to_head" for t in report.windows[2].tables)
    assert not any(t.metric == "composition" and t.rows for t in report.windows[1].tables)
    assert next(t for t in report.windows[0].tables if t.metric == "composition").rows
    assert next(t for t in report.windows[0].tables if t.metric == "ban_faced").rows[0].players == []


def test_demo_api_with_combined_filters_and_drilldown(client: TestClient) -> None:
    assert client.post("/enrichment/draft/v1/options", json={}).status_code == 404
    opts = client.post(PREFIX + "/options", json={}).json()
    assert opts["origin"] == "synthetic"
    e = next(x for x in opts["editions"] if len(x["teams"]) == 4)
    assert e["category"] == "Invitational"
    a = next(x for x in e["teams"] if x["name"] == "Northstar Five")
    b = next(x for x in e["teams"] if x["name"] == "Void Runners")
    ctx = dict(
        category=e["category"],
        competition=e["competition"],
        season=e["season"],
        calendar_year=e["calendar_year"],
        rival_id=a["id"],
        own_id=b["id"],
        patches=["26.22"],
        format_label="BO3",
        date_from="2026-11-20",
        date_to="2026-11-20",
        history_side="blue",
    )
    response = client.post(PREFIX + "/preparation", json=ctx)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    output = response.json()
    assert output["origin"] == "synthetic"
    assert [w["candidate"]["games"] for w in output["windows"]] == [2, 1]
    row = output["windows"][0]["tables"][0]["rows"][0]
    req = dict(context=ctx, stamp=output["stamp"], selector=row["selector"], page_size=1)
    proof = client.post(PREFIX + "/evidence", json=req).json()
    assert proof["total"] == row["positive"]
    item = proof["items"][0]
    assert client.get("/matches/" + item["game_id"]).status_code == 200
    assert client.get("/series/" + item["series_id"]).status_code == 200
    assert client.post(PREFIX + "/evidence", json=req | {"stamp": "a" * 64}).status_code == 409
    for invalid in [{"page_size": 101}, {"page": 0}, {"selector": "0" * 32}, {"subset": "anything"}]:
        assert client.post(PREFIX + "/evidence", json=req | invalid).status_code == 422
    for invalid in [
        {"patches": ["x"]},
        {"own_id": a["id"]},
        {"history_side": "white"},
        {"category": "Regional League"},
        {"category": ""},
        {"competition": "bad"},
        {"calendar_year": 1900},
        {"date_to": "2026-11-01"},
        {"rival_lineup": ["a", "b", "c", "d", "e"]},
        {"patches": ["26.22"] * 2},
        {"unexpected": "field"},
    ]:
        assert client.post(PREFIX + "/preparation", json=ctx | invalid).status_code == 422
    with pytest.raises(ValidationError):
        Context.model_validate(ctx | {"own_lineup": ["x"] * 5})
    empty = client.post(
        PREFIX + "/preparation", json=ctx | {"date_from": "2026-01-01", "date_to": "2026-01-02"}
    )
    assert empty.json()["windows"][0]["candidate"] == {"games": 0, "series": 0}


def test_all_patches_preserves_unknown_and_counts_series_only_once() -> None:
    g = fixture("x", "s1")
    games = [g._replace(game=str(i), patch=str(i) if i else None) for i in range(7)]
    ctx = CTX.model_copy(update={"patches": None})
    report, index = prepare(ctx, games, "synthetic")
    w = report.windows[0]
    assert w.all_patches and w.candidate == Support(games=7, series=1)
    assert w.exclusions["unknown_patch"] == 1
    query = EvidenceRequest(
        context=ctx, stamp=report.stamp, selector=w.tables[0].rows[0].selector, page_size=2
    )
    assert evidence(query, report, index).items[0].patch is None
    assert evidence(query.model_copy(update={"page": 2}), report, index).items[0].patch == "2"
    unknown, _ = prepare(ctx.model_copy(update={"patches": [None]}), games, "synthetic")
    assert not unknown.windows[0].all_patches and unknown.windows[0].candidate.games == 1
    assert report.stamp != unknown.stamp


def test_all_editions_api_reconciles_team_menu_and_evidence(client: TestClient) -> None:
    editions = client.post(PREFIX + "/options", json={}).json()["editions"]
    team = editions[0]["teams"][0]
    body = dict(rival_id=team["id"], season=None, competition=None, calendar_year=None, patches=None)
    response = client.post(PREFIX + "/preparation", json=body)
    assert response.status_code == 200
    report = response.json()
    expected = sum(
        p["games"] for e in editions for t in e["teams"] if t["id"] == team["id"] for p in t["patches"]
    )
    w = report["windows"][0]
    assert w["candidate"]["games"] == expected and w["all_patches"]
    selector = w["tables"][0]["rows"][0]["selector"]
    req = dict(context=body, stamp=report["stamp"], selector=selector)
    evidence_row = client.post(PREFIX + "/evidence", json=req).json()["items"][0]
    assert evidence_row["competition"] and evidence_row["season"] and evidence_row["patch"]
    for bad in [{"season": "missing"}, {"patches": []}, {"calendar_year": "2025"}, {"competition": ""}]:
        assert client.post(PREFIX + "/preparation", json=body | bad).status_code == 422


def test_combined_scouting_rates_roles_and_outcomes() -> None:
    a = fixture("one", "first")._replace(won=True)
    b = fixture("two", "second")._replace(patch="y", won=None, seats=())
    ctx = CTX.model_copy(update={"patches": ["x", "y"], "reference_patch": "x"})
    report, index = prepare(ctx, [a, b, a], "synthetic")
    w = report.combined[0]
    assert w.candidate.games == 2 and w.reference_patch == "x"
    assert w.record.wins == 1 and w.record.outcomes == 1
    for metric in ("duo", "trio"):
        t = next(t for t in w.tables if t.metric == metric)
        assert len(t.rows) == 10
        row = t.rows[0]
        assert row.splits["Unresolved"].wins is None
        assert sum(r.games for r in row.splits.values()) == 2
        req = EvidenceRequest(context=ctx, stamp=report.stamp, selector=row.selector, page_size=1, page=2)
        assert evidence(req, report, index).total.games == 2
    assert len(next(t for t in w.tables if t.metric == "against").rows) == 5
    with pytest.raises(ValidationError):
        Context.model_validate({**ctx.model_dump(), "reference_patch": "z"})


def test_wilson_and_stable_axes() -> None:
    from nexus_data_core.draft_preparation import record
    from nexus_data_core.draft_profiles import axes, score_cohort

    g = fixture("one", "first")
    games = [
        g._replace(series=str(i), won=i < 21, percentiles=(("Combat", 90 if i < 21 else 20),))
        for i in range(32)
    ]
    assert record(games[:30]).lower > record(games[:2]).lower
    assert axes(games)[0].highlighted
    assert axes(games[:9])[0].overall is None
    rows = [
        (
            str(i),
            str(i),
            i,
            str(i % 4) if (i // 4) % 2 else "away",
            str(i % 4),
            i // 4 % 2,
            None,
            None,
            None,
            None,
        )
        for i in range(96)
    ]
    assert score_cohort(rows, {"1"})["1", "1"][0][0] == "Economy"
    assert not score_cohort(rows[:8], {"1"})


def test_replay_preserves_frequency_when_recent_weighting_loses() -> None:
    from datetime import timedelta

    from nexus_data_core.draft_preparation import Bucket, replay

    bucket = Bucket("pick")
    for day in range(20):
        g = fixture(str(day), str(day))._replace(
            start=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=day * 20), patch="y" if day >= 8 else "x"
        )
        for key in ("first", "second", "old" if day < 8 or day >= 15 else "recent"):
            bucket.add(g, key, key)
    check = replay(bucket)
    assert check and not check.use_recent and check.baseline_hits > check.recent_hits


def test_scout_member_bans_and_opposing_positions() -> None:
    base = fixture("one", "series")
    rival = base.seats[0]._replace(champion="8")
    a = base._replace(opposing_seats=(rival,))
    swaps = {"2": "7", "7": "2", "4": "10", "10": "4"}
    b = base._replace(
        game="two",
        actions=tuple(x._replace(champion=swaps.get(x.champion or "", x.champion)) for x in base.actions),
    )
    incomplete = b._replace(game="three", actions=tuple(x for x in b.actions if x.order != 6))
    report, _ = prepare(CTX, [a, b, b, incomplete], "synthetic")
    tables = {t.metric: t for t in report.windows[0].tables if t.group is None}
    assert tables["ban_faced"].comparable.games == 2
    assert next(r for r in tables["against"].rows if r.champion_id == "8").roles == ["TOP"]
    for key in ("duo", "trio"):
        row = next(r for r in tables[key].rows if {"7", "10"} <= set(r.members))
        assert row.member_ban_games == 1
    empty, _ = prepare(CTX, [incomplete], "synthetic")
    assert all(
        r.member_ban_games is None for t in empty.windows[0].tables if t.metric == "duo" for r in t.rows
    )


def test_scout_slots_by_member_and_last_appearance() -> None:
    a = fixture("early", "a")._replace(won=True)
    b = fixture("late", "b")._replace(start=datetime(2026, 2, 1, tzinfo=UTC), won=False)
    c = fixture("unknown", "c")._replace(start=None, actions=a.actions[:-1])
    report, _ = prepare(CTX, [b, a, c, b], "synthetic")
    tables = {t.metric: t for t in report.windows[0].tables if not t.group}
    assert tables["lineup"].rows[0].latest_game == b.start
    assert next(r for r in tables["against"].rows if r.champion_id == "8").slots == [2, 0, 0, 0, 0]
    for metric in ("duo", "trio", "composition"):
        assert tables[metric].rows
        for row in tables[metric].rows:
            assert row.latest_game == b.start
            assert row.member_slots and len(row.member_slots) == len(row.members)
            for champion, slots in zip(row.members, row.member_slots, strict=True):
                assert sum(slots) == 2
                assert slots[[7, 10, 11, 18, 19].index(int(champion))] == 2
    red = next(t for t in report.windows[0].tables if t.metric == "ban_made" and t.group == "Red")
    assert red.rows[0].record and red.rows[0].record.outcomes == 2
    unknown, _ = prepare(CTX, [c], "synthetic")
    assert all(
        r.latest_game is None and r.member_slots is None for t in unknown.windows[0].tables for r in t.rows
    )


def test_role_player_scope_keeps_flex_and_substitution_separate() -> None:
    a = fixture("one", "s1")
    top, jungle, *rest = a.seats
    b = a._replace(
        game="two", seats=(top._replace(assigned="JUNGLE"), jungle._replace(assigned="TOP"), *rest)
    )
    c = a._replace(game="three", seats=(top._replace(player="sub", handle="Reserve"), jungle, *rest))
    d = a._replace(game="four", seats=(top._replace(consistency="conflict"), jungle, *rest))
    report, index = prepare(CTX, [a, b, c, d, c], "synthetic")
    tables = [t for t in report.windows[0].tables if t.metric == "role_player" and t.group == "TOP"]
    assert len(tables) == 3
    assert {t.rows[0].player_id for t in tables} == {top.player, jungle.player, "sub"}
    for t in tables:
        assert t.comparable.games == 1
        req = EvidenceRequest(context=CTX, stamp=report.stamp, selector=t.rows[0].selector)
        result = evidence(req, report, index)
        assert result.total.games == 1
        assert result.items[0].assigned_role == "TOP"


def test_response_drafts_and_lineup_choices_respect_the_window() -> None:
    a = fixture("early", "s1")
    b = fixture("late", "s2")._replace(
        start=datetime(2026, 2, 1, tzinfo=UTC),
        side="blue",
        seats=(a.seats[0]._replace(player="reserve"), *a.seats[1:]),
    )
    broken = a._replace(game="partial", actions=a.actions[:-1])
    c = a._replace(game="unknown", side=None, start=None)
    w = prepare(CTX, [a, b, b, c, broken], "synthetic")[0].windows[0]
    assert len(w.drafts) == 3 and all(len(strip) == 20 for strip in w.drafts)
    assert w.drafts[0][0].kind == "ban" and w.drafts[0][0].side == "blue"
    assert w.drafts[1][6].kind == "pick" and w.drafts[1][6].side == "red"
    assert w.drafts[1][7].side == "blue" and w.drafts[2][7].side is None
    block = next(t for t in w.tables if t.metric == "response" and t.response_turns == [10, 11])
    assert block.draft_indices == [0, 1, 2]
    ctx = CTX.model_copy(update={"rival_lineup": sorted(s.player for s in b.seats)})
    selected = prepare(ctx, [a, b, c, broken], "synthetic")[0].windows[0]
    assert len(selected.lineup_choices) == 2 and len(selected.drafts) == 1
    assert selected.candidate.games == 1
    assert all(t.draft_indices == [0] for t in selected.tables if t.metric == "response")


def test_verified_ban_timing_role_partners_and_results() -> None:
    g = fixture("one", "s")._replace(won=True)
    extra = fixture("two", "s")._replace(start=None, actions=g.actions[:-1])
    report, _ = prepare(CTX, [g, extra], "synthetic")
    w = report.windows[0]
    assert len(w.draft_results) == 1 and w.draft_results[0].won is True
    assert w.draft_results[0].opponent.id == "B"
    for metric, team in (("ban_made", "A"), ("ban_faced", "B")):
        table = next(t for t in w.tables if t.metric == metric and not t.group)
        bans = [a.champion for a in g.actions if a.kind == "ban" and a.team == team]
        for row in table.rows:
            assert row.slots and sum(row.slots) == 1 and row.slots[bans.index(row.champion_id)] == 1
    for metric in ("role_pool", "role_player"):
        top = next(t for t in w.tables if t.metric == metric and t.group == "TOP").rows[0]
        assert top.record and top.record.wins == 1 and top.record.outcomes == 1
        assert top.partners and [len(p.names) for p in top.partners] == [1, 2]
        assert all("Choice 7" not in p.names and p.games == 2 for p in top.partners)


def test_complete_evidence_filters_before_paging_and_counts_each_member() -> None:
    g = fixture("one", "s")._replace(won=False)
    other = fixture("two", "t")._replace(won=None)
    partial = g._replace(game="bad", series="u", actions=g.actions[:-1])
    report, index = prepare(CTX, [g, partial, other], "synthetic")
    tables = {t.metric: t for t in report.windows[0].tables if not t.group}
    for metric in ("pick", "against", "duo", "trio", "composition", "ban_made", "ban_faced"):
        row = tables[metric].rows[0]
        req = EvidenceRequest(
            context=CTX, stamp=report.stamp, selector=row.selector, subset="complete", page_size=1
        )
        result = evidence(req, report, index)
        assert result.total == Support(games=2, series=2)
        assert len(result.turn_counts) == (len(row.members) or 1)
        assert all(sum(c.counts) == 2 for c in result.turn_counts)
        item = result.items[0]
        assert item.won is False and item.opponent_id == "B" and len(item.draft) == 20
        assert set(item.highlights) == {int(x) for x in (row.members or [row.champion_id]) if x}
        assert all(
            item.draft[i - 1].kind == ("ban" if metric.startswith("ban") else "pick") for i in item.highlights
        )
        page = evidence(req.model_copy(update={"page": 2}), report, index)
        assert page.items[0].won is None and page.turn_counts == result.turn_counts
        assert not evidence(req.model_copy(update={"page": 3}), report, index).items


def test_adjacent_blocks_keep_map_side_separate_from_first_pick() -> None:
    g = fixture("one", "s", red=True)
    report, _ = prepare(CTX, [g], "synthetic")
    w = report.windows[0]
    assert w.draft_results[0].side == "red"
    pairs = [(t.before, t.response_turns, t.opposing_turns) for t in w.tables if t.metric == "response"]
    assert sorted(pairs) == sorted(
        [
            (True, [7], [8, 9]),
            (False, [10, 11], [8, 9]),
            (True, [10, 11], [12]),
            (False, [18, 19], [17]),
            (True, [18, 19], [20]),
        ]
    )


def test_independent_editions(client: TestClient) -> None:
    editions = client.post(PREFIX + "/options", json={}).json()["editions"]
    own = next(e for e in editions if e["tier"] == "Tier 1" and len(e["teams"]) == 4)
    rival = next(
        e
        for e in editions
        if e["tier"] == "Tier 2" and any(t["name"] == "Northstar Five" for t in e["teams"])
    )
    a = next(t for t in own["teams"] if t["name"] == "Void Runners")
    b = next(t for t in rival["teams"] if t["name"] == "Northstar Five")

    def scope(e):
        return {k: e[k] for k in ("tier", "competition", "edition", "season", "calendar_year")}

    body = dict(
        rival_id=b["id"],
        own_id=a["id"],
        own_scope=scope(own),
        rival_scope=scope(rival),
        patches=None,
        competition=None,
        season=None,
        calendar_year=None,
    )
    res = client.post(PREFIX + "/preparation", json=body)
    assert res.status_code == 200, res.text[:300]
    assert [w["candidate"]["games"] for w in res.json()["windows"]] == [
        sum(p["games"] for p in t["patches"]) for t in (b, a)
    ]
    assert (
        client.post(PREFIX + "/preparation", json=dict(body, own_scope={"tier": "Tier 4"})).status_code == 422
    )


def test_multi_lineups_and_unlimited_patch_history() -> None:
    a = fixture("early", "s1")
    b = a._replace(
        game="late",
        patch="p6",
        start=datetime(2026, 3, 1, tzinfo=UTC),
        seats=(a.seats[0]._replace(player="reserve"), *a.seats[1:]),
    )
    c = b._replace(
        game="other",
        start=datetime(2026, 4, 1, tzinfo=UTC),
        patch="p5",
        seats=(a.seats[0]._replace(player="third"), *a.seats[1:]),
    )
    groups = [[s.player for s in g.seats] for g in (a, b)]
    body = CTX.model_dump() | dict(patches=["x", "p2", "p3", "p4", "p5", "p6"], rival_lineup=groups)
    report, _ = prepare(Context.model_validate(body), [a, b, b, c], "synthetic")
    assert report.context.reference_patch == "p6"
    assert report.combined[0].candidate == Support(games=2, series=1)
    for invalid in [[groups[0], groups[0][::-1]], [groups[1][:4]], [["a"] * 5]]:
        with pytest.raises(ValidationError):
            Context.model_validate(body | dict(rival_lineup=invalid))


def test_scoped_lineup_menu(client: TestClient) -> None:
    edition = client.post(PREFIX + "/options", json={}).json()["editions"][0]
    team = edition["teams"][0]
    body = dict(
        rival_id=team["id"],
        season=edition["season"],
        competition=None,
        calendar_year=None,
        patches=None,
        rival_scope={"competitions": [edition["competition"]]},
    )
    response = client.post(PREFIX + "/lineups", json=body)
    assert response.status_code == 200 and response.json()["origin"] == "synthetic"
    assert response.json()["own"] == []
    report = client.post(PREFIX + "/preparation", json=body).json()
    assert response.json()["rival"] == report["windows"][0]["lineup_choices"]
    for codes in [[], ["missing"], [edition["competition"]] * 2]:
        invalid = body | dict(rival_scope={"competitions": codes})
        assert client.post(PREFIX + "/lineups", json=invalid).status_code == 422


def test_public_summary_has_no_individual_drafts() -> None:
    from nexus_api.public_draft import summarize

    report, _ = prepare(CTX, [fixture("g1", "s1"), fixture("g2", "s2")], "synthetic")
    assert report.windows[0].drafts
    summarize(report)
    assert report.aggregate_only
    for scope in [*report.windows, *report.combined]:
        assert scope.matchup_counts is not None
        assert not scope.drafts and not scope.draft_results
        assert all(not table.draft_indices for table in scope.tables)
        assert all(row.latest_game is None for table in scope.tables for row in table.rows)
