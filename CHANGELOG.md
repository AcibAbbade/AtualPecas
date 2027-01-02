# Changelog — Atual Peças

Formato inspirado em Keep a Changelog e Versionamento Semântico (SemVer).
Escopo deste changelog: painel operacional (`atual-pecas-basic`), atendimento automático (Canais WhatsApp/WA4) e coletor de impressão.

## [1.5.5] - 2027-01-02

### Added
- **Documentação completa do projeto dentro do repositório (`documentacao/`):** regras comerciais completas, comportamento do bot e do coletor WhatsApp 4, construção do sistema, mini guia Git, roadmap e site map, além de `DOCUMENTACAO_COMPLETA_ATUAL_PECAS_20270102.md` consolidado na raiz.
- **`documentacao/REGRAS_COMERCIAIS.md`:** catálogo/produtos, fornecedores, clientes/aliases/créditos, pedidos/reservas/pagamentos/entrega, estoque/contagem/inventário/mínimos/lista de compras/reposição, fornecedores/ressarcimento de telas, devoluções/trocas/película/cupons/garantias, financeiro/custos/estatísticas/promoções/requisitos, WA4, impressão/cupom, permissões e auditoria.
- **`documentacao/COMPORTAMENTO_BOT.md`:** canais e roteamento, pipeline da mensagem, horários/almoço/fechamentos programados, catálogo do banco do painel, elegibilidade, roteamento por categorias/modelos/apelidos, formato de resposta, palavras-chave, mensagens programadas, rodapé, fallback, pausa humana e todos os fluxos do WhatsApp 4 (assistente, opções clicáveis, modo somente recepção e admin 666).
- **`documentacao/CONSTRUCAO_SISTEMA.md`:** arquitetura lógica, containers/redes/portas, banco e domínios, módulos do painel/bot-api/admin, autenticação/proxy HMAC/segredos (sem valores), impressão/agente Windows, deploy, backup e recuperação de desastre.
- **`documentacao/MINI_GIT.md`:** guia prático de Git, fluxo de trabalho, backup, deploy, testes, patches, manifesto, versionamento SemVer, tags, commit/push, rollback e checklist.
- **`documentacao/ROADMAP.md`:** estado atual, releases recentes, prioridades P0 (backup/timers/WAHA/coletor), P1–P3, requisitos registrados e proibições.
- **`documentacao/SITE_MAP.md`:** mapa de menus/submenus/telas/modais do painel, portal administrativo, rotas do bot-api/WAHA/impressão, grupos de API e permissões por área.

### Changed
- `INDICE_DOCUMENTOS.md`, `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md` e `coletor-windows-20261231/MANIFEST_SHA256.txt` atualizados; documentação sincronizada no host remoto do projeto.

## [1.5.4] - 2027-01-02

### Changed
- **Rótulo do pedido de balcão:** padronizado o texto **“Entregar Pedido”** (iniciais maiúsculas) nos botões de entrega do pedido de balcão e de expedição, no título do modal de entrega e no texto de orientação; cache-busting `orders-panel.js?rev=20270102-entregar-pedido`.
- Patch `coletor-windows-20261231/orders_panel_rotulo_entregar_pedido_20270102.patch`, backup `/home/backups/atualpecas/rotulo-entregar-pedido-20270102/` e snapshot de reconstrução atualizado.

## [1.5.3] - 2027-01-02

### Fixed
- **Canais WhatsApp — tamanho dos 4 iPhones em monitores largos:** o painel embutido de canais agora tem `max-width: 860px` centralizado (`margin-inline: auto`), contendo o crescimento dos `cqw` internos. Em 1600 px de largura forçada o painel permanece em 860 px e cada iPhone em ~192 × 395 px (antes cresceria para ~370–430 px de largura e poderia passar de 760 px de altura). Em 1116×934 os aparelhos ficam em 193,2 × 397,2 px, sem rolagem/corte.
- `/whatsapp-canais` com `Cache-Control: no-store`; iframe atualizado com `&rev=20270102-iphones-860`; `management-panel.js?rev=20270102-iphones-860` no `index.html`.
- Documentação `CANAIS_WHATSAPP_IPHONE_20270101.md` (Revisão 29), patch `coletor-windows-20261231/canais_whatsapp_iphones_860_20270102.patch`, backup `/home/backups/atualpecas/canais-iphones-tamanho-20270102/` e snapshot de reconstrução atualizado.

