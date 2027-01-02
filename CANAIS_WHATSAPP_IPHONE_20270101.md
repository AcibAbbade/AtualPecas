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

## Revisão 2 — iPhones integrados diretamente à tela (01/01/2027)

- **Sem aparência de segunda janela:** o iframe de Canais WhatsApp passou a ser transparente/sem borda/caixa (`body.embedded` transparente, card e shell sem padding/borda/fundo); o conteúdo agora fica diretamente sobre o fundo claro da página de Configurações. As abas internas “Canais e recebedor de pedidos / Auditoria de fallbacks” foram reestilizadas como botões arredondados azuis Fiori.
- **Espaçamento maior:** grade com `gap: 2.25cqw` (~15px na janela de teste) e padding lateral de `1.5cqw` para não encostar nas bordas/botões laterais.
- **Moldura mais realista:** gradiente metálico mais contrastado (prata/titânio), anel interno preto, bezel mais fino, ilha dinâmica com lente da câmera, três botões laterais à esquerda (ação + volume) e botão de energia à direita, cantos `14.5% / 7.2%` e sombra externa.
- **Verificação:** 4 iPhones `150×308px` (proporção 2,06), espaçamento 15px, iframe transparente (`innerBg` transparente) ocupando 700px de largura, `scrollHeight == clientHeight (422)`, nenhum corte/rolagem interna; título e textos legíveis no fundo claro.
- Backup desta revisão: `/home/backups/atualpecas/canais-iphone-v2-20270101/`; patch `coletor-windows-20261231/canais_whatsapp_iphone_integrado_20270101.patch`.

## Revisão 3 — moldura mais fina (01/01/2027)

- Reduzida a espessura da moldura no modo embutido: padding externo de `.9cqw` → `.42cqw`, bezel da tela de `.72cqw` → `.42cqw` e anéis internos de `.28/.7/.95cqw` → `.1/.26/.4cqw`; botões laterais também mais finos (`.55cqw` → `.4cqw`).
- Mantidos o gradiente metálico prata/titânio, cantos arredondados, ilha dinâmica com câmera, proporção 9:18,5, espaçamento entre aparelhos e layout integrado à página.
- Verificado no navegador: 4 iPhones com moldura visivelmente mais fina, sem cortes ou rolagem interna.
- Patch: `coletor-windows-20261231/canais_whatsapp_iphone_moldura_fina_20270101.patch`; backup `/home/backups/atualpecas/canais-iphone-v3-20270101/`.

## Revisão 4 — botões laterais realistas (01/01/2027)

- Cada iPhone agora tem botões laterais individuais (elementos próprios): **botão de ação**, **volume cima**, **volume baixo** à esquerda e **energia** + **botão de câmera** (lado direito, abaixo) à direita.
- Acabamento metálico com gradiente (escuro → prata → branco → sombra), borda escura fina, brilho interno e sombra projetada, com alturas e posições distintas como no aparelho real.
- Pseudos antigos desativados no modo embutido; 5 botões por aparelho (verificado: 5 em cada um dos 4 iPhones).
- Patch: `coletor-windows-20261231/canais_whatsapp_iphone_botoes_laterais_20270101.patch`; backup `/home/backups/atualpecas/canais-iphone-v4-20270101/`.

## Revisão 5 — status real de conexão (01/01/2027)

- A tela Canais WhatsApp passou a consultar o status real das sessões `atual`, `atual-02` e `atual-03` no WAHA/GOWS (`/api/sessions?all=true`), usando `WORKING` = Conectado; o `atual-04` já usava `receiver_connection`. Em caso de falha da consulta, mantém o critério anterior como fallback.
- Verificação direta no WAHA: todas as 4 sessões `WORKING` — WhatsApp 1 (5512978124606), WhatsApp 2 (5512991066800), WhatsApp 3 (5512981887311) e WhatsApp 4 (5512991350730).
- Tela confirmada no navegador: os 4 cartões exibem “Conectado” (verde).
- Patch: `coletor-windows-20261231/canais_whatsapp_status_real_20270101.patch`; backup `/home/backups/atualpecas/canais-status-real-20270101/`.

## Revisão 6 — contagem real de mensagens por canal (01/01/2027)

