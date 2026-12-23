"""Append-only human answer-quality review and paired saved-run comparison."""
import json
from pathlib import Path


def export_review(directory):
    from evaluate.benchmark.online import read_rows
    rows = read_rows(directory / "attempts.jsonl")
    target = directory / "review-template.jsonl"
    with target.open("x", encoding="utf-8") as handle:
        for row in rows:
            if not row.get("snapshots"):
                continue
            handle.write(json.dumps({"attempt_id": row["attempt_id"], "case_id": row["case_id"],
                "quality_pass": None, "reviewer": "", "reason": "", "evidence_refs": [s["evidence_id"] for s in row["snapshots"]],
                "snapshots": row["snapshots"]}, ensure_ascii=False) + "\n")
    return target


def import_review(directory, source):
    from evaluate.benchmark.online import Evidence, read_rows
    attempts = {row["attempt_id"]: row for row in read_rows(directory / "attempts.jsonl")}
    reviews = read_rows(source)
    if not reviews:
        raise ValueError("empty reviews")
    # Validate the entire batch before writing any changes.
    for row in reviews:
        attempt = attempts.get(row.get("attempt_id"))
        if attempt is None or type(row.get("quality_pass")) is not bool:
            raise ValueError("unknown attempt or missing boolean quality_pass")
        if not isinstance(row.get("reviewer"), str) or not row["reviewer"].strip() or not isinstance(row.get("reason"), str) or not row["reason"].strip():
            raise ValueError("reviewer and reason required")
        allowed = {s["evidence_id"] for s in attempt.get("snapshots", [])}
        refs = row.get("evidence_refs")
        if not isinstance(refs, list) or not refs or not all(isinstance(r, str) and r in allowed for r in refs):
            raise ValueError("invalid evidence reference")
    evidence = Evidence(directory, {})
    for row in reviews:
        evidence.write("human_reviews", {key: row[key] for key in ["attempt_id", "quality_pass", "reviewer", "reason", "evidence_refs"]})
    effective = {}
    for review in read_rows(directory / "human_reviews.jsonl"):
        effective[review["attempt_id"]] = review
    evidence.json("human_summary.json", {"reviewed": len(effective),
        "quality_passed": sum(r["quality_pass"] for r in effective.values()),
        "fully_passed": sum(r["quality_pass"] and attempts[id].get("hard_pass") is True for id, r in effective.items()),
        "note": "人工复核只裁定质量，不覆盖硬约束；自动评分保留在 scores.jsonl。"})
    return len(reviews)


def _model_cost_metrics(directory: Path) -> dict:
    path = directory / "model-cost-summary.json"
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    models = raw.get("models") if isinstance(raw, dict) else None
    if not isinstance(models, dict):
        return {}
    out = {}
    for name, item in models.items():
        if not isinstance(item, dict):
            continue
        agent = item.get("agent_usage")
        if not isinstance(agent, dict):
            agent = {}
        known_in = agent.get("known_input_tokens")
        known_cached = agent.get("known_cached_input_tokens")
        hit_rate = (
            round(min(1.0, max(0.0, known_cached / known_in)), 4)
            if isinstance(known_in, (int, float))
            and not isinstance(known_in, bool)
            and known_in > 0
            and isinstance(known_cached, (int, float))
            and not isinstance(known_cached, bool)
            else None
        )
        out[name] = {
            "complete_score": item.get("complete_score"),
            "judge_score_mean": item.get("judge_score_mean"),
            "duration_ms_p50": item.get("duration_ms_p50"),
            "agent_requests": agent.get("requests"),
            "known_input_tokens": known_in,
            "known_cached_input_tokens": known_cached,
            "cache_hit_rate": hit_rate,
            "agent_cost": item.get("agent_cost"),
            "average_task_cost": item.get("average_task_cost"),
        }
    return out


def compare(baseline, candidate):
    from evaluate.benchmark.online import read_rows
    bm = json.loads((baseline / "manifest.json").read_text())
    cm = json.loads((candidate / "manifest.json").read_text())
    for field in ["data_sha256", "case_sha256", "map_mode"]:
        if bm.get(field) != cm.get(field):
            raise ValueError("comparison requires matching dataset, cases and map mode")
    def index(directory):
        rows = read_rows(directory / "attempts.jsonl")
        return {(a["model_profile"], a["case_id"], a["repeat_index"]): a for a in rows if a["status"] != "not_run"}
    before, after = index(baseline), index(candidate)
    pairs = sorted(before.keys() & after.keys())
    before_metrics = _model_cost_metrics(baseline)
    after_metrics = _model_cost_metrics(candidate)
    metrics_diff = {}
    for model in sorted(before_metrics.keys() & after_metrics.keys()):
        b, a = before_metrics[model], after_metrics[model]
        entry = {"baseline": b, "candidate": a}
        if b.get("cache_hit_rate") is not None and a.get("cache_hit_rate") is not None:
            entry["cache_hit_rate_delta"] = round(a["cache_hit_rate"] - b["cache_hit_rate"], 4)
        if b.get("known_input_tokens") and a.get("known_input_tokens") is not None:
            entry["input_tokens_change_pct"] = round(
                100.0 * (a["known_input_tokens"] - b["known_input_tokens"]) / b["known_input_tokens"], 2
            )
        if b.get("agent_cost") and a.get("agent_cost") is not None:
            entry["agent_cost_change_pct"] = round(
                100.0 * (a["agent_cost"] - b["agent_cost"]) / b["agent_cost"], 2
            )
        metrics_diff[model] = entry
    result = {"paired_attempts": len(pairs), "unpaired_baseline": len(before)-len(pairs),
        "unpaired_candidate": len(after)-len(pairs),
        "regressions": [list(k) for k in pairs if before[k].get("hard_pass") is True and after[k].get("hard_pass") is not True],
        "improvements": [list(k) for k in pairs if before[k].get("hard_pass") is not True and after[k].get("hard_pass") is True],
        "note": "按同名 profile/case/repeat 配对，仅比较硬约束；不推断统计显著性，不覆盖人工裁定。"}
    if metrics_diff:
        result["metrics"] = metrics_diff
    return result
