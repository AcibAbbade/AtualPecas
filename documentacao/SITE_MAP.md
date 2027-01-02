# Site Map — Atual Peças

**Versão do repositório:** 1.5.5  
**Data de referência:** 02/01/2027

Este mapa descreve as telas, menus, submenus, modais e rotas da stack `atual-pecas-basic`. O painel operacional é uma **SPA** (Single Page Application): a maior parte das telas é controlada por estado interno (`state.view`, `workflowState.*`, `settingsTab`, `service`) e não possui URL própria por tela. O acesso direto ao sistema usa `/painel-operacional/` (via admin/ingress) e parâmetros de entrada (`?access=admin&section=...`, `?module=estoque-movel`, `?section=...`).

## 1. Endereços de acesso

| Endereço | Destino |
|---|---|
| `https://atual.cloudhoster.app/` | Redireciona para `/painel-operacional/` (entrada oficial do painel; login/Proxy) |
| `https://atual.cloudhoster.app/painel-operacional/` | Painel operacional (SPA) |
| `https://atual.cloudhoster.app/painel-operacional/whatsapp-canais` | Tela embutida Canais WhatsApp (iframe dos 4 iPhones; `?theme=rosa&rev=...`); `Cache-Control: no-store` |
| LAN: `http://192.168.0.152:8089/painel-operacional/` | Mesmo painel pela rede local |
| `https://atual.cloudhoster.app/login` | Login do portal administrativo (mestre) / parceiro de pareamento |
| `/dashboard-3`, `/avancado`, `/admin-novo`, `/admin/fontes-dados`, `/admin/apis` | Telas administrativas/legadas do portal admin (autenticadas) |
| `/api/*` (painel), `/painel-operacional/api/*` (via proxy) | API do painel |
| `/webhooks/waha` (bot-api :8000) | Webhook WAHA das linhas 1 e 2 (via `atual-basic-api`/bot-router) |
| `http://atual-filtro-eventos-03:8095/webhooks/waha` | Webhook WAHA da linha 3 (filtro → bot-api) |
| `/api/print-agent/native/{windows,next,result}` | API nativa do agente Windows (Bearer próprio) |

## 2. Mapa do painel operacional (SPA)

### 2.1 Navegação principal (barra lateral)
A barra lateral exibe conforme permissão do usuário:

1. **Atendimento** (`overview`) — venda rápida/atendimento e consulta de produtos.
2. **Pedidos** (`orders`) — gestão de pedidos, pagamentos, entregas, cancelamentos e garantias.
3. **Devoluções e trocas** (`returns`) — devoluções, trocas, cupons, fornecedor e garantias (`warranties`).
4. **Mobile** (`inventory`, quando modo Mobile/estoque) — tarefas de estoque em interface própria.
5. **Gestão** (`management`) — Cadastros, Produtos e estoque, Financeiro e Configurações.
6. **BOT** (`bot-chat`, quando permitido) — chat de consulta/prévia do bot.
7. **Ajuda** (`help`, view disponível a qualquer autenticado) — guia operacional.
8. **Sair** — encerra sessão; **Barra de temas** (verde/rosa/roxo/cinza/básico); rodapé com usuário e função.

### 2.2 Atendimento (Venda rápida / balcão)
- **Cliente:** busca/cadastro por nome, WhatsApp, loja; sugestões de duplicidade; ficha rápida; créditos disponíveis (modal “Crédito disponível”).
- **Catálogo:** busca por nome/modelo/código, filtros de categoria/tipo/marca/fornecedor/qualidade/aro; preferência local de categorias exibidas; indicação de disponibilidade/estoque.
- **Montagem do pedido:** carrinho com quantidade, item manual, remoção; visualização de prévia do comprovante 80 mm (orçamento e cupom).
- **Barra “Pagamento do balcão”:** Vendedor, Pagamento (Pix/Dinheiro/Crédito), Crédito usado, Cancelar, Salvar, Finalizar/Finalizar e imprimir.
- **Popup “Digite o Valor recebido”** (Dinheiro): Continuar, Alterar Forma de Pgt, × Fechar; validação/retomada de finalização.
- **Diálogo de estoque sem contagem/sem saldo:** ajustar estoque/contar, continuar com aprovação de estoque negativo, cancelar.
- **Ações:** salvar rascunho/pedido, emitir comprovante, finalizar venda direta (`/api/orders/counter-sale`) quando coletor pronto.
- **Botão “Pedidos salvos”** e acesso aos pedidos.

