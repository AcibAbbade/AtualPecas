# Ajuste da barra “Pagamento do balcão” (02/01/2027)

**Escopo:** somente tela de vendas/balcão do painel (`atual-pecas-basic-panel-primary-1`, arquivos estáticos `sales-workbench.js`, `uniform-fields.css` e `index.html`). Sem alteração de backend, banco ou bot-api.

## O que foi ajustado
- A barra cinza **Pagamento do balcão** (fieldset `.sales-payment-fields`) agora:
  - fica compacta, com largura ajustada ao conteúdo (`width: fit-content`), limitada a 100% do card;
  - mantém todos os campos em uma única linha (`flex-wrap: nowrap`), sem quebrar para outra linha;
  - reduz altura, paddings, fonte do legend/rótulos (10 px) e controles (26 px de altura, fonte 11 px);
  - dá o **mesmo tamanho** a todos os campos (base 120 px, máximo 140 px, encolhimento proporcional quando há mais campos condicionais);
  - cobre também os campos condicionais **Recebido em R$**, **Crédito** e **Crédito usado em R$**, que permanecem dentro da mesma barra e com o mesmo tamanho dos demais.
- No JS (`salesDirectPrintFields`), os rótulos dos campos ganharam `<span>` para permitir controle de layout/truncamento sem alterar os valores ou handlers existentes.
- Regras CSS foram adicionadas ao final de `uniform-fields.css` com especificidade alta (`#app#app#app#app .sales-payment-fields... !important`) para prevalecer sobre o limite global de 30ch e sobre as regras de inputs numéricos do mesmo arquivo.
- Cache-busting atualizado no `index.html`:
  - `uniform-fields.css?rev=20270102-barra-pagamento-v1`
  - `sales-workbench.js?rev=20270102-barra-pagamento-v1`

## Arquivos e backup
- Backup antes da alteração e cópias finais: `/home/backups/atualpecas/barra-pagamento-balcao-20270102/` (`sales-workbench.js.before/.after`, `uniform-fields.css.before/.after`, `index.html.before/.after`).
- Cópias versionadas: `coletor-windows-20261231/static/sales-workbench.js`, `coletor-windows-20261231/static/uniform-fields.css`, `coletor-windows-20261231/static/index.html`.
- Patch: `coletor-windows-20261231/barra_pagamento_balcao_20270102.patch`.

## Validação
- `node --check` em `sales-workbench.js`: OK.
- Publicação dos 3 estáticos no container do painel, `chown 1000:1000`, hash local x produção conferido.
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
