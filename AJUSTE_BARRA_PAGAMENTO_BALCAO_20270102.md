# Ajuste da barra “Pagamento do balcão” (02/01/2027)

**Escopo:** somente tela de vendas/balcão do painel (`atual-pecas-basic-panel-primary-1`, arquivos estáticos `sales-workbench.js`, `uniform-fields.css` e `index.html`). Sem alteração de backend, banco ou bot-api.

## Revisão final v5 — títulos dentro dos campos e altura igual aos botões (02/01/2027)
- Os **títulos agora ficam dentro dos próprios controles**: o select de vendedor mostra **Vendedor** (em vez de “Escolha”), o de pagamento mostra **Pagamento** (em vez de “Escolha”); os condicionais mostram **Recebido R$**, **Crédito** e **Crédito usado** como placeholder/primeira opção.
- As duas caixas de lista suspensa (e os demais controles condicionais) têm **38 px de altura**, exatamente a mesma altura do botão **Cancelar** e dos demais botões.
- **Todos os botões** (Cancelar, Salvar, Finalizar e imprimir) e todos os campos são padronizados em largura e altura pela grade da barra (`grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr)`): padrão 5 itens com ~73,9 × 38 px; com Dinheiro 6 itens com ~60,8 × 38 px; sem overflow.
- Layout final em `uniform-fields.css` v4/v5 (sobrescrevendo as revisões anteriores) e `sales-workbench.js` com `<option>` iniciais Vendedor/Pagamento/Crédito, `placeholder` nos campos numéricos e `aria-label` nos controles; labels `<span>` ficam ocultas visualmente (`display:none`).
- Cache-busting final: `uniform-fields.css?rev=20270102-barra-pagamento-v5` e `sales-workbench.js?rev=20270102-barra-pagamento-v4`.

## O que foi ajustado (revisão v3 — 02/01/2027)
- A barra cinza **Pagamento do balcão** (fieldset `.sales-payment-fields`) agora reúne **todos os controles** (campos e ações) em uma única linha:
  - **Vendedor**, **Pagamento**, **Cancelar**, **Salvar** e **Finalizar e imprimir** dentro da mesma barra cinza; quando aparecem condicionais, **Recebido R$**, **Crédito** e **Crédito usado** também entram nela;
  - todos com **exatamente a mesma largura e altura** (`flex: 1 1 0`, `width: auto`, `min-width: 0`, `height: 38px`, mesmo padding/border) — na tela atual cada item mede ~74 × 38 px (5 itens) e ~61 × 38 px (6 itens com Dinheiro), sem overflow;
  - barra com largura 100% do card (limitada a 100%) e altura reduzida (~56 px), padding/respiro compactos;
  - controles (selects/inputs) com 24 px de altura e fonte 9 px; botões com 38 px de altura e fonte 9 px (texto quebra em 2 linhas quando necessário); rótulos com 9 px; legend 10 px;
  - os botões deixaram de ficar abaixo da barra no modo pagamento do balcão (`salesOrderActionsMarkup` agora é incluído dentro do fieldset quando `salesDirectPrintReady && source='balcao'`), mantendo o mesmo comportamento/disabled/onclick.
- No JS (`salesDirectPrintFields`), os rótulos dos campos ganharam `<span>` e os textos de exibição foram compactados (`Recebido R$`, `Crédito usado`).
- Regras CSS foram adicionadas ao final de `uniform-fields.css` com especificidade alta (`#app#app#app#app .sales-payment-fields... !important`) para prevalecer sobre o limite global de 30ch e sobre as regras de inputs numéricos do mesmo arquivo.
- Cache-busting atualizado no `index.html`:
  - `uniform-fields.css?rev=20270102-barra-pagamento-v3`
  - `sales-workbench.js?rev=20270102-barra-pagamento-v3`

## Arquivos e backup
- Backup original antes da alteração: `/home/backups/atualpecas/barra-pagamento-balcao-20270102/`.
- Backups intermediários/finais: `/home/backups/atualpecas/barra-pagamento-balcao-v2-20270102/` (antes da inclusão dos botões) e `/home/backups/atualpecas/barra-pagamento-balcao-v3-20270102/` (antes da revisão final das larguras iguais), cada um com `.before/.after` de `sales-workbench.js`, `uniform-fields.css` e `index.html`.
- Cópias versionadas: `coletor-windows-20261231/static/sales-workbench.js`, `coletor-windows-20261231/static/uniform-fields.css`, `coletor-windows-20261231/static/index.html`.
- Patch: `coletor-windows-20261231/barra_pagamento_balcao_20270102.patch`.

## Validação
- `node --check` em `sales-workbench.js`: OK.
- Publicação dos 3 estáticos no container do painel, `chown 1000:1000`, hash local x produção conferido.
- Observação no navegador (com `ignoreCache`, viewport 1116 px, card 428 px):
  - padrão (Vendedor, Pagamento, Cancelar, Salvar, Finalizar e imprimir): barra 406 × 56 px, 5 itens iguais ~73,9 × 38 px, todos dentro, sem overflow horizontal;
  - com Pagamento = Dinheiro (6 itens): barra 406 × 56 px, todos ~60,8 × 38 px, dentro, sem overflow.
- Painel reiniciado apenas `atual-pecas-basic-panel-primary-1`; `/health` → `{"status":"ok","service":"Atual Peças · Painel Operacional"}`.
- Nenhuma alteração em banco, bot-api ou outras stacks.

## Rollback
```bash
BK=/home/backups/atualpecas/barra-pagamento-balcao-20270102
C=atual-pecas-basic-panel-primary-1
docker cp "$BK/sales-workbench.js.before" "$C:/app/app/static/sales-workbench.js"
docker cp "$BK/uniform-fields.css.before" "$C:/app/app/static/uniform-fields.css"
docker cp "$BK/index.html.before" "$C:/app/app/static/index.html"
docker exec "$C" chown 1000:1000 /app/app/static/sales-workbench.js /app/app/static/uniform-fields.css /app/app/static/index.html
docker restart "$C"
```
