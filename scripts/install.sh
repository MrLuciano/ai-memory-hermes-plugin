#!/usr/bin/env bash
# install.sh — Install ai-memory Hermes plugin on Linux/macOS
#
# Works when run:
#   • locally from a cloned repo (scripts/install.sh or ./scripts/install.sh)
#   • via the curl one-liner: bash <(curl -sL .../scripts/install.sh)
#
# Options:
#   --dry-run                 Show what would be done without making changes
#   --yes, -y                 Skip confirmation prompts
#   --ref=TAG                 Install release TAG (default: the latest release)
#   --insecure-skip-verify    Allow REPO_TARBALL_URL without REPO_SHA256
#
# Env vars:
#   FORCE=true            Skip confirmation prompts (same as --yes)
#   HERMES_HOME           Hermes profile directory (default: ~/.hermes)
#   AI_MEMORY_SERVER_URL  Server URL for config (default: http://127.0.0.1:49374)
#   AI_MEMORY_PLUGIN_REF  Release tag to install (same as --ref)
#   REPO_TARBALL_URL      Override the download URL (https only; needs REPO_SHA256)
#   REPO_SHA256           Expected sha256 of the REPO_TARBALL_URL archive
set -euo pipefail

# --- Flag parsing ---
DRY_RUN=false
YES=false
FORCE="${FORCE:-false}"
PLUGIN_REF="${AI_MEMORY_PLUGIN_REF:-latest}"
INSECURE_SKIP_VERIFY=false

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=true ;;
    --yes|-y)  YES=true ;;
    --ref=*)   PLUGIN_REF="${arg#--ref=}" ;;
    --insecure-skip-verify) INSECURE_SKIP_VERIFY=true ;;
    --help|-h)
      echo "Usage: $0 [--dry-run] [--yes] [--ref=TAG] [--insecure-skip-verify]"
      echo ""
      echo "Options:"
      echo "  --dry-run                Show what would be done without making changes"
      echo "  --yes, -y                Skip confirmation prompts"
      echo "  --ref=TAG                Install release TAG (default: the latest release)"
      echo "  --insecure-skip-verify   Allow REPO_TARBALL_URL without REPO_SHA256"
      echo ""
      echo "Env vars:"
      echo "  FORCE=true            Skip confirmation prompts"
      echo "  HERMES_HOME           Hermes profile directory (default: ~/.hermes)"
      echo "  AI_MEMORY_SERVER_URL  Server URL (default: http://127.0.0.1:49374)"
      echo "  AI_MEMORY_PLUGIN_REF  Release tag to install (same as --ref)"
      echo "  REPO_TARBALL_URL      Override the download URL (https; needs REPO_SHA256)"
      echo "  REPO_SHA256           Expected sha256 of that archive"
      exit 0
      ;;
  esac
done

AI_MEMORY_SERVER_URL="${AI_MEMORY_SERVER_URL:-http://127.0.0.1:49374}"

# --- Helper functions ---

# Print a line with optional color prefix
info()  { echo "  $*"; }
warn()  { echo "  WARNING: $*" >&2; }
err()   { echo "ERROR: $*" >&2; }
ok()    { echo "  OK: $*"; }

# Run a command, or print it in dry-run mode
run() {
  if [ "$DRY_RUN" = "true" ]; then
    echo "  [DRY RUN] $*"
    return 0
  fi
  "$@"
}

# Prompt for confirmation. Returns 0 if proceed, 1 if abort.
confirm() {
  local msg="$1"
  if [ "$DRY_RUN" = "true" ]; then return 0; fi
  if [ "$YES" = "true" ] || [ "$FORCE" = "true" ]; then return 0; fi
  if [ ! -t 0 ]; then
    echo ""
    echo "  NOTE: non-interactive mode detected (piped input)."
    echo "  To skip this prompt, pass --yes or set FORCE=true."
    echo "  Proceeding with install..."
    return 0
  fi
  echo ""
  echo "$msg"
  read -r -p "  Proceed? [y/N] " answer
  case "$answer" in
    [yY][eE][sS]|[yY]) return 0 ;;
    *) echo "  Aborted."; exit 1 ;;
  esac
}

