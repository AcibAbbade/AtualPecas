# Regra WhatsApp 4 — Mensagem de vendedora = pagamento recebido + baixa de estoque

**Data:** 31/12/2026  
**Escopo:** coletor WhatsApp 4 (`atual-04`), pedidos criados a partir de mensagens de vendedoras autorizadas, estoque e cupom.

## Regra de negócio
Quando uma **vendedora autorizada** (número em `app_settings.print_agent_settings.senders`) envia no WhatsApp 4 uma mensagem válida de pedido, o sistema entende que **o pagamento já foi recebido** e deve, automaticamente e em uma única transação:

1. criar/localizar o pedido do cliente (`source='whatsapp'`), usando a mensagem da fila (`print_agent_queue`);
2. registrar o checkout como pago (`payment_method = nao_informado` por padrão — o cupom mostra `Pago - meio nao informado` — ou `pix`/`dinheiro` se a mensagem declarar `Pagamento confirmado: ...`);
3. **baixar o estoque físico uma única vez** (`_stage_whatsapp_stock`), gravando `audit_events` `order_stock_outflow` e marcando `customer_orders.metadata.paid_print_stock_applied=true`;
4. confirmar o pedido (`status='pronto'`, `customer_order_events` `pagamento_confirmado`, `audit_events` `order_payment_confirmed`);
5. preparar o cupom (`payload_snapshot` com `native_eligible=true`); o agente Windows designado no painel retira e imprime as **2 vias** automaticamente.

## Formato aceito
- Cabeçalho: `Pedido NOME DO CLIENTE:` (também é reconhecido o formato de lista `Pedido do NOME recebido e organizado:` gerado pelo fluxo de lista).
- Itens: uma linha por item no formato `quantidade; descrição; valor` (ex.: `1; Falante de música M52; 20,00`) ou lista com marcador `- 1 Descrição — R$ valor`.
- Linhas opcionais: `Origem: whatsapp|presencial`, `Telefone: ...`, `Pagamento confirmado`, `Pagamento confirmado: pix|dinheiro`.
- O cliente precisa existir de forma única no cadastro (`contacts`, tipo `cliente`) e o produto precisa ser resolvido de forma única no catálogo ativo/disponível, com o preço atual correspondente. Caso contrário, **nada é baixado** e a mensagem vai para conferência (`Conferir lista` / `Conferir cliente, itens, preço ou vínculo`).
- Mensagens de conversa (sem o formato de pedido), mídia e mensagens de números de teste **não** geram pedido nem baixa de estoque; ficam em conferência/teste.
- Proteções mantidas: deduplicação por `message_id`, bloqueio de lista repetida (`_guard_list`: mesmo cliente + mesmos itens/valores), validação de estoque/preço/cliente, idempotência da baixa (`paid_print_stock_applied=true` impede segunda baixa) e rollback integral em erro.

## Implementação
- `print_agent.py` (`_sync_pages`): para remetente em `print_agent_settings.senders` (vendedora autorizada; exclui testes), mensagem nova com cabeçalho de pedido é tratada como confiável: define `wa4_key_hash` a partir da chave da mensagem, `proof=(queue_id, sender, message_id)` e, se a mensagem não declarar meio de pagamento, `selected_payment='nao_informado'`. Pedidos numerados existentes seguem as regras do checkout já cadastrado.
- Trigger PostgreSQL `public.wa4_guard_payment()` (tabela `customer_order_checkouts`, BEFORE INSERT/UPDATE):
  - mantém a imutabilidade de checkout WA4;
  - aceita `payment_method='nao_informado'` quando o remetente está em `print_agent_settings.senders`, a mensagem é `wa4_intake=true`, `wa4_review IS NULL`, tem `wa4_key_hash = sha256(sufixo da chave do message_id)` e timestamp <= agora;
  - mantém ainda o caminho antigo de prova de continuidade (`wa4_sender_start` + cursor) quando aplicável.
  - SQL versionado em `coletor-windows-20261231/wa4_guard_payment_trusted_seller.sql`.
- Remetentes **não** autorizados, testes e bots não são tratados como vendedoras confiáveis.

## Backup, teste e rollback
- Backup antes da mudança: `/home/backups/atualpecas/wa4-auto-paid-20261231/`
  - `tables.sql` (dump das tabelas envolvidas: products, contacts, customer_orders, customer_order_items, customer_order_checkouts, customer_order_events, customer_order_sellers, customer_order_stock_reservations, print_agent_queue, print_agent_queue_events, print_agent_printer_lease, audit_events, app_settings);
  - `print_agent.py.before` (código do painel antes da regra);
  - `wa4_guard_payment.before.sql` (função original do trigger).
- Teste realizado dentro de transação com **rollback**: vendedora autorizada `5512976044677`, cliente `Consumidor Balcão WA4`, produto `Câmera traseira IP 15 pro max`, pedido criado `pronto`, `paid_print_stock_applied=true`, checkout `nao_informado`, estoque `20 → 19`, `order_stock_outflow=1`, `order_payment_confirmed=1`, `payload_snapshot.native_eligible=true`. Rollback confirmado: máximo de pedido continua 185, zero linhas de teste em `customer_orders`/`print_agent_queue`, estoque voltou a 20.
- Rollback do código: restaurar `print_agent.py.before` no container do painel e reiniciar o painel (health 200). Rollback do trigger: reaplicar `wa4_guard_payment.before.sql` no banco. O dump `tables.sql` existe para restauração completa das tabelas envolvidas, se necessário.
- Observação: mensagens antigas já na fila em conferência **não** são reprocessadas retroativamente por esta regra; somente mensagens novas recebidas após a publicação.
