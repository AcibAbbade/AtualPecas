# Devoluções, trocas, película de tela, lista de compras e vendas negativas — auditoria e correções (02/01/2027)

**Escopo:** exclusivamente a stack `atual-pecas-basic` — painel (`atual-pecas-basic-panel-primary-1`) e banco (`atual-pecas-basic-bd-1`). Nenhuma outra stack (ponto7, servmil, abbade, logcol, portainer etc.) foi alterada. O `bot-api` não foi modificado.

## 1. Regras de película em devoluções e trocas de telas

### 1.1 Pergunta e valor
- O formulário de devolução/troca de tela agora pergunta **“O cliente devolveu a película?”** com as opções **Sim, devolveu** / **Não, não devolveu**.
- Quando **não devolveu**, o campo **“Informe o valor da película (R$)”** é exibido e obrigatório. A busca de película no catálogo continua opcional e, ao selecionar um produto, preenche automaticamente o preço dele.
- O valor confirmado (por unidade) é gravado em `panel_return_settings.screen_film_charge_default` na mesma transação do registro da devolução/troca.
- Ao abrir um novo formulário de tela, o campo já vem preenchido com o último valor guardado. O valor também pode ser consultado/editado em **Configurações → Pedidos → Devoluções e reembolsos → Valor padrão da película não devolvida em telas (R$)**.
- A migração preservou o último valor histórico confirmado (R$ 1,50) como valor inicial; não há mais valor fixo `1.50` no código da tela.

### 1.2 Devolução (ressarcimento)
- Se a película foi devolvida, não há cobrança.
- Se não foi devolvida, `film_charge_snapshot = valor_unitário × quantidade` é abatido do reembolso em dinheiro/cupom (`financial_difference_snapshot` fica menos negativo na mesma proporção), sem alterar o valor histórico pago da peça.
- O valor da película não pode ultrapassar o valor pago na devolução (validação no servidor e na tela).
- Devoluções de tela com película já existentes (ex.: devolução 9, R$ 50,00 − R$ 1,50 = R$ 48,50) permanecem compatíveis.

### 1.3 Troca
- **Troca por outra unidade igual** com película não devolvida: o cliente paga o valor da película; a substituta baixa do estoque e a peça defeituosa entra na lista do fornecedor.
- **Troca por outra peça** agora está disponível para qualquer pedido entregue (não apenas para pedidos elegíveis a crédito):
  - **Peça substituta mais cara:** o cliente paga a diferença (incluindo a película não devolvida). Antes de concluir, a tela pede a confirmação do recebimento e a forma de pagamento (**Pix**, **Dinheiro** ou **Cartão**). O servidor exige `difference_payment_confirmed`, forma válida e confere `expected_charge`; a diferença, a forma, data/hora e responsável ficam gravados em `customer_returns` (`difference_payment_method`, `difference_payment_confirmed_at`, `difference_payment_confirmed_by`).
  - **Peça substituta mais barata:** gera valor a favor do cliente já com a película abatida. Pedido elegível (WhatsApp entregue por motoboy com aviso de crédito) pode escolher crédito do cliente ou cupom em dinheiro; os demais recebem cupom de reembolso em dinheiro. A opção de crédito continua exigindo elegibilidade e consentimento expresso.
  - **Mesmo preço e película devolvida:** diferença zero, sem movimento financeiro.
- O cupom de troca 80 mm agora mostra a peça substituta, o valor da peça de troca, a película não devolvida, a diferença paga pelo cliente (com forma) ou o valor a favor do cliente; o texto fixo “troca pela mesma peça sem devolução de dinheiro” foi removido.
- O registro da troca mostra a peça substituta, o pagamento da diferença e permite imprimir o comprovante mesmo para troca por outra peça com diferença paga/zero.

### 1.4 Detecção de tela
- `requires_screen_film` foi ajustado para não tratar **Câmera frontal**, **Lentes/Vidros de câmera** ou **Películas/Protetores de tela** como tela; continua reconhecendo Telas/Frontais/Display/LCD por categoria ou nome.

## 2. Lista de compras e vendas negativas

### 2.1 Vendas negativas (produto Disponível com estoque 0)
- A venda balcão sem saldo continua exigindo aprovação explícita; sem aprovação retorna **409**.
- Com aprovação, cada venda baixa o estoque: `0 → -1 → -2 → -3`. O saldo disponível para venda continua limitado a zero (não permite nova reserva além do aprovado).
- A devolução de uma unidade devolve ao estoque normalmente (`-3 → -2`).

### 2.2 Correção da lista de compras para saldo negativo
- Antes, `shopping_list.build_shopping_items` zerava o saldo negativo, exibindo estoque/livre `0` e sugestão de compra apenas do mínimo.
- Agora o saldo físico permanece sinalizado e o livre é calculado como `estoque − reservado` (inclusive negativo). A necessidade de compra inclui as unidades já vendidas sem estoque:
  - exemplo testado: estoque `-3`, reservado `0`, mínimo `3` → **estoque -3**, **livre -3**, **comprar 6**, situação **Abaixo do mínimo**.
  - a lista de compras gerada (`replenishment_documents`) registra a necessidade de 6 unidades.
