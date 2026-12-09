Deutschland · Requirements Specification · Version 1.0

Geltungsbereich: automatisierter Spot-Handel mit Kryptowerten im Privatvermögen. Ziel: vollständige, nachvollziehbare und reproduzierbare steuerliche Jahresabrechnung einschließlich Einzelnachweisen für das Finanzamt. Annahme: natürliche Person, keine GmbH. Die Einordnung ist mit einem zugelassenen Steuerberater zu prüfen.

# 1. Steuerrechtliche Rahmenbedingungen

Grundlagen: § 22 Nr. 2 EStG, § 23 EStG, § 90 AO sowie BMF-Schreiben vom 6. März 2025 zur ertragsteuerrechtlichen Behandlung bestimmter Kryptowerte, insbesondere die Ausführungen zu Aufzeichnungs- und Mitwirkungspflichten.

| Sachverhalt                          | Steuerliche Behandlung (Privatvermögen)   |
|--------------------------------------|-------------------------------------------|
| BTC gegen EUR kaufen                 | Anschaffung                               |
| BTC gegen EUR verkaufen              | Veräußerung                               |
| BTC gegen USDC kaufen                | Veräußerung USDC, Anschaffung BTC         |
| BTC gegen USDC verkaufen             | Veräußerung BTC, Anschaffung USDC         |
| ETH gegen SOL tauschen               | Veräußerung ETH, Anschaffung SOL          |
| Gebühren mit BNB bezahlen            | Gesondert zu betrachtende Veräußerung BNB |
| Transfer eigener Wallets             | Grundsätzlich steuerneutral               |
| Bloße Wertsteigerung                 | Keine realisierte Besteuerung             |
| Veräußerung nach mehr als einem Jahr | Grundsätzlich steuerfrei nach § 23 EStG   |

- Freigrenze von 1.000 EUR pro Person und Kalenderjahr für sämtliche privaten Veräußerungsgeschäfte zusammen. Bei Erreichen der Freigrenze ist grundsätzlich der gesamte Gewinn steuerpflichtig.

- Persönlicher Einkommensteuersatz statt pauschaler Abgeltungsteuer.

- Verluste grundsätzlich nur mit Gewinnen aus privaten Veräußerungsgeschäften verrechenbar.

- Eine Auszahlung auf ein Bankkonto ist nicht erforderlich.

- Gewerblichkeit: Häufigkeit und Automatisierung allein begründen nicht automatisch einen Gewerbebetrieb; Gesamtbild der Tätigkeit prüfen.

# 2. Architekturkonzept

Exchange API (Binance / Coinbase) → Raw Transaction Archive → Normalized Transaction Ledger → Tax Calculation Engine → Annual Tax Report / Audit Export.

Das Ledger ist die Single Source of Truth. Trading-Logik und steuerliche Verarbeitung werden entkoppelt. Die Migration von Coinbase zu Binance erfordert ein Exchange-übergreifendes Datenmodell.

# 3. Aufzeichnung jeder Transaktion

MUSS: Jede Ausführung einschließlich jedes Partial Fills vollständig speichern.

## 3.1 Entity: TradeExecution

| Attribut        | Datentyp / Beschreibung              |
|-----------------|--------------------------------------|
| id              | UUID – interne ID                    |
| exchange        | String – Handelsplattform            |
| account_id      | String – Handelskonto                |
| trade_id        | String – Original-ID der Exchange    |
| order_id        | String – zugehörige Order            |
| executed_at     | Timestamp – Ausführungszeitpunkt UTC |
| symbol          | String – z. B. BTCUSDC               |
| side            | Enum – BUY / SELL                    |
| base_asset      | String – z. B. BTC                   |
| quote_asset     | String – z. B. USDC                  |
| base_quantity   | Decimal – gehandelte Menge           |
| quote_quantity  | Decimal – Gegenwert                  |
| execution_price | Decimal – tatsächlicher Kurs         |
| fee_asset       | String – z. B. BNB                   |
| fee_quantity    | Decimal – Gebührenmenge              |
| gross_value_eur | Decimal – Bruttogegenwert EUR        |
| fee_value_eur   | Decimal – Gebühr EUR                 |
| valuation_id    | FK – Kursbewertung                   |
| raw_payload_id  | FK – Originaldatensatz               |
| recorded_at     | Timestamp – Aufzeichnungszeitpunkt   |

- Decimal-Arithmetik statt Floating Point; volle Exchange-Präzision speichern.

