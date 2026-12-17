#!/usr/bin/env bash
# Prepare the local AWS stack (no AWS account): DynamoDB Local, the table, SAM images and a
# local copy of the template. Then start `sam local start-lambda` and `start-api` (see README).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.docker/run/docker.sock}"

docker info >/dev/null 2>&1 || { echo "Docker is not running: open Docker Desktop first" >&2; exit 1; }
command -v sam >/dev/null || { echo "SAM CLI missing: brew install aws-sam-cli" >&2; exit 1; }
curl -sf -m 3 http://127.0.0.1:11434/api/version >/dev/null || echo "note: Ollama is not running; agent steps will use their labelled deterministic fallback"

echo "1/4 DynamoDB Local"
docker compose -f "$ROOT/infra/local/docker-compose.yml" up -d dynamodb-local
for _ in $(seq 1 20); do
  code=$(curl -s -o /dev/null -w '%{http_code}' -m 2 http://127.0.0.1:8010 || true)
  [ "$code" = "400" ] && break; sleep 1
done

echo "2/4 table"
(cd "$ROOT/backend" && .venv/bin/python -m scripts.local_dynamodb --endpoint http://localhost:8010 --table warmthgrid-local)

echo "3/4 sam build"
(cd "$ROOT/infra" && sam build 2>&1 | grep -E "Build Succeeded|Error" )

echo "4/4 local template"
SAMPY="$(dirname "$(readlink -f "$(command -v sam)")")/python3"  # SAM CLI's own Python (parses CloudFormation tags)
[ -x "$SAMPY" ] || { echo "could not find SAM CLI's Python at $SAMPY" >&2; exit 1; }
"$SAMPY" "$ROOT/infra/local/make_local_template.py"
echo "ready (a new local key was written: restart any running sam local / web-on-SAM processes). Start sam local start-lambda (port 3001) and start-api (port 3005), see README"
