# 后端性能与健壮性压测基线（`evaluate/baseline`）

本模块用于对 `backend/app/agent/` 之外的后端 HTTP / SSE / 数据仓储 / 限流路径建立可复现的性能与健壮性基线（目标 20 QPS 稳定运行，2 vCPU / 1 GB RAM 约束），对应 `AGENTS.md` 中的后端性能验证要求。

## 组件说明

| 文件 | 职责 |
| --- | --- |
| `cli.py` | CLI 参数解析、默认报告路径分配与套件分发 |
| `metrics.py` | 延迟分位数统计、内存单位解析与 `docker stats` 容器资源采样器 |
| `loadgen.py` | 基于 `httpx.AsyncClient` 的 **Open-loop 恒定到达率**引擎、虚拟用户 Cookie 签发与加权流量工厂 |
| `suite_jsonl.py` | JSONL + Memory 压测套件（`T1`–`T5`） |
| `suite_supabase.py` | Supabase 同步 IO 压测套件（`S1`–`S3`）并编排 `S4` |
| `suite_sse.py` | SSE 连接守卫检查与多流并发叠加 HTTP 压测（`S4`） |
| `mock_upstream.py` | 可控延迟的本地 Mock PostgREST + Mock LLM 上游，用于隔离外网抖动并精准复现同步 IO 瓶颈 |

## 压测矩阵

- **Suite `jsonl`（JSONL + Memory 模式，纯后端自身吞吐/CPU/GIL/限流基线）**：
  - `T1`：17 项非 Agent 端点单请求热态延迟基线
  - `T2`：20 QPS 混合读流量持续 60s（含后台每秒 `/health` 探针）
  - `T3`：10 → 20 → 30 → 40 → 60 → 80 RPS 阶梯升压探测拐点
  - `T4`：重查询专项 20 RPS（`sort_by=distance`、`sort_by=title_quantity`、多词关键词）
  - `T5`：单 IP 代理退化 20 RPS 限流影响 + 高基数独立 IP 压力
- **Suite `supabase`（Supabase 同步 IO 模拟 + SSE 并发）**：
  - `S1`：50ms 上游 RTT @ 20 RPS（30s）
  - `S2a / S2b`：200ms 典型远端 RTT @ 20 RPS / 40 RPS（含会话列表 2 跳、Pin 3 跳）
  - `S3`：500ms 慢查询抖动 @ 60 RPS（探测 AnyIO 40 线程池饱和与 `/health` 探针饥饿）
  - `S4`：SSE 连接守卫检查 + 32 并发活跃 SSE 流叠加 20 RPS HTTP 混合读流量

## 运行方式

默认输出到 `evaluate/reports/baseline-<suite>-<run_id>/`（已被 `.gitignore` 忽略），也可通过 `--output data/report/...` 指定归档路径。

### 1. 运行 Suite `jsonl`（2 vCPU / 1 GB 容器）

```bash
docker run -d --rm --name arcadegent-bench-jsonl \
  --cpus=2 --memory=1g --memory-swap=1g --read-only --tmpfs /tmp:size=64m,noexec,nosuid \
  -p 127.0.0.1:18000:8000 \
  -v "$PWD/backend/app:/app/backend/app:ro" \
  -v "$PWD/backend/plugins.yaml:/app/backend/plugins.yaml:ro" \
  -v "$PWD/datasets:/app/datasets:ro" \
  -e APP_ENV=dev -e LOG_LEVEL=WARNING -e FORWARDED_ALLOW_IPS='*' \
  -e ARCADE_DATA_SOURCE=jsonl -e ARCADE_DATA_JSONL=/app/datasets/arcades/arcades.jsonl \
  -e SESSION_STORAGE=memory -e SESSION_TOKEN_SECRET=bench-ephemeral-secret-not-for-prod-0001 \
  -e ARCADE_GEO_CACHE_PATH=/tmp/arcade_geo_cache.json \
  -e WEB_FETCH_ENABLED=false -e WEB_SEARCH_ENABLED=false -e ASR_ENABLED=false \
  -e LLM_API_KEY='' -e AMAP_API_KEY='' \
  localhost/arcadegent-backend:latest \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*' --no-access-log --timeout-graceful-shutdown 15

backend/.venv/bin/python -m evaluate baseline \
  --suite jsonl \
  --base-url http://127.0.0.1:18000 \
  --container arcadegent-bench-jsonl

docker rm -f arcadegent-bench-jsonl
```

### 2. 运行 Suite `supabase`（本地 Mock PostgREST + 2 vCPU / 1 GB 容器）

```bash
backend/.venv/bin/python -m evaluate.baseline.mock_upstream 18081 &
MOCK_PID=$!

docker run -d --rm --name arcadegent-bench-supabase \
  --cpus=2 --memory=1g --memory-swap=1g --read-only --tmpfs /tmp:size=64m,noexec,nosuid \
  --add-host=host.docker.internal:host-gateway -p 127.0.0.1:18001:8000 \
  -v "$PWD/backend/app:/app/backend/app:ro" \
  -v "$PWD/backend/plugins.yaml:/app/backend/plugins.yaml:ro" \
  -v "$PWD/datasets:/app/datasets:ro" \
  -e APP_ENV=dev -e LOG_LEVEL=WARNING -e FORWARDED_ALLOW_IPS='*' \
  -e ARCADE_DATA_SOURCE=supabase -e SESSION_STORAGE=supabase \
  -e SUPABASE_URL=http://host.docker.internal:18081 \
  -e SUPABASE_ANON_KEY=mock-anon-key -e SUPABASE_SERVICE_ROLE_KEY=mock-service-role-key \
  -e SESSION_TOKEN_SECRET=bench-ephemeral-secret-not-for-prod-0002 \
  -e ARCADE_GEO_CACHE_PATH=/tmp/arcade_geo_cache.json \
  -e WEB_FETCH_ENABLED=false -e WEB_SEARCH_ENABLED=false -e ASR_ENABLED=false -e AMAP_API_KEY='' \
  -e LLM_BASE_URL=http://host.docker.internal:18081/v1 -e LLM_API_KEY=mock-llm-key \
  -e LLM_MODEL=mock-bench -e LLM_STREAM=false \
  localhost/arcadegent-backend:latest \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*' --no-access-log --timeout-graceful-shutdown 15

backend/.venv/bin/python -m evaluate baseline \
  --suite supabase \
  --base-url http://127.0.0.1:18001 \
  --mock-url http://127.0.0.1:18081 \
  --container arcadegent-bench-supabase

docker rm -f arcadegent-bench-supabase
kill $MOCK_PID
```

也可直接以子模块入口运行：`backend/.venv/bin/python -m evaluate.baseline --suite ...`。
