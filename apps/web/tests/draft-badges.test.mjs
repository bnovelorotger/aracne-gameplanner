import test from "node:test";
import assert from "node:assert/strict";
import { bindBadges } from "../lib/draft-badges.ts";

const team = { id: "test-1", name: "North Star" };
const badge = { name: "North-Star", image: "data:image/png;base64,AAAA", light: true };
test("badge identity is scoped to real IDs and deduplicated across editions", () => {
  assert.equal(bindBadges("synthetic", [team], [badge]).size, 0);
  assert.equal(bindBadges("real", [team, team], [badge]).get(team.id), badge);
});
test("no remote sources, fuzzy matches, identity changes or collisions", () => {
  for (const [teams, badges] of [
    [[team], [{ ...badge, image: "https://example.org/a.png" }]],
    [[team], [{ ...badge, name: "North Star Academy" }]],
    [[team, { ...team, id: "test-2" }], [badge]],
    [[team, { ...team, name: "New team" }], [badge]],
    [[team], [badge, { ...badge, name: "NorthStar" }]],
  ])
    assert.equal(bindBadges("real", teams, badges).size, 0);
});

test("shared initials do not link teams or sponsor changes", () => {
  const other = { id: "test-2", name: "Northern Sky" };
  const renamed = { id: "test-3", name: "North Star Sponsor" };
  const mapped = bindBadges("real", [team, other, renamed], [badge]);
  assert.deepEqual([...mapped.keys()], [team.id]);
});

test("duplicate names require unique IDs in an independently documented competition year", () => {
  const a = { ...team, year: 2025, competition: "League" };
  const b = { ...team, id: "test-2", year: 2024, competition: "League" };
  const proven = {
    ...badge,
    appearances: [{ competition: "League", year: 2025, source: "https://lolesports.com/example" }],
  };
  assert.deepEqual([...bindBadges("real", [a, b], [proven]).keys()], [a.id]);
  assert.equal(bindBadges("real", [a, { ...b, year: 2025 }], [proven]).size, 0);
  assert.equal(bindBadges("real", [{ ...a, competition: "Other" }, b], [proven]).size, 0);
  assert.equal(bindBadges("synthetic", [a, b], [proven]).size, 0);
});
