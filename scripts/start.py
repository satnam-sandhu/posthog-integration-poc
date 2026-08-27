"""Start the app. Pass --tunnel to recycle cloudflared and write APP_BASE_URL (needed for OAuth)."""

from __future__ import annotations

import argparse
import atexit
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
HOST = "127.0.0.1"
PORT = 8000
LOCAL_ORIGIN = f"http://{HOST}:{PORT}"
TUNNEL_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
TUNNEL_WAIT_SECONDS = 60

_tunnel_proc: subprocess.Popen[str] | None = None
_uvicorn_proc: subprocess.Popen[str] | None = None
_use_tunnel = False
_cleaned = False


def _is_windows() -> bool:
    return sys.platform == "win32"


def _run_quiet(cmd: list[str]) -> None:
    subprocess.run(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def kill_process_tree(pid: int) -> None:
    if pid <= 0:
        return
    if _is_windows():
        _run_quiet(["taskkill", "/F", "/PID", str(pid), "/T"])
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return


def kill_existing_cloudflared() -> None:
    print("Stopping any existing cloudflared process...")
    if _is_windows():
        _run_quiet(["taskkill", "/F", "/IM", "cloudflared.exe", "/T"])
        return
    _run_quiet(["pkill", "-f", "cloudflared"])


def pids_listening_on_port(port: int) -> set[int]:
    pids: set[int] = set()
    if _is_windows():
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            check=False,
        )
        needle = f":{port}"
        for line in result.stdout.splitlines():
            if "LISTENING" not in line.upper() or needle not in line:
                continue
            parts = line.split()
            if len(parts) < 5:
                continue
            local = parts[1]
            if local.endswith(needle) or local.endswith(f"]{port}"):
                try:
                    pids.add(int(parts[-1]))
                except ValueError:
                    pass
        return pids
    result = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, check=False)
    for token in result.stdout.split():
        try:
            pids.add(int(token))
        except ValueError:
            pass
    return pids


def kill_listeners_on_port(port: int) -> None:
    pids = pids_listening_on_port(port) - {0, os.getpid()}
    if not pids:
        return
    print(f"Stopping processes still listening on port {port}: {', '.join(str(p) for p in sorted(pids))}")
    for pid in pids:
        kill_process_tree(pid)


def cleanup() -> None:
    global _cleaned
    if _cleaned:
        return
    _cleaned = True
    for proc in (_uvicorn_proc, _tunnel_proc):
        if proc is None:
            continue
        if proc.poll() is None:
            kill_process_tree(proc.pid)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    kill_listeners_on_port(PORT)
    if _use_tunnel:
        kill_existing_cloudflared()


def require_cloudflared() -> str:
    exe = shutil.which("cloudflared") or shutil.which("cloudflared.exe")
    if not exe:
        sys.exit(
            "cloudflared not found on PATH. Install it from "
            "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
        )
    return exe


def ensure_env_file() -> None:
    if ENV_PATH.exists():
        return
    if not ENV_EXAMPLE.exists():
        sys.exit(f"Missing {ENV_EXAMPLE}")
    ENV_PATH.write_text(ENV_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"Created {ENV_PATH.name} from .env.example")


def upsert_env(key: str, value: str) -> None:
    text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    lines = text.splitlines()
    prefix = f"{key}="
    replaced = False
    out: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith(prefix) and not stripped.startswith("#"):
            out.append(f"{key}={value}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        if out and out[-1] != "":
            out.append("")
        out.append(f"{key}={value}")
    ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")


def env_value(key: str) -> str | None:
    if not ENV_PATH.exists():
        return None
    prefix = f"{key}="
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith(prefix) and not stripped.startswith("#"):
            return stripped[len(prefix) :].strip().strip('"').strip("'")
    return None


def ensure_fernet_key() -> None:
    current = env_value("TOKEN_ENCRYPTION_KEY")
    if current and not current.startswith("replace-with-"):
        try:
            Fernet(current.encode("utf-8"))
            return
        except (ValueError, TypeError):
            pass
    key = Fernet.generate_key().decode("ascii")
    upsert_env("TOKEN_ENCRYPTION_KEY", key)
    print("Wrote a new TOKEN_ENCRYPTION_KEY to .env")


def start_tunnel(cloudflared: str) -> tuple[subprocess.Popen[str], str]:
    print(f"Opening Cloudflare tunnel to {LOCAL_ORIGIN}...")
    creationflags = 0
    if _is_windows():
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    proc = subprocess.Popen(
        [cloudflared, "tunnel", "--url", LOCAL_ORIGIN],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        cwd=ROOT,
        creationflags=creationflags,
    )
    assert proc.stdout is not None
    url: str | None = None
    deadline = time.monotonic() + TUNNEL_WAIT_SECONDS
    leftover: list[str] = []

    def _pump() -> None:
        for line in proc.stdout:
            leftover.append(line)
            sys.stdout.write(line)
            sys.stdout.flush()

    pump = threading.Thread(target=_pump, daemon=True)
    pump.start()
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            sys.exit(f"cloudflared exited early with code {proc.returncode}")
        blob = "".join(leftover)
        match = TUNNEL_URL_RE.search(blob)
        if match:
            url = match.group(0).rstrip("/")
            break
        time.sleep(0.1)
    if not url:
        proc.terminate()
        sys.exit(f"Timed out waiting for a trycloudflare.com URL after {TUNNEL_WAIT_SECONDS}s")
    print(f"Tunnel URL: {url}")
    return proc, url


def start_app() -> subprocess.Popen[str]:
    # Do not use --reload: on Windows the reloader leaves orphaned workers on this port.
    uv = shutil.which("uv")
    if uv:
        cmd = [uv, "run", "uvicorn", "app.main:app", "--host", HOST, "--port", str(PORT)]
    else:
        cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            HOST,
            "--port",
            str(PORT),
        ]
    print("Starting uvicorn (no --reload)...")
    if _use_tunnel:
        print(f"Open the tunnel URL in a browser (not {LOCAL_ORIGIN}) to Connect PostHog.")
    else:
        print(f"App: {LOCAL_ORIGIN}  (pass --tunnel for OAuth / PostHog connect)")
    return subprocess.Popen(cmd, cwd=ROOT)


def _handle_signal(_signum: int, _frame: object) -> None:
    cleanup()
    sys.exit(0)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Start the Helix measurement lab. Use --tunnel only when you need OAuth.",
    )
    parser.add_argument(
        "--tunnel",
        action="store_true",
        help="Kill leftover cloudflared, open a new quick tunnel, and set APP_BASE_URL (required for PostHog OAuth).",
    )
    return parser.parse_args(argv)


def main() -> None:
    global _tunnel_proc, _uvicorn_proc, _use_tunnel
    os.chdir(ROOT)
    args = parse_args()
    _use_tunnel = args.tunnel

    kill_listeners_on_port(PORT)
    time.sleep(0.4)
    ensure_env_file()
    ensure_fernet_key()

    atexit.register(cleanup)
    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    if _use_tunnel:
        cloudflared = require_cloudflared()
        kill_existing_cloudflared()
        time.sleep(0.4)
        _tunnel_proc, url = start_tunnel(cloudflared)
        upsert_env("APP_BASE_URL", url)
        print(f"Updated APP_BASE_URL in {ENV_PATH.name}")
    else:
        print("Skipping Cloudflare tunnel. Use --tunnel when connecting PostHog OAuth.")

    _uvicorn_proc = start_app()
    code = _uvicorn_proc.wait()
    cleanup()
    raise SystemExit(code or 0)


if __name__ == "__main__":
    main()
