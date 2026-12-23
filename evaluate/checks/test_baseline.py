"""Deterministic unit tests for `evaluate.baseline` and `evaluate.benchmark` layout."""

from __future__ import annotations

from evaluate.baseline.cli import default_output_path
from evaluate.baseline.loadgen import VirtualUser, build_mixed_factory
from evaluate.baseline.metrics import parse_mem_mib, percentile, summarize_latencies
from evaluate.baseline.mock_upstream import _parse_eq, _parse_in
from evaluate.benchmark import config as benchmark_config


def test_percentile_and_latency_summary():
    assert percentile([], 99) == 0.0
    assert percentile([12.5], 50) == 12.5
    values = [10.0, 20.0, 30.0, 40.0, 50.0]
    summary = summarize_latencies(values)
    assert summary["avg"] == 30.0
    assert summary["p50"] == 30.0
    assert summary["max"] == 50.0
    assert summary["p99"] > summary["p95"] >= summary["p90"]


def test_parse_mem_mib_units():
    assert parse_mem_mib("314.7MiB / 1GiB") == 314.7
    assert parse_mem_mib("1.5GiB / 2GiB") == 1536.0
    assert round(parse_mem_mib("512KiB / 1GiB"), 2) == 0.5
    assert parse_mem_mib("invalid") == 0.0


def test_build_mixed_factory_generates_scoped_requests():
    users = [
        VirtualUser(
            ip="198.51.100.1",
            cookie_header="arcadegent_cid=c_test0001.sig",
            client_id_hint="u000",
            session_ids=["s_bench_test0001_00"],
        ),
        VirtualUser(
            ip="198.51.100.2",
            cookie_header="arcadegent_cid=c_test0002.sig",
            client_id_hint="u001",
            session_ids=["s_bench_test0002_00"],
        ),
    ]
    factory = build_mixed_factory(users, seed=7, include_session_detail=True)
    seen_labels = set()
    for seq in range(60):
        label, method, path, headers, body = factory(seq)
        seen_labels.add(label)
        assert method in {"GET", "PUT"}
        assert path.startswith("/")
        assert "X-Forwarded-For" in headers
        assert "Cookie" in headers
        if method == "PUT":
            assert isinstance(body, dict) and "pinned" in body
    assert {"arcades_default", "chat_sessions_list", "chat_session_detail"} <= seen_labels


def test_mock_upstream_postgrest_filter_parsers():
    assert _parse_eq("eq.s_abc123") == "s_abc123"
    assert _parse_eq("neq.s_abc123") is None
    assert _parse_eq(None) is None
    assert _parse_in('in.("s_1","s_2")') == {"s_1", "s_2"}
    assert _parse_in("bad") == set()


def test_baseline_default_output_path_stays_under_evaluate_reports():
    out = default_output_path("jsonl")
    assert out.parent.parent == benchmark_config.EVAL_ROOT / "reports"
    assert out.name == "results-jsonl.json"


def test_benchmark_config_resolves_both_benchmark_and_legacy_relative_paths():
    assert benchmark_config.path("datasets/public/smoke.yaml").exists()
    assert benchmark_config.path("fixtures/arcades/synthetic.jsonl").exists()
    # Both legacy (relative to evaluate/) and new (relative to evaluate/benchmark/) paths work.
    assert benchmark_config.path("../datasets/arcades/arcades.jsonl").exists()
    assert benchmark_config.path("../../datasets/arcades/arcades.jsonl").exists()
