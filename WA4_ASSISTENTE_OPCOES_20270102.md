# Coletor WhatsApp 4 — pagamento já realizado, palavras de pagamento e opções clicáveis (02/01/2027)

**Escopo:** stack `atual-pecas-basic` — painel (`atual-pecas-basic-panel-primary-1`), banco (`atual-pecas-basic-bd-1`) e chamadas WAHA da sessão `atual-04`. O `bot-api` não foi alterado nesta entrega.  
**Objetivo:** ao receber um pedido das vendedoras, considerar o pagamento já realizado; aceitar palavras como `pix`, `din`, `dinheiro` nas mensagens sem rejeitar o pedido; perguntar retirada/Uber e forma de pagamento com opções clicáveis, refletindo as respostas no checkout exibido nas telas.

## 1. Regra de pagamento no recebimento

- Mensagens novas de vendedora autorizada no WhatsApp 4 continuam sendo tratadas como **pagamento já realizado**: o pedido é criado/confirmado como pago, o estoque é baixado uma única vez e o cupom é preparado para impressão.
- `parse_text_order` agora reconhece indicações de pagamento **em qualquer linha da mensagem** (antes, depois ou entre itens), além de:
  - `Pagamento confirmado` → `nao_informado`;
  - `Pagamento confirmado: pix|dinheiro`;
  - linha isolada ou prefixada: `Pix`, `PIX`, `Pagamento: pix`, `no pix`, `Pago no pix`, `din`, `dinheiro`, `Pagamento: din`, `em dinheiro`, `espécie`, etc.;
  - sufixo após o valor do item (`1; Produto; 10,00 - Pix`) e no cabeçalho separado por hífen/parênteses (`Pedido João - Pix:`);
  - lista com marcador (`- 1 Produto — R$ 10,00 Pix`).
- Mapeamento: `pix` → `pix`; `din`/`dinheiro`/`espécie`/`cash` → `dinheiro`; `pagamento`/`pago`/`confirmado` sem meio → `nao_informado`. Se houver indicação conflitante (pix e dinheiro juntos), o pedido não é rejeitado: segue como `nao_informado` (pago) e a forma pode ser escolhida nas opções.
- Sem indicação de meio, o pedido automático de vendedora confiável continua com `payment_method='nao_informado'` (pago), como antes.
- Em pedido numerado já existente, palavras de pagamento na mensagem são apenas anotação e não bloqueiam o vínculo por divergência de meio; o checkout já pago permanece autoridade.

## 2. Perguntas com opções clicáveis

### 2.1 Tecnologia e envio
- O WAHA em produção (`2026.10.1`, engine `GOWS`, tier `CORE`) suporta `/api/sendList` (mensagem interativa de lista). `/api/sendButtons` é legado e não é implementado no GOWS; por isso as opções usam `/api/sendList`.
- Payload enviado: `{session:"atual-04", chatId, message:{title, description, footer, button, sections:[{title, rows:[{title, description, rowId}]}]}}`.
- `wa4_assistant_outbox` recebeu duas colunas aditivas:
  - `message_kind text NOT NULL DEFAULT 'text'` (`text` ou `list`);
  - `list_payload jsonb` (bloco `message` do `/api/sendList`).
- `_dispatch_assistant_outbox` envia `message_kind='list'` por `/api/sendList`; se a lista falhar, faz fallback para `/api/sendText` com o texto equivalente (opções legíveis), mantendo retry/status existentes. Mensagens antigas continuam `text` e seguem por `/api/sendText`.

### 2.2 Fluxo após o pedido automático
1. O pedido é registrado, pago, baixado e com cupom preparado (sem aguardar respostas).
2. Para pedido novo (não numerado), o assistente registra no `customer_orders.metadata` os controles `wa4_sender`, `wa4_pickup_pending`, `wa4_pickup_question_sent`, `wa4_payment_pending`, `wa4_payment_question_sent` e envia a pergunta de entrega:
   - **Título:** `Pedido #N · Como o cliente vai receber?`
   - **Opções:** `Retirada` (rowId `pickup_retirada`, descrição “Cliente retira na loja”) e `Uber` (rowId `pickup_uber`, descrição “Entrega por Uber”).
3. Se a mensagem já declarou `pix`/`dinheiro`, a etapa de pagamento não é perguntada; ao responder a entrega, o assistente envia apenas a confirmação. Se não declarou, após a resposta de entrega é enviada a pergunta de pagamento:
   - **Título:** `Pedido #N · Forma de pagamento?`
   - **Descrição:** `Pagamento já confirmado. Escolha Pix ou Dinheiro para registrar.`
   - **Opções:** `Pix` (rowId `payment_pix`) e `Dinheiro` (rowId `payment_dinheiro`).
4. As respostas podem vir do clique na lista (o WAHA entrega o título/descrição como texto da mensagem) ou digitadas (`Retirada`, `Uber`, `Pix`, `Dinheiro`, `din`, etc.). O handler `_handle_order_question_reply` normaliza acentos e prioriza essas respostas antes das sessões de verificação de cliente, sem descartar a sessão de verificação existente.
5. **Retirada** atualiza `customer_order_checkouts.pickup_method='cliente'` e `pickup_notes='Retirada na loja'`; **Uber** atualiza `pickup_method='uber'` e `pickup_notes='Entrega por Uber'`.
6. **Pix/Dinheiro** atualiza o checkout e o snapshot do cupom:
   - `pix`: `payment_method='pix'`, `cash_received=NULL`, `cash_change=NULL`;
   - `dinheiro`: `payment_method='dinheiro'`, `cash_received=total_paid`, `cash_change=0`;
   - `print_agent_queue.payload_snapshot.order.payment_method` é atualizado para refletir o meio no painel.
