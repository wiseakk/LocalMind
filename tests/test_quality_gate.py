"""Regressions for revision-bound evidence and release failure propagation."""
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_quality_hook as hook
import quality_gate as gate


def test_fingerprint_detects_worktree_edits_and_untracked_files(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path)

    git("init", "--quiet")
    source = tmp_path / "program.py"
    source.write_text("answer = 42\n")
    git("add", "program.py")
    git("-c", "user.name=Wisea Test", "-c", "user.email=wisea@example.invalid",
        "commit", "--quiet", "-m", "fixture")
    before = gate.source_state(tmp_path)
    assert not before["dirty"]
    source.write_text("answer = 43\n")
    edited = gate.source_state(tmp_path)
    assert edited["sha"] == before["sha"]
    assert edited["fingerprint"] != before["fingerprint"] and edited["dirty"]
    source.write_text("answer = 42\n")
    new_file = tmp_path / "new.py"
    new_file.write_text("fixture = True\n")
    assert gate.source_state(tmp_path)["fingerprint"] != before["fingerprint"]
    new_file.unlink()
    assert gate.source_state(tmp_path) == before


def test_release_does_not_invoke_packager_after_pytest_failure(tmp_path, monkeypatch):
    state = {"sha": "a" * 40, "fingerprint": "b" * 64, "dirty": False}
    monkeypatch.setattr(gate, "OUT", tmp_path)
    monkeypatch.setattr(gate, "source_state", lambda: state)
    invoked = []

    def step(self, name, command, timeout):
        invoked.append(name)
        self.steps[name] = {"exit_code": 1 if name == "pytest" else 0}
        return name != "pytest"

    monkeypatch.setattr(gate.Gate, "run", step)
    run = gate.Gate("release")
    assert run.execute(None) == 1
    assert invoked == [*gate.FULL_STEPS, "visual-baseline"]
    why, report = gate.evidence("release", state, tmp_path)
    assert why and "pytest" in why and "arch-build" in why
    assert gate.read_json(report)["status"] == "BLOCKED"


def test_reused_report_is_rejected_if_commit_or_fingerprint_changes():
    state = {"sha": "a" * 40, "fingerprint": "b" * 64, "dirty": False}
    report = {"mode": "full", "source": state, "source_after": state, "status": "READY",
              "steps": {name: {"exit_code": 0} for name in gate.FULL_STEPS}}
    assert gate.validate_report(report, "full", state) is None
    for key in ("sha", "fingerprint"):
        assert "устарел" in gate.validate_report(report, "full", state | {key: "x"})
    assert gate.validate_report(report, "release", state)


@pytest.mark.parametrize("problem", [None, "pytest failed"])
def test_stop_hook_checks_only_build_and_limits_continuation(tmp_path, monkeypatch, problem):
    observed = []
    monkeypatch.setattr(hook, "source_state", lambda: {"sha": "a" * 40})
    monkeypatch.setattr(hook, "evidence", lambda mode, state: (observed.append(mode) or problem, None))
    submit = {"session_id": "fixture", "hook_event_name": "UserPromptSubmit"}
    stop = submit | {"hook_event_name": "Stop"}
    assert hook.handle(submit | {"prompt": "Как запустить BUILD?"}, tmp_path) == {}
    assert hook.handle(stop, tmp_path) == {} and observed == []
    hook.handle(submit | {"prompt": "BUILD fast\nПроверь код"}, tmp_path)
    if problem:
        for index in range(1, 4):
            result = hook.handle(stop | {"stop_hook_active": index > 1}, tmp_path)
            assert result["decision"] == "block" and f"{index}/3" in result["reason"]
        assert hook.handle(stop, tmp_path)["systemMessage"].startswith("BLOCKED")
    else:
        assert hook.handle(stop, tmp_path) == {}
        assert observed == ["fast"]
    assert hook.handle(stop, tmp_path) == {}
