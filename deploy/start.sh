#!/bin/sh
# Container entrypoint: migrate, optionally seed, then run API, worker and web server.
# If any process exits, the container exits so the platform restarts it.
set -eu
cd /app/backend

if [ -z "${PD_PUBLIC_BASE_URL:-}" ] && [ -n "${RENDER_EXTERNAL_URL:-}" ]; then
  export PD_PUBLIC_BASE_URL="$RENDER_EXTERNAL_URL"
fi

python -m app.db.migrate
if [ "${PD_SEED_ON_START:-false}" = "true" ]; then
  python -m app.seed ${PD_SEED_ARGS:-}
fi

uvicorn app.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips=127.0.0.1 \
  --workers "${PD_API_WORKERS:-2}" &
API_PID=$!
python -m app.worker &
WORKER_PID=$!
( cd /app/web && HOSTNAME=0.0.0.0 PORT="${PORT:-7860}" node server.js ) &
WEB_PID=$!

trap 'kill -TERM $API_PID $WORKER_PID $WEB_PID 2>/dev/null' TERM INT
# exit as soon as any child exits (POSIX sh has no wait -n; poll)
while kill -0 $API_PID 2>/dev/null && kill -0 $WORKER_PID 2>/dev/null && kill -0 $WEB_PID 2>/dev/null; do
  sleep 2
done
echo "a process exited; stopping container" >&2
kill -TERM $API_PID $WORKER_PID $WEB_PID 2>/dev/null || true
wait || true
exit 1
