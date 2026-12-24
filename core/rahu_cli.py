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
                if k in ("RAHU_OUTPUT_DIR", "PATH", "HOME", "PREFIX") or k in seen_keys:
                    continue
                seen_keys.add(k)
                ftype = "secret" if any(s in k for s in ("TOKEN", "KEY", "HASH", "PASS", "SECRET")) else "text"
                ui_fields.append({"key": k, "label": k, "type": ftype, "required": False})

        meta = {
            "v": 2,
            "id": re.sub(r"[^a-zA-Z0-9_-]", "_", os.path.splitext(os.path.basename(script_path))[0]).lower(),
            "name": os.path.basename(script_path),
            "desc": "Custom Script",
            "engine": engine,
            "mode": "oneshot",
            "libs": [],
            "sys_deps": [],
            "ui": ui_fields,
        }

    meta.setdefault("id", os.path.splitext(os.path.basename(script_path))[0])
    meta.setdefault("name", meta["id"])
    meta.setdefault("desc", "")
    meta.setdefault("engine", "python")
    meta.setdefault("mode", "oneshot")
    meta.setdefault("libs", [])
    meta.setdefault("sys_deps", [])
    meta.setdefault("ui", [])
    return meta, code


def script_uses_stdin_input(code: str, engine: str) -> bool:
    """Use Python AST to detect real `input()` calls (ignores comments/docstrings)."""
    if engine != "python":
        return False
    try:
        tree = ast.parse(code)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name) and fn.id == "input":
                    return True
                if isinstance(fn, ast.Attribute) and fn.attr == "input":
                    return True
        return False
    except SyntaxError:
        return bool(re.search(r"^\s*[^#\n]*\binput\s*\(", code, flags=re.MULTILINE))


def detect_imported_packages(code: str, engine: str) -> List[str]:
    """
    AST-scan top-level Python imports so undeclared dependencies (e.g. `from PIL
    import Image` in APK-era brains) are still auto-installed cleanly on Termux.
    """
    if engine != "python":
        return []
    detected: List[str] = []
    seen: Set[str] = set()
    try:
        tree = ast.parse(code)
        for node in ast.walk(tree):
            mods: List[str] = []
            if isinstance(node, ast.Import):
                mods = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                mods = [node.module.split(".")[0]]
            for m in mods:
                pkg = IMPORT_TO_PKG_MAP.get(m)
                if pkg and pkg.lower() not in seen:
                    seen.add(pkg.lower())
                    detected.append(pkg)
    except SyntaxError:
        pass
    return detected


def scan_untrusted_code(code: str, is_verified: bool) -> bool:
    """Static security scan for external URL / local scripts."""
    if is_verified:
        return True

    hits = []
    for label, pattern in RED_FLAG_PATTERNS:
        if re.search(pattern, code, flags=re.IGNORECASE):
            hits.append(label)

    if not hits:
        return True

    body = "ဤပြင်ပဖိုင်တွင် အန္တရာယ်ရှိနိုင်သော Code များ တွေ့ရှိရပါသည်:\n" + "\n".join(f"• {h}" for h in hits)
    body += "\n\nမသေချာပါက မ Run ပါနှင့် (Default: N)!"
    print_box("🛡️ SECURITY RISK DETECTED", body, color=C_RED)
    ans = input(f"{C_RED}ဆက်လက် Run လိုပါသလား? [y/N]: {C_RESET}").strip().lower()
    return ans in ("y", "yes")


# ---------------------------------------------------------------------------
# 6. LAZY DEPENDENCY INSTALLER (TERMUX-GATED PREBUILT MAP + AST IMPORTS)
# ---------------------------------------------------------------------------
def is_python_module_installed(pkg_name: str) -> bool:
    mod_name = LIB_IMPORT_MAP.get(pkg_name.lower(), pkg_name.replace("-", "_"))
    try:
        __import__(mod_name)
        return True
    except ImportError:
        return False


def apt_install_termux(apt_pkgs: List[str]) -> None:
    if not apt_pkgs or not is_termux() or not shutil.which("apt-get"):
        return
    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    cmd = [
        "apt-get", "install", "-y", "-qq",
        "-o", "Dpkg::Options::=--force-confdef",
        "-o", "Dpkg::Options::=--force-confold",
        *apt_pkgs,
    ]
    print(f"{C_CYAN}[APT] Installing prebuilt Termux packages: {', '.join(apt_pkgs)}...{C_RESET}")
    subprocess.run(["apt-get", "update", "-qq"], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    res = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL)
    subprocess.run(["apt-get", "clean"], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if res.returncode != 0:
        raise RuntimeError(
            f"Termux package install failed ({', '.join(apt_pkgs)}). "
            "Termux တွင် 'termux-change-repo' ဖြင့် Mirror ပြောင်းပြီး ပြန်စမ်းပါ။"
        )


def ensure_brain_dependencies(meta: dict, code: str) -> None:
    """Lazy-install declared AND AST-detected Python/System dependencies."""
    engine = str(meta.get("engine") or "python").lower()
    declared = [str(x).strip() for x in (meta.get("libs") or []) if str(x).strip()]
    inferred = detect_imported_packages(code, engine)

    libs: List[str] = []
    seen_low: Set[str] = set()
    for lib in declared + inferred:
        low = lib.lower()
        if low not in seen_low:
            seen_low.add(low)
            libs.append(lib)

    sys_deps = [str(x).strip() for x in (meta.get("sys_deps") or []) if str(x).strip()]
    if engine == "js" and not shutil.which("node"):
        sys_deps.append("nodejs")

    in_termux = is_termux()
    apt_needed: List[str] = []
    pip_needed: List[str] = []

    for dep in sys_deps:
        dep_low = dep.lower()
        bin_name = "node" if dep_low in ("node", "nodejs") else dep_low
        if not shutil.which(bin_name):
            if in_termux:
                apt_pkg = TERMUX_APT_MAP.get(dep_low, dep_low)
                if apt_pkg not in apt_needed:
                    apt_needed.append(apt_pkg)
            else:
                print(f"{C_YELLOW}[WARN] System binary '{bin_name}' မတွေ့ပါ — ကျေးဇူးပြု၍ သွင်းထားပါ။{C_RESET}")

    for lib in libs:
        low = lib.lower()
        if low == "telethon" and in_termux and not is_python_module_installed("cryptography"):
            if "python-cryptography" not in apt_needed:
                apt_needed.append("python-cryptography")

        if is_python_module_installed(lib):
            continue

        if in_termux and low in TERMUX_APT_MAP and shutil.which("apt-get"):
            apt_pkg = TERMUX_APT_MAP[low]
            if apt_pkg not in apt_needed:
                apt_needed.append(apt_pkg)
        else:
            pip_needed.append(lib)

    if apt_needed:
        apt_install_termux(apt_needed)

    if pip_needed:
        print(f"{C_CYAN}[PIP] Installing Python libs (no-cache): {', '.join(pip_needed)}...{C_RESET}")
        res = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--no-cache-dir", "-q", *pip_needed],
            stdin=subprocess.DEVNULL,
        )
        if res.returncode != 0:
            raise RuntimeError(f"pip install failed for: {', '.join(pip_needed)}")
        print(f"{C_GREEN}[OK] Dependencies ready.{C_RESET}")