- UTC intern; steuerliche Kalenderjahreszuordnung nach deutscher Ortszeit und maßgeblichem Zeitpunkt.

- Idempotenter Import; unveränderte API-Originalantworten archivieren.

- Keine Aggregation, die Einzeltransaktionen nicht mehr rekonstruierbar macht.

# 4. Sämtliche Bestandsbewegungen

## 4.1 Entity: AssetMovement

| Attribut          | Datentyp / Beschreibung         |
|-------------------|---------------------------------|
| TRADE_ACQUISITION | Erwerb eines Kryptowerts        |
| TRADE_DISPOSAL    | Veräußerung eines Kryptowerts   |
| TRADING_FEE       | Handelsgebühr                   |
| FIAT_DEPOSIT      | Fiat-Einzahlung                 |
| FIAT_WITHDRAWAL   | Fiat-Auszahlung                 |
| CRYPTO_DEPOSIT    | Krypto-Eingang                  |
| CRYPTO_WITHDRAWAL | Krypto-Ausgang                  |
| INTERNAL_TRANSFER | Transfer eigener Konten         |
| NETWORK_FEE       | Blockchain-Transaktionsgebühr   |
| STAKING_REWARD    | Staking-Ertrag, falls vorhanden |
| INTEREST          | Zinsertrag, falls vorhanden     |
| REBATE            | Gebührenrückvergütung           |
| ADJUSTMENT        | Dokumentierte Korrekturbuchung  |

MUSS: Asset, Menge, Zeitpunkt, Konto, Herkunft, Ziel und Referenz zum Geschäftsvorfall speichern; bei Blockchain-Transaktionen auch Hash und Netzwerk, sofern verfügbar. Transfers zwischen eigenen Konten dürfen nicht als Verkauf und Kauf behandelt werden. Anschaffungskosten und Anschaffungszeitpunkte bleiben erhalten.

# 5. EUR-Bewertung

Jede steuerlich relevante Transaktion MUSS einen EUR-Gegenwert erhalten. Konsistent dokumentierte Tageskurse können unter den Voraussetzungen des BMF zulässig sein; empfohlen wird die zeitpunktbezogene Bewertung.

EUR-Gegenwert = USDC-Menge × USDC/EUR-Kurs. USDC nicht pauschal USD gleichsetzen; Depeg berücksichtigen. Historische Kursdaten dauerhaft speichern, damit keine späteren API-Abfragen zur Reproduktion erforderlich sind.

## 5.1 Entity: MarketValuation

| Attribut            | Datentyp / Beschreibung            |
|---------------------|------------------------------------|
| asset               | Bewerteter Kryptowert              |
| valuation_timestamp | Bewertungszeitpunkt                |
| price_eur           | EUR-Wert je Einheit                |
| price_source        | Kursquelle                         |
| conversion_path     | Umrechnungspfad                    |
| valuation_method    | Zeitpunktkurs, Tageskurs etc.      |
| source_timestamp    | Zeitstempel des verwendeten Kurses |
| raw_rate            | Ursprünglicher Kurswert            |

# 6. Anschaffungskosten und FIFO

Grundsätzlich Einzelbetrachtung; soweit diese nicht möglich ist, ist eine vereinfachende FIFO-Wertermittlung nach den Voraussetzungen des BMF möglich. Walletbezogen und getrennt nach Kryptowert anwenden; Verfahren konsistent dokumentieren.

## 6.1 Entity: TaxLot

| Attribut             | Datentyp / Beschreibung              |
|----------------------|--------------------------------------|
| lot_id               | Eindeutige ID                        |
| asset                | Kryptowert                           |
| account_id           | Wallet / Exchange-Konto              |
| acquired_at          | Ursprünglicher Anschaffungszeitpunkt |
| acquisition_id       | Referenz zur Anschaffung             |
| original_quantity    | Ursprüngliche Menge                  |
| remaining_quantity   | Restmenge                            |
| acquisition_cost_eur | Gesamte Anschaffungskosten           |
| unit_cost_eur        | Anschaffungskosten je Einheit        |
| acquisition_fee_eur  | Zugeordnete Anschaffungsnebenkosten  |
| remaining_cost_eur   | Anschaffungskosten der Restmenge     |

## 6.2 FIFO-Beispiel

Lot A: 0,01 BTC am 01.10.2026 für 800 EUR. Lot B: 0,02 BTC am 02.10.2026 für 1.700 EUR. Verkauf von 0,015 BTC für 1.350 EUR.

