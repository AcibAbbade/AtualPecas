-- WA4 Fase 1 - aliases de cliente e sessoes do assistente de verificacao
CREATE TABLE IF NOT EXISTS public.contact_aliases (
  id bigserial PRIMARY KEY,
  contact_id uuid NOT NULL REFERENCES public.contacts(id) ON DELETE CASCADE,
  kind text NOT NULL CHECK (kind IN ('nome','comercial','telefone')),
  value text NOT NULL,
  normalized text NOT NULL,
  source text NOT NULL DEFAULT 'wa4',
  created_by text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (contact_id, kind, normalized)
);
CREATE INDEX IF NOT EXISTS idx_contact_aliases_lookup
  ON public.contact_aliases (kind, normalized);
CREATE INDEX IF NOT EXISTS idx_contact_aliases_contact
  ON public.contact_aliases (contact_id);

CREATE TABLE IF NOT EXISTS public.wa4_assistant_sessions (
  id bigserial PRIMARY KEY,
  sender text NOT NULL,
  queue_id bigint REFERENCES public.print_agent_queue(id) ON DELETE SET NULL,
  order_id uuid REFERENCES public.customer_orders(id) ON DELETE SET NULL,
  reported_name text NOT NULL,
  reported_phone text,
  customer_id uuid REFERENCES public.contacts(id) ON DELETE SET NULL,
  stage text NOT NULL CHECK (stage IN ('confirm_client','not_found','ambiguous','awaiting_phone','awaiting_name','resolved','dismissed')),
  candidate_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  attempts integer NOT NULL DEFAULT 0,
  expires_at timestamptz NOT NULL,
  last_prompt text,
  last_reply text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_wa4_assistant_sessions_sender_active
  ON public.wa4_assistant_sessions (sender, id DESC)
  WHERE stage NOT IN ('resolved','dismissed');
CREATE INDEX IF NOT EXISTS idx_wa4_assistant_sessions_order
  ON public.wa4_assistant_sessions (order_id);

-- Respostas processadas pelo assistente (evita reprocessar a mesma mensagem WAHA)
CREATE TABLE IF NOT EXISTS public.wa4_assistant_messages (
  message_id text PRIMARY KEY,
  sender text NOT NULL,
  session_id bigint REFERENCES public.wa4_assistant_sessions(id) ON DELETE SET NULL,
  reply_text text,
  handled_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_wa4_assistant_messages_sender
  ON public.wa4_assistant_messages (sender, handled_at DESC);

-- Fila persistente de mensagens do assistente para o WhatsApp 4
CREATE TABLE IF NOT EXISTS public.wa4_assistant_outbox (
  id bigserial PRIMARY KEY,
  session_id bigint REFERENCES public.wa4_assistant_sessions(id) ON DELETE SET NULL,
  sender text NOT NULL,
  chat_id text NOT NULL,
  text text NOT NULL,
  status text NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','sending','sent','failed','cancelled')),
  attempts integer NOT NULL DEFAULT 0,
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  sent_at timestamptz
);
CREATE INDEX IF NOT EXISTS idx_wa4_assistant_outbox_pending
  ON public.wa4_assistant_outbox (status, id)
  WHERE status IN ('pending','sending');

-- Garante um único cliente técnico oculto do WA4
CREATE UNIQUE INDEX IF NOT EXISTS uq_contacts_wa4_technical_customer
  ON public.contacts ((metadata->>'wa4_technical_customer'))
  WHERE COALESCE(metadata->>'wa4_technical_customer','false')='true';
