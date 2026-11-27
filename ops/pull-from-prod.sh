#!/usr/bin/env bash
# Copy production onto this test system: its data WITH PERSONAL DATA (export_public_data --full) and its uploaded
# files (rsync). For the team's own test systems only: never publish the copy or pass it on (docs/data-export.md).
#
#   ops/pull-from-prod.sh
#
# Where production is comes from ops/prod.local (not in git, see .gitignore), e.g.:
#
#   PROD_HOST=root@server                 # ssh login
#   PROD_PATH=/srv/inventory_management   # the checkout there
#   PROD_SSH_OPTS="-J jumphost"           # optional: further ssh options, e.g. a jump host
#   DEV_SUPERUSER=admin                   # optional: an account to log in with here (made or given a password)
#   DEV_SUPERUSER_PASSWORD=…
#
# This database is replaced (the old one is kept in backups/); production's files are added to data/media (nothing
# here is deleted). Printers and print agents are switched off here, and mails must go nowhere (import_public_data).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
info() { printf '\033[1m==> %s\033[0m\n' "$*" >&2; }
warn() { printf '\033[33mwarning: %s\033[0m\n' "$*" >&2; }
die() { printf '\033[31merror: %s\033[0m\n' "$*" >&2; exit 1; }

[[ -f ops/prod.local ]] || die "ops/prod.local missing: set PROD_HOST and PROD_PATH there (see the top of $0)"
# shellcheck source=/dev/null
source ops/prod.local
: "${PROD_HOST:?set in ops/prod.local}" "${PROD_PATH:?set in ops/prod.local}"
read -r -a ssh_opts <<< "${PROD_SSH_OPTS:-}"
PYTHON=${PYTHON:-python3}
remote() { ssh "${ssh_opts[@]}" "$PROD_HOST" "$@"; }

# Only a SQLite database file is replaced here; mails must go nowhere (checked again by the import).
database=$("$PYTHON" manage.py shell -c "
from django.conf import settings
from inventory.management.commands.import_public_data import QUIET_MAIL
db = settings.DATABASES['default']
if 'sqlite' not in db['ENGINE'] and 'spatialite' not in db['ENGINE']:
    raise SystemExit('only a SQLite (SpatiaLite) database is replaced by this script')
if settings.EMAIL_BACKEND not in QUIET_MAIL:
    raise SystemExit('set EMAIL_BACKEND to the console backend in imzam/local_settings.py first')
print(db['NAME'])" | tail -n 1)
[[ -n $database ]] || die "no database file found in the settings"

info "Exporting on production ($PROD_HOST)"
name=$(remote "cd '$PROD_PATH' && ops/export.sh --full" | tail -n 1)
[[ $name == exports/inventory-full-*.tar ]] || die "the export on production said: $name"
mkdir -p exports
local_copy=exports/$(basename "$name")
info "Fetching $name"
scp "${ssh_opts[@]}" "$PROD_HOST:$PROD_PATH/$name" "$local_copy"
remote "rm -f '$PROD_PATH/$name'"  # personal data: not left lying on production either

info "Fetching the uploaded files (rsync into data/media)"
mkdir -p data/media
rsync -a -e "ssh ${PROD_SSH_OPTS:-}" "$PROD_HOST:$PROD_PATH/data/media/" data/media/

info "Replacing the database $database"
if [[ -f $database ]]; then
    mkdir -p backups
    backup=backups/$(basename "$database").$(date +%Y-%m-%d_%H%M%S)
    mv "$database" "$backup"
    info "The previous one is $backup"
fi
"$PYTHON" manage.py migrate --noinput
"$PYTHON" manage.py import_public_data "$local_copy"

if [[ -n ${DEV_SUPERUSER:-} ]]; then
    info "Account $DEV_SUPERUSER for logging in here"
    DEV_SUPERUSER="$DEV_SUPERUSER" DEV_SUPERUSER_PASSWORD="${DEV_SUPERUSER_PASSWORD:?set in ops/prod.local}" \
        "$PYTHON" manage.py shell -c "
import os
from django.contrib.auth import get_user_model
user, _ = get_user_model().objects.get_or_create(username=os.environ['DEV_SUPERUSER'])
user.is_staff = user.is_superuser = user.is_active = True
user.set_password(os.environ['DEV_SUPERUSER_PASSWORD'])
user.save()"
fi

info "Done: production's data in $database, its copy in $local_copy"
warn "This holds personal data: for this test system only; never publish it or pass it on."
