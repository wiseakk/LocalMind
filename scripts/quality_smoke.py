"""Exercise the actual loopback backend and Qt WebEngine with disposable profiles."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]


def isolated_environment(output: Path, label: str) -> dict[str, str]:
    output.mkdir(parents=True, exist_ok=True)
    env = os.environ | {
        "DEMO_MODE": "true", "OLLAMA_URL": "http://127.0.0.1:9", "LOCALMIND_KEY": "",
        "LOCALMIND_DATA_DIR": str(output / f"profile-{label}"),
        "XDG_DATA_HOME": str(output / f"xdg-data-{label}"),
        "XDG_CONFIG_HOME": str(output / f"xdg-config-{label}"),
        "XDG_CACHE_HOME": str(output / f"xdg-cache-{label}"),
        "LOCALAPPDATA": str(output / f"app-data-{label}"),
        "APPDATA": str(output / f"roaming-{label}"),
        "OLLAMA_MODELS": str(output / f"ollama-models-{label}"),
        "PYTHONUNBUFFERED": "1",
    }
    # LocalMind remains bound to loopback. Keep the reservation until immediately
    # before launch; readiness checks never accept an already occupied endpoint.
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        env["LOCALMIND_PORT"] = str(reservation.getsockname()[1])
    return env


@contextmanager
def backend(source: Path, output: Path, env: dict[str, str]):
    process_options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
    with (output / "backend.log").open("wb") as log, subprocess.Popen(
        [sys.executable, "-u", str(source / "start.py")], cwd=source, env=env,
        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **process_options,
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is not None:
                raise RuntimeError(f"Backend stopped before shutdown was requested: {process.returncode}")
            process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
            try:
                status = process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise RuntimeError("Backend did not stop gracefully") from None
            expected_signal = 0xC000013A if os.name == "nt" else -signal.SIGINT
            if status not in (0, expected_signal):
                raise RuntimeError(f"Backend exited with {status} during shutdown")


def wait_ready(client: httpx.Client, process: subprocess.Popen) -> None:
    for _ in range(120):
        if process.poll() is not None:
            raise RuntimeError(f"Backend exited during startup: {process.returncode}")
        try:
            response = client.get("/api/info")
            if response.is_success and response.json().get("demo") is True:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise RuntimeError("Backend did not become ready; see backend.log")


def benchmark(client: httpx.Client, process: subprocess.Popen, startup_ms: float, output: Path) -> None:
    samples = []
    rss = []
    measured = psutil.Process(process.pid)
    for _ in range(20):
        start = time.monotonic()
        client.get("/api/info").raise_for_status()
        samples.append(round((time.monotonic() - start) * 1000, 3))
        rss.append(measured.memory_info().rss)
    result = {"scope": "loopback API /api/info; no model inference",
              "startup_ms": round(startup_ms, 2), "p95_ms": sorted(samples)[18],
              "peak_sampled_backend_rss_bytes": max(rss), "vram_bytes": None,
              "latency_samples_ms": samples}
    result["budgets"] = {"p95_ms": 500, "peak_sampled_backend_rss_bytes": 384 * 1024**2}
    (output / "benchmark-api.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for metric, budget in result["budgets"].items():
        if result[metric] > budget:
            raise RuntimeError(f"Loopback API exceeded the {metric} budget: {result[metric]} > {budget}")


def run_server(kind: str, source: Path, output: Path) -> int:
    env = isolated_environment(output, kind)
    url = f"http://127.0.0.1:{env['LOCALMIND_PORT']}"
    start = time.monotonic()
    result = 0
    with backend(source, output, env) as process, httpx.Client(
        base_url=url, trust_env=False, timeout=1,
    ) as client:
        wait_ready(client, process)
        benchmark(client, process, (time.monotonic() - start) * 1000, output)
        if kind == "browser":
            client.post("/api/setup/onboarding", json={"completed": True}).raise_for_status()
            client.post("/api/setup/tour", json={"completed": True}).raise_for_status()
            npm = shutil.which("npm") or "npm"
            result = subprocess.run([npm, "run", "test:ui", "--", "--update-snapshots=none"],
                                    cwd=ROOT, env=env | {"LOCALMIND_TEST_URL": url,
                                                         "LOCALMIND_QUALITY_OUTPUT": str(output)},
                                    check=False).returncode
        else:
            response = client.get("/")
            response.raise_for_status()
            if "<title>LocalMind</title>" not in response.text:
                raise RuntimeError("Installed UI response was unexpected")
    require_closed(int(env["LOCALMIND_PORT"]))
    return result


def require_closed(port: int) -> None:
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise RuntimeError("The application listener remained open after shutdown")


def desktop_probe(source: Path, output: Path) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    sys.path.insert(0, str(source))
    from localmind import desktop
    from localmind.desktop_shell import DesktopWindow

    original = DesktopWindow.load_ui
    observed: list[str] = []
    # Record startup failures immediately in automation instead of waiting for a click.
    QMessageBox.critical = lambda *args: print("Desktop recovery dialog:", args[-1], file=sys.stderr)

    def verify_after_load(window):
        before = window.size()

        def loaded(ok):
            if ok:
                window.resize(max(window.minimumWidth(), before.width() - 48),
                              max(window.minimumHeight(), before.height() - 32))
                QTimer.singleShot(200, lambda: window.page.runJavaScript(
                    "document.title === 'LocalMind' && innerWidth > 0 && "
                    "!!document.querySelector('#message')?.getClientRects().length", ready))
            else:
                window.close()

        def ready(visible):
            if visible and window.size() != before:
                target = output / "screenshots" / "qt-desktop.png"
                target.parent.mkdir(exist_ok=True)
                if window.grab().save(str(target)):
                    observed.append("loaded, resized, captured")
            window.close()

        window.view.loadFinished.connect(loaded)
        original(window)
        QTimer.singleShot(25000, window.close)

    DesktopWindow.load_ui = verify_after_load
    result = desktop.main()
    if result or not observed:
        raise RuntimeError("Qt window failed to load, resize, capture or shut down")
    port = int(os.environ["LOCALMIND_PORT"])
    require_closed(port)
    print("Qt WebEngine loaded the application, resized and released its listener")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("browser", "desktop", "desktop-child", "installed"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--source", type=Path, default=ROOT)
    args = parser.parse_args()
    output, source = args.output.resolve(), args.source.resolve()
    if args.kind == "desktop-child":
        return desktop_probe(source, output)
    if args.kind == "desktop":
        env = isolated_environment(output, args.kind)
        command = [sys.executable, __file__, "desktop-child", str(output), "--source", str(source)]
        if sys.platform == "linux" and not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
            command = ["xvfb-run", "-a", "-s", "-screen 0 1440x1000x24", *command]
        # Gate owns the subprocess group. Standalone Windows smoke has no Xvfb wrapper.
        deadline = 60 if os.name == "nt" else None
        return subprocess.run(command, cwd=source, env=env, timeout=deadline, check=False).returncode
    return run_server(args.kind, source, output)


if __name__ == "__main__":
    sys.exit(main())
