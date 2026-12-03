#!/bin/bash
# Back up the database and the uploads bucket to the "backup:" S3 remote (rclone, configured
# from RCLONE_CONFIG_* env in compose.prod.yml).
#   backup.sh            one backup now
#   backup.sh --nightly  one now, then one a day at BACKUP_AT (UTC); the compose service default
# Dumps older than BACKUP_KEEP_DAYS are deleted. Uploaded files are copied, never deleted.
set -euo pipefail

backup() {
	local name dump
	name="dineos-$(date -u +%Y%m%dT%H%M%SZ).dump"
	dump="/tmp/$name"
	# Dump to disk first and read it back: a dump cut short must never replace a good one.
	pg_dump --format=custom --file="$dump"
	pg_restore --list "$dump" >/dev/null
	rclone copyto "$dump" "backup:$BACKUP_BUCKET/db/$name"
	rm -f "$dump"
	rclone delete --min-age "${BACKUP_KEEP_DAYS}d" "backup:$BACKUP_BUCKET/db"
	rclone copy files:uploads "backup:$BACKUP_BUCKET/files"
	touch /tmp/last-ok
	echo "backup ok: $name"
}

if [ "${1:-}" != "--nightly" ]; then
	backup
	exit
fi
while true; do
	# Its own process: inside `backup || ...` bash would ignore set -e, and a failed upload
	# would still prune old dumps and report success.
	"$0" || echo "backup FAILED" >&2
	now=$(date -u +%s)
	next=$(date -u -d "today $BACKUP_AT" +%s)
	[ "$next" -gt "$now" ] || next=$(date -u -d "tomorrow $BACKUP_AT" +%s)
	sleep $((next - now))
done
