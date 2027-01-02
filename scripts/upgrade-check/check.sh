#!/bin/bash
# Upgrade a database that an older version made, and look for harm.
#
#   scripts/upgrade-check/check.sh <folder with the older version> <organizations: 1 or 2>
#
# DATABASE_URL names an empty throw-away database, and SECRET_KEY must be set.
# It checks that no old row changes, and that the older version still works on
# the upgraded database, because that is what runs after an update is undone.
# All people in it are made up. Never run it on a real database.
set -euo pipefail
OLD="$(cd "$1" && pwd)/backend"; COUNT="$2"
HERE="$(cd "$(dirname "$0")" && pwd)"; NEW="$HERE/../../backend"; ROWS="$(mktemp)"
trap 'rm -f "$ROWS"' EXIT
export DJANGO_SETTINGS_MODULE=config.settings.development

cd "$OLD"
python manage.py migrate --noinput > /dev/null
python "$HERE/seed.py" "$COUNT"
python "$HERE/rows.py" "$COUNT" --save "$ROWS"
cd "$NEW"
python manage.py migrate --noinput
python "$HERE/rows.py" "$COUNT" --compare "$ROWS"
cd "$OLD"
python "$HERE/use_older_version.py"
cd "$NEW"
python manage.py assign_organizations
