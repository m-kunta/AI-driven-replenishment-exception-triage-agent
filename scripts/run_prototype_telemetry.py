"""Run bounded synthetic triage scenarios into a new local database."""
from __future__ import annotations

import argparse
import fcntl
import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _run(database_path: Path, count: int) -> None:
    import glassbox as gb
    import yaml
    from loguru import logger
    from glassbox.collector import Collector
    from glassbox.sdk.config import get_config
    from glassbox.store import Database, Repository
    from src.agent.llm_provider import LLMResponse
    from src.agent.triage_agent import TriageAgent
    from src.models import EnrichedExceptionSchema
    from src.utils.config_loader import AppConfig

    files = sorted((ROOT / "goldens/replenishment_triage/cases").glob("*.yaml"))[:10]
    if len(files) != 10:
        raise RuntimeError("scenario inputs unavailable")
    inputs = [EnrichedExceptionSchema.model_validate(yaml.safe_load(f.read_text())["input"]) for f in files]
    if len({item.exception_id for item in inputs}) != 10:
        raise RuntimeError("scenario identifiers not unique")

    class ScriptedProvider:
        def __init__(self, confidence: str):
            self.confidence = confidence

        def complete(self, system_prompt: str, user_prompt: str) -> LLMResponse:
            items = [{"exception_id": x.exception_id, "priority": "LOW", "confidence": self.confidence,
                      "root_cause": "Synthetic", "recommended_action": "Review", "financial_impact_statement": "Synthetic",
                      "planner_brief": "Synthetic scenario", "alternatives_considered": []} for x in inputs]
            return LLMResponse(json.dumps(items), 0, 0)

    class PatternProvider:
        def complete(self, system_prompt: str, user_prompt: str) -> LLMResponse:
            return LLMResponse("[]", 0, 0)

    config = AppConfig(agent={"provider": "ollama", "model": "synthetic", "batch_size": 10,
                              "retry_attempts": 1, "phantom_webhook_enabled": False, "phantom_webhook_url": "",
                              "pattern_threshold": 3})
    database = Database.open(database_path)
    collector = Collector(Repository(database))
    try:
        gb.init(agent="replenishment-triage-synthetic", version="prototype", env="dev", collector=collector)
        if not get_config().enabled:
            raise RuntimeError("tracing disabled")
        logger.disable("src")
        with patch("src.agent.batch_processor.get_provider") as batch, patch("src.agent.pattern_analyzer.get_provider") as pattern:
            for index in range(count):
                provider = ScriptedProvider("LOW" if index == count - 1 and count > 1 else "HIGH")
                batch.return_value = provider
                pattern.return_value = PatternProvider()
                agent = TriageAgent(config)
                result = agent.run(inputs)
                if result.statistics.batches_failed or not gb.flush(timeout=30) or collector.failed_events or collector.dropped_events:
                    raise RuntimeError("scenario failed")
                traces = database.connection.execute("select count(*) from traces").fetchone()[0]
                decisions = database.connection.execute("select count(*) from decisions").fetchone()[0]
                if (traces, decisions) != (index + 1, 10 * (index + 1)):
                    raise RuntimeError("telemetry incomplete")
                bad_traces = database.connection.execute(
                    "select count(*) from traces t where t.agent_name != ? or t.environment != ? or "
                    "(select count(*) from decisions d where d.trace_id = t.trace_id) != 10",
                    ("replenishment-triage-synthetic", "dev"),
                ).fetchone()[0]
                if bad_traces:
                    raise RuntimeError("trace provenance or decision count invalid")
    finally:
        logger.enable("src")
        try:
            if not gb.shutdown(timeout=5):
                raise RuntimeError("collector shutdown failed")
        finally:
            database.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run synthetic prototype telemetry")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--scenarios", type=int, choices=range(1, 4), default=1)
    args = parser.parse_args(argv)
    try:
        with open(str(args.database) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.database.exists():
                raise RuntimeError("destination exists")
            _run(args.database, args.scenarios)
        print(f"Synthetic prototype: {args.scenarios} scenarios completed")
        return 0
    except Exception:
        print("Synthetic prototype run failed; no further scenarios executed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