- **Causa do número errado:** a API agrupava as mensagens por `phone_e164` (telefone do cliente) e usava esse subconjunto como se fosse o canal, reduzindo drasticamente “Recebidas”, “Respostas do bot” e “Total”.
- **Correção:** contagem por `ops.attendances.session` (a sessão do canal). O histórico completo vem de agregação SQL por sessão e o mês corrente de `ops.attendance_messages`; o WhatsApp 4 continua com `print_agent_queue` (70 pedidos/mensagens recebidas).
- **Números reais exibidos (01/01/2027):**
  - WhatsApp 1 (`atual`): **104.460** mensagens no total · 64.287 recebidas · 21.962 respostas do bot · 12 no mês (6 recebidas, 3 respostas, 1 fallback)
  - WhatsApp 2 (`atual-02`): **106.954** mensagens no total · 64.243 recebidas · 21.662 respostas do bot · 16 no mês (8 recebidas, 4 respostas, 1 fallback)
  - WhatsApp 3 (`atual-03`): **67.757** mensagens no total · 41.636 recebidas · 13.051 respostas do bot · 6 no mês (3 recebidas, 1 resposta, 1 fallback)
  - WhatsApp 4 (`atual-04`): **70** pedidos/mensagens recebidas no coletor · 14 vinculados · 56 sem vínculo · 11 cupons preparados
- Tela confirmada no navegador: totais históricos no cartão principal e “no mês · hoje” no detalhe, sem rolagem interna.
- Patch: `coletor-windows-20261231/canais_whatsapp_contagem_real_20270101.patch`; backup `/home/backups/atualpecas/canais-contagem-real-20270101/`.

## Revisão 7 — rótulo “Mensagens” (01/01/2027)

- Alterado o rótulo do segundo balão dos canais WhatsApp 1, 2 e 3 de **“Respostas do bot”** para **“Mensagens”**; valores e subtítulo “X no mês corrente” mantidos.
- Verificado no navegador nos 4 cartões; patch `canais_whatsapp_rotulo_mensagens_20270101.patch`; backup `/home/backups/atualpecas/canais-rotulo-mensagens-20270101/`.

## Revisão 8 — selo “Conectado” removido (01/01/2027)

- O texto/selo “Conectado” foi removido dos cartões dos 4 canais. Quando um canal estiver desconectado, o aviso de status (amarelo) continua aparecendo automaticamente para alertar o operador.
- Verificado no navegador: nenhum dos 4 cartões exibe “Conectado”; layout mantido.
- Patch: `canais_whatsapp_remover_conectado_20270101.patch`; backup `/home/backups/atualpecas/canais-remover-conectado-20270101/`.

## Revisão 9 — avatar (foto/logotipo da vendedora) maior (01/01/2027)

- Aumentado o avatar de cada vendedora de `9,5cqw` para `12,8cqw` (~88px na janela de teste, antes ~66px), com leve sombra e ícone interno proporcional (`7,8cqw`); layout continua sem rolagem interna.
- Patch: `canais_whatsapp_avatar_maior_20270101.patch`; backup `/home/backups/atualpecas/canais-avatar-maior-20270101/`.

## Revisão 10 — WhatsApp 4 renomeado para Coletor (01/01/2027)

- O cartão do WhatsApp 4 agora exibe a etiqueta **“Coletor”** (mantendo “Agente de impressão” como nome) e o subtítulo passou para “Contagens reais de 4 canais (WhatsApp 1 a 3 + Coletor)”.
- Verificado no navegador: tags “WhatsApp 1”, “WhatsApp 2”, “WhatsApp 3” e “Coletor”.
- Patch: `canais_whatsapp_coletor_20270101.patch`; backup `/home/backups/atualpecas/canais-renomear-coletor-20270101/`.

## Revisão 11 — número conectado e custo estimado por número (01/01/2027)

- Ao lado de “WhatsApp 1/2/3” e “Coletor” agora aparece o número conectado real da sessão: `+55 (12) 97812-4606`, `+55 (12) 99106-6800`, `+55 (12) 98188-7311` e `+55 (12) 99135-0730` (obtidos do `me` do WAHA/GOWS e do receptor configurado).
- Abaixo de “TOTAL DE MENSAGENS” foi exibido **CUSTO ESTIMADO*** por número, considerando `R$ 0,08 por mensagem enviada` (referência WhatsApp Business API; a recebida não é cobrada):
  - WhatsApp 1: R$ 3.213,84 (40.173 enviadas)
  - WhatsApp 2: R$ 3.416,88 (42.711 enviadas)
  - WhatsApp 3: R$ 2.089,68 (26.121 enviadas)
  - Coletor: R$ 0,32 (4 mensagens enviadas no outbox do assistente)