## [1.5.2] - 2027-01-02

### Added
- **Raio X completo do sistema e runbook de reconstrução:** `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md` (arquitetura, containers, integrações, autenticação/segredos, banco, fluxos, diagnóstico, matriz de desastres e passo a passo de reconstrução) e `RAIO_X_INVENTARIO_TECNICO_20270102.md` (inventário detalhado de containers, redes, mounts, variáveis, endpoints, banco, estáticos, timers e backups).
- **Bundle versionado de reconstrução em `reconstrucao/20270102/`:** snapshot de código do painel/bot-api/admin/filtros (sem segredos/PII), schema-only do banco `atual_pecas_bd`, inventário de containers/endpoints/tabelas/estáticos, configs de ingress/HAProxy/exportador/systemd, Dockerfiles, compose blueprint, exemplos de env, scripts de backup completo e verificação de saúde, com `MANIFEST_SHA256` próprio.
- Diagnóstico de lacunas operacionais no GitHub: cron de backup apontando para containers antigos, timers de backup de contatos/métricas falhando, ausência de backup automático do volume WAHA e necessidade de backup off-site de segredos/dados.

### Changed
- Documentação mestre do projeto (`INDICE_DOCUMENTOS.md`) atualizada com os novos documentos e bundle; `VERSION` 1.5.2 (documentação sobre produção 1.5.1).

## [1.5.1] - 2027-01-02

### Fixed
- **Pedido de balcão — entrega sem reimpressão:** ao abrir um pedido de balcão já impresso e clicar em **Entregar pedido**, o sistema registra pagamento + saída, movimenta o estoque e encerra sem abrir o comprovante final nem oferecer nova impressão. O botão foi renomeado de “Pedido entregue” para **Entregar pedido**; a opção “Outra retirada” de balcão não exibe mais prévia 80 mm/botão Imprimir; nenhuma entrada nova é criada na fila de impressão.
- **Baixa de estoque na entrega do balcão:** pedidos de balcão com produto sem contagem registrada (`stock_counted_at IS NULL`) agora movimentam o estoque na entrega e marcam a contagem (ex.: 0 → -1), mantendo a regra de produtos contados/aprovação de negativo e preservando pedidos de outras origens sem baixa para itens não contados.
- Testes transacionais com rollback no pedido real 83936 (sem alterar produção): entrega, estoque 0 → -1, contagem marcada, sem nova fila de impressão, bloqueio de dupla baixa; venda direta de balcão sem contagem 0 → -2; 55 testes de regressão aprovados; UI validada em navegador autenticado.
- Documentação `ENTREGA_PEDIDO_BALCAO_SEM_REIMPRESSAO_20270102.md`, patches versionados, cache-busting `orders-panel.js?rev=20270102-entrega-balcao-sem-reimpressao` e backup `/home/backups/atualpecas/pedido-balcao-entrega-20270102/`.

## [1.5.0] - 2027-01-02

### Added
- **Devoluções/trocas de telas — película:** pergunta “O cliente devolveu a película?”; quando não devolvida, exige o valor da película, guarda o valor em `panel_return_settings.screen_film_charge_default` para as próximas operações e o valor fica editável em Configurações → Pedidos. O valor é abatido do reembolso em dinheiro/cupom e do crédito gerado na troca.
- **Troca por outro modelo com acerto de diferença:** disponível para pedidos entregues; modelo mais caro exige confirmação de recebimento da diferença (Pix, Dinheiro ou Cartão) gravando forma/data/responsável em `customer_returns`; modelo mais barato mantém crédito para pedido elegível ou cupom de diferença em dinheiro; mesma peça/outras trocas com película não devolvida cobram o valor da película. Cupom de troca 80 mm reescrito para refletir substituta, película e diferença.
- Migração aditiva `returns_film_default_payment_20270102.sql` (+ rollback), preservando o último valor histórico de película (R$ 1,50) como padrão inicial.

