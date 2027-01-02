# Canais WhatsApp — 4 aparelhos na mesma tela (01/01/2027)

**Tela:** Configurações → Atendimento Automático → Canais WhatsApp (rota interna `/painel-operacional/whatsapp-canais`, embutida no painel).
**Problema:** a tela recebia os 4 canais (WhatsApp 1, 2, 3 e 4), mas o layout usava miniaturas de celular em tamanho físico grande (`72mm × 146mm`), exibindo apenas 2 aparelhos por vez com rolagem; além disso o subtítulo contava só 3 (`slot < 4`), excluindo o WhatsApp 4 (Agente de impressão).

**Correção (em `whatsapp_canais_ui.py`):**
- Layout compacto no modo embutido (`body.embedded`): grade fixa de **4 colunas** (`repeat(4,minmax(0,1fr))`), miniaturas reduzidas (avatar, bolhas, botões, fontes e espaçamentos compactos) para caberem os 4 aparelhos na mesma área visível, sem rolagem interna.
- Subtítulo atualizado para **“Contagens reais de 4 canais (WhatsApp 1 a 4)”**.
- Em telas muito estreitas (`max-width: 560px`) a grade cai para 2 colunas para não espremer demais.
- O layout autônomo (fora do painel) permanece com as dimensões originais.

**Verificação em navegador autenticado:** 4 cartões `.phone` renderizados em 4 colunas (`140px` cada na janela de teste 800×600), todos na mesma tela; `scrollHeight == clientHeight (270)` — sem rolagem interna; contagem exibida “Contagens reais de 4 canais (WhatsApp 1 a 4)”; health `200 {"status":"ok","sessions":4}`. Nenhum dado foi alterado.

**Backup e versionamento:** `/home/backups/atualpecas/canais-4-aparelhos-20270101/` (`whatsapp_canais_ui.py.before` / `.after`); patch `coletor-windows-20261231/canais_whatsapp_4_aparelhos_20270101.patch`.