7. Cada alteração grava evento em `audit_events` (`wa4_order_pickup_updated` / `wa4_order_payment_updated`) e atualiza `updated_at` do pedido. O pedido continua `pronto`/pago; nada é bloqueado enquanto a vendedora não responde.

### 2.3 Imutabilidade do checkout WA4
- O trigger `public.wa4_guard_payment()` continua proibindo qualquer alteração de `order_id`, `wa4_queue_id`, `total_paid` e `payment_method` em checkout WA4.
- Foi aberta **uma única exceção estreita**: `nao_informado → pix|dinheiro` no mesmo pedido/fila/total quando `customer_orders.metadata` comprova a resposta do assistente (`wa4_payment_pending='false'`, `wa4_payment_question_answered='true'` e `wa4_payment_choice` igual ao novo meio). As constraints existentes de `cash_received`/`cash_change` continuam validando os valores. Qualquer outra mudança continua gerando `immutable WA4 payment`.
- O código atualiza o metadata antes do checkout para que o trigger valide a prova na mesma transação.

## 3. Dados e gestão manual

- Os meios e formas usados nas opções correspondem exatamente aos campos já existentes na tela de pedido/checkout (`pickup_method`: Cliente retira na loja / Uber; `payment_method`: Pix / Dinheiro). A equipe continua podendo consultar e ajustar esses campos manualmente na tela do pedido.
- O assistente não cria cadastros paralelos de produtos/categorias/opções; o catálogo continua vindo do painel (categorias, termos de normalização, produtos, disponibilidade e apelidos gerenciados nas telas).
- A tela de fila/checkout exibe o resultado das respostas (retirada/Uber e Pix/Dinheiro) e o snapshot do cupom deixa de mostrar “Pago · meio não informado” após a escolha.

## 4. Backup, migração e testes

- Backup: `/home/backups/atualpecas/wa4-assistente-opcoes-20270102/`
  - `print_agent.py.before`, `print_agent.py.after`;
  - `wa4_guard_payment.before.sql`;
  - `tables_before.json` (outbox, sessões e mensagens do assistente);
  - `wa4_assistant_opcoes_20270102.sql`.
- Migração versionada: `coletor-windows-20261231/wa4_assistant_opcoes_20270102.sql` (aditiva/idempotente: colunas do outbox + nova função do trigger).
- Testes executados no container do painel em transação com **rollback** e WAHA simulado (nenhuma mensagem real enviada):
  - parser: `Pix`, `Pagamento: din`, `dinheiro`, `Pagamento confirmado`, sufixo `- Pix`, cabeçalho `- Pix:`, lista com marcador;
  - pedido com `Pix` → checkout `pix`, pergunta de entrega clicável, clique `Retirada` atualiza `pickup_method='cliente'` e envia confirmação;
  - pedido sem meio → `nao_informado`, clique `Uber` atualiza `pickup_method='uber'` e envia lista de pagamento, clique `Dinheiro` atualiza checkout `dinheiro` (`cash_received=total_paid`, `cash_change=0`) e snapshot do cupom;
  - pedido com `Pagamento: din` → checkout `dinheiro` direto;
  - coexistência de verificação de cliente (`PROMPT_NOT_FOUND`) e pergunta de entrega; opção `1` continua encerrando a verificação;
  - outbox: linha `list` chamou `/api/sendList` com `session='atual-04'`, `message.sections` e opções; demais mensagens continuam via `/api/sendText`.
  - Estado final conferido: 0 contatos/filas de teste, aliases 0, colunas e trigger aplicados; painel `{"status":"ok"}`, bot `{"status":"healthy"}` e `/readyz` OK.

## 5. Rollback

```bash
BK=/home/backups/atualpecas/wa4-assistente-opcoes-20270102
C=atual-pecas-basic-panel-primary-1
docker cp "$BK/print_agent.py.before" "$C:/app/app/print_agent.py"
docker exec "$C" chown 1000:1000 /app/app/print_agent.py
docker restart "$C"
# Trigger anterior:
docker cp "$BK/wa4_guard_payment.before.sql" "$C:/tmp/wa4_guard_payment.before.sql"
docker exec "$C" python - <<'PY'
import sys
sys.path.insert(0, '/app')
from app.whatsapp_canais_ui import _db
fn = open('/tmp/wa4_guard_payment.before.sql', encoding='utf-8').read()
with _db() as conn, conn.cursor() as cur:
    cur.execute(fn)
    conn.commit()
PY
```

Opcionalmente remover as colunas aditivas (somente após restaurar o código):
```sql
ALTER TABLE public.wa4_assistant_outbox
  DROP COLUMN IF EXISTS list_payload,
  DROP COLUMN IF EXISTS message_kind;
```
Conferir `/health` do painel e repetir os testes de parser/transação.
