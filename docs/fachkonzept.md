<!-- Export des Claude Docs "CPMS – Fachkonzept Positionsmanagement v0.1" (Original: https://claude.ai/artifact/E4iUAKdyC6TABUSJRaQUHG), Stand 2026-12-09. Ab jetzt ist diese Datei im Repo die gepflegte Fassung. -->

# CPMS – Fachkonzept Positionsmanagement v0.1

Dec 6, 2026 · @Rainer Feike

## Zweck und Systemkontext

CPMS nimmt Kaufsignale externer Systeme an, prüft sie gegen Risikoparameter und kauft bei positiver Entscheidung über CEXE an Binance gegen USDC. Danach führt CPMS die Position, überwacht ihren Ausstieg und gleicht seine Buchführung regelmäßig mit den tatsächlichen Beständen ab. In der CEXE-Spec heißt das System noch CPOS, den Namen des Vorgängers.

Der Fluss ist: Signalquelle → CPMS (Annahme, Risiko, Position) → CEXE (Ausführung) → Börse. CPMS spricht nie direkt mit der Börse. Kurse liest CPMS aus einer PostgreSQL-Datenbank, die ein eigener Kursabruf-Prozess minütlich mit Binance-Kursen füllt. Alles, was CPMS über Orders und Bestände weiß, kommt aus der CEXE-API.

**Nicht im Umfang:** die steuerliche Auswertung (Aufgabe von tax\_ledger). CSIG und CEXE werden im selben Repository neu gebaut und in eigenen Abschnitten beschrieben.

**Begriffe**

| Begriff | Bedeutung |
| --- | --- |
| Signal | Kaufempfehlung einer externen Quelle für ein Produkt, z. B. ETH-USDC |
| Order | Ein Auftrag an CEXE, eindeutig durch seine `client_order_id` |
| Fill | Eine (Teil-)Ausführung einer Order an der Börse, eindeutig durch `fill_id` |
| Position | Gehaltene Menge eines Coins mit Einstandspreis, entstanden aus Fills |
| Exposure | Marktwert der Positionen in USDC |
| Equity | Freies USDC plus Exposure |

## Widerspruch: Binance oder Coinbase

Die CEXE-Spec nennt bei `quote_size` Coinbase als Börse, gehandelt werden soll aber an Binance. Auch das Produktformat `ETH-USDC` ist Coinbase-Stil, Binance schreibt `ETHUSDC`. Das muss geklärt werden, bevor Risikoparameter und Buchungslogik festgezurrt werden, weil sich folgende Punkte je Börse unterscheiden:

- **Gebührenwährung:** Bei Binance wird die Gebühr eines Kaufs üblicherweise vom gekauften Coin abgezogen oder in BNB bezahlt. Bei Coinbase fällt sie in USDC an. Das ändert, welche Menge CPMS tatsächlich besitzt. Das Feld `fees` in CEXE nennt keine Währung.
- **Mindestgrößen und Raster:** Mindest-Orderwert, Mengen- und Preisraster sind börsenspezifisch und bestimmen, ab wann CPMS eine Order gar nicht erst absetzt.
- **`time_in_force_sec` bei LIMIT\_IOC:** IOC wird an beiden Börsen sofort ausgeführt oder verworfen. Eine Laufzeit von 30 Sekunden passt eher zu einer GTD-Order. Was CEXE damit tut, ist offen.

Die Umrechnung `quote_size` → `base_size` bei LIMIT\_IOC ist auch für Binance nötig, weil dort Limit-Orders ebenfalls eine Menge verlangen. Vermutlich ist nur der Kommentar veraltet. **Annahme bis zur Klärung:** CEXE handelt an Binance, die Spec-Erwähnung von Coinbase ist ein Rest aus einer früheren Version. Die Kurse kommen künftig ebenfalls von Binance, damit entfällt die Abweichung zwischen Kursquelle und Handelsplatz.

## Externe API und Signalannahme

CPMS bietet nach außen dieselbe REST-API wie CPOS (Spec `cpos_openapi.yml`, Version 1.0.0, im Projektordner). Die Signal-Engine CSIG und bestehende Dashboards müssen nichts ändern.

**Endpunkte, unverändert übernommen**

| Bereich | Endpunkte |
| --- | --- |
| Signale | `POST /v1/signals`, `GET /v1/signals`, `GET /v1/signals/{signal_id}` |
| Zustand | `GET /v1/state`, `/v1/positions`, `/v1/positions/{symbol}`, `/v1/position/{id}`, `/v1/orders`, `/v1/nav`, `/v1/nav/history`, `/v1/trades/retro` |
| Steuerung | `POST /v1/control/pause`, `resume`, `flatten`, `flatten/{symbol}`, `reconcile`, `positions/{symbol}/stop` |
| Betrieb | `GET /v1/health`, `/v1/ready`, `/v1/config`, `/v1/alerts`, `POST /v1/alerts/{id}/ack`, `GET /v1/metrics` |

Die Grundregeln der CPOS-Spec gelten weiter: Beträge und Mengen als Dezimal-Strings, Zeiten in ISO-8601 UTC, keine Authentifizierung, Zugriff nur im internen Docker-Netz und über NGINX mit IP-Freigabe, `/v1/signals` begrenzt auf 30 Anfragen pro Minute.

**Handelbare Coins.** Abweichend von der CPOS-Spec ist BTC in CPMS handelbar. BNB ist ausgeschlossen, weil der BNB-Bestand die Binance-Gebühren bezahlt. Ein Signal für BNB endet mit `UNKNOWN_SYMBOL`.

**Baskets: deprecated.** Basket-Felder und -Werte der API (`basket_id`, `peers`, `BASKET_CONFLICT`, `positions_by_basket`) bleiben aus Kompatibilität im Schema. CPMS wertet sie nicht aus.

**Ablauf der Signalannahme**

1. `POST /v1/signals` prüft nur das Schema, speichert das Signal als `PENDING` und antwortet sofort mit 202. Eine bekannte `signal_id` liefert 200 `DUPLICATE` mit der ursprünglichen Entscheidung, ohne zweite Verarbeitung.
2. Der Worker entscheidet Sekunden später: `ACCEPTED`, `REJECTED` mit genau einem `reason_code` oder `NOOP`, etwa bei SHORT ohne Bestand. Das Ergebnis steht in `GET /v1/signals/{signal_id}`.
3. `side: LONG` bedeutet Einstieg oder Aufstockung. `side: SHORT` bedeutet vollständige Auflösung eines Bestands (Exit-Grund `SHORT_SIGNAL`), niemals Leerverkauf.
4. `validation: VETO` führt zu `VETOED`, `DOWNGRADE` verkleinert die Größe um `DOWNGRADE_SIZE_FACTOR`. `ttl_sec` verkürzt das zulässige Signalalter.
5. Signale werden je Symbol nacheinander verarbeitet. So sieht jede Risikoprüfung die Wirkung des vorherigen Kaufs.

Ablehnungen nutzen die abschließende ReasonCode-Liste der CPOS-Spec. Die Prüfungen im nächsten Abschnitt bilden darauf ab, etwa Signalalter auf `STALE_SIGNAL`, nicht freigegebenes Produkt auf `UNKNOWN_SYMBOL`, laufende Order auf `POSITION_BUSY`, Exposure auf `WEIGHT_CAP`, freies USDC auf `INSUFFICIENT_USDC` und Mindestgröße auf `BELOW_MIN_ORDER`.

**Bullenfallen in der API.** Die API bleibt unverändert. Nach außen meldet CPMS einen vorhandenen Ablehnungsgrund: `SPREAD_TOO_WIDE` bei `THIN_BOOK`, sonst `LOW_CONVICTION`. `BULL_TRAP` und der Untergrund werden nur intern gespeichert und erscheinen in Log und Metriken.

**Offen zur API**

-
- Metriken heißen `cpos_*` und `/v1/trades/retro` meldet `cpos.trade-retro.v1`. Annahme: Beides bleibt so, damit Dashboards und Auswertungen weiter funktionieren.
- Der Exit-Grund `TIME_STOP` hing in CPOS an `half_life_bars` aus den Signal-Metriken. Ob CPMS einen Zeit-Stop nutzt, legt das Risikokonzept fest.
- Die Risikozustände der API (`ACTIVE`, `DEGRADED`, `HALT_ENTRIES`, `HALT_ALL`, `PAUSED`) werden übernommen. Das Risikokonzept muss seine Regeln darauf abbilden.

## Risikoprüfung

Ein Signal wird nur gekauft, wenn alle Prüfungen bestehen. Die erste fehlschlagende Prüfung bestimmt den Ablehnungsgrund. Alle Werte in der Tabelle sind Platzhalter und müssen festgelegt werden.

| Nr. | Prüfung | Parameter | Platzhalter |
| --- | --- | --- | --- |
| 1 | System handelsbereit: Kill-Switch aus, CEXE `/ready` = 200, letzter Abgleich ohne Abweichung | `kill_switch` | aus |
| 2 | Signal nicht zu alt | `max_signal_age` | 60 s |
| 3 | Produkt freigegeben | `allowed_products` | BTC, ETH, SOL gegen USDC; BNB nie |
| 4 | Keine offene oder ungeklärte Order für dieses Produkt | – | – |
| 5 | Abkühlzeit seit dem letzten Kauf dieses Produkts abgelaufen | `cooldown_per_product` | 30 min |
| 6 | Anzahl offener Positionen unter Grenze | `max_open_positions` | 5 |
| 7 | Exposure je Asset nach Kauf unter Grenze | `max_exposure_per_asset_pct` | 30 % der Equity (festgelegt) |
| 8 | Gesamt-Exposure nach Kauf unter Grenze | `max_total_exposure_pct` | 80 % der Equity |
| 9 | Realisierter und unrealisierter Tagesverlust unter Grenze | `max_daily_loss_pct` | 3 % der Equity |
| 10 | Freies USDC reicht, nach Abzug der Reserve und der in Ausführung gebundenen Beträge | `usdc_reserve` | 50 USDC |
| 11 | Ordergröße liegt zwischen Börsenminimum und Maximum | `min_order_usdc`, `max_order_usdc` | 10 / 500 USDC |
| 12 | Aktueller Preis weicht höchstens x % vom `reference_price` ab (nur wenn mitgeliefert) | `max_price_deviation_pct` | 0,5 % |

**Schutz vor Bullenfallen.** Nach der Kursprüfung und vor der Größenberechnung prüft CPMS jeden Kauf und Nachkauf auf vier Merkmale einer Bullenfalle. Schlägt eines an, wird das Signal intern mit `BULL_TRAP` und einem Untergrund abgelehnt. SHORT-Signale durchlaufen diese Prüfung nicht. Regeln und Startwerte stehen im [Risikokonzept](https://claude.ai/artifact/RFBS6UUXAQMyYrWwn3yfq6).

| Untergrund | Merkmal |
| --- | --- |
| `OVEREXTENDED` | Kurs liegt zu weit über seinem 24-Stunden-Durchschnitt |
| `FAILED_BREAKOUT` | Ausbruch über das letzte Hoch ist gescheitert |
| `ISOLATED_SPIKE` | Coin steigt stark, BTC im selben Zeitraum nicht |
| `THIN_BOOK` | Spread liegt weit über seinem üblichen Wert |

**Ordergröße.** Annahme: Die Größe ist das Minimum aus Standardgröße (`default_order_usdc`, z. B. 2 % der Equity), dem Restspielraum aus Prüfung 7 und 8 sowie dem freien USDC. Liegt das Ergebnis unter `min_order_usdc`, wird abgelehnt statt verkleinert gekauft.

**Ordertyp.** Annahme: `LIMIT_IOC` mit `limit_price = aktueller Preis × (1 + max_slippage)`, damit ein dünnes Orderbuch nicht zu einem schlechten Marktpreis führt. `MARKET` ist die Alternative, wenn Füllsicherheit wichtiger ist als Preis.

## Kursversorgung

Kurse kommen von Binance und liegen in einer PostgreSQL-Datenbank. Ein eigener Kursabruf-Prozess schreibt sie jede Minute, CPMS liest sie nur. Der Kursabruf wird über Unix-cron gestartet und unabhängig von CPMS gebaut und deployed. So entstehen keine Kurslücken, wenn CPMS neu gebaut oder neu gestartet wird.

**Ablauf eines Kursabrufs**

1. cron startet den Prozess jede Minute (`* * * * *`). Ein Lauf holt die Kurse, speichert sie und beendet sich. Es gibt keinen Dauerprozess.
2. Ein einziger Aufruf von Binance `GET /api/v3/ticker/bookTicker` für alle freigegebenen Symbole (z. B. BTCUSDC, ETHUSDC, SOLUSDC) und immer zusätzlich BNBUSDC für die Gebühren und EURUSDC für die Umrechnung in Euro liefert bid und ask. Das sind öffentliche Marktdaten, ein API-Key ist nicht nötig.
3. Plausibilität: bid > 0 und ask ≥ bid. Unplausible Werte werden nicht gespeichert, sondern protokolliert.
4. Speichern in einer Transaktion: je Symbol eine Zeile mit der Minute (UTC, abgerundet), bid, ask, Abrufzeit und Quelle `ticker`.
5. Bei einem Fehler bis zu 3 Versuche mit kurzer Pause, höchstens 40 s insgesamt. Danach bleibt die Minute leer. Es werden keine Werte erfunden.

**Schutz gegen Doppelläufe.** Dauert ein Lauf länger als eine Minute, darf der nächste nicht parallel schreiben. Der Prozess nimmt eine Sperre (`flock` im cron-Eintrag oder ein PostgreSQL-Advisory-Lock) und beendet sich sofort, wenn sie belegt ist. Zusätzlich verhindert ein eindeutiger Schlüssel auf Symbol und Minute doppelte Zeilen.

**Lücken füllen und Historie laden.** Ein zweiter cron-Job läuft stündlich, sucht fehlende Minuten der letzten 24 Stunden und füllt sie aus Binance-Minutenkerzen (`GET /api/v3/klines`, Intervall `1m`). Kerzen enthalten Handelspreise, kein bid und ask. Nachgefüllte Zeilen bekommen deshalb die Quelle `kline` mit dem Schlusskurs als bid und ask. Sie dienen Trend und Volatilität, für Stops und Limitpreise zählen nur `ticker`-Zeilen. Derselbe Job lädt beim ersten Start 180 Tage Minutenkurse (Untergrenze 90 Tage), die das [Risikokonzept](https://claude.ai/artifact/RFBS6UUXAQMyYrWwn3yfq6) braucht, und ebenso für jeden neu freigegebenen Coin.

**Rekalibrierung.** Ein dritter cron-Job läuft alle 48 Stunden. Er rechnet per Backtest auf den gespeicherten Minutenkursen die Parameter für Trend, Volatilität und Stops neu. Ablauf, Kennzahlen und Freigaberegeln stehen im [Risikokonzept](https://claude.ai/artifact/RFBS6UUXAQMyYrWwn3yfq6). Wie der Kursabruf läuft er getrennt von CPMS, sodass ein CPMS-Deployment ihn nicht unterbricht.

**Datenmodell `price_quote`**

| Spalte | Typ | Bedeutung |
| --- | --- | --- |
| `symbol` | text | Binance-Symbol, z. B. `BTCUSDC` |
| `minute` | timestamptz | Minute in UTC; Schlüssel zusammen mit `symbol` |
| `bid` | numeric | bester Geldkurs in USDC |
| `ask` | numeric | bester Briefkurs in USDC |
| `source` | text | `ticker` (live) oder `kline` (nachgefüllt) |
| `fetched_at` | timestamptz | tatsächlicher Abrufzeitpunkt |

Kurse werden als Dezimalzahl gespeichert, nie als Gleitkommazahl. Binance liefert sie als Text, sie werden ohne Umweg über float übernommen. Eine Sicht liefert Stundenwerte für Trend und Volatilität. Minutenkurse werden dauerhaft gespeichert und nie gelöscht, weil die Rekalibrierung per Backtest sie braucht. Bei drei Coins sind das etwa 1,6 Mio. Zeilen pro Jahr. CPMS bildet Binance-Symbole über eine feste Tabelle auf CEXE-Produkte ab (`BTCUSDC` ↔ `BTC-USDC`).

**Trennung von CPMS.** Eigene Datenbank quotes mit eigenem Schreib-Benutzer für den Kursabruf (siehe Deployment). CPMS liest mit einem reinen Lese-Benutzer. Ein Schema-Update von CPMS berührt die Kurstabellen dadurch nicht. Die Uhr des Abrufhosts muss per NTP synchron laufen, weil `bookTicker` keinen Zeitstempel liefert und die Minute aus der lokalen Zeit gebildet wird.

**Nutzung in CPMS**

- Aktueller Kurs = jüngste `ticker`-Zeile je Symbol.
- **Fail closed:** Ist sie älter als `max_price_age` (Platzhalter 2 min), fehlt sie oder ist sie unplausibel, wird nicht gekauft (Grund `PRICE_STALE`), Stops werden nicht bewegt und CPMS schlägt Alarm.
- Kauf-Limitpreis vom ask, Bewertung und Stopprüfung vom bid.
- CPMS merkt sich die zuletzt verarbeitete Minute. Nach einem Neustart werden verpasste Minuten nachgeholt, um den Höchstkurs jeder Position fortzuschreiben. Ausgelöst wird ein Stop aber nur am aktuellen Kurs.

**Überwachung.** Alarm, wenn die jüngste `ticker`-Zeile älter als 3 Minuten ist oder der Lückenfüller an einem Tag mehr als eine festzulegende Zahl von Minuten füllen musste. Beide cron-Jobs schreiben in ein Log.

Quelle: [Binance Spot API, Market Data endpoints](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints)

## Kurs-API für Web-Apps

Web-Apps (SPAs) holen Kurshistorien über einen eigenen, nur lesenden Container `quotes-api` direkt aus der Datenbank `quotes`. Er hängt nicht an CPMS und läuft bei einem CPMS-Deploy weiter. Die Schnittstelle ist dieselbe wie die der bisherigen Crypto Prices API (`quotes_openapi.yml` im Projektordner), nur mit Binance-Daten. Bestehende Web-Apps können dadurch einfach die Adresse wechseln.

**Endpunkte, unverändert übernommen:** `GET /prices` (Zeitraum und Währungen), `GET /currencies`, `GET /stats`, `GET /health`.

**Abbildung der Binance-Daten auf das alte Format**

| Feld | Inhalt in quotes-api |
| --- | --- |
| `fetch_id`, `timestamp` | die Minute der Kurszeile, als Millisekunden bzw. ISO-Zeit |
| Schlüssel in `quotes` | Base-Währung: `BTC`, `ETH`, `SOL`, `BNB` und `EUR` |
| `bid`, `ask` | aus der Kurstabelle, in USDC |
| `price` | Mittelkurs aus bid und ask |
| `volume_24h` | immer 0, das Feld ist laut alter Spec ohnehin nicht zu nutzen |

`EUR` hat dieselbe Form wie die Coins: USDC je Euro, aus EURUSDC.

**Erweiterungen, alle optional und abwärtskompatibel**

- Parameter `interval` mit `1m` (Standard), `1h` oder `1d`. Ab `1h` liefert die API die Werte zum Ende jedes Intervalls.
- Feld `source` je Kurs: `ticker` für Live-Kurse, `kline` für nachgefüllte Minuten.
- Grenze je Abruf: bei `1m` höchstens 7 Tage (Platzhalter), sonst Antwort 400 mit Hinweis auf `interval`.

Die alte Spec liefert Kurse als JSON-Zahl. Das bleibt aus Kompatibilität so. Für Anzeigen reicht die Genauigkeit, gerechnet wird in CPMS und tax\_ledger nur mit den Dezimalwerten der Datenbank.

**Zugriff.** Der Container läuft hinter dem Proxy. CORS ist nur für die Domain der Web-App freigegeben und nur für `GET`. Kurse sind nicht vertraulich, eine Anmeldung ist deshalb nicht vorgesehen. Der Proxy begrenzt die Anfragen je IP. In der Datenbank nutzt `quotes-api` eine eigene Rolle mit reinem Lesezugriff auf `quotes`.

## Positionsführung

Positionen werden ausschließlich aus Fills gebucht, nie aus dem Orderstatus. Ein Fill wird über seine `fill_id` genau einmal gebucht, auch wenn CEXE ihn bei jeder Statusabfrage erneut liefert.

**Datenmodell**

| Objekt | Wichtige Felder |
| --- | --- |
| Signal | source, signal\_id, product\_id, Zustand, Ablehnungsgrund, Zeitstempel |
| Order | client\_order\_id, Position, side, type, angefragte Größe, Limitpreis, CEXE-Status, filled\_base, filled\_quote, fees, exchange\_order\_id, Versuche, letzter Fehler |
| Fill | fill\_id, Order, base, price, fee, ts |
| Position | product\_id, Zustand, Menge netto, Einstandswert inkl. Gebühren, Ø-Einstandspreis, realisierter Gewinn, Stopkurs, Höchstkurs seit Eröffnung, geöffnet und geschlossen am |

**Positionsmodell:** Je Symbol gibt es höchstens eine offene Position, wie es die API mit `/v1/positions/{symbol}` vorgibt. Ein weiteres LONG-Signal stockt die Position bis zum Zielgewicht auf (Order-Absicht `TOPUP`, Ereignis `TOPPED_UP`). Einstand und Stop werden danach neu berechnet, der Stop sinkt dabei nie. Nachgekauft wird nur, wenn der Stop danach auf den neuen Break-even passt (Rainer, 2026-12-26).

**Zustände einer Position** (aus der API): `ENTRY_PENDING` (Kauforder läuft) → `OPEN` (mindestens ein Fill) → `EXIT_PENDING` (Verkaufsorder läuft) → `CLOSED`. Kauft eine Einstiegsorder gar nichts, endet die Position als `CANCELLED`. `ERROR` markiert eine Position, die ein Mensch prüfen muss. Jede Änderung wird als Ereignis gespeichert und über die API ausgeliefert, etwa `OPENED`, `STOP_RAISED`, `EXIT_TRIGGERED`, `CLOSED` oder `RECONCILED`. Orders tragen eine Absicht: `ENTRY`, `TOPUP`, `EXIT_SIGNAL`, `EXIT_STOP` oder `EXIT_MANUAL`.

**Mengen und Gebühren.** Binance zieht die Gebühren aus dem BNB-Bestand ab, nicht vom gekauften Coin. Die Menge einer Position ist deshalb die Summe der Fill-Mengen. Die Gebühr wird mit dem BNB-Kurs zum Fill-Zeitpunkt in USDC umgerechnet und in den Einstandswert und den realisierten Gewinn eingerechnet. Noch zu prüfen ist, ob CEXE `fees` in BNB meldet und `filled_base` brutto liefert.

Reicht der BNB-Bestand nicht, zieht Binance die Gebühr wieder vom gehandelten Coin ab. Dann stimmen die Positionsmengen nicht mehr. CPMS überwacht den BNB-Bestand deshalb und gibt einen Hinweis (Alert mit Schwere WARN), wenn er unter `min_bnb_balance` fällt (Platzhalter: Gebühren für 7 Tage).

## Nachgezogener Stop und Verkauf

Jede offene Position hat einen Stopkurs, den CPMS mit steigendem Kurs nachzieht und nie senkt. Fällt der Kurs auf oder unter den Stop, verkauft CPMS die Position per `MARKET SELL` über CEXE. CEXE kennt keine an der Börse liegenden Stop-Orders, deshalb überwacht CPMS den Stop selbst.

**Regeln** (Prozentwerte sind Platzhalter; das Risikokonzept ersetzt sie durch volatilitätsabhängige Formeln)

1. **Anfangsstop** beim ersten Fill: Einstand × (1 − `initial_stop_pct`), z. B. 3 %.
2. **Höchstkurs merken:** Bei jedem neuen Kurs wird der höchste `bid` seit Eröffnung fortgeschrieben.
3. **Nachziehen:** neuer Stop = max(alter Stop, Höchstkurs × (1 − Abstand)). Der Stop steigt nur, er fällt nie.
4. **Gewinn schnell sichern:** Sobald der `bid` Einstand × (1 + `breakeven_trigger_pct`), z. B. 1,5 %, erreicht, wird der Stop mindestens auf Einstand plus Kauf- und Verkaufsgebühr gesetzt. Ab dann kann die Position keinen Verlust mehr machen, abgesehen von Kurslücken.
5. **Abstand wird mit dem Gewinn enger:** unter 2 % Gewinn 3 % Abstand, 2 bis 5 % Gewinn 2 % Abstand, über 5 % Gewinn 1 % Abstand. Die Stufen sind konfigurierbar.
6. **Auslösung:** `bid` ≤ Stop → Position auf `CLOSING`, `MARKET SELL` über CEXE. Während `CLOSING` wird der Stop nicht erneut ausgelöst.

**Verkauf.** `base_size` = Menge netto, abgerundet auf das Mengenraster und höchstens der freie Bestand. Der Verkauf durchläuft denselben Order-Lebenszyklus wie ein Kauf, mit eigener `client_order_id`, Wiederholung bei 5xx und Klärung per `GET`. Bleibt nach einer Teilfüllung ein Rest über der Mindestgröße, wird er sofort mit neuer ID nachverkauft. Ein Rest darunter bleibt als Staub stehen. Lehnt CEXE einen Stop-Verkauf fachlich ab (4xx), löst CPMS sofort Alarm aus, weil die Position dann ungeschützt ist.

**Grenzen.** Der Stop wird nur geprüft, wenn ein neuer Kurs vorliegt. Zwischen zwei Minutenkursen kann der Kurs unter den Stop fallen, der Verkauf erfolgt dann entsprechend tiefer. Ist die Kursquelle länger als `max_price_age` ausgefallen, wird der Stop weder bewegt noch ausgelöst, CPMS schlägt Alarm. Stopkurs, Höchstkurs und die Historie jeder Änderung werden gespeichert, damit ein Neustart nichts verliert.

Neben dem Stop beenden ein SHORT-Signal, ein manuelles Auflösen über `/v1/control/flatten` oder ein Risikohalt die Position. Ein Stop lässt sich über `/v1/control/positions/{symbol}/stop` manuell anheben, eine Senkung lehnt die API mit 409 ab. Die Stop-Arten der API sind `INITIAL`, `BREAKEVEN`, `TRAILING` und `MANUAL`.

## Order-Lebenszyklus mit CEXE

CPMS vergibt die `client_order_id` selbst, speichert sie vor dem ersten Senden und verwendet sie für jede Wiederholung derselben Absicht. Damit kann auch ein Absturz mitten im Senden keine zweite Börsenorder erzeugen.

&#91;embedded content: Order-Lebenszyklus · 7 Zustände\]

Jeder unklare Ausgang führt über `GET` zurück in den regulären Ablauf. Nur ein `GET 404` erlaubt erneutes Senden, und auch dann mit derselben ID.

**Idempotenz**

- Die ID wird deterministisch aus dem Signal abgeleitet (UUIDv5 aus `source` + `signal_id` + Versuchsnummer). Nach einem Neustart erzeugt CPMS für dasselbe Signal dieselbe ID.
- Ablauf: Order lokal als `NEW` speichern → `POST /orders` → Antwort speichern. Ein Neustart findet alle Orders in `NEW` oder `UNKNOWN` und klärt sie per `GET`, bevor neue Signale verarbeitet werden.
- Eine neue ID gibt es nur, wenn die alte Order endgültig ohne Fill beendet ist und CPMS bewusst einen neuen Kauf beschließt.

**Reaktion auf Antworten von `POST /orders`**

| Antwort | Bedeutung | Reaktion von CPMS |
| --- | --- | --- |
| 200, Status `FILLED` | ausgeführt | Fills buchen, Order abschließen |
| 200, Status `PENDING`, `SUBMITTED`, `PARTIALLY_FILLED` | läuft noch | vorhandene Fills buchen, per `GET` weiter abfragen |
| 200, Status `EXPIRED`, `CANCELLED` | beendet | Fills trotzdem buchen: auch diese Zustände können Teilfüllungen enthalten |
| 200, Status `REJECTED` | abgelehnt | Order und Signal mit `reject_reason` ablehnen |
| 400 | fachliche Ablehnung | kein erneuter Versuch, Grund speichern; Sonderfälle unten |
| 503 und andere 5xx | technische Störung | Wiederholung mit derselben ID und Backoff |
| Timeout, Verbindungsabbruch | Ausgang unbekannt | Order auf `UNKNOWN`, Klärung per `GET` |
| andere 4xx (nicht in der Spec) | unerwartet | wie 400 behandeln und Alarm auslösen |

**Sonderfälle bei 400**

- `INSUFFICIENT_FUNDS`: Die eigene Rechnung des freien USDC war falsch. Sofort Bestandsabgleich anstoßen.
- `DUPLICATE_CLIENT_ORDER_ID`: Widerspricht der Zusage, dass ein wiederholtes POST den Zustand liefert. Vermutlich bedeutet es „gleiche ID, anderer Inhalt“. CPMS bucht die Order dann nicht als abgelehnt, sondern klärt sie per `GET` und löst Alarm aus.
- `MIN_SIZE`, `MAX_SIZE`, `UNKNOWN_PRODUCT`, `TRADING_DISABLED`: Hinweis auf falsche Konfiguration. Produkt bis zur Prüfung sperren.

**Wiederholung bei 5xx.** Exponentieller Backoff mit Zufallsanteil, Platzhalter 1, 2, 4, 8, 16 s, höchstens 5 Versuche. Danach wird nicht einfach aufgegeben: Ein `GET` klärt, ob CEXE die Order doch kennt. Erst bei 404 gilt sie als nie entstanden. Ist das Signal inzwischen abgelaufen, wird nicht mehr neu gesendet, eine bereits bekannte Order wird aber weiter verfolgt.

**Klärung nach Timeout.** `GET /orders/{client_order_id}` ist laut Spec der einzige zulässige Weg.

- 200: Zustand übernehmen und weiter wie in der Tabelle. `SUBMITTED` heißt auch „noch nicht an der Börse auffindbar“, also weiter abfragen.
- 404: CEXE kennt die Order nicht, sie hat CEXE also nie erreicht. Erneutes POST mit derselben ID ist sicher.
- GET scheitert selbst: mit Backoff wiederholen. Solange die Order `UNKNOWN` ist, bleibt das Produkt für neue Käufe gesperrt. Nach `max_unknown_duration` (Platzhalter 5 min) Alarm.

**Abfragen laufender Orders.** `GET` im Abstand von Platzhalter 2 s. Bei `LIMIT_IOC` bis `time_in_force_sec` plus Puffer, bei `MARKET` bis Platzhalter 60 s. Ist die Order danach noch offen: `DELETE /orders/{id}`, dann per `GET` den Endzustand holen und dessen Fills buchen.

**Teilfüllungen.** Gebucht wird, was gefüllt ist, unabhängig vom Endstatus. CPMS prüft, dass Σ Fill-Mengen = `filled_base` ist, sonst Alarm. Annahme: Bei einer teilgefüllten Kauforder wird der Rest nicht nachgekauft, die Position startet mit der gefüllten Menge. Bei einer teilgefüllten Verkaufsorder wird der Rest mit einer neuen Order und neuer ID verkauft.

**Hinweis:** `GET /orders` (Liste) ist laut Spec nur zur Diagnose und wird von CPMS nicht genutzt. CPMS sieht deshalb nur Orders, deren ID es selbst kennt. Fremde Orders auf dem Konto erkennt CPMS nur indirekt über den Bestandsabgleich.

## Bestandsabgleich

CPMS gleicht periodisch (Platzhalter alle 5 min) seine Positionsbuchhaltung gegen den Börsenbestand aus `GET /balances` ab. Zusätzlich läuft der Abgleich beim Start, nach `INSUFFICIENT_FUNDS` und nach jeder geklärten `UNKNOWN`-Order.

**Ablauf**

1. Alle lokal nicht abgeschlossenen Orders per `GET /orders/{id}` aktualisieren und neue Fills buchen.
2. `GET /balances` holen. Gesamtbestand je Asset = `balances`, frei = `balances − holds` (Rechenregel aus der Spec).
3. Je Asset vergleichen: erwarteter Bestand = Summe der offenen Positionen netto + bekannter Grundbestand. Assets mit gerade laufender Order werden in diesem Durchlauf übersprungen, weil Bestand und Buchung kurz auseinanderlaufen können.
4. Freies USDC als Grundlage für die Risikoprüfung übernehmen. Für USDC gilt der Börsenbestand als Wahrheit, ein Abgleich gegen eine eigene Kassenbuchung ist nicht vorgesehen.

**Bewertung einer Abweichung**

| Abweichung | Reaktion |
| --- | --- |
| innerhalb Toleranz (Platzhalter: ein Mengenraster bzw. Staubgrenze) | protokollieren |
| Börse hat mehr als gebucht | Produkt für Käufe sperren, Alarm. Ursache meist fremde Käufe oder fehlende Fills |
| Börse hat weniger als gebucht | Produkt sperren, Alarm. Verkäufe nur bis zum tatsächlich freien Bestand |
| `/balances` nicht erreichbar oder `as_of` älter als der letzte gebuchte Fill | Abgleich als gescheitert werten, keine neuen Käufe bis zum nächsten erfolgreichen Lauf |

**Annahme:** CPMS korrigiert Abweichungen nie automatisch. Eine Sperre wird von einem Menschen nach Prüfung aufgehoben, gegebenenfalls mit einer manuellen Korrekturbuchung. Das setzt voraus, dass das Konto CPMS allein gehört oder der Fremdbestand als Grundbestand hinterlegt ist.

**BNB.** Der BNB-Bestand ist kein Handelsbestand und wird nicht gegen Positionen abgeglichen. Der Abgleich prüft nur, ob er über `min_bnb_balance` liegt. Darunter gibt CPMS einen Hinweis. BNB kauft der Betreiber selbst nach, CPMS kauft nie BNB. Neue Käufe bleiben erlaubt.

## Anbindung an den Steuer-Service tax\_ledger

Die steuerliche Auswertung liegt nicht in CPMS, sondern im eigenen Service tax\_ledger (Anforderungen: `tax_ledger_req.docx` im Projektordner). CPMS meldet jeden gebuchten Fill an die API von tax\_ledger. Euro-Bewertung, FIFO-Lots, USDC- und BNB-Gewinne, Jahresbericht und Export fürs Finanzamt erledigt tax\_ledger. CPMS selbst rechnet weiter nur in USDC, also Trading-Performance, nicht Steuer.

**Was CPMS je Fill meldet** (Feldnamen aus der Entität TradeExecution der Anforderungen)

| Feld | Quelle in CPMS |
| --- | --- |
| `exchange`, `account_id` | Konfiguration, z. B. `binance` |
| `trade_id` | `fills[].exchange_trade_id` aus CEXE (neu, siehe unten) |
| `order_id` | `exchange_order_id`, zusätzlich `client_order_id` |
| `executed_at` | `fills[].ts`, ab CEXE 1.1 immer der Börsenzeitpunkt |
| `symbol`, `base_asset`, `quote_asset`, `side` | z. B. `BTCUSDC`, `BTC`, `USDC`, `BUY` |
| `base_quantity`, `execution_price`, `quote_quantity` | `fills[].base`, `price` und `quote` (neu), volle Dezimalgenauigkeit |
| `fee_asset`, `fee_quantity` | `fills[].fee_asset` (neu) und `fee` |
| Rohdaten | unveränderte Börsenantworten aus `GET /orders/{id}/raw` (neu) mit SHA-256 |

Euro-Werte schickt CPMS nicht mit. tax\_ledger bewertet selbst und speichert den verwendeten Kurs. Die Kurse dafür liegen in der Kursdatenbank: Der Kursabruf holt weiter jede Minute EURUSDC und BNBUSDC.

**Zustellung.** Die Meldung darf den Handel nie aufhalten. CPMS schreibt jeden Fill beim Buchen in einen Postausgang in seiner Datenbank, in derselben Transaktion. Ein eigener Schritt sendet den Postausgang an tax\_ledger und wiederholt bei Fehlern mit Backoff. Doppelte Meldungen sind unschädlich, weil tax\_ledger über `exchange` und `trade_id` dedupliziert. Bleibt eine Meldung länger als 1 Stunde (Platzhalter) ungesendet, gibt CPMS einen Alert.

**Grenzen und offene Punkte**

- **Buchungen außerhalb von CPMS.** Einzahlungen, Auszahlungen und BNB-Nachkäufe sieht CPMS nicht. Dafür bekommt tax\_ledger eine eigene API für manuelle Buchungen, bedient über eine Oberfläche. Das liegt außerhalb von CPMS.
- Die API von tax\_ledger ist noch nicht beschrieben. Annahme: ein idempotentes `POST` je Fill.

**Änderung an CEXE (Version 1.1.0, abwärtskompatibel)**

CEXE liefert bisher keine Gebührenwährung, keinen verlässlichen Fill-Zeitpunkt und keine Originalantworten der Börse. Die Erweiterung fügt nur Felder und einen Endpunkt hinzu. Nichts wird umbenannt, entfernt oder in seiner Bedeutung geändert, und kein Request bekommt ein neues Pflichtfeld. Bestehende Clients wie das alte CPOS laufen unverändert weiter, solange sie unbekannte JSON-Felder ignorieren.

| Änderung | Inhalt | Warum kompatibel |
| --- | --- | --- |
| `fills[].fee_asset` | Währung der Gebühr dieses Fills, z. B. `BNB` | neues optionales Feld |
| `fills[].exchange_trade_id` | Trade-ID der Börse; `fill_id` bleibt wie bisher | neues optionales Feld |
| `fills[].quote` | Gegenwert des Fills in Quote-Währung, wie die Börse ihn meldet | neues optionales Feld |
| `fills[].ts` | wird immer mit dem Ausführungszeitpunkt der Börse gefüllt | Schema bleibt `nullable`, nur die Zusage wird stärker |
| `fills[].ts_source` | `EXCHANGE` oder, falls die Börse keinen liefert, `CEXE_RECEIVED` | neues optionales Feld |
| `fees_by_asset` | Summe der Gebühren je Währung, z. B. `{"BNB": "0.00012"}` | neues optionales Feld; `fees` bleibt unverändert |
| `GET /orders/{client_order_id}/raw` | alle unveränderten Börsenantworten zur Order, je mit Empfangszeit und SHA-256-Prüfsumme | neuer Endpunkt, alte Clients rufen ihn nicht auf |

CEXE bewahrt die Originalantworten mindestens 90 Tage auf (Platzhalter), CPMS reicht sie vorher an tax\_ledger weiter. Vor der Umstellung ist zu prüfen, ob das alte CPOS unbekannte Felder tatsächlich ignoriert.

## CEXE: Neubau mit MOCK-Modus

CEXE wird im selben Repository komplett neu gebaut. Die Schnittstelle bleibt CEXE 1.1.0 wie oben beschrieben. CPMS merkt also nicht, ob es mit dem alten oder dem neuen CEXE spricht. Neu ist ein Betriebsmodus, der beim Start fest gesetzt wird (`CEXE_MODE`):

- `LIVE`: Handel an Binance.
- `MOCK`: Handel gegen ein simuliertes Konto, ohne Verbindung zu Binance.

Der Modus steht in `GET /config` und `GET /ready`. Ein Wechsel ist nur mit Neustart möglich, damit LIVE und MOCK nie gemischt werden.

**Regeln des MOCK-Modus**

| Thema | Verhalten |
| --- | --- |
| Ausführungspreis | jüngster `ticker`-Kurs aus der Kursdatenbank zuzüglich Slippage: Kauf zum ask × (1 + s), Verkauf zum bid × (1 − s). s ist je Order zufällig zwischen 1 und 5 bps. |
| Kurs zu alt oder fehlt | Antwort 503, wie eine nicht erreichbare Börse |
| `MARKET` | sofort `FILLED` mit einem Fill. Kaufmenge = `quote_size` / Preis, abgerundet auf das Mengenraster. |
| `LIMIT_IOC` | `FILLED`, wenn der Ausführungspreis das Limit einhält, sonst `EXPIRED` ohne Fill |
| Gebühren | 0,075 % des Gegenwerts in BNB, umgerechnet mit BNBUSDC; `fee_asset` = `BNB` (Platzhalter) |
| Konto | eigene Bestandstabellen in der Datenbank `cexe`, Startbestand konfigurierbar (Platzhalter: 5.000 USDC, 1 BNB). `/balances` liest daraus, `holds` sind immer 0. |
| Prüfungen | wie an Binance: Mindestgröße, Mengenraster, ausreichender Bestand, jeweils mit den bekannten 4xx-Gründen |
| IDs und Rohdaten | `exchange_trade_id` mit Präfix `MOCK-`, `/orders/{id}/raw` liefert die simulierte Antwort mit Kennzeichnung |

Vorschlag für Tests: Der MOCK-Modus kann auf Wunsch Fehler einstreuen, also Timeouts, 503 und verspätete Fills mit einstellbarer Wahrscheinlichkeit. So lässt sich die Retry- und Klärungslogik von CPMS prüfen.

**MOCK und Steuer (feste Regel, Rainer 2026-12-09).** Fills aus dem MOCK-Modus gehen nie an tax\_ledger. Das ist keine Einstellung und nicht abschaltbar: Der Postausgang von CPMS nimmt einen Fill nur auf, wenn CEXE im Modus `LIVE` läuft, und tax\_ledger lehnt zusätzlich jeden Fill mit `exchange_trade_id`-Präfix `MOCK-` ab. tax\_ledger wird mit eigenen Testdaten getestet, nicht mit MOCK-Fills.

## CSIG: Rahmen für Signalsysteme

CSIG wird ebenfalls neu gebaut. Es ist ein Rahmen, der mehrere Signalsysteme periodisch aufruft und deren Signale an CPMS schickt. Die Systeme bewerten den Markt anhand der Kursdatenbank, auf die CSIG nur lesend zugreift.

**Ablauf je Lauf** (Standard: jede Minute, je System einstellbar)

1. CSIG ruft jedes aktive System mit dem Zeitpunkt des Laufs und seiner Instrumentenliste auf.
2. Das System liest die Kurse, die es braucht, und gibt null oder mehr Signale zurück.
3. CSIG schickt jedes Signal über `POST /v1/signals` an CPMS, im Format der CPOS-API.
4. Antworten und Fehler werden protokolliert. Ein fehlerhaftes oder zu langsames System bricht nur seinen eigenen Lauf ab, nicht die anderen.

**Konfiguration je System**

| Parameter | Bedeutung | Beispiel |
| --- | --- | --- |
| `basket_id` | Gruppe von Signalsystemen, wird als `basket_id` mitgesendet; fehlt sie, gilt `name` | `RANDOM` |
| `name` | Ausprägung innerhalb der Gruppe, eindeutig; wird als `strategy` mitgesendet und bildet die `signal_id` | `random60` |
| `kind` | Implementierung des Systems; ohne Angabe `name` in Kleinbuchstaben | `random` |
| `enabled` | System an oder aus | `true` |
| `interval_sec` | Abstand der Läufe | 60 |
| `instruments` | Instrumente, die das System bewertet | BTC, ETH, SOL |
| weitere Parameter | systemspezifisch | siehe RANDOM |

**Signale.** `signal_id` ist deterministisch aus System, Symbol und Minute des Laufs. Wiederholt CSIG eine Meldung nach einem Fehler, erkennt CPMS sie deshalb als `DUPLICATE`. `signal_ts` ist die Minute des Laufs, `ttl_sec` ist je System einstellbar (Platzhalter 120 s). `basket_id` geht nur zur Zuordnung mit; CPMS speichert das Feld, wertet es aber nicht aus (Baskets in der API deprecated).

**Erstes System: RANDOM.** RANDOM sendet je Lauf und Instrument mit der Wahrscheinlichkeit `p` ein Kaufsignal (`side: LONG`), Standard `p` = 2/1440. Bei Minutentakt sind das im Mittel zwei Signale je Instrument und Tag. Verkaufssignale sendet RANDOM nicht, die Positionen enden über die Stops. Ist der Kurs eines Instruments in der Kursdatenbank veraltet, sendet RANDOM für dieses kein Signal. Für reproduzierbare Tests ist der Startwert des Zufallsgenerators einstellbar.

**Zweites System: TREND (Trendfolge, 2026-12-18).** TREND sendet ein Kaufsignal, wenn ein Coin seit mehreren Stunden ruhig und gleichmäßig steigt, noch nicht überdehnt ist und nach einem kleinen Rücksetzer wieder dreht. Gerechnet wird auf dem Mittelkurs der Minutenwerte; alle Schwellen sind Vielfache der stündlichen Volatilität σ des Coins (wie im Risikokonzept, Untergrenze 0,7 × 30-Tage-Median, S = σ · √12). Die Vorgabe „0,3 bis 1,5 % auf Sicht von 2 bis 8 Stunden“ dient nur als Maßstab zur Kalibrierung der Signal-Logik. Den Ausstieg steuert CPMS über Stops und Zeitstops; TREND sendet keine SHORT-Signale (Rainer, 2026-12-18).

| Nr. | Prüfung | Regel (Startwert) |
| --- | --- | --- |
| 1 | Richtung | EMA 1 h > EMA 4 h > EMA 12 h seit mindestens 2 h (alle 30 min geprüft), EMA 4 h höher als vor 60 min |
| 2 | Stärke | 6-h-Rendite zwischen 0,8 und 2,5 × σ · √6, mindestens 0,8 % |
| 3 | Stabilität | R² einer Geraden durch ln(Kurs) der letzten 6 h ≥ 0,6; Effizienz (Nettobewegung / Summe der Einzelbewegungen) über 4 h ≥ 0,3; größter Rücksetzer im 6-h-Fenster ≤ 0,6 × σ · √6 |
| 4 | Nicht überdehnt | Abstand zum 24-h-EMA ≤ 1,5 × σ · √24; Anstieg in 60 min ≤ 1,5 σ; Kurs höchstens 0,15 S unter dem 2-h-Hoch (strenger als das Bullenfallen-Gate) |
| 5 | Markt | BTC-6-h-Rendite ≥ −0,5 × σ_BTC · √6; andere Coins steigen in 6 h stärker als BTC |
| 6 | Daten | Spread ≤ 2 × 24-h-Median, Kurs höchstens 3 min alt, höchstens 5 % Lücken im 24-h-Fenster |

Einstieg `pullback` (Standard): In den letzten 90 min lag der Kurs höchstens 0,25 σ über dem EMA 1 h, und jetzt liegt er über dem Hoch der letzten 15 min. Alternativ `breakout`: Kurs über dem 6-h-Hoch. Nach einem Signal ist der Coin für TREND gesperrt, bis die Trendphase endet (EMA 1 h unter EMA 4 h oder Kurs mehr als 0,5 × σ · √4 unter EMA 4 h), mindestens aber 8 h. Der Zustand liegt im Speicher; beim Start rechnet TREND die letzten 12 h ohne zu senden nach und kennt danach die Sperren wieder. Kennzahlen gehen in `metrics` mit (`z6`, `r6_pct`, `r2`, `er`, `dd_sigma`, `dist_ema24_sigma`, `r60_sigma`, `sigma_h`, `btc_r6_pct`), die Einstiegsart in `notes`. In `csig.yaml` läuft TREND als `basket_id: TREND`, `name: trend_pb`, mit denselben neun Coins wie random60; RANDOM läuft weiter (Rainer, 2026-12-18).

## Erster Gesamttest: RANDOM gegen MOCK

Der erste Test des Gesamtsystems läuft mit CSIG im System RANDOM und CEXE im MOCK-Modus, mit echten Binance-Kursen aus der Kursdatenbank. Er prüft die ganze Kette ohne echtes Geld.

- [ ] Signale kommen an, werden geprüft und mit Grund angenommen oder abgelehnt.
- [ ] Käufe führen zu Positionen mit Anfangsstop, die Stops ziehen nach und lösen Verkäufe aus.
- [ ] Wiederholte Signale und Orders erzeugen keine Doppelbuchungen.
- [ ] Der Bestandsabgleich gegen das MOCK-Konto zeigt keine Abweichung.
- [ ] Ein CPMS-Deploy während des Tests verliert keine Kurse, Signale oder Positionen.
- [ ] Mit eingestreuten Fehlern im MOCK-Modus klärt CPMS jede Order korrekt.

Die Laufzeit des Tests ist offen, Vorschlag: mindestens 7 Tage.

## Deployment

Alle Services laufen als Docker-Container auf einem Host und teilen sich eine PostgreSQL-Instanz, die selbst im Container läuft. Verbunden sind sie über das externe Docker-Netz `cpms-net`. Jeder Service hat ein eigenes Compose-File und wird für sich deployt. So lässt sich CPMS neu bauen, ohne Kursabruf, Datenbank oder tax\_ledger anzufassen.

**Container**

| Container | Aufgabe | Erreichbar |
| --- | --- | --- |
| `postgres` | eine Instanz mit den Datenbanken `cpms`, `quotes`, `tax_ledger`, `cexe` | nur in `cpms-net`, kein Host-Port |
| `quotes-job` | cron im Container: Kursabruf jede Minute, Lückenfüller stündlich, Rekalibrierung alle 48 h | keine Ports |
| `quotes-api` | nur lesende Kurs-API für Web-Apps | über den Proxy |
| `csig` | Rahmen für Signalsysteme, schickt an `cpos-api` | keine Ports |
| `cpms-api` | CPOS-kompatible API, Netz-Alias `cpos-api` | Port 8098 in `cpms-net` |
| `cpms-worker` | Handelslogik, genau eine Instanz | keine Ports |
| `cexe` | Ausführung, Modus `LIVE` oder `MOCK` | Port 8099 in `cpms-net` |
| `tax-ledger` | Steuer-Service mit API und Oberfläche | über den Proxy |
| `proxy` | NGINX: Routing, IP-Freigaben und Begrenzungen hinter dem Apache des Hosts | nur 127.0.0.1:8088 auf dem Host |
| `pg-backup` | tägliches `pg_dump`, verschlüsselt auf ein Ziel außerhalb des Hosts | keine Ports |

Die Namen `cexe` und `cpos-api` entsprechen den Server-Adressen in den bestehenden Specs (`http://cexe:8099`, `http://cpos-api:8098`). Bestehende Konfigurationen funktionieren dadurch weiter.

**Datenbank-Rollen.** Jeder Service bekommt eine eigene Datenbank und eine eigene Rolle und kann keine fremden Tabellen ändern. Der Kursabruf schreibt in `quotes`. CPMS und tax\_ledger lesen dort nur.

```sql
-- Skizze, läuft beim ersten Start von postgres. Die Passwörter setzt ein
-- vorgeschaltetes Shell-Skript als psql-Variablen aus den Secret-Dateien.
CREATE ROLE quotes_writer LOGIN PASSWORD :'quotes_writer_pw';
CREATE ROLE quotes_reader NOLOGIN;
CREATE ROLE cpms_app      LOGIN PASSWORD :'cpms_app_pw' IN ROLE quotes_reader;
CREATE ROLE tax_ledger_app LOGIN PASSWORD :'tax_ledger_app_pw' IN ROLE quotes_reader;
CREATE ROLE quotes_api    LOGIN PASSWORD :'quotes_api_pw' IN ROLE quotes_reader;
CREATE ROLE csig_app      LOGIN PASSWORD :'csig_app_pw' IN ROLE quotes_reader;
CREATE ROLE cexe_app      LOGIN PASSWORD :'cexe_app_pw' IN ROLE quotes_reader;

CREATE DATABASE quotes     OWNER quotes_writer;
CREATE DATABASE cpms       OWNER cpms_app;
CREATE DATABASE tax_ledger OWNER tax_ledger_app;
CREATE DATABASE cexe       OWNER cexe_app;

\connect quotes
GRANT USAGE ON SCHEMA public TO quotes_reader;
ALTER DEFAULT PRIVILEGES FOR ROLE quotes_writer IN SCHEMA public
  GRANT SELECT ON TABLES TO quotes_reader;
```

Die Rekalibrierung schreibt ihre Parameter mit einer eigenen Rolle in eine Tabelle der Datenbank `cpms`. Die Rolle darf nur diese Tabelle ändern.

**Einmalig anlegen**

```bash
docker network create cpms-net
docker compose -f postgres/compose.yml up -d
```

**Beispiel: Datenbank** (`postgres/compose.yml`)

```yaml
services:
  postgres:
    image: postgres:18
    container_name: postgres
    restart: unless-stopped
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/pg_superuser_pw
    secrets: [pg_superuser_pw]
    volumes:
      - pgdata:/var/lib/postgresql
      - ./init:/docker-entrypoint-initdb.d:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 10s
      retries: 5
    networks: [cpms-net]

volumes:
  pgdata:

secrets:
  pg_superuser_pw:
    file: ./secrets/pg_superuser_pw

networks:
  cpms-net:
    external: true
```

**Beispiel: Kursabruf** (`quotes-job/compose.yml`)

```yaml
services:
  quotes-job:
    build: .
    container_name: quotes-job
    restart: unless-stopped
    environment:
      QUOTES_DB_URL_FILE: /run/secrets/quotes_db_url
      SYMBOLS: BTCUSDC,ETHUSDC,SOLUSDC,BNBUSDC,EURUSDC
    secrets: [quotes_db_url]
    # Crontab im Image, ausgeführt z. B. mit supercronic:
    #   * * * * *    flock -n /tmp/fetch.lock   fetch-quotes
    #   7 * * * *    flock -n /tmp/backfill.lock backfill-gaps --hours 24
    #   15 3 */2 * * flock -n /tmp/recal.lock   recalibrate
    networks: [cpms-net]

secrets:
  quotes_db_url:
    file: ./secrets/quotes_db_url

networks:
  cpms-net:
    external: true
```

**Beispiel: CPMS** (`cpms/compose.yml`)

```yaml
services:
  cpms-api:
    image: cpms:${CPMS_VERSION}
    command: api
    restart: unless-stopped
    env_file: ./cpms.env
    healthcheck:
      test: ["CMD", "curl", "-fs", "http://localhost:8098/v1/health"]
      interval: 15s
    networks:
      cpms-net:
        aliases: [cpos-api]

  cpms-worker:
    image: cpms:${CPMS_VERSION}
    command: worker
    restart: unless-stopped
    env_file: ./cpms.env
    deploy:
      replicas: 1
    networks: [cpms-net]

networks:
  cpms-net:
    external: true
```

`cpms.env` enthält die Verbindungen zu `cpms` (Rolle `cpms_app`), zu `quotes` (nur lesend), zu CEXE (`http://cexe:8099`) und zu tax\_ledger. Passwörter liegen in Dateien unter `secrets/` und gehören nicht ins Repository.

**Zugang von außen über den Apache des Hosts.** Auf dem Host läuft bereits ein Apache auf 80 und 443 für mehrere Domains. Die Firewall lässt nur 80, 443 und 22 (SSH) durch. Daran ändert sich nichts: Der Apache bleibt für TLS und Zertifikate zuständig und leitet je Pfad an den NGINX-Container weiter. Dieser bindet nur an `127.0.0.1:8088` (Port als Platzhalter) und ist von außen nicht erreichbar.

| Pfad außen | NGINX leitet an | Schutz |
| --- | --- | --- |
| `/cpms/` | `cpms-api:8098` | nur freigegebene IPs, Signal-Endpunkt gesperrt; `/cpms/v1/control/` zusätzlich mit Anmeldung |
| `/quotes/` | `quotes-api` | Begrenzung je IP |
| `/tax/` | `tax-ledger` | Anmeldung am Apache |

**Beispiel Apache** (im bestehenden VirtualHost auf 443, Module `proxy`, `proxy_http` und `headers` aktiv)

```apache
ProxyPreserveHost On
RequestHeader set X-Forwarded-Proto "https"

ProxyPass        /cpms/   http://127.0.0.1:8088/cpms/
ProxyPassReverse /cpms/   http://127.0.0.1:8088/cpms/
ProxyPass        /quotes/ http://127.0.0.1:8088/quotes/
ProxyPassReverse /quotes/ http://127.0.0.1:8088/quotes/
ProxyPass        /tax/    http://127.0.0.1:8088/tax/
ProxyPassReverse /tax/    http://127.0.0.1:8088/tax/

<Location /tax/>
  AuthType Basic
  AuthName "tax_ledger"
  AuthUserFile /etc/apache2/cpms.htpasswd
  Require valid-user
</Location>
<Location /cpms/v1/control/>
  AuthType Basic
  AuthName "cpms control"
  AuthUserFile /etc/apache2/cpms.htpasswd
  Require valid-user
</Location>
```

**Beispiel NGINX-Container** (Ausschnitt, entfernt das Pfadpräfix)

```nginx
# Echte Client-IP aus dem Header des Apache, sonst sieht NGINX nur 127.0.0.1
set_real_ip_from 172.16.0.0/12;
set_real_ip_from 127.0.0.1;
real_ip_header   X-Forwarded-For;

limit_req_zone $binary_remote_addr zone=quotes:1m  rate=10r/s;

location /cpms/ {
  allow 203.0.113.10;   # z. B. Rechner mit Dashboard, Platzhalter
  deny  all;
  proxy_pass http://cpos-api:8098/;
}
location = /cpms/v1/signals {
  return 403;           # Signale kommen nur intern von CSIG
}
location /quotes/ {
  limit_req zone=quotes burst=20;
  proxy_pass http://quotes-api:8097/;
}
location /tax/ {
  proxy_set_header X-Forwarded-Prefix /tax;
  proxy_pass http://tax-ledger:8000/;
}
```

Wichtig ist die Zeile `real_ip_header`. Ohne sie sieht NGINX jede Anfrage als vom Apache kommend, und IP-Freigabe und Begrenzung je IP greifen ins Leere.

**Anmeldung.** Die Anmeldung für die tax\_ledger-Oberfläche sitzt am Apache. Dort liegen schon TLS und die Domains, und eine Anfrage ohne Anmeldung erreicht Docker gar nicht erst. Dasselbe gilt für die Steuerbefehle von CPMS (`/v1/control/...`). Die CPOS-API hat keine eigene Authentifizierung, und ohne diesen Schutz könnte jeder mit freigegebener IP alle Positionen auflösen.

**Pfadpräfixe, Web-Apps und CORS**

- Web-Apps unter einem Präfix brauchen dieses als Basispfad, z. B. `base: '/tax/'` beim Build, und rufen ihre API relativ auf.
- tax\_ledger bekommt sein Präfix über `X-Forwarded-Prefix`, damit Links und Weiterleitungen stimmen.
- Liegt eine Web-App unter derselben Domain wie `/quotes/`, ist kein CORS nötig. CORS braucht es nur für Apps auf einer anderen Domain des Apache. Dann gibt NGINX für `/quotes/` genau diese Domain frei.
- CSIG läuft auf demselben Host im Netz `cpms-net` und schickt Signale direkt an `http://cpos-api:8098/v1/signals`, ohne Apache und NGINX. Von außen ist der Signal-Endpunkt gesperrt. Die Begrenzung auf 30 Signale pro Minute aus der CPOS-Spec entfällt damit am Proxy, doppelte Signale fängt CPMS über die `signal_id` ab.

**Deploy von CPMS.** Erst bauen, dann kurz neu starten. Das Bauen läuft, während die alten Container weiter handeln. Gestoppt wird erst beim `up`, das nur `cpms-api` und `cpms-worker` ersetzt:

```bash
cd cpms
docker compose build
docker compose up -d
```

Im Compose-File steht dazu je Container `build: .` neben `image: cpms:${CPMS_VERSION}`. Der Kursabruf läuft währenddessen weiter, und der Postausgang zu tax\_ledger holt verpasste Meldungen nach. Während der Worker neu startet, werden keine Stops geprüft. Nach dem Start holt er die verpassten Minuten nach, um die Höchstkurse fortzuschreiben.

**Bewusst akzeptiertes Risiko.** Die eine Datenbank ist ein gemeinsamer Ausfallpunkt. Ein PostgreSQL-Update oder -Ausfall stoppt alle Services zugleich, auch die Stop-Überwachung. Für ein System dieser Größe ist das vertretbar. Updates der Datenbank werden deshalb geplant und in ruhigen Marktphasen eingespielt. Abgesichert wird mit dem täglichen Backup und Healthchecks auf allen Containern.

## Repository-Struktur

Alle Komponenten liegen in einem Git-Repository, das als ein PyCharm-Projekt geöffnet wird. Jeder Service hat einen eigenen Ordner mit `Dockerfile`, `compose.yml`, `pyproject.toml`, `src/` und `tests/`.

```text
cpms-platform/
├── README.md
├── .gitignore            # .env, secrets/, .idea/workspace.xml, __pycache__
├── .env.example          # Vorlage, echte .env nie ins Git
├── Makefile              # make deploy SERVICE=cpms
├── deploy/
│   ├── network.sh        # docker network create cpms-net
│   ├── deploy.sh         # git checkout <tag>, compose build, compose up -d
│   ├── backup.sh         # pg_dump
│   └── apache/cpms.conf  # ProxyPass-Zeilen für den Host-Apache
├── libs/
│   └── common/           # DB-Zugriff, Logging, Konfiguration, Dezimal- und Zeithilfen
├── services/
│   ├── postgres/         # compose.yml, init/
│   ├── nginx/            # compose.yml, nginx.conf
│   ├── quotes_job/       # Kursabruf, Lückenfüller, Rekalibrierung
│   ├── quotes_api/       # lesende Kurs-API für Web-Apps
│   ├── csig/             # src/csig/{framework,systems/random,systems/trend}
│   ├── cpms/             # src/cpms/{api,worker,risk,stops,reconcile,outbox}, migrations/
│   ├── cexe/             # src/cexe/{api,binance,mock}, migrations/
│   ├── tax_ledger/       # API, migrations/
│   └── tax_ledger_ui/    # Web-App für manuelle Buchungen
├── specs/                # cpos_openapi.yml, cexe_openapi.yml (1.1.0), quotes, tax_ledger
├── docs/                 # Fachkonzept, Risikokonzept, Betrieb
└── tests/
    └── e2e/              # Gesamttest RANDOM gegen MOCK
```

**Von der Entwicklung in die Produktion.** Auf dem Server liegt ein Klon des Repositorys. `deploy.sh` holt einen Git-Tag, zum Beispiel `v1.4.0`, und baut und startet nur den angegebenen Service neu: `make deploy SERVICE=cpms`. Postgres und Kursabruf bleiben dabei unberührt. Geheimnisse liegen nur auf dem Server in `.env` und `secrets/`. Datenbank-Migrationen laufen beim Start des jeweiligen Service.

**PyCharm.** Je Service ein eigener Interpreter. `libs/common` und die `src`-Ordner werden als Sources Root markiert. `libs/common` wird in jedes Image mitgebaut, der Build-Kontext ist deshalb das Repository-Hauptverzeichnis.

## Offene Fragen und Annahmen

Die ersten fünf Fragen bestimmen die Buchungslogik und sollten vor der Umsetzung geklärt sein.

| Nr. | Frage | Annahme in v0.1 |
| --- | --- | --- |
| 1 | Handelt CEXE an Binance oder Coinbase? Welche Produkt-IDs, Mindestgrößen und Raster gelten? | Binance, Coinbase-Erwähnung in der Spec ist veraltet |
| 2 | In welcher Währung stehen `fees`, und ist `filled_base` brutto oder netto? Ist BNB-Gebührenzahlung aktiv? | Gebühren in BNB (geklärt); ob CEXE filled\_base brutto liefert, ist zu prüfen |
| 3 | Passen Anfangsstop, Break-even-Schwelle und Abstandsstufen des nachgezogenen Stops? | nachgezogener Stop in CPMS, Verkaufssignale kommen als SHORT über die API |
| 4 | Kursintervall und Kursquelle | Geklärt: minütlich von Binance, eigener cron-Prozess |
| 5 | Gehört das Börsenkonto CPMS allein, und gibt es einen Grundbestand? | exklusiv, kein Grundbestand |
| 6 | Signalformat und Kanal | Geklärt: CPOS-API, Signale von CSIG über POST /v1/signals |
| 7 | Konkrete Werte für alle Risikoparameter | Platzhalter in der Tabelle |
| 8 | Positionsmodell | Geklärt: eine Position je Symbol, Aufstocken möglich |
| 9 | Rest einer teilgefüllten Kauforder nachkaufen? | nein |
| 10 | Standard-Ordertyp `MARKET` oder `LIMIT_IOC`? Was bewirkt `time_in_force_sec` bei IOC? | `LIMIT_IOC` |
| 11 | Was genau bedeutet `DUPLICATE_CLIENT_ORDER_ID`, und wie unterscheiden sich `PENDING` und `SUBMITTED`? | gleiche ID mit anderem Inhalt; PENDING = noch nicht an die Börse gesendet |
| 12 | Über welchen Kanal sollen Alarme laufen? | offen |
