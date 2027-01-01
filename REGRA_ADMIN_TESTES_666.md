# Número Admin de Testes (final 666) — pedido real, estoque e cancelamento com estorno

**Data:** 31/12/2026  
**Número admin:** `5512988974666` (final **666**)  
**Escopo:** WhatsApp 4, pedido, estoque, cupom e botão de cancelamento no painel.

## Regra
- O número **5512988974666** é o **Admin de Testes**. Mensagens dele no WhatsApp 4 **não** entram mais como treino sem efeito comercial (`wa4_training_since_v1` foi limpo para `{}`).
- Mensagem válida de pedido desse número segue o fluxo real:
  1. cria pedido `source='whatsapp'` com `metadata.admin_test=true` e `metadata.admin_test_sender='5512988974666'`;
  2. confirma pagamento (`nao_informado` por padrão; respeita `pix`/`dinheiro` declarado);
  3. **baixa o estoque uma única vez** (`order_stock_outflow`, `paid_print_stock_applied=true`);
  4. prepara cupom e o agente Windows imprime as 2 vias automaticamente;
  5. aparece no painel **Agente de impressão → Pedidos e cupons** com o botão **“Cancelar teste (estornar estoque)”**.
- O botão chama `POST /api/print-agent/queue/{queue_id}/cancel-admin-test` (somente administrador; somente pedido com `admin_test=true` cuja mensagem veio do 666):
  - devolve ao estoque exatamente as quantidades de `order_stock_outflow` do pedido (lock `FOR UPDATE` no produto);
  - grava `audit_events` `order_stock_reversal` por produto e `admin_test_order_cancelled`;
  - marca pedido e itens como `cancelado`, `metadata.stock_reversed=true`, `cancelled_admin_test=true`;
  - marca `payload_snapshot.native_state='cancelled'` e o pedido cancelado deixa de ser retirado por `/native/next`;
  - não altera o checkout (trigger de imutabilidade WA4 permanece intacto);
  - é idempotente: segunda chamada em pedido já cancelado/estornado não devolve estoque novamente.
- O endpoint `/printer/training-sender` rejeita o número 666 (não pode voltar a ser “somente testes” por engano).
- O número de teste técnico `5512991151732` (env `WA4_TEST_SENDERS`) continua como treino sem efeito comercial.
- Mensagens de conversa/fora do formato continuam em conferência; não movem estoque.

## Implementação (código)
- `ADMIN_TEST_SENDER = "5512988974666"` e `_is_admin_test_sender()` em `print_agent.py`.
- `_sync_pages`: remove `ADMIN_TEST_SENDER` de `tests` (mesmo que exista em simulações), garantindo o fluxo real do admin.
- `_register_text_order`: `_mark_admin_test_order()` marca `admin_test`/`admin_test_sender` no pedido.
- `_guard_list`: a checagem de lista repetida ignora mensagens de treino (`wa4_review=_TEST_REVIEW`), permitindo reenviar o mesmo teste que antes caiu como treino.
- `_cancel_admin_test_order()` + rota `POST /queue/{queue_id}/cancel-admin-test`.
- `static/print-agent.js`: campos `order_status`/`admin_test_order` na fila e botão “Cancelar teste (estornar estoque)”; atualizar a página com Ctrl+F5.

## Teste realizado (transação com rollback)
- Remetente 666 reconhecido (fora de `tests`/simulações); pedido criado com `admin_test=true`, pago, estoque `20 → 19`, cupom `native_eligible=true`;
- cancelamento: estoque `19 → 20`, pedido/itens `cancelado`, `stock_reversed=true`, 1 `order_stock_reversal`, 1 `admin_test_order_cancelled`, snapshot `native_state=cancelled`;
- rollback confirmado: máximo de pedido continua 185, zero pedidos `admin_test`, zero linhas de teste na fila, estoque 20.

## Backup e rollback
- Backup antes da mudança: `/home/backups/atualpecas/admin-test-666-20261231/` (`tables.sql` 40 MB das tabelas envolvidas, `print_agent.py.before`, `print-agent.js.before`, `wa4_training_since_before.txt` = `{"5512988974666": 1797447673}`).
- Rollback do código: restaurar `print_agent.py.before`/`print-agent.js.before` no container do painel e reiniciar.
- Rollback da configuração de treino: `UPDATE app_settings SET valor='{"5512988974666": 1797447673}' WHERE chave='wa4_training_since_v1';` (não recomendado — voltaria o 666 para treino sem estoque).
- Dump `tables.sql` disponível para restauração completa das tabelas envolvidas, se necessário.