### Fixed
- **Lista de compras com estoque negativo:** mantém o saldo negativo (ex.: `-3`), calcula o livre sinalizado e inclui a dívida de estoque na quantidade a comprar (mínimo 3 com estoque -3 → comprar 6). Documento de reposição registra a necessidade correta.
- **Película em telas:** detecção não confunde mais Câmera frontal, lentes/vidros de câmera ou películas/protetores com tela; `PUT /api/returns/settings` corrigido (UUID de auditoria) e agora salva o valor padrão da película preservando compatibilidade; conclusão de troca com diferença paga/zero não exige cupom de reembolso.
- **Auditoria transacional (55 verificações, rollback):** vendas negativas `0 → -1 → -2 → -3` com aprovação (e bloqueio 409 sem aprovação), devolução `-3 → -2`, lista de compras/necessidade 6, devolução com película (R$ 50 − R$ 3,75 = R$ 46,25; R$ 50 − R$ 1,50 = R$ 48,50), troca modelo mais caro R$ 52,50 com pagamento, troca modelo mais barato com crédito R$ 37,50 e cupom de diferença, fila/lista de trocas com fornecedor e ressarcimento de telas; UI validada em navegador autenticado sem gravar dados.
- Documentação `DEVOLUCOES_TROCAS_PELICULA_AUDITORIA_20270102.md`, patches versionados e backup `/home/backups/atualpecas/devolucoes-pelicula-20270102/`.

## [1.4.5] - 2027-01-02

### Changed
- **Popup “Digite o Valor recebido” — acabamento visual:** barra de títulos com o degradê da paleta ativa (`--ap-gradient-light` → `--ap-gradient-deep`) e texto/borda na cor de destaque (`--ap-accent`); botão **× Fechar** sem fundo/gradiente/borda/sombra; barra de títulos reduzida para **33 px** (título 14 px, botão × 24 × 24 px, padding 4 px 10 px); setas nativas do input numérico ocultas. Cache-busting `uniform-fields.css?rev=20270102-popup-paleta-v2`.
- Documentação `POPUP_PAGAMENTO_DINHEIRO_20270102.md` atualizada; backups `popup-paleta-20270102` e `popup-paleta-v2-20270102`; patch `popup_paleta_20270102.patch`.

## [1.4.4] - 2027-01-02

### Added
- **Vendas/balcão — popup de pagamento em dinheiro:** ao selecionar **Dinheiro**, abre o popup simples **“Digite o Valor recebido”** com campo numérico de largura total, botão **× Fechar** no cabeçalho e botões **Continuar** e **Alterar Forma de Pgt**. `Continuar` valida/grava `cash_received` e fecha (retomando finalização se o popup foi aberto por Finalizar/Salvar sem valor); `Alterar Forma de Pgt` limpa a forma e volta para “Pagamento”; `×` fecha mantendo a seleção; trocar para Pix/Crédito limpa o valor recebido. O campo inline “Recebido R$” foi removido da barra.
- Documentação `POPUP_PAGAMENTO_DINHEIRO_20270102.md`, patch `popup_pagamento_dinheiro_20270102.patch` e backup `/home/backups/atualpecas/pagamento-dinheiro-popup-20270102/`; cache-busting `sales-workbench.js` popup-v1 e `uniform-fields.css` popup-v2.

## [1.4.3] - 2027-01-02

### Changed
- **Vendas/balcão — barra “Pagamento do balcão” (ajuste final):** os títulos **Vendedor** e **Pagamento** agora ficam dentro dos próprios selects (no lugar de “Escolha”); condicionais usam placeholders/opções **Recebido R$**, **Crédito** e **Crédito usado**. Todas as caixas de lista suspensa e demais controles ficam com **38 px de altura**, a mesma altura do botão **Cancelar**.
- **Botões padronizados:** Cancelar, Salvar e Finalizar e imprimir (e todos os campos) usam a mesma largura e altura dentro da grade da barra (padrão ~73,9 × 38 px; com Dinheiro ~60,8 × 38 px), sem overflow horizontal; fontes 9 px/8 px conforme quantidade de campos.
- Cache-busting: `uniform-fields.css?rev=20270102-barra-pagamento-v5` e `sales-workbench.js?rev=20270102-barra-pagamento-v4`; backup `barra-pagamento-balcao-v5-20270102`; documentação `AJUSTE_BARRA_PAGAMENTO_BALCAO_20270102.md` atualizada; patch regenerado.

## [1.4.2] - 2027-01-02