- A tarifa estimada aparece no subtítulo: “custo estimado R$ 0,08/msg enviada”; tooltip no campo detalha que tarifas variam por categoria/país.
- Verificado no navegador: números e custos visíveis nos 4 cartões, sem corte/rolagem (`scrollHeight == clientHeight`).
- Patch: `coletor-windows-20261231/canais_whatsapp_numero_custo_20270101.patch`; backup `/home/backups/atualpecas/canais-numero-custo-20270101/`.

## Revisão 12 — totais dos últimos 30 dias e dia corrente nos balões (01/01/2027)

- **Dentro da moldura (balões):** passou a mostrar somente o dia de hoje:
  - WhatsApp 1: Recebidas **6** hoje · Mensagens **3** hoje
  - WhatsApp 2: Recebidas **8** hoje · Mensagens **4** hoje
  - WhatsApp 3: Recebidas **3** hoje · Mensagens **1** hoje
  - Coletor: Pedidos recebidos **8** hoje (0 sem vínculo · 8 vinculados · 8 cupons preparados hoje)
- **TOTAL DE MENSAGENS · 30 DIAS** (últimos 30 dias, por sessão/canal):
  - WhatsApp 1: **57.889**
  - WhatsApp 2: **31.263**
  - WhatsApp 3: **27.347**
  - Coletor: **70**
- **Custo estimado*** recalculado sobre as mensagens **enviadas nos últimos 30 dias** (R$ 0,08/msg): WhatsApp 1 **R$ 1.725,68**; WhatsApp 2 **R$ 902,96**; WhatsApp 3 **R$ 779,52**; Coletor **R$ 0,32**.
- Subtítulo atualizado: “4 canais (WhatsApp 1 a 3 + Coletor) · últimos 30 dias · custo est. R$ 0,08/msg enviada”. Sem corte/rolagem (`scrollHeight == clientHeight`).
- Patch: `coletor-windows-20261231/canais_whatsapp_30dias_hoje_20270101.patch`; backup `/home/backups/atualpecas/canais-30dias-hoje-20270101/`.

## Revisão 13 — fonte do custo estimado menor (01/01/2027)

- Reduzida a fonte da linha “CUSTO ESTIMADO*” nos cartões: rótulo de `0,72cqw` para `0,6cqw` e valor de `1,25cqw` para `1,02cqw`.
- Patch: `coletor-windows-20261231/canais_whatsapp_fonte_custo_20270101.patch`; backup `/home/backups/atualpecas/canais-fonte-custo-20270101/`.

## Revisão 14 — custo estimado por mensagens de serviço (conversas iniciadas pelo cliente) (01/01/2027)

- **Referência real (Meta/WhatsApp Business Platform, out/2026 em diante):** só mensagens da empresa para o cliente são cobradas; mensagens do cliente são gratuitas. Mensagens de **serviço** (resposta da empresa em até 24h após o cliente iniciar a conversa) custam **R$ 0,035** por mensagem entregue após **1.000 mensagens grátis/mês por número**.
- **Cálculo real no banco:** mensagens de saída dos últimos 30 dias dentro da janela de 24h aberta por mensagem do cliente (`ops.attendance_messages`, por `attendance_id`) menos 1.000 grátis/mês × R$ 0,035.
  - WhatsApp 1: 21.563 mensagens de serviço (5.164 conversas iniciadas pelo cliente) → 20.563 cobradas → **R$ 719,71**
  - WhatsApp 2: 11.286 mensagens de serviço (1.962 conversas) → 10.286 cobradas → **R$ 360,01**
  - WhatsApp 3: 9.744 mensagens de serviço (1.752 conversas) → 8.744 cobradas → **R$ 306,04**
  - Coletor: 4 mensagens de serviço no outbox (dentro dos 1.000 grátis) → **R$ 0,00**
- Subtítulo atualizado: “30 dias · custo est. serviço R$ 0,035/msg (1.000 grátis/mês)”; tooltip detalha mensagens de serviço, franquia, cobradas e tarifa.
- Patch: `coletor-windows-20261231/canais_whatsapp_custo_servico_20270101.patch`; backup `/home/backups/atualpecas/canais-custo-servico-20270101/`.