### 2.3 Pedidos
- **Lista de pedidos:** busca (número, cliente, WhatsApp, produto, SKU), filtro cliente, período, situação, paginação; selo/observação WA4 e status de teste; ações de ficha/impressão; botão “Fila WhatsApp 4” (quando permitido).
- **Novo pedido:** cliente, origem, prazo, observação, itens do catálogo ou manuais, fornecedor, salvar; emissão de comprovante e seleção de vendedor.
- **Detalhe do pedido (modal):** dados do cliente/snapshots, origem, prazo, etapa, reserva/estoque, observação; itens com preço venda/pago e ações; histórico; garantias.
- **Ações do pedido:** emitir/emitir novamente comprovante de pagamento; **Registrar retirada/entrega**; **Outra retirada**; **Entregar Pedido** (balcão já impresso, sem reimpressão); **Cancelar pedido** (senha do Financeiro); transições de status/itens; **2ª via do cupom**; **Ficha do cliente**; **Alterar cadastro**.
- **Checkout:** modal de confirmação de pagamento/carimbo, destinatário, retirada/entrega, Pix/Dinheiro/Crédito, crédito, aviso de crédito para WhatsApp/motoboy, comprovante final 80 mm.
- **Modal “Pedido entregue”** (para pedidos de outras origens): confirmação + comprovante final/Imprimir; balcão não abre essa tela.
- **Modais relacionados:** seleção/cadastro rápido de vendedor; emitir garantia; ocorrência/solicitação de garantia; cancelamento com senha do Financeiro.
- **Garantias (view `warranties`):** lista com filtros (cliente, número, produto/SKU, período, situação), ficha da garantia, solicitações ao fornecedor, eventos/histórico.

### 2.4 Devoluções / Trocas
- **Consulta de devoluções:** filtros por cliente/pedido/produto, período, tipo, situação, fornecedor, categoria, marca, qualidade; lista paginada; abrir processo.
- **Localizar cliente e pedidos:** busca por nome/WhatsApp; lista de pedidos entregues do cliente; “Conferir itens” mostra itens, fornecedor, valor pago, estoque para troca, garantia; ações **Devolver** e **Trocar**.
- **Formulário de devolução/troca:** vendedor, quantidade, motivo, tipo/resolução; pergunta de película para telas (Sim/Não + valor/busca no catálogo); peça substituta (troca); fornecedor; diferença esperada; confirmação de pagamento da diferença (Pix/Dinheiro/Cartão); crédito do cliente (consentimento) quando elegível; gera cupom 80 mm / comprovante.
- **Ficha do processo:** dados do cliente/pedido/item, valores históricos vs. atuais, película, diferença/pagamento, cupom de reembolso (autorizar/imprimir/validar pagamento/cancelar), status e histórico, solicitações ao fornecedor.
- **Cupom de reembolso 80 mm** e **cupom de troca 80 mm** (impressão/visualização pelo navegador).
- **Lista de trocas com fornecedor** (também acessível em Produtos e estoque → Trocas com fornecedor): filtros, resumo por fornecedor, atualização de situação, impressão A4.
- **Garantias:** ver seção 2.3 (view acessível pelo fluxo de devoluções/pedidos conforme permissão `returns:view`).