### Changed
- **Vendas/balcão — barra “Pagamento do balcão” (revisão final):** os botões **Cancelar**, **Salvar** e **Finalizar e imprimir** foram movidos para dentro da mesma barra cinza dos campos no modo pagamento do balcão; todos os controles (Vendedor, Pagamento, Recebido R$, Crédito, Crédito usado e ações) ficam em uma linha com exatamente a mesma largura/altura (~74 × 38 px com 5 itens; ~61 × 38 px com 6 itens), sem overflow horizontal. Controles com 24 px de altura/fonte 9 px, botões 38 px/fonte 9 px, legend 10 px, barra 406 × 56 px. Cache-busting atualizado para `rev=20270102-barra-pagamento-v3` em `uniform-fields.css` e `sales-workbench.js`.
- Documentação `AJUSTE_BARRA_PAGAMENTO_BALCAO_20270102.md` atualizada; backups adicionais `barra-pagamento-balcao-v2-20270102` e `barra-pagamento-balcao-v3-20270102`; patch `barra_pagamento_balcao_20270102.patch` regenerado.

## [1.4.1] - 2027-01-02

### Changed
- **Vendas/balcão — barra “Pagamento do balcão”:** campos reduzidos e compactados em uma única linha dentro da barra cinza, com a barra ajustada ao conteúdo (`fit-content`/máx. 100%); todos os campos (Vendedor, Pagamento, Recebido em R$, Crédito e Crédito usado em R$) têm o mesmo tamanho, com controles de 26 px de altura e rótulos/legend de 10 px. Cache-busting atualizado em `index.html` (`uniform-fields.css` e `sales-workbench.js` rev `20270102-barra-pagamento-v1`).
- Documentação `AJUSTE_BARRA_PAGAMENTO_BALCAO_20270102.md`, patch `barra_pagamento_balcao_20270102.patch` e cópias versionadas de `static/sales-workbench.js` e `static/uniform-fields.css`; backup `/home/backups/atualpecas/barra-pagamento-balcao-20270102/`.

## [1.4.0] - 2027-01-02

### Added
- **Coletor WhatsApp 4 — pagamento já realizado e palavras de pagamento:** `parse_text_order` aceita `pix`, `din`, `dinheiro`, `espécie` e indicações de pagamento em qualquer linha, sufixo de item (`- Pix`), cabeçalho (`- Pix:`) ou lista com marcador, sem rejeitar o pedido; pedidos automáticos de vendedora autorizada seguem pagos (`pix`, `dinheiro` ou `nao_informado`); pedidos numerados já pagos ignoram anotação divergente de meio.
- **Perguntas com opções clicáveis no coletor:** após o pedido novo, o assistente pergunta entrega (`Retirada` / `Uber`) e, quando o meio não foi declarado, pagamento (`Pix` / `Dinheiro`) via `/api/sendList` do WAHA (GOWS CORE), com fallback para texto; respostas por clique ou digitação atualizam `customer_order_checkouts` (`pickup_method`, `pickup_notes`, `payment_method`, `cash_received`, `cash_change`), o snapshot do cupom e gravam auditoria. Sessões de verificação de cliente continuam funcionando em paralelo.
- Migração aditiva `coletor-windows-20261231/wa4_assistant_opcoes_20270102.sql` (`wa4_assistant_outbox.message_kind/list_payload` e exceção estreita no trigger `wa4_guard_payment` apenas para `nao_informado → pix|dinheiro` com prova no metadata do pedido).
- **Gestão manual do catálogo do bot:** `alias-match` passou a reconhecer também `normalization_tags` e nomes de categorias ativas/habilitadas cadastrados nas telas; o roteamento prioritário aceita dinamicamente qualquer categoria não legada do índice do painel — funcionários podem criar/editar categorias, termos de normalização, produtos, disponibilidade, apelidos e visibilidade nas telas existentes sem alteração de código.
- Documentação `WA4_ASSISTENTE_OPCOES_20270102.md`; patches `wa4_assistente_opcoes_20270102.patch` e `bot_categorias_dinamicas_20270102.patch`; atualização de `BOT_CATALOGO_APELIDOS_20270102.md` (seção 2.5.1) e `wa4_guard_payment_trusted_seller.sql`.

### Changed
- `wa4_assistant_outbox` agora envia listas clicáveis (`message_kind='list'`, `list_payload`) e mantém retry/status; mensagens antigas seguem como texto.
- Pedido WA4 atualiza `pickup_method` (`cliente` para Retirada, `uber` para Uber) e `payment_method` após resposta, refletindo nas telas de pedido/checkout e no snapshot do cupom.
- `wa4_guard_payment` preserva a imutabilidade do checkout WA4, permitindo somente a correção de meio de pagamento respondida pelas opções do assistente, com validação das constraints de caixa.

