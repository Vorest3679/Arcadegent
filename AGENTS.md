# Arcadegent Agent 协作说明

本文件是仓库级协作约定，适用于本项目。开始修改前先阅读相关源码、测试和文档；

## 项目与技术栈

Arcadegent 是面向音游机厅检索、Agent 问答和路线建议的全栈应用。

- 后端：Python 3.11+、FastAPI、Pydantic、httpx、FastMCP；pytest 测试。
- Agent：兼容 OpenAI 的模型接口、ReAct runtime、YAML subagent 定义、JSON Schema 工具注册；支持内建工具和 MCP 工具。
- 前端：React 18、TypeScript、Vite、Zustand；marked 与 DOMPurify 处理 Markdown；Playwright 做端到端测试。
- 地图：中国大陆使用高德 Web JS API、REST API 和 MCP endpoint；港澳台及海外使用 MapLibre GL JS（OpenFreeMap）与 TomTom / Geoapify。
- 数据与持久化：JSONL 或可选 Supabase 机厅读模型；会话存储使用 Supabase；运行期仍有本地缓存。
- 其他：`scripts/` 包含采集、ETL 和同步脚本；`evaluate/` 是评测工作台（`checks/` 离线契约回归、`benchmark/` AI 模型基准评测、`baseline/` 后端性能与健壮性压测基线）；Docker Compose 用于部署。

主要边界：`backend/app/api/` 处理 HTTP/SSE；`backend/app/agent/` 是业务无关的通用 Agent 内核（编排、上下文、运行时、工具框架与插件协议）；`backend/app/domain/<plugin>/` 承载业务插件（钩子、业务工具、工具专用适配器/辅助函数、prompts/skills/agents/mcp_servers 资源）；`backend/app/services/` 放供 HTTP 接口/查询页面及跨层共用的应用服务与数据映射；`backend/app/infra/` 仅封装跨业务基础设施（`db/`、`llm/`、`observability/`）；`apps/web/src/api/` 管理 API 访问，`hooks/` 管理会话、流与地图覆盖物，`stores/` 管理前端状态，`components/` 负责界面与地图展示。

## 插件协议与归属约定

新增或扩展 Agent 业务能力时，必须按插件协议开发（完整说明见 `docs/guidings/插件编写与装配指南.md` 与 `docs/dev-details/插件装配实现.md`）：

- **归属边界**：若能力服务于 HTTP 接口/前端查询页面（如机厅列表、逆地理编码）或跨层共用，可放在 `backend/app/services/`；**若仅在 Agent 系统内部使用（工具门面、工具提供方适配器、过滤/解析辅助函数、turn hooks、agent 提示词与技能），必须放在 `backend/app/domain/<plugin>/`（工具侧收口在 `domain/<plugin>/tools/`）**，不得外翻到 `app/services/` 或 `app/infra/`。工具需要复用宿主服务时，由宿主通过 `__init__` 注入并在 `tools/` 内转发。
- **依赖方向**：`core` / `domain/<plugin>` → `agent`；`app/agent/` 禁止导入业务插件或出现业务硬编码（受 `test_agent_boundary.py` 守卫）。插件代码禁止直接读取 `os.environ` 或 `Settings`。
- **插件协议 Schema**（统一从 `app.agent.plugins` 导入）：
  - `info: PluginInfo(name, version, description)`：`name` 匹配 `^[a-z][a-z0-9_-]{0,63}$`，`version` 匹配 `^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$`。
  - `config_model: type[PluginConfig]`（默认 `EmptyConfig`）：`extra="forbid"`、`frozen=True`；路径字段用 `RelPath`（相对 `plugins.yaml` 目录解析），密钥字段用 `SecretStr`。
  - `resources: PluginResources(skills, mcp_servers, prompts)`：声明资源根目录；`prompts` 仅在本插件内解析，不跨插件；MCP JSON 内使用 `${config.<path>}` 引用已校验配置。
  - 纯构造钩子：`resolved_resources(cls, config)`、`hooks(self, config) -> BaseTurnDomain | None`、`tools(self, config) -> LocalToolProvider | None`、`agents(self, config) -> AgentRoster`；不得修改宿主注册表，非受信任插件工具不得声明保留能力（`spawn_agent` / `background` / `programmatic`）。
