-- Atual Peças — coletor WhatsApp 4: opções clicáveis do assistente (02/01/2027)
-- Migração aditiva e idempotente; escopo somente banco da stack atual-pecas-basic.
-- Backup anterior: /home/backups/atualpecas/wa4-assistente-opcoes-20270102/

BEGIN;

ALTER TABLE public.wa4_assistant_outbox
    ADD COLUMN IF NOT EXISTS message_kind text NOT NULL DEFAULT 'text',
    ADD COLUMN IF NOT EXISTS list_payload jsonb;

COMMENT ON COLUMN public.wa4_assistant_outbox.message_kind IS
    'text = /api/sendText; list = /api/sendList (opções clicáveis)';
COMMENT ON COLUMN public.wa4_assistant_outbox.list_payload IS
    'Payload WAHA de /api/sendList (campo message com title/description/button/sections)';

-- Permite apenas a correção do meio de pagamento respondida nas opções
-- clicáveis do assistente (nao_informado -> pix/dinheiro), mantendo imutáveis
-- pedido, fila, total e os demais campos do checkout WA4.
CREATE OR REPLACE FUNCTION public.wa4_guard_payment()
 RETURNS trigger
 LANGUAGE plpgsql
 SET search_path TO 'pg_catalog'
AS $function$
BEGIN
 IF TG_OP='UPDATE' AND (OLD.wa4_queue_id IS NOT NULL OR NEW.wa4_queue_id IS NOT NULL) THEN
  IF ROW(OLD.wa4_queue_id,OLD.order_id,OLD.payment_method,OLD.total_paid) IS DISTINCT FROM
     ROW(NEW.wa4_queue_id,NEW.order_id,NEW.payment_method,NEW.total_paid) THEN
   IF NOT (
     OLD.wa4_queue_id=NEW.wa4_queue_id
     AND OLD.order_id=NEW.order_id
     AND OLD.total_paid=NEW.total_paid
     AND OLD.payment_method='nao_informado'
     AND NEW.payment_method IN ('pix','dinheiro')
     AND EXISTS (
       SELECT 1 FROM public.customer_orders o
       WHERE o.id=NEW.order_id
         AND o.metadata->>'wa4_payment_pending'='false'
         AND o.metadata->>'wa4_payment_question_answered'='true'
         AND o.metadata->>'wa4_payment_choice'=NEW.payment_method
     )
   ) THEN
    RAISE EXCEPTION 'immutable WA4 payment';
   END IF;
  END IF;
 END IF;
 IF TG_OP='INSERT' AND NEW.wa4_queue_id IS NOT NULL THEN
  PERFORM 1 FROM public.print_agent_queue q WHERE q.id=NEW.wa4_queue_id AND q.order_id=NEW.order_id
   AND q.wa4_intake IS TRUE AND q.wa4_review IS NULL AND q.message_text IS NOT NULL
   AND (NEW.payment_method<>'nao_informado' OR (q.wa4_key_hash IS NOT NULL AND (
     EXISTS (
       SELECT 1 FROM public.wa4_sender_start b
       JOIN public.print_agent_receiver_sync_state c USING(sender)
       JOIN public.app_settings cfg ON cfg.chave='print_agent_settings'
       JOIN public.app_settings rx ON rx.chave='print_agent_receiver'
       WHERE b.sender=q.sender AND rx.valor=b.receiver
        AND (cfg.valor::jsonb->'senders') ? q.sender
        AND b.cursor_revision=c.xmin::text AND b.cursor_updated_at=c.updated_at
        AND b.watermark=c.last_timestamp AND c.scan_offset=0 AND c.scan_until IS NULL AND c.scan_since IS NULL
        AND q.message_occurred_at>to_timestamp(greatest(b.start_epoch,b.watermark))
        AND q.message_occurred_at<=clock_timestamp()
        AND q.wa4_key_hash=sha256(convert_to(substring(q.message_id from '_([A-Za-z0-9]{12,160})$'),'UTF8'))
     )
     OR (
       EXISTS (SELECT 1 FROM public.app_settings cfg WHERE cfg.chave='print_agent_settings'
               AND (cfg.valor::jsonb->'senders') ? q.sender)
       AND q.message_occurred_at IS NOT NULL AND q.message_occurred_at <= clock_timestamp()
       AND q.wa4_key_hash=sha256(convert_to(substring(q.message_id from '_([A-Za-z0-9]{12,160})$'),'UTF8'))
     )
   ))) FOR SHARE;
  IF NOT FOUND THEN RAISE EXCEPTION 'missing WA4 sender continuity'; END IF;
 END IF;
 RETURN NEW;
END $function$;

COMMIT;
