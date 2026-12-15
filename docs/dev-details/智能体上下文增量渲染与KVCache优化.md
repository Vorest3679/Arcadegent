# 智能体上下文增量渲染与 KV Cache 优化

本文记录 Arcadegent Agent 上下文模块完成业务解耦的同时，围绕大模型前缀缓存（KV Cache）与工具输出体积进行的系统性重构、协议权衡与实测结果。对应源码：`backend/app/agent/context/assembler.py`、`backend/app/agent/context/renderer.py`、`backend/app/agent/runtime/domain_port.py`、`backend/app/agent/plugins/composite.py`、`backend/app/agent/skills/execution.py`、`backend/app/agent/llm/provider_adapter.py`、`backend/app/domain/arcade/domain.py`、`backend/app/domain/arcade/context_providers.py`、`backend/app/domain/arcade/context_payload.py`、`backend/app/domain/arcade/tools/executors/db_query.py`、`backend/app/domain/arcade/tools/executors/result_selection.py`、`evaluate/review.py`。

---

## 现象

在公开 38-case 基准评测（DeepSeek）中，旧版上下文组装链路暴露出两个显著成本与效率问题：

- **KV Cache 命中率偏低**：典型多步/多轮任务的总体缓存命中率仅约 **30.1%**（`main_agent` 仅 **14.2%**、`navigation_worker` 仅 **14.1%**、`search_worker` **40.4%**），与主流 Agent Harness 的前缀复用水平差距明显。
- **单步工具输出膨胀且易触发截断**：`db_query_tool` 与 `result_selection_tool` 把完整的内部原始行直接返回给模型（`db_query_tool` p50 达 7.6 KB、max 11 KB），既拉高每轮必须首次 prefill 的未命中 token，又频繁撞上 8,192 字符模型输入上限，把后排候选门店拦腰截断。

同时，旧版 `backend/app/agent/context/context_builder.py`（1,060 行）与 `context_payload.py` 内含大量机厅业务字段及 `ChatRequest` 依赖，尚未从通用 `app/agent/` 层解耦。

---

## 根因分析

### 1. 前缀缓存失效的四个直接杀手

DeepSeek 硬盘缓存（64 token 块对齐）与 OpenAI 自动前缀缓存（128 token 块对齐）均要求**从 token 0 开始做严格字节/token 级精确前缀匹配**；任何前置位置变化都会使后续全部历史失效。旧版 `ContextBuilder` 的请求布局如下：

```text
[tools]
[messages[0] role=system]:
  1. base_prompt (system_base.md)                     ← 静态
  2. Loaded skill resources (JSON)                    ← 动态插在两段静态 prompt 中间
  3. subagent_prompt (<agent>.md)                     ← 静态
  4. Client location context                          ← 每会话/定位变化即失效
  5. Runtime state (JSON):                            ← 每步、每轮、每会话都在变
     {session_id, turn_index, request, memory_summary,
      worker_runs, context_payload(含 directory.skills),
      recent_tool_results}
[messages[1..N]]: user / assistant(tool_calls) / tool / ...
```

逐项定位：

| 根因 | 破坏范围 |
| --- | --- |
| 动态 `Runtime state (JSON)` 放在 `messages[0]`（`system`） | 同轮内每调完一次工具，`memory_summary` / `context_payload` 即变更，导致前面所有消息与工具结果整段失效；跨轮次 `turn_index` / `request` 变更使上一轮历史失效；跨会话 `session_id` 在第 1 个键即分叉，仅 `tools + base_prompt + subagent_prompt` 命中 |
| `Loaded skill resources` 插在 `base_prompt` 与 `subagent_prompt` 中间 | 调用 `read_skill` 后直接改写 `system` 前半段，`subagent_prompt` 与全部历史一次性失效 |
| 静态 `skills` 目录藏在动态 JSON 尾部 | 同一 agent 可用的技能目录本来完全静态，却位于 `context_payload.directory.skills` 中无法参与跨会话前缀缓存 |
| 滑动窗口每超限 1 条即左移 1 条 | `_tail_turns` 超过 `history_turn_limit` 后每轮丢掉头部 1 条消息，导致整条历史前缀每步左移失效 |

