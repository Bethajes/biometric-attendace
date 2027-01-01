#!/bin/bash
# SmartAttend: update the application on the cPanel server.
#
# cPanel runs this after "Deploy HEAD Commit" (.cpanel.yml). To run it by hand:
#   bash scripts/cpanel-deploy.sh
#
# The new code is already in this folder by then. This script
#   1. installs the packages, builds the web app and collects the static files,
#   2. backs the database up, then changes its tables,
#   3. restarts the application and opens the live site.
# When a step fails, it puts the previous code, packages and web app back. It
# never restores the database: that would lose every scan since the backup.
# The previous code works with the newer tables.
#
# Settings, and how to restore a backup: docs/cpanel-deployment.md

set -uo pipefail
# Closing the window must not leave half an update.
trap '' HUP PIPE
PATH="$PATH:/usr/local/cpanel/3rdparty/bin"
# Git sets these when it starts a hook, and they would point it elsewhere.
unset $(git rev-parse --local-env-vars 2>/dev/null)

HOME_DIR="$(cd "$HOME" && pwd -P)"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
BACKEND="$REPO/backend"
FRONTEND="$REPO/frontend"
WEB_APP="$FRONTEND/dist-live"
STATIC="$BACKEND/staticfiles"
SETTINGS_FILE="$HOME_DIR/.smartattend_env"
STATE="$HOME_DIR/.smartattend"
BEFORE="$STATE/before"
export DJANGO_SETTINGS_MODULE=config.settings.production

log() { echo "[smartattend $(date '+%F %T')] $*"; }

# ── Settings ───────────────────────────────────────────────────────────

# A setting of this script, from the environment or from the settings file.
setting() {
    if [ -n "${!1:-}" ]; then
        echo "${!1}"
    else
        sed -nE "s/^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=[[:space:]]*[\"']?([^\"']*)[\"']?[[:space:]]*$/\2/p" \
            "$SETTINGS_FILE" 2>/dev/null | tail -1
    fi
}

# Does the application find this setting?
is_set() {
    [ -n "${!1:-}" ] || grep -Eqs "^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=[[:space:]]*[^[:space:]]" \
        "$SETTINGS_FILE" "$BACKEND/.env" "$REPO/.env"
}

find_python() {
    local folder found=''
    VENV="$(setting VENV_DIR)"
    if [ -z "$VENV" ]; then
        # cPanel makes ~/virtualenv/<folder of the application>/<Python version>/.
        for folder in "$HOME_DIR/virtualenv/${BACKEND#"$HOME_DIR"/}" "$HOME_DIR/virtualenv"; do
            found="$(ls -d "$folder"/*/bin/python 2>/dev/null | sort -V | tail -1)"
            [ -z "$found" ] || break
        done
        VENV="${found%/bin/python}"
    fi
    if [ ! -x "$VENV/bin/python" ]; then
        log "ERROR: the Python environment of the application was not found. Register the application in Setup Python App, or set VENV_DIR."
        return 1
    fi
    log "Python environment: $VENV"
    # On some servers this also brings the variables of Setup Python App.
    set +u
    [ ! -f "$VENV/bin/activate" ] || . "$VENV/bin/activate" >/dev/null 2>&1
    set -u
}

find_node() {
    local candidate version newest=0
    NODE="$(setting NODE_BIN)"
    [ -z "$NODE" ] || return 0
    for candidate in "$(command -v node)" /usr/local/bin/node /opt/cpanel/ea-nodejs*/bin/node /opt/alt/alt-nodejs*/root/usr/bin/node; do
        version="$("$candidate" -p 'process.versions.node.split(".")[0]' 2>/dev/null)" || continue
        if [ "$version" -ge 18 ] && [ "$version" -gt "$newest" ]; then
            newest="$version"
            NODE="$candidate"
        fi
    done
}

check_settings() {
    local name missing=''
    find_python || return 1
    for name in SECRET_KEY DATABASE_URL; do
        is_set "$name" || missing="$missing $name"
    done
    [ -n "$missing" ] || return 0
    log "ERROR: this script does not see:$missing."
    log "Write them in $SETTINGS_FILE. The application reads that file too."
    log "Before you choose the database, read \"Which database does the site use today?\" in docs/cpanel-deployment.md."
    return 1
}

