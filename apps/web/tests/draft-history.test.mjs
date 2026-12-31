import test from "node:test";
import assert from "node:assert/strict";
import {
  searchTeams,
  latestCompetition,
  allHistory,
  teamMenu,
  inScope,
  patchSelectionLabel,
} from "../lib/draft-history.ts";
test("unknown patches stay distinct from aggregated and empty selections", () => {
  assert.equal(patchSelectionLabel(null), "All patches");
  assert.equal(patchSelectionLabel([]), "Select a patch");
  assert.equal(patchSelectionLabel([null]), "Unknown patch");
  assert.equal(patchSelectionLabel(["26.22", null]), "26.22, Unknown patch");
});

const edition = (competition, season, calendar_year, games, latest) => ({
  competition,
  season,
  calendar_year,
  teams: [{ id: "1", name: "Team", patches: [{ patch: "p", games, latest }] }],
});
test("team menu merges only stable IDs across editions without conflating season with year", () => {
  const a = edition("Cup", "2024", 2025, 2, null);
  const b = edition("League", "2025", 2025, 4, "2025-02-01");
  b.teams.push({ id: "2", name: "Team", patches: [{ patch: null, games: 1, latest: null }] });
  const editions = [a, b];
  assert.equal(inScope(editions, { ...allHistory, season: "2024" })[0], a);
  assert.deepEqual(inScope(editions, { ...allHistory, competition: "League", season: "2024" }), []);
  const teams = teamMenu(inScope(editions, allHistory));
  assert.equal(teams.length, 2);
  assert.deepEqual(teams[0].patches, [{ patch: "p", games: 6, latest: "2025-02-01" }]);
  assert.equal(teams[1].patches[0].patch, null);
  assert.equal(a.teams[0].patches[0].games, 2);
});

test("search by recorded acronym and initials including digits", () => {
  for (const name of ["Cloud 9 KIA", "Cloud9 Kia"]) {
    assert.equal(searchTeams([{ name }], "C9").length, 1);
  }
  assert.equal(searchTeams([{ name: "Fnatic", acronym: "FNC" }], "fnc").length, 1);
});
test("latest edition uses dated observations for the given team", () => {
  const a = edition("Cup", "2025", 2025, 2, "2025-01-01");
  const b = edition("League", "2025", 2025, 1, null);
  assert.equal(latestCompetition([b, a], "1").competition, "Cup");
  assert.equal(latestCompetition([a, b], "2"), null);
});