## Ajustes após teste real (31/12/2026)
- O parser aceita variações do cabeçalho de lista geradas no teste (`... do CLIENTE recebido e organizado:` e uma linha `Pedido` antes do cabeçalho), normalizando para `Pedido do CLIENTE recebido e organizado:`.
- A conferência de catálogo para pedido WA4 pago passou a aceitar `availability_label` com maiúsculas/minúsculas (`DISPONÍVEL`/`Disponível`) e também vazio/NULL, mantendo a exigência de produto ativo e preço atual correspondente.
- Cópias repetidas da mesma mensagem: a checagem de lista repetida ignora mensagens de treino (`TESTE WA4`) e duplicatas já marcadas (`Duplicata processada nesta execução`). No teste, ids 127/129/130 foram marcados como duplicata e apenas a id 131 virou pedido.
- Pedido real de teste processado: **pedido 193** (cliente Eduardo Teodoro, 3 itens, total R$ 125,00), `metadata.admin_test=true`, `paid_print_stock_applied=true`, baixa de estoque registrada (2 produtos com saldo e 1 produto sem saldo contado ficou -1, estornável pelo cancelamento) e cupom impresso em 2 vias (`native_state=spooled`, `native_print_spooled`).
- No painel (Ctrl+F5 → Agente de impressão → Pedidos e cupons), o pedido 193 mostra **Cancelar teste (estornar estoque)**; ao cancelar, o estoque volta (produtos com saldo restaurados e o de saldo -1 volta a 0), pedido/itens ficam `cancelado`, `stock_reversed=true`, snapshot `cancelled`.


## Repetição de testes, parser e velocidade (v20261231.14 — 31/12/2026)
- Para o **admin 666**, a proteção de “lista repetida” é ignorada (`_guard_list allow_repeat=True`): cada nova mensagem (novo `message_id`) do mesmo pedido gera um novo pedido/estoque, cancelável individualmente. Para vendedoras normais a proteção de duplicidade continua ativa.
- Parser aceita cabeçalhos variantes com `... do CLIENTE recebido e organizado:` e linha `Pedido` isolada antes do cabeçalho; a conferência de catálogo aceita `availability_label` maiúsculo/minúsculo (`DISPONÍVEL`/`Disponível`) e `NULL`.
- Mensagens reais processadas no teste: **pedido 193** (id 131) e **pedido 194** (id 134, reenvio idêntico permitido para admin), ambos `admin_test=true`, `paid_print_stock_applied=true`, cupom em 2 vias `spooled`; ids 127/129/130 marcadas como duplicata; id 124 ficou como treino antigo.
- **Velocidade:** `orders_only_loop` do painel passou a dormir 0,5 s quando conectado; agente Windows v20261231.14 faz polling rápido de `/native/next` (~0,4 s) enquanto é o coletor ativo (inventário a cada ~1,5–2 s) e reduz a espera pós-escrita serial para 0,5 s. Resultado esperado: detecção da mensagem + impressão em poucos segundos, sem intervenção.
- Estoque após 193 e 194 (não cancelados): Tela Motorola Moto E13 15→13, Tela Samsung A21s 13→11, Cabo USB tipo C 3M 0→-2; cada cancelamento devolve as quantidades do respectivo pedido (15/13/0 ao cancelar ambos).


## Fechamento da auditoria (v20261231.14)
- Pedido **195** (id 135, Eduardo Teodoro, R$ 125,00) foi recebido automaticamente do 666, criado como pago/admin_test, com baixa de estoque e cupom impresso em 2 vias; registro do pedido → `native_print_spooled` em ~2,6 s.
- Aba WhatsApp 4 removida da tela de configurações; fila mostra status do coletor automático; duplicatas de teste não aparecem mais na fila/pendências; `_test_senders` corrigido; agente v20261231.14 ignora erros transitórios 502/503/504 no diagnóstico.
- Ver `AUDITORIA_COLETOR_WA4_20261231.md`.

## Nota 01/01/2027 — cancelamento geral vs. cancelamento do teste 666
- O cancelamento geral de pedido no painel (`PATCH /api/orders/{id}/status` com `status='cancelado'`) agora exige a mesma **senha do Financeiro**, validada no servidor; pedidos pagos continuam pelo fluxo de devolução. Ver `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md`.
- O botão **Cancelar teste (estornar estoque)** do admin 666 continua usando o endpoint próprio `POST /api/print-agent/queue/{queue_id}/cancel-admin-test` com reversão de estoque, sem alterar esta regra.
- Agente Windows atualizado para **v20261231.15** (melhorias preventivas em `MELHORIAS_PREVENTIVAS_20270101.md`).
