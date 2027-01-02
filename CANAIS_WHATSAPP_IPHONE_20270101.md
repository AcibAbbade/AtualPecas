# Canais WhatsApp — molduras de iPhone e uso do espaço disponível (01/01/2027)

**Problema relatado:** os 4 aparelhos estavam esmagados/quadrados e centralizados, sem parecer iPhone nem usar o espaço disponível.

**Correção aplicada:**
- **Moldura de iPhone restaurada no modo embutido:** cantos arredondados proporcionais (`13% / 6.5%`), bezel preto interno, moldura metálica em gradiente, ilha dinâmica com câmera, botões laterais (volume/power), tela interna arredondada.
- **Proporção real:** `aspect-ratio: 9 / 18.5` (≈ 2,06 — mesma proporção do iPhone original da tela, 146mm × 72mm).
- **Uso total do espaço:** 4 colunas em `minmax(0,1fr)` ocupando 100% da largura do iframe; conteúdo interno dimensionado em `cqw` (container query) para escalar junto com o tamanho do aparelho — fica real-size em monitores largos e proporcional em janelas menores, sem esmagar texto/ícones.
- **Sem centralização/sobras:** removidos padding/margens internos excessivos do card de canais e do conteúdo Fiori; o iframe agora ocupa toda a largura útil do workspace.
- **Cabeçalho Fiori compacto:** título/subtítulo à esquerda e seletor “Função do atendimento” à direita, subtítulo curto, shellbar mais baixa; iframe com altura `calc(100dvh - 195px)` para os 4 aparelhos aparecerem inteiros.
- Abaixo de 520px de largura a grade cai para 2 colunas (celular).

**Verificação em navegador autenticado (800×600):**
- 4 aparelhos em 4 colunas: `159×327px` cada (CSS; 318×654 físicos), proporção `2.06`.
- Iframe com `678px` de largura ocupando a área útil; `scrollHeight == clientHeight (405)` — sem rolagem interna; nenhum corte nos aparelhos.
- Contagem “Contagens reais de 4 canais (WhatsApp 1 a 4)”; status e ações (Desligar/Conectar/Configurações) visíveis nos 4.
- Demais funções do Atendimento Automático mantêm o frame Fiori compacto; abas Geral/Pedidos/Catálogo/Backup seguem organizadas; sem erros de console (só `/favicon.ico` 404 global).

**Backup:** `/home/backups/atualpecas/canais-iphone-20270101/` (`whatsapp_canais_ui.py.before/after`, `fiori-launchpad-automatico.css.before/after`, `index.html.before/after`).
**Patch:** `coletor-windows-20261231/canais_whatsapp_iphone_20270101.patch`.
