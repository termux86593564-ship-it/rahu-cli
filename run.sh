#!/data/data/com.termux/files/usr/bin/env bash
# =============================================================================
# RAHU CLI (GitHub 1-Command Edition) — Termux Bootstrapper (v1.3.2 Audited)
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/termux86593564-ship-it/rahu-cli/main/run.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/termux86593564-ship-it/rahu-cli/main/run.sh | bash -s -- tiktok
# =============================================================================
set -u

# ---------------------------------------------------------------------------
# 1. REPOSITORY CONFIG
# ---------------------------------------------------------------------------
RAHU_REPO="${RAHU_REPO:-termux86593564-ship-it/rahu-cli}"
RAHU_BRANCH="${RAHU_BRANCH:-main}"
CORE_VERSION="1.3.2"

RAHU_HOME="$HOME/.rahu_cli"
CORE_DIR="$RAHU_HOME/core"
BRAINS_DIR="$RAHU_HOME/brains"
SESS_DIR="$RAHU_HOME/sessions"
PRESET_DIR="$RAHU_HOME/presets"
LOCK_DIR="$RAHU_HOME/locks"
LOG_DIR="$RAHU_HOME/logs"
WORK_DIR="$RAHU_HOME/work"

# Non-interactive apt/dpkg flags (prevents openssl.cnf [Y/N] freeze under curl|bash)
export DEBIAN_FRONTEND=noninteractive
APT_OPTS=(-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

# ANSI Colors
G='\033[1;32m'
C='\033[1;36m'
Y='\033[1;33m'
R='\033[1;31m'
N='\033[0m'

log_info() { printf "${C}[RAHU]${N} %s\n" "$1"; }
log_ok()   { printf "${G}[OK]${N} %s\n" "$1"; }
log_warn() { printf "${Y}[WARN]${N} %s\n" "$1"; }
log_err()  { printf "${R}[ERR]${N} %s\n" "$1" >&2; }

# ---------------------------------------------------------------------------
# 2. DIRECTORY & STORAGE PRE-FLIGHT CHECKS
# ---------------------------------------------------------------------------
mkdir -p "$CORE_DIR" "$BRAINS_DIR" "$SESS_DIR" "$PRESET_DIR" "$LOCK_DIR" "$LOG_DIR" "$WORK_DIR"
chmod 700 "$RAHU_HOME" "$SESS_DIR" "$PRESET_DIR" 2>/dev/null || true

# Warn if free space on $HOME is below 150 MB
check_disk_space() {
  if command -v df >/dev/null 2>&1; then
    local avail_kb
    avail_kb=$(df -k "$HOME" 2>/dev/null | awk 'NR==2 {print $4}')
    if [[ -n "$avail_kb" && "$avail_kb" =~ ^[0-9]+$ && "$avail_kb" -lt 153600 ]]; then
      log_warn "ဖုန်း Storage နေရာလွတ် နည်းနေပါသည် ($((avail_kb / 1024)) MB) — Install ပျက်နိုင်သဖြင့် Storage အနည်းငယ် ရှင်းထားပါ။"
    fi
  fi
}

# Ensure Android shared storage is accessible WITHOUT consuming piped stdin
ensure_termux_storage() {
  if [[ -n "${TERMUX_VERSION:-}" || -d "/data/data/com.termux" ]]; then
    if [[ ! -d "$HOME/storage" && ! -w "/sdcard/Download" ]]; then
      log_warn "Android Storage ခွင့်ပြုချက် မဖွင့်ရသေးပါ — Popup တက်လာပါက 'Allow' နှိပ်ပေးပါ..."
      if command -v termux-setup-storage >/dev/null 2>&1; then
        termux-setup-storage < /dev/null || true
        if [[ -r /dev/tty && -w /dev/tty ]]; then
          printf "${Y}[RAHU]${N} 'Allow' နှိပ်ပြီးပါက Enter ခေါက်ပါ... " > /dev/tty
          read -r _ < /dev/tty || true
        else
          sleep 3
        fi
      fi
    elif [[ ! -d "$HOME/storage/shared" && ! -w "/sdcard/Download" ]]; then
      log_warn "Storage ခွင့်ပြုချက် မစုံလင်ပါ — Termux တွင် 'termux-setup-storage' ကို သီးသန့်တစ်ခါ Run ပြီး Allow နှိပ်ပေးပါ။"
    fi
    mkdir -p "/sdcard/Download/Rahu" 2>/dev/null || mkdir -p "$HOME/storage/shared/Download/Rahu" 2>/dev/null || true
  fi
}

# ---------------------------------------------------------------------------
# 3. ENSURE BASE TOOLS (python3 & curl) — NON-INTERACTIVE & STDIN-SAFE
# ---------------------------------------------------------------------------
ensure_base_packages() {
  local need_pkgs=()
  command -v python3 >/dev/null 2>&1 || need_pkgs+=(python)
  command -v curl >/dev/null 2>&1    || need_pkgs+=(curl)
  if [[ ${#need_pkgs[@]} -eq 0 ]]; then
    return 0
  fi
  log_info "လိုအပ်သော အခြေခံ Tool များ သွင်းနေပါသည်: ${need_pkgs[*]} ..."
  if [[ -n "${TERMUX_VERSION:-}" || -d "/data/data/com.termux" ]] && command -v apt-get >/dev/null 2>&1; then
    dpkg --configure -a --force-confdef --force-confold < /dev/null >/dev/null 2>&1 || true
    apt-get update -qq < /dev/null >/dev/null 2>&1 || true
    if ! apt-get install -y -qq "${APT_OPTS[@]}" "${need_pkgs[@]}" < /dev/null; then
      log_err "Package သွင်းမရပါ — F-Droid/GitHub Termux ဖြစ်ကြောင်းစစ်ပါ (သို့) 'termux-change-repo' ဖြင့် Mirror ပြောင်းစမ်းပါ။"
      exit 1
    fi
    apt-get clean < /dev/null >/dev/null 2>&1 || true
  else
    log_err "python3 သို့မဟုတ် curl မတွေ့ပါ။ ကျေးဇူးပြု၍ အရင်သွင်းပေးပါ။"
    exit 1
  fi
}

# ---------------------------------------------------------------------------
# 4. DUAL-CDN DOWNLOADER (GitHub Raw -> jsDelivr Fallback + Syntax/HTML Guard)
# ---------------------------------------------------------------------------
is_valid_payload() {
  local file_path="$1"
  [[ -s "$file_path" ]] || return 1
  local head_txt
  head_txt=$(head -c 200 "$file_path" 2>/dev/null | tr '[:upper:]' '[:lower:]')
  if [[ "$head_txt" == *"<!doctype html"* || "$head_txt" == *"<html"* ]]; then
    return 1
  fi
  if [[ "$file_path" == *.py.tmp.* ]] && command -v python3 >/dev/null 2>&1; then
    python3 -m py_compile "$file_path" >/dev/null 2>&1 || return 1
  fi
  return 0
}

fetch_repo_file() {
  local rel_path="$1"
  local dest_path="$2"
  local tmp_path="${dest_path}.tmp.$$"
  local ts
  ts=$(date +%s)

  local url_raw="https://raw.githubusercontent.com/${RAHU_REPO}/${RAHU_BRANCH}/${rel_path}?t=${ts}"
  local url_cdn="https://cdn.jsdelivr.net/gh/${RAHU_REPO}@${RAHU_BRANCH}/${rel_path}"

  if curl -fsSL --connect-timeout 12 --max-time 30 --retry 1 "$url_raw" -o "$tmp_path" 2>/dev/null && is_valid_payload "$tmp_path"; then
    mv -f "$tmp_path" "$dest_path"
    return 0
  fi
  rm -f "$tmp_path"

  if curl -fsSL --connect-timeout 12 --max-time 30 --retry 1 "$url_cdn" -o "$tmp_path" 2>/dev/null && is_valid_payload "$tmp_path"; then
    mv -f "$tmp_path" "$dest_path"
    return 0
  fi
  rm -f "$tmp_path"
  return 1
}

# ---------------------------------------------------------------------------
# 5. SYNC CORE ENGINE (AUTO-UPDATES WHEN CORE_VERSION BUMPS) & INSTALL `rahu`
# ---------------------------------------------------------------------------
sync_core_files() {
  local need_sync=0
  local ver_file="$RAHU_HOME/core_version.txt"
  local installed_ver=""
  [[ -f "$ver_file" ]] && installed_ver=$(cat "$ver_file" 2>/dev/null | tr -d '[:space:]')

  if [[ ! -f "$CORE_DIR/rahu_cli.py" || ! -f "$CORE_DIR/runner.py" || ! -f "$CORE_DIR/rahu_native.py" || "$installed_ver" != "$CORE_VERSION" ]]; then
    need_sync=1
  fi

  local cfg_file="$RAHU_HOME/config.json"
  printf '{"repo":"%s","branch":"%s"}\n' "$RAHU_REPO" "$RAHU_BRANCH" > "${cfg_file}.tmp.$$"
  mv -f "${cfg_file}.tmp.$$" "$cfg_file"

  if [[ "$need_sync" -eq 1 ]]; then
    log_info "RAHU Core Engine v${CORE_VERSION} ကို GitHub (${RAHU_REPO}) မှ ဆွဲယူနေပါသည်..."
    local ok=1
    fetch_repo_file "core/rahu_cli.py" "$CORE_DIR/rahu_cli.py"       || ok=0
    fetch_repo_file "core/runner.py" "$CORE_DIR/runner.py"           || ok=0
    fetch_repo_file "core/rahu_native.py" "$CORE_DIR/rahu_native.py" || ok=0
    fetch_repo_file "catalog.json" "$RAHU_HOME/catalog.json"         || true

    if [[ "$ok" -eq 0 ]]; then
      if [[ -f "$CORE_DIR/rahu_cli.py" ]]; then
        log_warn "GitHub ချိတ်မရသဖြင့် ရှိပြီးသား Offline Core Cache ဖြင့် ဆက်လုပ်ပါမည်။"
      else
        log_err "RAHU Core ဖိုင်များ ဆွဲမရပါ — Internet/VPN သို့မဟုတ် RAHU_REPO (${RAHU_REPO}) စစ်ပေးပါ။"
        exit 1
      fi
    else
      printf '%s\n' "$CORE_VERSION" > "$ver_file"
      log_ok "RAHU Core Engine v${CORE_VERSION} အဆင်သင့်ဖြစ်ပါပြီ။"
    fi
  fi
}

install_shortcut() {
  local bin_dir=""
  if [[ -n "${PREFIX:-}" && -d "${PREFIX}/bin" ]]; then
    bin_dir="${PREFIX}/bin"
  else
    mkdir -p "$HOME/.local/bin"
    bin_dir="$HOME/.local/bin"
  fi

  local env_bin="${PREFIX:-/usr}/bin/env"
  [[ -x "$env_bin" ]] || env_bin="/usr/bin/env"

  local target_bin="${bin_dir}/rahu"
  cat > "${target_bin}.tmp.$$" << EOF
#!${env_bin} bash
exec python3 "\$HOME/.rahu_cli/core/rahu_cli.py" "\$@"
EOF
  chmod +x "${target_bin}.tmp.$$"
  mv -f "${target_bin}.tmp.$$" "$target_bin"
}

# ---------------------------------------------------------------------------
# 6. MAIN BOOTSTRAP & TTY-SAFE EXECUTION
# ---------------------------------------------------------------------------
check_disk_space
ensure_termux_storage
ensure_base_packages
sync_core_files
install_shortcut

if [[ -r /dev/tty && -w /dev/tty ]]; then
  exec python3 "$CORE_DIR/rahu_cli.py" "$@" < /dev/tty
else
  exec python3 "$CORE_DIR/rahu_cli.py" "$@"
fi
