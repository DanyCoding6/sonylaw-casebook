#!/usr/bin/env bash
# Nightly (3am): fetch the latest Vellum from GitHub; rebuild and restart only if it changed.
set -euo pipefail
cd /opt/casebook
OLD=$(git -C src rev-parse HEAD)
git -C src fetch -q origin main && git -C src reset -q --hard origin/main
NEW=$(git -C src rev-parse HEAD)
cp src/deploy/docker-compose.yml src/deploy/Caddyfile .
if [ "$OLD" != "$NEW" ] || [ "${1:-}" = "--force" ]; then
  echo "$(date '+%F %T') updating $OLD -> $NEW" >> data/update.log
  CASEBOOK_VERSION=$(git -C src log -1 --format=%cd-%h --date=format:%Y.%m.%d) docker compose build -q casebook
  docker compose up -d
  docker image prune -f >/dev/null
else
  echo "$(date '+%F %T') up to date ($NEW)" >> data/update.log
fi
