#!/usr/bin/env bash
# Runs every time the codespace starts: start the API, which also serves the web client, on port 8000.
cd "$(dirname "$0")/../backend"
source ~/.openhealth-env 2>/dev/null || true
pkill -f "uvicorn app.main:app" 2>/dev/null || true
setsid nohup python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 > /tmp/openhealth.log 2>&1 < /dev/null &
for i in $(seq 1 30); do
  curl -fsS http://localhost:8000/health > /dev/null 2>&1 && { echo "OpenHealth eLMIS is running on port 8000."; exit 0; }
  sleep 1
done
echo "The API did not start; see /tmp/openhealth.log" >&2