# ---------------------------------------------------------------------------
# 7. PRIVATE TELEGRAM SESSION VAULT (DEDUP BY SESSION_STRING)
# ---------------------------------------------------------------------------
def discover_sessions() -> List[dict]:
    """
    List sessions in Private Vault plus legacy /sdcard dirs.
    Deduplicates by actual `session_string` hash (Vault always takes priority)
    so the same Telegram account never appears twice.
    """
    found: List[dict] = []
    seen_identities: Set[str] = set()

    def _inspect(path: str, source: str) -> None:
        real = os.path.realpath(path)
        if not os.path.isfile(real):
            return
        data = load_json_safe(real, {})
        if not isinstance(data, dict) or not data.get("session_string"):
            return
        ident = session_identity_hash(real)
        if ident in seen_identities:
            return
        seen_identities.add(ident)
        name = os.path.splitext(os.path.basename(real))[0]
        acc = data.get("account_name") or data.get("username") or data.get("phone") or name
        found.append({
            "name": name,
            "path": real,
            "ident": ident,
            "account": str(acc),
            "username": str(data.get("username") or ""),
            "phone": str(data.get("phone") or ""),
            "source": source,
        })

    if os.path.isdir(SESSIONS_DIR):
        for fn in sorted(os.listdir(SESSIONS_DIR)):
            if fn.endswith(".json"):
                _inspect(os.path.join(SESSIONS_DIR, fn), "vault")

    for ldir in LEGACY_SESSION_DIRS:
        if os.path.isdir(ldir):
            try:
                for fn in sorted(os.listdir(ldir)):
                    if fn.endswith(".json"):
                        _inspect(os.path.join(ldir, fn), "legacy")
            except OSError:
                pass

    for leg in LEGACY_SESSION_FILES:
        _inspect(leg, "legacy")

    return found


def get_default_session_path() -> str:
    sessions = discover_sessions()
    if not sessions:
        return ""
    if os.path.isfile(DEFAULT_SESSION_FILE):
        pref = open(DEFAULT_SESSION_FILE, "r", encoding="utf-8").read().strip()
        for s in sessions:
            if s["name"] == pref or s["path"] == pref or s["ident"] == pref:
                return s["path"]
    return sessions[0]["path"]


def pick_session_interactive(label: str, current_val: str = "", required: bool = False) -> str:
    """Interactive Telegram Account selector for `SESSION_FILE` inputs."""
    sessions = discover_sessions()
    def_path = current_val if (current_val and os.path.isfile(current_val)) else get_default_session_path()
    def_ident = session_identity_hash(def_path) if def_path else ""

    print(f"\n{C_CYAN}{label}{C_RESET}")
    if not sessions:
        print(f"  {C_YELLOW}(သိမ်းထားသော Session မတွေ့ပါ — `rahu tg_session` ဖြင့် Login ဝင်နိုင်သည်){C_RESET}")
        return input("  Path ရိုက်ထည့်ရန် (Enter=ကျော်မည်): ").strip()

    def_idx = 1
    for i, s in enumerate(sessions, 1):
        is_def = (s["ident"] == def_ident) if def_ident else (i == 1)
        if is_def:
            def_idx = i
        tag = f"{C_GREEN}[DEFAULT]{C_RESET}" if is_def else (f"{C_DIM}[sdcard]{C_RESET}" if s["source"] == "legacy" else "")
        lock_info = check_session_lock(s["path"])
        busy = f" {C_RED}[BUSY: {lock_info.get('brain')}]{C_RESET}" if lock_info else ""
        uname = f" ({s['username']})" if s["username"] else ""
        print(f"  [{i}] {s['account']}{uname} {tag}{busy}")
    if not required:
        print(f"  [0] {C_DIM}Skip / None{C_RESET}")

    ans = input(f"  Select account [0-{len(sessions)}] (Enter={def_idx}, or paste path): ").strip()
    if not ans:
        return sessions[def_idx - 1]["path"]
    if ans == "0" and not required:
        return ""
    if ans.isdigit() and 1 <= int(ans) <= len(sessions):
        return sessions[int(ans) - 1]["path"]
    return os.path.expanduser(ans)


def cmd_sessions() -> None:
    """Interactive Session Vault Manager (`rahu sessions`)."""
    while True:
        print_banner("TG SESSION VAULT", f"Private Dir: {SESSIONS_DIR} (chmod 700)")
        sessions = discover_sessions()
        def_path = get_default_session_path()
        def_ident = session_identity_hash(def_path) if def_path else ""

        if not sessions:
            print(f"  {C_YELLOW}Session ဖိုင် မရှိသေးပါ။{C_RESET}")
        else:
            for i, s in enumerate(sessions, 1):
                star = f"{C_GREEN}★{C_RESET}" if s["ident"] == def_ident else " "
                src = "Vault" if s["source"] == "vault" else "Legacy /sdcard"
                lock_info = check_session_lock(s["path"])
                busy = f" {C_RED}[IN USE]{C_RESET}" if lock_info else ""
                print(f"  {star} [{i}] {C_BOLD}{s['account']}{C_RESET} {s['username']} {C_DIM}({src}: {os.path.basename(s['path'])}){C_RESET}{busy}")

        print(f"\n  {C_CYAN}[A]{C_RESET} Add New Account (Login OTP)   {C_CYAN}[I]{C_RESET} Import Legacy /sdcard -> Vault")
        print(f"  {C_CYAN}[D]{C_RESET} Set Default Account           {C_CYAN}[X]{C_RESET} Delete Session   {C_CYAN}[Q]{C_RESET} Back")
        ch = input(f"\n{C_GREEN}Choice: {C_RESET}").strip().lower()

        if ch in ("q", ""):
            return
        if ch == "a":
            run_brain_flow("tg_session", force_update=False)
            import_legacy_sessions(silent_if_none=True)
        elif ch == "i":
            import_legacy_sessions(silent_if_none=False)
        elif ch == "d" and sessions:
            n = input(f"Default ထားမည့် နံပါတ် [1-{len(sessions)}]: ").strip()
            if n.isdigit() and 1 <= int(n) <= len(sessions):
                chosen = sessions[int(n) - 1]
                with open(DEFAULT_SESSION_FILE, "w", encoding="utf-8") as f:
                    f.write(chosen["ident"])
                print(f"{C_GREEN}[OK] Default account -> {chosen['account']}{C_RESET}")
        elif ch == "x" and sessions:
            n = input(f"ဖျက်မည့် နံပါတ် [1-{len(sessions)}]: ").strip()
            if n.isdigit() and 1 <= int(n) <= len(sessions):
                chosen = sessions[int(n) - 1]
                confirm = input(f"{C_RED}'{chosen['account']}' ({chosen['path']}) ကို ဖျက်မှာ သေချာလား? [y/N]: {C_RESET}").strip().lower()
                if confirm in ("y", "yes"):
                    try:
                        os.remove(chosen["path"])
                        print(f"{C_GREEN}[OK] Deleted.{C_RESET}")
                    except OSError as exc:
                        print(f"{C_RED}[ERR] {exc}{C_RESET}")


def import_legacy_sessions(silent_if_none: bool = False) -> None:
    imported = 0
    seen_ident: Set[str] = set()
    candidates = list(LEGACY_SESSION_FILES)
    for ldir in LEGACY_SESSION_DIRS:
        if os.path.isdir(ldir):
            try:
                for fn in sorted(os.listdir(ldir)):
                    if fn.endswith(".json"):
                        candidates.append(os.path.join(ldir, fn))
            except OSError:
                pass

    for leg in candidates:
        real = os.path.realpath(leg)
        if not os.path.isfile(real):
            continue
        data = load_json_safe(real, {})
        if not isinstance(data, dict) or not data.get("session_string"):
            continue
        ident = session_identity_hash(real)
        if ident in seen_ident:
            continue
        seen_ident.add(ident)
        uname = re.sub(r"[^a-zA-Z0-9_-]", "", str(data.get("username") or data.get("phone") or os.path.splitext(os.path.basename(real))[0])) or "main"
        dest = os.path.join(SESSIONS_DIR, f"{uname}.json")
        save_json_atomic(dest, data, mode=0o600)
        imported += 1
        print(f"{C_GREEN}[VAULT] Imported {os.path.basename(real)} -> {dest} (chmod 600){C_RESET}")
    if imported == 0 and not silent_if_none:
        print(f"{C_YELLOW}[INFO] /sdcard/TG_Service/session/ ထဲတွင် Session ဖိုင် မတွေ့ပါ။{C_RESET}")


