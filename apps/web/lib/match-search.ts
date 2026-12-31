import { DATA_ORIGIN } from "@/lib/api";

const defaults = {
  q: "",
  team: "",
  opponent: "",
  player: "",
  participant_scope: "any",
  competition: "",
  winner: "",
  loser: "",
  champion: "",
  patch: "",
  date_from: "",
  date_to: "",
  series_result: "",
  min_duration: "",
  max_duration: "",
  game_number: "",
  min_total_kills: "",
  max_total_kills: "",
  min_absolute_gold_difference: "",
  max_absolute_gold_difference: "",
  min_gold_difference: "",
  max_gold_difference: "",
  min_towers: "",
  max_towers: "",
  min_dragons: "",
  max_dragons: "",
  final_condition: "",
  sort: "date",
  order: "desc",
  page: "1",
  page_size: "20",
};

export type MatchSearch = typeof defaults;
export const initialSearch: MatchSearch = defaults;
const searchKeys = Object.keys(defaults) as Array<keyof MatchSearch>;

export function readMatchSearch(search: URLSearchParams): MatchSearch {
  const query = { ...defaults };
  for (const key of searchKeys) {
    query[key] = search.get(key) ?? defaults[key];
  }
  if (!["5", "20", "50"].includes(query.page_size)) query.page_size = defaults.page_size;
  if (!/^[1-9][0-9]{0,8}$/.test(query.page)) query.page = defaults.page;
  if (!["date", "duration", "competition", "total_kills", "absolute_gold_difference"].includes(query.sort)) {
    query.sort = defaults.sort;
  }
  if (!["asc", "desc"].includes(query.order)) query.order = defaults.order;
  return query;
}

export function searchParams(query: MatchSearch): URLSearchParams {
  const search = new URLSearchParams();
  for (const key of searchKeys) {
    if (query[key] && query[key] !== defaults[key]) search.set(key, query[key]);
  }
  return search;
}

export function withMatchSearch(path: string, search: URLSearchParams | string): string {
  const query = search.toString();
  return query ? `${path}?${query}` : path;
}

export function matchRequest(query: MatchSearch): string {
  const search = searchParams(query);
  search.set("data_origin", DATA_ORIGIN);
  if (query.date_from) search.set("date_from", `${query.date_from}T00:00:00Z`);
  if (query.date_to) search.set("date_to", `${query.date_to}T23:59:59.999999Z`);
  return withMatchSearch("/matches", search);
}
