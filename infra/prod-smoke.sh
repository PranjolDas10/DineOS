#!/bin/bash
# Runs the production stack locally and checks it end to end, then removes it (volumes too).
#   bash infra/prod-smoke.sh            (from the repo root; needs docker, curl, python3)
# Project "dineos-prodtest" on ports 8080/8443 with Caddy's own CA, so it never touches the dev
# stack. Checks: TLS + headers, health, demo sign-in, a signed pickup webhook arriving on the
# live order stream through Caddy, a presigned upload through the files host, and a backup
# restored into a scratch database with the same row counts. KEEP=1 leaves the stack running.
set -euo pipefail
cd "$(dirname "$0")"

P=dineos-prodtest
ENV=$(mktemp)
secret() { python3 -c "import secrets; print(secrets.token_urlsafe(32))"; }
cat >"$ENV" <<EOF
WEB_DOMAIN=app.localhost
API_DOMAIN=api.localhost
FILES_DOMAIN=files.localhost
CADDY_TLS=internal
HTTP_PORT=8080
HTTPS_PORT=8443
PUBLIC_PORT_SUFFIX=:8443
POSTGRES_PASSWORD=$(secret)
APP_DB_PASSWORD=$(secret)
JWT_SECRET=$(secret)
CUSTOMER_HASH_KEY=$(secret)
BFF_SHARED_SECRET=$(secret)
REDIS_PASSWORD=$(secret)
S3_ACCESS_KEY=$(secret)
S3_SECRET_KEY=$(secret)
BACKUP_S3_ENDPOINT=http://seaweedfs:8333
BACKUP_S3_REGION=us-east-1
BACKUP_BUCKET=backups
PG_SHARED_BUFFERS=256MB
EOF
# Local stand-in for off-site storage: the stack's own SeaweedFS, same keys.
grep '^S3_ACCESS_KEY=' "$ENV" | sed 's/^S3_/BACKUP_S3_/' >>"$ENV"
grep '^S3_SECRET_KEY=' "$ENV" | sed 's/^S3_/BACKUP_S3_/' >>"$ENV"

dc() { docker compose -p "$P" --env-file "$ENV" -f docker-compose.yml -f compose.prod.yml -f compose.demo.yml "$@"; }
cleanup() { [ "${KEEP:-0}" = 1 ] || dc down -v --remove-orphans >/dev/null 2>&1; rm -f "$ENV"; }
trap cleanup EXIT

R=(--resolve app.localhost:8443:127.0.0.1 --resolve api.localhost:8443:127.0.0.1 --resolve files.localhost:8443:127.0.0.1)
c() { curl -sk "${R[@]}" "$@"; }
API=https://api.localhost:8443
ok() { echo "PASS $*"; }
fail() { echo "FAIL $*" >&2; exit 1; }
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

dc up -d --build --wait --wait-timeout 900 caddy worker celery
dc up -d backup
dc run --rm migrate python -m app.seed --reset >/dev/null
ok "stack up, migrated, demo seeded"

exposed=$(docker ps --filter "label=com.docker.compose.project=$P" --format '{{.Names}} {{.Ports}}' | grep -- '->' | grep -v caddy || true)
[ -z "$exposed" ] || fail "only Caddy may publish ports: $exposed"
ok "only Caddy publishes ports"

c -o /dev/null -w '%{http_code}' "$API/healthz" | grep -q 200 || fail healthz
c -o /dev/null -w '%{http_code}' "$API/readyz" | grep -q 200 || fail readyz
ok "healthz + readyz over TLS"

