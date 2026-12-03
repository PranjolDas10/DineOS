#!/bin/bash
# Restore a database dump from the "backup:" remote into a NEW database, then print row counts.
#   restore.sh                      latest dump -> database dineos_restore
#   restore.sh <dump name> <db>     a given dump (rclone lsf backup:$BACKUP_BUCKET/db) -> <db>
# It refuses to write into a database that exists, so it can't overwrite the live one. Swapping
# the restored copy in is a separate, deliberate step (docs/go-live.md, "Restore").
set -euo pipefail

name=${1:-latest}
target=${2:-dineos_restore}
if [ "$name" = latest ]; then
	name=$(rclone lsf "backup:$BACKUP_BUCKET/db" | sort | tail -n 1)
	[ -n "$name" ] || { echo "no dumps in backup:$BACKUP_BUCKET/db" >&2; exit 1; }
fi
rclone copyto "backup:$BACKUP_BUCKET/db/$name" /tmp/restore.dump
createdb "$target"
pg_restore --exit-on-error --dbname="$target" /tmp/restore.dump
rm -f /tmp/restore.dump
echo "restored $name into $target"
psql --dbname="$target" --no-psqlrc --tuples-only --command \
	"SELECT 'tenants ' || count(*) FROM tenants UNION ALL SELECT 'orders ' || count(*) FROM orders
	 UNION ALL SELECT 'ledger_entries ' || count(*) FROM ledger_entries"
