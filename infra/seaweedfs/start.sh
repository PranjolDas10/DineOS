#!/bin/sh
# Starts SeaweedFS with S3 auth on: one identity (the API and worker) from S3_ACCESS_KEY and
# S3_SECRET_KEY. Once any identity exists SeaweedFS refuses unsigned requests, so files are
# reachable only with those keys or a presigned URL the API signed with them.
# Used by infra/docker-compose.yml and by CI (same file, so they cannot drift).
set -eu
: "${S3_ACCESS_KEY:?set S3_ACCESS_KEY}" "${S3_SECRET_KEY:?set S3_SECRET_KEY}"
printf '{"identities":[{"name":"dineos","credentials":[{"accessKey":"%s","secretKey":"%s"}],"actions":["Admin","Read","List","Tagging","Write"]}]}\n' \
  "$S3_ACCESS_KEY" "$S3_SECRET_KEY" > /tmp/s3.json
# Each bucket grows 7 volumes at once and the default is 8 slots of 30 GB, so a second bucket
# left the first with no writable volume (uploads failed with InternalError). 1 GB x 100 slots.
exec weed server -s3 -dir=/data -s3.config=/tmp/s3.json -master.volumeSizeLimitMB=1024 -volume.max=100