h=$(c -D - -o /dev/null https://app.localhost:8443/login)
grep -qi '^strict-transport-security' <<<"$h" || fail "no HSTS on web"
grep -qi '^content-security-policy' <<<"$h" || fail "no CSP on web"
grep -qi '^server:' <<<"$h" && fail "Server header leaks"
c -o /dev/null -w '%{http_code}' http://app.localhost:8080/login --resolve app.localhost:8080:127.0.0.1 | grep -q 308 \
	|| fail "http does not redirect to https"
ok "web: security headers, http -> https"

tok=$(c -X POST "$API/v1/auth/login" -H 'content-type: application/json' \
	-d '{"email":"demo@dineos.dev","password":"demo-password-123"}' | json 'd["access_token"]')
[ -n "$tok" ] || fail login
A=(-H "authorization: Bearer $tok")
ok "demo owner signs in through the API host"

# Pickup integration: turn it on (or rotate its secret) to learn the signing key.
tid=$(c "${A[@]}" "$API/v1/auth/me" | json 'd["tenant_id"]')
iid=$(c "${A[@]}" "$API/v1/integrations" | json 'next((i["id"] for i in d["items"] if i["provider"]=="pickup"), "")')
if [ -n "$iid" ]; then
	out=$(c "${A[@]}" -X POST "$API/v1/integrations/$iid/rotate-secret")
else
	out=$(c "${A[@]}" -X POST "$API/v1/integrations" -H 'content-type: application/json' -d '{"provider":"pickup"}')
fi
key=$(json 'd["secret"]' <<<"$out")

stream=$(mktemp)
c -N "${A[@]}" "$API/v1/orders/stream" >"$stream" &
spid=$!
sleep 2
body='{"order_id":"smoke-1","version":1,"placed_at":"'"$(date -u +%Y-%m-%dT%H:%M:%SZ)"'","status":"completed","tax_cents":0,"tip_cents":0,"items":[{"name":"Smoke test","quantity":1,"unit_price_cents":100}]}'
sig=$(printf '%s' "$body" | python3 -c "import hmac,hashlib,sys; print(hmac.new(sys.argv[1].encode(), sys.stdin.buffer.read(), hashlib.sha256).hexdigest())" "$key")
code=$(c -o /dev/null -w '%{http_code}' -X POST "$API/v1/webhooks/pickup/$tid" -H 'content-type: application/json' -H "x-dineos-signature: $sig" -d "$body")
[[ $code == 2* ]] || fail "pickup webhook answered $code"
for _ in $(seq 30); do grep -q smoke-1 "$stream" && break; sleep 1; done
kill $spid 2>/dev/null || true
grep -q smoke-1 "$stream" || fail "webhook order never reached the live stream"
rm -f "$stream"
ok "signed webhook -> order on the SSE stream through Caddy"

up=$(c "${A[@]}" -X POST "$API/v1/receipts/upload-url" -H 'content-type: application/json' -d '{"content_type":"image/jpeg"}')
url=$(json 'd["upload_url"]' <<<"$up")
[[ $url == https://files.localhost:8443/* ]] || fail "presigned URL is not on the files host: $url"
c -o /dev/null -w '%{http_code}' -X PUT -H 'content-type: image/jpeg' --data-binary 'not really a jpeg' "$url" | grep -q 200 \
	|| fail "presigned PUT through Caddy refused"
c -o /dev/null -w '%{http_code}' https://files.localhost:8443/uploads/ | grep -q 403 || fail "unsigned storage request allowed"
ok "presigned upload via the files host; unsigned refused"

# A backup that can't upload must fail loudly (and so skip pruning and the health file).
if out=$(dc exec -T -e RCLONE_CONFIG_BACKUP_SECRET_ACCESS_KEY=wrong backup backup.sh 2>&1); then
	fail "backup with a wrong key exited 0"
fi
grep -q 'backup ok' <<<"$out" && fail "backup with a wrong key claimed success"
ok "a failed upload fails the backup"
dc exec -T backup backup.sh | grep -q 'backup ok' || fail backup
dc exec -T backup restore.sh latest dineos_restore >/dev/null
count() { dc exec -T postgres psql -U dineos -d "$1" -tAc \
	"SELECT (SELECT count(*) FROM orders) || '/' || (SELECT count(*) FROM ledger_entries) || '/' || (SELECT count(*) FROM shifts)"; }
live=$(count dineos)
restored=$(count dineos_restore)
[ "$live" = "$restored" ] || fail "restored counts $restored differ from live $live"
ok "backup restored into a scratch database; orders/ledger entries/shifts match ($live)"

echo "ALL PASS"