### 2.5 Mobile (modo estoque móvel)
Exibido para usuários com `login_mode=mobile_stock` ou entrada `?module=estoque-movel`:
- **Início Mobile:** tiles conforme permissão — Conferência física, Estoque, Cadastrar, Lista de compras, Configurações (Atendimento Automático), Fornecedores/Trocas.
- **Conferência física:** criar sessão por escopo, iniciar contagem, scanner/código, contagem por item, pendências, concluir; consultar sessões/histórico.
- **Estoque:** produtos com busca/filtros, ficha, contagem/ajuste de saldo, mínimos em lote.
- **Cadastrar:** categorias/cadastros, modelos, fornecedores e produtos.
- **Lista de compras:** consulta, filtros, geração, edição de quantidades/mínimos, reposição.
- **Fornecedores/Trocas:** cadastro de fornecedores e lista de trocas.
- Navegação própria com Voltar/Início/Sair.

### 2.6 Gestão
Aba **Gestão** (`management`) agrupa abas superiores:

#### 2.6.1 Cadastros (`records`)
- **Clientes:** busca por código/nome/WhatsApp/e-mail/loja, lista, criar/editar, bloquear/arquivar/reativar, **Mesclar** e **Desfazer mesclagem**, detalhes (pedidos, devoluções, créditos, aliases, ficha).
- **Colaboradores:** lista/busca/filtro por situação, novo colaborador, edição, ativar/desativar, arquivar/excluir/restaurar, perfil com permissões, permissões temporárias, funções rápidas (Estoque/Vendas), “Tornar administrador”, níveis e permissões de acesso, vendedores de cadastro rápido.
- **Fornecedores:** consulta/cadastro/edição de fornecedores e vínculos/cobertura.
- **Catálogo:** subseções **Categorias** (árvore, termos de normalização, mínimo/monitoramento, arquivar/reativar), **Fabricantes de aparelhos**, **Qualidade**, **Modelos de aparelhos** (com aliases/códigos).

#### 2.6.2 Produtos e estoque (`inventory`)
- **Produtos:** busca global, filtros (categoria/tipo, aparelho, fornecedor, qualidade, aro, disponibilidade, status ativo/arquivado), actions do catálogo (cadastrar, editar, arquivar/reativar, clonar, incluir na lista de compras, abrir ficha), ficha completa do produto (dados comerciais, código, barcode, preço/custo, estoque/mínimo, garantia, atributos, modelos compatíveis, fornecedores, fotos, apelidos de busca, relações).
- **Lista de compras:** filtros por busca/categoria/fornecedor/ordenação/estoque abaixo de; indicadores de estoque real/reservado/livre/mínimo/reposição/situação; edição de quantidades/mínimos; incluir item manual; configurar monitoramento; **Gerar lista** (com abatimento de trocas); imprimir A4/80 mm; **Reposição do estoque** (receber compras/trocas, conferir quantidades/faltas, confirmar entrada).
- **Trocas com fornecedor:** lista/filtros por fornecedor, categoria, marca, fabricante, qualidade, situação, período, ordenação; resumo; atualização de situação; imprimir A4; **Ressarcimento de telas** (somente admin/delegado): candidatos, inspeção física, custo/evidência, listas, pagamentos, encerramento, impressão.
- **Inventário:** **Resumo do inventário** (agrupado por categoria/fornecedor/fabricante/qualidade/modelo; produtos/unidades contadas/sem contagem) e **Conferências** (sessões, criação por escopo/recontagem, contagem, conclusão, cancelamento quando permitido, itens/relatórios, código WEFIX).
- **Histórico:** movimentos/auditoria de estoque com filtros (produto/código, fornecedor, categoria, período), quantidades anterior/nova, ator e tipo.
- Fornecedores/Catálogo também acessíveis em Cadastros; no Mobile aparecem conforme permissão.

