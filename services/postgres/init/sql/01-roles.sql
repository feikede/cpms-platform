-- Rollen und Datenbanken der CPMS-Plattform. Jede Rolle besitzt nur ihre eigene Datenbank.
-- quotes: nur quotes_writer schreibt, alle anderen lesen ueber quotes_reader.
CREATE ROLE quotes_writer  LOGIN PASSWORD :'quotes_writer_pw';
CREATE ROLE quotes_reader  NOLOGIN;
CREATE ROLE cpms_app       LOGIN PASSWORD :'cpms_app_pw'       IN ROLE quotes_reader;
CREATE ROLE cpms_recal     LOGIN PASSWORD :'cpms_recal_pw'     IN ROLE quotes_reader;
CREATE ROLE tax_ledger_app LOGIN PASSWORD :'tax_ledger_app_pw' IN ROLE quotes_reader;
CREATE ROLE quotes_api     LOGIN PASSWORD :'quotes_api_pw'     IN ROLE quotes_reader;
CREATE ROLE csig_app       LOGIN PASSWORD :'csig_app_pw'       IN ROLE quotes_reader;
CREATE ROLE cexe_app       LOGIN PASSWORD :'cexe_app_pw'       IN ROLE quotes_reader;

CREATE DATABASE quotes     OWNER quotes_writer;
CREATE DATABASE cpms       OWNER cpms_app;
CREATE DATABASE tax_ledger OWNER tax_ledger_app;
CREATE DATABASE cexe       OWNER cexe_app;

REVOKE ALL ON DATABASE quotes, cpms, tax_ledger, cexe FROM PUBLIC;
GRANT CONNECT ON DATABASE quotes TO quotes_reader, quotes_writer;
GRANT CONNECT ON DATABASE cpms TO cpms_app, cpms_recal;
GRANT CONNECT ON DATABASE tax_ledger TO tax_ledger_app;
GRANT CONNECT ON DATABASE cexe TO cexe_app;

\connect quotes
GRANT USAGE ON SCHEMA public TO quotes_reader;
ALTER DEFAULT PRIVILEGES FOR ROLE quotes_writer IN SCHEMA public GRANT SELECT ON TABLES TO quotes_reader;

-- Die Rekalibrierung (cpms_recal) darf in cpms nur die Tabelle risk_params schreiben.
-- Das GRANT steht in der CPMS-Migration, weil die Tabelle erst dort entsteht.
