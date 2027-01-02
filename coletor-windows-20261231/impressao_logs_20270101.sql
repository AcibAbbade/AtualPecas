-- Logs estruturados de impressão (Atual Peças) - 01/01/2027
-- Aditivo e reversível: apenas cria tabela/índices e não altera dados existentes.
CREATE TABLE IF NOT EXISTS public.print_agent_print_logs (
    id bigserial PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    source_key text UNIQUE,
    event_type text NOT NULL,
    event_label text,
    status text,
    queue_id bigint,
    order_id uuid,
    order_number bigint,
    order_status text,
    customer_id uuid,
    customer_name text,
    customer_phone text,
    customer_found boolean NOT NULL DEFAULT false,
    operator_acted boolean NOT NULL DEFAULT false,
    operator_updated boolean NOT NULL DEFAULT false,
    printed boolean NOT NULL DEFAULT false,
    actor text,
    device_id text,
    station_label text,
    printer_name text,
    printer_port text,
    printer_kind text,
    printer_host text,
    print_mode text,
    printer_hardware_id text,
    agent_version text,
    copies integer,
    job_id bigint,
    channel text,
    sale_origin text,
    message_id text,
    sender text,
    total_items integer,
    total_amount numeric(12,2),
    duration_ms integer,
    details jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_print_logs_created_at ON public.print_agent_print_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_print_logs_queue_id ON public.print_agent_print_logs (queue_id);
CREATE INDEX IF NOT EXISTS idx_print_logs_order_id ON public.print_agent_print_logs (order_id);
CREATE INDEX IF NOT EXISTS idx_print_logs_event_type ON public.print_agent_print_logs (event_type);
CREATE INDEX IF NOT EXISTS idx_print_logs_status ON public.print_agent_print_logs (status);
CREATE INDEX IF NOT EXISTS idx_print_logs_order_number ON public.print_agent_print_logs (order_number);
CREATE INDEX IF NOT EXISTS idx_print_logs_printed ON public.print_agent_print_logs (printed);

COMMENT ON TABLE public.print_agent_print_logs IS 'Logs estruturados de impressão (pedido, cliente, operador, impressora, estação, vias, job, status, diagnóstico) com retenção configurável.';
