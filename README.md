<div align="center">
  <img src="docs/assets/arcadegent-icon.png" alt="Arcadegent" width="128" height="128" />
  <h1>Arcadegent</h1>
  <p>
    <a href="docs/README.md">简体中文文档</a> ·
    <a href="docs/en/README.md">English Docs</a> ·
    <a href="docs/ja/README.md">日本語ドキュメント</a>
  </p>
</div>

Arcadegent 是一个面向音游机厅检索、Agent 问答和路线建议的全栈应用。仓库内置一份经脱敏、带来源署名的全球合并机厅数据集（[datasets/arcades](datasets/arcades/README.md)，7,543 家门店，MPL-2.0），干净检出后无需准备私有数据或数据库即可启动体验。

数据源来自 nearcade https://nearcade.cn/ （海外门店经 nearcade 收录自 Zenius -I- vanisher.com），另外项目数据早期来自于全国音游地图 https://map.bemanicn.com/  ，特此说明。

QQ群：1091316877

## 5 分钟快速启动

### 环境要求

- Python `>=3.11`
- Node.js `>=22`
- pnpm `>=10`（前端锁文件在 `apps/web/package.json` 固定为 `10.33.0`，安装方式见 [pnpm 官方说明](https://pnpm.io/installation)）

### 启动步骤

在仓库根目录 `Arcadegent/` 执行：

```bash
# 1. 一键检查环境、创建 backend/.venv、安装前后端依赖并生成根目录 .env（不覆盖已有文件）
pnpm run bootstrap

# 2. （建议）编辑根目录 .env，填入兼容 OpenAI 的模型密钥以启用 AI 对话（如 DeepSeek）：
#    LLM_API_KEY=sk-...
#    LLM_BASE_URL=https://api.deepseek.com
#    LLM_MODEL=deepseek-flash

# 3. 一键启动后端（8000）与前端（5173）
pnpm dev
```

#### 4. 建议申请的 API Key（可选，全部直接填在根目录 `.env`）

- **高德（AMap）**：用于中国大陆内嵌地图、路线规划与逆地理编码。高德按服务平台强校验，在同一应用下分别创建两个 Key：「Web 服务」填 `AMAP_API_KEY`，「Web 端（JS API）」填 `VITE_AMAP_WEB_KEY`（开启安全校验时一并填 `VITE_AMAP_SECURITY_JS_CODE`）。
- **TomTom**：用于港澳台及海外路线规划与逆地理编码（免费额度免绑卡），填 `TOMTOM_API_KEY`。
- **Geoapify**：用于港澳台及海外地标/车站检索与逆地理编码回退（免费额度免绑卡），填 `GEOAPIFY_API_KEY`。

启动完成后打开：

- Chat UI：`http://localhost:5173`
- 机厅浏览器：`http://localhost:5173/arcades`
- 后端健康检查：`http://localhost:8000/health`
- Swagger 文档：`http://localhost:8000/docs`

### 默认能力与无 Key / 无高德说明

- **0 必填项可启动**：不填任何密钥也可以直接启动并浏览全部 7,543 家机厅（含关键词、国家/省市区、游戏种类筛选、距离排序与详情页）；未配置 `LLM_API_KEY` 时 AI 对话会返回可理解的错误提示，不会出现 500。
- **临时内存会话（仅适合本地快速体验）**：未配置 Supabase 时，`SESSION_STORAGE=auto` 会自动使用带容量上限（LRU，默认 256 条）的进程内 `memory` 存储会话，重启后端后清空（启动日志与 `/health` 的 `session_store` 字段会明确标出）。公网或长期运行部署请改用 Supabase，见 [部署与数据导入指南](docs/guidings/部署与数据导入指南.md#1-一键初始化-supabase-并导入公开数据集)。
- **不配高德 key 的能力与限制**：未配置 `AMAP_API_KEY` / `VITE_AMAP_WEB_KEY` 时，中国大陆机厅列表、距离排序与高德 Web/App 跳转链接仍可用，但内嵌高德地图与大陆路线规划不可用；港澳台及海外地图默认使用 MapLibre + OpenFreeMap，无需额外 key 即可渲染底图与点位。后端同时会跳过内置高德 MCP server 的工具发现，避免启动时等待远端超时（显式设置 `MCP_SERVERS_DIR` 时仍按该目录加载）。

### 根目录常用命令

根目录 `package.json` 仅做跨平台脚本编排，**不是** pnpm workspace，前端依赖与 lockfile 仍独立保存在 `apps/web/`。

| 命令 | 说明 |
| --- | --- |
| `pnpm run bootstrap` | 检查 Python/Node/pnpm，安装根工具（锁定 Supabase CLI）、创建 `backend/.venv` 并安装前后端依赖，缺失时生成根目录 `.env` |
| `pnpm dev` | 同时启动 uvicorn（8000）与 Vite（5173），带日志前缀，等待 `/health` 就绪并打印访问地址，Ctrl+C 或任一退出时一起停止 |
| `pnpm run doctor` | 逐项检查依赖、数据文件、端口、密钥配置状态（不输出密钥值）与 `/health` |
| `pnpm run supabase:init` | 校验凭据、推送 `supabase/migrations/` 并导入公开数据集到云端 Supabase（支持 `--dry-run`、`--data-only`、`--shops-path`） |
| `pnpm run supabase:init:local` | 一键推送迁移并导入公开数据集到本地 Docker Supabase（无需云端账号，支持 `--start`、`--dry-run`） |
| `pnpm test` | 依次运行后端 `pytest` 与前端 `apps/web` 构建（Playwright E2E 在 `apps/web` 下执行 `pnpm run test:e2e`） |

## 详细配置、部署与数据导入

- **完整环境变量、语音输入、全球地图、插件与 MCP 配置**：见 [配置参考指南](docs/guidings/配置参考指南.md)
- **一键初始化 Supabase、Docker Compose、生产 Nginx 部署与公开数据导入脚本**：见 [部署与数据导入指南](docs/guidings/部署与数据导入指南.md)
- **全部公开文档索引**（中 / 英 / 日）：见 [Docs 总览](docs/README.md)

## 功能概览

- **Agent 对话**：支持机厅搜索、附近推荐、导航路线三类意图，异步派发与 SSE 实时事件流，详见 [会话运行生命周期与 SSE](docs/dev-details/会话运行生命周期与SSE.md)。
- **地图化结果**：中国大陆支持高德地图与路线卡片；港澳台及海外使用 MapLibre GL JS（OpenFreeMap）与 TomTom / Geoapify。
- **机厅浏览器**：支持全球国家/省市区级联筛选、游戏种类与跨语言别名筛选、距离/更新时间/机台数排序、门店详情与分享卡片。
- **会话管理与语音输入**：支持历史会话搜索（含拼音）、置顶、断线重连、URL 状态同步与 DeepSeek ASR 语音输入。
- **插件与工具系统**：通用 Agent 内核（`backend/app/agent/`）与业务插件（`backend/app/domain/arcade/`）解耦，支持内置工具、Agent Skills 与 MCP 工具投影（`mcp__*`）。
- **评测工作台**：`evaluate/` 提供禁网离线契约回归（`python -m evaluate check`）、AI 模型基准评测（`evaluate/benchmark/`，`python -m evaluate.benchmark run`）与后端性能压测基线（`evaluate/baseline/`，`python -m evaluate baseline`），详见 [evaluate/README.md](evaluate/README.md)。

## 技术栈

- **Backend**: Python 3.11+, FastAPI, Pydantic, httpx, FastMCP, PyAV
- **Frontend**: React 18, TypeScript, Vite, Zustand, Tailwind CSS, marked, DOMPurify
- **Maps**: 高德 Web JS / REST / MCP（中国大陆），MapLibre GL JS / OpenFreeMap / TomTom / Geoapify（港澳台及海外）
- **Data & Tests**: JSONL（默认内置公开数据集）或 Supabase（PostgreSQL + PostGIS + `pg_trgm`）；pytest, Playwright

## 目录结构

```text
datasets/arcades/                内置公开合并机厅数据集（7,543 家，MPL-2.0）与 manifest.json
backend/                         FastAPI 后端、Agent 运行时、插件与测试
  app/agent/                     业务无关 Agent 内核（runtime、插件协议、工具与 MCP 网关）
  app/domain/arcade/             机厅业务插件（工具、hooks、prompts/skills/agents/mcp_servers）
  app/services/                  应用服务与跨层 DTO 映射
  app/infra/                     基础设施（本地/Supabase 仓储、LLM、日志）
apps/web/                        React + Vite 前端与 Playwright E2E 测试
scripts/                         根编排脚本（dev/）、公开数据转换与 Supabase 同步脚本
supabase/migrations/             Supabase 数据库表、索引与 RPC 迁移
deploy/nginx/                    生产 Nginx 示例配置
docs/                            对外指南（guidings/）与工程细节（dev-details/），含 en/ja 翻译
evaluate/                        评测工作台（checks 离线契约 / benchmark AI 模型评测 / baseline 后端压测基线）
docker-compose.yml               Docker Compose 编排（自动只读挂载 ./datasets）
```

## API 概览

- `GET /health`：健康检查（最小公开存活探针；详细诊断见受限的 `GET /internal/health`）
- `GET /api/v1/openapi.json`：公开裁剪版 OpenAPI 契约（仅包含 `/health`、`/api/arcades*`、`/api/regions*` 与 `/api/v1/chat*`，不受 `ENABLE_API_DOCS` 关闭影响）
- `GET /robots.txt`、`GET /llms.txt`、`GET /agents.txt`：面向搜索引擎、LLM 与自动化 Agent 的公开爬虫策略与能力发现入口
- `GET /api/arcades` / `GET /api/arcades/{id}`：机厅列表（筛选/排序/分页）与详情
- `GET /api/regions/{countries,provinces,cities,counties}`：地区级联选项
- `POST /api/location/reverse-geocode`：浏览器坐标逆地理编码
- `GET /api/speech/config` / `POST /api/speech/transcriptions`：语音输入配置与转写
- `POST /api/chat` / `POST /api/chat/sessions`：同步对话与异步会话派发（返回 `session_id`、`run_id`）
- `GET /api/stream/{session_id}`：SSE 实时事件流（支持 `last_event_id` 断线重连）
- `GET/DELETE /api/chat/sessions/{session_id}`、`PUT /api/chat/sessions/{session_id}/pin`、`POST .../cancel`：会话管理与取消
- `GET /api/chat/sessions/{session_id}/export`：导出本人会话（`format=json` 默认，或 `format=markdown`；以附件下载返回，需有效客户端 Cookie）
- `POST /api/v1/chat`、`GET /api/v1/chat/sessions/{session_id}`、`GET .../runs/{run_id}/events`、`POST .../runs/{run_id}/cancel`：对外 Chat API v1（调用方通过 `Authorization: Bearer <deepseek-api-key>` 传入自己的 DeepSeek Key 中转 `deepseek-flash`，支持同步 JSON / SSE 语义流、Token 用量与幂等，详见 [对外 Chat API 调用指南](docs/guidings/对外ChatAPI调用指南.md)）

## 故障排查

- **一键自检**：先运行 `pnpm run doctor`，逐项排查依赖、数据文件、端口、密钥与 `/health`。
- **数据文件缺失**：确认 `ARCADE_DATA_JSONL` 指向有效文件（默认 `datasets/arcades/arcades.jsonl`），或改用 `ARCADE_DATA_SOURCE=supabase`。
- **会话重启后消失**：查看 `/health` 的 `session_store`；未配 Supabase 时默认走 `memory` 模式，配置 Supabase 并执行 `pnpm run supabase:init` 后可持久化。
- **Agent 回复 provider 错误**：检查 `.env` 中的 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` 与 `AGENT_PROVIDER_PROFILE`。
- **地图或路线不可用**：大陆检查 `VITE_AMAP_WEB_KEY`（Web JS key）与 `AMAP_API_KEY`（REST/MCP key）；境外检查 `TOMTOM_API_KEY` / `GEOAPIFY_API_KEY` 与 OpenFreeMap 网络；更多见 [配置参考指南](docs/guidings/配置参考指南.md)。

## License

本项目采用 MIT License，详见根目录 [LICENSE](LICENSE)。[`datasets/arcades/`](datasets/arcades/README.md) 下的数据文件以 Mozilla Public License 2.0 发布，详见该目录的 LICENSE。