#### 2.6.3 Financeiro (`finance`) e Estatísticas
- **Acesso ao Financeiro:** tela de desbloqueio por senha (ou criação da senha), botão trocar senha, bloquear; somente usuários autorizados (`panel_finance_users`/mestre).
- **Relatório financeiro:** filtros de período e filtros avançados (categoria, fornecedor, marca, fabricante, qualidade, vendedor); resumo (vendas brutas, devoluções, banco de créditos); rankings configuráveis (produtos mais/menos vendidos, clientes, vendedores, devoluções/trocas, bot); gráfico (produto/vendedor/cliente em barras/colunas/linha); cadastro de custo de produto com busca e salvamento versionado; tabela/detalhes.
- **Banco de Créditos:** busca de clientes com saldo, extrato, relatório, pedidos, retirada com recibo.
- **Estatísticas detalhadas:** botão expansível dentro do Financeiro (ou acesso administrativo): senha própria opcional, filtros por período/produto/categoria/fornecedor/vendedor, resumo, gráficos/ranking, impressão/PDF; bloquear/desbloquear.

#### 2.6.4 Configurações (`settings`)
Abas:
1. **Geral:** Ações do painel (sincronizar planilha quando aplicável/atualizar painel); **WhatsApp 4** (status/ativação do assistente de coleta, botão Configurar impressão); **Atualização das telas** (intervalo 0/15/30/60/120/300 s); **Sobre** (informações/armazenamento).
2. **Pedidos e devoluções:** reservas de estoque (ativa/prazo 1–30 dias) e catálogo exibido em Pedidos; devoluções e reembolsos (autorização de gerente, valor padrão da película, salvar); aviso do catálogo comercial (banco).
3. **Catálogo e estoque:** ações do catálogo, aviso de autoridade do banco, **Pedidos · catálogo exibido** (categorias e fabricantes visíveis, marcar/desmarcar, aplicar), ações rápidas, eventual mínimo em lote.
4. **Atendimento Automático** (frame Fiori Launchpad): seletor “Selecione” (Função do atendimento) com:
   - **Painel e respostas:** abas internas **Mensagens coletadas**, **Respostas** (regras de palavras-chave/reações/agradecimentos), **Apelidos de produtos**, **Resumo da coleta**, **Mensagens programadas**, **Rodapé**.
   - **Mensagens programadas:** 5 programas em tiles (texto, imagem, datas/janela, quando enviar, repetir, salvar/programar/pausar, estatísticas).
   - **Fallbacks e atendimento:** coleta de fallbacks (ligar/pausar), revisão, histórico, exportar CSV, limpar, abrir Painel de respostas.
   - **Categorias atendidas:** árvore de categorias com ativação do bot, ativar categoria/subcategorias, ativar demais, termos de normalização.
   - **Relacionamentos** (admin): qualidades × fornecedores, adicionar qualidade, vincular fornecedor/padrão.
   - **Produtos exibidos:** regras de visibilidade do catálogo/bot por fornecedor/categoria/marca/qualidade/fabricante/produto (`include`/`exclude`), total de produtos visíveis.
   - **Testar conversa:** console de prévia do bot com histórico, “Testar produto” (busca catálogo), nova conversa, sem envio real.
   - **Canais WhatsApp:** cabeçalho com seleção, seletor **Período** (7/30/90/180/365 dias), pills **Canais** e **Fallback**; iframe com os 4 iPhones (WhatsApp 1–3 + Coletor), status real, números, balões “Recebidas/Mensagens hoje”, total do período, custos API Oficial, ações Desligar/Conectar, foto/avatar, resumo total/valor estimado e explicação do cálculo; aba Fallback lista/limpa auditoria.
5. **Backup** (somente admin): cartões **Banco comercial completo** (baixar backup recuperável), **Vendas e clientes**, **Produtos**, e **Pacote de vendas e clientes**; restauração por procedimento técnico.
- **Tela Requisitos** (`requirements`, admin-only, acesso por permissão/view): mapa dos fluxos de negócio + lista viva + formulário de novo requisito.
- **Tela Ajuda** (`help`): guia operacional com fluxos e tópicos pesquisáveis.

### 2.7 Tela BOT / Console (`bot-chat`)
- Chat de consulta/prévia ao bot (permissão `inventory:bot.manage`), botão **Testar produto**, nova conversa, histórico de mensagens capturadas sem envio real.