### Fixed
- Palavras de pagamento nas mensagens das vendedoras (`Pix`, `din`, `dinheiro`) deixaram de gerar erro “Confira quantidade, descrição e valor do item” e de mandar o pedido para conferência.
- Categorias/termos novos cadastrados manualmente nas telas passam a ser reconhecidos pelo guard e pelo fluxo do painel do bot sem depender de listas fixas no código.

### Tests/backup
- Testes em transação com rollback no painel e WAHA simulado (sem envio real): parser (Pix/din/dinheiro/sufixos), pedido com Pix + clique Retirada, pedido sem meio + clique Uber + clique Dinheiro (checkout/snapshot), Pagamento: din, coexistência com verificação de cliente e envio de lista pelo outbox; `alias-match`/categoria dinâmica (`estrutura do celular`, `falante de música M52`); 0 registros de teste/aliases. Backups em `/home/backups/atualpecas/wa4-assistente-opcoes-20270102/` e `/home/backups/atualpecas/bot-produtos-apelidos-20270102/`.

## [1.3.0] - 2027-01-02

### Added
- **Catálogo do bot — acessórios e apelidos de produtos:** o bot passou a reconhecer acessórios, plaquinhas/subplacas de carga, carcaça/aro/chassis, câmeras frontal/traseira, lentes, tampas, conectores avulsos, capas, películas, suportes veiculares, caixa de som/fones e carregadores portáteis pelo fluxo real de prévia/WAHA.
- **Apelidos de produtos no bot:** apelidos ativos de `bot_product_aliases` cadastrados no painel agora entram no índice de categorias (`product_aliases` e `custom_aliases`), na busca de produtos do painel e no filtro de tokens do bot; funcionam por apelido completo, com ou sem termo de categoria/modelo, e em categorias legadas (tela/bateria) quando o apelido identifica o SKU.
- Endpoint leve protegido `GET /api/bot/panel-catalog/alias-match` (cliente `CatalogApiClient.match_product_alias` / `atual_catalogo_painel.tem_alias_produto_painel`) para o guard de escopo reconhecer apelidos cadastrados sem carregar todo o catálogo.
- Documentação `BOT_CATALOGO_APELIDOS_20270102.md`: arquitetura ponta a ponta (guarda de escopo, índice do painel, busca SQL/tokens, apelidos, cache por mensagem, precedência de aliases, checklist para futuras alterações, testes e rollback).
- Migração de dados idempotente `coletor-windows-20261231/bot_catalogo_apelidos_20270102.sql` e patch `bot_catalogo_apelidos_20270102.patch`; cópias de produção versionadas de `panel_bot_catalog_api.py`, `catalog_service_auth.py`, `panel_db_catalog.py`, `atual_catalogo_painel.py` e `atual_consulta_catalogo_final.py`.

### Changed
- Dados do catálogo ajustados em produção: 9 categorias de Acessórios/descendentes habilitadas no bot e visíveis em Pedidos; `Dock de carga` desativado (`active=false`, `bot_enabled=false`); sinônimos (`normalization_tags`) revisados em Acessórios, Cabos e adaptadores, Capas e proteção, Carregadores e fontes, Energia portátil, Películas, Suportes e acessórios veiculares, caixa som, Chassis e estrutura, Frames e aros, Câmeras, Câmera frontal, Câmera traseira, Lentes e vidros de câmera e Tampas traseiras; 956 produtos ativos de Acessórios/descendentes receberam `availability_label='Disponível'` (13 inativos permanecem sem rótulo).
- `atual_consulta_catalogo_final.py`: `_resolver_categoria_painel_prioritaria` resolve as famílias não legadas pelo painel antes do fluxo legado; `tela`/`bateria` continuam no fluxo legado, exceto quando há apelido de operador ativo (aí o painel identifica o SKU específico).
- `main.py`/`panel_bot_catalog_api.py`: busca textual por tokens e por apelidos de produto, fallback textual para categorias sem vínculo de device model e projeção de `bot_product_aliases` nos itens de produto.
- `waha.py`: lista de termos conhecidos ampliada (acessórios, suporte veicular, caixa de som/fone, carregador portátil, carcaça/chassi/frame/aro, lentes, tampas, dock etc.) e guarda de escopo consulta apelidos ativos do painel.