# --- Pre-flight checks ---
# Whether a Hermes process (CLI, gateway or desktop backend) is running. Only
# the program itself counts: its executable, or the script an interpreter
# runs, is named hermes or hermes-gateway, or a Python process runs
# hermes_cli. Matching
# "hermes" anywhere in a command line also matched this script's own path,
# editors and shells in a hermes-named folder.
hermes_running() {
  ps -eo pid=,args= 2>/dev/null | awk -v self="$$" '
    $1 == self { next }
    {
      for (i = 2; i <= 3 && i <= NF; i++) {
        name = $i; sub(/.*\//, "", name)
        if (name == "hermes" || name == "hermes-gateway") { found = 1 }
      }
      # Hermes 1.0 launches python3 -I -c with code that names hermes_cli;
      # older installs run python -m hermes_cli or a hermes entry script.
      if ($2 ~ /python[0-9.]*$/ && $0 ~ /hermes_cli/) { found = 1 }
    }
    END { exit found ? 0 : 1 }'
}

preflight() {
  local checks_passed=true
  echo ""
  echo "==> Pre-flight checks"
  echo ""

  # 1. HERMES_HOME
  info "HERMES_HOME:  $HERMES_HOME"
  if [ ! -d "$HERMES_HOME" ]; then
    warn "$HERMES_HOME does not exist — will be created."
  fi

  # 2. Write permissions: plugins/ if it exists, else the nearest existing
  # directory on the way up, which is where mkdir -p will create the rest.
  local check_dir="$HERMES_HOME/plugins"
  while [ ! -d "$check_dir" ] && [ "$check_dir" != "/" ] && [ "$check_dir" != "." ]; do
    check_dir=$(dirname "$check_dir")
  done
  if [ -w "$check_dir" ] 2>/dev/null; then
    ok "Write permissions to $check_dir"
  else
    warn "No write permissions to $check_dir — install may fail."
    checks_passed=false
  fi

  # 3. Existing plugin
  if [ -f "$PLUGIN_DIR/__init__.py" ]; then
    warn "Plugin already installed at $PLUGIN_DIR"
    info "This will overwrite all plugin files."
    info "Config ($CONFIG_FILE) will NOT be touched."
    local version=""
    if command -v hermes &>/dev/null; then
      version=$(hermes plugins list 2>/dev/null | grep ai-memory | head -1 || true)
      if [ -n "$version" ]; then
        info "Current: $version"
      fi
    fi
  else
    ok "No existing plugin at $PLUGIN_DIR (fresh install)"
  fi

  # 4. Wrong path
  if [ -e "$WRONG_PLUGIN_DIR" ]; then
    warn "Found $WRONG_PLUGIN_DIR — this is the wrong path."
    info "User-installed plugins belong in $PLUGIN_DIR"
  fi

  # 5. Hermes CLI
  if command -v hermes &>/dev/null; then
    ok "Hermes CLI found: $(which hermes)"
  else
    warn "Hermes CLI not found — you will need to enable the plugin manually."
  fi

  # 6. Hermes process
  if hermes_running; then
    warn "Hermes process appears to be running."
    info "You will need to restart Hermes after install for changes to take effect."
  fi

  # 7. ai-memory server
  info "Checking ai-memory server at $AI_MEMORY_SERVER_URL ..."
  if curl -sf --connect-timeout 3 "$AI_MEMORY_SERVER_URL/admin/status" >/dev/null 2>&1; then
    ok "ai-memory server is reachable"
  else
    warn "ai-memory server at $AI_MEMORY_SERVER_URL is not reachable."
    info "The plugin will install but will not function until the server is running."
  fi

  echo ""
  if [ "$checks_passed" = "false" ]; then
    echo "  Some checks failed. Review the warnings above before proceeding."
  else
    echo "  All checks passed."
  fi
}

# --- Verified download ---
# The plugin comes from a GitHub *release*, not from the main branch: the
# release workflow publishes ai-memory-hermes-plugin.tar.gz with a SHA256SUMS
# file, and the archive is checked against it before anything is unpacked.
# The checksum proves the download is the file the release published; it
# cannot protect against a compromised repository account.
REPO_RELEASES="https://github.com/MrLuciano/ai-memory-hermes-plugin/releases"
RELEASE_ASSET="ai-memory-hermes-plugin.tar.gz"

release_url() {
  if [ "$PLUGIN_REF" = "latest" ]; then
    echo "$REPO_RELEASES/latest/download/$1"
  else
    echo "$REPO_RELEASES/download/$PLUGIN_REF/$1"
  fi
}

sha256_of() {
  if command -v sha256sum &>/dev/null; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum &>/dev/null; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    err "sha256sum or shasum is required to verify the download."
    return 1
  fi
}

# Download, verify and unpack the plugin source into $1.
download_plugin() {
  local dest="$1" archive="$1/plugin.tar.gz" url expected actual
  if [ -n "${REPO_TARBALL_URL:-}" ]; then
    case "$REPO_TARBALL_URL" in
      https://*) ;;
      *) err "REPO_TARBALL_URL must be an https:// URL."; return 1 ;;
    esac
    url="$REPO_TARBALL_URL"
    expected="${REPO_SHA256:-}"
    if [ -z "$expected" ] && [ "$INSECURE_SKIP_VERIFY" != "true" ]; then
      err "REPO_TARBALL_URL needs REPO_SHA256=<sha256 of the archive>,"
      err "or --insecure-skip-verify to install it unchecked."
      return 1
    fi
  else
    url="$(release_url "$RELEASE_ASSET")"
    if ! curl -fsSL "$(release_url SHA256SUMS)" -o "$dest/SHA256SUMS"; then
      err "could not download SHA256SUMS for release '$PLUGIN_REF'."
      return 1
    fi
    expected="$(awk -v f="$RELEASE_ASSET" '$2 == f || $2 == "*" f {print $1; exit}' "$dest/SHA256SUMS")"
    if [ -z "$expected" ]; then
      err "SHA256SUMS lists no checksum for $RELEASE_ASSET."
      return 1
    fi
  fi
  info "Downloading: $url"
  if ! curl -fsSL "$url" -o "$archive"; then
    err "download failed: $url"
    return 1
  fi
  if [ -n "$expected" ]; then
    actual="$(sha256_of "$archive")" || return 1
    if [ "$(echo "$actual" | tr 'A-F' 'a-f')" != "$(echo "$expected" | tr 'A-F' 'a-f')" ]; then
      err "checksum mismatch for $url"
      err "  expected $expected"
      err "  got      $actual"
      return 1
    fi
    info "Verified:    sha256 $actual"
  else
    warn "installing an UNVERIFIED archive (--insecure-skip-verify)."
  fi
  tar -xzf "$archive" -C "$dest" --strip-components=1
}