## Revisão 15 — botões laterais menos salientes (01/01/2027)

- Reduzida a saliência dos botões laterais: largura `0,55cqw` → `0,38cqw` (câmera `0,46` → `0,32`), deslocamento para fora `-0,72cqw` → `-0,46cqw` (câmera `-0,38`), borda e sombra menores — agora ficam quase rentes à lateral metálica.
- Patch: `coletor-windows-20261231/canais_whatsapp_botoes_reduzidos_20270101.patch`; backup `/home/backups/atualpecas/canais-botoes-reduzidos-20270101/`.

## Revisão 16 — cabeçalho sem redundância (01/01/2027)

- Barra superior preta agora exibe apenas **“Configurações”** (antes “Configurações · Canais WhatsApp”).
- Barra Fiori azul: **“ATUAL PEÇAS · Atendimento Automático”** (removido “Configurações ·” repetido).
- Título da página: nome da função (ex.: **“Canais WhatsApp”** / “Painel e respostas”), sem repetição.
- Ocultação de títulos internos repetidos ajustada para continuar funcionando com o novo título do topo.
- Patch: `coletor-windows-20261231/canais_whatsapp_cabecalho_sem_redundancia_20270101.patch`; backup `/home/backups/atualpecas/canais-cabecalho-sem-redundancia-20270101/`.

## Revisão 17 — remover títulos redundantes e botões de função na mesma linha (01/01/2027)

- Na tela Canais WhatsApp foram removidos o título “Canais WhatsApp” e o subtítulo “Atendimento automático do WhatsApp.” (ficam apenas a barra Fiori “ATUAL PEÇAS · Atendimento Automático” e a linha de controles).
- Os botões de função **“Canais e recebedor de pedidos”** e **“Auditoria de fallbacks”** foram movidos para o cabeçalho da página, na **mesma linha** de “Função do atendimento” (estilo pílula azul Fiori, com alternância funcionando via iframe).
- As abas internas duplicadas do iframe foram ocultadas no modo embutido; seletor compactado (8rem) para caber tudo na mesma linha sem quebra e sem corte de texto.
- Verificado no navegador: seletor e botões em `y=152/156`, alternância para “Auditoria de fallbacks” funcionando; títulos removidos; layout sem rolagem.
- Patch: `coletor-windows-20261231/canais_whatsapp_cabecalho_botoes_linha_20270101.patch`; backup `/home/backups/atualpecas/canais-cabecalho-botoes-linha-20270101/`.

## Revisão 18 — período selecionável, Custos API Oficial, balões e comandos (01/01/2027)

- **Caixa suspensa “Período”** adicionada na tela: **7 dias, 30 dias, 90 dias, 6 meses, 1 ano**. A escolha recalcula o **TOTAL DE MENSAGENS** e os **CUSTOS API OFICIAL** de cada canal (os balões internos continuam mostrando somente hoje).
- **Cálculo dos Custos API Oficial:** mensagens de serviço (respostas da empresa em até 24h após conversa iniciada pelo cliente) agregadas por mês; cada mês tem franquia de 1.000 mensagens grátis por número; acima disso, R$ 0,035 por mensagem. Mensagens do cliente são gratuitas.
  - Exemplos (30 dias): WhatsApp 1 **R$ 719,39** (total 57.883), WhatsApp 2 **R$ 359,73** (31.263), WhatsApp 3 **R$ 305,94** (27.347), Coletor **R$ 0,00** (70).
  - 7 dias: total 9.419 e custo R$ 76,93 no WhatsApp 1 (franquia de dezembro + janeiro considerada por mês).
- **Rótulo alterado:** “CUSTO ESTIMADO*” → **“CUSTOS API OFICIAL”** (subtítulo e tooltip atualizados).
- **Balões redesenhados:** cartões arredondados com sombra, borda/realce azul para “Recebidas” e verde para “Mensagens”, números maiores e etiqueta “HOJE” destacada.
- **Comandos ajustados:** botões “Desligar” (vermelho), “Conectar” (neutro) e “Conectar QR” (sem quebra de texto), “Configurações” em largura total; seletor de período em pílula; linha “TOTAL DE MENSAGENS · período” sem quebra.
- Verificado no navegador: troca 30 → 7 dias recalcula totais/custos; sem cortes/rolagem (`scrollHeight == clientHeight`); health `200 {"status":"ok","sessions":4}`.
- Patch: `coletor-windows-20261231/canais_whatsapp_periodo_custos_api_20270101.patch`; backup `/home/backups/atualpecas/canais-periodo-custos-20270101/`.

