#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
===============================================================================
RAHU CLI — Isolated Subprocess Runner & 2 MB Rolling Log Guard (core/runner.py)
v1.3.1 Audited:
  1. Injects `core/` into sys.path[0] so `import rahu_native` always resolves.
  2. Forces UTF-8 unbuffered line output on stdout/stderr.
  3. Provides a 2 MB rolling log writer with `.encoding` / `.errors` attributes
     so `yt-dlp`, `telethon`, and `tqdm` never hit AttributeError in daemon mode.
  4. Patches `builtins.input()` when stdout is piped so dynamic prompts flush
     immediately instead of deadlocking inside pipe buffer.
  5. Guarantees session lockfile & daemon state cleanup on normal exit/SIGTERM.
===============================================================================
"""

import os
import sys
import json
import runpy
import atexit
import signal
import builtins
import argparse
import threading
from datetime import datetime


class RollingLogWriter:
    """Thread-safe stream writer with strict size cap and 1-file rotation (.log.1)."""

    encoding = "utf-8"
    errors = "replace"

    def __init__(self, log_path: str, max_bytes: int = 2 * 1024 * 1024):
        self.log_path = log_path
        self.backup_path = log_path + ".1"
        self.max_bytes = max(128 * 1024, int(max_bytes))
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
        self._fp = open(self.log_path, "a", encoding="utf-8", errors="replace", buffering=1)

    def _rotate_if_needed(self) -> None:
        try:
            self._fp.flush()
            if os.path.getsize(self.log_path) >= self.max_bytes:
                self._fp.close()
                if os.path.exists(self.backup_path):
                    try:
                        os.remove(self.backup_path)
                    except OSError:
                        pass
                os.replace(self.log_path, self.backup_path)
                self._fp = open(self.log_path, "a", encoding="utf-8", errors="replace", buffering=1)
                self._fp.write(f"--- [LOG ROTATED {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] ---\n")
        except OSError:
            pass

    def write(self, text: str) -> int:
        if not text:
            return 0
        with self._lock:
            try:
                self._fp.write(str(text))
                self._fp.flush()
                if "\n" in str(text):
                    self._rotate_if_needed()
            except Exception:
                pass
        return len(str(text))

    def writelines(self, lines) -> None:
        for ln in lines:
            self.write(ln)

    def flush(self) -> None:
        with self._lock:
            try:
                self._fp.flush()
            except Exception:
                pass

    def isatty(self) -> bool:
        return False

    def close(self) -> None:
        with self._lock:
            try:
                self._fp.flush()
                self._fp.close()
            except Exception:
                pass


def configure_utf8_streams() -> None:
    """Ensure Burmese Unicode never throws UnicodeEncodeError in Termux."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:
            pass


def patch_piped_input() -> None:
    """
    When stdout is piped into rahu_cli.py for progress rendering, Python's
    default `input(prompt)` writes prompt without newline, causing pipes to
    buffer it. Flushing with an explicit marker prevents OTP/REPL freezes.
    """
    if sys.stdout.isatty():
        return

    def _safe_input(prompt: object = "") -> str:
        text = str(prompt or "")
        if text:
            sys.stdout.write(f"[RAHU_PROMPT] {text}\n")
            sys.stdout.flush()
        line = sys.stdin.readline()
        if line == "":
            raise EOFError("EOF when reading input")
        return line.rstrip("\r\n")

    builtins.input = _safe_input


def remove_file_quiet(path: str) -> None:
    if path and os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


def mark_daemon_stopped(daemons_file: str, daemon_id: str) -> None:
    """Remove finished/exited daemon entry atomically from daemons.json."""
    if not daemons_file or not daemon_id or not os.path.isfile(daemons_file):
        return
    try:
        with open(daemons_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
        entry = data.get(daemon_id)
        if isinstance(entry, dict) and int(entry.get("pid", 0)) == os.getpid():
            data.pop(daemon_id, None)
            tmp = f"{daemons_file}.tmp.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, daemons_file)
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="RAHU CLI Brain Execution Wrapper")
    parser.add_argument("--script", required=True, help="Path to target .rahu.py brain")
    parser.add_argument("--workdir", required=True, help="Isolated per-brain working directory")
    parser.add_argument("--log-file", default="", help="Enable 2MB rolling log file (daemon mode)")
    parser.add_argument("--max-log-mb", type=float, default=2.0, help="Max MB per rolling log file")
    parser.add_argument("--session-lock", default="", help="Session lock file path to release on exit")
    parser.add_argument("--daemons-file", default="", help="daemons.json registry path")
    parser.add_argument("--daemon-id", default="", help="Daemon identifier in daemons.json")
    args = parser.parse_args()

    # Put core/ directory first on sys.path so `import rahu_native` works
    core_dir = os.path.dirname(os.path.abspath(__file__))
    if core_dir not in sys.path:
        sys.path.insert(0, core_dir)

    configure_utf8_streams()

    log_writer = None
    if args.log_file:
        max_bytes = int(max(0.25, args.max_log_mb) * 1024 * 1024)
        log_writer = RollingLogWriter(args.log_file, max_bytes=max_bytes)
        sys.stdout = log_writer
        sys.stderr = log_writer
        print(
            f"\n=== [RAHU DAEMON STARTED] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} "
            f"| PID={os.getpid()} | Script={os.path.basename(args.script)} ===",
            flush=True,
        )
    else:
        patch_piped_input()

    def _cleanup() -> None:
        remove_file_quiet(args.session_lock)
        mark_daemon_stopped(args.daemons_file, args.daemon_id)
        if log_writer is not None:
            print(
                f"=== [RAHU DAEMON EXITED] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===",
                flush=True,
            )
            log_writer.close()

    atexit.register(_cleanup)

    def _sig_handler(signum, frame):
        print(f"\n[STOP] Received signal {signum} -> shutting down cleanly...", flush=True)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _sig_handler)
    signal.signal(signal.SIGINT, _sig_handler)

    os.makedirs(args.workdir, exist_ok=True)
    os.chdir(args.workdir)

    script_abs = os.path.abspath(args.script)
    sys.argv = [script_abs]

    try:
        runpy.run_path(script_abs, run_name="__main__")
    except SystemExit:
        raise
    except KeyboardInterrupt:
        print("\n[STOP] Interrupted by user.", flush=True)
        sys.exit(130)
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
    