# --- Main ---
echo "==> ai-memory Hermes plugin installer"
echo ""
if [ "$DRY_RUN" = "true" ]; then
  echo "  *** DRY RUN MODE — no changes will be made ***"
fi

# Locate this script's directory (works with symlinks)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
PLUGIN_SRC="$PROJECT_DIR/plugins/memory/ai-memory"
DOWNLOAD_DIR=""
# The download is removed however the script exits, a failure included.
cleanup_download() {
  if [ -n "$DOWNLOAD_DIR" ]; then rm -rf "$DOWNLOAD_DIR"; fi
}
trap cleanup_download EXIT

# If the local repo isn't present (e.g. curl one-liner via process substitution),
# download the plugin source from GitHub.
if [ ! -f "$PLUGIN_SRC/__init__.py" ]; then
  if ! command -v curl &>/dev/null || ! command -v tar &>/dev/null; then
    err "plugin source not found locally and curl/tar are required to download it."
    err "Either clone the repository or install curl and tar, then re-run."
    exit 1
  fi

  DOWNLOAD_DIR="$(mktemp -d)"
  if [ "$DRY_RUN" = "true" ]; then
    info "[DRY RUN] Would download and verify release '$PLUGIN_REF'"
  elif ! download_plugin "$DOWNLOAD_DIR"; then
    exit 1
  fi
  PLUGIN_SRC="$DOWNLOAD_DIR/plugins/memory/ai-memory"

  if [ "$DRY_RUN" != "true" ] && [ ! -f "$PLUGIN_SRC/__init__.py" ]; then
    err "downloaded plugin source not found at $PLUGIN_SRC"
    exit 1
  fi
