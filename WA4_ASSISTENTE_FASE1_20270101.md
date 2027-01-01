# Assistente de coleta do WhatsApp 4 — Fase 1 (01/01/2027)

**Escopo:** stack `atual-pecas-basic`, exclusivamente painel (`atual-pecas-basic-panel-primary-1`) e banco `atual_pecas_bd`. Nenhuma outra stack (`ponto7`, `servmil`, `abbade`, `logcol`, `portainer`) foi tocada e o `bot-api` não foi alterado.

**Objetivo:** reconhecer o cliente na base antes de imprimir o pedido do WhatsApp 4, pedir telefone/confirmação uma única vez quando necessário, **nunca bloquear a venda/estoque/cupom/impressão**, guardar dados/aliases/sessões no banco e permitir mesclagem manual de clientes com auditoria e rollback.

## 1. Backup, banco e versionamento

- Backup pré-alteração e cópia final: `/home/backups/atualpecas/wa4-assistente-fase1-20270101/`
  - `main.py.before`, `print_agent.py.before`, `store-panel.js.before`, `print-agent.js.before`, `index.html.before`, `tables.sql` (dump anterior);
  - `after/` com os arquivos publicados finais e `wa4_assistente_fase1.sql`;
  - `tests/` com os scripts de aceite executados.
- DDL aditivo aplicado no banco live (`public`), versionado em `coletor-windows-20261231/wa4_assistente_fase1.sql`:
  - `contact_aliases` (nomes, nomes comerciais e telefones alternativos, únicos por contato/tipo/valor normalizado);
  - `wa4_assistant_sessions` (sessão de verificação por remetente, pedido, etapa, candidatos, expiração 20 min);
  - `wa4_assistant_messages` (deduplicação das respostas já processadas do assistente);
  - `wa4_assistant_outbox` (fila persistente de mensagens WAHA com status/attempts/last_error);
  - índice único parcial `uq_contacts_wa4_technical_customer`, garantindo um único cliente técnico oculto.
- Patch versionado: `coletor-windows-20261231/wa4_assistente_fase1.patch` (main.py, print_agent.py, static/store-panel.js, static/index.html).
- Nenhuma migração destrutiva foi executada; não havia cliente técnico nem aliases antes da Fase 1.

## 2. Regra de negócio implementada

### 2.1 Antes de imprimir / reconhecimento
- A resolução automática compara, nesta ordem:
  1. telefone informado na mensagem (`Telefone:`/`Celular:`), celular cadastrado e aliases de telefone;
  2. nome/nome comercial da mensagem com nome, nome comercial e aliases (`nome`/`comercial`) de clientes **ativos**.
- Clientes inativos/bloqueados/arquivados/mesclados e o cliente técnico oculto nunca entram na busca automática.
- **Telefone encontrado em um único cliente:** pedido vinculado diretamente, cliente marcado como verificado (`metadata.wa4_verified=true`), nome/telefone informados salvos como aliases; próxima venda imprime direto.
- **Nome/nome comercial encontrado em um único cliente ainda não verificado:** o pedido já é criado, pago, com baixa de estoque, cupom e impressão; é enviada **uma única vez** a confirmação:
  `Pedido impresso para {nome} · final {4 dígitos}. Confirma os dados do cliente? (verificação única)`
  `Responda 1-Sim, 2-Corrigir nome ou 3-Informar telefone.`
  - `1` confirma e marca verificado; as próximas vendas saem direto.
  - `2` permite informar o nome correto (salvo como alias do cliente real).
  - `3` permite informar o telefone.
  - Enquanto não confirmado/verificado, cada novo pedido repete a confirmação, sem bloquear a venda.
- **Não localizado ou homônimo ambíguo:** nenhuma união automática é feita (os 163 grupos de nomes repetidos permanecem separados; telefone é a chave). O pedido vai para o **cliente técnico oculto** e é impresso normalmente. É enviada a mensagem aprovada, exatamente:
  ```
  Nas primeiras vendas neste novo sistema verificamos o cliente na base de dados.
  Não encontrei esse cliente no cadastro.
  Digite o telefone com DDD para nova procura ou responda 1 para imprimir sem informar o telefone.
  ```
- **Cliente técnico oculto:** um único registro `WA4 — Cadastro em verificação` (`metadata.wa4_technical_customer=true`, telefone técnico `0000000000`) recebe o pedido enquanto o cliente real não é identificado. O snapshot do pedido guarda o nome/telefone informados e `metadata.wa4_pending_customer=true`, `wa4_reported_name`, `wa4_reported_phone`, `wa4_sender`. Ele fica oculto de listas/buscas normais de clientes (clientes, contatos, duplicatas, candidatos à mesclagem, créditos, busca da fila, pedidos manuais), mas pode ser recuperado diretamente pelo `customer_id` do pedido.
- **Conclusão imediata:** o pedido técnico segue exatamente o mesmo fluxo de pagamento/estoque/cupom/impressão do pedido normal (`_confirm_paid_print_order`, `_save_coupon_snapshot`), sem aguardar resposta.

