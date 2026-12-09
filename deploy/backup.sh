#!/bin/bash
# Taegliches Backup aller Datenbanken (per cron auf dem Host oder im Container pg-backup).
# Ergebnis wird mit age verschluesselt und soll auf ein Ziel AUSSERHALB des Hosts kopiert werden.
# TODO: Zielsystem (rsync/rclone) und age-Empfaengerschluessel festlegen.
set -euo pipefail
TS="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="${BACKUP_DIR:-/var/backups/cpms}"
mkdir -p "$OUT"
for DB in quotes cpms tax_ledger cexe; do
  docker exec postgres pg_dump -U postgres -Fc "$DB" > "$OUT/${DB}_${TS}.dump"
done
if [[ -n "${AGE_RECIPIENT:-}" ]]; then
  for f in "$OUT"/*_"${TS}".dump; do age -r "$AGE_RECIPIENT" -o "$f.age" "$f" && rm "$f"; done
fi
echo "Backup $TS fertig in $OUT"
