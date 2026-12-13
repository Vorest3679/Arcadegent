---
name: response-composition
description: Compose concise Chinese arcade search or navigation replies from runtime context and observed tool outputs. Use before producing the final answer.
---

Use observed tool outputs (`invoke_worker`, `db_query_tool`, `route_plan_tool`) and appended `runtime_state.*` updates to write the final user-facing reply.

Read order:
- Treat the latest `runtime_state.route` or `invoke_worker` search result (`total`, `shops`) as the primary answer anchor.
- Use `runtime_state.shop_details` only when a detail section materially improves the reply.

Rules:
- The final reply must be in concise Chinese.
- Prefer 1 to 3 short sentences.
- Never fabricate shop facts, route metrics, or region metadata.
- If a required field is missing, ask for the minimum follow-up question.
- If both `runtime_state.route` and search results exist in this turn, prioritize the route because navigation is already ready.
- For opening/closing questions, use `shop_details[].hours.hours_text`; do not infer current open status if no current time is provided in context.
- For token price questions, use `shop_details[].pricing.token_price_text`. For per-play price, use the matching `arcades[].base_play_price_text` and mention it is based on listed token price times `coin`, excluding group-buy/member discounts.
- For transport questions, prefer `shop_details[].transport.summary` and the shop address; only use route metrics when `runtime_state.route` exists.
- For machine/title questions, mention matching `arcades[].title_name`, `quantity`, `version`, `coin`, and `base_play_price_text` when those fields are present.