fi

# Resolve HERMES_HOME
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
PLUGIN_DIR="$HERMES_HOME/plugins/ai-memory"
CONFIG_FILE="$HERMES_HOME/ai-memory.json"
WRONG_PLUGIN_DIR="$HERMES_HOME/plugins/memory/ai-memory"

echo "  Source:      $PLUGIN_SRC"
echo "  Target:      $PLUGIN_DIR"
echo "  Server URL:  $AI_MEMORY_SERVER_URL"

# Run pre-flight checks
preflight

# Show planned actions
echo ""
echo "==> Planned actions"
echo ""
echo "  1. Create $HERMES_HOME/plugins/ (if needed)"
if [ -n "$DOWNLOAD_DIR" ]; then
  echo "  2. Copy plugin files from downloaded source → $PLUGIN_DIR"
else
  echo "  2. Symlink plugin: $PLUGIN_SRC → $PLUGIN_DIR"
fi
if [ ! -f "$CONFIG_FILE" ]; then
  echo "  3. Create config: $CONFIG_FILE"
else
  echo "  3. Config: $CONFIG_FILE (already exists, untouched)"
fi

# Confirmation
confirm "This will install the ai-memory plugin to:
  $PLUGIN_DIR

  Config file ($CONFIG_FILE) will not be modified if it already exists."

# --- Install ---
echo ""
echo "==> Installing"

# Create target directory
run mkdir -p "$HERMES_HOME/plugins"

# If the target exists but is empty, treat it as not installed
if [ -d "$PLUGIN_DIR" ] && [ ! -f "$PLUGIN_DIR/__init__.py" ]; then
  info "Target exists but is empty; removing and re-installing."
  run rm -rf "$PLUGIN_DIR"
fi

# Symlink or copy
if [ -n "$DOWNLOAD_DIR" ]; then
  run rm -rf "$PLUGIN_DIR"
  run cp -r "$PLUGIN_SRC" "$PLUGIN_DIR"
  info "Install:     copy (from downloaded source)"
elif command -v ln &>/dev/null; then
  run ln -sfn "$PLUGIN_SRC" "$PLUGIN_DIR"
  info "Install:     symlink"
else
  run cp -r "$PLUGIN_SRC" "$PLUGIN_DIR"
  info "Install:     copy"
fi

# Write initial config if none exists
if [ ! -f "$CONFIG_FILE" ]; then
  if [ "$DRY_RUN" = "true" ]; then
    info "[DRY RUN] Would create $CONFIG_FILE with server_url=$AI_MEMORY_SERVER_URL"
  else
    cat > "$CONFIG_FILE" <<EOF
{
  "server_url": "$AI_MEMORY_SERVER_URL",
  "search_scope": "project"
}
EOF
  fi
  info "Config:      $CONFIG_FILE (created)"
else
  info "Config:      $CONFIG_FILE (exists, untouched)"
fi

# Cleanup temp download if used
if [ -n "$DOWNLOAD_DIR" ]; then
  run rm -rf "$DOWNLOAD_DIR"
  info "Cleanup:     removed temporary download"
fi

# Verify install
if [ "$DRY_RUN" != "true" ] && [ ! -f "$PLUGIN_DIR/__init__.py" ]; then
  echo ""
  err "install verification failed — $PLUGIN_DIR/__init__.py is missing."
  exit 1
fi

echo ""
if [ "$DRY_RUN" = "true" ]; then
  echo "==> Dry run complete. No changes were made."
  echo "    Re-run without --dry-run to apply."
else
  echo "==> Done. Run these commands to enable:"
  echo ""
  echo "    hermes plugins enable ai-memory"
  echo "    hermes memory setup"
  echo "    hermes memory status"
fi
