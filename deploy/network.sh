#!/bin/bash
# Einmalig: externes Docker-Netz fuer alle Services anlegen.
set -euo pipefail
docker network inspect cpms-net >/dev/null 2>&1 || docker network create cpms-net
echo "cpms-net vorhanden"