### 2.8 Agente de impressão (modal/dialog)
Acessado por **Configurações → Geral → WhatsApp 4 → Configurar impressão** ou pelo cartão do Coletor em Canais WhatsApp / tela de pedidos (fila):
- **Computador coletor:** lista de PCs/impressoras, status online/sem comunicação, escolha de impressoras, **Testar impressão**, diagnóstico de pré-requisitos/ambiente, baixar agente Windows, atualizar, **Pausar impressão**, câmera de coleta (assistente de coleta), busca de impressoras de rede, cadastro manual de IP:porta, linha de testes.
- **Fila e cupons:** filtros **Pedidos e cupons / Em conferência / Tudo**, busca de pedido/cliente, paginação, ações de vínculo/registro/edição de cliente, **Cancelar teste (estornar estoque)** para admin 666, detalhes/checkout.
- **Armazenamento:** amostras de banco/fila, retenção de mensagens, salvar retenção.
- **Logs de impressão:** filtros/data/situação/tipo/pedido, gerar logs, baixar CSV/TXT/JSON, resumo, tabela detalhada, limpeza automática (retenção) e manual (todos/por idade).

## 3. Portal administrativo (`admin-primary`)

### 3.1 Páginas/rotas
| Rota | Descrição |
|---|---|
| `/login` | Login administrativo (mestre) |
| `/` | Dashboard administrativo/redireciona para `/painel-operacional/` |
| `/painel-operacional/` | Proxy autenticado para o painel operacional |
| `/dashboard-3?embed=1` | Dashboard administrativo embutido (canais) |
| `/admin-novo` | Dashboard administrativo novo |
| `/avancado` | Área técnica/funções avançadas |
| `/avancado/{module_key}` | Módulos avançados (clientes, atendimentos, números internos, grupos, ajuda, etc.) |
| `/admin/fontes-dados`, `/admin/apis` | Documentação de fontes de dados e APIs |
| `/atendimento`, `/gestao/...`, `/catalogo/...`, `/pdv`, `/bot/ensinamento...`, `/bot/analise-ollama`, `/configuracoes/marca` | Páginas/legados administrativos registrados no portal (frontends auxiliares; alguns herdados de fases anteriores) |

### 3.2 Menu lateral administrativo (dashboard)
- **Principal:** Início (QR Codes e status dos canais)
- **Operação:** Atendimentos ao vivo/ajuda/histórico; Precisam de ajuda; Histórico
- **Comercial:** Catálogo; Base de produtos; Estoque
- **Bot:** Aprendizado do bot; Operação do bot; Análise assistida
- **Administração:** Clientes; Equipe e acessos; Marca da loja
- **Técnico:** Área técnica

### 3.3 API administrativa principal
- `GET /health`, `GET /login`, `POST /login`, `POST /logout`
- `GET /api/cards`, `GET /api/message-counts`, `GET /health/advanced`, `GET /api/advanced/*`
- `POST /api/session/{session}/alias|test|{action}`, `GET /api/session/{session}/qr|profile-picture`
- `/painel-operacional/*` (proxy assinado)
- Rotas registradas por módulos `phase*`/`pair3`/`users_module` (equipe, PDV, pareamento, dashboard conversacional, aprendizado do bot).

## 4. Rotas do bot-api, WAHA e impressão

### 4.1 Bot-api (`bot-api:8000`)
- `GET /` — status/serviço
- `GET /health` — liveness (`{"status":"healthy"}`)
- `GET /readyz` — readiness (Postgres + Redis, sanitizado)
- `POST /atender` — atende mensagem internamente (`mensagem`, `chat_id`, `session`), usado em testes/console
- `POST /webhooks/waha` — webhook WAHA (sessões 1–3)
- `POST /internal/bot-console/preview` — preview do console do painel (protegido por token)
- `/api/notificacoes` (GET/PUT) — notificações
- `micro_auth` (`/health`, `/login`, `/session`, `/logout`) quando habilitado