# ---------------------------------------------------------------------------
# 8. SMART MULTI-FOLDER TERMINAL FILE PICKER
# ---------------------------------------------------------------------------
QUICK_FOLDERS = {
    "d": ("Download", ["/storage/emulated/0/Download", "/sdcard/Download", os.path.join(HOME_DIR, "storage/shared/Download")]),
    "r": ("Rahu", ["/storage/emulated/0/Download/Rahu", "/sdcard/Download/Rahu", os.path.join(HOME_DIR, "storage/shared/Download/Rahu")]),
    "t": ("Telegram", ["/storage/emulated/0/Download/Telegram", "/sdcard/Download/Telegram", "/storage/emulated/0/Android/media/org.telegram.messenger/Telegram/Telegram Documents"]),
    "c": ("Camera", ["/storage/emulated/0/DCIM/Camera", "/sdcard/DCIM/Camera"]),
    "s": ("Screenshots", ["/storage/emulated/0/Pictures/Screenshots", "/sdcard/Pictures/Screenshots", "/storage/emulated/0/DCIM/Screenshots"]),
}


def resolve_quick_folder(code: str) -> str:
    _, cands = QUICK_FOLDERS[code]
    for p in cands:
        if os.path.isdir(p):
            return p
    return cands[0]


def saved_file_value_exists(val: str, ftype: str) -> bool:
    """Verify whether a saved preset path (single file, JSON file array, or folder) still exists."""
    v = (val or "").strip()
    if not v:
        return False
    if ftype == "folder":
        return os.path.isdir(v)
    if ftype == "files":
        if v.startswith("["):
            try:
                arr = json.loads(v)
                return isinstance(arr, list) and any(os.path.isfile(str(p)) for p in arr)
            except Exception:
                return False
        return os.path.isfile(v) or os.path.isdir(v)
    return os.path.isfile(v)


def pick_files_interactive(label: str, multi: bool, required: bool, folder_only: bool = False, default_val: str = "") -> str:
    """Mobile-friendly multi-folder file picker with Quick Shortcuts & Range/Glob selection."""
    ftype = "folder" if folder_only else ("files" if multi else "file")
    if default_val and not saved_file_value_exists(default_val, ftype):
        default_val = ""

    cur_dir = resolve_quick_folder("r") if os.path.isdir(resolve_quick_folder("r")) else resolve_quick_folder("d")
    if not os.path.isdir(cur_dir):
        cur_dir = HOME_DIR

    print(f"\n{C_CYAN}{label}{C_RESET}")
    if default_val:
        prev_disp = default_val[:60] + ("..." if len(default_val) > 60 else "")
        print(f"  {C_DIM}Last: {prev_disp} (Enter=keep){C_RESET}")

    while True:
        print(f"  {C_DIM}Folder: {cur_dir}{C_RESET}")
        print(f"  Shortcuts: {C_GREEN}[D]{C_RESET}Download {C_GREEN}[R]{C_RESET}Rahu {C_GREEN}[T]{C_RESET}Telegram {C_GREEN}[C]{C_RESET}Camera {C_GREEN}[S]{C_RESET}Screens")

        if folder_only:
            ans = input("  Enter shortcut [D/R/T/C/S], paste path, or Enter=use current: ").strip()
            if not ans:
                return default_val or cur_dir
            if ans.lower() in QUICK_FOLDERS:
                cur_dir = resolve_quick_folder(ans.lower())
                continue
            cand = os.path.expanduser(ans)
            if os.path.isdir(cand):
                return cand
            print(f"  {C_RED}Folder မတွေ့ပါ: {cand}{C_RESET}")
            continue

        entries: List[Tuple[str, float, int]] = []
        try:
            for fn in os.listdir(cur_dir):
                if fn.startswith("."):
                    continue
                fp = os.path.join(cur_dir, fn)
                if os.path.isfile(fp):
                    st = os.stat(fp)
                    entries.append((fp, st.st_mtime, st.st_size))
        except OSError:
            pass

        entries.sort(key=lambda x: x[1], reverse=True)
        shown = entries[:15]

        if not shown:
            print(f"  {C_YELLOW}(ဤဖိုဒါထဲ ဖိုင်မရှိပါ — D/R/T/C/S ပြောင်းကြည့်ပါ သို့ Path Paste ချပါ){C_RESET}")
        else:
            for i, (fp, _, sz) in enumerate(shown, 1):
                name = os.path.basename(fp)
                if len(name) > 34:
                    name = name[:31] + "..."
                print(f"  [{i:2d}] {name} {C_DIM}({format_bytes(sz)}){C_RESET}")
            if len(entries) > len(shown):
                print(f"  {C_DIM}... +{len(entries) - len(shown)} more files (`all` သို့ `*.ext` သုံးနိုင်){C_RESET}")

        hint = "နံပါတ် (1 / 1-5 / 1,3 / all / *.pdf)" if multi else "နံပါတ် (1-15)"
        req_hint = "Enter=keep" if default_val else ("Required" if required else "Enter=skip")
        ans = input(f"  Pick {hint} / Shortcut / Path ({req_hint}): ").strip()

        if not ans:
            if default_val:
                return default_val
            if not required:
                return ""
            print(f"  {C_RED}ဖိုင်တစ်ခု ရွေးပေးရန် လိုအပ်ပါသည်။{C_RESET}")
            continue

        if ans.lower() in QUICK_FOLDERS:
            cur_dir = resolve_quick_folder(ans.lower())
            continue

        expanded = os.path.expanduser(ans.strip("'\""))
        if os.path.isdir(expanded):
            cur_dir = expanded
            continue
        if os.path.isfile(expanded):
            return json.dumps([expanded], ensure_ascii=False) if multi else expanded

        if multi and ans.lower() == "all":
            all_paths = [fp for fp, _, _ in entries]
            if all_paths:
                print(f"  {C_GREEN}✓ Selected all {len(all_paths)} file(s){C_RESET}")
                return json.dumps(all_paths, ensure_ascii=False)
            print(f"  {C_YELLOW}ဖိုင်မရှိပါ။{C_RESET}")
            continue

        if multi and ("*" in ans or "?" in ans):
            matched = [fp for fp, _, _ in entries if fnmatch.fnmatch(os.path.basename(fp).lower(), ans.lower())]
            if matched:
                print(f"  {C_GREEN}✓ Matched {len(matched)} file(s){C_RESET}")
                return json.dumps(matched, ensure_ascii=False)
            print(f"  {C_YELLOW}'{ans}' နှင့် ကိုက်သောဖိုင် မတွေ့ပါ။{C_RESET}")
            continue

        picked: List[str] = []
        valid_expr = True
        for part in re.split(r"[,\s]+", ans):
            if not part:
                continue
            m_rng = re.fullmatch(r"(\d+)-(\d+)", part)
            if m_rng and multi:
                a, b = int(m_rng.group(1)), int(m_rng.group(2))
                for idx in range(min(a, b), max(a, b) + 1):
                    if 1 <= idx <= len(shown):
                        picked.append(shown[idx - 1][0])
            elif part.isdigit() and 1 <= int(part) <= len(shown):
                picked.append(shown[int(part) - 1][0])
            else:
                valid_expr = False
                break

        if valid_expr and picked:
            dedup = list(dict.fromkeys(picked))
            print(f"  {C_GREEN}✓ Selected {len(dedup)} file(s){C_RESET}")
            return json.dumps(dedup, ensure_ascii=False) if multi else dedup[0]

        print(f"  {C_RED}ရွေးချယ်မှု မမှန်ပါ — နံပါတ် (သို့) D/R/T/C/S (သို့) ဖိုင် Path ထည့်ပါ။{C_RESET}")


