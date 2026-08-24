#!/bin/bash
# SmartAttend — cPanel automated deployment.
#
# Invoked by .cpanel.yml after each git push (cPanel Git Version Control).
# Safe to re-run: every step is idempotent. Full log lands in
# $HOME/smartattend-deploy.log.
#
# Expected one-time cPanel setup (docs/cpanel-deployment.md):
#   - "Setup Python App" registered with Application root = this repo's
#     backend/ directory and Startup file = passenger_wsgi.py
#   - SECRET_KEY + DATABASE_URL set as app environment variables

set -euo pipefail

log() { echo "[smartattend $(date '+%F %T')] $*"; }

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$REPO_DIR/backend"
FRONTEND_DIR="$REPO_DIR/frontend"

# ── Locate interpreters ────────────────────────────────────────────────
# Prefer the cPanel-created virtualenv for the Python App; fall back to
# whatever python3 is on PATH.
VENV_DIR="${VENV_DIR:-$(ls -d "$HOME"/virtualenv/*/ 2>/dev/null | head -1 || true)}"
if [ -n "$VENV_DIR" ] && [ -x "$VENV_DIR/bin/python" ]; then
    PY="$VENV_DIR/bin/python"
    PIP="$VENV_DIR/bin/pip"
    log "Using virtualenv $VENV_DIR"
else
    PY="$(command -v python3)"
    PIP="$PY -m pip"
    log "WARNING: no cPanel virtualenv found, using system $PY"
fi

NODE_BIN="${NODE_BIN:-$(command -v node || true)}"
if [ -z "$NODE_BIN" ]; then
    # cPanel Node selector installs are often not on the cron/git PATH.
    for candidate in /usr/local/bin/node /opt/cpanel/ea-nodejs*/bin/node; do
        [ -x "$candidate" ] && NODE_BIN="$candidate" && break
    done
fi

# ── Environment sanity checks ──────────────────────────────────────────
ENV_FILE="$HOME/.smartattend_env"
if [ -f "$ENV_FILE" ]; then
    set -a; . "$ENV_FILE"; set +a
    log "Loaded environment overrides from $ENV_FILE"
fi

if ! cd "$BACKEND_DIR"; then
    log "FATAL: backend directory missing at $BACKEND_DIR"
    exit 1
fi

export DJANGO_SETTINGS_MODULE='config.settings.production'

"$PY" -c 'import django' 2>/dev/null || {
    log "Installing backend requirements…"
    $PIP install --quiet -r requirements.txt
}

if [ -f "$ENV_FILE" ] && grep -q '^SECRET_KEY=' "$ENV_FILE"; then
    : # SECRET_KEY present via env file or cPanel app config
else
    log "WARNING: SECRET_KEY not found in $ENV_FILE — Django will refuse to boot unless set via cPanel app env vars."
fi

# ── Frontend build → frontend/dist (served by Django at /app/) ────────
if [ -d "$FRONTEND_DIR" ] && [ -n "$NODE_BIN" ]; then
    NPM="$(dirname "$NODE_BIN")/npm"
    log "Building React SPA with $($NODE_BIN --version)…"
    (cd "$FRONTEND_DIR" \
        && { [ -d node_modules ] || "$NPM" ci --no-audit --no-fund; } \
        && "$NPM" run build)
else
    log "Skipping SPA build (node unavailable) — serving last built dist/"
fi

# ── Database migrations & static assets ────────────────────────────────
log "Applying migrations…"
"$PY" manage.py migrate --no-input

log "Collecting static files…"
"$PY" manage.py collectstatic --no-input --clear

# ── Restart Passenger application server ───────────────────────────────
mkdir -p tmp
touch tmp/restart.txt
log "Deployment complete — Passenger restarted."