## Revisão 19 — botões “Canais” e “Fallback” e todos os comandos na mesma linha (01/01/2027)

- Botões renomeados: **“Canais e recebedor de pedidos” → “Canais”** e **“Auditoria de fallbacks” → “Fallback”**, ambos com o mesmo tamanho (86×30px, largura fixa de 5,4rem, altura 30px).
- O seletor **Período** foi movido do iframe para o cabeçalho da página, ao lado de “Função do atendimento” e dos botões; agora todos os comandos ficam na **mesma linha** (Função do atendimento · Período · Canais · Fallback), com selects de 30px de altura.
- O seletor do cabeçalho controla o cálculo no iframe via `setChannelPeriod`; testado 30 → 7 dias: total 9.419 e custo R$ 76,93 no WhatsApp 1.
- Barra de período duplicada dentro do iframe removida; layout sem rolagem.
- Patch: `coletor-windows-20261231/canais_whatsapp_comandos_mesma_linha_20270101.patch`; backup `/home/backups/atualpecas/canais-comandos-mesma-linha-20270101/`.

## Revisão 20 — mensagem resumida com total dos 4 canais e valor estimado da API Oficial (01/01/2027)

- A linha abaixo dos comandos foi resumida e agora mostra, conforme o **Período** selecionado:
  - **Total dos 4 canais** em mensagens (soma de WhatsApp 1–3 + Coletor).
  - **Valor estimado para usar a API Oficial do WhatsApp** (soma dos custos dos 4 canais).
  - Explicação do cálculo em texto menor: respostas de serviço em até 24h, 1.000 grátis/mês por número, R$ 0,035 por mensagem excedente e mensagens recebidas do cliente gratuitas, com data/hora de atualização.
- Backend passou a devolver `totais.total_periodo`, `servico_periodo`, `gratuitas_periodo`, `mensagens_cobradas_periodo` e `custo_estimado`.
- Exemplos: 30 dias → **116.565 mensagens** e **R$ 1.385,06**; 7 dias → **18.583 mensagens** e **R$ 108,40**.
- Verificado no navegador: troca 30 → 7 dias atualiza o texto; sem rolagem/cortes.
- Patch: `coletor-windows-20261231/canais_whatsapp_mensagem_resumo_20270101.patch`; backup `/home/backups/atualpecas/canais-mensagem-resumo-20270101/`.

## Revisão 21 — rótulo “Selecione”, campo reduzido e padronizado (01/01/2027)

- O rótulo **“Função do atendimento”** foi alterado para **“Selecione”** no cabeçalho da tela de Canais WhatsApp (com `aria-label` “Selecione a função do atendimento”).
- O campo de seleção foi reduzido de ~205px para **152px (9,5rem)** e padronizado com o seletor de Período e os botões: altura **30px**, fonte **0,68rem (10,88px) em negrito**, cor azul Fiori `#0b5c8f`, borda `#b8cfe0`, raio 4px e mesmo padding.
- Verificado no navegador: todos os comandos continuam na mesma linha, sem rolagem (`scrollHeight == clientHeight`).
- Patch: `coletor-windows-20261231/canais_whatsapp_selecione_campo_padronizado_20270101.patch`; backup `/home/backups/atualpecas/canais-selecione-campo-padronizado-20270101/`.

## Revisão 22 — espaço de uma linha e textos centralizados (01/01/2027)

- A linha de resumo (total dos 4 canais + valor estimado da API Oficial) e a explicação do cálculo ficaram em colunas empilhadas, **centralizadas** (`text-align: center`).
- Adicionado **espaço equivalente a uma linha** (`gap: 1.3em`) entre os dois textos.
- Verificado no navegador: `flex-direction: column`, `align-items: center`, `gap: 13,7px`, sem rolagem/cortes.
- Patch: `coletor-windows-20261231/canais_whatsapp_mensagem_espaco_centralizada_20270101.patch`; backup `/home/backups/atualpecas/canais-mensagem-espaco-centralizada-20270101/`.

