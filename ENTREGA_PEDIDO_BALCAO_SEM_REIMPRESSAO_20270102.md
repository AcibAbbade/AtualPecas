# Entrega de pedido do balcão sem reimpressão e com baixa de estoque (02/01/2027)

**Escopo:** somente stack `atual-pecas-basic` (painel `atual-pecas-basic-panel-primary-1` e banco `atual_pecas_bd`). O `bot-api` e as demais stacks não foram alterados.

## 1. Comportamento ajustado

- **Pedido feito no balcão e já impresso:** ao abrir o pedido em **Pedidos** e clicar em **Entregar Pedido** (formulário “Entrega no balcão”), o sistema registra pagamento + saída e atualiza o estoque imediatamente, fecha o atendimento e **não abre comprovante final nem tela/pedido de nova impressão**.
- O botão do formulário passou de “Pedido entregue” para **“Entregar Pedido”**, com texto “Confira o pagamento e entregue ao cliente”. Na revisão 1.5.4 o rótulo foi padronizado com iniciais maiúsculas (**Entregar Pedido**) também no botão de expedição, no título do modal e no texto de orientação.
- A opção **Outra retirada** (quando usada em pedido de balcão) também deixou de exibir a prévia 80 mm e o botão **Imprimir**; permanece apenas o formulário de entrega/pagamento. A mensagem incorreta “Esta tela ainda não registra entrega nem baixa estoque” foi corrigida; a confirmação registra a saída do estoque.
- A função de comprovante final (`showCompletedOrderReceipt`) não é mais aberta para pedidos de balcão (`source='balcao'` ou `sale_origin='presencial'`). Pedidos de outras origens mantêm o comportamento anterior.
- Nenhuma fila de impressão (`print_agent_queue`) é criada ao entregar um pedido de balcão que já teve seu comprovante impresso.

## 2. Movimentação de estoque na entrega do balcão

- Para pedidos de balcão (`source='balcao'` ou `sale_origin='presencial'`), a saída de estoque agora também ocorre quando o produto ainda não tinha contagem registrada (`stock_counted_at IS NULL`), caso real do pedido 83936 / produto “Tela iPhone 16 PRO VIVID HD”.
  - A entrega inicia o saldo a partir do saldo atual (0) e baixa a quantidade vendida (`0 → -1`), marcando `stock_counted_at` para que as próximas saídas e a lista de compras usem o novo saldo negativo.
  - O evento de auditoria `order_stock_outflow` registra `uncounted_counter_outflow: true` e o efeito retornado registra `stock_counted_at_assigned: true`.
- Para produtos contados, continua valendo a regra existente: estoque suficiente ou aprovação explícita de estoque negativo no item de balcão; a baixa é feita uma única vez e nova tentativa de entrega retorna 409.
- Pedidos de outras origens com produto sem contagem continuam sem movimentação de estoque (regra anterior preservada).

## 3. Testes executados (transação com rollback)

- **Pedido real 83936 (sem alterar produção):** checkout + dispatch em transação com rollback:
  - status do pedido e do item → `entregue`;
  - estoque do produto `0 → -1`;
  - `stock_counted_at` preenchido;
  - `stock_outflows == 1` e auditoria com `uncounted_counter_outflow`;
  - nenhuma nova entrada em `print_agent_queue`;
  - segunda tentativa de dispatch bloqueada (409) sem duplicar baixa.
- **Venda direta de balcão (`/api/orders/counter-sale`) com produto sem contagem:** 2 unidades baixaram `0 → -2` e contagem marcada; entrega/status `entregue`; comprovante apenas na fila única de impressão.
- **Produto sem contagem em pedido não-balcao:** continua sem saída de estoque.
- **Regressão:** os 55 testes transacionais da entrega anterior (devoluções, trocas, película, lista de compras, vendas negativas, fornecedor) continuaram passando.
- **Navegador autenticado:** `orders-panel.js?rev=20270102-entrega-balcao-sem-reimpressao` carregado; pedido 83936 mostra botão **Entregar Pedido**; modal de “Outra retirada” não possui prévia 80 mm nem botão **Imprimir**.
- **Estado final de produção:** pedido 83936 permaneceu `confirmado`, sem checkout e com estoque `0`/não contado (teste revertido); nenhum dado de teste permaneceu.

## 4. Backup, rollback e arquivos

- Backup: `/home/backups/atualpecas/pedido-balcao-entrega-20270102/` (`main.py.before`, `orders-panel.js.before`, `index.html.before`).
- Rollback: restaurar esses três arquivos no container, `chown 1000:1000` e reiniciar apenas `atual-pecas-basic-panel-primary-1`.
- Arquivos alterados: `coletor-windows-20261231/main.py`, `coletor-windows-20261231/static/orders-panel.js`, `coletor-windows-20261231/static/index.html` (cache-busting).
- Patches: `delivery_counter_stock_20270102.patch` (main.py) e `orders_panel_delivery_counter_20270102.patch` (orders-panel.js).