此外，旧版上下文把 `context_payload.directory`、`memory_summary`、`worker_runs`、`recent_tool_results` 全量重拼进 `system`，在状态改为末尾追加后与原生 `tool` / `invoke_worker` 消息高度重复。

### 2. 工具输出膨胀（首次 Prefill 瓶颈）

对 38-case 轨迹逐工具统计发现，`db_query_tool` 占全部工具消息总字符数的 **72%**，`result_selection_tool` 紧随其后：

- 每家门店原始行约 4,500 字符，其中超过 **75%** 是模型不需要的内部字段：`raw`（完整原始 JSON 副本，约 2,055 字符）、`_search_blob`（全文检索索引串，约 958 字符）、`image_thumb`（图片元信息 JSON，约 180 字符）、`_load_line`、`option1..5`、`fav_count`、`locked`、`events` 及 15+ 个 `null` 字段。
- `result_selection_tool` 返回的 `output["shops"]` 再次把带 `raw` / `_search_blob` 的完整行回吐给模型（平均 5,749 字符）。
- `search_worker` 在拿到 `db_query_tool` 结果的同一步又追加了完整的 `shop_details`，造成同步重复 prefill。

### 3. 机制性上限核对

除应用层问题外，前缀缓存还存在三类与供应商相关的机制约束：

- **块对齐与最小阈值**：DeepSeek 按 64 token 分块、OpenAI 按 128 token 对齐，每步新增 token 向下取整到块边界会有约 1–2% 物理损耗；短任务（3–4 步）中首次出现的新用户输入与工具结果必然要 prefill 一次，摊薄窗口短于 20–50 步的编码代理。
- **隐式缓存 key**：`model`、`tool_choice`、`thinking`/推理档位、`response_format`、`stop` 若在步间切换会另起缓存 key。已核对 `ProviderAdapter` 在同一 agent 循环内保持上述字段恒定。
- **断点策略（Anthropic 系）**：DeepSeek 与 OpenAI 自动按前缀缓存，无需手动插断点；若后续接入 Anthropic 系模型，需在 `ProviderAdapter` 补充随最新消息滚动的 `cache_control` 断点。

---

## 核心设计方案

本次重构将“**阶段 4 上下文业务解耦**”与“**KV Cache 前缀最大化**”合并一次落地，遵循 **Prefix-Frozen（静态前缀冻结）+ Append-Only（单调增量追加）+ Artifact/LLM 读写分离** 三条原则。

### 1. 三层上下文结构（从静到动严格分层）

```text
Layer 1 [完全静态 · 跨会话全局命中]  →  messages[0] (system / instructions)
  1. base_prompt (system_base.md)
  2. subagent_prompt (仅当前 agent 自己的 prompt；主 Agent 绝不加载子 Agent prompt)
  3. Available skills (JSON, 按 name 排序, sort_keys=True, separators=(",", ":"))
  ※ 永不写入 session_id / turn_index / request / client_location / Runtime state / 已读 skill 正文

Layer 2 [严格 Append-Only · 历史永不回改]  →  messages[1..N]
  • user      （原始用户消息；外界环境变化时前附固化的 [context_updates]）
  • assistant （原样透传 model transcript）
  • tool      （工具裁剪后输出；read_skill 首次直接带 content，重复读返回 already_loaded；
               工具引发领域状态变化时尾附固化的 [context_updates]）

Layer 3 [增量渲染器 ContextRenderer · 只输出变化/清除键]
  • 对比本 scope 上一次渲染游标 _context_snapshots[scope]，仅对新增/变化的键输出：
    runtime_state.<key> has updated:{"...":"..."}
  • 键被清除时显式输出：
    runtime_state.<key> has updated:null
  • 快照异常自动捕获降级，不中断工具记录且不污染游标
```

### 2. 协议合规的附着落点（零孤立 `tool` 消息、不污染前端与评测）

OpenAI 与 DeepSeek 的 Chat Completions 及 Responses API 均严格禁止**没有前置 `assistant.tool_calls` 的孤立 `role="tool"` 消息**（会返回 HTTP 400）。因此按触发源分两条协议合规路径，且**绝不修改持久化的 `AgentTurn.content`**：