## Revisão 23 — validação das tarifas oficiais da Meta (01/01/2027, sem alteração de código)

- Conferida a página oficial de preços da Meta (atualizada em 01/10/2026) e o rate card oficial em BRL (linha Brasil):
  - Marketing **R$ 0,3217**; Utility **R$ 0,035**; Authentication **R$ 0,035**; **Service R$ 0,035**; Meta Business Agent por tokens (US$ 2,00/1M tokens).
  - **1.000 mensagens de serviço entregues grátis por número comercial por mês**, sem acúmulo, com cobrança a partir da 1.001ª; apenas mensagens **entregues** são cobradas; mensagens do cliente para a empresa são gratuitas.
  - Mensagens de serviço voltaram a ser cobradas em 01/10/2026 (eram gratuitas desde 11/2024).
- Conclusão: o cálculo exibido no painel (R$ 0,035 por mensagem de serviço excedente, 1.000 grátis/mês por número) está correto para a API Oficial da Meta no Brasil. A fatura real pode ser ligeiramente menor (mensagens não entregues não são cobradas; janela gratuita de anúncios CTWA) ou maior apenas com impostos/BSP, marketing (R$ 0,3217) ou Meta Business Agent.
- Fontes: `https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing?locale=pt_BR` e `https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing/non-template-messages`.

## Revisão 24 — eliminar barra de rolagem nos 4 canais (02/01/2027)

- Reduzido espaçamento interno dos 4 iPhones para caberem na tela sem rolagem:
  - **iframe**: altura de `calc(100dvh - 178px)` → `calc(100dvh - 200px)`, `min-height 348px` → `320px`, `max-height 800px` → `750px`.
  - **embedded .wrap**: `gap 2.25cqw` → `1.5cqw`, `padding .7cqw 1.5cqw .9cqw` → `.5cqw 1cqw .7cqw`.
  - **phone**: `padding .42cqw` → `.35cqw`.
  - **display**: `padding 1.2cqw 1.5cqw 1.35cqw` → `1cqw 1.2cqw 1.1cqw`, `gap .55cqw` → `.45cqw`.
  - **notch**: `margin .15cqw auto .55cqw` → `.1cqw auto .4cqw`.
  - **avatar**: `margin 1cqw auto 1.2cqw` → `.8cqw auto 1cqw`.
  - **bubble**: `padding .85cqw 1.05cqw` → `.75cqw .95cqw`.
  - **total**: `padding-top .5cqw` → `.4cqw`, `gap .4cqw` → `.3cqw`.
  - **acoes/receiver-actions**: `gap .45/.4cqw` → `.35cqw`.
  - **atualizado**: margin/gap reduzidos.
- Verificado: health `200 {"status":"ok","sessions":4}`; layout sem scroll esperado.
- Patch: `coletor-windows-20261231/canais_whatsapp_sem_scroll_20270102.patch`; backup `/home/backups/atualpecas/canais-no-scroll-20270102/`.

## Revisão 25 — correção definitiva de altura (sem rolagem) (02/01/2027)

- **Causa:** o CSS completo do Fiori (`fiori-launchpad-automatico.css`, 17.980 bytes) havia sido sobrescrito no container por uma cópia antiga de 7 KB, perdendo as regras de largura/altura dos canais; além disso, a última regra de altura do iframe ainda usava `calc(100dvh - 178px)`, que deixava o conteúdo ultrapassar o `main` em ~38px e exibia barra de rolagem.
- **Correção:** restaurado o CSS completo e ajustada a regra final do iframe para `height: calc(100dvh - 220px)`, `min-height: 360px`, `max-height: 760px` (e `calc(100dvh - 240px)` em telas ≤640px). Cache-busting atualizado no `index.html` para `fiori-launchpad-automatico.css?rev=fiori-automatico-20270101-v16`.
- Verificado no navegador (1116×934): `outerScrollables=[]`, `innerScrollables=[]`, `innerDoc=[714,714]`, 4 iPhones sem clipping; `atualizado` centralizado abaixo dos aparelhos. Teste de largura 678px com altura 380px: conteúdo interno 370px, sem rolagem.
- Patch: `coletor-windows-20261231/canais_whatsapp_sem_scroll_v2_20270102.patch`; backup `/home/backups/atualpecas/canais-resumo-abaixo-20270102/`.

