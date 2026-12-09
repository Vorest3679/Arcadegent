# Arcadegent

Arcadegent 是一个面向音游机厅检索、Agent 问答和路线建议的全栈应用。当前公开仓库保留应用运行、Agent 编排、地图渲染、数据采集脚本、部署相关代码和一份合并机厅数据集；抓取产物、运行缓存和生产密钥不随仓库公开。
注：数据源来自于全国音游地图 https://map.bemanicn.com/ 与 nearcade https://nearcade.cn/ （海外门店经 nearcade 收录自 Zenius -I- vanisher.com），合并数据集见 [datasets/arcades](datasets/arcades/README.md)。

QQ群：1091316877

## 功能概览

- Agent 对话：支持机厅搜索、附近推荐、导航路线三类意图，前端默认使用异步会话派发和 SSE 实时事件流。
- 实时过程展示：会话会推送 `session.started`、`subagent.changed`、`tool.*`、`navigation.route_ready`、`domain.arcade.results_ready`（候选机厅）、`assistant.token`、`assistant.completed` 等事件；每次派发对应一个 run，流中的 `run.state` 控制事件标记运行状态，详见 [会话运行生命周期与 SSE](docs/dev-details/会话运行生命周期与SSE.md)。
- 地图化结果：聊天路线和机厅浏览都能渲染高德地图点位、路线卡片，并提供 Web 高德查看和唤起高德导航链接。
- 机厅浏览器：支持机厅名称、地区级联、省市区筛选、只看有机台、更新时间/游戏种类数/指定游戏种类机台数排序、分页和门店详情。
- 会话管理：支持历史会话列表、按标题/预览/机厅 artifacts 搜索（含拼音）、详情加载、运行中重连和删除会话。
- 地理能力：支持浏览器定位缓存、高德逆地理编码、机厅坐标缓存、无坐标机厅的区域级地图回退。
- Agent 工具系统：内置 DB 查询、地理解析、路线规划、总结工具，同时支持启动时发现 MCP 工具并投影为 `mcp__*`。
- 评测工作台：`evaluate/` 提供离线契约回归和真实模型在线评测，硬约束判分与 LLM judge 质量判分分离，证据全量落盘。

## 技术栈

- Backend: Python 3.11+, FastAPI, Pydantic, httpx, FastMCP
- Frontend: React 18, TypeScript, Vite, Zustand, marked, DOMPurify
- Map: 高德 Web JS API, 高德 REST API, 高德 MCP endpoint
- Tests: pytest, Playwright

## 目录结构

```text
backend/                         FastAPI 后端、Agent 运行时、工具系统和测试
backend/app/agent/              通用 agent 层：runtime、插件协议、工具注册与 MCP 网关
backend/app/agent_host/         宿主适配：LLM 配置与 provider profile
backend/app/domain/arcade/      机厅领域：工具、生命周期钩子、agent 定义与资源
backend/app/domain/arcade/resources/  prompts、skills、agent YAML、tool policies、MCP servers
apps/web/                        React + Vite 前端
apps/web/src/components/map/     高德地图、路线卡片和地图操作组件
apps/web/tests/e2e/              Playwright 端到端测试
deploy/nginx/                    生产 Nginx 示例配置
docs/guidings/                   对外指南文档
docs/dev-details/                对外开发细节文档
evaluate/                        评测工作台：离线契约回归、在线模型评测、判分与报告
evaluate/checks/                 禁网的确定性契约测试
evaluate/datasets/public/        公开 benchmark 用例与来源清单
scripts/                         数据采集、ETL、Supabase 同步和素材补全脚本
docker-compose.yml               本地或服务器 compose 编排
```

`data/`、运行缓存、计划/issue 归档、数据库迁移草案和真实环境变量按敏感资料处理，不随公开仓库发布。需要本地运行完整数据链路时，可以使用 `scripts/` 自行抓取并生成兼容 JSONL 数据源，或配置后端可访问的数据库。

## 文档入口

[Docs 总览](docs/README.md) 按使用指南和工程细节分类列出公开文档。实施计划和评测报告留在本地归档，不进入公开文档入口。

## 环境要求