| Berechnung                 | EUR      |
|----------------------------|----------|
| Veräußerungserlös          | 1.350,00 |
| Lot A                      | −800,00  |
| Lot B anteilig (0,005 BTC) | −425,00  |
| Veräußerungsgebühren       | −0,50    |
| Realisierter Gewinn        | 124,50   |

Restbestand: 0,015 BTC aus Lot B mit Anschaffungskosten von 1.275 EUR. Jede Veräußerung muss mehrere Tax Lots anteilig auflösen können.

# 7. Besonderheit USDC

USDC-Bestände mit Anschaffungskosten und Anschaffungszeitpunkten führen. Auch EUR-Kursschwankungen bei stabilem USD-Peg können Gewinne und Verluste erzeugen.

| Geschäftsvorfall (ohne Gebühren)        | EUR-Bewertung / Ergebnis                                          |
|-----------------------------------------|-------------------------------------------------------------------|
| 1.000 USDC erwerben, Kurs 0,92          | Anschaffungskosten 920 EUR                                        |
| BTC für 1.000 USDC kaufen, Kurs 0,94    | BTC-Kosten 940 EUR; USDC-Gewinn 20 EUR                            |
| BTC für 1.100 USDC verkaufen, Kurs 0,93 | Erlös 1.023 EUR; BTC-Gewinn 83 EUR                                |
| Gesamtergebnis                          | 103 EUR realisiert; neuer USDC-Bestand 1.100 mit Kosten 1.023 EUR |

Zwei steuerlich relevante Gewinne ohne Auszahlung in EUR.

# 8. Besonderheit BNB-Gebühren

BNB als eigenständigen Kryptowert führen. Gebühr dem verursachenden Geschäftsvorfall als Anschaffungsnebenkosten oder Veräußerungskosten zuordnen und möglichen BNB-Veräußerungsgewinn separat ermitteln. Keine doppelte Kostenberücksichtigung.

| Sachverhalt                      | Wert      |
|----------------------------------|-----------|
| Gebührenmenge                    | 0,001 BNB |
| Ursprüngliche Anschaffungskosten | 0,50 EUR  |
| Gegenwert bei Zahlung            | 0,65 EUR  |
| Realisierter BNB-Gewinn          | 0,15 EUR  |
| Zuzuordnende Handelsgebühr       | 0,65 EUR  |

# 9. Realisierte Gewinne und Verluste

MUSS: Für jede Veräußerung und jeden betroffenen Tax Lot einen Ergebnisdatensatz erzeugen.

## 9.1 Entity: TaxDisposal

| Attribut             | Datentyp / Beschreibung           |
|----------------------|-----------------------------------|
| disposal_id          | Eindeutige ID                     |
| trade_id             | Referenz zum Geschäftsvorfall     |
| lot_id               | Referenz zur Anschaffung          |
| asset                | Veräußerter Kryptowert            |
| quantity             | Veräußerte Menge                  |
| acquired_at          | Anschaffungszeitpunkt             |
| disposed_at          | Veräußerungszeitpunkt             |
| holding_period_days  | Haltedauer in Tagen               |
| acquisition_cost_eur | Anteilige Anschaffungskosten      |
| proceeds_eur         | Veräußerungserlös                 |
| disposal_fee_eur     | Anteilige Veräußerungskosten      |
| realized_pnl_eur     | Realisierter Gewinn / Verlust     |
| tax_relevant         | Innerhalb steuerlicher Haltefrist |
| tax_regime           | Angewandte steuerliche Regelung   |
| tax_year             | Steuerjahr                        |
| calculation_version  | Version des Berechnungsverfahrens |

G = V − A − K: Veräußerungserlös abzüglich Anschaffungskosten einschließlich Nebenkosten und Veräußerungskosten. Einjährige Haltefrist kalenderbasiert prüfen, nicht pauschal 365 Tage.

# 10. Steuerliche Jahresabrechnung

MUSS: vollständiger Steuerreport für jedes Kalenderjahr, bestehend aus fünf Teilen.

## 10.1 Executive Summary (fiktive Zahlen)

| Kennzahl                          | Wert          |
|-----------------------------------|---------------|
| Steuerlich relevanter Nettogewinn | 7.421,53 EUR  |
| Trade Executions                  | 3.842         |
| Positive Ergebnisse               | 12.831,21 EUR |
| Negative Ergebnisse               | −5.409,68 EUR |
| Außerhalb Haltefrist              | 0,00 EUR      |
| Gebühren, bereits berücksichtigt  | 381,42 EUR    |

