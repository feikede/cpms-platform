#!/bin/bash
# Laeuft nur beim allerersten Start (leeres Datenverzeichnis).
# Liest die Passwoerter aus den Docker-Secrets und uebergibt sie als psql-Variablen.
set -euo pipefail
pw() { cat "/run/secrets/$1"; }
psql -v ON_ERROR_STOP=1 --username postgres \
  -v quotes_writer_pw="$(pw quotes_writer_pw)" \
  -v cpms_app_pw="$(pw cpms_app_pw)" \
  -v cpms_recal_pw="$(pw cpms_recal_pw)" \
  -v tax_ledger_app_pw="$(pw tax_ledger_app_pw)" \
  -v quotes_api_pw="$(pw quotes_api_pw)" \
  -v csig_app_pw="$(pw csig_app_pw)" \
  -v cexe_app_pw="$(pw cexe_app_pw)" \
  -f /docker-entrypoint-initdb.d/sql/01-roles.sql
