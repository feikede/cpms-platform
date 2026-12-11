-- 002: Einheiten von r_unit und sigma_bar korrigiert (Fehler aus v0.1.0)
--
-- Bisher stand in r_unit das Risiko der GANZEN Position in USDC (Menge x (E - Stop)) und in sigma_bar
-- die 12-h-Bewegung S. Laut CPOS-API ist r_unit das Risiko JE STUECK in USDC und sigma_bar die
-- Standardabweichung der Log-Renditen je Bar (hier 1 Minute), dimensionslos.
--
-- Neu:  r_unit  = E - Anfangsstop            (USDC je Stueck)
--       r_usdc  = Menge x r_unit             (USDC, Basis fuer R-Vielfache)
--       s_entry = S beim Einstieg            (Anteil, typische Bewegung ueber 12 h)
--       sigma_bar = s_entry / sqrt(12 * 60)  (Anteil je 1-Minuten-Bar)

ALTER TABLE positions ADD COLUMN IF NOT EXISTS r_usdc  numeric NOT NULL DEFAULT 0;
ALTER TABLE positions ADD COLUMN IF NOT EXISTS s_entry numeric;

UPDATE positions SET
    r_usdc    = r_unit,
    s_entry   = sigma_bar,
    sigma_bar = CASE WHEN sigma_bar IS NULL THEN NULL ELSE sigma_bar / sqrt(720::numeric) END,
    r_unit    = CASE
                  WHEN avg_entry_price IS NOT NULL AND initial_stop_price IS NOT NULL
                       AND avg_entry_price > initial_stop_price THEN avg_entry_price - initial_stop_price
                  WHEN qty > 0 THEN r_unit / qty
                  ELSE 0
                END;

COMMENT ON COLUMN positions.r_unit    IS 'Risiko je Stueck bis zum Anfangsstop in USDC (E - Stop0)';
COMMENT ON COLUMN positions.r_usdc    IS 'Risiko der Position bis zum Anfangsstop in USDC (Menge x r_unit)';
COMMENT ON COLUMN positions.s_entry   IS 'S beim Einstieg: typische Bewegung ueber 12 h, Anteil';
COMMENT ON COLUMN positions.sigma_bar IS 'Volatilitaet je 1-Minuten-Bar beim Einstieg, Anteil (S / sqrt(720))';
