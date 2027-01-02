-- Devoluções/trocas de telas: valor padrão da película e pagamento da diferença na troca.
-- Aplicar somente na stack atual-pecas-basic (banco atual_pecas_bd).
BEGIN;

ALTER TABLE panel_return_settings
  ADD COLUMN IF NOT EXISTS screen_film_charge_default numeric(14,2) NOT NULL DEFAULT 0;
ALTER TABLE panel_return_settings
  DROP CONSTRAINT IF EXISTS panel_return_settings_screen_film_charge_default_check;
ALTER TABLE panel_return_settings
  ADD CONSTRAINT panel_return_settings_screen_film_charge_default_check
  CHECK (screen_film_charge_default >= 0);

-- Preserva o último valor confirmado no histórico (1,50 no momento da migração)
-- para que a próxima devolução já venha preenchida, sem valor fixo no código.
UPDATE panel_return_settings s
SET screen_film_charge_default = COALESCE((
    SELECT round(r.film_charge_snapshot / NULLIF(r.quantity, 0), 2)
      FROM customer_returns r
     WHERE r.screen_film_required = TRUE
       AND r.screen_film_returned = FALSE
       AND r.film_charge_snapshot > 0
       AND r.quantity > 0
     ORDER BY r.created_at DESC, r.return_number DESC
     LIMIT 1
), s.screen_film_charge_default)
WHERE s.singleton = TRUE
  AND s.screen_film_charge_default = 0;

ALTER TABLE customer_returns
  ADD COLUMN IF NOT EXISTS difference_payment_method text,
  ADD COLUMN IF NOT EXISTS difference_payment_confirmed_at timestamp with time zone,
  ADD COLUMN IF NOT EXISTS difference_payment_confirmed_by text;

ALTER TABLE customer_returns
  DROP CONSTRAINT IF EXISTS customer_returns_difference_payment_check;
ALTER TABLE customer_returns
  ADD CONSTRAINT customer_returns_difference_payment_check CHECK (
    (difference_payment_method IS NULL
      AND difference_payment_confirmed_at IS NULL
      AND difference_payment_confirmed_by IS NULL)
    OR (
      return_type = 'troca'
      AND financial_difference_snapshot > 0
      AND difference_payment_method IN ('pix', 'dinheiro', 'cartao')
      AND difference_payment_confirmed_at IS NOT NULL
      AND length(btrim(COALESCE(difference_payment_confirmed_by, ''))) > 0
    )
  );

COMMIT;
