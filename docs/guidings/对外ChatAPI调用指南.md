# 对外 Chat API 调用指南（Public Chat API v1）

本文面向通过 HTTP / SSE 调用 Arcadegent Chat 能力的外部服务开发者。对外接口独立于浏览器 Cookie 会话，使用 `/api/v1/chat` 前缀，并保持字段「只增不改」的兼容约定。

---

## 1. 认证与安全模型（BYOK 中转）

Arcadegent 对外 Chat API 采用 **调用方自带 DeepSeek API Key（BYOK）中转** 模式：

- **认证头**：所有请求必须携带 `Authorization: Bearer <deepseek-api-key>`。不接受 Cookie 或 URL query 传参。
- **固定上游与模型**：上游固定为 `https://api.deepseek.com`，模型固定为 `deepseek-flash`。请求体不允许传 `model`、`base_url`、`provider`、`client_id`（触发 `422 invalid_request`），也不会回落到站点自身的 `LLM_API_KEY`。
- **预检（Preflight）**：`POST /api/v1/chat` 在限流通过后会调用 `GET https://api.deepseek.com/models`（禁用重定向）验证 Key 有效性，并在内存中按派生身份做短 TTL 结论缓存（默认 45 秒，**绝不缓存明文 Key**）。读/控接口不触发预检。
- **用完即弃**：明文 Key 仅在本次 run 生命周期内驻留内存凭证壳中，run 进入终态或异常后立即吊销并释放引用；不写日志、不进事件流、不进错误响应、不落盘持久化。
- **会话隔离**：服务端使用 `HMAC-SHA256(PUBLIC_API_PRINCIPAL_PEPPER, key)` 派生不可逆身份 `k_<32-hex>` 作为会话归属。同一 Key 续聊可访问自己的会话；换 Key 视为新身份，访问他人会话一律返回 `404 session_not_found`。

---