# ---------------------------------------------------------------------------
# 9. AUTO-FORM ENGINE, MOBILE SECRET SCRUBBING & PRESET VALIDATION
# ---------------------------------------------------------------------------
def prompt_single_field(field: dict, prev_val: Optional[str], secrets_store: dict) -> str:
    """Render one `# @rahu` UI field cleanly in Termux Terminal."""
    key = str(field.get("key") or "").strip()
    label = str(field.get("label") or key)
    ftype = str(field.get("type") or "text").lower()
    required = bool(field.get("required", False))
    default_v = field.get("default")
    placeholder = str(field.get("placeholder") or "")

    # Special Telegram Session Vault selector
    if ftype == "file" and (key.upper() == "SESSION_FILE" or "session" in key.lower()):
        return pick_session_interactive(label, current_val=prev_val or "", required=required)

    # 1. SELECT (Numbered choices)
    if ftype == "select":
        options = [str(o) for o in (field.get("options") or [])]
        if not options:
            return prev_val or ""
        cur_def = prev_val if (prev_val in options) else (str(default_v) if str(default_v) in options else options[0])
        def_idx = options.index(cur_def) + 1
        print(f"\n{C_CYAN}{label}{C_RESET}")
        for i, opt in enumerate(options, 1):
            mark = f" {C_GREEN}(default){C_RESET}" if i == def_idx else ""
            print(f"  [{i}] {opt}{mark}")
        while True:
            ans = input(f"  Select [1-{len(options)}] (Enter={def_idx}): ").strip()
            if not ans:
                return options[def_idx - 1]
            if ans.isdigit() and 1 <= int(ans) <= len(options):
                return options[int(ans) - 1]
            if ans in options:
                return ans
            print(f"  {C_RED}1 မှ {len(options)} အတွင်း ရွေးပါ။{C_RESET}")

    # 2. TOGGLE (y/n)
    if ftype == "toggle":
        if prev_val is not None and prev_val != "":
            cur_b = str(prev_val).strip().lower() in ("true", "1", "yes", "y", "on")
        else:
            cur_b = bool(default_v)
        hint = "Y/n" if cur_b else "y/N"
        sub = f" {C_DIM}({placeholder}){C_RESET}" if placeholder else ""
        print(f"\n{C_CYAN}{label}{C_RESET}{sub}")
        ans = input(f"  Enable? [{hint}] (Enter={'Yes' if cur_b else 'No'}): ").strip().lower()
        if not ans:
            return "true" if cur_b else "false"
        return "true" if ans in ("y", "yes", "1", "true", "on") else "false"

    # 3. SECRET (Visible Paste -> Instant ANSI Line Scrub + Single-Source Vault)
    if ftype == "secret":
        saved = secrets_store.get(key, "") or (prev_val if prev_val and prev_val != SECRET_SENTINEL else "")
        print(f"\n{C_CYAN}🔐 {label}{C_RESET}")
        if saved:
            clr_tip = ", `clear`=ဖျက်" if not required else ""
            print(f"  {C_GREEN}Saved: {mask_secret(saved)}{C_RESET} {C_DIM}(Enter=အဟောင်းသုံး{clr_tip}, အသစ်ဆို Paste ချပါ){C_RESET}")
        while True:
            val = input("  Paste secret: ").strip()
            if val.lower() == "clear" and not required:
                secrets_store.pop(key, None)
                save_json_atomic(SECRETS_FILE, secrets_store, mode=0o600)
                print(f"  {C_YELLOW}✓ Secret cleared.{C_RESET}")
                return ""
            if val:
                sys.stdout.write("\033[1A\033[2K")
                sys.stdout.write(f"  {C_GREEN}✓ Secret accepted: {mask_secret(val)} (masked){C_RESET}\n")
                sys.stdout.flush()
                secrets_store[key] = val
                save_json_atomic(SECRETS_FILE, secrets_store, mode=0o600)
                return val
            if saved:
                return saved
            if not required:
                return ""
            print(f"  {C_RED}ဤအကွက် မဖြစ်မနေ ထည့်ရပါမည်။{C_RESET}")

    # 4. FILE / FILES / FOLDER
    if ftype in ("file", "files", "folder"):
        return pick_files_interactive(
            label=label,
            multi=(ftype == "files"),
            required=required,
            folder_only=(ftype == "folder"),
            default_val=prev_val or "",
        )

    # 5. TEXTAREA (Multi-line Paste Safe — finishes with '.' or empty Enter)
    if ftype == "textarea":
        print(f"\n{C_CYAN}{label}{C_RESET}")
        if placeholder:
            print(f"  {C_DIM}Hint: {placeholder.splitlines()[0]}{C_RESET}")
        if prev_val:
            first_ln = prev_val.splitlines()[0][:55]
            print(f"  {C_GREEN}Last: {first_ln}...{C_RESET} {C_DIM}(Enter တစ်ချက်တည်း=အဟောင်းသုံး){C_RESET}")
        print(f"  {C_DIM}(စာကြောင်းအများကြီး Paste ချနိုင် — ပြီးလျှင် Enter ၂ ချက် သို့ `.` ရိုက်ပါ){C_RESET}")

        while True:
            lines: List[str] = []
            while True:
                ln = input("  > ")
                if not lines and ln == "":
                    if prev_val:
                        return prev_val
                    if not required:
                        return ""
                    break
                if ln.strip() == ".":
                    break
                if ln == "" and lines:
                    break
                lines.append(ln)
            result = "\n".join(lines).strip()
            if result or not required:
                return result
            print(f"  {C_RED}စာသား ထည့်ပေးရန် လိုအပ်ပါသည်။{C_RESET}")

    # 6. NUMBER / URL / TEXT
    cur_def_str = prev_val if (prev_val is not None and prev_val != "") else ("" if default_v is None else str(default_v))
    print(f"\n{C_CYAN}{label}{C_RESET}")
    if placeholder and not cur_def_str:
        print(f"  {C_DIM}Example: {placeholder}{C_RESET}")
    def_disp = f" (Enter={cur_def_str[:45]})" if cur_def_str else (" (Optional, Enter=skip)" if not required else " (Required)")
    while True:
        val = input(f"  Value{def_disp}: ").strip()
        if not val:
            if cur_def_str:
                return cur_def_str
            if not required:
                return ""
            print(f"  {C_RED}ဤအကွက် မဖြစ်မနေ ဖြည့်ရပါမည်။{C_RESET}")
            continue
        if ftype == "number":
            try:
                float(val)
            except ValueError:
                print(f"  {C_RED}ဂဏန်းသီးသန့် ရိုက်ထည့်ပါ။{C_RESET}")
                continue
        return val


def _strip_secrets_for_preset(values: Dict[str, str], secret_keys: Set[str]) -> Dict[str, str]:
    cleaned: Dict[str, str] = {}
    for k, v in values.items():
        if k in secret_keys and v:
            cleaned[k] = SECRET_SENTINEL
        else:
            cleaned[k] = v
    return cleaned