| Asset    | Ergebnis EUR |
|----------|--------------|
| BTC      | 3.200,42     |
| ETH      | 1.750,30     |
| SOL      | 2.400,56     |
| USDC     | 312,11       |
| BNB      | −41,86       |
| Sonstige | −200,00      |

Beispielwerte; Summe der Asset-Ergebnisse entspricht dem Nettogewinn.

## 10.2 Einzeltransaktionsnachweis

Chronologische Liste aller steuerlich relevanten Veräußerungen mit Anschaffung, Veräußerung, Haltedauer, Kosten und Ergebnis; CSV und optional PDF.

## 10.3 Bestandsnachweis

| Asset | Anfang | Zugänge | Abgänge | Ende  |
|-------|--------|---------|---------|-------|
| BTC   | 0,100  | 0,850   | 0,900   | 0,050 |
| ETH   | 2      | 12      | 13      | 1     |
| SOL   | 10     | 80      | 70      | 20    |
| USDC  | 5.000  | 125.000 | 122.000 | 8.000 |
| BNB   | 0,500  | 1,000   | 0,700   | 0,800 |

Je Asset und Konto; zusätzlich historische Anschaffungskosten aller verbleibenden Bestände ausweisen.

## 10.4 Gebührennachweis

Handelsgebühren, Netzwerkgebühren, Rückvergütungen und steuerliche Zuordnung gesondert aufstellen.

## 10.5 Methodendokumentation

Bewertungsmethoden, Kursquellen, Verbrauchsfolgeverfahren und steuerliche Regeln dokumentieren. Manuelle Korrekturen sowie fehlende oder ersatzweise ermittelte Daten kenntlich machen.

# 11. Vollständigkeit und Integrität

| ID     | Anforderung                                                      |
|--------|------------------------------------------------------------------|
| NFR-01 | Unveränderbare Archivierung der Originaltransaktionen            |
| NFR-02 | Append-only Ledger bzw. nachvollziehbare Korrekturhistorie       |
| NFR-03 | Vollständige Reproduzierbarkeit aller Steuerreports              |
| NFR-04 | Tägliche Abstimmung mit Exchange-Beständen                       |
| NFR-05 | Automatische Erkennung fehlender Transaktionen                   |
| NFR-06 | Verhinderung doppelter Transaktionen                             |
| NFR-07 | Erkennung negativer rechnerischer Bestände                       |
| NFR-08 | Versionierung der steuerlichen Berechnungslogik                  |
| NFR-09 | Regelmäßige verschlüsselte Backups außerhalb des Trading-Servers |
| NFR-10 | Maschinenlesbarer Export sämtlicher Daten                        |
| NFR-11 | SHA-256-Prüfsummen für Originaldaten                             |
| NFR-12 | Unabhängigkeit von langfristiger Exchange-API-Verfügbarkeit      |
| NFR-13 | Alarmierung bei fehlenden Kurs- oder Anschaffungsdaten           |
| NFR-14 | Historische Bestandsrekonstruktion zu beliebigen Stichtagen      |

Engineering-Qualitätsstandard, nicht durchweg gesetzliche Pflichten für Privatanleger.

## Aufbewahrungsdauer

Empfohlen: mindestens zehn Jahre sowie Anschaffungsnachweise noch vorhandener Kryptowerte darüber hinaus. Dies ist eine vorsorgliche Designentscheidung, keine allgemeine gesetzliche Zehnjahrespflicht für private Kryptohändler. Betriebsvermögen und bestimmte Steuerpflichtige unterliegen gesonderten Pflichten. Bei ausländischen Plattformen erhöhte Mitwirkungspflichten beachten.

# 12. Exportformat für das Finanzamt

Eigenständiges Jahresarchiv, kein amtlich vorgeschriebenes Dateiformat. Anlage SO für die ermittelten Werte; Detaildaten zur Nachweisführung.

tax-report-DE-2026/

tax-report-2026.pdf

methodology.md

manifest.json

checksums.sha256

reports/

annual-summary.csv

taxable-disposals.csv

non-taxable-disposals.csv

trading-fees.csv

asset-summary.csv

ledger/

trade-executions.csv

asset-movements.csv

market-valuations.csv

opening-tax-lots.csv

