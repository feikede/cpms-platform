<!-- Export des Claude Docs "Risiko- und Stop-Konzept v0.1" (Original: https://claude.ai/artifact/RFBS6UUXAQMyYrWwn3yfq6), Stand 2026-12-09. Ab jetzt ist diese Datei im Repo die gepflegte Fassung. -->

# CPMS Konzept Risikomanagement und Trailing-Stops v0.1

2026-12-06 · Rainer Feike

## Zweck und Überblick

CPMS kauft im Abwärtsmarkt bis zu viermal weniger als im Aufwärtsmarkt, im starken Abwärtstrend gar nicht, und führt Stops enger, je schwächer der BTC-Trend ist. Dieses Dokument ersetzt die Platzhalter für Ordergröße und nachgezogenen Stop im [CPMS Fachkonzept v0.1](https://claude.ai/artifact/E4iUAKdyC6TABUSJRaQUHG) durch Formeln mit Startwerten. Alle übrigen Regeln des Fachkonzepts (Prüfreihenfolge, Order-Lebenszyklus, Bestandsabgleich) gelten unverändert.

Die Mechanik besteht aus vier Bausteinen, die stündlich bzw. bei jedem Kurs neu gerechnet werden:

1.  **Markttrend T** aus dem BTC-Kursverlauf, eine Zahl zwischen −1 (starker Abwärtstrend) und +1 (starker Aufwärtstrend), stündlich.

2.  **Volatilität S** je Coin, die typische Kursbewegung über 12 Stunden, stündlich.

3.  **Positionsgröße** = Risikobudget × Trendfaktor ÷ Stopabstand, beim Kauf.

4.  **Stop** = Höchstkurs − Multiplikator × S, wobei der Multiplikator mit dem Gewinn sinkt und vom Trend abhängt, bei jedem Kurs.

Der Handelshorizont von 6 bis 18 Stunden bestimmt die Zeitbasis: Trend und Volatilität werden aus Stundenwerten gerechnet, die Stops prüft CPMS bei jedem Minutenkurs. Annahmen sind als solche markiert, alle Zahlen sind Startwerte für einen Backtest, keine geprüften Optima.

## Datengrundlage und Kursfrequenz

Die Kurse kommen von Binance. Ein eigener Abrufprozess holt jede Minute bid und ask gegen USDC und schreibt sie in eine PostgreSQL-Datenbank. Er läuft getrennt von CPMS und wird über Unix-cron gestartet. CPMS liest die Kurse nur aus dieser Datenbank. Abruf, Tabellen und Betrieb beschreibt das Fachkonzept. Hier steht nur, was Risiko und Stops davon brauchen.

| Zweck                                        | Frequenz                                                              | Quelle         |
|----------------------------------------------|-----------------------------------------------------------------------|----------------|
| Trend T (BTC), Volatilität S (je Coin)       | 1 Wert pro Stunde, gebildet aus den Minutenwerten, Historie ≥ 30 Tage | Kurs-Datenbank |
| Stopprüfung, Höchstkurs, Kaufpreis, RISK_OFF | jeder Minutenwert                                                     | Kurs-Datenbank |

**Kursquelle und Handelsplatz sind identisch.** Stops werden auf Binance-Kursen ausgelöst und an Binance verkauft. Damit entfällt die Abweichung zwischen Coinbase-Kurs und Binance-Füllpreis. Es bleibt der Schlupf zwischen gelesenem bid und Füllpreis der MARKET-Order. Diesen deckt der Kostenaufschlag c ab. CPMS protokolliert weiterhin Auslösekurs und Füllpreis, um c im Betrieb zu überprüfen.

**Stopprüfung im Minutentakt.** Wird ein Stop nur zu festen Zeitpunkten geprüft, liegt der Verkauf im Mittel um etwa 0,58 × σ × √Δt unter dem Stop. Das ist die Korrektur nach Broadie, Glasserman und Kou für diskret überwachte Schwellen. Für ETH mit σ ≈ 0,8 % pro Stunde sind das bei minütlicher Prüfung im Mittel 0,06 %. Damit CPMS neue Minutenwerte ohne große Verzögerung sieht, fragt es die Datenbank alle 10 s nach neuen Zeilen ab. Alternativ meldet der Abrufprozess neue Kurse per PostgreSQL NOTIFY.

**Neustart von CPMS.** Da der Abruf unabhängig weiterläuft, hat die Kursreihe nach einem Deployment keine Lücke. Beim Start arbeitet CPMS alle Minutenwerte seit seinem letzten verarbeiteten Kurs der Reihe nach ab. Dabei schreibt es für jede offene Position Höchstkurs und Stop fort. Wurde ein Stop in der Zwischenzeit unterschritten, verkauft CPMS sofort zum aktuellen Kurs. Erst danach nimmt es neue Signale an.

**Ausfall des Abrufs.** Ist der jüngste Kurs in der Datenbank älter als max_price_age (2 min laut Fachkonzept), gilt die Regel des Fachkonzepts: kein Kauf, kein Nachziehen und Auslösen von Stops, Alarm.

**Stundenreihe bilden.** Für jede volle Stunde gilt der Mittelkurs (bid + ask) / 2 des letzten Minutenwerts dieser Stunde als Schlusskurs. Fehlende Werte werden nicht interpoliert. Fehlen in den letzten 24 Stunden mehr als 2 Stundenwerte, gilt T als unbekannt und CPMS kauft nicht (fail closed). Die Volatilität wird aus den Renditen der Stundenschlusskurse gerechnet. Ein Maß aus Stundenhoch und -tief (Parkinson-Schätzer) wäre eine mögliche spätere Verfeinerung.

## Markttrend T aus BTC

T ist ein gewichteter Mittelwert aus drei BTC-Kursbewegungen über 12 Stunden, 2 Tage und 7 Tage, jeweils gemessen in Einheiten der BTC-Volatilität. Die Normierung auf die Volatilität sorgt dafür, dass +3 % in einer ruhigen Woche stärker zählen als +3 % in einer hektischen. Die drei Fenster decken den Handelshorizont (12 h) und den übergeordneten Markt (2 und 7 Tage) ab.

**Schritt 1, geglätteter Kurs.** P̃ ist der exponentiell geglättete BTC-Stundenkurs (EMA über 3 Stunden), damit eine einzelne Ausreißerstunde den Trend nicht kippt.

**Schritt 2, normierte Bewegung je Fenster k** (in Stunden), mit σ_BTC = stündliche BTC-Volatilität aus dem nächsten Abschnitt:

``` latex
z_k = \frac{\ln\left(\tilde P_t / \tilde P_{t-k}\right)}{\sigma_{BTC} \cdot \sqrt{k}}, \qquad k \in \{12,\ 48,\ 168\}
```

**Schritt 3, Zusammenfassen.** tanh begrenzt jede Komponente auf −1 bis +1, damit ein einzelner Extremwert nicht dominiert:

``` latex
T = 0{,}45 \cdot \tanh\!\left(\tfrac{z_{12}}{2}\right) + 0{,}35 \cdot \tanh\!\left(\tfrac{z_{48}}{2}\right) + 0{,}20 \cdot \tanh\!\left(\tfrac{z_{168}}{2}\right)
```

T wird stündlich nach Eingang des Stundenkurses neu gerechnet und mit Zeitstempel gespeichert, damit jede Kauf- und Stopentscheidung nachvollziehbar bleibt. Lesehilfe: Eine Bewegung von 2 σ in allen drei Fenstern ergibt T ≈ 0,76.

| T             | Einordnung    | Beispiel                                               |
|---------------|---------------|--------------------------------------------------------|
| ≥ +0,3        | Aufwärtstrend | BTC +4 % in 12 h und +6 % in 2 Tagen bei ruhigem Markt |
| −0,3 bis +0,3 | Seitwärts     | gemischte Fenster                                      |
| ≤ −0,3        | Abwärtstrend  | BTC −3 % in 12 h und −5 % in 2 Tagen                   |

Die Einordnung dient der Anzeige und den Exposure-Grenzen. Positionsgröße und Stops nutzen T stufenlos, damit eine kleine Änderung von T keinen Sprung in der Ordergröße auslöst.

**Notbremse RISK_OFF.** Ein Crash entwickelt sich schneller als der Stundentrend. CPMS prüft deshalb bei jedem Minutenkurs zwei Bedingungen. Trifft eine zu, gilt für mindestens 6 Stunden RISK_OFF: keine Käufe, alle Stops werden auf den engsten Abstand gezogen (siehe Stop-Abschnitt).

- BTC fällt innerhalb der letzten 60 Minuten um mehr als 3 × σ_BTC (bei σ_BTC = 0,5 % also mehr als 1,5 %).

- BTC liegt mehr als 2,5 × σ_BTC × √24 unter seinem 24-Stunden-Hoch (bei σ_BTC = 0,5 % also mehr als 6,1 %).

RISK_OFF endet frühestens nach 6 Stunden und nur, wenn keine der beiden Bedingungen mehr zutrifft.

**Annahme:** Nur der BTC-Trend zählt, nicht der eigene Trend des gekauften Coins. Ein zusätzlicher Coin-Trend ist als Erweiterung möglich (offene Frage 6).

**BTC als Handelscoin.** BTC ist Trendgeber und zugleich handelbar. Für ein BTC-Signal ist T damit auch der eigene Trend des Coins, Positionsgröße und Stops reagieren dort am direktesten auf den Markt. Für BTC-Positionen gelten dieselben Formeln und Grenzen wie für jeden anderen Coin.

## Volatilität S je Coin

S ist die typische Kursbewegung eines Coins über 12 Stunden, der Mitte des Handelshorizonts. Alle Stopabstände werden in Vielfachen von S angegeben, damit derselbe Parametersatz für BTC, ETH und SOL passt.

**Stündliche Volatilität** als exponentiell gewichteter Mittelwert der quadrierten Stundenrenditen r_t = ln(P_t / P\_{t−1}), Halbwertszeit 24 Stunden (λ = 0,5^(1/24) ≈ 0,9715). Gestartet wird mit der Stichprobenvarianz der ersten 7 Tage.

``` latex
\sigma_t^2 = \lambda \cdot \sigma_{t-1}^2 + (1-\lambda) \cdot r_t^2
```

**Untergrenze.** In sehr ruhigen Phasen würde σ so klein, dass Stops vom normalen Rauschen ausgelöst werden. Deshalb gilt mindestens 70 % des Medians der letzten 30 Tage (σ_ref):

``` latex
\sigma_{eff} = \max\left(\sigma_t,\ 0{,}7 \cdot \sigma_{ref}\right), \qquad S = \sigma_{eff} \cdot \sqrt{12}
```

Eine Obergrenze ist nicht nötig: Steigt die Volatilität, werden die Stops weiter und die Positionen dadurch automatisch kleiner (nächster Abschnitt).

**Größenordnung (Annahme aus Erfahrungswerten, vor dem Start aus der eigenen Kurshistorie messen):**

| Coin | σ pro Stunde, ruhiger Markt | S (12 h)      |
|------|-----------------------------|---------------|
| BTC  | 0,4 bis 0,6 %               | 1,4 bis 2,1 % |
| ETH  | 0,6 bis 0,9 %               | 2,1 bis 3,1 % |
| SOL  | 0,8 bis 1,3 %               | 2,8 bis 4,5 % |

σ_BTC aus dieser Rechnung ist zugleich die Normierung für den Markttrend T. Für den Start braucht CPMS mindestens 30 Tage Stundenkurse in der Kurs-Datenbank (offene Frage 9).

## Positionsgröße

Die Ordergröße ergibt sich aus dem Betrag, den CPMS bei Auslösung des Anfangsstops höchstens verlieren will. Dieses Risikobudget wird mit dem Trend skaliert: im Aufwärtsmarkt bis zum vollen Budget, im Abwärtsmarkt bis auf ein Viertel. Im starken Abwärtstrend (T ≤ −0,6) eröffnet CPMS keine Positionen. Weil der Stopabstand von der Volatilität abhängt, kauft CPMS von unruhigen Coins automatisch weniger.

**Trendfaktor** für das Risikobudget:

``` latex
f_T = \begin{cases} 0 & T \le -0{,}6 \\ \min\left(1,\ \max\left(0{,}25,\ 0{,}6 + 0{,}6 \cdot T\right)\right) & T > -0{,}6 \end{cases}
```

| T   | −0,6 und darunter | −0,58 | −0,3 | 0    | +0,3 | +0,67 und darüber |
|-----|-------------------|-------|------|------|------|-------------------|
| f_T | 0 (kein Kauf)     | 0,25  | 0,42 | 0,60 | 0,78 | 1,00              |

**Ordergröße** in USDC, mit r_base = Risiko je Trade in Prozent der Equity, d_init = Anfangsstopabstand aus dem Stop-Abschnitt und c = Kostenaufschlag für Gebühren und Schlupf beim Verkauf:

``` latex
G = \frac{r_{base} \cdot Equity \cdot f_T}{d_{init} + c}
```

Danach greifen die Grenzen in dieser Reihenfolge; das Minimum gewinnt:

1.  Bestand des Coins nach dem Kauf ≤ max_position_pct × Equity (30 %, Vorgabe; ersetzt den Platzhalter 25 % für das Exposure je Asset im Fachkonzept).

2.  G ≤ size_hint_usdc der Signalquelle, falls mitgeliefert.

3.  G ≤ Restspielraum aus den Exposure-Grenzen (Prüfungen 7 und 8 im Fachkonzept, Gesamtgrenze trendabhängig, siehe Portfolio-Abschnitt).

4.  G ≤ freies USDC abzüglich Reserve.

5.  Liegt G danach unter min_order_usdc, wird abgelehnt statt verkleinert gekauft.

Im Zustand RISK_OFF ist f_T ebenfalls 0, es wird nicht gekauft. Der Ansatz ersetzt default_order_usdc aus dem Fachkonzept.

**Rechenbeispiel ETH.** Startkapital 5.000 USDC, r_base = 0,5 % (Budget 25 USDC), S = 2,77 % (σ = 0,8 % pro Stunde), k_init = 1,2, c = 0,3 %.

| Markt         | T    | f_T  | d_init | Ordergröße G | Verlust bei Stop |
|---------------|------|------|--------|--------------|------------------|
| Aufwärts      | +0,4 | 0,84 | 3,59 % | 540 USDC     | 21 USDC          |
| Seitwärts     | 0    | 0,60 | 3,32 % | 414 USDC     | 15 USDC          |
| Abwärts       | −0,5 | 0,30 | 2,99 % | 228 USDC     | 7,50 USDC        |
| Stark abwärts | −0,7 | 0    | –      | kein Kauf    | –                |

Das Verlustrisiko fällt vom Auf- zum Abwärtsmarkt auf ein Drittel. Die Ordergröße fällt etwas weniger stark (Faktor 2,4), weil der Stop im Abwärtsmarkt enger sitzt und dadurch mehr Stück je Risikoeinheit erlaubt.

**Konflikt mit dem Fachkonzept:** Der Platzhalter max_order_usdc = 500 USDC würde das Beispiel im Aufwärtsmarkt kappen und den Trendeffekt einebnen. Vorschlag: max_order_usdc als reine technische Obergrenze deutlich höher setzen und die Größe über max_position_pct steuern.

## Anfangsstop und nachgezogener Stop

Der Stopabstand ist ein Vielfaches von S. Das Vielfache sinkt mit wachsendem Gewinn und wird vom Trend gestreckt oder gestaucht: im Aufwärtstrend weiter, damit normale Rücksetzer die Position nicht beenden, im Abwärtstrend enger, damit Verluste und Gewinnrückgaben klein bleiben. Diese Regeln ersetzen die festen Prozentwerte im Abschnitt „Nachgezogener Stop und Verkauf“ des Fachkonzepts. Auslösung, Verkauf und Speicherung bleiben wie dort beschrieben.

**Trendmultiplikator** für den Stopabstand, 0,8 bei T = −1 bis 1,2 bei T = +1:

``` latex
m_T = 1 + 0{,}2 \cdot T
```

**Anfangsstop** beim ersten Fill, mit dem Einstandspreis E und k_init = 1,2:

``` latex
d_{init} = \min\left(8\,\%,\ \max\left(1{,}5\,\%,\ k_{init} \cdot m_T \cdot S\right)\right), \qquad Stop_0 = E \cdot (1 - d_{init})
```

Die Untergrenze 1,5 % hält den Stop außerhalb von Spread, Gebühren und Schlupf beim Verkauf. Die Obergrenze 8 % begrenzt den Schaden bei Kurslücken.

**Nachziehen** bei jedem neuen Minutenkurs. H ist der höchste bid seit Eröffnung, g der bisher erreichte Gewinn in Einheiten von S:

``` latex
g = \frac{\ln(H / E)}{S}, \qquad Stop_t = \max\left(Stop_{t-1},\ H \cdot \left(1 - k(g) \cdot m_T \cdot S\right)\right)
```

| Erreichter Gewinn g | k(g) | Zweck                       |
|---------------------|------|-----------------------------|
| unter 0,5 S         | 1,2  | Position Raum geben         |
| 0,5 bis 1 S         | 1,0  | Break-even-Schutz greift    |
| 1 bis 1,5 S         | 0,7  | Gewinn sichern              |
| ab 1,5 S            | 0,5  | Gewinn eng mitlaufen lassen |

m_T und S werden stündlich aktualisiert und wirken sofort auf alle offenen Positionen. Kippt der Markt, rückt der Stop dadurch näher an den Kurs. Steigt die Volatilität, würde der Abstand größer, der Stop sinkt aber nie, er bleibt dann einfach stehen.

**Break-even.** Sobald g ≥ 0,5 ist (bei ETH etwa +1,4 %), liegt der Stop mindestens bei E × (1 + Kauf- und Verkaufsgebühr + 0,1 %). Bei 0,075 % Gebühr je Seite (Zahlung in BNB) sind das E × 1,0025.

**Gewinnsicherung.** Sobald der Höchstkurs mindestens 1 % über dem Einstand liegt (profit_lock_at), hält der Stop mindestens die Hälfte des Höchstgewinns: Stop ≥ E × (1 + 0,5 × (H / E − 1)). Es gilt immer der höchste der berechneten Stops. Ein Ausstieg dort heißt TRAILING_STOP.

**RISK_OFF.** Bei Auslösung der Notbremse wird für alle Positionen k = 0,5 und m_T = 0,8 gesetzt, also ein Abstand von 0,4 S zum aktuellen bid, solange RISK_OFF gilt. Ein Sofortverkauf aller Positionen ist nicht vorgesehen.

**Zeitstop**, abgeleitet aus dem Horizont von 6 bis 18 Stunden:

- Nach 18 Stunden: Ist g unter 0,5, wird verkauft. Die Idee des Signals hat sich im Horizont nicht bestätigt.

- Nach 36 Stunden: Verkauf unabhängig vom Gewinn.

**Auslösung.** Wie im Fachkonzept: bid ≤ Stop führt zu MARKET SELL über CEXE. Annahme: Ausgelöst wird beim ersten Minutenkurs mit bid ≤ Stop, der die Plausibilitätsprüfung des Fachkonzepts besteht (bid ≤ price ≤ ask, Spread unter max_spread_pct). Eine Bestätigung durch einen zweiten Kurs würde bei Minutentakt eine volle Minute kosten.

**Rechenbeispiel ETH** (Fortsetzung, Aufwärtstrend T = +0,4, m_T = 1,08, E = 3.000 USDC, S = 2,77 %, Gebühr 0,075 % je Seite in BNB):

| Ereignis                     | Höchstkurs H | g    | Abstand | Stop                     |
|------------------------------|--------------|------|---------|--------------------------|
| Kauf                         | 3.000        | 0    | 3,59 %  | 2.892                    |
| ETH steigt um 2 %            | 3.060        | 0,72 | 2,99 %  | 3.030 (Gewinnsicherung)  |
| ETH steigt um 4 %            | 3.120        | 1,42 | 2,09 %  | 3.060 (Gewinnsicherung)  |
| T fällt auf −0,5 (m_T = 0,9) | 3.120        | 1,42 | 1,75 %  | 3.065                    |
| ETH fällt auf 3.060          | 3.120        | 1,42 | 1,75 %  | 3.065, Verkauf ausgelöst |

Der Verkauf sichert etwa 2,2 % vor und rund 2,0 % nach Gebühren, rund 11 USDC auf 540 USDC Einsatz. Das liegt im Zielkorridor von 30 bis 300 bps.

## Eine Position je Coin: Aufstocken und Auflösen

CPMS führt je Coin genau eine Position. Ein weiteres Kaufsignal für einen Coin mit offener Position stockt diese auf. Ein SHORT-Signal löst die Position vollständig auf. Leerverkäufe gibt es nicht.

**Aufstocken.** Nachgekauft werden darf, solange der Bestand des Coins danach höchstens 30 % der Equity beträgt (max_position_pct, Vorgabe). Eine feste Höchstzahl an Nachkäufen gibt es nicht. Jeder Nachkauf riskiert wie ein neuer Kauf höchstens das Risikobudget r_base × Equity × f_T. Das gemeinsame Verlustrisiko aller Positionen begrenzt weiterhin max_open_risk_pct (2 % der Equity). Ist der Bestand schon an der Grenze, wird das Signal mit Grund ASSET_LIMIT abgelehnt.

1.  Neuer Stop: Stop_neu = max(Stop_alt, P_Kauf × (1 − d_init)). Der Stop sinkt also auch beim Aufstocken nie.

2.  Größe des Nachkaufs wie bei einem neuen Kauf, aber mit dem tatsächlichen Abstand zum neuen Stop, mindestens d_min = 1,5 %: G_add = r_base × Equity × f_T / (max(d_min, 1 − Stop_neu / P_Kauf) + c).

3.  Danach gelten die Grenzen für die ganze Position: Bestand je Coin höchstens 30 % der Equity und das offene Verlustrisiko des Portfolios. G_add wird so weit verkleinert, dass alle Grenzen eingehalten sind.

4.  Einstand E wird zum gewichteten Durchschnitt inklusive Gebühren. g wird ab jetzt auf diesen Durchschnitt bezogen, H läuft weiter.

5.  Nachgekauft wird nur, wenn der Stop danach auf den neuen Break-even passt: E_neu × 1,0025 muss mindestens 0,3 % unter dem bid liegen (topup_min_gap). Der Stop wird dann mindestens dorthin gesetzt. Sonst wird das Signal abgelehnt, nach außen mit RISK_BUDGET, intern mit TOPUP_BREAKEVEN.

6.  Die Zeitstops zählen ab dem letzten Nachkauf. Die Position übernimmt beim Nachkauf die aktuell gültige Parameterversion.

**Beispiel.** ETH-Position 540 USDC zu 3.000, Stop durch die Gewinnsicherung bei 3.030. Neues Signal bei 3.060 mit T = +0,4. Der Abstand zum Stop ist 1,0 %, gerechnet wird mit dem Mindestabstand 1,5 %. Rechnerisch wären das rund 1.170 USDC. Die Bestandsgrenze von 30 % (1.500 USDC) lässt aber nur rund 950 USDC zu. Neuer Einstand rund 3.038, neuer Break-even rund 3.046. Das liegt mehr als 0,3 % unter 3.060, der Nachkauf ist also erlaubt und der Stop steigt auf 3.046.

**SHORT-Signal.** Die Position wird vollständig per MARKET SELL über CEXE aufgelöst, unabhängig von Trend, Gewinn und Stop. Der Ablauf ist derselbe wie bei einem ausgelösten Stop. Ein SHORT-Signal für einen Coin ohne Position wird protokolliert und ignoriert. Ein SHORT hat Vorrang vor gleichzeitig laufenden Nachkaufsignalen desselben Coins.

**Dust-Limit.** Binance nimmt keine Orders unter einem Mindestwert an. Reste darunter lassen sich über CEXE nicht verkaufen. Annahme bis zur Klärung im Fachkonzept: 5 USDC Mindestwert für USDC-Paare, dazu das Mengenraster je Coin. CPMS setzt dust_limit = max(Börsenminimum, min_order_usdc), Startwert 10 USDC, und hält vier Regeln ein:

1.  Kauf und Nachkauf nur, wenn G nach allen Grenzen mindestens dust_limit beträgt. Kleinere Ergebnisse werden abgelehnt, nicht aufgerundet.

2.  Verkauft wird immer die ganze Menge, abgerundet auf das Mengenraster. Teilverkäufe, die einen Rest unter dust_limit hinterlassen würden, gibt es nicht.

3.  Was danach übrig bleibt, ist Dust. Er zählt nicht als Position und nicht zur Exposure und wird im Bestandsabgleich als Toleranz geführt. Beim nächsten Kauf desselben Coins schlägt CPMS den Dust der neuen Position zu, dann ist er wieder verkaufbar.

4.  Fällt der Wert einer offenen Position unter dust_limit, ist sie nicht mehr verkaufbar. CPMS markiert sie als DUST und gibt einen Hinweis. Bei Ordergrößen ab rund 200 USDC passiert das nur nach einem Kursverlust von über 95 %.

## Quality Gate gegen Bullenfallen

Vor jedem Kauf und Nachkauf prüft CPMS vier Merkmale einer Bullenfalle. Schlägt eines an, wird das Signal mit Grund BULL_TRAP und einem Untergrund abgelehnt und nicht gekauft. Ohne Volumen stützt sich das Gate nur auf Minutenkurse und den Spread zwischen bid und ask. Der Spread ersetzt dabei das Volumen als Hinweis auf dünne Märkte.

Eine Bullenfalle ist ein Kursanstieg, meist ein Ausbruch über ein Hoch, der nicht vom Markt getragen wird und schnell wieder kippt. Sicher erkennen lässt sie sich erst hinterher. Das Gate filtert deshalb die Lagen heraus, in denen ein Anstieg besonders oft scheitert. Alle Größen beziehen sich auf den gekauften Coin, mit seiner stündlichen Volatilität σ und S = σ × √12.

| Prüfung                | Untergrund      | Regel                                                                                                           | Startwert                      | Beispiel ETH, σ = 0,8 %                |
|------------------------|-----------------|-----------------------------------------------------------------------------------------------------------------|--------------------------------|----------------------------------------|
| Überdehnung            | OVEREXTENDED    | Kurs liegt mehr als x × σ × √24 über seinem 24-Stunden-EMA                                                      | x = 2,0; bei T \< −0,3 x = 1,5 | mehr als 7,8 % bzw. 5,9 % über EMA     |
| Gescheiterter Ausbruch | FAILED_BREAKOUT | Kurs hat in den letzten 2 h das Hoch der 22 Stunden davor überschritten und liegt jetzt mehr als 0,3 S darunter | 2 h / 0,3 S                    | Ausbruch über 3.100, jetzt unter 3.074 |
| Anstieg ohne Markt     | ISOLATED_SPIKE  | Coin steigt in 60 min um mehr als 2,5 σ, BTC im selben Zeitraum nicht                                           | 2,5 σ                          | ETH +2 % in einer Stunde bei BTC ± 0   |
| Dünnes Orderbuch       | THIN_BOOK       | Spread liegt über dem 3-fachen seines 24-Stunden-Medians                                                        | Faktor 3                       | Spread 0,03 % statt üblich 0,01 %      |

Für BTC-Signale entfällt die Prüfung „Anstieg ohne Markt“, weil BTC selbst der Markt ist. Im Abwärtstrend wird die Überdehnung strenger geprüft, weil Erholungen dort häufiger scheitern.

**Einordnung in die Risikoprüfung.** Das Gate läuft nach der Prüfung des Kurses (Alter, Plausibilität) und vor der Größenberechnung. Dafür braucht das Fachkonzept den Ablehnungsgrund BULL_TRAP mit den vier Untergründen. SHORT-Signale durchlaufen das Gate nicht.

**Wirksamkeit messen.** Abgelehnte Signale werden im Backtest wie gekaufte nachgespielt. Als Falle gilt ein Signal, das innerhalb von 6 Stunden den Anfangsstop erreicht hätte, bevor es +0,5 S Gewinn gemacht hätte. Das Gate ist nützlich, wenn unter den abgelehnten Signalen deutlich mehr Fallen sind als unter den gekauften. Lehnt es mehr als 30 % aller Signale ab, gibt CPMS einen Hinweis, weil es dann auch gute Signale wegfiltert. Die Schwelle x für die Überdehnung wird in die Rekalibrierung aufgenommen.

## Renditeziel und Trefferquote

Ziel sind 3 bis 5 Trades pro Tag mit 30 bis 300 bps Rendite nach Gebühren je Trade. Die Stopparameter sind darauf abgestimmt: Anfangsstop bei 1,2 S, Break-even schon ab 0,5 S Gewinn, enge Gewinnstufen bis 0,5 S. Weite Stops würden Gewinne dieser Größe zu oft wieder abgeben.

Gewinner sind damit kleiner als ein voller Verlust am Anfangsstop. Das System braucht deshalb eine hohe Trefferquote. Mit dem mittleren Gewinn W und dem mittleren Verlust L, beide nach Gebühren, liegt die Gewinnschwelle bei:

``` latex
p^{*} = \frac{L}{W + L}
```

| Ø Gewinn W | Nötige Trefferquote bei vollem Stopverlust L = 3,6 % | bei Ø Verlust L = 2,0 % |
|------------|------------------------------------------------------|-------------------------|
| 50 bps     | 88 %                                                 | 80 %                    |
| 100 bps    | 78 %                                                 | 67 %                    |
| 200 bps    | 64 %                                                 | 50 %                    |

L = 3,6 % ist der volle Anfangsstop für ETH im Seitwärtsmarkt plus Kosten. Viele Verlierer enden früher, durch Zeitstop oder einen schon nachgezogenen Stop. Ob der mittlere Verlust nahe 2 % liegt, muss der Backtest zeigen. Er muss daher Trefferquote, mittleren Gewinn und mittleren Verlust getrennt ausweisen. Die wichtigste Stellschraube ist k_init: Enger senkt die nötige Trefferquote, wird aber häufiger vom normalen Rauschen ausgelöst. Im Backtest wird k_init deshalb zwischen 1,0 und 1,5 variiert.

**Größenordnung.** Bei 4 Trades pro Tag, Ø 400 USDC Einsatz und Ø 100 bps netto auf die gewinnenden Trades ergeben sich etwa 16 USDC pro Tag vor Verlusten, rund 0,3 % von 5.000 USDC. Bei 6 bis 18 Stunden Haltedauer sind im Mittel etwa 2 Positionen gleichzeitig offen. max_open_positions = 5 und die Abkühlzeit von 30 Minuten aus dem Fachkonzept passen dazu.

## Portfolio-Grenzen und Kill-Switch

BTC, ETH und SOL bewegen sich bei Marktschocks fast im Gleichschritt. Die Grenzen je Trade reichen deshalb nicht, CPMS begrenzt zusätzlich das gemeinsame Risiko aller offenen Positionen. Die Grenzen ergänzen die Risikoprüfung im Fachkonzept.

| Grenze                         | Regel                                                                      | Startwert                                     | Wirkung bei Bruch                                                                |
|--------------------------------|----------------------------------------------------------------------------|-----------------------------------------------|----------------------------------------------------------------------------------|
| Gesamt-Exposure, trendabhängig | max_total_exposure_pct = 60 % + 30 % × T, begrenzt auf 30 bis 80 %         | 30 % (T ≤ −1), 60 % (T = 0), 80 % (T ≥ +0,67) | Kauf ablehnen oder verkleinern; ersetzt den festen Platzhalter 80 %              |
| Offenes Verlustrisiko          | Summe über alle Positionen von Menge × max(0, Einstand − Stop) plus Kosten | höchstens 2 % der Equity                      | Kauf ablehnen oder verkleinern                                                   |
| Tagesverlust                   | realisiert plus unrealisiert seit 00:00 UTC                                | 3 % der Equity (wie Fachkonzept)              | keine Käufe bis Tageswechsel                                                     |
| Verlustserie                   | aufeinanderfolgende Verkäufe mit Verlust                                   | 4                                             | 12 Stunden keine Käufe                                                           |
| Rückgang vom Equity-Hoch       | Equity im Vergleich zum bisherigen Höchststand                             | −8 %                                          | r_base halbieren, bis ein neues Hoch erreicht ist                                |
| Rückgang vom Equity-Hoch       | wie oben                                                                   | −15 %                                         | Kill-Switch: keine Käufe, Stops laufen weiter, Freigabe nur durch einen Menschen |

Positionen im Break-even-Schutz tragen nichts zum offenen Verlustrisiko bei. Das ist gewollt: Gewinner sichern sich ab und machen Platz für neue Signale.

**BNB nur für Gebühren.** BNB wird nicht gehandelt. CPMS hält einen kleinen BNB-Bestand, aus dem Binance die Handelsgebühren mit 25 % Rabatt bezahlt (0,075 % statt 0,1 % je Seite, [Binance FAQ](https://www.binance.com/en/support/faq/115000583311)). Daraus folgen drei Regeln:

- Gebühren werden zum BNB-Kurs im Füllzeitpunkt in USDC umgerechnet und in Einstand und Ergebnis gebucht. Dafür muss die Kurs-Datenbank auch BNB-USDC führen.

- Reicht der BNB-Bestand nicht, zieht Binance die Gebühr vom gehandelten Coin oder von USDC ab. Dann stimmen Mengen und Buchung nicht mehr überein. CPMS gibt deshalb einen Hinweis, wenn der BNB-Bestand unter den Gegenwert von 10 USDC fällt. BNB wird von Hand nachgekauft. Das deckt bei 5 Trades pro Tag und 500 USDC je Order knapp 4 Wochen Gebühren (rund 0,40 USDC pro Tag).

- BNB zählt nicht zu den Exposure-Grenzen und wird nicht mit Stops geführt. Sein Bestand soll 1 % der Equity nicht übersteigen, damit das Kursrisiko vernachlässigbar bleibt.

## Rekalibrierung alle 48 Stunden

Alle 48 Stunden bewertet ein Backtest die Stop- und Einstiegsparameter auf den Signalen der letzten 30 Tage neu. Eine neue Einstellung wird nur übernommen, wenn sie auf den jüngsten 7 Tagen nachweislich besser ist. Rekalibriert wird nur eine kleine Zahl von Parametern innerhalb fester Grenzen, damit sich das System nicht an Zufallsmuster weniger Tage anpasst.

**Datengrundlage des Backtests.** Die Kaufsignale kommen von außen, deshalb ist die Signalhistorie die Grundlage. CPMS speichert jedes Signal, auch abgelehnte. Der Backtest spielt alle Signale der letzten 30 Tage auf den Minutenkursen nach, einschließlich Nachkäufen und SHORT-Auflösungen. Bei 3 bis 5 Signalen pro Tag sind das 90 bis 150 Trades. Die 48 Stunden seit der letzten Rekalibrierung allein, also etwa 8 Trades, wären für eine Entscheidung zu wenige. Durch das Nachspielen auch abgelehnter Signale lässt sich zusätzlich prüfen, ob die Trendsperre bei T ≤ −0,6 Verluste vermieden oder Gewinne verhindert hat.

**Simulation.** Gerechnet wird mit Minutenkursen: Kauf zum ask, Stops und Verkäufe auf dem bid, 0,075 % Gebühr je Seite (in BNB), plus Schlupf. Trend T und Volatilität S werden zu jedem Zeitpunkt nur aus damals verfügbaren Daten berechnet, ohne Blick in die Zukunft.

| Parameter                                         | Startwert | Erlaubter Bereich | Höchste Änderung je Lauf |
|---------------------------------------------------|-----------|-------------------|--------------------------|
| k_init                                            | 1,2       | 1,0 bis 1,6       | ± 0,1                    |
| Skalierung der Stufen k(g) (alle Stufen × Faktor) | 1,0       | 0,7 bis 1,3       | ± 0,1                    |
| breakeven_at_g                                    | 0,5 S     | 0,3 bis 1,0 S     | ± 0,1 S                  |
| time_stop_soft                                    | 18 h      | 12 bis 24 h       | ± 2 h                    |
| Trendsperre (T-Schwelle ohne Kauf)                | −0,6      | −0,8 bis −0,4     | ± 0,1                    |
| Bullenfalle: Überdehnungs-Schwelle x              | 2,0       | 1,5 bis 3,0       | ± 0,25                   |

Nicht automatisch rekalibriert werden r_base, alle Portfolio-Grenzen, Kill-Switch und RISK_OFF, weil sie das Verlustrisiko begrenzen und nicht auf Rendite optimiert werden sollen. Trendfenster, Gewichte und Volatilitäts-Halbwertszeit sind Strukturparameter. Sie werden quartalsweise von Hand überprüft.

**Ablauf je Lauf**

1.  Fenster festlegen: Signale der letzten 30 Tage, davon die jüngsten 7 Tage als Prüffenster.

2.  Auf den älteren 23 Tagen ein Raster aller erlaubten Kombinationen rechnen. Zielgröße: Summe der Nettoergebnisse abzüglich des halben maximalen Rückgangs.

3.  Nicht den besten Einzelpunkt wählen, sondern die Mitte des besten Plateaus, also den Median der besten 10 % Kombinationen. Das macht das Ergebnis unempfindlich gegenüber Zufallstreffern.

4.  Kandidat und laufende Einstellung auf dem Prüffenster vergleichen. Übernommen wird nur, wenn der Kandidat dort mindestens 10 % besser abschneidet und mindestens 60 Trades im Gesamtfenster vorliegen. Sonst bleibt die laufende Einstellung.

5.  Änderungen auf die Höchstwerte je Lauf begrenzen und die neue Einstellung mit Versionsnummer und Gültigkeitsbeginn speichern.

**Betrieb.** Die Rekalibrierung läuft wie der Kursabruf als eigener Prozess über cron und schreibt das Ergebnis in die Datenbank. CPMS lädt eine neue Einstellung beim nächsten Signal. Offene Positionen behalten die Einstellung, mit der sie eröffnet wurden, damit Stops nicht plötzlich springen. Scheitert ein Lauf, bleibt die alte Einstellung gültig und CPMS schlägt Alarm. Jeder Lauf protokolliert Trefferquote, mittleren Gewinn, mittleren Verlust und Ergebnis für alte und neue Einstellung.

**Anlaufphase.** Solange weniger als 60 Signale vorliegen, läuft CPMS mit den Startwerten. Liefern die Signalquellen historische Signale, kann die Rekalibrierung sofort beginnen (offene Frage 12).

**Benötigte Historie.** Der Backtest braucht Minutenkurse für das 30-Tage-Signalfenster. Hinzu kommen 30 Tage Vorlauf für den Volatilitätsmedian σ_ref des ältesten Signals und 36 Stunden Nachlauf für den harten Zeitstop. Das sind rund 62 Tage. Vorschlag: Minutenkurse dauerhaft aufbewahren, beim ersten Start 180 Tage Binance-Minutenkerzen nachladen, mindestens aber 90 Tage. 180 Tage erlauben auch die einmalige Prüfung der Startwerte. Bei 3 Coins sind das rund 1,6 Millionen Zeilen pro Jahr, für PostgreSQL unkritisch.

## Parameter und Startwerte

Alle Werte sind konfigurierbar und sollten vor dem Livebetrieb per Backtest auf mindestens 6 Monaten Stundenkursen geprüft werden.

| Parameter                                 | Bedeutung                                                      | Startwert                                                      |
|-------------------------------------------|----------------------------------------------------------------|----------------------------------------------------------------|
| trend_windows_h                           | Fenster für T                                                  | 12 / 48 / 168 h                                                |
| trend_weights                             | Gewichte der Fenster                                           | 0,45 / 0,35 / 0,20                                             |
| trend_smoothing_h                         | EMA auf BTC-Kurs vor der Trendrechnung                         | 3 h                                                            |
| trend_tanh_scale                          | Divisor in tanh(z / x)                                         | 2                                                              |
| vol_halflife_h                            | Halbwertszeit der Volatilität                                  | 24 h                                                           |
| vol_floor_factor                          | Untergrenze relativ zum 30-Tage-Median                         | 0,7                                                            |
| vol_horizon_h                             | Horizont für S                                                 | 12 h                                                           |
| r_base                                    | Risiko je Trade                                                | 0,5 % der Equity (25 USDC bei 5.000 USDC Startkapital)         |
| f_T                                       | Trendfaktor Größe                                              | 0 bei T ≤ −0,6, sonst 0,6 + 0,6 × T, begrenzt auf 0,25 bis 1,0 |
| cost_buffer c                             | Gebühren und Schlupf beim Ausstieg                             | 0,3 %                                                          |
| max_position_pct                          | Höchstgröße je Position                                        | 30 % der Equity als Bestand je Coin (Vorgabe)                  |
| m_T                                       | Trendmultiplikator Stop                                        | 1 + 0,2 × T                                                    |
| k_init                                    | Anfangsstop in S                                               | 1,2 (Backtest 1,0 bis 1,5)                                     |
| d_min / d_max                             | Grenzen des Anfangsstops                                       | 1,5 % / 8 %                                                    |
| k(g) Stufen                               | Abstand je Gewinnstufe                                         | 1,2 / 1,0 / 0,7 / 0,5 bei g \< 0,5 / 0,5–1 / 1–1,5 / ≥ 1,5     |
| breakeven_at_g                            | Break-even ab Gewinn                                           | 0,5 S                                                          |
| profit_lock_at / profit_lock_keep         | Gewinnsicherung ab Höchstgewinn / gehaltener Anteil            | 1 % / 50 %                                                     |
| topup_require_breakeven / topup_min_gap   | Nachkauf nur mit Stop auf Break-even / Mindestabstand zum bid  | ja / 0,3 %                                                     |
| breakeven_buffer                          | Aufschlag über Gebühren                                        | 0,1 %                                                          |
| time_stop_soft                            | Ausstieg, wenn g \< 0,5                                        | 18 h                                                           |
| time_stop_hard                            | Ausstieg unabhängig vom Gewinn                                 | 36 h                                                           |
| stop_confirm                              | Bestätigung der Auslösung                                      | keine, nur Plausibilitätsprüfung                               |
| risk_off_1h                               | BTC-Fall in 60 min                                             | 3 σ_BTC                                                        |
| risk_off_dd24                             | BTC unter 24-h-Hoch                                            | 2,5 σ_BTC × √24                                                |
| risk_off_min_h                            | Mindestdauer RISK_OFF                                          | 6 h                                                            |
| risk_off_stop                             | Stopabstand in RISK_OFF                                        | 0,4 S                                                          |
| max_open_risk_pct                         | Offenes Verlustrisiko gesamt                                   | 2 % der Equity                                                 |
| max_total_exposure_pct                    | Gesamt-Exposure                                                | 60 % + 30 % × T, 30 bis 80 %                                   |
| loss_streak / pause                       | Verlustserie und Pause                                         | 4 / 12 h                                                       |
| dd_reduce / dd_kill                       | Rückgang vom Equity-Hoch                                       | −8 % / −15 %                                                   |
| max_price_age                             | Höchstalter des Minutenkurses für Käufe und Stops              | 120 s (wie Fachkonzept)                                        |
| dust_limit                                | Mindestwert für Kauf, Nachkauf und verkaufbare Position        | max(Börsenminimum, 10 USDC)                                    |
| trap_overext_x                            | Bullenfalle: Überdehnung über 24-h-EMA in σ × √24              | 2,0; bei T \< −0,3: 1,5                                        |
| trap_breakout_window / trap_breakout_fail | Bullenfalle: Ausbruchsfenster und Rückfall unter das alte Hoch | 2 h / 0,3 S                                                    |
| trap_spike_sigma                          | Bullenfalle: Anstieg in 60 min ohne BTC                        | 2,5 σ                                                          |
| trap_spread_factor                        | Bullenfalle: Spread im Verhältnis zum 24-h-Median              | 3                                                              |

## Offene Fragen und Annahmen

Die Fragen 1 bis 5 sind geklärt. Am dringendsten ist jetzt Frage 11, weil Renditeziel und Stopabstände zusammenpassen müssen.

| Nr. | Frage                                                                                                                                                                                                                                               | Annahme in diesem Dokument                                                                                         |
|-----|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------|
| 1   | Woher und in welchem Intervall kommen die Kurse?                                                                                                                                                                                                    | Geklärt: jede Minute bid und ask gegen USDC von Binance, per cron-Prozess in PostgreSQL                            |
| 2   | Abweichung zwischen Coinbase-Kurs und Binance-Füllpreis                                                                                                                                                                                             | Geklärt: entfällt, Kurse kommen von Binance                                                                        |
| 3   | Wie groß ist die Equity zum Start, und passt ein Risiko von 0,5 % je Trade?                                                                                                                                                                         | Geklärt: 5.000 USDC Startkapital. Annahme: 0,5 % Risiko je Trade (25 USDC)                                         |
| 4   | Soll RISK_OFF offene Positionen sofort verkaufen oder nur die Stops eng ziehen?                                                                                                                                                                     | Geklärt: nur Stops eng ziehen (0,4 S), kein Sofortverkauf                                                          |
| 5   | Soll CPMS im starken Abwärtstrend (T ≤ −0,6) noch mit einem Viertel kaufen oder gar nicht?                                                                                                                                                          | Geklärt: keine neuen Positionen bei T ≤ −0,6                                                                       |
| 6   | Soll zusätzlich zum BTC-Trend der eigene Trend des Coins die Größe beeinflussen?                                                                                                                                                                    | nein, nur BTC                                                                                                      |
| 7   | Passen die Zeitstops 18 h (ohne Fortschritt) und 36 h (hart)? Liefern Signalquellen eigene Kursziele oder Ausstiege?                                                                                                                                | ja; keine Kursziele von außen                                                                                      |
| 8   | Darf max_order_usdc aus dem Fachkonzept zur technischen Obergrenze werden, damit die trendabhängige Größe wirkt?                                                                                                                                    | ja, Steuerung über max_position_pct                                                                                |
| 9   | Wie viel Historie lädt der Abrufprozess beim ersten Start nach? Benötigt werden mindestens 90 Tage Minutenwerte für Rekalibrierung und Vorlauf, empfohlen 180 Tage für die Prüfung der Startwerte.                                                  | 180 Tage Binance-Minutenkerzen (nur Kurse, kein bid und ask; Spread wird angenähert), danach dauerhaft aufbewahren |
| 10  | Stop sofort beim ersten Kurs unter dem Stop auslösen oder mit Bestätigung durch einen zweiten Kurs?                                                                                                                                                 | sofort beim ersten plausiblen Minutenkurs                                                                          |
| 11  | Gelten die 30 bis 300 bps netto je Trade? Dann braucht das System eine Trefferquote von etwa 65 bis 80 % (Abschnitt Renditeziel). Ist zusätzlich eine feste Gewinnmitnahme gewünscht, z. B. bei 300 bps?                                            | ja je Trade; keine feste Gewinnmitnahme, der enge Trailing-Stop sichert ab 0,5 S                                   |
| 12  | Können die Signalquellen ihre Signale der letzten Wochen nachliefern? Dann kann die Rekalibrierung sofort starten statt nach etwa 2 bis 3 Wochen Betrieb.                                                                                           | nein, Start mit festen Startwerten bis 60 Signale vorliegen                                                        |
| 13  | Wer füllt BNB nach, wenn der Bestand unter 10 USDC Gegenwert fällt: ein Mensch oder CPMS automatisch per Kauf über CEXE?                                                                                                                            | Geklärt: Rainer kauft selbst nach, CPMS gibt nur einen Hinweis                                                     |
| 14  | Welche Grenzen gelten fürs Aufstocken?                                                                                                                                                                                                              | Geklärt: erlaubt bis 30 % der Equity als Bestand je Coin, mit Dust-Limit. Annahme: Zeitstops ab letztem Nachkauf   |
| 15  | Soll CPMS bei einem Verdacht auf Bullenfalle das Signal nur verwerfen, oder 15 Minuten warten und kaufen, wenn der Kurs sich hält? Warten filtert besser, verteuert aber den Einstieg und braucht eine Ausnahme vom Höchstalter des Signals (60 s). | Geklärt: nur verwerfen, kein Warten                                                                                |

**Weitere Annahmen:** Gebühr 0,075 % je Seite, also Binance-Standard 0,1 % mit 25 % Rabatt durch Zahlung in BNB. VIP-Stufen oder Aktionen für USDC-Paare können darunter liegen. Eine Position je Coin mit Aufstocken, SHORT löst vollständig auf. Die Volatilitäts-Größenordnungen sind Erfahrungswerte und werden aus der eigenen Historie ersetzt.