- **`plugins.yaml` Schema**：顶层仅允许 `plugins: {<name>: {disabled?: bool, config?: {...}}}`；占位符仅支持 `${VAR}`、`${VAR:-default}`、`${VAR:-}`（空值删键走默认值）；**所有 `SecretStr` 密钥字段在 YAML 中只能写成 `${VAR}` 或 `${VAR:-}`**，禁止字面值与默认明文。宿主服务与插件共用配置时，在 `core/container.py` 合并一次后统一注入。

## 修改原则

1. **保持模块低耦合。** 通过明确的 DTO、协议、接口和依赖注入连接模块。业务层不要依赖具体数据库、HTTP 客户端或 UI 组件；前端组件不要自行复制 API、会话状态或地图业务逻辑。避免跨层直接读写内部状态。新增依赖前先确认是否能通过已有边界完成。
2. **保护安全与隐私。** 不提交或输出 `.env`、密钥、Supabase service role key、真实数据、抓取产物、生产数据、会话内容和个人绝对路径。后端密钥不得进入 `VITE_*` 变量或浏览器包；验证外部输入、限制工具权限和外部请求范围，错误信息与日志不得泄露凭据或敏感 payload。涉及 SQL/HTTP/MCP/Markdown 时使用参数化、校验或净化方式。
   - 唯一例外是 `datasets/arcades/`：只允许提交经过脱敏、署名和许可审查后主动发布的机厅快照。更新该目录时必须同步更新 `manifest.json`、来源清单和许可说明；运行时完整 JSONL、原始抓取产物、会话数据仍不得入库。
3. **保持改动聚焦。** 修改前查清调用链和已有约定；同步更新受影响的测试、README 或工程文档。避免无关重构、重复实现和大范围格式化。
4. **较大工程先计划。** 若工作跨多个模块、涉及架构/数据迁移/接口契约，或预计包含多个独立阶段，先整理目标、模块边界、步骤、风险与验收标准，和用户讨论并确认计划后再实施。计划文档同时作为后续 PR 的计划证据。小型修复可直接开始。

## 查找文档和本地记录

部分本地文档目录被 `.gitignore` 忽略，普通 `rg --files` 或 Git 文件列表可能看不到它们。遇到重要架构、工程决策或排障记录时，先查看仓库内公开文档，再用目录导航与 `ls`、`grep` 检索忽略目录；不要因此把私有材料强行加入版本控制。例如：

```bash
cd docs
ls -la
grep -RniE '关键词|模块名|错误信息' dev-details guidings plans issues instruction 2>/dev/null
cd ..
```

如果目标目录不存在，先用 `ls -la` 查看实际目录。也可用 `git check-ignore -v <路径>` 判断忽略规则。`docs/plans/`、`docs/issues/`、`docs/instruction/`、`docs/others/` 属于本地归档范围，按现有文档政策处理。公开且适合复用的工程说明写入 `docs/dev-details/`，使用指南写入 `docs/guidings/`，并按需更新 `docs/README.md`。记录问题现象、根因、修复方案、影响边界和验证结果；去除密钥、私有数据、生产批次和绝对路径。

## 开发、排障与验证

### 测试与验证

- 后端测试从仓库根目录运行：`python -m pytest`；聚焦时可运行 `python -m pytest backend/app/tests/path/to/test_file.py`。`pytest.ini` 还包含 `evaluate/checks` 和 `scripts/etl/tests`。
- MCP 测试依赖 FastMCP SDK：不要在测试模块顶层导入 `fastmcp`；在用到它的测试内延迟导入，并加 `@pytest.mark.requires_mcp`（模块内全是 MCP 用例时可用模块级 `pytestmark`）。`backend/app/tests/conftest.py` 在 SDK 缺失时跳过这些用例，避免 collection error 中断其余测试；公开 CI 安装 `backend[dev]` 并设置 `ARCADEGENT_REQUIRE_MCP=1`，因此缺少 SDK 会直接失败，不会静默跳过。
- 前端依赖由 pnpm 管理，版本固定在 `apps/web/package.json`。前端命令在 `apps/web/` 执行：`pnpm run build`、`pnpm run test:e2e`。E2E 使用 `apps/web/playwright.config.ts`，启动本地 Vite 服务并保留失败 trace。
- 按改动范围运行必要的测试：后端改动跑相关 pytest；前端改动至少跑构建和相关 Playwright 用例；接口或跨层改动同时验证两端及相关集成测试。报告实际执行的命令和结果。
- 同一问题连续尝试修复三次仍未解决时，暂停盲目改动，检查调用链、状态转换、输入输出和复现条件；在最接近故障边界的位置加入临时日志作为断点，日志只记录诊断所需且已脱敏的信息。定位并修复后立即删除临时日志，再运行回归验证并检查 diff，确保没有调试输出残留。
- 重要 debug、工程或技术结论要及时记录到合适的文档位置。记录应能帮助后来者复现诊断思路和理解模块边界；不要记录秘密值或不必要的用户数据。

