-- Numeração de pedidos com 5 dígitos aleatórios (10000..99999), nunca sequencial.
-- Pedidos históricos permanecem com seus números já impressos.

BEGIN;

-- Registro único de todos os números de 5 dígitos já reservados/atribuídos.
-- O INSERT ... ON CONFLICT DO NOTHING garante exclusividade sob concorrência.
CREATE TABLE IF NOT EXISTS public.customer_order_number_ledger (
  order_number bigint PRIMARY KEY
    CHECK (order_number BETWEEN 10000 AND 99999),
  created_at timestamptz NOT NULL DEFAULT now()
);

-- Semeia o ledger com números de 5 dígitos que já existam (histórico/legado).
INSERT INTO public.customer_order_number_ledger(order_number)
SELECT order_number FROM public.customer_orders
WHERE order_number BETWEEN 10000 AND 99999
ON CONFLICT (order_number) DO NOTHING;

INSERT INTO public.customer_order_number_ledger(order_number)
SELECT order_number FROM public.customer_order_number_reservations
WHERE order_number BETWEEN 10000 AND 99999
ON CONFLICT (order_number) DO NOTHING;

CREATE OR REPLACE FUNCTION public.next_customer_order_number_5digits()
RETURNS bigint
LANGUAGE plpgsql
VOLATILE
AS $$
DECLARE
  candidate bigint;
  start_number bigint;
  attempt integer;
BEGIN
  -- Tenta aleatoriamente primeiro; o ledger resolve corrida entre transações.
  FOR attempt IN 1..200 LOOP
    candidate := 10000 + floor(random() * 90000)::bigint;
    INSERT INTO public.customer_order_number_ledger(order_number)
    VALUES (candidate)
    ON CONFLICT (order_number) DO NOTHING;
    IF FOUND THEN
      RETURN candidate;
    END IF;
  END LOOP;

  -- Varredura completa a partir de um ponto aleatório, apenas se quase esgotado.
  start_number := 10000 + floor(random() * 90000)::bigint;
  FOR attempt IN 0..89999 LOOP
    candidate := 10000 + (((start_number - 10000) + attempt) % 90000);
    INSERT INTO public.customer_order_number_ledger(order_number)
    VALUES (candidate)
    ON CONFLICT (order_number) DO NOTHING;
    IF FOUND THEN
      RETURN candidate;
    END IF;
  END LOOP;

  RAISE EXCEPTION 'Sem números de pedido de 5 dígitos disponíveis';
END;
$$;

-- A partir daqui, qualquer INSERT sem order_number também recebe 5 dígitos.
ALTER TABLE public.customer_orders
  ALTER COLUMN order_number DROP IDENTITY IF EXISTS;
ALTER TABLE public.customer_orders
  ALTER COLUMN order_number SET DEFAULT public.next_customer_order_number_5digits();

COMMIT;