- Python `>=3.11`
- Node.js `>=22`（前端 `cn` 依赖与 CI/Docker 的版本一致）
- pnpm `10.33.0`（版本固定在 `apps/web/package.json`；安装方式见 [pnpm 官方说明](https://pnpm.io/installation)）

仓库根目录没有统一的前端 workspace `package.json`，前端命令需要在 `apps/web/` 下执行。

## 快速开始

以下命令默认从仓库根目录 `Arcadegent/` 开始。

### 1. 安装后端依赖

macOS / Linux:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cd ..
```

Windows PowerShell:

```powershell
cd backend
py -3 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cd ..
```

### 2. 安装前端依赖

前端依赖使用 pnpm 管理。请确认 `pnpm --version` 显示 `10.33.0`。

```bash
cd apps/web
pnpm install --frozen-lockfile
cd ../..
```

### 3. 配置后端环境变量

后端启动时会自动读取仓库根目录下的 `.env`。建议从示例文件复制：

macOS / Linux:

```bash
cp backend/.env.example .env
```

Windows PowerShell:

```powershell
Copy-Item backend/.env.example .env
```

常用配置如下：

```dotenv
APP_ENV=dev
LOG_LEVEL=INFO
HOST=0.0.0.0
PORT=8000
CORS_ALLOW_ORIGINS=http://localhost:5173,http://127.0.0.1:5173

ARCADE_DATA_SOURCE=jsonl
ARCADE_DATA_JSONL=data/local/arcades.jsonl
SUPABASE_URL=
SUPABASE_ANON_KEY=
SUPABASE_SERVICE_ROLE_KEY=
SUPABASE_TIMEOUT_SECONDS=8

LLM_API_KEY=
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
LLM_TIMEOUT_SECONDS=20
LLM_TEMPERATURE=0.2
LLM_MAX_TOKENS=500
LLM_STREAM=false

# 语音输入：默认复用 DeepSeek 聊天 key 调用 ASR；音频不落盘。
ASR_ENABLED=true
ASR_API_KEY=
ASR_BASE_URL=https://api.deepseek.com
ASR_TIMEOUT_SECONDS=60
ASR_MAX_AUDIO_BYTES=8388608
ASR_MAX_DURATION_SECONDS=120
ASR_REQUESTS_PER_MINUTE=15

AGENT_MAX_STEPS=20
AGENT_CONTEXT_WINDOW=24
AGENT_PROVIDER_PROFILE=default
# AGENT_PLUGINS_FILE=backend/plugins.yaml

# MCP_SERVERS_DIR=backend/app/domain/arcade/resources/mcp_servers
MCP_DEFAULT_TIMEOUT_SECONDS=10

AMAP_API_KEY=
AMAP_BASE_URL=https://restapi.amap.com
AMAP_TIMEOUT_SECONDS=8

# 全球路线/逆地理编码/地标检索；免费层均不要求信用卡。
GLOBAL_ROUTE_PROVIDER=auto
GLOBAL_REVERSE_GEOCODER=auto
GLOBAL_PLACE_GEOCODER=auto
TOMTOM_API_KEY=
TOMTOM_BASE_URL=https://api.tomtom.com
GEOAPIFY_API_KEY=
GEOAPIFY_BASE_URL=https://api.geoapify.com
GLOBAL_MAP_TIMEOUT_SECONDS=8
REVERSE_GEOCODE_CACHE_SECONDS=600
REVERSE_GEOCODE_GRID_DEGREES=0.001

ARCADE_GEO_CACHE_PATH=data/runtime/arcade_geo_cache.json
ARCADE_GEO_SYNC_LIMIT=8
ARCADE_GEO_MAX_WORKERS=4
ARCADE_GEO_REQUEST_TIMEOUT_SECONDS=1.2
```

说明：

- `ARCADE_DATA_SOURCE` 可选 `jsonl` 或 `supabase`，默认 `jsonl`。
- `ARCADE_DATA_JSONL` 是 JSONL 模式读取的机厅数据源；公开仓库不包含真实数据，请指向你本地准备的兼容文件。
- `ARCADE_DATA_SOURCE=supabase` 时必须配置 `SUPABASE_URL`，以及 `SUPABASE_ANON_KEY` 或 `SUPABASE_SERVICE_ROLE_KEY`。缺少配置会启动失败，不会静默回退 JSONL。
- 聊天会话（`chat_sessions`）现在持久化到 Supabase，后端启动时必须配置 `SUPABASE_URL` 和 `SUPABASE_SERVICE_ROLE_KEY`；该 key 不要暴露给浏览器端。
- `LLM_API_KEY` 为空时服务可以启动，机厅列表接口也可使用，但 Agent 对话不会产生有意义的模型编排结果。API Key需要使用兼容OpenAI的接口，建议使用DeepSeek的API。
- 语音输入后端调用 DeepSeek ASR（`POST /v1/tools/asr`）。`ASR_API_KEY` 留空且 `LLM_BASE_URL`、`ASR_BASE_URL` 的主机都属于 `deepseek.com` 时自动复用 `LLM_API_KEY`；自定义 ASR 代理或其他厂商的 key 不会被转发。浏览器通过输入框右侧的麦克风按钮切换文字/语音输入；语音模式下按住“按住说话”按钮或空格录音，浏览器以 WebM/Opus（Safari 为 MP4/AAC）录制并上传，后端用 PyAV 解码为 16 kHz 单声道 WAV 后转发 ASR，识别结果回填输入框并自动切回文字输入、不自动发送；浏览器不支持 MediaRecorder 或非安全上下文时，麦克风按钮以禁用浅色显示。音频在内存中解码与转码，不写入应用存储。DeepSeek ASR 当前不支持流式输出和原生热词，单次音频上限 120 秒 / 8 MiB。未配置 key 或 `ASR_ENABLED=false` 时前端不显示语音按钮。语音接口默认每来源 IP 每分钟 15 次（`ASR_REQUESTS_PER_MINUTE` 必须不小于 1）；通过代理部署时与聊天接口一样需要正确设置 `FORWARDED_ALLOW_IPS`，否则所有用户会共享代理 IP 的额度。
- `ARCADE_GEO_CACHE_PATH` 会写入 `data/runtime/`，目录不存在时会自动创建。旧的 `data/runtime/chat_sessions.json` 可通过 `scripts/migrate_chat_sessions_to_supabase.py` 导入到 Supabase。
- `AMAP_API_KEY` 用于高德 REST 路线、逆地理编码和后端地理缓存；高德 Web JS API 的浏览器 key 需要单独配在前端。
- 中国大陆继续使用高德。港澳台及海外路线默认 `TomTom`（Routing 免费额度当前为每月 20K，不绑卡），地标/车站检索默认 `Geoapify`（免费 3,000 credits/天），逆地理编码默认 `TomTom`、失败回退 `Geoapify`。`GLOBAL_ROUTE_PROVIDER` / `GLOBAL_REVERSE_GEOCODER` / `GLOBAL_PLACE_GEOCODER` 可显式切换；`auto` 会优先选择已配置 key 的提供方。`TOMTOM_API_KEY`、`GEOAPIFY_API_KEY` 只允许放在后端 `.env` 或 `plugins.yaml` 占位符中，不能写进 `VITE_*`。
- 前端境外底图使用 MapLibre GL JS + OpenFreeMap。开发环境默认直连 `https://tiles.openfreemap.org/styles/liberty`；Docker 构建默认 `VITE_GLOBAL_MAP_STYLE_URL=/map-tiles/styles/liberty`，由 Nginx 缓存反代 `/map-tiles/`（见 `apps/web/nginx.conf` 与 `deploy/nginx/arcadegent.conf.example`）。OpenFreeMap 需要显示 OpenStreetMap/OpenMapTiles 署名，MapLibre 会自动添加。
- 插件启用列表与插件配置默认读取 `backend/plugins.yaml`，可用 `AGENT_PLUGINS_FILE` 覆盖（相对路径在仓库根或 `backend/` 下运行都能找到）。`core` 与 `arcade` 都是必需插件，禁用会启动失败。路线工具的高德配置来自该文件的 `amap` 段，全球路线/地理编码配置来自 `global_map` 段；密钥只能写成 `${VAR}` 或 `${VAR:-}`，不能带字面默认值。逆地理编码与地理缓存仍直接读取对应环境变量。

### 4. 配置 MCP

默认扫描 `backend/app/domain/arcade/resources/mcp_servers/*.json`；可用 `MCP_SERVERS_DIR` 指向其他目录（相对路径以 `backend/plugins.yaml` 所在目录为基准）。当前内置高德配置如下：

```json
{
  "transport": "streamable-http",
  "url": "https://mcp.amap.com/mcp?key=${config.amap.api_key}"
}
```

文件名会成为 server name，例如 `amap.json` 会注册为 `amap`，远端工具会投影成类似 `mcp__amap__maps_direction_walking` 的本地工具名。

如果第三方 MCP 工具命名发生变化，可以在同一个 JSON 里显式指定路线工具：

```json
{
  "transport": "streamable-http",
  "url": "https://mcp.amap.com/mcp?key=${AMAP_API_KEY}",
  "route_tool_name": "maps_direction_walking"
}
```

也支持标准 MCP config fragment：

```json
{
  "mcpServers": {
    "fetch": {
      "transport": "sse",
      "url": "https://example.com/mcp"
    }
  }
}
```

### 5. 启动后端

macOS / Linux:

```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000 --access-log
```

Windows PowerShell:

```powershell
cd backend
.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000 --access-log
```

启动后可访问：

- Health: `http://localhost:8000/health`
- Swagger: `http://localhost:8000/docs`

`/health` 会返回数据加载状态、tool provider 状态和 MCP discovery 状态。高德 MCP 问题优先看 `mcp.servers.amap.available_tools`、`selected_route_tool` 和 `last_error`。

### 6. 配置并启动前端

复制前端环境变量：

macOS / Linux:

```bash
cp apps/web/.env.example apps/web/.env.local
```

Windows PowerShell:

```powershell
Copy-Item apps/web/.env.example apps/web/.env.local
```

`apps/web/.env.local`：

```dotenv
VITE_API_BASE=http://127.0.0.1:8000
VITE_AMAP_WEB_KEY=
VITE_AMAP_SECURITY_JS_CODE=
VITE_AMAP_URI_SRC=arcadegent_web
VITE_GLOBAL_MAP_STYLE_URL=
```

注意：`VITE_AMAP_WEB_KEY` 必须是高德 Web JS API 可用的浏览器 key，不能直接复用只给 REST / MCP 用的 key，否则页面会报 `USERKEY_PLAT_NOMATCH` 或类似鉴权错误。`VITE_GLOBAL_MAP_STYLE_URL` 留空时境外底图直连 OpenFreeMap；Docker 构建默认 `/map-tiles/styles/liberty`。

启动：

```bash
cd apps/web
pnpm run dev
```

打开：

- Chat: `http://localhost:5173`
- Arcade Explorer: `http://localhost:5173/arcades`

## Docker 启动

Docker 方式会启动两个容器：

- `backend`：FastAPI 服务，容器内端口 `8000`
- `web`：Nginx 托管前端静态产物，并把 `/api/*`、`/api/stream/*`、`/health` 反代到后端

### 1. 安装并启动 Docker

macOS / Windows 本地开发推荐安装 Docker Desktop。安装后需要先启动 Docker Desktop，再运行 compose 命令；只安装 Docker CLI 但 daemon 没启动时，会看到类似错误：

```text
Cannot connect to the Docker daemon at unix:///Users/xxx/.docker/run/docker.sock. Is the docker daemon running?
```

macOS 可用：

```bash
open -a Docker
docker version
```

Windows PowerShell 可用：

```powershell
Start-Process "Docker Desktop"
docker version
```

`docker version` 同时显示 `Client` 和 `Server` 信息，才说明 Docker daemon 已经可用。如果只显示 `Client` 后报 `Cannot connect to the Docker daemon`，请等待 Docker Desktop 完全启动，或在 Docker Desktop 里切到 Linux containers。

Linux / 阿里云服务器可安装 Docker Engine 和 Compose plugin：

```bash
docker version
docker compose version
```

### 2. 准备环境变量

首次启动前先准备根目录 `.env`：

macOS / Linux:

```bash
cp backend/.env.example .env
```

Windows PowerShell:

```powershell
Copy-Item backend/.env.example .env
```

如果需要内嵌高德地图，把浏览器侧 key 放到根目录 `.env`。这些 `VITE_*` 变量会在前端镜像构建时写入静态包，修改后需要重新 build：

```dotenv
VITE_AMAP_WEB_KEY=
VITE_AMAP_SECURITY_JS_CODE=
VITE_AMAP_URI_SRC=arcadegent_web
VITE_GLOBAL_MAP_STYLE_URL=/map-tiles/styles/liberty
```

真实数据和运行缓存仍放在宿主机 `data/` 目录。该目录会挂载到后端容器内的 `/app/data`，但不会进入镜像。

### 3. 启动

启动：

```bash
docker compose up --build
```

后台启动：

```bash
docker compose up -d --build
```

打开：

- Web: `http://localhost:8080`
- Health: `http://localhost:8080/health`
- Backend Swagger: `http://localhost:8000/docs`

默认端口只绑定到宿主机 `127.0.0.1`，便于后续由宿主机 Nginx 统一对外反代。如需临时从局域网访问，可以启动时覆盖绑定地址：

macOS / Linux:

```bash
WEB_BIND=0.0.0.0 BACKEND_BIND=0.0.0.0 docker compose up --build
```

Windows PowerShell:

```powershell
$env:WEB_BIND="0.0.0.0"
$env:BACKEND_BIND="0.0.0.0"
docker compose up --build
```

Windows CMD:

```bat
set WEB_BIND=0.0.0.0
set BACKEND_BIND=0.0.0.0
docker compose up --build
```

### 4. 常用命令

```bash
docker compose ps
docker compose logs -f backend
docker compose logs -f web
docker compose down
```

如果 Windows / macOS 首次构建时拉取基础镜像较慢，可以先确认 Docker Desktop 已登录并能访问 Docker Hub；也可以配置镜像加速器后再执行 `docker compose up --build`。

## 服务器部署提示

推荐的迁移形态是：Docker Compose 在服务器本机启动前后端，宿主机 Nginx 对外监听 `80/443`，并把 API、SSE 和静态页面分别反代到本机端口。

浏览器定位在公网域名下要求 HTTPS 安全上下文；`localhost` 是开发例外。线上如果只用 `http://` 访问，浏览器通常不会弹出定位授权框，前端也就不会把 `client_location` 注入会话。请给域名配置 TLS 证书，并让 80 端口跳转到 443。部署示例里的 `Permissions-Policy: geolocation=(self)` 用于明确允许本站调用定位能力。

1. 在服务器安装 Docker、Docker Compose plugin 和 Nginx。
2. 上传代码、根目录 `.env`，以及私有数据目录；如果使用数据库读模型，则确认 `.env` 中数据库变量可用。
3. 在项目根目录执行 `docker compose up -d --build`。
4. 参考 `deploy/nginx/arcadegent.conf.example` 配置站点，把 `server_name example.com` 改成实际域名。
5. 执行 `sudo nginx -t && sudo systemctl reload nginx`。
6. 安全组只需要开放 `80/443`；`8000/8080` 默认只监听 `127.0.0.1`，无需对公网开放。

SSE 事件流依赖长连接，Nginx 配置里 `/api/stream/` 已关闭 buffering，并把 `proxy_read_timeout` 调高；如果再接一层负载均衡，也要保留同样的长连接设置。

聊天入口要求非空 `client_id`，同一 client ID 或同一来源 IP 在 30 秒内只能发起一次聊天，超限返回 `429` 和 `Retry-After`。通过代理部署时，须将后端实际看到的可信代理 IP/CIDR 配置到 `FORWARDED_ALLOW_IPS`（Compose 已透传）；否则所有用户会共用代理 IP 的额度。不要配置为 `*`。当前限流为进程内计数，多 worker/多实例需改用共享存储。代理和验证细节见[会话运行生命周期与 SSE](docs/dev-details/会话运行生命周期与SSE.md#聊天请求限流)。

## API 概览

- `GET /health`：健康检查、数据加载状态、tool provider 和 MCP discovery 状态
- `GET /api/arcades`：机厅列表、筛选、排序和分页
- `GET /api/arcades/{id}`：机厅详情（合并目录的全局唯一整数 ID）
- `GET /api/regions/provinces`：省份列表
- `GET /api/regions/cities`：城市列表，参数 `province_code`
- `GET /api/regions/counties`：区县列表，参数 `city_code`
- `POST /api/location/reverse-geocode`：浏览器坐标逆地理编码
- `POST /api/chat`：同步 Agent 对话入口
- `POST /api/chat/sessions`：异步派发 Agent 会话，返回 `session_id` 与 `run_id`，前端默认使用
- `POST /api/chat/sessions/{session_id}/runs/{run_id}/cancel`：取消会话中指定的 run
- `GET /api/stream/{session_id}`：SSE 实时事件流，必填 `run_id`，支持 `last_event_id` 和 `Last-Event-ID`；帧名固定为 `message`，业务事件名在 JSON 外壳的 `event` 字段
- `GET /api/chat/sessions`：历史会话列表（摘要含 `artifact_shops`，供按机厅中文名/拼音搜索）
- `GET /api/chat/sessions/{session_id}`：会话详情、历史 turns、地图 artifacts
- `DELETE /api/chat/sessions/{session_id}`：删除会话

## Agent 运行时

Agent 配置分为几层：

- Subagent 定义：`backend/app/domain/arcade/resources/agents/*.yaml`（YAML 覆盖 `profiles.py` 中的代码默认值）
- Provider profile：`backend/app/agent_host/provider_profiles.yaml`
- Prompt：`backend/app/domain/arcade/resources/prompts/*.md`
- Skill：`backend/app/domain/arcade/resources/skills/*/SKILL.md`
- Skill 配置：`backend/plugins.yaml` 中 `core.config.skills`（禁用项、agent 白名单和读取上限；技能目录由插件资源声明）
- 插件配置：`backend/plugins.yaml`（启用列表与安装顺序、各插件配置值；密钥用环境变量占位符）
- 通用工具 manifest：`backend/app/agent/tools/builtin/tools_manifest.json`（`invoke_worker`、`list_skills`、`read_skill`，由 `CorePlugin` 提供）
- 机厅业务工具：`backend/app/domain/arcade/tools/`（定义 JSON 在 `schemas/`，由 `ArcadePlugin` 提供）
- MCP server 配置：`backend/app/domain/arcade/resources/mcp_servers/*.json`

Skill 使用标准 Agent Skills 格式，通过目录自动发现，正文和引用文本按需加载。新增技能无需修改注册代码，配置与迁移说明见 [Agent Skills 指南](docs/guidings/技能配置与扩展指南.md)。

当前主流程是 `main_agent` 识别意图并调度 worker。`search_worker` 负责机厅查询，`navigation_worker` 负责目标解析和路线规划，最终再由 summary 流程生成用户可见回复。

路线规划优先尝试可用的高德 MCP 路线工具；不可用时使用内置 `route_plan_tool` 请求高德 REST 路线 API。两者都不可用时工具调用以失败告终，不再生成离线直线估算，避免把不可验证的路线展示给用户。

## 评测与回归

`evaluate/` 是独立的评测工作台，与应用运行配置隔离：密钥只从 `evaluate/.env` 或 `EVAL_*` 环境变量读取，不加载根目录 `.env`，也不修改生产配置。

- 离线契约回归：`python -m evaluate check` 运行禁网的 pytest 契约套件，输出 JUnit / JSON / Markdown 证据。这些是确定性检查，不产生模型排名。
- 在线评测：`python -m evaluate run` 用真实模型在冻结机厅数据上执行 benchmark case，按 model profile 并发、profile 内串行，全量记录请求、事件与会话快照；硬约束判分（工具证据、门店 ID、路线来源等）与 LLM judge 质量判分分离，报告包含加权完整通过得分、耗时与成本图表。
- 其他子命令：`validate` 校验配置、`compatibility` 冒烟工具调用契约、`grade` 对已有运行重跑 judge、`review export/import` 人工质量复核、`compare` 按 profile/case/repeat 配对比较两次运行、`init-env` 生成配置模板。

配置项、判分口径和数据集说明见 [evaluate/README.md](evaluate/README.md) 与 [evaluate/ONLINE.md](evaluate/ONLINE.md)。

## 数据说明

仓库在 [`datasets/arcades/`](datasets/arcades/README.md) 公开一份合并后的机厅数据集：由 BEMANICN 全国音游地图与 [nearcade](https://github.com/Naptie/nearcade) 种子快照合并并脱敏，覆盖国内外 7,500 余家门店，nearcade 衍生部分以 MPL-2.0 提供。使用时请保留其中列出的来源署名。除此之外，抓取产物、运行缓存和生产数据库迁移不随仓库公开。后端只要求运行时提供兼容的数据源：

- JSONL 模式：设置 `ARCADE_DATA_SOURCE=jsonl`，并让 `ARCADE_DATA_JSONL` 指向本地 JSONL 文件。公开数据集是脱敏的发布格式，后端加载用的完整字段版本由下文“合并 nearcade 种子快照”一节的脚本生成到私有目录。
- 数据库模式：设置 `ARCADE_DATA_SOURCE=supabase`，并配置对应数据库连接变量。
- Docker 模式：宿主机 `data/` 会挂载到后端容器的 `/app/data`，适合放置本地私有 JSONL 和运行缓存。

所有密钥只写入本机 `.env` 或部署环境变量，不提交到仓库。

## 数据采集脚本

`scripts/` 目录提供从全国音游地图公开页面采集机厅数据、规范化为应用读模型、以及可选同步到 Supabase 的脚本。脚本会把输出写入 `data/` 下的本地产物目录，这些产物默认不提交到仓库。

### 1. 抓取原始数据

```bash
python scripts/scrape_bemanicn.py
```

常用调试参数：

```bash
python scripts/scrape_bemanicn.py --max-shops 30
python scripts/scrape_bemanicn.py --province-code 310000000000 --workers 4
```

默认输出目录为 `data/raw/bemanicn/`，主要产物包括：

- `province_index.json`
- `shops_seed.jsonl`
- `shops_detail_raw.jsonl`
- `shops_detail_props.jsonl`
- `shops_detail.jsonl`
- `run_summary.json`

### 2. 规范化 ETL 产物

```bash
python scripts/etl/ingest_arcades.py \
  --input data/raw/bemanicn/shops_detail.jsonl \
  --run-summary data/raw/bemanicn/run_summary.json \
  --output-dir data/processed/bemanicn \
  --sqlite-path data/processed/arcadegent.db
```

ETL 会输出 `arcade_shops.jsonl`、`arcade_titles.jsonl`、`bad_rows.jsonl`、`qa_report.json` 和 `ingest_run.json`。如果本地只使用 JSONL 读模型，可以将后端环境变量指向规范化后的机厅文件：

```dotenv
ARCADE_DATA_SOURCE=jsonl
ARCADE_DATA_JSONL=data/processed/bemanicn/arcade_shops.jsonl
```

### 2b. 合并 nearcade 种子快照（可选）

[nearcade](https://github.com/Naptie/nearcade) 在 `data/seed/` 发布了全球门店的脱敏快照（MPL-2.0）。下载固定提交的 `shops.json` 与 `regions.json` 后，可以把它与上一步的 BEMANICN 数据合并，同时生成后端读模型和公开数据集：

```bash
python scripts/etl/merge_arcade_sources.py \
  --bemanicn data/raw/bemanicn/shops_detail.jsonl \
  --nearcade-shops <下载目录>/shops.json \
  --nearcade-regions <下载目录>/regions.json \
  --seed-commit <nearcade 提交哈希> \
  --runtime-output data/processed/merged/arcade_shops.jsonl \
  --dataset-dir datasets/arcades \
  --report data/processed/merged/qa_report.json
```

两条记录只有在 `nearcade_id = 10000 + bemanicn_id` 且创建时间一致时才合并，其余各自保留。合并产物为每家门店分配一个全局唯一的整数 `id`：有 BEMANICN 记录的门店沿用原编号，仅 nearcade 门店使用 `10000000 + nearcade_id`；上游 `source_id` 只在合并时使用，输出只保留顶层 `source`，不再保留逐行来源链接。详情接口为 `GET /api/arcades/{id}`。把 `ARCADE_DATA_JSONL` 指向 `--runtime-output` 产物即可加载合并数据。字段与规则见 [datasets/arcades/README.md](datasets/arcades/README.md)。

合并数据可以继续只走 JSONL 模式，也可以先应用 Supabase 合并目录迁移再导入。

### 3. 可选同步到 Supabase

先在目标项目应用迁移；现有单源记录会保留，`catalog_id` 自动回填为原 `source_id`：

```bash
supabase db push --linked
```

确认 `.env` 中已经配置 `SUPABASE_URL` 和 `SUPABASE_SERVICE_ROLE_KEY` 后，先预览小批量 payload，再去掉 `--dry-run` 写入少量样本验证新字段：

```bash
# 预览
python -m scripts.etl.sync_supabase \
  --merged \
  --shops-path data/processed/merged/arcade_shops.jsonl \
  --shop-ids 1,2,10000002,10000012 \
  --skip-geo-cache \
  --batch-id merged-preview-$(date +%Y%m%dT%H%M%S) \
  --dry-run

# 写入
python -m scripts.etl.sync_supabase \
  --merged \
  --shops-path data/processed/merged/arcade_shops.jsonl \
  --shop-ids 1,2,10000002,10000012 \
  --skip-geo-cache \
  --batch-id merged-preview-$(date +%Y%m%dT%H%M%S)
```

`--merged` 会从合并 JSONL 生成 `arcade_shops` 与 `arcade_titles` 行：`catalog_id` 使用统一 `id`，`source_id` 从编号规则还原，只用于和标题表连接。小批量确认后，全量导入为：

```bash
python -m scripts.etl.sync_supabase \
  --merged \
  --shops-path data/processed/merged/arcade_shops.jsonl \
  --skip-geo-cache \
  --batch-id merged-full-$(date +%Y%m%dT%H%M%S)
```

`sync_supabase.py` 通过 Supabase PostgREST 写入 `arcade_shops`、`arcade_titles` 和 `ingest_runs`；`--shop-ids`/`--limit` 只用于分批验证。`SUPABASE_SERVICE_ROLE_KEY` 只允许在后端或本地脚本环境使用，不要写入前端环境变量或提交到仓库。

### 4. 可选补全游戏种类图标

如需下载游戏种类标题图标并把本地文件字段合并回 JSON / JSONL，可使用：

```bash
python scripts/add_title_icons.py \
  --input data/processed/bemanicn/arcade_titles.jsonl \
  --output data/processed/bemanicn/arcade_titles.icons.jsonl
```

图标默认写入 `data/assets/bemanicn/titles/`，也属于本地生成产物，不随仓库公开。

## 常用开发命令

后端测试（从仓库根目录运行）：

```bash
python -m pytest -q
```

MCP 用例依赖 FastMCP；未安装时这些用例会自动跳过，不会中断其余测试。CI 设置 `ARCADEGENT_REQUIRE_MCP=1`，缺少该依赖时会直接失败。

前端开发：

```bash
cd apps/web
pnpm run dev
```

前端打包：

```bash
cd apps/web
pnpm run build
```

前端 E2E：

```bash
cd apps/web
pnpm run test:e2e
```

## License

本项目采用 MIT License，详见根目录 [LICENSE](LICENSE)。[`datasets/arcades/`](datasets/arcades/README.md) 下的数据文件例外，以 Mozilla Public License 2.0 发布，见该目录的 LICENSE。项目中的第三方依赖、地图服务、数据源及本地评测数据可能适用各自的许可或使用条款。

## 故障排查

- 后端启动但无数据：检查 `ARCADE_DATA_JSONL` 是否存在，或访问 `/health` 看 `store` 状态。
- Agent 回复 provider 错误：检查 `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` 和 `AGENT_PROVIDER_PROFILE`。
- 高德 MCP 没有路线：访问 `/health`，查看 `mcp.servers.amap.available_tools`、`selected_route_tool`、`last_error`，必要时配置 `route_tool_name`。
- 浏览器不弹定位授权：确认线上页面是 `https://` 打开，外层 Nginx 或 CDN 没有设置禁止定位的 `Permissions-Policy`，并在浏览器地址栏站点设置里清除旧的定位拒绝记录。
- 前端地图不可用：大陆地图检查 `VITE_AMAP_WEB_KEY` 是否是 Web JS API key，必要时配置 `VITE_AMAP_SECURITY_JS_CODE`；境外地图检查 `VITE_GLOBAL_MAP_STYLE_URL`、`/map-tiles/` 反代和 OpenFreeMap 网络。
- 路线不可用或报错：大陆通常是高德 MCP 和 REST 都不可用，检查 `AMAP_API_KEY`、额度、网络和 `/health`；境外检查 `TOMTOM_API_KEY` / `GEOAPIFY_API_KEY` 与 `GLOBAL_*_PROVIDER` 配置。
- 境外地点被误判为大陆或坐标偏移：检查 `country_code`、`province_code`（71/81/82）以及 `lib/map/region.ts` 的边界数据；港澳 GCJ-02 门店应在后端派生 WGS-84。
- 前端跨域错误：确认 `.env` 里的 `CORS_ALLOW_ORIGINS` 包含当前 Vite 地址。

## 当前限制

- 线上级认证、多用户隔离和权限管理尚未接入。
- 公开仓库不附带真实数据集；本地体验完整检索能力需要自行准备兼容数据源。
- MCP discovery 依赖第三方服务返回的 tool schema，远端命名变化时可能需要手动指定 `route_tool_name`。
- 没有高德 Web JS key 时，前端仍可列表检索并生成高德跳转 URI，但内嵌地图不可用。
