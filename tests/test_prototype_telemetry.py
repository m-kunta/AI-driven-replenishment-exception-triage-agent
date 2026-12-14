from scripts.run_prototype_telemetry import main


def test_sequence_persists_synthetic_traces_without_network(tmp_path, monkeypatch):
    import socket
    import sqlite3

    def blocked(*args, **kwargs):
        raise AssertionError("network access forbidden")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setenv("PHANTOM_WEBHOOK_URL", "https://example.invalid/secret")
    database = tmp_path / "prototype.sqlite3"
    assert main(["--database", str(database), "--scenarios", "2"]) == 0
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as conn:
        assert conn.execute("select count(*) from traces where agent_name = ? and environment = ?", ("replenishment-triage-synthetic", "dev")).fetchone()[0] == 2
        assert conn.execute("select count(*) from decisions").fetchone()[0] == 20
        assert conn.execute("select count(distinct confidence) from decisions").fetchone()[0] == 2


def test_existing_database_is_never_modified(tmp_path):
    database = tmp_path / "prototype.sqlite3"
    database.write_bytes(b"existing data")
    assert main(["--database", str(database), "--scenarios", "1"]) != 0
    assert database.read_bytes() == b"existing data"


def test_scenario_count_must_be_bounded(tmp_path):
    import pytest
    for count in ("0", "4"):
        with pytest.raises(SystemExit) as error:
            main(["--database", str(tmp_path / "prototype.sqlite3"), "--scenarios", count])
        assert error.value.code != 0


def test_locked_database_is_rejected_without_creation(tmp_path):
    import fcntl
    database = tmp_path / "prototype.sqlite3"
    with open(str(database) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert main(["--database", str(database)]) != 0
        assert not database.exists()


def test_disabled_tracing_is_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("GLASSBOX_ENABLED", "0")
    assert main(["--database", str(tmp_path / "disabled.sqlite3")]) != 0


def test_failed_batch_stops_before_next_scenario(tmp_path, monkeypatch):
    import sqlite3
    from src.agent.batch_processor import BatchProcessor, BatchProcessorResult
    calls = []
    def fail(self, exceptions):
        calls.append(len(exceptions))
        return BatchProcessorResult(batches_failed=1)
    monkeypatch.setattr(BatchProcessor, "process", fail)
    database = tmp_path / "failure.sqlite3"
    assert main(["--database", str(database), "--scenarios", "3"]) != 0
    assert calls == [10]
    with sqlite3.connect(database) as conn:
        assert conn.execute("select count(*) from decisions").fetchone()[0] == 0


def test_flush_failure_stops_sequence(tmp_path, monkeypatch):
    import glassbox
    monkeypatch.setattr(glassbox, "flush", lambda timeout: False)
    assert main(["--database", str(tmp_path / "failed-flush.sqlite3"), "--scenarios", "3"]) != 0


def test_incomplete_decisions_stop_sequence(tmp_path, monkeypatch):
    from src.agent.batch_processor import BatchProcessor
    original = BatchProcessor.process
    def incomplete(self, exceptions):
        result = original(self, exceptions)
        result.triage_results.pop()
        return result
    monkeypatch.setattr(BatchProcessor, "process", incomplete)
    assert main(["--database", str(tmp_path / "incomplete.sqlite3"), "--scenarios", "3"]) != 0


def test_prototype_cohort_is_rejected_by_operational_gate(tmp_path):
    import json
    from datetime import datetime, timezone
    import pytest
    from glassbox.eval.drift_gate import DriftGateError, verify_drift_gate_report
    now = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
    policy = tmp_path / "policy.toml"
    policy.write_text('format_version = "drift_gate_policy_v1"\nmax_age_seconds = 604800\nexpected_report_format = "drift_gate_report_v1"\nexpected_agent_name = "replenishment-triage-ai"\nexpected_policy_version = "drift_v2"\nexpected_policy_hash = "' + 'a' * 64 + '"\nexpected_signals = ["confidence", "decision_type"]\n')
    example = {"format_version":"drift_gate_report_v1", "generated_at":"2026-11-17T12:00:00Z", "agent_name":"replenishment-triage-ai", "policy_version":"drift_v2", "policy_hash":"a" * 64, "baseline_id":None, "status":"insufficient_data", "reason":"baseline_not_created", "signals":[{"name":name,"status":"insufficient_data","reason":"baseline_not_created","baseline_count":0,"recent_count":0} for name in ("confidence", "decision_type")]}
    report = tmp_path / "report.json"
    report.write_text(json.dumps(example))
    assert verify_drift_gate_report(report, policy, clock=lambda: now).status == "insufficient_data"
    example["agent_name"] = "replenishment-triage-synthetic"
    report.write_text(json.dumps(example))
    with pytest.raises(DriftGateError):
        verify_drift_gate_report(report, policy, clock=lambda: now)


def test_small_sequence_cannot_create_drift_baseline(tmp_path, capsys):
    from datetime import datetime, timezone
    from glassbox.cli import main as glassbox_main
    database = tmp_path / "prototype.sqlite3"
    assert main(["--database", str(database)]) == 0
    end = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert glassbox_main(["--database", str(database), "drift", "baseline", "--agent", "replenishment-triage-synthetic", "--start", "2020-01-01T00:00:00Z", "--end", end]) == 2
    assert "requires 500" in capsys.readouterr().err.lower()
