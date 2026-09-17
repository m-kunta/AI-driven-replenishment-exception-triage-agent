import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import run_live_eval_smoke as smoke
from src.utils.exceptions import ConfigurationError


def test_live_smoke_refuses_before_loading_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIVE_EVAL_ENABLED", raising=False)
    monkeypatch.setattr(smoke, "load_config", lambda _: pytest.fail("loaded config"))

    with pytest.raises(SystemExit) as raised:
        smoke.main([])

    assert raised.value.code == 2


def test_direct_script_refuses_without_import_error(tmp_path: Path) -> None:
    environment = os.environ.copy()
    environment.pop("LIVE_EVAL_ENABLED", None)
    environment.pop("PYTHONPATH", None)
    script = Path(__file__).parents[1] / "scripts/run_live_eval_smoke.py"

    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "refusing live evaluation; set LIVE_EVAL_ENABLED=1" in result.stderr
    assert "ModuleNotFoundError" not in result.stderr


def test_enabled_main_resolves_config_and_cases_from_project_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LIVE_EVAL_ENABLED", "1")
    config_paths: list[Path] = []
    case_roots: list[Path] = []

    def fake_load_config(path: str | Path) -> object:
        config_paths.append(Path(path))
        return object()

    def fake_load_smoke_cases(root: Path) -> tuple[smoke.GoldenCase, ...]:
        case_roots.append(root)
        return ()

    monkeypatch.setattr(smoke, "load_config", fake_load_config)
    monkeypatch.setattr(smoke, "validate_required_env_vars", lambda _: None)
    monkeypatch.setattr(smoke, "load_smoke_cases", fake_load_smoke_cases)
    monkeypatch.setattr(smoke, "run_smoke", lambda cases, config: {
        "cases": [], "metrics": {"total_cost_usd": None, "cost_per_decision": None}
    })

    assert smoke.main([]) == 0
    capsys.readouterr()
    assert config_paths == [smoke.PROJECT_ROOT / "config/config.yaml"]
    assert case_roots == [smoke.PROJECT_ROOT]


def test_setup_configuration_failure_is_a_clean_cli_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LIVE_EVAL_ENABLED", "1")
    monkeypatch.setattr(smoke, "load_config", lambda _: (_ for _ in ()).throw(
        ConfigurationError("configuration is invalid")
    ))

    with pytest.raises(SystemExit) as raised:
        smoke.main([])

    assert raised.value.code == 2
    stderr = capsys.readouterr().err
    assert "live evaluation setup failed: ConfigurationError: configuration is invalid" in stderr
    assert "Traceback" not in stderr


def test_main_returns_one_for_a_failed_deterministic_check(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LIVE_EVAL_ENABLED", "1")
    monkeypatch.setattr(smoke, "load_config", lambda _: object())
    monkeypatch.setattr(smoke, "validate_required_env_vars", lambda _: None)
    monkeypatch.setattr(smoke, "load_smoke_cases", lambda _: ())
    monkeypatch.setattr(smoke, "run_smoke", lambda cases, config: {
        "cases": [{"case_id": "x", "checks": [{"passed": False}], "error": None}],
        "metrics": {"total_cost_usd": None, "cost_per_decision": None},
    })

    assert smoke.main([]) == 1
    capsys.readouterr()


def test_live_smoke_script_is_not_a_manifest_target() -> None:
    manifest = Path("goldens/replenishment_triage/manifest.yaml").read_text()

    assert "run_live_eval_smoke" not in manifest
    assert "LIVE_EVAL_ENABLED" not in manifest


def test_readme_documents_the_optional_live_smoke_command() -> None:
    readme = Path("README.md").read_text()

    assert "LIVE_EVAL_ENABLED=1" in readme
    assert ".venv/bin/python scripts/run_live_eval_smoke.py" in readme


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
    monkeypatch.setattr(smoke, "run_live_case", lambda case, *, config: smoke.DecisionResult(
        decision={"urgency": "LOW", "action": "Do nothing"}, evidence=(),
        rationale_citations=(), alternatives_considered=(),
        measurements={"latency_ms": 12.0, "tokens": 7},
    ))

    report = smoke.run_smoke(cases, config=object())

    assert [item["case_id"] for item in report["cases"]] == [case.case_id for case in cases]
    assert report["metrics"]["total_cost_usd"] is None
    assert json.dumps(report, sort_keys=True, separators=(",", ":")) == smoke.canonical_json(report)


def test_smoke_continues_after_one_case_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    cases = smoke.load_smoke_cases(Path.cwd())
    calls: list[str] = []

    def fake_live_case(case: smoke.GoldenCase, *, config: object) -> smoke.DecisionResult:
        calls.append(case.case_id)
        if case.case_id == "ambiguous-supply-001":
            raise RuntimeError("provider unavailable")
        return smoke.DecisionResult(
            decision={"urgency": "LOW", "action": "Do nothing"}, evidence=(),
            rationale_citations=(), alternatives_considered=(),
        )

    monkeypatch.setattr(smoke, "run_live_case", fake_live_case)
    report = smoke.run_smoke(cases, config=object())

    assert calls == [case.case_id for case in cases]
    assert report["cases"][1]["error"] == {"type": "RuntimeError"}


def test_main_returns_one_when_a_reported_case_is_not_clean(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LIVE_EVAL_ENABLED", "1")
    monkeypatch.setattr(smoke, "load_config", lambda _: object())
    monkeypatch.setattr(smoke, "validate_required_env_vars", lambda _: None)
    monkeypatch.setattr(smoke, "load_smoke_cases", lambda _: ())
    monkeypatch.setattr(smoke, "run_smoke", lambda cases, config: {
        "cases": [{"case_id": "x", "checks": [], "error": {"type": "RuntimeError"}}],
        "metrics": {"total_cost_usd": None, "cost_per_decision": None},
    })

    assert smoke.main([]) == 1
    assert json.loads(capsys.readouterr().out)["cases"][0]["case_id"] == "x"
