"""Run reproducible quality checks and retain evidence under .test-artifacts/wisea."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import time
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".test-artifacts" / "wisea"
MODES = ("fast", "full", "release")
FULL_STEPS = ("syntax", "ruff", "pytest", "coverage", "ui-syntax", "ui-assets", "dom", "browser", "desktop")
RELEASE_STEPS = (*FULL_STEPS, "visual-baseline", "arch-build", "installed-smoke")


def git(*args: str, root: Path = ROOT) -> bytes:
    return subprocess.check_output(["git", *args], cwd=root)


def git_paths(*args: str, root: Path = ROOT) -> set[str]:
    return {os.fsdecode(name) for name in git(*args, "-z", root=root).split(b"\0") if name}


def source_state(root: Path = ROOT) -> dict[str, Any]:
    sha = git("rev-parse", "HEAD", root=root).decode().strip()
    tracked = git_paths("ls-files", "--cached", root=root)
    untracked = git_paths("ls-files", "--others", "--exclude-standard", root=root)
    digest = hashlib.sha256()
    for name in sorted(tracked | untracked):
        path = root / name
        try:
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                payload = b"link:" + os.fsencode(os.readlink(path))
            elif stat.S_ISREG(mode):
                with path.open("rb") as stream:
                    payload = hashlib.file_digest(stream, "sha256").digest()
                payload = (b"exec:" if mode & stat.S_IXUSR else b"file:") + payload
            else:
                raise ValueError(f"Unsupported source entry: {name}")
        except FileNotFoundError:
            payload = b"missing"
        digest.update(os.fsencode(name) + b"\0" + payload + b"\0")
    dirty = bool(untracked or git("status", "--porcelain", "--untracked-files=no", root=root))
    return {"sha": sha, "fingerprint": digest.hexdigest(), "dirty": dirty}


def write_json(path: Path, value: Any) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return value


def validate_report(report: dict[str, Any], mode: str, state: dict[str, Any]) -> str | None:
    actual = report.get("mode")
    if actual not in MODES or MODES.index(actual) < MODES.index(mode):
        return f"Требуется отчёт режима {mode}"
    if report.get("source") != state or report.get("source_after") != state:
        return "Отчёт устарел для текущего SHA или содержимого дерева"
    steps = report.get("steps", {})
    if not isinstance(steps, dict):
        return "В отчёте отсутствуют результаты этапов"
    failures = [name for name, result in steps.items()
                if not isinstance(result, dict) or result.get("exit_code") != 0]
    required = RELEASE_STEPS if actual == "release" else FULL_STEPS if actual == "full" else ("syntax",)
    missing = set(required) - steps.keys()
    if failures or missing or report.get("status") != "READY":
        return "Провалены или отсутствуют: " + ", ".join(sorted(set(failures) | missing) or ["отчёт"])
    return None


def evidence(mode: str, state: dict[str, Any], output: Path = OUT) -> tuple[str | None, Path | None]:
    candidates = []
    for actual in MODES[MODES.index(mode):]:
        index = output / f"last-{actual}.json"
        try:
            pointer = read_json(index)
            run = pointer["run"]
            if not isinstance(run, str) or not run.isalnum():
                continue
            path = output / run / "report.json"
            report = read_json(path)
        except (OSError, ValueError, KeyError):
            continue
        if report.get("source") == state:
            candidates.append((str(report.get("started", "")), path, report))
    if candidates:
        _, path, report = max(candidates, key=lambda entry: entry[0])
        return validate_report(report, mode, state), path
    return "Нет актуального отчёта для текущих исходников", None


def changed_paths(base: str | None) -> set[str]:
    if not base:
        for reference in ("@{upstream}", "origin/main", "main", "HEAD^"):
            try:
                base = git("merge-base", "HEAD", reference).decode().strip()
                break
            except subprocess.CalledProcessError:
                continue
    if base:
        base = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
    paths = git_paths("diff", "--name-only", "--no-renames", base or "HEAD")
    return paths | git_paths("ls-files", "--others", "--exclude-standard", root=ROOT)


def junit_counts(path: Path) -> dict[str, int]:
    xml = ElementTree.parse(path).getroot()
    suites = xml.findall("testsuite") if xml.tag == "testsuites" else [xml]
    counts = {key: sum(int(suite.get(key, "0")) for suite in suites)
              for key in ("tests", "failures", "errors", "skipped")}
    counts["passed"] = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
    return counts


def run_bounded(command: list[str], cwd: Path, env: dict[str, str], stream, timeout: int) -> int:
    scope = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
             if os.name == "nt" else {"start_new_session": True})
    with subprocess.Popen(command, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL, **scope) as child:
        try:
            return child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                try:
                    child.send_signal(signal.CTRL_BREAK_EVENT)
                    child.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    child.kill()
            else:
                try:
                    os.killpg(child.pid, signal.SIGINT)
                    child.wait(timeout=3)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    pass
                # A child such as npm can exit earlier than its browser processes.
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            child.wait()
            stream.write(f"\nTimed out after {timeout} seconds\n".encode())
            return 124


class Gate:
    def __init__(self, mode: str, pytest_timeout: int = 180):
        self.mode = mode
        self.pytest_timeout = pytest_timeout
        self.run_id = uuid4().hex
        self.directory = OUT / self.run_id
        self.directory.mkdir(parents=True)
        self.steps: dict[str, dict[str, Any]] = {}
        self.source = source_state()
        self.started = datetime.now(timezone.utc).isoformat()
        self.report_data: dict[str, Any] = {}
        self.env = os.environ | {
            "DEMO_MODE": "true", "OLLAMA_URL": "http://127.0.0.1:9", "LOCALMIND_KEY": "",
            "HOME_ASSISTANT_URL": "", "HOME_ASSISTANT_TOKEN": "",
            "LOCALMIND_DATA_DIR": str(self.directory / "profile"),
            "LOCALMIND_QUALITY_OUTPUT": str(self.directory),
            "LOCALMIND_TEST_DATA_DIR": str(self.directory / "pytest-profile"),
            "PYTHONUNBUFFERED": "1",
            "COVERAGE_FILE": str(self.directory / ".coverage"),
        }
        local_browser_cache = ROOT / ".browser-cache"
        if local_browser_cache.is_dir():
            self.env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(local_browser_cache))

    def run(self, name: str, command: list[str], timeout: int) -> bool:
        log = self.directory / f"{name}.log"
        started = time.monotonic()
        result = 1
        with log.open("wb", buffering=0) as stream:
            try:
                result = run_bounded(command, ROOT, self.env, stream, timeout)
            except OSError as exc:
                stream.write(f"\n{exc}\n".encode(errors="replace"))
        self.steps[name] = {"exit_code": result, "seconds": round(time.monotonic() - started, 2),
                            "log": log.name}
        print(f"{name}: {result} ({self.steps[name]['seconds']}s) {log}", flush=True)
        if result:
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 4000))
                print("\n".join(stream.read().decode(errors="replace").splitlines()[-12:]), flush=True)
        return result == 0

    def execute(self, base: str | None) -> int:
        try:
            self.checks(base)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.steps["gate"] = {"exit_code": 1, "error": str(exc)}
            print(f"gate: {exc}", flush=True)
        after = source_state()
        if after != self.source:
            self.steps["source-changed"] = {"exit_code": 1}
        report = {"schema": 1, "run": self.run_id, "mode": self.mode, "source": self.source,
                  "source_after": after, "started": self.started, "steps": self.steps,
                  "platform": sys.platform, "python": sys.version.split()[0], **self.report_data,
                  "status": "READY"}
        if validate_report(report, self.mode, after):
            report["status"] = "BLOCKED"
        write_json(self.directory / "report.json", report)
        write_json(OUT / f"last-{self.mode}.json", {"run": self.run_id})
        print(f"{report['status']} {self.directory / 'report.json'}", flush=True)
        return int(report["status"] != "READY")

    def checks(self, base: str | None) -> None:
        full = self.mode != "fast"
        paths = changed_paths(base) if not full else set()
        python = sys.executable
        npm = shutil.which("npm")
        package_paths = {"package.json", "package-lock.json", "playwright.config.mjs"}
        python_changed = any(path.endswith(".py") or path.startswith(
            ("config/", "requirements", "installer/", "scripts/")) or path in {"pytest.ini", "PKGBUILD"}
            for path in paths)
        ui_changed = bool(package_paths & paths) or any(
            path.startswith(("static/", "tests/browser/")) or path.endswith((".cjs", ".mjs"))
            for path in paths)
        self.run("syntax", [python, "-m", "compileall", "-q", "localmind", "scripts", "tests", "start.py"], 60)
        if full:
            self.run("ruff", [python, "-m", "ruff", "check", "--select", "E9,F821,F823",
                              "localmind", "scripts", "tests", "start.py"], 60)
        if full or python_changed:
            junit = self.directory / "pytest.xml"
            tests = sorted(path for path in paths if path.startswith("tests/test_")
                           and path.endswith(".py") and (ROOT / path).is_file())
            only_tests = tests and all(path in tests or path.endswith(".md") for path in paths)
            coverage = self.directory / "coverage.xml"
            coverage_args = []
            if full and importlib.util.find_spec("pytest_cov"):
                coverage_args = ["--cov=localmind", f"--cov-report=xml:{coverage}"]
            self.run("pytest", [python, "-m", "pytest", "-q", "-o", "faulthandler_timeout=35",
                                f"--junitxml={junit}", *coverage_args,
                                *(["-x"] if self.mode == "release" else []),
                                *(tests if only_tests else [])],
                     self.pytest_timeout)
            if junit.exists():
                self.report_data["pytest"] = junit_counts(junit)
            if full:
                self.run("coverage", [python, "-c", "from pathlib import Path; import sys; "
                                     "sys.exit(0 if Path(sys.argv[1]).is_file() else "
                                     "'Coverage report missing; check pytest and requirements-quality.txt')",
                                     str(coverage)], 10)
        if full or ui_changed:
            for name, script in (("ui-syntax", "check:ui"), ("ui-assets", "check:assets"), ("dom", "test:dom")):
                self.run(name, [npm or "npm", "run", script], 120)
        if full:
            self.run("browser", [python, "scripts/quality_smoke.py", "browser", str(self.directory)], 600)
            browser_json = self.directory / "playwright.json"
            if browser_json.is_file():
                self.report_data["browser"] = read_json(browser_json).get("stats", {})
            self.run("desktop", [python, "scripts/quality_smoke.py", "desktop", str(self.directory)], 90)
        if self.mode == "release":
            self.run("visual-baseline", [python, "scripts/verify_visual_baseline.py"], 15)
        verified = all(self.steps.get(name, {}).get("exit_code") == 0
                       for name in (*FULL_STEPS, "visual-baseline"))
        if self.mode == "release" and verified:
            if self.source["dirty"] or source_state() != self.source:
                self.steps["release-source"] = {"exit_code": 1, "error": "Release requires an unchanged clean checkout"}
                return
            if self.run("arch-build", ["bash", "scripts/build_arch_candidate.sh",
                                       str(self.directory), self.source["sha"], python], 300):
                if (self.directory / "build.json").exists():
                    self.report_data["build"] = read_json(self.directory / "build.json")
                self.run("installed-smoke", ["bash", "scripts/smoke_arch_candidate.sh",
                                             str(self.directory), python], 120)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODES)
    parser.add_argument("--base", help="Fast-mode Git comparison base")
    parser.add_argument("--check", action="store_true", help="Check existing evidence without running tests")
    parser.add_argument("--pytest-timeout", type=int, default=180, help="Pytest time limit in seconds")
    args = parser.parse_args()
    if args.pytest_timeout < 1:
        parser.error("--pytest-timeout must be positive")
    if args.check:
        problem, report = evidence(args.mode, source_state())
        print(f"BLOCKED {problem}" if problem else "READY", report or "")
        return int(problem is not None)
    return Gate(args.mode, args.pytest_timeout).execute(args.base)


if __name__ == "__main__":
    sys.exit(main())
