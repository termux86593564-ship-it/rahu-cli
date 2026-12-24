#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
===============================================================================
RAHU CLI — GitHub 1-Command Auto-TUI & Bot Engine for Termux (v1.3.2 Audited)
===============================================================================
Zero external dependencies (Python 3 stdlib only).
Round-2 Audited Fixes (v1.3.2):
  • Session Collision Lock & Vault Dedup now hash the actual `session_string`
    (prevents bypass when Vault + Legacy /sdcard both hold the same account)
  • AST third-party import scanner auto-detects undeclared libs (e.g. `PIL` in
    `tg_video_poster.rahu.py`) so fresh Termux never hits ModuleNotFoundError
  • Termux APT prebuilt installer strictly gated by `is_termux()` (safe on
    Ubuntu/Debian/Colab too)
  • Quick-Run preset validates that saved `file`/`files` still exist on disk
    before launching, prompting only for deleted/missing files
  • `cmd_logs()` detects 2 MB log rotation via inode check and auto-reopens
  • `cmd_update()` compiles downloaded `.py` files before atomic replace so a
    partial/corrupt download can NEVER brick the CLI
  • Interactive `[P]` Bot Manager allows tailing logs / stopping daemons inside
    the menu; typing `clear` removes optional saved secrets
===============================================================================
"""

import ast
import os
import re
import sys
import json
import time
import shutil
import signal
import hashlib
import fnmatch
import subprocess
import urllib.request
from typing import Any, Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# 1. CONSTANTS, PATHS & ANSI PALETTE
# ---------------------------------------------------------------------------
CLI_VERSION = "1.3.2"
DEFAULT_REPO = "termux86593564-ship-it/rahu-cli"
DEFAULT_BRANCH = "main"
SECRET_SENTINEL = "__SECRET_REF__"

HOME_DIR = os.path.expanduser("~")
RAHU_HOME = os.path.join(HOME_DIR, ".rahu_cli")
CORE_DIR = os.path.join(RAHU_HOME, "core")
BRAINS_DIR = os.path.join(RAHU_HOME, "brains")
SESSIONS_DIR = os.path.join(RAHU_HOME, "sessions")
PRESETS_DIR = os.path.join(RAHU_HOME, "presets")
LOCKS_DIR = os.path.join(RAHU_HOME, "locks")
LOGS_DIR = os.path.join(RAHU_HOME, "logs")
WORK_ROOT = os.path.join(RAHU_HOME, "work")

CONFIG_FILE = os.path.join(RAHU_HOME, "config.json")
CATALOG_FILE = os.path.join(RAHU_HOME, "catalog.json")
SECRETS_FILE = os.path.join(RAHU_HOME, "secrets.json")
DAEMONS_FILE = os.path.join(RAHU_HOME, "daemons.json")
DEFAULT_SESSION_FILE = os.path.join(SESSIONS_DIR, "default.txt")
RUNNER_SCRIPT = os.path.join(CORE_DIR, "runner.py")

LEGACY_SESSION_DIRS = [
    "/storage/emulated/0/TG_Service/session",
    "/sdcard/TG_Service/session",
]
LEGACY_SESSION_FILES = [
    "/storage/emulated/0/Download/Rahu/phone_auth.json",
    "/sdcard/Download/Rahu/phone_auth.json",
]

# Prebuilt Termux APT packages (used ONLY when running inside Termux)
TERMUX_APT_MAP = {
    "pillow": "python-pillow",
    "pil": "python-pillow",
    "cryptography": "python-cryptography",
    "lxml": "python-lxml",
    "numpy": "python-numpy",
    "ffmpeg": "ffmpeg",
    "node": "nodejs-lts",
    "nodejs": "nodejs-lts",
}

# Import module name -> pip package name (for AST undeclared import detection)
IMPORT_TO_PKG_MAP = {
    "PIL": "Pillow",
    "yt_dlp": "yt-dlp",
    "telethon": "telethon",
    "requests": "requests",
    "pypdf": "pypdf",
    "bs4": "beautifulsoup4",
    "yaml": "PyYAML",
    "aiohttp": "aiohttp",
    "httpx": "httpx",
    "qrcode": "qrcode",
    "openpyxl": "openpyxl",
    "mutagen": "mutagen",
    "telegram": "python-telegram-bot",
    "cryptography": "cryptography",
}

# pip package name -> Python import module name
LIB_IMPORT_MAP = {
    "pillow": "PIL",
    "pil": "PIL",
    "yt-dlp": "yt_dlp",
    "beautifulsoup4": "bs4",
    "python-telegram-bot": "telegram",
    "pyyaml": "yaml",
    "pycryptodome": "Crypto",
}

# Static security audit patterns for untrusted external URLs / local scripts
RED_FLAG_PATTERNS = [
    ("Obfuscated Code (base64 + exec/eval)", r"(?:b64decode|zlib\.decompress)[\s\S]{0,120}(?:exec|eval)\s*\("),
    ("Destructive File Deletion (rm -rf / rmtree)", r"(?:rm\s+-rf\s+/|shutil\.rmtree\s*\()"),
    ("RAHU Vault Access (.rahu_cli/sessions or secrets)", r"\.rahu_cli[/\\](?:sessions|secrets\.json)"),
    ("DCIM/Camera Exfiltration Pattern", r"(?:/DCIM|/Pictures)[\s\S]{0,300}(?:requests\.post|send_file|sendDocument)"),
]

# ANSI Terminal Styling (Tactical Neon Emerald)
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_GREEN = "\033[1;32m"
C_CYAN = "\033[1;36m"
C_YELLOW = "\033[1;33m"
C_RED = "\033[1;31m"
C_DIM = "\033[0;90m"


# ---------------------------------------------------------------------------
# 2. ENVIRONMENT, ATOMIC I/O & MYANMAR-SAFE TERMINAL DISPLAY HELPERS
# ---------------------------------------------------------------------------
def is_termux() -> bool:
    return bool(os.environ.get("TERMUX_VERSION")) or os.path.isdir("/data/data/com.termux")


def ensure_dirs() -> None:
    for d in (RAHU_HOME, CORE_DIR, BRAINS_DIR, SESSIONS_DIR, PRESETS_DIR, LOCKS_DIR, LOGS_DIR, WORK_ROOT):
        os.makedirs(d, exist_ok=True)
    for priv in (RAHU_HOME, SESSIONS_DIR, PRESETS_DIR):
        try:
            os.chmod(priv, 0o700)
        except OSError:
            pass


def term_width() -> int:
    """Measure real phone Termux width safely so borders never wrap ugly."""
    cols = shutil.get_terminal_size((48, 24)).columns
    return max(38, min(74, cols))


def print_banner(title: str, subtitle: str = "") -> None:
    """Open-right tactical HUD banner (never misaligns with Myanmar Unicode/Emoji)."""
    w = term_width()
    rule = "━" * w
    print(f"\n{C_GREEN}{rule}{C_RESET}")
    print(f"{C_GREEN}┃{C_RESET} {C_BOLD}⚡ {title}{C_RESET}")
    if subtitle:
        print(f"{C_GREEN}┃{C_RESET} {C_DIM}{subtitle}{C_RESET}")
    print(f"{C_GREEN}{rule}{C_RESET}")


def print_box(title: str, body: str, color: str = C_GREEN) -> None:
    """Open-right Neon summary box (Myanmar/Emoji width-safe)."""
    w = term_width()
    rule = "═" * w
    print(f"\n{color}{rule}{C_RESET}")
    print(f"{color}║{C_RESET} {C_BOLD}{title}{C_RESET}")
    print(f"{color}{'─' * w}{C_RESET}")
    for ln in str(body or "").splitlines():
        print(f"{color}║{C_RESET} {ln}")
    print(f"{color}{rule}{C_RESET}\n")


def load_json_safe(path: str, default: Any) -> Any:
    if not os.path.isfile(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json_atomic(path: str, data: Any, mode: int = 0o600) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def format_bytes(num_bytes: int) -> str:
    size = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{size:.1f} GB"


def format_uptime(start_ts: float) -> str:
    sec = max(0, int(time.time() - start_ts))
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d > 0:
        return f"{d}d {h}h"
    if h > 0:
        return f"{h}h {m}m"
    return f"{m}m {s}s"


def mask_secret(val: str) -> str:
    v = (val or "").strip()
    if len(v) <= 8:
        return "*" * max(4, len(v))
    return f"{v[:5]}...{v[-4:]}"


def resolve_output_dir() -> str:
    for cand in (
        "/storage/emulated/0/Download/Rahu",
        "/sdcard/Download/Rahu",
        os.path.join(HOME_DIR, "storage", "shared", "Download", "Rahu"),
        os.path.join(RAHU_HOME, "outputs"),
    ):
        try:
            os.makedirs(cand, exist_ok=True)
            probe = os.path.join(cand, ".rahu_cli_probe")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
            return cand
        except OSError:
            continue
    out = os.path.join(RAHU_HOME, "outputs")
    os.makedirs(out, exist_ok=True)
    return out


def trigger_media_scan(folder: str) -> None:
    """Refresh Android Gallery MediaStore after downloading/compressing files."""
    if shutil.which("termux-media-scan") and os.path.isdir(folder):
        try:
            subprocess.Popen(
                ["termux-media-scan", "-r", folder],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 3. PID VERIFICATION, WAKE-LOCK & IDENTITY-BASED SESSION COLLISION LOCKS
# ---------------------------------------------------------------------------
def is_rahu_pid_alive(pid: int) -> bool:
    """
    Check whether `pid` is alive AND actually belongs to a RAHU process.
    Defeats Android/Linux PID-recycling stale locks.
    """
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False

    cmdline_path = f"/proc/{pid}/cmdline"
    if os.path.isfile(cmdline_path):
        try:
            raw = open(cmdline_path, "rb").read().decode("utf-8", errors="ignore").lower()
            if raw and not any(k in raw for k in ("python", "runner.py", "rahu", "node", "bash")):
                return False
        except OSError:
            pass
    return True


def get_active_daemons() -> Dict[str, dict]:
    """Load daemons.json and auto-prune any dead/stale entries."""
    raw = load_json_safe(DAEMONS_FILE, {})
    if not isinstance(raw, dict):
        return {}
    alive: Dict[str, dict] = {}
    changed = False
    for did, info in raw.items():
        pid = int(info.get("pid", 0)) if isinstance(info, dict) else 0
        if is_rahu_pid_alive(pid):
            alive[did] = info
        else:
            changed = True
            slock = info.get("session_lock") if isinstance(info, dict) else ""
            if slock and os.path.isfile(slock):
                try:
                    os.remove(slock)
                except OSError:
                    pass
    if changed:
        save_json_atomic(DAEMONS_FILE, alive)
    return alive


def acquire_wake_lock() -> None:
    if shutil.which("termux-wake-lock"):
        try:
            subprocess.run(["termux-wake-lock"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except Exception:
            pass


def maybe_release_wake_lock() -> None:
    """Release wake-lock only when ZERO 24/7 background daemons remain running."""
    if not get_active_daemons() and shutil.which("termux-wake-unlock"):
        try:
            subprocess.run(["termux-wake-unlock"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except Exception:
            pass


def session_identity_hash(session_file: str) -> str:
    """
    Hash the actual `session_string` inside the JSON (falling back to realpath).
    Guarantees two copies of the same Telegram account in Vault & /sdcard share
    the EXACT same collision lock!
    """
    data = load_json_safe(session_file, {})
    if isinstance(data, dict):
        ss = str(data.get("session_string") or "").strip()
        if ss:
            return hashlib.sha256(ss.encode("utf-8")).hexdigest()[:20]
    real = os.path.realpath(session_file)
    return hashlib.sha256(real.encode("utf-8")).hexdigest()[:20]


def session_lock_path(session_file: str) -> str:
    return os.path.join(LOCKS_DIR, f"sess_{session_identity_hash(session_file)}.lock")


def check_session_lock(session_file: str) -> Optional[dict]:
    """Return active lock info dict if another alive RAHU process holds this session."""
    if not session_file:
        return None
    lpath = session_lock_path(session_file)
    if not os.path.isfile(lpath):
        return None
    info = load_json_safe(lpath, {})
    pid = int(info.get("pid", 0)) if isinstance(info, dict) else 0
    if is_rahu_pid_alive(pid):
        return info
    try:
        os.remove(lpath)
    except OSError:
        pass
    return None


def write_session_lock(session_file: str, pid: int, brain_name: str, daemon_id: str = "") -> str:
    lpath = session_lock_path(session_file)
    save_json_atomic(lpath, {
        "pid": pid,
        "brain": brain_name,
        "daemon_id": daemon_id,
        "session_file": os.path.realpath(session_file),
        "started_at": time.time(),
    })
    return lpath


# ---------------------------------------------------------------------------
# 4. DUAL-CDN GITHUB FETCHER & OFFLINE-FIRST CATALOG
# ---------------------------------------------------------------------------
def get_repo_config() -> Tuple[str, str]:
    cfg = load_json_safe(CONFIG_FILE, {})
    repo = os.environ.get("RAHU_REPO") or cfg.get("repo") or DEFAULT_REPO
    branch = os.environ.get("RAHU_BRANCH") or cfg.get("branch") or DEFAULT_BRANCH
    return str(repo).strip(), str(branch).strip()


def fetch_url_text(url: str, timeout: int = 18) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": f"RAHU-CLI/{CLI_VERSION}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    text = raw.decode("utf-8", errors="replace")
    low = text[:250].lower()
    if "<!doctype html" in low or "<html" in low:
        raise RuntimeError("HTML block page received instead of raw file (check Internet/VPN).")
    return text


def fetch_repo_text(rel_path: str) -> str:
    """Download file from GitHub Raw with automatic jsDelivr CDN fallback."""
    repo, branch = get_repo_config()
    if "YOUR_GITHUB_USER" in repo:
        raise RuntimeError(
            "GitHub Repo မသတ်မှတ်ရသေးပါ (run.sh ထဲတွင် YOUR_GITHUB_USER ကို မိမိ GitHub Username ပြောင်းပါ)။"
        )
    ts = int(time.time())
    urls = [
        f"https://raw.githubusercontent.com/{repo}/{branch}/{rel_path}?t={ts}",
        f"https://cdn.jsdelivr.net/gh/{repo}@{branch}/{rel_path}",
    ]
    last_err = None
    for u in urls:
        try:
            return fetch_url_text(u)
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"GitHub မှ '{rel_path}' ဆွဲမရပါ ({last_err})")


def load_catalog(force_refresh: bool = False) -> dict:
    """Offline-first catalog loader."""
    if not force_refresh and os.path.isfile(CATALOG_FILE):
        cached = load_json_safe(CATALOG_FILE, {})
        if isinstance(cached, dict) and cached.get("brains"):
            return cached
    try:
        txt = fetch_repo_text("catalog.json")
        data = json.loads(txt)
        if isinstance(data, dict) and data.get("brains"):
            save_json_atomic(CATALOG_FILE, data, mode=0o644)
            return data
    except Exception as exc:
        if force_refresh:
            print(f"{C_YELLOW}[WARN] Catalog refresh failed: {exc}{C_RESET}")
    return load_json_safe(CATALOG_FILE, {"brains": {}})


def _find_cached_brain(key: str) -> Optional[str]:
    for ext in (".rahu.py", ".py", ".sh", ".js", ".html"):
        p = os.path.join(BRAINS_DIR, f"{key}{ext}")
        if os.path.isfile(p):
            return p
    return None


def resolve_brain_source(target: str, force_update: bool = False) -> Tuple[str, str, bool]:
    """
    Resolve a brain argument into (local_file_path, short_key, is_verified_official).
    Supports local file path, direct URL, or catalog short name (Offline-First).
    """
    expanded = os.path.expanduser(target)
    if os.path.isfile(expanded):
        key = re.sub(r"[^a-zA-Z0-9_-]", "_", os.path.splitext(os.path.basename(expanded))[0]).lower()
        return os.path.abspath(expanded), key, False

    if target.startswith(("http://", "https://")):
        print(f"{C_CYAN}[FETCH] Downloading external brain...{C_RESET}")
        code = fetch_url_text(target, timeout=25)
        digest = hashlib.sha1(target.encode("utf-8")).hexdigest()[:10]
        ext = ".sh" if target.lower().endswith(".sh") else (".js" if target.lower().endswith(".js") else ".rahu.py")
        dest = os.path.join(BRAINS_DIR, f"ext_{digest}{ext}")
        with open(dest, "w", encoding="utf-8") as f:
            f.write(code)
        return dest, f"ext_{digest}", False

    key = re.sub(r"\.(?:rahu\.py|py|sh|js|html)$", "", target.strip().lower())
    existing_cached = _find_cached_brain(key)
    if existing_cached and not force_update:
        return existing_cached, key, True

    catalog = load_catalog(force_refresh=force_update)
    brains_map = catalog.get("brains") or {}
    entry = brains_map.get(key)

    if not entry and not force_update:
        catalog = load_catalog(force_refresh=True)
        brains_map = catalog.get("brains") or {}
        entry = brains_map.get(key)

    if not entry:
        if existing_cached:
            return existing_cached, key, True
        avail = ", ".join(sorted(brains_map.keys())) or "(none)"
        raise FileNotFoundError(
            f"Brain '{target}' ကို မတွေ့ပါ။\nအသုံးပြုနိုင်သော Brain များ: {avail}"
        )

    rel_file = entry.get("file") or f"brains/{key}.rahu.py"
    low_rel = rel_file.lower()
    out_ext = ".rahu.py" if low_rel.endswith(".rahu.py") else (os.path.splitext(low_rel)[1] or ".rahu.py")
    cached_path = os.path.join(BRAINS_DIR, f"{key}{out_ext}")

    print(f"{C_CYAN}[SYNC] Pulling '{key}' ({rel_file}) from GitHub...{C_RESET}")
    code = fetch_repo_text(rel_file)
    if out_ext.endswith(".py"):
        compile(code, rel_file, "exec")
    with open(cached_path, "w", encoding="utf-8") as f:
        f.write(code)
    return cached_path, key, True


# ---------------------------------------------------------------------------
# 5. `# @rahu` METADATA PARSER, AST SCANNERS & STATIC SECURITY SCANNER
# ---------------------------------------------------------------------------
def parse_brain_metadata(script_path: str) -> Tuple[dict, str]:
    """
    BOM-safe parser for `# @rahu {...}` JSON header (also supports `<!-- @rahu -->`
    and legacy `# @input:` / `os.environ.get` fallback).
    """
    with open(script_path, "r", encoding="utf-8", errors="replace") as f:
        code = f.read().lstrip("\ufeff")

    lines = code.splitlines()
    meta: Optional[dict] = None

    for ln in lines[:5]:
        m_py = re.match(r"^\s*(?:#|//)\s*@rahu\s+(\{.*\})\s*$", ln)
        m_html = re.match(r"^\s*<!--\s*@rahu\s+(\{.*\})\s*-->\s*$", ln)
        m = m_py or m_html
        if m:
            try:
                parsed = json.loads(m.group(1))
                if isinstance(parsed, dict):
                    meta = parsed
                    break
            except json.JSONDecodeError as exc:
                print(f"{C_YELLOW}[WARN] # @rahu JSON parse error: {exc} (using fallback scan){C_RESET}")

    if meta is None:
        ext = os.path.splitext(script_path)[1].lower()
        engine = "html" if ext in (".html", ".htm") else ("sh" if ext == ".sh" else ("js" if ext == ".js" else "python"))
        ui_fields: List[dict] = []
        seen_keys = set()

        for ln in lines[:12]:
            mi = re.match(r"^\s*#\s*@input\s*:\s*(.+)$", ln, flags=re.IGNORECASE)
            if mi:
                for k in re.split(r"[,;\s]+", mi.group(1).strip()):
                    k = k.strip()
                    if k and k not in seen_keys:
                        seen_keys.add(k)
                        ui_fields.append({"key": k, "label": k, "type": "text", "required": False})

        if not ui_fields and engine == "python":
            for m_env in re.finditer(r'os\.(?:environ\.get|getenv)\(\s*["\']([A-Z][A-Z0-9_]{1,40})["\']', code):
                k = m_env.group(1)
                if k in ("RAHU_OUTPUT_DIR", "PATH", "HOME", "PR
