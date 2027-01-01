# Ficha do cliente pelo pedido + modo “somente impressão” do assistente de coleta

**Data:** 01/01/2027  
**Escopo:** painel operacional (`panel-primary`) — pedidos, ficha/edição de cliente e controle do assistente de coleta do WhatsApp 4.  
**Backup pré-alteração:** `/home/backups/atualpecas/cliente-ficha-toggle-coleta-20270101/` (`main.py.before`, `print_agent.py.before`, `store-panel.js.before`, `orders-panel.js.before`, `print-agent.js.before`, `index.html.before`, `app_settings_wa4_collection_assistant_before.txt`).

## 1. Ficha e alteração do cadastro do cliente a partir do pedido
- Na ficha de qualquer pedido (inclusive pedido **pronto**), o nome do cliente continua clicável e foi adicionado o botão **Ficha do cliente**.
- A ficha (`openCustomerOperations`) mostra os dados disponíveis:
  - código, situação (ativo/bloqueado/arquivado), nome, WhatsApp, nome comercial/loja, e-mail, endereço, informações adicionais e motivo de bloqueio/arquivamento;
  - aviso de que as alterações valem para os próximos pedidos e para o reconhecimento do WhatsApp 4; pedidos já registrados preservam o histórico da época.
- O botão **Alterar cadastro** (permissão `customers:update`) abre o formulário de edição já preenchido com os dados atuais (`customerForm`).
- Ao salvar (`PUT /api/customers/{id}`):
  - o cadastro em `contacts` é atualizado (nome, WhatsApp, nome comercial, e-mail, endereço, observações);
  - a validação existente continua impedindo telefone duplicado em outro cliente ativo;
  - a ficha é atualizada automaticamente com os novos dados e o aviso “Cadastro atualizado; os próximos pedidos usarão estes dados.” é exibido;
  - a listagem de clientes é atualizada; o pedido aberto mantém o snapshot histórico, mas o reconhecimento futuro usará o cadastro novo.
- Nenhuma união/reconciliação automática de homônimos foi feita (decisão registrada: manter os clientes separados e usar telefone como chave).

## 2. Opção “Assistente de coleta do WhatsApp 4” (reversível)
- Novo bloco no painel **Agente de impressão → Computador coletor** com status e botão:
  - **Ativo:** “Desativar assistente (manter somente impressão)”;
  - **Desativado:** “Reativar assistente de coleta”.
- Backend:
  - `GET /api/print-agent/collection-assistant` (admin) → `{enabled, updated_by, updated_at}`;
  - `PUT /api/print-agent/collection-assistant` (admin) → grava `app_settings.wa4_collection_assistant_v1` com `enabled`, `updated_by`, `updated_at`, e registra `audit_events` `wa4_collection_assistant_changed` (`entity_type=print_agent_settings`);
  - padrão quando a chave não existe: **ativo** (`enabled=true`);
  - `synchronize_messages` lê a chave a cada ciclo: se desativada, força `receive_only=True`; `_sync_pages` grava novas mensagens do WA4 com revisão **“Somente recepção”** e **não** interpreta, não identifica cliente, não cria pedido, não baixa estoque e não prepara cupom automaticamente;
  - o cursor de sincronização avança normalmente, então mensagens do período desativado não são processadas retroativamente ao reativar — ficam em conferência/recepção manual;
  - impressão continua funcionando normalmente para pedidos/cupons existentes e para pedidos manuais/balcão; o agente Windows e o coletor térmico não foram alterados;
  - ao reativar, as próximas mensagens voltam ao fluxo automático normal.
- Confirmação no painel explica o que será afetado antes de desligar/religar; a operação é reversível pelo mesmo botão.

## 3. Testes realizados
- `py_compile` print_agent/main OK; `node --check` print-agent.js, store-panel.js, orders-panel.js OK; health do painel `200 {"status":"ok","sessions":4}`.
- Alternância do assistente: `GET` inicial `enabled=true`; `PUT false` → 200 e `GET false`; `PUT true` → 200 e `GET true`; estado de teste removido ao final (chave ausente → padrão ativo), com limpeza dos eventos de auditoria de teste.
- Controle de fluxo de sincronização (teste unitário no container com conexão simulada): assistente desligado força `receive_only=True`; ligado usa `False`; chamada explícita `receive_only=True` continua forçando recepção. Nenhuma mensagem real/WAHA foi consultada no teste.
- Ficha/edição: cliente temporário criado via API (`TESTE FICHA CLIENTE 20270101`), lido por `GET /api/customers?customer_id=...`, atualizado via `PUT` (nome, telefone, loja, e-mail, endereço, observações) e conferido; cliente de teste removido do banco ao final.
- JS/HTML servidos contêm **Ficha do cliente**, **Alterar cadastro**, `editCustomerFromOperations`, **Assistente de coleta do WhatsApp 4**, `data-intake-toggle`, **Desativar assistente**, **Reativar assistente de coleta** e os novos `rev` de cache.
- Nenhuma mensagem real foi enviada a clientes/vendedoras durante os testes.

## 4. Rollback
- Backup pré-alteração e cópia final: `/home/backups/atualpecas/cliente-ficha-toggle-coleta-20270101/` (subpasta `after/`).
- Patch versionado: `coletor-windows-20261231/ficha_cliente_modo_impressao.patch`.
- Rollback do painel:
  ```bash
  BK=/home/backups/atualpecas/cliente-ficha-toggle-coleta-20270101
  C=atual-pecas-basic-panel-primary-1
  docker cp "$BK/print_agent.py.before" $C:/app/app/print_agent.py
  docker cp "$BK/print-agent.js.before" $C:/app/app/static/print-agent.js
  docker cp "$BK/store-panel.js.before" $C:/app/app/static/store-panel.js
  docker cp "$BK/orders-panel.js.before" $C:/app/app/static/orders-panel.js
  docker cp "$BK/index.html.before" $C:/app/app/static/index.html
  docker exec $C chown 1000:1000 /app/app/print_agent.py /app/app/static/print-agent.js /app/app/static/store-panel.js /app/app/static/orders-panel.js /app/app/static/index.html
  docker restart $C
  ```
- Configuração: `DELETE FROM app_settings WHERE chave='wa4_collection_assistant_v1';` (volta ao padrão ativo). Opcional remover os eventos de auditoria `wa4_collection_assistant_changed` gerados após o teste/uso.
