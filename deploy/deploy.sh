#!/bin/bash
# Deploy eines einzelnen Service per Git-Tag:  ./deploy/deploy.sh cpms v0.1.0
# 1. Tag auschecken  2. Image bauen (alter Container handelt weiter)  3. up -d ersetzt nur diesen Service.
set -euo pipefail
SERVICE="${1:?Service fehlt (z. B. cpms)}"
TAG="${2:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [[ -n "$TAG" ]]; then
  git fetch --tags --quiet
  git -c advice.detachedHead=false checkout "$TAG"
  export CPMS_VERSION="$TAG"
else
  export CPMS_VERSION="${CPMS_VERSION:-$(git describe --tags --always)}"
fi
COMPOSE="services/${SERVICE}/compose.yml"
[[ -f "$COMPOSE" ]] || { echo "unbekannter Service: $SERVICE"; exit 1; }
echo "Deploy $SERVICE @ $CPMS_VERSION"
docker compose -f "$COMPOSE" build
docker compose -f "$COMPOSE" up -d
docker compose -f "$COMPOSE" ps
