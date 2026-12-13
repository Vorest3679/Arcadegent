---
name: search-result-reading
description: Interpret arcade search results and ranking. Use when search results or runtime_state.shop_details are returned.
---

Use this skill when interpreting search tool / `search_worker` outputs and `runtime_state.shop_details`.

Interpretation rules:
- `result.total` means matched shop count, not machine count.
- `result.shops` is the ranked preview of committed results; do not claim it is the full result set unless counts match.
- Prefer mentioning 1 to 3 shops by `name` plus `city_name` or `county_name`.
- Use `result.query` (`sort_by`, `sort_order`, `sort_title_name`) to explain why the ranking is ordered that way.
- When `sort_by=distance`, `distance_m` is straight-line distance from the provided origin in meters; mention it as an estimate rather than a route distance.
- Read `runtime_state.shop_details` only when `hours`, `pricing`, `transport`, `arcades`, or `comment` details are needed for the answer.
- Treat `transport`, `arcades`, and `comment` as supporting detail, not the main search summary.
- If `total=0`, clearly say no matching shop was found and suggest another keyword or region.
