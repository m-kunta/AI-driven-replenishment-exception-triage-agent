import json
from pathlib import Path

import pytest

from scripts import run_live_eval_smoke as smoke


def test_live_smoke_refuses_before_loading_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIVE_EVAL_ENABLED", raising=False)
    monkeypatch.setattr(smoke, "load_config", lambda _: pytest.fail("loaded config"))

    with pytest.raises(SystemExit) as raised:
        smoke.main([])

    assert raised.value.code == 2


def test_profile_is_fixed_and_covers_each_required_category() -> None:
    cases = smoke.load_smoke_cases(Path.cwd())

    assert tuple(case.case_id for case in cases) == (
        "critical-oos-001", "ambiguous-supply-001", "adversarial-missing-001",
        "low-monitor-001", "low-monitor-002",
    )
    assert [case.metadata["category"] for case in cases] == [
        "routine", "ambiguous", "adversarial", "do_nothing", "do_nothing"
    ]


def test_report_is_canonical_and_marks_cost_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    cases = smoke.load_smoke_cases(Path.cwd())
    monkeypatch.setattr(smoke, "run_live_case", lambda case, config: smoke.DecisionResult(
        decision={"urgency": "LOW", "action": "Do nothing"}, evidence=(),
        rationale_citations=(), alternatives_considered=(),
        measurements={"latency_ms": 12.0, "tokens": 7},
    ))

    report = smoke.run_smoke(cases, config=object())

    assert [item["case_id"] for item in report["cases"]] == [case.case_id for case in cases]
    assert report["metrics"]["total_cost_usd"] is None
    assert json.dumps(report, sort_keys=True, separators=(",", ":")) == smoke.canonical_json(report)
