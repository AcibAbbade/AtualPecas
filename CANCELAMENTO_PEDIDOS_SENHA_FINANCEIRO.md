# Cancelamento de pedidos protegido pela senha do Financeiro

**Data:** 01/01/2027  
**Escopo:** rota de cancelamento de pedido no painel (`PATCH /api/orders/{order_id}/status` com `status='cancelado'`), modal de cancelamento e auditoria.  
**Backup pré-alteração:** `/home/backups/atualpecas/order-cancel-finance-20270101/` (`main.py.before`, `orders-panel.js.before`, `tables.sql` 40 MB das tabelas envolvidas, além dos `.before` do coletor).

## 1. Regra implementada
- O cancelamento de pedido agora exige a **mesma senha do Financeiro** (`panel_finance_security.password_hash`, PBKDF2-SHA256 já existente).
- No pedido elegível (sem pagamento confirmado, não entregue, não cancelado e fora de conferência WA4), o botão **Cancelar pedido** abre um modal com:
  - motivo/observação opcional;
  - campo obrigatório **Senha do Financeiro** (`type=password`, sem preenchimento automático);
  - aviso de bloqueio após 5 tentativas incorretas em 15 minutos;
  - botões **Confirmar cancelamento** e **Manter pedido**.
- O frontend envia `{status:'cancelado', description, finance_password}` para `PATCH /api/orders/{order_id}/status`.
- O backend **sempre valida a senha no servidor** antes de cancelar:
  - sem senha → **422** “Informe a senha do financeiro para autorizar o cancelamento do pedido”;
  - senha incorreta → **403** “Senha do financeiro inválida” (incrementa tentativas);
  - após 5 falhas em 15 minutos → **429** (mesmo bloqueio do Financeiro);
  - senha correta → limpa as tentativas do principal e prossegue com as regras existentes de transição.
- O hash e o bloqueio são os mesmos usados em `/api/admin/finance/unlock` (tabelas `panel_finance_security` e `panel_finance_attempts`), sem criar senha separada.
- A senha **não** é gravada em eventos, logs ou auditoria.
- O cancelamento mantém o comportamento existente: marca o pedido e itens ativos como `cancelado`, libera reservas ativas, preserva o histórico e registra o evento `status_alterado`.
- **Regra mantida:** pedido com pagamento confirmado deve seguir o fluxo de devolução; entregue/cancelado não pode ser cancelado novamente; WA4 em conferência continua bloqueado por `_guard_wa4`; o admin de testes final 666 continua usando o botão próprio **Cancelar teste (estornar estoque)** com reversão de estoque.

## 2. Auditoria
- Quando o cancelamento é concluído, é inserido `audit_events` com:
  - `event_type='order_cancelled_with_finance_password'`;
  - `entity_type='customer_order'`, `entity_id=<pedido>`;
  - payload `{order_number, old_status, actor, finance_password_verified: true, description}`.
- O histórico do pedido registra `status_alterado` de `old_status → cancelado` e, quando havia reservas, `reserva_liberada`.

## 3. Implementação (código)
- `main.py`:
  - campo opcional `finance_password` em `CustomerOrderStatusIn`;
  - helper `_verify_finance_password_for_action(conn, request, password, action=...)` reutilizando `_statistics_principal`, `_finance_check_attempts`, `_finance_failure`, `verify_password`;
  - `set_customer_order_status` passa a receber `Request`, valida a senha quando `status == 'cancelado'` e registra o `audit_events` acima.
- `static/orders-panel.js`:
  - modal de cancelamento com campo de senha e área de erro acessível (`role=alert`);
  - envio de `finance_password`, bloqueio do botão durante a chamada, limpeza do campo e foco em caso de erro;
  - mensagens de erro exibidas dentro do modal (sem fechar a janela).
- `panel_auth.py`: sem alteração; `PATCH /api/orders/{id}/status` continua sob `orders:update` e a senha do Financeiro é a autorização adicional.

## 4. Testes realizados
- `python -m py_compile` OK no local e no container; `node --check` OK em `orders-panel.js`; JS servido contém `finance_password`, `Senha do Financeiro` e `Confirmar cancelamento`.
- Pedido real 48 (`confirmado`, sem pagamento) usado apenas para tentativas negativas:
  - sem senha → **422**; senha inválida → **403**; pedido continuou **confirmado**.
- Teste positivo controlado:
  - criado pedido temporário de teste (número `900001`, sem pagamento);
  - hash do Financeiro substituído temporariamente por um hash de teste, com backup do valor original;
  - senha errada → **403** e pedido permaneceu `solicitado`;
  - senha correta → **200**, pedido `cancelado`, evento `status_alterado` e 1 `audit_events` `order_cancelled_with_finance_password` com `finance_password_verified=true`;
  - pedido temporário e evento de auditoria removidos; `panel_finance_security.password_hash` e `updated_at` restaurados exatamente; `panel_finance_attempts` restaurado ao estado anterior;
  - conferido após limpeza: hash restaurado `true`, pedido `900001` inexistente.
- Nenhum pedido comercial real foi cancelado.

## 5. Backup e rollback
- Backup: `/home/backups/atualpecas/order-cancel-finance-20270101/`.
- Patch versionado para referência: `coletor-windows-20261231/panel_order_cancel_finance.patch`.
- Rollback do código: copiar `main.py.before` e `orders-panel.js.before` do backup para o container do painel (`/app/app/main.py` e `/app/app/static/orders-panel.js`), `chown 1000:1000`, reiniciar somente `atual-pecas-basic-panel-primary-1` e confirmar `health` HTTP 200 com 4 sessões.
- Rollback de dados: o código antigo não lê `finance_password`; os eventos de auditoria podem permanecer como registro histórico. O dump `tables.sql` existe para restauração completa das tabelas envolvidas, se necessário.