### 4.2 WAHA/GOWS
- API padrão: `/api/sessions`, `/api/sessions/{name}`, `/api/sendText`, `/api/sendList`, `/api/sendImage`, `/api/{session}/chats/.../messages`, `/api/{session}/profile`, ações de sessão (start/logout), webhooks.
- Sessões: `atual` (WhatsApp 1), `atual-02` (WhatsApp 2), `atual-03` (WhatsApp 3), `atual-04` (Coletor/WhatsApp 4). Webhooks: atual/atual-02 → `atual-basic-api`; atual-03 → filtro linha 3; atual-04 sem webhook.

### 4.3 Coletor/impressão no painel (`/api/print-agent/*`)
- Configuração/coleta: `/settings`, `/collection-assistant` (GET/PUT), `/pair`, `/disconnect`, `/sync`
- Fila/WA4: `/wa4-review`, `/queue` (GET/POST), `/queue/{id}/register-text`, `/queue/{id}/training`, `/queue/{id}/cancel-admin-test`, `/orders`, `/queue/{id}/customers`, `/queue/{id}/customer`, `/queue/{id}/issue`, `/queue/{id}/printed`
- Impressoras/agente: `/printer/status`, `/printer/designate|reassign|claim|heartbeat|release`, `/printer/windows` (GET/PUT), `/printer/windows/scan-network`, `/printer/windows/test-print`, `/printer/windows/network-printers` (POST/DELETE), `/native/windows`, `/native/next`, `/native/result`, `/native/agent-installer`, `/queue-revision`
- Logs/armazenamento: `/print-logs` (JSON/CSV/TXT), `/print-logs/settings`, `/print-logs/clear`, `/storage`

## 5. Grupos de API do painel (303 rotas em 02/01/2027)

| Grupo/prefixo | Rotas | Exemplos de responsabilidade |
|---|---:|---|
| `print-agent` | 43 | fila WA4, agente nativo, impressoras, logs, armazenamento |
| `admin` | 42 | usuários/níveis, financeiro, estatísticas, backup comercial, armazenamento |
| `bot` | 38 | catálogo do painel para o bot, apelidos, categorias, visibilidade, regras, fallbacks, footer, console |
| `inventory` | 30 | sessões/contagens, itens, overrides, mínimo, WEFIX, configurações |
| `orders` | 15 | pedidos, numeração, voucher, checkout, dispatch, counter-sale, itens/status, garantias |
| `returns` | 13 | compras devolvíveis, processos, cupons de reembolso, configurações |
| `products` | 13 | busca, ficha, criação/edição, foto, associações, movimentos de estoque |
| `stock-replenishment` | 11 | documentos de compras/trocas, abatimentos, recebimento, ressarcimento de telas |
| `shopping-list` | 11 | lista de compras, configuração, itens manuais, contagem/atualização |
| `promotional-programs` | 9 | 5 programas, imagens, aplicar/parar, estatísticas/log |
| `customers` | 9 | CRUD, duplicidades, mesclagem/rollback, ciclo de vida, bot-atendimento |
| `catalog` | 6 | categorias, marcas, fabricantes, qualidades, modelos |
| `auth` | 6 | login/status/sessão/logout/CSRF |
| `whatsapp-canais` | 5 (+página) | métricas, fallbacks, ações de sessão, foto, página `/whatsapp-canais` |
| `atributos` | 5 | definições/valores de atributos |
| `warranties` / `warranty-claims` | 4 / 2 | garantias, solicitações ao fornecedor, eventos |
| `suppliers`, `supplier-exchange-queue`, `quality-suppliers` | 4 / 3 / 3 | fornecedores, fila de trocas, relação qualidade×fornecedor |
| `sync`, `settings`, `sales-staff`, `requirements`, `qualities`, `interactions`, `docs` | 2–3 cada | sincronização legada, atualização automática, vendedores, requisitos, qualidades, interações, docs |
| `sales-quotes`, `runtime`, `product-filter-options`, `product-relation-options`, `device-models`, `product-audit`, `dashboard`, `contacts`, `cases` | 1 cada | orçamentos, runtime, opções de filtro/relação, modelos, auditoria de produto, dashboard, contatos, casos |
| `/{path:path}` | 1 | catch-all SPA servindo `index.html` com `no-store` |

