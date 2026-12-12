"""Bound the Stop hook to explicit BUILD prompts and read gate evidence."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys

from quality_gate import MODES, OUT, evidence, read_json, source_state, write_json

MAX_RETRIES = 3


def handle(event: dict, directory: Path) -> dict:
    session = event.get("session_id")
    if not isinstance(session, str) or not session:
        return {}
    key = hashlib.sha256(session.encode()).hexdigest()
    marker = directory / f"{key}.json"

    if event.get("hook_event_name") == "UserPromptSubmit":
        prompt = event.get("prompt", "")
        build = re.match(r"^\s*BUILD\b(?:[ \t]+(fast|full|release)\b)?", prompt, re.IGNORECASE)
        if not build:
            # Codex may deliver its own Stop continuation as a follow-up prompt.
            if not prompt.startswith("Wisea Quality Gate "):
                marker.unlink(missing_ok=True)
            return {}
        mode = (build.group(1) or "full").lower()
        directory.mkdir(parents=True, exist_ok=True)
        write_json(marker, {"mode": mode, "retries": 0, "status": "active",
                            "turn": event.get("turn_id")})
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                "additionalContext": f"Обязательная проверка ./scripts/quality-gate.sh {mode}."}}

    if event.get("hook_event_name") != "Stop" or not marker.is_file():
        return {}
    state = read_json(marker)
    if state.get("status") != "active" or state.get("mode") not in MODES:
        return {}
    mode = state["mode"]
    problem, report = evidence(mode, source_state())
    if not problem:
        write_json(marker, state | {"status": "READY", "report": str(report)})
        return {}
    detail = f"{problem}. Отчёт {report}." if report else problem
    if state["retries"] >= MAX_RETRIES:
        write_json(marker, state | {"status": "BLOCKED", "problem": detail})
        return {"systemMessage": f"BLOCKED Wisea Quality Gate. {detail}"}

    state["retries"] += 1
    write_json(marker, state)
    return {"decision": "block", "reason":
            f"Wisea Quality Gate {state['retries']}/{MAX_RETRIES}. {detail}. "
            f"Проверь причину в отчёте и логах, при наличии исправления запусти "
            f"./scripts/quality-gate.sh {mode}. При блокере среды сохрани факты в docs/HANDOFF.md."}


def main() -> None:
    try:
        output = handle(json.load(sys.stdin), OUT / "codex")
    except (OSError, ValueError, TypeError) as exc:
        output = {"systemMessage": f"BLOCKED Wisea Quality Gate: {type(exc).__name__}"}
    print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    main()
