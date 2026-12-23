# 评测工作台（`evaluate/`）

`evaluate/` 是 Arcadegent 的多元化评测与基线工作台，按职责分为三个子模块：

| 目录 | 职责 | 常用入口 |
| --- | --- | --- |
| [`evaluate/benchmark/`](benchmark/ONLINE.md) | **AI 模型基准评测**：多模型在线执行、token/费用核算、硬约束与 LLM Judge 质量判分、开发集构建与人工复核 | `python -m evaluate.benchmark validate \| compatibility \| run`（兼容 `python -m evaluate validate \| run`） |
| [`evaluate/baseline/`](baseline/README.md) | **后端性能与健壮性压测基线**：非 Agent HTTP / SSE / 仓储 / 限流路径的 20 QPS 压测、阶梯升压、线程池饱和探测与 Mock PostgREST 上游 | `python -m evaluate baseline --suite jsonl \| supabase ...`（或 `python -m evaluate.baseline ...`） |
| `evaluate/checks/` | **离线确定性回归与评测框架自测**：禁网运行双协议工具往返、runtime 证据、技能与评测组件单元测试（已收录于根 `pytest.ini` 与公开 CI） | `python -m evaluate check --suite contracts \| backend` |

每次运行产物默认写入 `evaluate/reports/<run_id>/`（已被 `.gitignore` 忽略），重大基线报告另归档至 `data/report/`。

---

## 1. AI 模型基准评测（`evaluate/benchmark`）

完整配置与操作说明见 [benchmark/ONLINE.md](benchmark/ONLINE.md)。环境配置模板位于 `evaluate/benchmark/.env.example`（向后兼容已有的本地 `evaluate/.env`）。从项目根目录运行：

```bash
evaluate/.venv/bin/python -m evaluate.benchmark validate
evaluate/.venv/bin/python -m evaluate.benchmark compatibility
evaluate/.venv/bin/python -m evaluate.benchmark run
```

密钥与环境均不提交 Git；其他机器请按在线说明安装 Python 3.11+ 依赖。

## 2. 后端性能压测基线（`evaluate/baseline`）

覆盖 2 vCPU / 1 GB RAM 容器下的 JSONL + Memory 与 Supabase 同步 IO / SSE 压测矩阵，完整命令与说明见 [baseline/README.md](baseline/README.md)：

```bash
backend/.venv/bin/python -m evaluate baseline --suite jsonl --base-url http://127.0.0.1:18000
backend/.venv/bin/python -m evaluate.baseline.mock_upstream 18081
backend/.venv/bin/python -m evaluate baseline --suite supabase --base-url http://127.0.0.1:18001 --mock-url http://127.0.0.1:18081
```

## 3. 确定性契约测试（`evaluate/checks`）

离线回归入口与证据输出的公开架构说明见 [评测工作台架构与实现说明](../docs/dev-details/评测工作台架构与实现.md)。实现复用生产 `ProviderAdapter`、`ReactRuntime`、JSONL 查询仓库和在线路线工具。合成数据不对应真实商户，不使用生产数据或模型密钥。

需要 Python 3.11+ 和后端 dev 依赖。从项目根目录执行：

```bash
python -m pip install -e './backend[dev]'
python -m evaluate check --suite contracts
python -m evaluate check --suite backend
python -m evaluate check --suite contracts -k native_tool_round_trip
```

`contracts` 运行本模块的确定性检查，自动阻止 socket 外连。`backend` 额外运行现有后端单元与集成测试，其中 MCP 使用本地 fixture 进程。项目根 `pytest.ini` 已收录 `evaluate/checks`。

每次运行创建独立 `evaluate/reports/<run_id>/`，含 `junit.xml`、`pytest.log`、`summary.json` 和 `summary.md`。`--output` 可指定新目录，相对路径相对于项目根目录；已存在目录禁止覆盖。退出码保留 pytest 语义：失败、收集错误或未选中测试均非零。跳过项独立统计，并使报告 `complete=false`。报告保留 Git SHA、已跟踪代码变更 hash、测试与 fixture 文件 hash、Python 版本和逐例耗时。

浏览器沿用前端 Playwright 安装和 pnpm 锁文件，不新增 Node workspace。前端固定使用 `pnpm 10.33.0`，版本写在 `apps/web/package.json` 的 `packageManager` 字段；安装方式见 [pnpm 官方说明](https://pnpm.io/installation)：

```bash
pnpm --dir apps/web install --frozen-lockfile
pnpm --dir apps/web test:e2e
```

首次使用需执行 `pnpm --dir apps/web exec playwright install chromium`。浏览器使用模拟地图 SDK、SSE 和 HTTP fixture；未知 `/api/` 请求会使测试失败。测试失败 trace 位于 `apps/web/test-results/`。

`.github/workflows/ci.yml` 在公开 CI 中运行后端测试（含 `evaluate/checks`），设置 `ARCADEGENT_PUBLIC_CI=1` 跳过依赖私有数据的用例；不需要模型或地图密钥。

### 覆盖范围

| 检查 | 证据与断言 |
| --- | --- |
| 双协议工具往返 | MockTransport 接收真实 adapter 请求；检查第二次请求的原生 call ID、工具结果、推理字段与完整历史 |
| 服务商错误与截断 | 401/429/503、HTML、空对象、数组、超时；结构化失败、无协议偷换、无密钥泄漏；截断保留 usage |
| 工具准备失败 | 未知工具、prepare 异常、非法 JSON；started/failed 配对，保留原始参数与 hydration 证据 |
| Token 与持久化 | 主 Agent/worker 按请求记账；cached/reasoning 不叠加到 input/output；缺失 usage 不伪造为零；序列化保存错误证据 |
| 冻结领域 oracle | 底层存储的 14 项确定性检索契约；在线开发集另有 38 个口语化业务 case |
| 路线工具 | 步行/驾车保留服务端路径及指标；鉴权失败和无路径时不返回估算路线 |
| 压测基线自测 | Open-loop 分位统计、内存单位解析、请求权重工厂、Mock PostgREST 过滤器与路径兼容校验 |
| 既有生产回归 | 原生历史、多轮隔离、取消任务、worker 失败、过期 route、不完整输出和会话归属等，复用 backend 测试 |
| 浏览器 | 列表与 marker、导航链接、渐进 route、刷新后详情恢复、缺少几何时不绘制虚构路线 |

## 与完整评测方案的边界

`evaluate/checks` 结果只说明确定性契约是否通过，不代表真实模型质量或端到端延迟；真实模型兼容性与质量排名请使用 `evaluate/benchmark`，后端 QPS/p99/资源承压请使用 `evaluate/baseline`。
