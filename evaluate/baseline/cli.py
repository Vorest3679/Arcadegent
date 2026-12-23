"""CLI entrypoint for Arcadegent backend performance & robustness baseline suites."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from evaluate.baseline.suite_jsonl import run_suite_jsonl
from evaluate.baseline.suite_supabase import run_suite_supabase

EVAL_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = EVAL_ROOT.parent


def default_output_path(suite: str) -> Path:
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    return EVAL_ROOT / "reports" / f"baseline-{suite}-{run_id}" / f"results-{suite}.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Arcadegent 后端 20 QPS 性能与健壮性压测基线（非 Agent HTTP/SSE/仓储路径）"
    )
    parser.add_argument("--suite", choices=["jsonl", "supabase"], required=True)
    parser.add_argument("--base-url", required=True, help="被测后端地址，例如 http://127.0.0.1:18000")
    parser.add_argument("--mock-url", default="http://127.0.0.1:18081", help="Suite supabase 使用的 mock 上游地址")
    parser.add_argument("--container", default=None, help="可选 Docker 容器名，用于每秒采集 CPU/内存")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="结果 JSON 保存路径（默认 evaluate/reports/baseline-<suite>-<run_id>/results-<suite>.json）",
    )
    args = parser.parse_args(argv)

    if args.suite == "jsonl":
        data = asyncio.run(run_suite_jsonl(args.base_url, args.container))
    else:
        data = asyncio.run(run_suite_supabase(args.base_url, args.mock_url, args.container))

    out_path = args.output if args.output is not None else default_output_path(args.suite)
    if not out_path.is_absolute():
        out_path = (REPO_ROOT / out_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved results to {out_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