# ── Steps ──────────────────────────────────────────────────────────────

manage() { (cd "$BACKEND" && "$VENV/bin/python" manage.py "$@"); }

install_packages() {
    "$VENV/bin/python" -m pip freeze > "$BEFORE/packages.partial" &&
        mv "$BEFORE/packages.partial" "$BEFORE/packages.txt" &&
        "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r "$REPO/requirements.txt"
}

# The tables must be changed in the database that the application uses.
check_database() {
    local used records="$BACKEND/db.sqlite3"
    manage check && DATABASE="$(manage database_in_use)" || return 1
    log "Database: $DATABASE"
    used="$(cat "$STATE/database" 2>/dev/null)"
    if [ -n "$used" ]; then
        same_database "$used"
    elif [ "$DATABASE" != "sqlite $records" ] && [ -f "$records" ] && ! git -C "$REPO" diff --quiet -- "$records"; then
        # Before January 2027 the application did not say which database it
        # uses. It did not read the settings file either: without a variable in
        # Setup Python App, it kept the records in this file.
        log "ERROR: backend/db.sqlite3 was changed on this server, so the site may keep its records there, and not in the database above."
        log "Read \"Which database does the site use today?\" in docs/cpanel-deployment.md, and follow it before you update."
        return 1
    fi
}

same_database() {
    [ "$1" != "$DATABASE" ] || return 0
    log "ERROR: the application uses one database and this script another."
    log "  application: $1"
    log "  this script: $DATABASE"
    log "Set the same DATABASE_URL for both: in $SETTINGS_FILE, or in Setup Python App."
    return 1
}

build_web_app() {
    find_node
    rm -rf "$WEB_APP.new"
    if [ -z "$NODE" ] || [ "$(setting SKIP_WEB_BUILD)" = yes ]; then
        log "Not building the web app: the one in the repository is used (frontend/dist)."
        return 0
    fi
    log "Building the web app with Node $("$NODE" --version)"
    (
        cd "$FRONTEND" && PATH="$(dirname "$NODE"):$PATH" &&
            npm ci --include=dev --no-audit --no-fund && npm run build -- --outDir "$WEB_APP.new"
    ) && [ -f "$WEB_APP.new/index.html" ]
}

switch_web_app() {
    if [ -d "$WEB_APP" ]; then mv "$WEB_APP" "$BEFORE/web_app" || return 1; fi
    touch "$BEFORE/web_app_switched"
    if [ -d "$WEB_APP.new" ]; then mv "$WEB_APP.new" "$WEB_APP" || return 1; fi
}

collect_static_files() {
    if [ -d "$STATIC" ]; then cp -Rp "$STATIC" "$BEFORE/staticfiles" || return 1; fi
    touch "$BEFORE/static_switched"
    manage collectstatic --no-input --clear
}

back_up_database() {
    if [ "${BACKUP_DONE:-}" = yes ]; then
        log "No backup: BACKUP_DONE=yes says that you made one."
        return 0
    fi
    manage backup_database
}

change_tables() { manage migrate --no-input; }

restart() { mkdir -p "$BACKEND/tmp" && touch "$BACKEND/tmp/restart.txt"; }

# What the live site answers: 200 when it works, 000 when it is out of reach.
open_site() {
    local answer
    answer="$(curl --silent --output /dev/null --write-out '%{http_code}' --connect-timeout 10 --max-time 60 \
        "$SITE/app/" 2>/dev/null)"
    echo "${answer:-000}"
}

restart_and_check() {
    local answer bad=0 started=no end=$((SECONDS + ${SITE_WAIT:-60}))
    rm -f "$STATE/database"
    restart || return 1
    # The old processes can answer for some seconds more.
    while [ "$SECONDS" -lt "$end" ]; do
        answer="$(open_site)"
        # The application writes this file when it starts.
        [ ! -f "$STATE/database" ] || started=yes
        if [ "$answer" = 200 ]; then
            [ "$started" = no ] || break
        else
            bad=$((bad + 1))
            [ "$bad" -lt 3 ] || break
        fi
        sleep "${SITE_PAUSE:-3}"
    done
    if [ "$started" = yes ]; then
        same_database "$(cat "$STATE/database")" || return 1
    fi
    if [ "$answer" = 200 ] && [ "$started" = yes ]; then
        log "The live site works: $SITE/app/"
    elif [ "$answer" = 200 ]; then
        log "WARNING: $SITE answers, but the application has not restarted. Press Restart in Setup Python App."
    elif [[ "$answer" = 5* ]] || [ "$ANSWER_BEFORE" = 200 ]; then
        log "ERROR: $SITE/app/ answers $answer. The reason is in $BACKEND/stderr.log, or in cPanel under Errors."
        return 1
    else
        log "WARNING: $SITE/app/ could not be checked from this server (answer $answer). Open it in a browser now."
    fi
}