### Fixed
- Corrigida a codificação dupla (mojibake) de `atual_catalogo_painel.py`: respostas agora exibem `disponível`, `várias`, `característica`, `opções` etc. corretamente.
- `Subplaca de carga` deixou de ser encoberta por `Dock de carga` vazio; consultas por plaquinha/placa/dock de carga voltam a responder `SUB PLACA SAMSUNG A15` etc.
- Testes de prévia validados para plaquinhas, carcaça/aro, câmeras, lentes, tampas, conectores, capas, películas, suportes, caixa de som, fone bluetooth, carregador portátil, tela A51 e bateria A51; apelidos temporários de teste removidos (`bot_product_aliases` permanece com 0 registros). Backup em `/home/backups/atualpecas/bot-produtos-apelidos-20270102/`.

## [1.2.5] - 2027-01-02

### Fixed
- Aumentado o espaço entre a base dos 4 iPhones e a mensagem-resumo (`margin-top: 1.5rem` em `.atualizado`), evitando o texto “grudado” nos aparelhos; distância medida passou de ~10px para **31px**.
- Mantida a regra compacta para iframe ≤560px e a ausência de barras de rolagem/clipping.
- Documentação revisão 28; patch `canais_whatsapp_espaco_resumo_20270102.patch`; backup `/home/backups/atualpecas/canais-espaco-resumo-20270102/`.

## [1.2.4] - 2027-01-02

### Changed
- Canais WhatsApp: fonte do resumo/explicação aumentada em **+2 pt** (resumo 12,32px; explicação 12px), com **duas linhas em branco** entre os textos e abaixo deles.
- iPhones deslocados para baixo com **4 linhas de espaço** no topo (`padding-top` ~61px), mantendo o layout sem rolagem externa/interna (regra compacta para iframe ≤560px).
- Documentação revisão 27 em `CANAIS_WHATSAPP_IPHONE_20270101.md`; patch `canais_whatsapp_texto_espacado_20270102.patch`; backup `/home/backups/atualpecas/canais-texto-espacado-20270102/`.

## [1.2.3] - 2027-01-02

### Changed
- **Bot — fallback temporário de Ano Novo:** enquanto o fechamento programado estiver vigente, a resposta de fallback passa a ser **somente a mensagem configurada** do programa de Ano Novo (via `atual_saudacoes.aviso_fechamento`), sem misturar `Vou Verificar` nem campanha/rodapé adicional.
- Ao expirar o período configurado, o bot volta automaticamente ao **fallback único e original** (`Vou Verificar`), preservando pausa/atendimento humano, pendência, contagem de fallback, follow-up e saudação.
- Versionado `coletor-windows-20261231/waha.py` (cópia de produção), patch `bot_fallback_temporario_20270102.patch` e documentação `BOT_FALLBACK_TEMPORARIO_20270102.md`; backup `/home/backups/atualpecas/bot-fallback-temporario-20270102/`.

## [1.2.2] - 2027-01-01

### Fixed
- Restaurado o CSS completo `fiori-launchpad-automatico.css` em produção (o container estava com uma cópia antiga de 7 KB), reativando as regras de layout dos 4 iPhones.
- Ajustada a altura do iframe dos Canais WhatsApp para `calc(100dvh - 220px)` (min 360px / max 760px; ≤640px: `calc(100dvh - 240px)`), eliminando as barras de rolagem externa e interna; cache-busting no `index.html` atualizado para `rev=fiori-automatico-20270101-v16`.
- Movido o resumo (`Total dos 4 canais` + `Valor estimado para usar a API Oficial do WhatsApp`) e a explicação do cálculo para **abaixo dos 4 iPhones**, mantendo centralização e espaço de uma linha.
- Documentação revisões 25 e 26 em `CANAIS_WHATSAPP_IPHONE_20270101.md`; patch `canais_whatsapp_sem_scroll_v2_20270102.patch`; backup `/home/backups/atualpecas/canais-resumo-abaixo-20270102/`.

## [1.2.1] - 2027-01-01

### Changed
- Sincronização completa do GitHub com a produção: adicionadas cópias versionadas e idênticas dos arquivos de produção `main.py`, `whatsapp_canais_ui.py`, `static/orders-panel.js`, `static/store-panel.js` e `static/index.html` em `coletor-windows-20261231/`, com hashes SHA-256 no manifesto e relatório `VERIFICACAO_PRODUCAO_GITHUB_20270101.md`.
- Conferência por SHA-256 dos 14 arquivos de código/estáticos em produção: todos idênticos aos do repositório.