| 触发源 | 固化位置 | 模型组装方式 | 兼容保证 |
| --- | --- | --- | --- |
| 工具调用（`db_query_tool`、`route_plan_tool`、`invoke_worker`、MCP 等） | 该条合法 `role="tool"` turn 的 `payload["context_updates"]` | 附在裁剪后的 `tool` 内容末尾（位于 8,192 字符裁剪之后，避免被截断） | `turn.content` 保持纯 JSON，`evaluate/scoring.py` 解析零受影响 |
| 外界环境（`client_location`、`request_filters`）、会话思考模式（`reasoning_effort`）与 worker fork 初始状态 | 触发它的 `role="user"` turn 的 `payload["context_updates"]` | 附在该条 `user` 消息前部 | `turn.content` 保持原始用户输入，前端聊天气泡与会话详情零污染 |

增量一经写入 `turn.payload["context_updates"]` 即永久冻结；后续所有 step 与 turn 回放该位置时逐字节一致。

会话思考模式由 `AgentKernel` 的合并快照补充到 domain 快照中：`ChatRunService` 在 run 开始前把 `none|medium` 写入 `working_memory.reasoning_effort`，内核读取后同时用于主 Agent、worker 与 `ContextRenderer` 的 `runtime_state.reasoning_effort`。用户切换模式时，renderer 自动输出一条 `runtime_state.reasoning_effort has updated:"<value>"`，无需改写历史消息；Provider 适配层再将其映射为 DeepSeek 的 `thinking` + `reasoning_effort` 或 Responses API 的 `reasoning.effort`。

### 3. 主/子 Agent 隔离与初始 `runtime_state` Fork

- **Prompt 彻底隔离**：`main_agent`、`search_worker`、`navigation_worker` 各自仅加载 `base_prompt` + 自己的 `subagent_prompt` + 自己可见的静态 `skills` 目录，各自跨会话共享全局静态前缀。
- **子 Agent 初始状态 Fork（`ContextRenderer.fork_for_worker`）**：
  - `WorkerRunner` 挂载子 Agent 时，在 `on_worker_mount` 复制父级工作记忆快照后，调用 `fork_for_worker` 生成子 Agent 初始 `runtime_state`（例如 `client_location`、`request_filters`、`shop_details`、`last_route_endpoints` 与会话思考模式 `reasoning_effort`，并过滤掉过期 `route` 要求 worker 重新规划），写入子 Agent 初始 `user` task turn 的 `payload["context_updates"]`，同时把子 Agent 的渲染游标初始化为这份快照。
  - 子 Agent 后续 step 仅对自身工具调用产生的新增变化输出增量，绝不重复已 fork 的键。
  - 子 Agent commit 回主 Agent 后，主 Agent 拿调用 worker 前的游标与回流后的新快照做 diff，仅在 `invoke_worker` 的 `tool` 消息末尾追加真正变化的键（例如 `shop_details`、`route`、`last_route_endpoints`），父级未变的 `client_location` 绝不重发。

### 4. `read_skill`、历史裁剪与确定性序列化

- **`read_skill` 改走 Append-Only**：`SkillExecution.load` 首次读取返回 `{"name", "path", "status": "loaded", "content": ...}`，正文自然落在原生 `tool` 消息末尾（不受通用 8,192 字符工具截断限制，由 `SkillRegistry` 字节上限控制）；同次执行重复读取默认返回 `status="already_loaded"`，若早期技能消息已被历史窗口裁掉可传 `refresh=true` 重新取回正文。
- **高低水位分块裁剪 + 状态延续**：`ContextAssembler._tail_turns` 使用固定步长 `stride = max(1, high - low)` 计算批裁剪起点（并回退对齐到完整 `user` 回合起始处，保证不拆分 `assistant(tool_calls)`/`tool` 配对），使长会话在连续 `stride` 条消息内前缀保持钉死；同时从被裁掉的 `dropped_turns` 确定性回放仍有效的非 `null` 状态键，附着在窗口首条 `user` 消息上，既不丢失 `client_location`/`request_filters`/`shop_details` 等活跃状态，又在整个 `stride` 平台期内保持前缀字节级不变。
- **移除冗余块**：彻底删除 `recent_tool_results`、`context_payload.directory`、`memory_summary`、`worker_runs` 与 `Loaded skill resources`。
- **确定性紧凑 JSON**：`compact_json` 统一 `ensure_ascii=False, sort_keys=True, separators=(",", ":")`，消除键顺序抖动与冗余空格。