### 前端行为与性能验证

- 前端行为、布局、路由、请求/响应、SSE 或地图交互有改动时，使用 Playwright 或可用的浏览器操控能力做端到端验证，从用户操作一路检查到界面结果和相关网络/后端行为。不能只凭构建通过判断正确。若真实第三方地图/模型凭据不可用，明确记录替代验证范围，不伪称完成了真实服务验证。
- 前端行为验证使用 Chrome DevTools MCP 进行测试；持续跟踪问题直至相关请求状态码均为 2xx，且不存在长时间由前端造成的堵塞问题。
- 涉及大型功能 feat（非纯样式调整）、非 bug 的 fix 优化类改动，以及样式问题时，在所有计划的 Phase 结束后运行 Lighthouse 测试；证据保存在 `data/report/`，并附 Markdown 报告方便用户审阅。

### 后端编码与性能验证

- 后端实现与审查参照 [backend-code-review](.claude/skills/backend-code-review/SKILL.md) 及其 [coding-style.md](.claude/skills/backend-code-review/coding-style.md)（分层边界、类型契约、异常处理、并发、安全、日志与测试）。
- 性能与稳定性测试关注 QPS、RPS、p99 延迟等指标，范围覆盖 `backend/app/agent/` 之外的后端代码（非 Agent 查询部分）。
- 有实际功能变化的大型 `feat` / `refactor`，或性能 `fix`，在发起 PR 或合入主分支前执行负载测试、压力测试与性能测试；稳定性测试耗时较长，频次可更低，作为建议项。
- 压测环境建议：双核 CPU，型号参照 Intel(R) Xeon(R)；CPU 负载不超过该型号的 40%，内存控制在 1 GB 以内。
- 性能测试中的数据库查询应尽可能保证性能足够快，不得超过 2s。
- 报告应包含环境、命令、QPS/RPS/p99 与资源占用；报告与原始结果建议归档到 `data/report/`，方便审阅。

## 不可逆操作

删除分支/文件、数据库迁移、远程写、部署、密钥变更前：

1. 先列出操作对象、影响范围与回滚方式；
2. 能 dry-run 必须 dry-run；
3. 等待用户明确确认后再执行；
4. 执行后报告实际结果与验证命令。

## 分支、提交与审查流程

1. 在与工作类型对应的分支开发，例如 `feat/<简述>`、`debug/<简述>` 或 `fix/<简述>`；不要直接在 `main` 上开发；不要使用 `codex/<...>` 这样的新建分支，只允许在上述三个分支内提交。
2. 完成代码和相关测试后，先提供改动摘要、验证结果与 diff，交由用户审查。用户确认代码无问题且测试正常后，再将开发内容提交到对应分支。
3. 按非文档/测试代码的改动行数选择审查路径（文档与测试不计入行数）：
   - **200 行以内**：用户确认无误后可直接合入主分支，无需二次审查；
   - **超过 200 行且不超过 2000 行**：保留二次审查（一般由另一个 AI 模型审阅），根据审查意见修正并重新验证，通过后合入主分支；
   - **超过 2000 行**：提交前先确立多次 commit 的拆分方案，按阶段或模块分割提交，确保每次提交可独立审查与回滚。
4. PR 仅在有计划证据时发起。计划证据应能说明阶段划分、验收标准与完成情况（例如 `docs/plans/` 中的计划、任务清单或会话中确认的计划），用于解释同一分支上的多次提交；没有计划证据的改动按第 3 条审查通过后直接合入主分支。
5. 不跳过审查门槛、不把未验证改动合入主分支。提交信息应说明改动目的；PR 描述包含计划证据、行为变化、测试证据及已知限制。