### 2.2 Respostas do assistente
- Sessões expiram em 20 minutos. Uma nova mensagem de pedido do mesmo remetente substitui a sessão ativa anterior; respostas são processadas antes de entrarem na fila manual.
- **Telefone respondido:** procura em todo o cadastro ativo (telefone/alias). Se localizar um único cliente (ex.: nome comercial “Zé da Loja” → pessoa física José Silva), o pedido é religado ao cliente real, o nome/telefone informados viram aliases, o cliente é marcado verificado e os eventos/auditoria são gravados. Se houver mais de um cliente com o telefone, pede outro telefone. Se não localizar, informa que o telefone não foi encontrado (o pedido já está impresso), guarda o telefone no snapshot/metadados do pedido e aceita outro telefone ou `1`.
- **`1`:** prosseguir sem informar telefone; a sessão é encerrada e o pedido já impresso permanece no cliente técnico para conciliação. A opção continua aceita mesmo se a sessão já tiver sido encerrada há pouco (resposta tardia não volta para a fila manual).
- **Pedidos técnicos pendentes:** quando o mesmo remetente tem mais pedidos pendentes com o mesmo nome/telefone, todos são religados ao cliente real ao localizar; um pedido posterior reconhecido pelo telefone também religa pedidos técnicos anteriores do mesmo remetente/nome.
- **Outbox persistente:** as mensagens do assistente são gravadas em `wa4_assistant_outbox` na mesma transação do pedido e enviadas pelo `waha` da sessão `atual-04` via `/api/sendText`; falhas ficam pendentes para retry (até 5 tentativas) e mensagens vencidas são marcadas como falha sem travar a fila.
- **Deduplicação:** respostas processadas são registradas por `message_id` em `wa4_assistant_messages`, evitando reinterpretação nas sobreposições de sincronização.

### 2.3 Chave “Assistente de coleta / somente impressão”
- A chave existente `app_settings.wa4_collection_assistant_v1` continua sendo lida em cada ciclo. Desligada, `synchronize_messages` força `receive_only`: novas mensagens WA4 vão para conferência manual com **“Somente recepção”**, sem verificar cliente, sem criar pedido, sem baixar estoque e sem enviar mensagens do assistente. A impressão de pedidos/cupons existentes não muda.

## 3. Mesclagem manual de clientes

- Nova ação **Mesclar** na listagem e **Mesclar cliente** / **Desfazer mesclagem** na ficha do cliente (permissão `customers:update`).
- API:
  - `GET /api/customers/merge-candidates?search=...&exclude_id=...` — busca por telefone, nome, loja/nome comercial, código e aliases; retorna até 20 opções com contagem de pedidos/créditos e aliases;
  - `PUT /api/customers/{primary_id}/merge` body `{"secondary_id": "..."}` — prévia + confirmação na tela;
  - `PUT /api/customers/{primary_id}/merge/{secondary_id}/rollback` — desfaz a mesclagem.
- A mesclagem exige dois clientes ativos diferentes e recusa o cliente técnico, telefones já pertencentes a terceiros e secundário já inativo/mesclado.
- Transferências: `cases`, `customer_credit_entries`, `customer_orders`, `customer_returns`, `customer_order_number_reservations`, `interactions`, `sales_quotes`, `supplier_exchange_queue`, `warranty_claims`, `wa4_assistant_sessions` e aliases (nome, nome comercial, telefone do secundário e todos os aliases existentes).
- O secundário fica inativo com `metadata.merged_into`, `merged_at`, `merged_audit_event_id` e `customer_lifecycle.status='merged'`; não pode ser reativado diretamente enquanto mesclado.
- Históricos de crédito são unidos preservando a ordem dos lançamentos e o `balance_after` é recalculado em sequência; qualquer saldo negativo interrompe a operação.
- Auditoria: evento `customer_merged` com `moved_ids` por tabela (inclusive aliases criados) e `customer_merge_rolled_back` no desfazer. O rollback devolve somente os IDs transferidos, restaura o secundário ativo/`active`, remove os aliases copiados, recalcula os créditos e audita.
- Atualização de cadastro (`PUT /api/customers/{id}`) agora preserva nome/nome comercial/telefone antigos como aliases e valida telefone também contra aliases de outros clientes; criação e reativação também bloqueiam telefone que já exista como alias. Buscas de clientes e da fila incluem aliases.

## 4. Testes de aceite executados

Todos os testes de banco rodaram em transação com **rollback** no container do painel; o envio WAHA foi simulado (monkeypatch local). Nenhuma mensagem real foi enviada e nenhum registro de teste permaneceu no banco.