## [1.2.0] - 2027-01-01

### Added
- **Gerador de logs de impressão** na aba **Logs de impressão** do agente de impressão, com filtros por período (7/30/90/180/365 dias ou tudo), situação, tipo de evento e número do pedido; resumo em cartões e tabela detalhada com Data, Hora, Evento, Situação, Pedido, Cliente, **Cliente encontrado (S/N)**, Operador, **Operador atualizou (S/N)**, **Impressão concluída (S/N)**, vias, impressora, porta, tipo, estação, job e detalhes.
- Exportação dos logs em **CSV** (separador `;`, BOM UTF-8), **TXT** e **JSON**.
- Tabela `public.print_agent_print_logs` (+ 7 índices) e migração aditiva `impressao_logs_20270101.sql`; backfill idempotente de 125 registros históricos.
- Endpoints `/api/print-agent/print-logs` (JSON/CSV/TXT), `/print-logs/settings` (GET/PUT) e `/print-logs/clear` (POST).
- **Configuração de limpeza dentro do agente de impressão:** limpeza manual (todos os logs ou com mais de 7/30/90/180/365 dias) e limpeza automática configurável (7/15/30/60/90/180/365 dias ou desativada), executada pelo `maintenance_sweep()`.
- Agente Windows `20270101.1`: resultado da impressão agora informa impressora/porta/tipo/modo realmente usados, estação, versão, duração e diagnóstico de sucesso/falha; logs registram também testes de impressão e alterações de cliente pelo operador.
- Evento `customer_updated` (cliente atualizado pelo operador) registrado na fila e nos logs, com **Operador atualizou (S/N) = Sim**.
- Documentação `LOGS_IMPRESSAO_20270101.md`, patch `logs_impressao_20270101.patch` e backup `/home/backups/atualpecas/logs-impressao-20270101/`.

## [1.1.0] - 2027-01-01

### Added
- **Assistente de coleta WA4 — Fase 1:** aliases de contatos (`contact_aliases`), sessões e mensagens do assistente (`wa4_assistant_sessions`, `wa4_assistant_messages`), outbox persistente (`wa4_assistant_outbox`), cliente técnico oculto (`metadata.wa4_technical_customer=true`), mesclagem manual de clientes com auditoria/rollback, verificação de cliente por nome/comercial/telefone/alias, confirmação de telefone uma única vez e respeito ao toggle de coleta.
- **Numeração de pedidos:** novos pedidos com 5 dígitos aleatórios únicos (10000–99999), nunca sequenciais; ledger e função `public.next_customer_order_number_5digits()`; reservas antigas regeneradas e pedidos históricos 1–249 preservados.
- **Coletor WA4 paralelo:** coleta de páginas do WAHA em paralelo por remetente via `ThreadPoolExecutor` (até 8 workers), com `_fetch_one_sender`.
- **Mensagens programadas no painel:** menu em Configurações → Atendimento Automático, datas/horários em Brasília, salvar/programar/pausar e entrega automática de campanhas restaurada no bot-api.
- **Ficha/edição do cliente pelo pedido** e chave reversível “Assistente de coleta / somente impressão” no WhatsApp 4.
- **Estilo Fiori Launchpad** na aba completa Atendimento Automático (classe condicional `automatic-fiori-launchpad`), com shellbar, títulos, seletor de função e tiles.
- **Organização da tela de Configurações:** Geral em 2×2, Pedidos em 2 colunas alinhadas, Catálogo em coluna única sem overflow e Backup em dois grupos.
- **Canais WhatsApp com 4 iPhones realistas** integrados à página por iframe transparente: moldura metálica fina, ilha dinâmica com câmera, botões laterais individuais (ação, volume, energia, câmera), avatar maior, número conectado ao lado do canal, cartão do WhatsApp 4 renomeado para “Coletor”.
- **Dados reais nos canais:** status das sessões consultado no WAHA/GOWS (`/api/sessions?all=true`; `WORKING` = conectado), contagem por `ops.attendances.session`, totais dos últimos 30 dias no rodapé, balões com o dia atual e custo por número.
- **Custos API Oficial:** cálculo por mensagens de serviço (respostas da empresa em até 24h após mensagem do cliente), franquia de 1.000 mensagens grátis/mês por número e R$ 0,035 por mensagem excedente; mensagens recebidas do cliente gratuitas.
- **Seletor de período:** 7 dias, 30 dias, 90 dias, 6 meses e 1 ano, recalculando totais e custos dos 4 canais; seletor movido para o cabeçalho e sincronizado com o iframe.
- **Resumo abaixo dos comandos:** total dos 4 canais e valor estimado para usar a API Oficial do WhatsApp conforme o período, com explicação do cálculo em texto centralizado e espaço de uma linha.

