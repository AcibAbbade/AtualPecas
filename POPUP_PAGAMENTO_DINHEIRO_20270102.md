# Popup “Digite o Valor recebido” — pagamento em dinheiro (02/01/2027)

**Escopo:** tela de vendas/balcão do painel (`atual-pecas-basic-panel-primary-1`), arquivos `static/sales-workbench.js`, `static/uniform-fields.css` e `static/index.html`. Sem alteração de backend, banco ou bot-api.

## Comportamento
- Ao selecionar **Dinheiro** na barra “Pagamento do balcão”, o campo inline de recebido foi removido e é aberto um **popup simples** com:
  - título **Digite o Valor recebido**;
  - botão **×** no canto superior direito (`aria-label="Fechar"`, `title="Fechar"`), que fecha o popup;
  - campo numérico de valor recebido, ocupando toda a largura útil do popup, com foco automático;
  - botões **Continuar** e **Alterar Forma de Pgt**.
- **Continuar:** valida valor numérico preenchido (`>= 0`), grava `cash_received` em `draft.directPayment`, fecha o popup e mantém o pagamento como Dinheiro. Se o popup foi aberto ao clicar em **Finalizar e imprimir**/Salvar sem valor preenchido, o Continuar retoma automaticamente a finalização/salvamento.
- **Alterar Forma de Pgt:** fecha o popup, limpa a forma de pagamento e o valor recebido, atualiza a barra para “Pagamento” e foca o select de pagamento.
- **× (Fechar):** apenas fecha o popup mantendo a seleção atual; se o valor ainda estiver vazio, ao clicar em Finalizar/Salvar o popup é reaberto.
- Trocar de Dinheiro para outra forma limpa `cash_received`; o popup não aparece para Pix/Crédito.
- A barra “Pagamento do balcão” mantém os 5 controles iguais (Vendedor, Pagamento, Cancelar, Salvar, Finalizar e imprimir; ~73,9 × 38 px no padrão), sem campo inline extra.

## Ajuste visual (02/01/2027)
- Barra de títulos do popup agora acompanha a paleta ativa: usa `linear-gradient(100deg, var(--ap-gradient-light), var(--ap-gradient-deep))` com texto/borda em `var(--ap-accent)` (ex.: tema rosa → degradê rosa com texto magenta).
- Botão **× Fechar** sem cor de fundo, sem gradiente, sem borda e sem sombra; apenas o caractere na cor da paleta.
- Altura da barra de títulos reduzida para **33 px** (padding 4 px 10 px, título 14 px, botão × 24 × 24 px).
- Input numérico sem setas nativas (`appearance:textfield` e spin buttons ocultos), mantendo largura total e foco.
- Cache-busting `uniform-fields.css?rev=20270102-popup-paleta-v2`; backups `popup-paleta-20270102` e `popup-paleta-v2-20270102`; patch `popup_paleta_20270102.patch`.

## Arquivos e backup
- Backup antes da alteração: `/home/backups/atualpecas/pagamento-dinheiro-popup-20270102/` (`sales-workbench.js.before/.after`, `uniform-fields.css.before/.after`, `index.html.before/.after`).
- Patch: `coletor-windows-20261231/popup_pagamento_dinheiro_20270102.patch`.
- Cache-busting: `sales-workbench.js?rev=20270102-pagamento-dinheiro-popup-v1` e `uniform-fields.css?rev=20270102-pagamento-dinheiro-popup-v2`.

## Validação
- `node --check` em `sales-workbench.js`: OK.
- Observação no navegador (recarga com `ignoreCache`): selecionar Dinheiro abre o popup 324 px de largura com título, ×, input full width (294 px), botões Continuar/Alterar Forma de Pgt; `Continuar` com valor 100 fecha e grava `cash_received="100"`; `×` fecha mantendo Dinheiro; `Alterar Forma de Pgt` limpa a forma e volta ao texto “Pagamento”; trocar para Pix remove o valor recebido.
- Painel reiniciado apenas `atual-pecas-basic-panel-primary-1`; `/health` → `{"status":"ok","service":"Atual Peças · Painel Operacional"}`.

## Rollback
```bash
BK=/home/backups/atualpecas/pagamento-dinheiro-popup-20270102
C=atual-pecas-basic-panel-primary-1
docker cp "$BK/sales-workbench.js.before" "$C:/app/app/static/sales-workbench.js"
docker cp "$BK/uniform-fields.css.before" "$C:/app/app/static/uniform-fields.css"
docker cp "$BK/index.html.before" "$C:/app/app/static/index.html"
docker exec "$C" chown 1000:1000 /app/app/static/sales-workbench.js /app/app/static/uniform-fields.css /app/app/static/index.html
docker restart "$C"
```