## 2. 端点一览

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/v1/openapi.json` | 公开裁剪版 OpenAPI Schema（包含公开只读接口与 Public Chat API v1，不暴露浏览器私有与内部端点） |
| `GET /llms.txt` / `GET /agents.txt` | 面向 LLM 与自动化 Agent 的公开能力索引、认证方式、限流与访问规则（自动反映当前站点 `PUBLIC_API_ENABLED` 状态） |
| `POST /api/v1/chat` | 提交一次对话。`stream=false`（默认）等待终态返回 JSON（超时返回 `202`）；`stream=true` 返回 `text/event-stream` 公开事件流 |
| `GET /api/v1/chat/sessions/{session_id}` | 获取本人会话的公开快照与当前/最近 run 状态（支持可选 `?run_id=`） |
| `GET /api/v1/chat/sessions/{session_id}/runs/{run_id}/events` | 按 `last_event_id`（query 或 `Last-Event-ID` 头）续接或重放指定 run 的 SSE 公开事件流 |
| `POST /api/v1/chat/sessions/{session_id}/runs/{run_id}/cancel` | 取消指定 run（幂等；目标不是当前运行且存在新运行时返回 `409 run_conflict`） |

所有响应均携带 `Cache-Control: no-store`。

---

## 3. 提交对话：`POST /api/v1/chat`

### 3.1 请求参数

与前端对话请求参数同款，并额外提供协议控制字段（未知字段一律 `422`）：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `protocol_version` | `1` | 否 | 协议版本，默认 `1` |
| `message` | `string` | 是 | 用户输入（1–2000 字符） |
| `session_id` | `string` | 否 | 已有会话 ID，省略时新建会话 |
| `request_id` | `string` | 否 | 会话级幂等键（1–64 字符，`[A-Za-z0-9._:-]`） |
| `stream` | `boolean` | 否 | `false`（默认）同步 JSON；`true` SSE 事件流 |
| `intent` | `"search" \| "search_nearby" \| "navigate"` | 否 | 可选意图提示 |
| `shop_id` | `integer` | 否 | 可选指定门店 ID |
| `location` | `ClientLocationContext` | 否 | 经纬度与可选行政区划上下文（WGS84） |
| `keyword` | `string` | 否 | 可选搜索关键词 |
| `province_code` / `city_code` / `county_code` | `string` | 否 | 可选地区编码 |
| `page_size` | `integer` | 否 | 默认 `5`（范围 `1..50`） |
| `reasoning_effort` | `"none" \| "medium"` | 否 | 会话级思考强度（省略沿用已有会话设置） |

### 3.2 同步响应示例（`stream=false`）

`HTTP 200` 表示本次 run 已结算（业务失败同样在 `status` 与 `error` 中表达）：

```json
{
  "protocol_version": 1,
  "session_id": "s_abc123456789",
  "run_id": "r_def123456789",
  "status": "completed",
  "result": {
    "reply": "北京东城区推荐 Gamma Arcade……",
    "intent": "search",
    "shops": [],
    "route": null,
    "reply_source": "model"
  },
  "usage": {
    "prompt_tokens": 220,
    "completion_tokens": 45,
    "total_tokens": 265,
    "cache_hit_tokens": 40,
    "calls": 2
  },
  "error": null
}
```

- `result.shops` 为精简公开门店结构，每项仅包含 9 个核心字段：`id`、`name`、`address`、`county_name`、`titles`、`price`、`open_hours`、`distance_m`、`geo`。
- 等待超过 `PUBLIC_API_SYNC_TIMEOUT_SECONDS`（默认 120s）时返回 `HTTP 202` 与当前 `session_id`/`run_id`/`status`，**后台 run 不会取消**，调用方可通过 `GET /api/v1/chat/sessions/{session_id}` 或 `GET .../events` 继续获取结果。

---

## 4. SSE 流式事件（`stream=true` 与 `GET .../events`）

每帧固定 `event: message`，携带递增 `id:`（可用于 `Last-Event-ID` 断点续接），空闲期间发 `: keep-alive` 心跳注释。`data` 外层统一信封：

```json
{
  "protocol_version": 1,
  "event": "message.delta",
  "session_id": "s_abc123456789",
  "run_id": "r_def123456789",
  "at": "2026-12-20T00:00:00+00:00",
  "data": {}
}
```

| `event` | 含义 | `data` 字段 |
| --- | --- | --- |
| `run.state` | 运行状态变更 | `status`: `pending` / `running` / `cancelling` / `completed` / `failed` / `cancelled` |
| `message.delta` | 主 Agent 中间文本增量 | `output_id`、`delta`、`active_subagent`、`stream_mode` |
| `message.completed` | 主 Agent 完整文本回复 | `output_id`、`text`、`reply_source`、`active_subagent` |
| `tool` | 工具调用生命周期（不含参数、结果与原始错误） | `call_id`、`name`、`agent`、`status`（`started` / `completed` / `failed`） |
| `usage` | 每次模型调用后的累计 Token 用量快照 | `prompt_tokens`、`completion_tokens`、`total_tokens`、`cache_hit_tokens`、`calls` |
| `result` | run 终态汇总（与同步响应共享精简 `shops`，并额外附带地图上下文 `client_location` / `destination`；发出后关闭连接） | `status`、`result`（含 `reply`/`intent`/`shops`/`route`/`reply_source`/`client_location`/`destination`）、`usage`、`error` |
| `reset` | 游标超出缓冲区，需重新拉取会话快照 | `reason`（`cursor_evicted`）、`head_id` |

- **不外泄内部细节**：推理内容（reasoning）、工具参数与原始结果、worker 内部状态、上下文压缩提示与摘要原文、`working_memory`、`client_id` 均不会出现在流或快照中。
- **断连语义**：HTTP/SSE 断开**不会**取消后台 run，调用方可用 `Last-Event-ID` 续接或通过 `GET session` 取终态；需要中止请调用 `POST .../cancel`。

---

## 5. 幂等与错误处理

### 5.1 `request_id` 幂等

在同进程生命周期内，同 `principal` + 同 `session_id` + 同 `request_id` 且请求内容一致的重试会复用原 run，不重复调用模型；同 `request_id` 但内容不同返回 `409 request_id_conflict`。

### 5.2 统一错误响应

非 2xx 响应统一返回 `PublicErrorResponse`：

```json
{
  "protocol_version": 1,
  "error": {
    "code": "rate_limited",
    "message": "请求过于频繁，请稍后重试。",
    "retry_after_seconds": 30
  }
}
```

| 场景 | HTTP 状态 | `error.code` |
| --- | --- | --- |
| 缺失/非法 Key 或预检/上游 401/403 | `401` | `invalid_api_key` |
| 会话不存在或不属于当前 Key | `404` | `session_not_found` |
| 运行记录不存在或不在当前进程日志中 | `404` | `run_not_found` |
| 同一会话已有在途 run | `409` | `session_busy` |
| 取消目标不是当前最新 run | `409` | `run_conflict` |
| `request_id` 复用但请求体不同 | `409` | `request_id_conflict` |
| 参数不合法或包含禁止字段 | `422` | `invalid_request` |
| 触发 IP/principal 限流或并发流上限 | `429` | `rate_limited` / `stream_limit_exceeded` |
| 对外 API 已关闭 / 预检上游不可用 / 服务优雅关闭 | `503` | `public_api_disabled` / `upstream_unavailable` / `service_draining` |
| 运行内业务失败（同步 200 或 SSE `result`） | `200` / SSE | `llm_insufficient_balance`、`llm_rate_limited`、`provider_not_configured`、`model_error`、`step_limit`、`tool_error`、`run_cancelled`、`agent_failed` |

---

## 6. 已知限制与部署要求

1. **必须启用 HTTPS**：请求头携带上游模型 Key，生产环境务必经 TLS 反向代理访问，且代理不得记录 `Authorization` 头或缓存响应。
2. **反向代理不缓冲**：Nginx 需对 `/api/v1/chat` 配置 `proxy_buffering off`、`proxy_cache off` 与长读超时（仓库 `apps/web/nginx.conf` 与 `deploy/nginx/arcadegent.conf.example` 已同步）。
3. **单进程运行日志**：`RunLog` 与 `request_id` 幂等表位于单进程内存，每会话仅保留最近一轮运行事件；跨副本或进程重启后历史会话仍可从持久化存储读取，但无法重放重启前的 run 事件流。
4. **默认关闭、生产强校验**：`PUBLIC_API_ENABLED` 默认为 `false`（保护站点地图/路线工具配额），需运维显式设为 `true` 才开放；在非 `dev/test` 环境下开启时必须配置 `PUBLIC_API_PRINCIPAL_PEPPER`，否则服务会直接启动失败。
5. **暂不支持多模态图片与管理类接口**：当前仅支持文本消息与对话/快照/事件流/取消四个能力，后续协议演进与 ACP 适配将直接复用现有公开投影服务。