# ── Going back ─────────────────────────────────────────────────────────

# The version that the last update ended with. The first time, the last other
# version that was in this folder.
previous_version() {
    local commit
    commit="$(cat "$STATE/version" 2>/dev/null)" ||
        commit="$(git -C "$REPO" log --walk-reflogs --format=%H | grep --invert-match --max-count=1 "$(git -C "$REPO" rev-parse HEAD)")"
    [ -z "$commit" ] || git -C "$REPO" rev-parse --quiet --verify "$commit^{commit}"
}

go_back() {
    local complete=yes
    trap '' INT
    if [ -z "$PREVIOUS" ]; then
        log "No earlier version is known, so nothing was put back. Correct the problem and run this script again."
        return
    fi
    log "Putting version ${PREVIOUS:0:7} back."
    # --keep never overwrites a file that was changed on this server, such as a
    # database in the folder. It stops instead.
    if ! git -C "$REPO" reset --quiet --keep "$PREVIOUS"; then
        log "ERROR: the code could not be put back, so the packages and the web app stay new too. Open $SITE/app/ now."
        return
    fi
    rm -rf "$WEB_APP.new"
    if [ -f "$BEFORE/packages.txt" ]; then
        "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r "$BEFORE/packages.txt" || complete=no
    fi
    if [ -f "$BEFORE/web_app_switched" ]; then
        rm -rf "$WEB_APP"
        if [ -d "$BEFORE/web_app" ]; then mv "$BEFORE/web_app" "$WEB_APP" || complete=no; fi
    fi
    if [ -f "$BEFORE/static_switched" ]; then
        rm -rf "$STATIC"
        if [ -d "$BEFORE/staticfiles" ]; then mv "$BEFORE/staticfiles" "$STATIC" || complete=no; fi
    fi
    restart || complete=no
    if [ "$complete" = yes ]; then
        log "The previous version is back. Nothing was taken out of the database."
    else
        log "ERROR: not everything could be put back. Read the lines above, and open $SITE/app/ now."
    fi
}

# ── Start ──────────────────────────────────────────────────────────────

main() {
    local step stopped=no
    # Ctrl-C counts as a step that failed, so the previous version comes back.
    trap 'stopped=yes' INT
    mkdir -p "$STATE" && chmod 700 "$STATE" || return 1
    exec 9> "$STATE/lock"
    if command -v flock >/dev/null && ! flock --nonblock 9; then
        log "ERROR: another update is still running."
        return 1
    fi
    rm -rf "$BEFORE" && mkdir "$BEFORE" || return 1
    SITE="$(setting SITE_URL)"
    SITE="${SITE:-https://biometric.agrigebeta.com}"
    PREVIOUS="$(previous_version)"
    ANSWER_BEFORE="$(open_site)"
    log "Updating to version $(git -C "$REPO" log -1 --format='%h (%s)')"

    for step in check_settings install_packages check_database build_web_app switch_web_app \
        collect_static_files back_up_database change_tables restart_and_check; do
        log "Step: ${step//_/ }"
        if ! "$step" || [ "$stopped" = yes ]; then
            log "ERROR: the step \"${step//_/ }\" failed."
            go_back
            return 1
        fi
    done
    git -C "$REPO" rev-parse HEAD > "$STATE/version"
    rm -rf "$BEFORE"
    log "The update is complete."
}

LOG="$HOME_DIR/smartattend-deploy.log"
touch "$LOG" && chmod 600 "$LOG"
# On one line, because Git may replace this file while it runs.
{ main 2>&1 | tee -i -a "$LOG"; exit "${PIPESTATUS[0]}"; }