closing-tax-lots.csv

internal-transfers.csv

reconciliation/

opening-balances.csv

closing-balances.csv

reconciliation-report.csv

evidence/

binance/

coinbase/

bank-statements/

exchange-rates/

# 13. Abnahmekriterien

☐ AT-01 Kauf von Kryptowerten gegen EUR

☐ AT-02 Kauf und Verkauf gegen USDC

☐ AT-03 USDC-Gewinn allein aufgrund EUR-Kursänderung

☐ AT-04 Gebührenzahlung mit BNB

☐ AT-05 Gebührenzahlung im Base oder Quote Asset

☐ AT-06 Teilverkauf eines Tax Lots

☐ AT-07 Verkauf über mehrere Tax Lots

☐ AT-08 Transfer Coinbase zu Binance ohne Realisierung

☐ AT-09 Transfer mit Netzwerkgebühren

☐ AT-10 Verkauf außerhalb der Haltefrist

☐ AT-11 Verkauf exakt an der Grenze der Haltefrist

☐ AT-12 Jahresübergreifende Anschaffung und Veräußerung

☐ AT-13 Order mit mehreren Partial Fills

☐ AT-14 Erneuter Import bekannter Transaktionen

☐ AT-15 Fehlender historischer EUR-Kurs

☐ AT-16 Fehlende historische Anschaffungskosten

☐ AT-17 Trade unmittelbar vor oder nach Jahreswechsel

☐ AT-18 Vollständige Neuberechnung mit identischem Ergebnis

☐ AT-19 Abgleich aller Bestände mit Exchange-Daten

# 14. Mögliche Steuerrechtsänderungen

Die vorherige Chat-Fassung erwähnte einen Referentenentwurf vom 30.09.2026 mit möglicher Einordnung bestimmter Kryptogewinne unter § 20 EStG, Wegfall der Jahresfrist für neu erfasste Bestände ab 2027 und Kapitalertragsteuerabzug ab 2028. Diese konkrete Angabe wurde für dieses Dokument nicht erneut verifiziert und darf nicht als geltendes Recht oder bestätigter Gesetzgebungsstand verwendet werden. Vor Umsetzung fachlich prüfen.

Unabhängig davon: steuerliche Logik über versionierte Regelwerke abbilden, z. B. DE_PRIVATE_EStG23, DE_CAPITAL_EStG20 und DE_BUSINESS_EStG15. Auswahl gegebenenfalls abhängig von Anschaffungsdatum und Rechtslage.

# 15. Architekturentscheidung

- Eigenständiger Python-Service TaxLedger, unabhängig von Signal Engine, Order Execution und Portfolio Management.

- Event Sourcing: historische Geschäftsvorfälle bleiben erhalten.

- Double-Entry Asset Ledger: ausgeglichene, nachvollziehbare Bestandsbewegungen je Asset.

- Wallet-based Tax Lot Accounting: getrennte Bestands- und Anschaffungskostenführung.

- EUR Valuation: historische, reproduzierbare Bewertung.

- Deterministic Tax Engine: identische Eingangsdaten und Regelversionen erzeugen identische Ergebnisse.

- Versioned Tax Rules: Vorbereitung auf Rechtsänderungen.

Steuerliche Gewinnermittlung und Trading-Performance getrennt halten. Trading misst erwirtschaftete USDC; das Finanzamt benötigt steuerlich relevante Gewinne in EUR aus einzelnen Veräußerungen.

Leitprinzip: Alle Informationen dauerhaft vorhalten, um auch in zehn Jahren unter Anwendung der jeweils maßgeblichen Rechtslage die richtige Steuer berechnen und nachweisen zu können.

# Primärquellen und Prüfhinweise

BMF-Schreiben vom 6. März 2025 – Ertragsteuerrechtliche Behandlung bestimmter Kryptowerte:  
https://ao.bundesfinanzministerium.de/esth/2025/B-Anhaenge/Anhang-04/inhalt.html

§ 23 EStG: https://www.gesetze-im-internet.de/estg/\_\_23.html  
§ 90 AO: https://www.gesetze-im-internet.de/ao_1977/\_\_90.html

Dokumentation der vorangegangenen Fachkonzeption, keine verbindliche Steuerberatung. Insbesondere Privatvermögen/Gewerblichkeit, die konkrete steuerliche Einordnung der Stablecoins und die aktuelle Rechtslage vor produktiver steuerlicher Nutzung prüfen.
