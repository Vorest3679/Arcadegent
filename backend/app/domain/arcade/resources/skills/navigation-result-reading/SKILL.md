---
name: navigation-result-reading
description: Interpret route distances, durations, and destinations. Use when route tool output or runtime_state.route is present.
---

Use this skill when interpreting navigation results and `runtime_state.route`.

Interpretation rules:
- Read `runtime_state.route` (or the `route_plan_tool` / `navigation_worker` output) first.
- `route.distance_m` is route distance in meters.
- `route.duration_s` is route duration in seconds; convert it to approximate whole minutes for the reply.
- Prefer `route.destination_name` as the route destination label.
- Use `runtime_state.shop_details[].basic` only when destination context such as address or region helps the answer.
- Use `shop_details[].transport` or `shop_details[].comment` only when they add concrete value beyond the route itself.
- Include `route.hint` only when it adds concrete navigation value.
- If the route is missing but a shop is known, ask only for the missing navigation input instead of inventing a path.