- `py_compile` de `main.py`/`print_agent.py` OK; `node --check` de `store-panel.js` OK; painel reiniciado apenas em `atual-pecas-basic-panel-primary-1` com health `200 {"status":"ok","sessions":4}`.
- Resolução: telefone único, nome único, ambíguo (2 homônimos mantidos separados), não encontrado, alias “Zé da Loja”.
- Fluxo de pedido: pedido não encontrado criado no cliente técnico com status `pronto`, snapshot do nome informado, baixa/checkout/cupom concluídos, sessão e prompt exato; opção `1` encerra e próximo pedido volta a pedir; `2-Corrigir nome`/`3` funcionam; confirmação única por nome verifica e próximo pedido imprime direto; telefone de José Silva associa “Zé da Loja” ao cliente real, cria aliases e verifica; múltiplos pedidos técnicos do mesmo remetente/nome religados; pedido posterior com telefone religa pedido técnico anterior.
- Deduplicação de resposta processada e opção `1` tardia sem voltar à fila.
- Outbox: envio simulado grava payload `{session:"atual-04",chatId,text}`, marca `sent`; falha fica `pending` com `TimeoutError` e retry envia (2 tentativas).
- Chave do assistente desligada: mensagem inserida na fila com revisão **“Somente recepção”**, sem pedido, sem sessão, sem outbox.
- API de clientes: alias encontrado em `/api/customers` e `merge-candidates`; cliente técnico oculto de `/api/customers`, `/api/contacts`, duplicatas e candidatos; duplicidade de telefone por alias bloqueada; mesclagem transfere pedido e 2 lançamentos de crédito (saldo 10 + 20 − 5 = 25), copia aliases, grava auditoria com IDs; reativação do mesclado bloqueada; rollback devolve pedido/créditos/aliases e restaura saldos 10/15 e secundário ativo; edição de cliente preserva telefone/nome antigos como aliases e bloqueia telefone de alias de terceiro.
- Estado final verificado: **1.694 clientes ativos** (sem contar o técnico), 0 técnicos, 0 aliases/sessões/respostas/outbox de teste, 0 linhas de teste na fila; logs do painel sem erros.
- Rotas FastAPI confirmadas: `GET /api/customers/merge-candidates`, `PUT /api/customers/{primary_id}/merge`, `PUT /api/customers/{primary_id}/merge/{secondary_id}/rollback`; `index.html` servido com `store-panel.js?rev=merge-rollback-wa4-20270101`.

### Reprodução dos testes
Scripts disponíveis em `/home/backups/atualpecas/wa4-assistente-fase1-20270101/tests/`:
- `wa4_test_phase1_full.py` — fluxo completo do assistente/pedidos/aliases/sessões;
- `wa4_test_main_merge.py` — API de clientes, mesclagem e rollback;
- `wa4_test_outbox_toggle.py` — outbox e chave somente recepção;
- `wa4_test_helpers.py` / `wa4_test_order_flow.py` — testes básicos.

Execução: `ssh ... 'docker exec -i atual-pecas-basic-panel-primary-1 python -' < teste.py`.

## 5. Rollback

Backup e cópia final em `/home/backups/atualpecas/wa4-assistente-fase1-20270101/`.

Rollback do código do painel (volta ao estado anterior à Fase 1, sem tocar no bot-api):
```bash
BK=/home/backups/atualpecas/wa4-assistente-fase1-20270101
C=atual-pecas-basic-panel-primary-1
docker cp "$BK/main.py.before" $C:/app/app/main.py
docker cp "$BK/print_agent.py.before" $C:/app/app/print_agent.py
docker cp "$BK/store-panel.js.before" $C:/app/app/static/store-panel.js
docker cp "$BK/index.html.before" $C:/app/app/static/index.html
docker exec $C chown 1000:1000 /app/app/main.py /app/app/print_agent.py /app/app/static/store-panel.js /app/app/static/index.html
docker restart $C
curl -s http://127.0.0.1:8089/health   # esperado: {"status":"ok","sessions":4}
```

Rollback completo do banco (opcional; só se necessário remover a Fase 1 e não houver dados novos a preservar):
```sql
DROP INDEX IF EXISTS public.uq_contacts_wa4_technical_customer;
DROP TABLE IF EXISTS public.wa4_assistant_outbox;
DROP TABLE IF EXISTS public.wa4_assistant_messages;
DROP TABLE IF EXISTS public.wa4_assistant_sessions;
DROP TABLE IF EXISTS public.contact_aliases;
```
O dump anterior está em `$BK/tables.sql`. Depois do rollback de código, a chave `wa4_collection_assistant_v1` e o toggle existente continuam funcionando como antes (somente recepção). As tabelas aditivas podem permanecer sem uso se o rollback for apenas de código.

## 6. Limitações e continuidade

- O notebook Windows `DESKTOP-R7R6ECC` permanecia offline na última verificação (agente `20261231.12`; versão publicada `.15`); o aceite físico de impressão/rede continua pendente de reconexão, sem relação com a Fase 1 (o agente Windows não foi alterado).
- O assistente responde pelo número da sessão `atual-04`; mensagens de voz/áudio/imagem sem texto não são interpretadas pelo assistente e seguem a regra normal da fila.
- Conciliação posterior de pedidos que ficaram no cliente técnico pode ocorrer pela resposta do telefone, por um pedido posterior reconhecido ou pela mesclagem/edição cadastral; os dados de origem permanecem em metadados/eventos/auditoria.