### 5. 工具输出与 Artifact 读写分离

| 工具 | `Artifact`（供 UI / 地图 / SSE / Mapper） | `ToolOutcome.output`（仅给模型看） |
| --- | --- | --- |
| `db_query_tool` | 保留完整原始门店行（`shops` / `shop` / `search_candidates`） | `_project_shop_for_model` 仅保留业务字段（`id`、`source`、`name`、地区、坐标、距离、机台数、币价、营业时间、交通、裁剪备注与精简 `arcades`），剔除 `raw`、`_search_blob`、`image_thumb`、内部标志位与空键 |
| `result_selection_tool` | 保留完整选中行（`selected_shops`）；`observations._results_ready_signal` 优先读 `result.artifacts` 推送 SSE | 仅返回 `selected_shop_ids` 与轻量 `{id, name, city_name, county_name}` 确认 |
| `ArcadeContextProvider` | — | `search_worker` 的 `tool_result` 跳过重复 `shop_details`；`main_agent` 汇总与 `navigation_worker` 正常接收格式化后的营业时间/币价/单局价/交通/备注 |

### 6. 通用层与插件协议边界

- **通用层 `backend/app/agent/context/`**（零 `app.protocol` 依赖、零业务标识）：
  - `renderer.py`：`ContextRenderer`、`ContextTrigger`、`compact_json`、`format_state_update`；渲染游标键 `_context_snapshots` 纳入 `KERNEL_MEMORY_KEYS` 保护。
  - `assembler.py`：`ContextAssembler`、`BuiltContext`；`context_builder.py` 仅保留无业务依赖的兼容别名 `ContextBuilder = ContextAssembler`。
- **领域钩子与多插件合并 `backend/app/agent/runtime/domain_port.py` & `plugins/composite.py`**：
  - 不扩张 `Plugin` 顶层核心 schema；在既有 `BaseTurnDomain` 上新增默认空实现 `context_snapshot(*, state, request, subagent, trigger) -> dict[str, Any]`，由 `CompositeTurnDomain._merge("context_snapshot", ...)` 合并多插件状态键并在跨插件键冲突时抛出 `PluginError`；`AgentKernel` 默认直接绑定 `self._domain.context_snapshot` 构造 `ContextRenderer`。
- **业务域 `backend/app/domain/arcade/`**：
  - `context_providers.py`（`ArcadeContextProvider`）与 `context_payload.py` 承接全部机厅状态提取与格式化，由 `ArcadeTurnDomain.context_snapshot()` 委托调用。

---

## 可观测性与验证结果

### 1. 可观测性增强

- `ProviderAdapter._log_response_summary` 在每次模型响应日志中直接记录 `input_tokens`、`cached_input_tokens`、`cache_hit_rate`。
- `evaluate/review.py` 的 `compare()` 在配对硬约束回归/改善之外，同步输出按模型分组的 `cache_hit_rate`、`cache_hit_rate_delta`、`known_input_tokens`、`input_tokens_change_pct`、`agent_cost`、`agent_cost_change_pct`、`average_task_cost` 与 `duration_ms_p50`。

### 2. 离线回归与前缀守卫

- **边界扫描**：`backend/app/tests/integration/agent/test_agent_boundary.py` 清空了 `context/context_builder.py` 与 `context/context_payload.py` 的全部越界 import 与业务标识允许项。
- **对外契约金样本**：全部 9 份 `runtime_kernel/*.json` 的 `runs`（HTTP 响应 + SSE 事件流）与 `detail`（会话详情）与改动前 **100% 逐字节一致**。
- **前缀复用金样本与单测**：9 份 `model_requests/*.json` 中所有同 agent 连续步达到 **100% 前缀复用**；新增单测覆盖静态 `system` 不变性、主 Agent 不加载子 Agent prompt、增量 diff、worker fork & commit 回流、分块裁剪、工具输出瘦身与 `CompositeTurnDomain.context_snapshot` 跨插件键冲突校验。