- O cálculo de disponibilidade para venda continua separado e limitado a zero.

## 3. Outras correções da auditoria

- **Configurações de devolução (`PUT /api/returns/settings`)** falhava ao gravar auditoria usando `'default'` em `audit_events.entity_id` (coluna UUID). Corrigido com UUID fixo válido; o endpoint agora também salva `screen_film_charge_default` preservando o valor anterior quando o cliente antigo envia somente a autorização gerencial.
- A aprovação de troca pendente foi unificada com o efeito de estoque já usado no registro imediato, cobrindo também `different_product_credit`.
- Status de conclusão de devolução/troca agora só exige cupom pago quando existe valor em dinheiro a devolver (`return_cash_due`), permitindo concluir trocas com diferença paga/zero e devoluções sem saldo a reembolsar.

## 4. Testes executados (transação com rollback)

Script transacional executado no container do painel com rollback ao final (55 verificações aprovadas), sem dados de teste remanescentes:
- **Vendas negativas:** bloqueio sem aprovação (409); 3 vendas aprovadas `0 → -1 → -2 → -3`; lista de compras com estoque/livre `-3` e compra `6`; geração de documento de reposição com quantidade 6; devolução de unidade `-3 → -2`.
- **Película:** pergunta obrigatória e valor obrigatório quando não devolvida; película devolvida sem cobrança; devolução com película R$ 3,75 abatendo R$ 46,25 de R$ 50,00; persistência do padrão para próximas operações; atualização do padrão em Configurações; produto de película do catálogo; cupom de reembolso com base R$ 46,25.
- **Trocas:** mesma peça com película não devolvida exigindo pagamento (422 sem confirmação; sucesso com Dinheiro); modelo mais caro com película (R$ 50 → R$ 100 + R$ 2,50 = **R$ 52,50** pago pelo cliente; guarda de `expected_charge` 409; sem cupom de reembolso; conclusão sem cupom); modelo mais barato elegível com crédito **R$ 37,50** (R$ 50 − R$ 10 − R$ 2,50); modelo mais barato não elegível com cupom de diferença **R$ 37,50**; crédito recusado para não elegível; mesmo preço com diferença zero.
- **Fornecedor:** criação da fila de troca, listagem, busca, filtro por situação, resumo por fornecedor, opções de filtro, transição de status válida e bloqueio de transição inválida; lista de ressarcimento de telas com inspeção e custo.
- **Navegador autenticado (sem gravar dados):** script novo carregado (`rev=20270102-pelicula-diferenca` / `rev=20270102-pelicula-padrao`); rótulo “O cliente devolveu a película?”; valor padrão R$ 1,50; devolução estimada R$ 47,50; troca por modelo mais caro exibindo “Cliente paga R$ 52,50” e popup de forma de pagamento (Pix/Dinheiro/Cartão); campo de valor padrão presente em Configurações → Pedidos.
- **Estado final:** 10 devoluções/trocas (sem novos registros), configuração de película R$ 1,50, nenhum produto/fornecedor de teste, pagamentos de diferença 0; painel reiniciado e saudável.

## 5. Migração, backup e rollback

- Migração aplicada (aditiva): `coletor-windows-20261231/returns_film_default_payment_20270102.sql` (cópia em `/app/app/migrations/20270102_returns_film_default_payment.sql`).
  - `panel_return_settings.screen_film_charge_default numeric(14,2) NOT NULL DEFAULT 0` com check `>= 0`, preenchida com o último valor histórico (R$ 1,50).
  - `customer_returns.difference_payment_method`, `difference_payment_confirmed_at`, `difference_payment_confirmed_by` com check de coerência para trocas com diferença positiva.
- Rollback do banco: `coletor-windows-20261231/returns_film_default_payment_rollback_20270102.sql`.
- Backup dos arquivos e estado anterior: `/home/backups/atualpecas/devolucoes-pelicula-20270102/` (`main.py.before`, `shopping_list.py.before`, `returns-panel.js.before`, `access-admin.js.before`, `index.html.before`, `fichario.css.before`, `pre_migration_backup.json`).
- Rollback de código: restaurar os `.before` nos locais correspondentes no container (`main.py`, `shopping_list.py`, `static/returns-panel.js`, `static/access-admin.js`, `static/index.html`), `chown 1000:1000`, reiniciar apenas `atual-pecas-basic-panel-primary-1` e aplicar o SQL de rollback.

## 6. Arquivos versionados

- `coletor-windows-20261231/main.py` (backend de devoluções/trocas, película, pagamento da diferença, settings).
- `coletor-windows-20261231/static/index.html` (cache-busting dos estáticos).
- Patches: `returns_film_difference_main_20270102.patch`, `returns_panel_pelicula_20270102.patch`, `access_admin_pelicula_20270102.patch`, `shopping_list_negativo_20270102.patch`.
- SQL: `returns_film_default_payment_20270102.sql`, `returns_film_default_payment_rollback_20270102.sql`.
- Documentação e `MANIFEST_SHA256.txt` atualizados; versão **1.5.0**.