## Revisão 26 — resumo movido para abaixo dos iPhones (02/01/2027)

- A linha-resumo (`30 dias · Total dos 4 canais: ... · Valor estimado para usar a API Oficial do WhatsApp: ...`) e a explicação do cálculo foram movidas para **abaixo dos 4 iPhones**, dentro do painel Canais (continuam centralizadas, com uma linha de espaço entre os textos).
- Verificado no navegador: `atualizado.y=478` após `phonesBottom=468`, texto centralizado, sem rolagem externa/interna.

## Revisão 27 — textos maiores, duas linhas de espaço e iPhones mais abaixo (02/01/2027)

- Aumentada a fonte do resumo e da explicação em **+2 pt**: resumo `0,6rem` → `0,77rem` (12,32px) e explicação `0,58rem` → `0,75rem` (12px).
- Adicionado **espaço de duas linhas em branco** entre o resumo e a explicação e abaixo de cada texto (`gap/margin-bottom: 2.4em` ≈ 29px; verificado `gap=29,57px`, `resumo margin-bottom=29,57px`, `explica margin-bottom=28,8px`).
- Adicionado **espaço de 4 linhas na parte superior dos iPhones** (`padding-top: calc(.5cqw + 4em)` = 60,98px), fazendo os 4 aparelhos descerem (`phoneTop=61px`); em iframes com altura ≤560px há regra compacta para continuar sem rolagem.
- Verificado no navegador (1116×934): `outerScroll=[]`, `innerScroll=[]`, `innerDoc=[714,714]`, 4 iPhones sem clipping; texto centralizado abaixo dos aparelhos.
- Patch: `coletor-windows-20261231/canais_whatsapp_texto_espacado_20270102.patch`; backup `/home/backups/atualpecas/canais-texto-espacado-20270102/`.

## Revisão 28 — espaço entre os iPhones e o resumo (02/01/2027)

- Aumentado o espaço acima do bloco de resumo/explicação: `margin-top` de `.atualizado` de `.2rem` para **`1.5rem`** (~24px), somado ao padding inferior do grid; distância da base dos iPhones ao topo do resumo passou de ~10px para **31px**.
- Em iframe com altura ≤560px a margem superior fica compacta (`.15rem`) para manter a regra sem rolagem.
- Verificado no navegador (1116×934): `phoneBottom=524`, `atTop=555`, `gap=31px`; `outerScrollables=0`, `innerScrollables=0`, `innerDoc=[714,714]`, sem clipping.
- Patch: `coletor-windows-20261231/canais_whatsapp_espaco_resumo_20270102.patch`; backup `/home/backups/atualpecas/canais-espaco-resumo-20270102/`.

## Revisão 29 — limita o tamanho dos 4 iPhones em monitores largos (02/01/2027)

- **Causa:** no modo embutido, o painel de canais ocupava 100% da largura do iframe e todos os tamanhos internos usam `cqw` (container query). Em monitores largos (ex.: 1600–1920 px), cada iPhone crescia proporcionalmente até ~370–430 px de largura e ~760–880 px de altura, parecendo “extremamente grande” em relação à validação original (iframe ~854 px).
- **Correção:** `body.embedded .channel-panel[data-channel-panel="channels"]` recebeu `width:100%; max-width:860px; margin-inline:auto`. O container de canais (e os `cqw` internos) agora tem largura máxima de **860 px**, centralizado; a linha de resumo continua centralizada abaixo dos 4 aparelhos. Em telas menores que 860 px nada muda (largura 100%).
- **Cache:** `/whatsapp-canais` passou a responder `Cache-Control: no-store`; o iframe no `management-panel.js` recebeu `&rev=20270102-iphones-860` e o `index.html` atualizou `management-panel.js?rev=20270102-iphones-860`.
- **Verificação no navegador (1116×934):** iframe 854 px, painel 854 px, cada iPhone **193,2 × 397,2 px**; largura forçada para 1600 px: painel limitado a **860 px** centralizado (margens de 370 px), cada iPhone **192,0 × 394,7 px**; `Cache-Control: no-store`; 4 aparelhos sem rolagem/corte. Backup: `/home/backups/atualpecas/canais-iphones-tamanho-20270102/`; patch: `coletor-windows-20261231/canais_whatsapp_iphones_860_20270102.patch`.