def collect_brain_inputs(meta: dict) -> Dict[str, str]:
    """
    Collect inputs with 1-Tap Auto-Remember Presets, Single-Source Secret Vault,
    Dead-File Validation, and Schema Drift Guard.
    """
    ui_fields = meta.get("ui") or []
    if not ui_fields:
        return {}

    secret_keys = {str(f.get("key") or "") for f in ui_fields if str(f.get("type") or "").lower() == "secret"}
    brain_id = re.sub(r"[^a-zA-Z0-9_-]", "_", str(meta.get("id") or "brain"))
    preset_path = os.path.join(PRESETS_DIR, f"{brain_id}.json")
    preset_data = load_json_safe(preset_path, {"last": {}, "named": {}})
    if not isinstance(preset_data, dict):
        preset_data = {"last": {}, "named": {}}
    last_vals: Dict[str, str] = preset_data.get("last") or {}
    named_map: Dict[str, Dict[str, str]] = preset_data.get("named") or {}
    secrets_store: Dict[str, str] = load_json_safe(SECRETS_FILE, {})
    if not isinstance(secrets_store, dict):
        secrets_store = {}

    chosen_base: Dict[str, str] = {}
    quick_run = False

    if last_vals or named_map:
        print(f"\n{C_GREEN}💾 Saved Settings တွေ့ရှိပါသည်:{C_RESET}")
        print(f"  [1] ⚡ Run with last saved settings {C_DIM}(1-Tap){C_RESET}")
        print(f"  [2] ✏️  Edit settings {C_DIM}(ပြင်ဆင်ပြီးမှ Run မည်){C_RESET}")
        if named_map:
            print(f"  [3] 📂 Load named preset ({len(named_map)} saved)")
        print(f"  [4] 🆕 Fresh empty inputs")
        mode_ans = input("  Select [1-4] (Enter=1): ").strip() or "1"

        if mode_ans == "1" and last_vals:
            chosen_base = dict(last_vals)
            quick_run = True
        elif mode_ans == "2":
            chosen_base = dict(last_vals)
        elif mode_ans == "3" and named_map:
            names = sorted(named_map.keys())
            for i, nm in enumerate(names, 1):
                print(f"    [{i}] {nm}")
            pn = input(f"  Preset [1-{len(names)}]: ").strip()
            if pn.isdigit() and 1 <= int(pn) <= len(names):
                chosen_base = dict(named_map[names[int(pn) - 1]])
                sub_ans = input("  [1] Run now | [2] Edit first (Enter=1): ").strip() or "1"
                quick_run = (sub_ans == "1")

    values: Dict[str, str] = {}
    if quick_run:
        missing_fields = []
        for f in ui_fields:
            k = str(f.get("key") or "")
            if not k:
                continue
            ftype = str(f.get("type") or "text").lower()
            val = chosen_base.get(k)
            if k in secret_keys:
                val = secrets_store.get(k) or (val if val and val != SECRET_SENTINEL else "")
            if ftype in ("file", "files", "folder") and val and not saved_file_value_exists(str(val), ftype):
                val = ""
            if val is None or val == "":
                if f.get("default") is not None:
                    dv = f.get("default")
                    val = ("true" if dv else "false") if isinstance(dv, bool) else str(dv)
                elif f.get("required"):
                    missing_fields.append(f)
                    continue
                else:
                    val = ""
            values[k] = str(val)

        if missing_fields:
            print(f"\n{C_YELLOW}[INPUT] လိုအပ်သော (သို့) ဖိုင်ပျက်သွားသော Field {len(missing_fields)} ခု ပြန်ဖြည့်ပေးပါ:{C_RESET}")
            for mf in missing_fields:
                values[mf["key"]] = prompt_single_field(mf, None, secrets_store)
    else:
        for f in ui_fields:
            k = str(f.get("key") or "")
            if not k:
                continue
            values[k] = prompt_single_field(f, chosen_base.get(k), secrets_store)

        save_named = input(f"\n{C_DIM}💾 ဤ Setting ကို Preset နာမည်ပေး သိမ်းထားမလား? (နာမည်ရိုက် သို့ Enter=ကျော်): {C_RESET}").strip()
        if save_named:
            named_map[save_named] = _strip_secrets_for_preset(values, secret_keys)

    preset_data["last"] = _strip_secrets_for_preset(values, secret_keys)
    preset_data["named"] = named_map
    save_json_atomic(preset_path, preset_data, mode=0o600)
    return values


# ---------------------------------------------------------------------------
# 10. EXECUTION ENGINE (FOREGROUND TELEMETRY + DIRECT TTY + 24/7 DAEMON)
# ---------------------------------------------------------------------------
def detect_session_for_lock(meta: dict, inputs: Dict[str, str], code: str) -> str:
    """Detect if this brain uses a Telegram Userbot Session so we can guard it."""
    libs_low = {str(x).lower() for x in (meta.get("libs") or [])}
    libs_low.update(p.lower() for p in detect_imported_packages(code, str(meta.get("engine") or "python").lower()))
    if "telethon" not in libs_low:
        return ""
    if "session_creator" in str(meta.get("id", "")).lower():
        return ""
    auth_mode = str(inputs.get("AUTH_MODE", "")).lower()
    if "bot" in auth_mode:
        return ""

    explicit = (inputs.get("SESSION_FILE") or "").strip()
    if explicit and os.path.isfile(explicit):
        return explicit
    return get_default_session_path()


def ensure_session_not_locked(sess_path: str) -> bool:
    """Warn and block duplicate Telegram session usage before launching."""
    if not sess_path:
        return True
    lock = check_session_lock(sess_path)
    if not lock:
        return True

    print_box(
        "⚠️ SESSION COLLISION GUARD",
        f"Telegram Session ({os.path.basename(sess_path)}) ကို လက်ရှိတွင်:\n"
        f"• Brain : {lock.get('brain')}\n"
        f"• PID   : {lock.get('pid')}\n"
        "က အသုံးပြုနေပါသည်။ Session တစ်ခုတည်းကို ၂ နေရာပြိုင်သုံးပါက Telegram Logout/Error ဖြစ်တတ်ပါသည်။",
        color=C_RED,
    )
    did = lock.get("daemon_id")
    if did:
        ans = input(f"  [1] '{did}' ကို ရပ်ပြီး ဆက် Run မည် | [2] Cancel (Enter=2): ").strip()
        if ans == "1":
            stop_daemon_by_id(did)
            time.sleep(0.6)
            return True
    else:
        ans = input("  အတင်းဆက် Run မည်လား? (မအကြံပြုပါ) [y/N]: ").strip().lower()
        if ans in ("y", "yes"):
            return True
    return False


def render_progress_bar(pct: int, label: str, speed: str) -> None:
    w = term_width()
    bar_w = 16 if w < 52 else 22
    filled = int(round((max(0, min(100, pct)) / 100.0) * bar_w))
    bar = "█" * filled + "░" * (bar_w - filled)
    sp = f" {speed}" if speed else ""
    max_lbl = max(10, w - bar_w - len(sp) - 12)
    short_lbl = label[:max_lbl]
    sys.stdout.write(f"\r\033[2K{C_GREEN}[{bar}] {pct:3d}%{C_RESET} {short_lbl}{C_CYAN}{sp}{C_RESET}")
    sys.stdout.flush()


