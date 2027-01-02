-- Rollback da migração returns_film_default_payment_20270102.sql
BEGIN;
ALTER TABLE customer_returns
  DROP CONSTRAINT IF EXISTS customer_returns_difference_payment_check;
ALTER TABLE customer_returns
  DROP COLUMN IF EXISTS difference_payment_confirmed_by,
  DROP COLUMN IF EXISTS difference_payment_confirmed_at,
  DROP COLUMN IF EXISTS difference_payment_method;
ALTER TABLE panel_return_settings
  DROP CONSTRAINT IF EXISTS panel_return_settings_screen_film_charge_default_check;
ALTER TABLE panel_return_settings
  DROP COLUMN IF EXISTS screen_film_charge_default;
COMMIT;
