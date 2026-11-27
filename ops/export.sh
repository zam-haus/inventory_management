#!/usr/bin/env bash
# Export the inventory without personal data for development databases (see docs/data-export.md).
#
#   ops/export.sh           # exports/inventory-export-<date>.tar, without personal data, data only
#   ops/export.sh --full    # exports/inventory-full-<date>.tar, everything (ops/pull-from-prod.sh)
#
# Development systems load photos from here (the export without personal data).
source "$(dirname "$0")/lib.sh"

mkdir -p exports
kind=export
[[ " $* " == *" --full "* ]] && kind=full  # with personal data: for the team's own test systems (pull-from-prod.sh)
name=inventory-$kind-$(date +%Y-%m-%d_%H%M%S).tar
# exports/ is /code/exports in the app container (docker-compose.yml).
compose exec -T python ./manage.py export_public_data "/code/exports/$name" "$@"
info "Written: exports/$name"
if [[ $kind == full ]]; then
    warn "exports/$name holds personal data: never publish it or pass it on; delete it once copied."
else
    info "Before publishing it, check the warnings above and docs/data-export.md."
fi
printf '%s\n' "exports/$name"  # for scripts (pull-from-prod.sh), on stdout