def stop_daemon_by_id(daemon_id: str) -> bool:
    daemons = get_active_daemons()
    if daemon_id == "all":
        if not daemons:
            print(f"{C_YELLOW}[INFO] Run နေသော Background Bot မရှိပါ။{C_RESET}")
            return False
        for k in list(daemons.keys()):
            stop_daemon_by_id(k)
        return True

    info = daemons.get(daemon_id)
    if not info:
        print(f"{C_YELLOW}[INFO] '{daemon_id}' သည် Background တွင် Run မနေပါ။{C_RESET}")
        return False

    pid = int(info.get("pid", 0))
    try:
        pgid = os.getpgid(pid)
        os.killpg(pgid, signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass

    for _ in range(15):
        if not is_rahu_pid_alive(pid):
            break
        time.sleep(0.1)

    if is_rahu_pid_alive(pid):
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except OSError:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    slock = info.get("session_lock")
    if slock and os.path.isfile(slock):
        try:
            os.remove(slock)
        except OSError:
            pass

    daemons.pop(daemon_id, None)
    save_json_atomic(DAEMONS_FILE, daemons)
    maybe_release_wake_lock()
    print(f"{C_GREEN}[STOPPED] Daemon '{daemon_id}' (PID {pid}) ကို ရပ်တန့်ပြီးပါပြီ။{C_RESET}")
    return True


def launch_brain_process(script_path: str, short_key: str, meta: dict, code: str, inputs: Dict[str, str]) -> None:
    engine = str(meta.get("engine") or "python").lower()
    mode = str(meta.get("mode") or "oneshot").lower()
    brain_id = re.sub(r"[^a-zA-Z0-9_-]", "_", str(meta.get("id") or short_key))
    brain_name = str(meta.get("name") or short_key)

    if mode == "apk_tool" or "clone_and_sign" in code:
        print_box(
            "⚠️ APK-ONLY BRAIN",
            f"'{brain_name}' သည် Android APK Signing Hook (`rahu_native.clone_and_sign`) လိုအပ်သဖြင့်\n"
            "RAHU APK အတွင်း၌သာ အလုပ်လုပ်နိုင်ပါသည် (Termux CLI တွင် Run မရပါ)။",
            color=C_YELLOW,
        )
        return

    if engine == "html":
        out_dir = resolve_output_dir()
        dest = os.path.join(out_dir, f"{brain_id}.html")
        shutil.copy2(script_path, dest)
        print(f"{C_GREEN}[HTML] Saved to {dest}{C_RESET}")
        if shutil.which("termux-open"):
            subprocess.Popen(["termux-open", dest])
            print(f"{C_CYAN}[OPEN] Opening in Android Browser...{C_RESET}")
        return

    sess_path = detect_session_for_lock(meta, inputs, code)
    if not ensure_session_not_locked(sess_path):
        print(f"{C_YELLOW}[ABORT] Cancelled to protect Telegram session.{C_RESET}")
        return

    if sess_path and not (inputs.get("SESSION_FILE") or "").strip():
        inputs["SESSION_FILE"] = sess_path

    run_background = False
    if mode in ("daemon", "migrator"):
        print(f"\n{C_CYAN}⚙️ Run Mode ({brain_name}):{C_RESET}")
        print(f"  [1] Foreground {C_DIM}(Terminal တွင် Live Log တိုက်ရိုက်ကြည့်ရန်){C_RESET}")
        print(f"  [2] Background 24/7 {C_DIM}(နောက်ကွယ်တွင် လွှတ်ထားမည် — rahu ps/logs/stop){C_RESET}")
        rm = input("  Select [1-2] (Enter=1): ").strip() or "1"
        run_background = (rm == "2")

    out_dir = resolve_output_dir()
    work_dir = os.path.join(WORK_ROOT, brain_id)
    os.makedirs(work_dir, exist_ok=True)

    env = os.environ.copy()
    env["RAHU_OUTPUT_DIR"] = out_dir
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    for k, v in inputs.items():
        env[str(k)] = str(v)

    acquire_wake_lock()

    # PATH A: 24/7 BACKGROUND DAEMON
    if run_background:
        daemons = get_active_daemons()
        if short_key in daemons:
            print(f"{C_YELLOW}[WARN] '{short_key}' သည် Background တွင် Run နေပြီးသားဖြစ်၍ အဟောင်းကို အရင်ရပ်နေပါသည်...{C_RESET}")
            stop_daemon_by_id(short_key)

        log_path = os.path.join(LOGS_DIR, f"{short_key}.log")
        slock_file = session_lock_path(sess_path) if sess_path else ""

        if engine == "python":
            cmd = [
                sys.executable, "-u", RUNNER_SCRIPT,
                "--script", os.path.abspath(script_path),
                "--workdir", work_dir,
                "--log-file", log_path,
                "--max-log-mb", "2",
                "--daemons-file", DAEMONS_FILE,
                "--daemon-id", short_key,
            ]
            if slock_file:
                cmd.extend(["--session-lock", slock_file])
            proc = subprocess.Popen(
                cmd,
                cwd=work_dir,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        else:
            cmd = ["node", os.path.abspath(script_path)] if engine == "js" else ["bash", os.path.abspath(script_path)]
            with open(log_path, "a", encoding="utf-8") as lfp:
                proc = subprocess.Popen(
                    cmd,
                    cwd=work_dir,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=lfp,
                    stderr=lfp,
                    start_new_session=True,
                )

        if sess_path:
            write_session_lock(sess_path, proc.pid, brain_name, daemon_id=short_key)

        daemons = get_active_daemons()
        daemons[short_key] = {
            "id": short_key,
            "name": brain_name,
            "pid": proc.pid,
            "log": log_path,
            "started_at": time.time(),
            "session_lock": slock_file,
        }
        save_json_atomic(DAEMONS_FILE, daemons)

        print_box(
            "🚀 24/7 BACKGROUND DAEMON STARTED",
            f"Brain : {brain_name} ({short_key})\n"
            f"PID   : {proc.pid} (Wake-Lock ON, 2MB Rolling Log)\n"
            f"Log   : {log_path}\n\n"
            f"Commands:\n"
            f"• rahu ps\n"
            f"• rahu logs {short_key}\n"
            f"• rahu stop {short_key}",
            color=C_GREEN,
        )
        return

    # PATH B: FOREGROUND EXECUTION
    is_interactive_brain = (
        "session_creator" in brain_id.lower()
        or "terminal_lab" in brain_id.lower()
        or script_uses_stdin_input(code, engine)
    )

    slock_file = ""
    print(f"\n{C_GREEN}▶ Running {brain_name}...{C_RESET} {C_DIM}(Ctrl+C ဖြင့် ရပ်နိုင်သည်){C_RESET}\n")

    if engine == "python":
        cmd = [
            sys.executable, "-u", RUNNER_SCRIPT,
            "--script", os.path.abspath(script_path),
            "--workdir", work_dir,
        ]
    elif engine == "js":
        cmd = ["node", os.path.abspath(script_path)]
    else:
        cmd = ["bash", os.path.abspath(script_path)]

    proc: Optional[subprocess.Popen] = None
    had_progress_line = False
    result_cards: List[Tuple[str, str]] = []

    try:
        if is_interactive_brain:
            proc = subprocess.Popen(cmd, cwd=work_dir, env=env, start_new_session=True)
            if sess_path:
                slock_file = write_session_lock(sess_path, proc.pid, brain_name)
            proc.wait()
        else:
            proc = subprocess.Popen(
                cmd,
                cwd=work_dir,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
            )
            if sess_path:
                slock_file = write_session_lock(sess_path, proc.pid, brain_name)

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.rstrip("\r\n")
                if line.startswith("[RAHU_PROGRESS] "):
                    parts = line[len("[RAHU_PROGRESS] "):].split("|")
                    try:
                        pct = int(parts[0])
                    except (ValueError, IndexError):
                        pct = 0
                    lbl = parts[1] if len(parts) > 1 else ""
                    spd = parts[2] if len(parts) > 2 else ""
                    render_progress_bar(pct, lbl, spd)
                    had_progress_line = True
                elif line.startswith("[RAHU_PROMPT] "):
                    if had_progress_line:
                        sys.stdout.write("\n")
                        had_progress_line = False
                    prompt_txt = line[len("[RAHU_PROMPT] "):]
                    sys.stdout.write(f"{C_CYAN}{prompt_txt}{C_RESET}")
                    sys.stdout.flush()
                elif line.startswith("[RAHU_METRIC] "):
                    continue
                elif line.startswith("[RAHU_RESULT_JSON] "):
                    try:
                        obj = json.loads(line[len("[RAHU_RESULT_JSON] "):])
                        result_cards.append((obj.get("title", "RESULT"), obj.get("text", "")))
                    except Exception:
                        pass
                elif line.startswith("[RAHU_RESULT] "):
                    rest = line[len("[RAHU_RESULT] "):]
                    if "|" in rest:
                        t, b = rest.split("|", 1)
                        result_cards.append((t.strip(), b.replace(" | ", "\n").strip()))
                    else:
                        result_cards.append(("RESULT", rest))
                else:
                    if had_progress_line:
                        sys.stdout.write("\n")
                        had_progress_line = False
                    if line.startswith("[ERR]"):
                        print(f"{C_RED}{line}{C_RESET}")
                    elif line.startswith("[WARN]"):
                        print(f"{C_YELLOW}{line}{C_RESET}")
                    elif line.startswith(("[OK]", "[DONE]", "[SAVE]", "[COVER]")):
                        print(f"{C_GREEN}{line}{C_RESET}")
                    else:
                        print(line)

            if had_progress_line:
                sys.stdout.write("\n")
            proc.wait()

        if result_cards:
            title, body = result_cards[-1]
            color = C_RED if (proc and proc.returncode != 0) else C_GREEN
            print_box(f"✅ {title}" if color == C_GREEN else f"❌ {title}", body, color=color)

    except KeyboardInterrupt:
        if had_progress_line:
            sys.stdout.write("\n")
        print(f"\n{C_YELLOW}[STOP] User interrupted -> terminating process group...{C_RESET}")
        if proc and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except OSError:
                proc.kill()
    finally:
        if slock_file and os.path.isfile(slock_file):
            try:
                os.remove(slock_file)
            except OSError:
                pass
        trigger_media_scan(out_dir)
        maybe_release_wake_lock()


# ---------------------------------------------------------------------------
# 11. CLI SUBCOMMANDS (ps, logs w/ rotation follow, stop, update w/ compile check)
# ---------------------------------------------------------------------------
def cmd_ps(interactive: bool = False) -> None:
    while True:
        print_banner("RUNNING 24/7 DAEMONS", "Background Bots & Userbots")
        daemons = get_active_daemons()
        if not daemons:
            print(f"  {C_DIM}Run နေသော Background Bot မရှိပါ။{C_RESET}\n")
            if interactive:
                input(f"{C_DIM}Enter နှိပ်ပြီး Menu ပြန်သွားပါ...{C_RESET}")
            return

        keys = list(daemons.keys())
        for i, did in enumerate(keys, 1):
            info = daemons[did]
            pid = info.get("pid")
            up = format_uptime(float(info.get("started_at", time.time())))
            lpath = info.get("log", "")
            lsz = format_bytes(os.path.getsize(lpath)) if (lpath and os.path.isfile(lpath)) else "0 B"
            print(f"  {C_GREEN}●{C_RESET} [{i}] {C_BOLD}{did}{C_RESET} ({info.get('name')})")
            print(f"        PID: {pid} | Uptime: {up} | Log: {lsz}")

        if not interactive:
            print(f"\n  {C_DIM}View logs: rahu logs <id>  |  Stop: rahu stop <id|all>{C_RESET}\n")
            return

        print(f"\n  {C_CYAN}[1-{len(keys)}]{C_RESET} View Live Logs   {C_CYAN}[X <num>]{C_RESET} Stop Bot   {C_CYAN}[A]{C_RESET} Stop All   {C_CYAN}[Q]{C_RESET} Back")
        ans = input(f"{C_GREEN}Action: {C_RESET}").strip()
        if not ans or ans.lower() == "q":
            return
        if ans.lower() == "a":
            stop_daemon_by_id("all")
            continue
        if ans.isdigit() and 1 <= int(ans) <= len(keys):
            cmd_logs(keys[int(ans) - 1])
            continue
        m_stop = re.match(r"^(?:x|stop)\s+(\d+)$", ans.lower())
        if m_stop and 1 <= int(m_stop.group(1)) <= len(keys):
            stop_daemon_by_id(keys[int(m_stop.group(1)) - 1])


def cmd_logs(target_id: str) -> None:
    """Follow daemon log live AND seamlessly follow across 2 MB log rotations."""
    daemons = get_active_daemons()
    if not target_id:
        if len(daemons) == 1:
            target_id = next(iter(daemons.keys()))
        else:
            cmd_ps(interactive=False)
            target_id = input("Log ကြည့်မည့် Daemon ID ရိုက်ပါ: ").strip()
            if not target_id:
                return

    log_path = os.path.join(LOGS_DIR, f"{target_id}.log")
    if not os.path.isfile(log_path):
        print(f"{C_YELLOW}[INFO] Log ဖိုင် မတွေ့ပါ: {log_path}{C_RESET}")
        return

    print(f"{C_CYAN}=== LIVE LOGS: {target_id} (Ctrl+C နှိပ်ထွက်လည်း Bot မရပ်ပါ) ==={C_RESET}\n")
    fp = open(log_path, "r", encoding="utf-8", errors="replace")
    try:
        lines = fp.readlines()
        for ln in lines[-35:]:
            sys.stdout.write(ln)
        sys.stdout.flush()
        cur_ino = os.fstat(fp.fileno()).st_ino

        while True:
            chunk = fp.readline()
            if chunk:
                sys.stdout.write(chunk)
                sys.stdout.flush()
            else:
                try:
                    if os.path.isfile(log_path) and os.stat(log_path).st_ino != cur_ino:
                        fp.close()
                        fp = open(log_path, "r", encoding="utf-8", errors="replace")
                        cur_ino = os.fstat(fp.fileno()).st_ino
                        continue
                except OSError:
                    pass
                time.sleep(0.4)
    except KeyboardInterrupt:
        print(f"\n{C_DIM}[Log viewer closed — daemon still running]{C_RESET}")
    finally:
        try:
            fp.close()
        except Exception:
            pass


def cmd_update() -> None:
    print_banner("RAHU CLI UPDATER", "Syncing Core + Catalog + Cached Brains (Compile-Verified)")
    try:
        for rel, dest in (
            ("core/rahu_cli.py", os.path.join(CORE_DIR, "rahu_cli.py")),
            ("core/runner.py", os.path.join(CORE_DIR, "runner.py")),
            ("core/rahu_native.py", os.path.join(CORE_DIR, "rahu_native.py")),
        ):
            txt = fetch_repo_text(rel)
            compile(txt, rel, "exec")
            tmp = f"{dest}.tmp.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(txt)
            os.replace(tmp, dest)
            print(f"{C_GREEN}[OK] Updated {rel}{C_RESET}")

        cat = load_catalog(force_refresh=True)
        brains_map = cat.get("brains") or {}
        updated_brains = 0
        for fn in os.listdir(BRAINS_DIR):
            if fn.startswith("ext_"):
                continue
            key = re.sub(r"\.(?:rahu\.py|py|sh|js|html)$", "", fn)
            if key in brains_map:
                rel_f = brains_map[key].get("file") or f"brains/{fn}"
                try:
                    btxt = fetch_repo_text(rel_f)
                    if fn.endswith(".py"):
                        compile(btxt, rel_f, "exec")
                    dest_b = os.path.join(BRAINS_DIR, fn)
                    tmp_b = f"{dest_b}.tmp.{os.getpid()}"
                    with open(tmp_b, "w", encoding="utf-8") as f:
                        f.write(btxt)
                    os.replace(tmp_b, dest_b)
                    updated_brains += 1
                    print(f"{C_GREEN}[OK] Updated brain: {key}{C_RESET}")
                except Exception as exc:
                    print(f"{C_YELLOW}[WARN] Skipped {key}: {exc}{C_RESET}")

        print(f"\n{C_GREEN}✅ Update Complete! ({updated_brains} cached brain(s) refreshed){C_RESET}\n")
    except Exception as exc:
        print(f"{C_RED}[ERR] Update failed: {exc}{C_RESET}")


def cmd_update_libs() -> None:
    print_banner("LIBRARY UPDATER", "Upgrading yt-dlp, telethon, requests, pypdf")
    pkgs = ["yt-dlp", "telethon", "requests", "pypdf"]
    res = subprocess.run([sys.executable, "-m", "pip", "install", "--no-cache-dir", "-U", *pkgs])
    if res.returncode == 0:
        print(f"\n{C_GREEN}✅ Libraries upgraded cleanly!{C_RESET}\n")
    else:
        print(f"\n{C_RED}[ERR] Some libraries failed to upgrade.{C_RESET}\n")


def run_brain_flow(target: str, force_update: bool = False) -> None:
    try:
        script_path, short_key, is_verified = resolve_brain_source(target, force_update=force_update)
    except Exception as exc:
        print(f"{C_RED}[ERR] {exc}{C_RESET}")
        return

    meta, code = parse_brain_metadata(script_path)
    print_banner(str(meta.get("name") or short_key), str(meta.get("desc") or ""))

    if not scan_untrusted_code(code, is_verified):
        print(f"{C_YELLOW}[ABORT] Security scanner blocked execution.{C_RESET}")
        return

    try:
        ensure_brain_dependencies(meta, code)
    except Exception as exc:
        print(f"{C_RED}[ERR] {exc}{C_RESET}")
        return

    try:
        inputs = collect_brain_inputs(meta)
    except KeyboardInterrupt:
        print(f"\n{C_YELLOW}[ABORT] Input cancelled.{C_RESET}")
        return

    launch_brain_process(script_path, short_key, meta, code, inputs)


def interactive_main_menu() -> None:
    while True:
        daemons = get_active_daemons()
        sessions = discover_sessions()
        print_banner(
            f"RAHU CLI v{CLI_VERSION}",
            f"Daemons: {len(daemons)} active | Sessions: {len(sessions)} | Out: /Download/Rahu",
        )
        cat = load_catalog(force_refresh=False)
        brains_map = cat.get("brains") or {}

        keys: List[str] = []
        for k, info in brains_map.items():
            if info.get("cli_supported", True):
                keys.append(k)
        if os.path.isdir(BRAINS_DIR):
            for fn in sorted(os.listdir(BRAINS_DIR)):
                if fn.startswith("ext_"):
                    continue
                k = re.sub(r"\.(?:rahu\.py|py|sh|js|html)$", "", fn)
                if k and k not in keys:
                    keys.append(k)

        if not keys:
            print(f"  {C_YELLOW}(Catalog ဗလာဖြစ်နေပါသည် — [U] Update နှိပ်ပါ သို့မဟုတ် URL/Path ထည့် Run ပါ){C_RESET}")
        else:
            for i, k in enumerate(keys, 1):
                info = brains_map.get(k) or {}
                cached_mark = f"{C_GREEN}●{C_RESET}" if _find_cached_brain(k) else f"{C_DIM}○{C_RESET}"
                title = info.get("name") or k
                desc = info.get("desc") or ""
                print(f"  {cached_mark} [{i:2d}] {C_BOLD}{title}{C_RESET} {C_DIM}({k}){C_RESET}")
                if desc:
                    print(f"         {C_DIM}{desc}{C_RESET}")

        print(f"\n  {C_CYAN}[S]{C_RESET} TG Sessions   {C_CYAN}[P]{C_RESET} Running Bots ({len(daemons)})   {C_CYAN}[L]{C_RESET} Update Libs")
        print(f"  {C_CYAN}[U]{C_RESET} Sync GitHub   {C_CYAN}[Q]{C_RESET} Exit")
        try:
            ans = input(f"\n{C_GREEN}Select [1-{len(keys)}] / command / path / URL: {C_RESET}").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            return

        if not ans or ans.lower() in ("q", "exit"):
            return
        if ans.lower() == "s":
            cmd_sessions()
        elif ans.lower() == "p":
            cmd_ps(interactive=True)
        elif ans.lower() == "u":
            cmd_update()
        elif ans.lower() == "l":
            cmd_update_libs()
        elif ans.isdigit() and 1 <= int(ans) <= len(keys):
            run_brain_flow(keys[int(ans) - 1])
            input(f"\n{C_DIM}Enter နှိပ်ပြီး Menu ပြန်သွားပါ...{C_RESET}")
        else:
            run_brain_flow(ans)
            input(f"\n{C_DIM}Enter နှိပ်ပြီး Menu ပြန်သွားပါ...{C_RESET}")


def print_help() -> None:
    print_box(
        f"⚡ RAHU CLI v{CLI_VERSION} — Commands",
        "rahu                      Main Interactive Menu ဖွင့်ရန်\n"
        "rahu <brain>              Brain ကို တိုက်ရိုက် Run ရန် (ဥပမာ rahu tiktok)\n"
        "rahu <brain> --update     GitHub မှ ဗားရှင်းအသစ်ဆွဲပြီး Run ရန်\n"
        "rahu <url_or_file.py>     ပြင်ပ Link သို့ ဖုန်းထဲက .py ဖိုင် Run ရန်\n"
        "rahu sessions             Telegram Session Vault စီမံရန်\n"
        "rahu ps                   Run နေသော 24/7 Bot များ ကြည့်ရန်\n"
        "rahu logs <brain>         Background Bot Live Log ကြည့်ရန်\n"
        "rahu stop <brain|all>     Background Bot ရပ်တန့်ရန်\n"
        "rahu update               RAHU Core + Catalog + Brains Update လုပ်ရန်\n"
        "rahu update-libs          yt-dlp / telethon / pypdf Update လုပ်ရန်",
    )


# ---------------------------------------------------------------------------
# 12. ENTRYPOINT
# ---------------------------------------------------------------------------
def main() -> None:
    ensure_dirs()
    args = sys.argv[1:]

    if not args:
        interactive_main_menu()
        return

    cmd = args[0].strip()
    low = cmd.lower()
    force_upd = "--update" in args or "-u" in args

    if low in ("-h", "--help", "help"):
        print_help()
    elif low in ("ps", "status"):
        cmd_ps(interactive=False)
    elif low in ("logs", "log"):
        cmd_logs(args[1] if len(args) > 1 else "")
    elif low in ("stop", "kill"):
        if len(args) < 2:
            cmd_ps(interactive=False)
            tid = input("ရပ်မည့် Daemon ID (သို့ all): ").strip()
            if tid:
                stop_daemon_by_id(tid)
        else:
            stop_daemon_by_id(args[1])
    elif low in ("sessions", "session"):
        cmd_sessions()
    elif low == "update":
        cmd_update()
    elif low in ("update-libs", "upd-libs"):
        cmd_update_libs()
    else:
        run_brain_flow(cmd, force_update=force_upd)


if __name__ == "__main__":
    main()