> Lista completa de método + caminho + handler: `reconstrucao/20270102/endpoints_painel.tsv`.

## 6. Permissões por área (resumo visual)

| Tela/área | Permissão necessária (ou admin) |
|---|---|
| Atendimento / Pedidos | `orders:view`; criação `orders:create`; entrega `orders:deliver`; alteração `orders:update`; configuração de reserva/catálogo `orders:settings.manage` |
| Devoluções/Trocas/Garantias | `returns:view`; registrar `returns:create`; atualizar `returns:update`; autorizar cupom/crédito `returns:refund:authorize` |
| Clientes | `customers:view/create/update` (ou permissões `orders:customers.*` para busca/cadastro no pedido) |
| Produtos/estoque | `inventory:products.view/manage`, `inventory:stock.manage`, `inventory:catalog.view/manage`, `inventory:shopping.view/manage`, `inventory:inventory.manage/review`, `inventory:suppliers.manage`, `inventory:bot.manage`, `inventory:sync.manage` |
| Colaboradores/Níveis | `collaborators:manage`, `settings:manage` (rotas `/api/admin/*` são admin-only) |
| Configurações gerais/backup | `settings:manage` (backup somente admin) |
| Financeiro | usuário listado em `panel_finance_users` ou mestre; senha do Financeiro; custos somente admin/delegado |
| Estatísticas | permissão administrativa + senha de estatísticas quando ativa |
| Canais WhatsApp | admin (tela e ações de sessão); Categorias atendidas também `inventory:catalog.manage` |
| Requisitos | admin-only |
| Impressão | leitura de fila `orders:view/create`/`settings:manage`; configuração `settings:manage`/admin; endpoints nativos por Bearer próprio |

## 7. Onde cada tela vive no código (referência rápida)

| Tela/recurso | Arquivo principal |
|---|---|
| Shell/login/permissões visuais | `static/index.html`, `static/auth.js`, `static/app.js` |
| Navegação/workflow/Mobile | `static/workflow-panels.js` |
| Gestão/Configurações/Financeiro/Estatísticas | `static/management-panel.js` |
| Venda rápida/balcão | `static/sales-workbench.js` (+ `sales-*.js/css`) |
| Pedidos/checkout/garantias | `static/orders-panel.js` (+ `orders-*.js/css`) |
| Devoluções/trocas/fornecedor | `static/returns-panel.js`, `static/supplier-screen-refunds.js` (+ `return-*.css`) |
| Produtos/catálogo/clientes/fornecedores | `static/app.js`, `static/store-panel.js`, `static/product-*.js` |
| Estoque/inventário | `static/inventory-panel.js`, `static/inventory-actions-move.js` |
| Lista de compras/reposição | `static/store-panel.js`, `static/replenishment-panel.js` |
| Bot/painel de respostas | `static/bot-panel.js`, `static/bot-console.js`, `static/bot-panel.css` |
| Atendimento Automático Fiori | `static/management-panel.js`, `static/fiori-launchpad-automatico.css` |
| Canais WhatsApp (iframe) | `whatsapp_canais_ui.py` + `static/management-panel.js` |
| Agente de impressão | `static/print-agent.js`, `static/print-agent-windows.ps1`, `print_agent.py` |
| Ajuda | `static/help-panel.js`, `static/help-manual-extension.js` |
| Backend | `main.py`, `panel_auth.py`, `print_agent.py`, `whatsapp_canais_ui.py`, `windows_collector.py`, `shopping_list.py`, `replenishment_*.py`, `supplier_screen_refund_*.py`, `customer_credits.py`, `panel_bot_catalog_api.py`, demais módulos |
| Portal admin/proxy | `admin` (`app.py`, `pair3.py`, `phase*`, `dashboard_*`) |
| Bot/WAHA | `bot-api` (`main.py`, `modules/*`, `core_bot/*`) |
