"""Mock PostgREST + OpenAI upstream server for controlled backend stress baselines.

Run with:
    python -m evaluate.baseline.mock_upstream [port]

Serves realistic Arcade/Session payloads loaded from ``datasets/arcades/arcades.jsonl``
with configurable artificial latency so we can isolate and measure backend sync-I/O,
httpx connection pooling, AnyIO threadpool saturation, and SSE concurrency without
hitting production Supabase or billed third-party APIs.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse
import uvicorn

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_PATH = REPO_ROOT / "datasets" / "arcades" / "arcades.jsonl"

app = FastAPI(title="Arcadegent Mock Upstream")

_state: dict[str, Any] = {
    "db_latency_ms": 50.0,
    "llm_latency_ms": 6000.0,
    "active_db_reqs": 0,
    "peak_db_reqs": 0,
    "total_db_reqs": 0,
    "total_llm_reqs": 0,
}

_shops: list[dict[str, Any]] = []
_shops_by_id: dict[int, dict[str, Any]] = {}
_sessions: dict[str, dict[str, Any]] = {}
_pins: dict[str, str] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_sample_shops(dataset_path: Path = DATASET_PATH) -> None:
    if not dataset_path.exists():
        return
    loaded: list[dict[str, Any]] = []
    with dataset_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            raw = line.strip()
            if not raw:
                continue
            row = json.loads(raw)
            row["arcade_count"] = len(row.get("arcades") or [])
            loaded.append(row)
            if len(loaded) >= 200:
                break
    _shops[:] = loaded
    _shops_by_id.clear()
    for row in loaded:
        sid = row.get("id")
        if isinstance(sid, int):
            _shops_by_id[sid] = row


def _seed_sessions_for_client(client_id: str, count: int = 8) -> None:
    now = _now_iso()
    for i in range(count):
        sid = f"s_bench_{client_id[-8:]}_{i:02d}"
        _sessions[sid] = {
            "session_id": sid,
            "client_id": client_id,
            "intent": "search",
            "active_subagent": "main_agent",
            "status": "completed",
            "last_error": None,
            "turn_index": 2,
            "previous_response_id": None,
            "working_memory": {},
            "turns": [
                {
                    "role": "user",
                    "content": "上海有什么舞萌机厅推荐？",
                    "scope": "conversation",
                    "payload": {},
                    "created_at": now,
                },
                {
                    "role": "assistant",
                    "content": "上海有多家热门音游机厅，例如烈火、风云再起、汤姆熊等。",
                    "agent": "main_agent",
                    "scope": "conversation",
                    "payload": {},
                    "created_at": now,
                },
            ],
            "title": f"上海舞萌机厅检索 #{i + 1}",
            "preview": "上海有多家热门音游机厅，例如烈火、风云再起、汤姆熊等。",
            "visible_turn_count": 2,
            "artifact_shops": [{"name": "街机烈火", "name_pinyin": "jiejiliehuo"}],
            "created_at": now,
            "updated_at": now,
        }


_load_sample_shops()


async def _sleep_db() -> None:
    _state["total_db_reqs"] += 1
    _state["active_db_reqs"] += 1
    if _state["active_db_reqs"] > _state["peak_db_reqs"]:
        _state["peak_db_reqs"] = _state["active_db_reqs"]
    try:
        delay = float(_state["db_latency_ms"]) / 1000.0
        if delay > 0:
            await asyncio.sleep(delay)
    finally:
        _state["active_db_reqs"] -= 1


@app.post("/_control/config")
async def set_config(request: Request) -> dict[str, Any]:
    body = await request.json()
    if "db_latency_ms" in body:
        _state["db_latency_ms"] = float(body["db_latency_ms"])
    if "llm_latency_ms" in body:
        _state["llm_latency_ms"] = float(body["llm_latency_ms"])
    if body.get("reset_stats"):
        _state["peak_db_reqs"] = 0
        _state["total_db_reqs"] = 0
        _state["total_llm_reqs"] = 0
    return dict(_state)


@app.get("/_control/stats")
async def get_stats() -> dict[str, Any]:
    return {**_state, "sessions_count": len(_sessions), "pins_count": len(_pins)}


@app.post("/_control/seed_clients")
async def seed_clients(request: Request) -> dict[str, Any]:
    body = await request.json()
    client_ids = body.get("client_ids") or []
    per_client = int(body.get("per_client") or 6)
    for cid in client_ids:
        _seed_sessions_for_client(str(cid), count=per_client)
    return {"seeded_clients": len(client_ids), "total_sessions": len(_sessions)}


@app.post("/rest/v1/rpc/arcadegent_data_health")
async def rpc_health() -> dict[str, Any]:
    await _sleep_db()
    return {"backend": "supabase", "reachable": True, "shop_count": 7543, "title_count": 18330}


@app.post("/rest/v1/rpc/arcadegent_search_shops")
async def rpc_search_shops(request: Request) -> dict[str, Any]:
    await _sleep_db()
    body = await request.json()
    page = max(1, int(body.get("p_page") or 1))
    page_size = max(1, min(100, int(body.get("p_page_size") or 20)))
    start = ((page - 1) * page_size) % max(1, len(_shops) - page_size)
    rows = _shops[start : start + page_size]
    return {"rows": rows, "total": 7543}


@app.post("/rest/v1/rpc/arcadegent_get_shop")
async def rpc_get_shop(request: Request) -> Any:
    await _sleep_db()
    body = await request.json()
    sid = int(body.get("p_source_id") or 1)
    return _shops_by_id.get(sid) or (_shops[0] if _shops else None)


@app.post("/rest/v1/rpc/arcadegent_list_regions")
async def rpc_list_regions(request: Request) -> list[dict[str, Any]]:
    await _sleep_db()
    body = await request.json()
    level = body.get("p_level")
    if level == "country":
        return [
            {"code": "CN", "name": "中国", "name_en": "China", "count": 4152},
            {"code": "US", "name": "美国", "name_en": "United States", "count": 960},
            {"code": "JP", "name": "日本", "name_en": "Japan", "count": 305},
        ]
    if level == "province":
        return [
            {"code": "310000000000", "name": "上海市", "count": 210},
            {"code": "110000000000", "name": "北京市", "count": 195},
            {"code": "440000000000", "name": "广东省", "count": 480},
        ]
    if level == "city":
        return [{"code": "310100000000", "name": "上海市", "count": 210}]
    return [{"code": "310106000000", "name": "静安区", "count": 32}]


@app.post("/rest/v1/rpc/arcadegent_list_session_summaries")
async def rpc_list_session_summaries(request: Request) -> list[dict[str, Any]]:
    await _sleep_db()
    body = await request.json()
    cid = body.get("p_client_id")
    limit = max(1, min(200, int(body.get("p_limit") or 50)))
    rows = [r for r in _sessions.values() if r.get("client_id") == cid]
    rows.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    return [{**r, "pinned_at": _pins.get(r["session_id"])} for r in rows[:limit]]


@app.post("/rest/v1/rpc/arcadegent_set_session_pinned")
async def rpc_set_session_pinned(request: Request) -> list[dict[str, Any]]:
    await _sleep_db()
    body = await request.json()
    sid = str(body.get("p_session_id") or "")
    cid = body.get("p_client_id")
    pinned = bool(body.get("p_pinned"))
    row = _sessions.get(sid)
    if row is None or row.get("client_id") != cid:
        return []
    if pinned:
        pinned_at = _now_iso()
        _pins[sid] = pinned_at
    else:
        _pins.pop(sid, None)
        pinned_at = None
    return [{**row, "pinned_at": pinned_at}]


def _parse_eq(val: str | None) -> str | None:
    if not val or not val.startswith("eq."):
        return None
    return val[3:]


def _parse_in(val: str | None) -> set[str]:
    if not val or not val.startswith("in.(") or not val.endswith(")"):
        return set()
    inner = val[4:-1]
    return {part.strip().strip('"') for part in inner.split(",") if part.strip()}


@app.get("/rest/v1/chat_sessions")
async def get_chat_sessions(
    select: str = Query(default="*"),
    session_id: str | None = Query(default=None),
    client_id: str | None = Query(default=None),
    limit: int = Query(default=40),
) -> list[dict[str, Any]]:
    await _sleep_db()
    if select == "count()":
        return [{"count": len(_sessions)}]
    sid_eq = _parse_eq(session_id)
    if sid_eq is not None:
        row = _sessions.get(sid_eq)
        return [row] if row is not None else []
    sid_in = _parse_in(session_id)
    if sid_in:
        return [_sessions[s] for s in sid_in if s in _sessions]
    cid_eq = _parse_eq(client_id)
    rows = [r for r in _sessions.values() if cid_eq is None or r.get("client_id") == cid_eq]
    rows.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    return rows[:limit]


@app.get("/rest/v1/chat_session_details")
async def get_chat_session_details(
    session_id: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    await _sleep_db()
    sid_eq = _parse_eq(session_id)
    if sid_eq is None:
        return []
    row = _sessions.get(sid_eq)
    return [row] if row is not None else []


@app.post("/rest/v1/chat_sessions")
async def post_chat_sessions(request: Request) -> Response:
    await _sleep_db()
    body = await request.json()
    sid = str(body.get("session_id") or "")
    if sid:
        existing = _sessions.get(sid, {})
        now = _now_iso()
        merged = {
            "session_id": sid,
            "client_id": body.get("client_id", existing.get("client_id")),
            "intent": body.get("intent", existing.get("intent", "search")),
            "active_subagent": body.get("active_subagent", existing.get("active_subagent", "main_agent")),
            "status": body.get("status", existing.get("status", "idle")),
            "last_error": body.get("last_error"),
            "turn_index": body.get("turn_index", existing.get("turn_index", 0)),
            "previous_response_id": body.get("previous_response_id"),
            "working_memory": body.get("working_memory", existing.get("working_memory", {})),
            "turns": body.get("turns", existing.get("turns", [])),
            "title": body.get("title", existing.get("title", "Mock session")),
            "preview": body.get("preview", existing.get("preview")),
            "visible_turn_count": body.get("visible_turn_count", existing.get("visible_turn_count", 0)),
            "artifact_shops": body.get("artifact_shops", existing.get("artifact_shops", [])),
            "created_at": body.get("created_at", existing.get("created_at", now)),
            "updated_at": body.get("updated_at", now),
        }
        _sessions[sid] = merged
    return Response(status_code=201)


@app.delete("/rest/v1/chat_sessions")
async def delete_chat_sessions(session_id: str | None = Query(default=None)) -> Response:
    await _sleep_db()
    sid_eq = _parse_eq(session_id)
    if sid_eq:
        _sessions.pop(sid_eq, None)
        _pins.pop(sid_eq, None)
    return Response(status_code=204)


@app.get("/rest/v1/chat_session_pins")
async def get_pins(session_id: str | None = Query(default=None)) -> list[dict[str, Any]]:
    await _sleep_db()
    sids = _parse_in(session_id)
    return [{"session_id": sid, "pinned_at": _pins[sid]} for sid in sids if sid in _pins]


@app.post("/rest/v1/chat_session_pins")
async def post_pin(request: Request) -> Response:
    await _sleep_db()
    body = await request.json()
    sid = str(body.get("session_id") or "")
    if sid:
        _pins[sid] = str(body.get("pinned_at") or _now_iso())
    return Response(status_code=201)


@app.delete("/rest/v1/chat_session_pins")
async def delete_pin(session_id: str | None = Query(default=None)) -> Response:
    await _sleep_db()
    sid_eq = _parse_eq(session_id)
    if sid_eq:
        _pins.pop(sid_eq, None)
    return Response(status_code=204)


@app.post("/v1/chat/completions")
async def mock_llm_completions(request: Request) -> JSONResponse:
    """Slow mock LLM endpoint so SSE streams stay open realistically during SSE stress tests."""
    _ = request
    _state["total_llm_reqs"] += 1
    delay = float(_state["llm_latency_ms"]) / 1000.0
    if delay > 0:
        await asyncio.sleep(delay)
    return JSONResponse(
        content={
            "id": "chatcmpl-mock-bench",
            "object": "chat.completion",
            "created": 1766460000,
            "model": "mock-bench",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "这是压测用模拟回复。",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
        }
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    port = int(args[0]) if args else 18081
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