### 3. 在线公开基准三轮配对对比（DeepSeek，38 cases，同数据集与同地图模式）

> 原始在线评测产物按仓库 `.gitignore` 规则保存在本地 `evaluate/reports/`（`20261213-phase4-baseline-deepseek-rerun`、`20261213-phase4-candidate-deepseek`、`20261213-phase4-candidate-deepseek-v2`），汇总报告本地归档于 `data/report/20261213-phase4-kv-cache-eval.md`，均不入库；可通过 `evaluate run --models deepseek --cases datasets/public/benchmark.yaml --repeat 1` 与 `evaluate compare` 复现。

| 指标 | 基线（重构前） | v1（仅 `ContextRenderer`） | **v2（+ 工具输出瘦身）** | 相对基线变化 |
| --- | --- | --- | --- | --- |
| **KV Cache 命中率** | 30.09% | 77.31% | **84.17%** | **+54.08 个百分点（2.80×）** |
| **总输入 Token** | 2,198,377 | 2,499,082 | **1,635,288** | **-25.61%** |
| **Agent 总费用** | CNY 3.5376 | CNY 1.6875 | **CNY 1.0090** | **-71.48%** |
| **单任务均价** | CNY 0.0931 | CNY 0.0444 | **CNY 0.0266** | **-71.48%** |
| **完整通过得分** | 81.6%（31/38） | 78.9%（30/38） | **81.6%（31/38）** | 持平 |
| **加权完整得分** | 81.88 / 100 | 76.88 / 100 | **84.69 / 100** | **+2.81 分** |
| **导航硬通过率** | 75.0%（3/4） | 75.0%（3/4） | **100.0%（4/4）** | **+25.0%** |
| **Judge 质量通过** | 97.4%（37/38，均分 89.3） | 97.3%（36/37，均分 88.8） | **100.0%（38/38，均分 92.5）** | **+3.2 分** |
| **p50 延迟** | 7,613 ms | 8,123 ms | **7,437 ms** | -2.3% |

按角色与工具细项（v2）：

- 命中率：`search_worker` **40.4% → 85.0%**、`main_agent` **14.2% → 83.6%**、`navigation_worker` **14.1% → 81.8%**；同 Agent 连续调用真实 API 前缀破坏次数 **0**。
- 工具体积：`db_query_tool` p50 **7,612 → 1,909 字符（-74.9%）**且 max **7,751（0 次 8,192 截断）**；`result_selection_tool` 平均 **5,749 → 175 字符（-97.0%）**；`read_skill` 调用 **92 → 25 次**。

---

## 后续开发约束

新增插件、工具或上下文状态字段时，默认遵守以下五条约束，避免引入新的 KV Cache 回退：

1. **禁止向 `system`（`instructions`）注入任何动态值**（会话 ID、轮次号、时间戳、用户定位、记忆摘要、已读技能正文）；动态上下文一律经 `BaseTurnDomain.context_snapshot` + `ContextRenderer` 按变化追加。
2. **禁止修改已持久化的历史 turn 内容**：增量状态写入 `turn.payload["context_updates"]`，保持 `AgentTurn.content` 纯净（用户文本 / 工具原始 JSON），并确保序列化使用 `compact_json`（`sort_keys=True`）。
3. **重数据走 `Artifact`，模型只拿精简投影**：UI/地图/详情需要的原始大字段留在 `Artifact` 中，不要把数据库 `raw` 副本或搜索索引字段塞进 `ToolOutcome.output`。
4. **保持单循环内隐式缓存 key 稳定**：不要在多步 ReAct 中途动态增删 `tools`、重排工具顺序或切换 `tool_choice` / `response_format` / 推理参数。
5. **跨供应商扩展**：若后续接入需要显式断点的供应商（如 Anthropic `cache_control`），在 `ProviderAdapter` 协议适配层按最新消息滚动打断点，不污染通用上下文组装协议。
