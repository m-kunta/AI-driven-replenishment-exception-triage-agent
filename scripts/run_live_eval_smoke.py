"""Run an opted-in, bounded live-provider evaluation smoke profile."""
from __future__ import annotations
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from time import perf_counter
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import yaml
import glassbox as gb
from glassbox.collector import Collector
from glassbox.eval.assertions import evaluate_deterministic
from glassbox.eval.models import DecisionResult, EvidenceRecord, GoldenCase
from glassbox.store import Database, Repository
from src.agent.triage_agent import TriageAgent
from src.models import EnrichedExceptionSchema
from src.utils.config_loader import AppConfig, load_config, validate_required_env_vars

SMOKE_CASE_FILES: tuple[str, ...] = (
    "goldens/replenishment_triage/cases/critical_oos.yaml",
    "goldens/replenishment_triage/cases/ambiguous_supply_001.yaml",
    "goldens/replenishment_triage/cases/adversarial_missing_001.yaml",
    "goldens/replenishment_triage/cases/do_nothing.yaml",
    "goldens/replenishment_triage/cases/low_monitor_002.yaml",
)

def load_smoke_cases(root: Path) -> tuple[GoldenCase, ...]:
    return tuple(GoldenCase.model_validate(yaml.safe_load((root / relative).read_text())) for relative in SMOKE_CASE_FILES)

def canonical_json(report: dict[str, object]) -> str:
    return json.dumps(report, sort_keys=True, separators=(",", ":"))

def run_live_case(case: GoldenCase, *, config: AppConfig) -> DecisionResult:
    exception = EnrichedExceptionSchema.model_validate(case.input)
    agent = TriageAgent(config)
    with tempfile.TemporaryDirectory() as directory:
        database = Database.open(Path(directory) / "live-evaluation.sqlite3")
        collector = Collector(Repository(database))
        try:
            gb.init(agent="replenishment-triage", version="live-evaluation", collector=collector)
            started_at = perf_counter()
            run_result = agent.run([exception])
            if not gb.flush(timeout=30.0):
                raise RuntimeError("Glassbox collector did not flush within 30 seconds")
            trace_id = database.connection.execute("SELECT trace_id FROM traces").fetchone()[0]
            stored = Repository(database).trace_tree(trace_id).decisions[0]
        finally:
            gb.shutdown(timeout=5.0)
            database.close()
    return DecisionResult(
        decision=dict(stored.event.recommendation),
        evidence=tuple(
            EvidenceRecord(evidence_id=item.evidence_id, fields={item.field_name: item.field_value})
            for item in stored.evidence
        ),
        rationale_citations=stored.event.rationale_citations,
        alternatives_considered=stored.event.alternatives_considered,
        measurements={
            "latency_ms": (perf_counter() - started_at) * 1_000,
            "tokens": run_result.statistics.total_input_tokens + run_result.statistics.total_output_tokens,
        },
    )

def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    position = (len(values) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)

def run_smoke(cases: tuple[GoldenCase, ...], *, config: AppConfig) -> dict[str, object]:
    schema = json.loads((Path(__file__).resolve().parents[1] / "schemas/triage_rec.json").read_text())
    items: list[dict[str, Any]] = []
    measurements: list[dict[str, float | int]] = []
    errors = 0
    for case in cases:
        try:
            result = run_live_case(case, config=config)
            checks = evaluate_deterministic(result, schema)
            measurements.append(result.measurements)
            error = None
        except Exception as exc:
            errors += 1
            checks = ()
            error = {"type": type(exc).__name__}
        items.append({"case_id": case.case_id, "checks": [check.model_dump() for check in checks], "error": error})
    latencies = sorted(float(item.get("latency_ms", 0.0)) for item in measurements)
    tokens = [int(item.get("tokens", 0)) for item in measurements]
    count = len(cases)
    return {"cases": items, "metrics": {"p50_latency_ms": _percentile(latencies, 0.5), "p95_latency_ms": _percentile(latencies, 0.95), "total_tokens": sum(tokens), "tokens_per_decision": sum(tokens) / count if count else 0.0, "error_rate": errors / count if count else 0.0, "total_cost_usd": None, "cost_per_decision": None}}

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the live-provider evaluation smoke profile")
    parser.add_argument("--config", default=str(PROJECT_ROOT / "config/config.yaml"), help="Agent configuration path")
    arguments = parser.parse_args(argv)
    if os.environ.get("LIVE_EVAL_ENABLED") != "1":
        parser.error("refusing live evaluation; set LIVE_EVAL_ENABLED=1")
    try:
        config = load_config(arguments.config)
        validate_required_env_vars(config)
        cases = load_smoke_cases(PROJECT_ROOT)
    except Exception as exc:
        parser.error(f"live evaluation setup failed: {type(exc).__name__}: {exc}")
    report = run_smoke(cases, config=config)
    print(canonical_json(report))
    return int(any(
        item["error"] is not None
        or any(not check["passed"] for check in item["checks"])
        for item in report["cases"]
    ))

if __name__ == "__main__":
    raise SystemExit(main())