### Changed
- Botões de função renomeados para **“Canais”** e **“Fallback”**, do mesmo tamanho; seletor “Selecione” reduzido (9,5rem) e padronizado com Período e botões (30px de altura, fonte 0,68rem negrito, azul Fiori, borda `#b8cfe0`).
- Todos os comandos da tela Canais WhatsApp (Selecione · Período · Canais · Fallback) na mesma linha, sem quebra e sem rolagem.
- Cabeçalho sem redundâncias: barra superior apenas “Configurações”, barra Fiori “ATUAL PEÇAS · Atendimento Automático” e título apenas da função (removidos na tela de canais).
- Custo nos cartões passou a usar a tarifa oficial de serviço (R$ 0,035) em vez de estimativa anterior; rótulo “CUSTO ESTIMADO*” alterado para **“CUSTOS API OFICIAL”**.
- Balões internos redesenhados (cartões arredondados, azul para “Recebidas” e verde para “Mensagens”, números maiores e destaque “HOJE”).
- Comandos ajustados: “Desligar” em vermelho, “Conectar” e “Conectar QR” sem quebra, “Configurações” em largura total.
- Coleta WA4 passou a rodar em paralelo sem segurar lock do banco durante chamadas de rede.

### Fixed
- Contagem de mensagens dos canais corrigida para agrupar por sessão/canal (antes agrupava por telefone do cliente).
- Status de conexão dos canais passou a refletir o estado real das sessões no WAHA/GOWS, com fallback em caso de falha da consulta.
- Removido selo “Conectado” dos cartões quando a sessão está ativa, mantendo alerta visual apenas quando desconectado.
- Removidos títulos e subtítulos duplicados no cabeçalho de Canais WhatsApp e abas internas duplicadas do iframe.
- Ajustada a seletividade CSS para o campo de função ficar padronizado sem afetar as demais funções do Atendimento Automático.
- Coletor WA4: parser de lista flexível, disponibilidade case-insensitive, deduplicação de testes e correção de `fallbacks` na UI.

### Removed
- Aba antiga “WhatsApp 4” do coletor (substituída pela fila com status automático).
- Duplicidade visual de abas “Canais/Fallback” dentro do iframe e títulos redundantes da página de canais.
- Selo “Conectado” sempre visível nos cartões dos canais.

### Validation
- Preços conferidos em 01/01/2027 na tabela oficial da Meta (rate card BRL): Brasil — Marketing R$ 0,3217; Utility R$ 0,035; Authentication R$ 0,035; Service R$ 0,035; 1.000 mensagens de serviço entregues grátis por número/mês, sem acúmulo, cobrando da 1.001ª; apenas mensagens entregues são cobradas e mensagens do cliente são gratuitas.
- Testes de navegador autenticado (800×600): troca de período 30 → 7 dias recalcula totais/custos; `scrollHeight == clientHeight`; sem cortes nos cartões.
- Health check do painel: `200 {"status":"ok","sessions":4}`.
- Testes transacionais de banco e validação de sintaxe Python/JavaScript.

## [1.0.0] - 2026-12-31

### Added
- Baseline do painel operacional e do coletor/agente de impressão Windows: fila de impressão, agente Windows com auto-atualização (v20261231.x), layout oficial de cupom 80mm em 2 vias, acentuação CP860, fallback COM ↔ fila Windows, tela reformulada do Agente de impressão em 3 abas.
- Rede/IP: varredura TCP 9100 e cadastro manual de impressoras de rede.
- Melhorias preventivas: teste de impressão pelo painel, alerta de coletor offline, polling adaptativo e diagnóstico de pré-requisitos.
- Cancelamento de pedido com senha do Financeiro, bloqueio de tentativas e auditoria.
- Bot: aviso de fechamento de Ano Novo e número 666 como admin de testes com estorno de estoque.
- Regras WA4 de pagamento/estoque e documentação de recuperação de desastres.
