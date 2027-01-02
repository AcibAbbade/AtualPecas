# Construção do Sistema — Atual Peças (`atual-pecas-basic`)

**Versão do repositório:** 1.5.5  
**Data de referência:** 02/01/2027  
**Escopo:** stack de produção `atual-pecas-basic` no servidor `wyse1` (`192.168.0.152`). Demais stacks do servidor não fazem parte desta documentação e não devem ser alteradas.

> Para o detalhamento operacional completo (mounts, envs, 303 rotas, tabelas, timers), ver `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md`, `RAIO_X_INVENTARIO_TECNICO_20270102.md` e `reconstrucao/20270102/`.

## 1. Visão geral

O Atual Peças é um sistema de gestão para loja de peças de celular composto por:

1. **Painel operacional** (`panel-primary`): FastAPI + SPA estática sem build, com catálogo, vendas de balcão/atendimento, pedidos, devoluções/trocas/garantias, estoque/contagem/lista de compras, fornecedores, financeiro, promoções, mensagens, Canais WhatsApp, console do bot e administração de colaboradores/permissões.
2. **Portal administrativo** (`admin-primary`): login mestre (Argon2id), proxy assinado por HMAC para `/painel-operacional/*`, rotas administrativas/legadas, pareamento QR e cards dos canais WhatsApp.
3. **Bot-api** (`bot-api`): atendimento automático das sessões WhatsApp 1–3 via WAHA/GOWS, consulta de catálogo do painel, saudações, horários, fallback, promoções, rodapé, pausa humana e preview do console.
4. **WAHA/GOWS** (`atual-waha-webjs-canais`): engine WhatsApp HTTP API com 4 sessões (`atual`, `atual-02`, `atual-03`, `atual-04`).
5. **Coletor WhatsApp 4 + agente Windows**: painel (`print_agent.py`, `windows_collector.py`) consulta a sessão `atual-04`, cria pedidos pagos das vendedoras, executa assistente de coleta, controla fila/lease e imprime cupom 80 mm em 2 vias via agente PowerShell.
6. **Infraestrutura Docker**: PostgreSQL 16.15, Redis 7.4.11, ingress Nginx, HAProxy (`bot-router`), filtro de eventos da linha 3, filtro de corte, Cloudflare Tunnel e exportador de logs.
7. **Rotinas do host**: systemd/cron para sincronização de contatos WhatsApp, backup de contatos, métricas de armazenamento e backup (com pendências conhecidas documentadas no roadmap).

### 1.1 Diagrama lógico

```
Internet / operadores
        │ HTTPS https://atual.cloudhoster.app
        ▼
Cloudflare Tunnel (cloudflared, host network)
        │
        ▼
ingress-primary (Nginx :8080 interno; host 127.0.0.1:8089 / 18089 / 192.168.0.152:8089)
        ▼
admin-primary (FastAPI login/admin/proxy HMAC)
   ├── /, /login, /api/cards, /avancado, /dashboard-3, /admin-novo ...
   └── /painel-operacional/* ──► panel-primary (FastAPI :8080)
                                         ├── PostgreSQL 16.15 (atual_pecas_bd)
                                         ├── Redis 7.4.11
                                         ├── WAHA/GOWS (status/coleta/console)
                                         ├── bot-api (preview/catálogo interno)
                                         └── estáticos SPA + agente nativo

WhatsApp ──WAHA/GOWS──► webhooks:
   atual / atual-02 ──► bot-router (HAProxy, DNS atual-basic-api) ──► bot-api:8000/webhooks/waha
   atual-03 ──────────► filtro-eventos-03:8095/webhooks/waha ──────► bot-api:8000
   atual-04 ──────────► sem webhook; panel-primary consulta periodicamente (print_agent.py)

PC da loja (agente Windows PowerShell)
   └── HTTPS + Bearer nativo ──► /painel-operacional/api/print-agent/native/{windows,next,result}
```

## 2. Containers, imagens e redes

| Container | Papel | Imagem/base | Persistência / pontos críticos | Estado em 02/01/2027 |
|---|---|---|---|---|
| `atual-pecas-basic-panel-primary-1` | Painel operacional | `atualpecas-painel:wa4-fila-2cae790` (local) | código em `/app/app`; binds de segredos, `contact-collection` e `system-storage` read-only | Up; health `/health` |
| `atual-pecas-basic-bd-1` | PostgreSQL 16.15 | `postgres:16.15` (local) | volume `atual-pecas-basic_bd_data`; segredo `bd_postgres_password` | Up healthy |
| `atual-pecas-basic-bot-api-1` | Bot/WhatsApp | `atual-bot-api-simple-query-rollback:20261117` | binds de módulos/releases históricas; volume `atual_basic_api` (`.ops_identity_config.json`, `.atual_waha_api_key`, `data`); segredos | Up healthy (`/readyz`) |
| `atual-pecas-basic-admin-primary-1` | Portal admin + proxy | `atualpecas-admin:wa4-869d864-1612-p1` | `/data` (cards); segredo HMAC; `admin.env` legado | Up healthy |
| `atual-pecas-basic-ingress-primary-1` | Nginx reverse proxy | `nginx:1.31.8` (local) | bind `ingress-primary.conf` | Up |
| `atual-waha-webjs-canais` | WAHA/GOWS 4 sessões | `devlikeapro/waha` (digest fixado) | volume `atual-waha-webjs-canais-gows` → `/app/.sessions` | Up; 4 sessões `WORKING` |
| `atual-pecas-basic-bot-router-1` | HAProxy webhooks/API | `haproxy:3.2.26` | bind `bot-router.final.cfg`; alias `atual-basic-api` | Up |
| `atual-filtro-eventos-03` | Filtro webhook linha 3 | `atual-linha3-filter:production` | código no container; porta 8095 publicada | Up |
| `atual-pecas-basic-filtro-eventos-corte-1` | Corte de eventos antigos | `atualpecas/filtro-eventos:20261105` | código no container | Up |
| `atual-pecas-basic-redis-1` | Cache/fila | `redis:7.4.11` | volume `atual_basic_redis` | Up |
| `atual-pecas-basic-cloudflared-1` | Túnel Cloudflare | `cloudflare/cloudflared` | bind `tunnel-runtime` (token) em host network | Up |
| `atual-pecas-basic-log-exporter-1` | Exportador de logs | `atual-bot-api-simple-query-rollback:20261117` | `/export/export_logs.py` ro; `/logs` rw | Up |

### 2.1 Redes
- `atual-pecas-basic_recovery` (`172.18.0.0/16`): rede principal; contém painel, bd, bot-api, admin, ingress, WAHA, Redis, bot-router, filtros e log-exporter. Aliases importantes: `panel-primary`, `bd`, `bot-api`, `admin-primary`, `ingress-primary`, `waha-canais`, `waha-contingencia-03`, `atual-waha-contingencia-03`, `bot-router`, `atual-basic-api`, `atual-filtro-eventos-03`, `redis`.
- `atual-pecas-basic_default` (`172.19.0.0/16`): usada por WAHA, ingress e bot-router para aliases compatíveis com WAHA. `atual-basic-api` resolve para o `bot-router`.
- `cloudflared` roda em `network_mode: host`.

### 2.2 Portas
| Serviço | Porta interna | Exposição host |
|---|---|---|
| ingress-primary | 8080 | `127.0.0.1:8089`, `127.0.0.1:18089`, `192.168.0.152:8089` |
| admin-primary / panel-primary | 8080 | apenas rede Docker |
| bot-api | 8000 | apenas rede Docker |
| bot-router | 8000 | `127.0.0.1:8201` |
| filtro-eventos-03 | 8095 | host `8095` |
| bd / redis / WAHA | 5432 / 6379 / 3000 | apenas rede Docker |
| cloudflared métricas | 20246 | `127.0.0.1:20246` |

## 3. Banco de dados (`atual_pecas_bd`)

- PostgreSQL 16.15, banco `atual_pecas_bd`, usuário `painel`; volume `atual-pecas-basic_bd_data`; ~385 MB em 02/01/2027.
- Extensões: `pgcrypto`, `pg_trgm`, `plpgsql`.
- Schemas: `public` (núcleo comercial/painel, 136 tabelas incluindo legado/backup `bak_*`, `*_before_*`), `ops` (51 tabelas + 3 views — atendimentos, identidades, mensagens WhatsApp, bot, permissões), `catalog` (38 tabelas + 6 views — espelho legado/Sheets), `device_registry` (5), `purchasing` (5), `sales` (16 legado PDV), `staging` (1).
- Domínios principais:
  - **Catálogo:** `products`, `product_categories`, `product_category_links`, `brands`, `manufacturers`, `quality_levels`, `suppliers`, `product_suppliers`, `product_sources`, `product_identifiers`, `product_attributes`, `product_device_models`, `device_models`, `device_model_aliases`, `product_photos`, `product_relations`, `product_management_profiles`, `bot_product_aliases`, `bot_catalog_visibility_rules`, `bot_keyword_rules`, `bot_model_code_brands`.
  - **Clientes/pedidos:** `contacts`, `contact_aliases`, `customer_orders`, `customer_order_items`, `customer_order_checkouts`, `customer_order_events`, `customer_order_sellers`, `customer_order_stock_reservations`, `customer_order_number_ledger`, `customer_order_number_reservations`, `sales_staff`, `sales_quotes`.
  - **Estoque/compras:** `products.stock_quantity/stock_counted_at/minimum_stock`, `minimum_stock_rules`, `minimum_stock_rule_assignments`, `shopping_manual_items`, `physical_inventory_sessions/items/scans`, `replenishment_documents/items/offsets/receipt_items`, `supplier_exchange_queue`, `supplier_screen_refund_lists/items/payments`.
  - **Pós-venda/financeiro:** `customer_returns`, `customer_return_events`, `customer_return_refund_vouchers`, `customer_return_sellers`, `customer_credit_entries`, `warranties`, `warranty_events`, `warranty_claims`, `warranty_claim_events`, `audit_events`, `panel_finance_*`, `panel_statistics_*`.
  - **Impressão/WA4/bot:** `print_agent_queue`, `print_agent_queue_events`, `print_agent_print_logs`, `print_agent_printer_lease`, `print_agent_storage_samples`, `print_agent_receiver_sync_state`, `print_agent_expired_keys`, `wa4_assistant_sessions/messages/outbox`, `wa4_intake_conversations`, `bot_fallback_audit`, `bot_order_message_events`.
  - **Configurações:** `app_settings`, `panel_return_settings`, `order_reservation_settings`, `panel_auto_refresh_settings`, `panel_catalog_source_settings`, `panel_physical_inventory_settings`, `panel_access_*`, `panel_users`, `panel_sessions`.
- Funções/triggers relevantes: `next_customer_order_number_5digits()` (numeração aleatória de pedidos), `wa4_guard_payment` (imutabilidade de checkout WA4 com exceção estreita para resposta pix/dinheiro), `wa4_capture`/`wa4_keep_key` (fila WA4), guards de códigos de barras/identificadores, notificação de mudança de catálogo e refresh de compatibilidade do bot.
- Schema sem dados: `reconstrucao/20270102/schema_atual_pecas_bd.sql`; tamanhos/linhas: `inventario_tabelas_banco.tsv`.
- Acesso em produção: via container `bd`/painel/bot; senha em arquivo secreto (`/run/secrets/...`), nunca no Git. O nome real do banco é `atual_pecas_bd` (o `POSTGRES_DB` inicial do container pode diferir; usar `atual_pecas_bd` em reconstruções).

## 4. Painel operacional (`panel-primary`)

**Código:** `/app/app` no container; cópia versionada em `coletor-windows-20261231/` (arquivos alterados) e snapshot integral `reconstrucao/20270102/panel-app.tar.gz`.  
**Stack:** Python 3.12, FastAPI 0.115.6, Uvicorn 0.34, Psycopg 3, SPA HTML/JS/CSS sem etapa de build.

### 4.1 Módulos Python principais
| Módulo | Responsabilidade |
|---|---|
| `main.py` | Núcleo da API: autenticação/sessão/CSRF, catálogo/produtos, pedidos/vendas, estoque, inventário, compras, devoluções/trocas, garantias, financeiro, clientes/créditos, promoções, configurações, rotas estáticas |
| `panel_auth.py` | Hashes PBKDF2, política de rotas/permissões fail-closed, CSRF, assinatura do proxy HMAC, sessão 12 h |
| `cost_guard.py` | Oculta custos para não administradores e valida fornecimento de custo |
| `print_agent.py` | Fila/lease de impressão, coletor WA4, parser de pedidos, assistente de coleta, opções clicáveis, outbox, agente nativo, logs e cupom |
| `windows_collector.py` | Inventário/seleção de computadores e impressoras Windows, heartbeat e validação |
| `whatsapp_canais_ui.py` | Tela Canais WhatsApp (iframe/4 iPhones), métricas por sessão, custos API Oficial, fallbacks, foto |
| `shopping_list.py` | Cálculo da lista de compras (mínimos, reservas, saldo negativo) |
| `replenishment_api/store/rules.py` | Documentos de reposição, abatimento de trocas, recebimento e regras |
| `supplier_screen_refund_api/store/rules.py` | Lista de ressarcimento de telas: inspeção, custo, pagamentos, encerramento |
| `customer_credits.py` | Ledger de crédito/compra/retirada com saldo não negativo |
| `panel_bot_catalog_api.py` | Projeção do catálogo do painel para o bot (`/api/bot/panel-catalog/*`) |
| `atual_catalogo_painel.py` / `atual_consulta_catalogo_final.py` | Índice/roteamento de categorias, produtos, apelidos e normalização (cópias no bot-api) |
| `customer_directory.py/api.py`, `customer_full_backup.py`, `whatsapp_customer_sync.py` | Diretório de clientes, backup comercial, sincronização de contatos WhatsApp |
| `commercial_backup.py` | Geração de backup lógico recuperável do banco comercial |
| `orders_lifecycle.py` | Condições de ciclo de vida dos pedidos |
| `catalog_settings_atomic.py`, `operational_catalog.py`, `catalog_service_auth.py`, `catalog_global_sql.py` | Configuração atômica de catálogo, catálogo legado/Sheets, autenticação do contrato interno |
| `product_codes.py`, `product_dimensions.py`, `product_merge_rules.py`, `attributes_api.py` | Código de produto, dimensões, mesclagem de duplicados, atributos |
| `bot_console_api.py`, `bot_console_preview.py`, `error_audit.py`, `about_storage.py` | Proxy/preview do console, auditoria de erros, armazenamento |
| `migrations/*.sql` e `migrations/rollback/` | Migrações históricas e de release (o schema dump é a autoridade do estado atual) |

### 4.2 Frontend SPA
- `static/index.html` carrega 105 assets com `?rev=` (cache-busting); `index.html` é servido com `Cache-Control: no-store`. Lista completa de 131 arquivos do snapshot em `static_files_painel.tsv`.
- Principais módulos JS: `app.js` (shell SPA, helpers, produtos/catálogo), `auth.js` (login/sessão/permissões visuais), `access-admin.js` (colaboradores/segurança/configurações), `management-panel.js` (Gestão, Financeiro, Configurações, Atendimento Automático), `bot-panel.js` / `bot-console.js` (respostas, apelidos, fallbacks, categorias, relacionamentos, visibilidade, promoções, console), `sales-workbench.js` (venda rápida/balcão, barra de pagamento/popup dinheiro), `orders-panel.js` (pedidos, checkout, entrega, cancelamento, garantias, impressão), `returns-panel.js` (devoluções/trocas/película/cupons), `replenishment-panel.js`, `supplier-screen-refunds.js`, `inventory-panel.js`, `workflow-panels.js` (navegação por áreas e Mobile), `store-panel.js` (clientes/loja), `customer-credits.js`, `print-agent.js` (agente de impressão), `whatsapp-customer-badge.js`, `panel-auto-refresh.js`, `sidebar-session.js`, `help-panel.js`, `help-manual-extension.js`.
- Temas visuais: `lime`, `rose`, `violet`, `neutral`, `basic` (preferência local do navegador; `management-panel.js` propaga o tema ao iframe de Canais).
- Proxy do admin reescreve caminhos `/api/` e `/static/` para `/painel-operacional/api/` e `/painel-operacional/static/` no HTML/CSS/JS servido; chamadas diretas a `/static/` na porta do ingress retornam 404 por design (usar `/painel-operacional/static/`).

### 4.3 Cache e estáticos
- Após qualquer alteração de JS/CSS, atualizar `?rev=` em `static/index.html` e copiar o arquivo para o container.
- Rotas de página servida pelo painel usam `no-store` (ex.: SPA catch-all e `/whatsapp-canais`).
- O iframe de Canais WhatsApp usa `/painel-operacional/whatsapp-canais?theme=...&rev=...`, com `max-width: 860px` no painel embutido e `Cache-Control: no-store`; não alterar o modo standalone nem outras telas ao mexer nele.

## 5. Portal administrativo (`admin-primary`)

- Código `/app` snapshot `reconstrucao/20270102/admin-app.tar.gz`; entrypoint `app:app` (FastAPI + Uvicorn :8080).
- Funções: login mestre (`ADMIN_USERNAME`, hash Argon2id `ADMIN_PASSWORD_HASH`, `SESSION_SECRET`), dashboard/cards dos canais WhatsApp, proxy `/painel-operacional/*` assinado por HMAC, telas administrativas/legadas (`/avancado`, `/dashboard-3`, `/admin-novo`, `/admin/fontes-dados`, `/admin/apis`), pareamento QR (`pair3.py`), rotas `phase*` de atendimento/equipe/PDV legado e dashboard de aprendizado do bot.
- Proxy do painel:
  - encaminha métodos GET/HEAD/POST/PUT/PATCH/DELETE/OPTIONS para `ATUAL_OPERATIONAL_PANEL_UPSTREAM` (`http://panel-primary:8080`);
  - para o usuário mestre autenticado adiciona cabeçalhos HMAC (`x-atual-panel-proxy-ts`, `nonce`, `signature`) usando `/run/secrets/panel-proxy-hmac`; painel valida assinatura/skew/nonce;
  - encaminha cookies do painel e CSRF; não expõe `/api/bot/*` a usuários comuns (somente mestre/delegado);
  - encaminha `Authorization: Bearer` do agente somente nos 3 endpoints nativos de impressão;
  - bloqueia login do painel como mestre? O login mestre ocorre no portal/admin; conta mestre do painel não é cadastrada via bootstrap (retorna 410).
- Rotas principais do admin: ver `reconstrucao/20270102/endpoints_admin.tsv`; dashboard Raiz `/` redireciona para `/painel-operacional/`.
- Login mestre: sessão assinada; senha do portal não fica no banco do painel.

## 6. Bot-api e WAHA

- Container `atual-pecas-basic-bot-api-1`; Python 3.12.13; imagem `atual-bot-api-simple-query-rollback:20261117`; Uvicorn `main:app :8000`; código efetivo no snapshot `reconstrucao/20270102/bot-api-app.tar.gz`.
- Muitos módulos vêm de bind mounts de releases históricas no host; o snapshot já contém o conteúdo efetivo de `/app`. Não montar volume nomeado como bind de diretório (risco de `IsADirectoryError`).
- Rotas: `/`, `/health`, `/readyz`, `POST /atender`, `POST /webhooks/waha`, `POST /internal/bot-console/preview`, `/api/notificacoes` (GET/PUT), `micro_auth` opcional.
- Módulos: `modules/chatbot/runtime.py|transport.py`, `modules/waha.py`, `modules/atual_consulta_catalogo_final.py`, `modules/atual_catalogo_painel.py`, `modules/panel_db_catalog.py`, `modules/saudacao_p0.py`, `modules/atual_saudacoes.py`, `modules/fallback_sjc.py`, `modules/pending_human_runtime.py`, `modules/ops_*` (identidade/atendimento/grupos/controle humano), `modules/atual_resiliencia.py`, `modules/bot_console_preview*.py`, `modules/notificacoes_api.py`, `modules/readiness.py`, `modules/runtime_guard.py`, `modules/session_scope.py`.
- Dependências: PostgreSQL (`DATABASE_URL`, banco `atual_pecas_bd`), Redis (`REDIS_HOST=redis`), WAHA (`WAHA_URL=http://waha-contingencia-03:3000`), painel (`ATUAL_PANEL_DATABASE_API_URL=http://panel-primary:8080`), tokens de catálogo/preview.
- Segredos/arquivos privados do bot: `/app/.atual_waha_api_key`, `/app/.ops_identity_config.json`, `/app/data/mensagens.json`, `/app/data/sinonimos.json`, `/run/secrets/atual_catalog_token`, `/run/secrets/bot_console_preview_token`, `/run/secrets/db-password`. Não estão no tar; restaurar do backup seguro.
- WAHA: engine GOWS, API key em env/arquivo, sessões no volume `atual-waha-webjs-canais-gows`; `atual-04` sem webhook; `atual-03` via filtro `atual-filtro-eventos-03` (`UPSTREAM` aponta para o bot-api na rede recovery); `atual`/`atual-02` via `atual-basic-api` (HAProxy).
- Filtro linha 3: FastAPI `filtrar_linha3:app` na porta 8095, recebe webhook WAHA e encaminha ao bot-api; filtro de corte (`atual-pecas-basic-filtro-eventos-corte-1`) descarta eventos antigos.
- Log-exporter: roda `python3 /export/export_logs.py`, consulta `bot_fallback_audit`, `bot_order_message_events`, `customer_orders` e `ops.attendance_messages`, grava CSV/JSON em `/logs` (host `stack/logs-export`), intervalo 300 s.

## 7. Impressão, agente Windows e coletor WA4

- **No painel:** `print_agent.py` (router `/api/print-agent/*`), `windows_collector.py`, tabelas `print_agent_*`; agente nativo PowerShell em `static/print-agent-windows.ps1` (mesma versão `AGENT_VERSION` do backend).
- **Fluxo nativo:** agente instalado em `%LOCALAPPDATA%\AtualPecas\Agente\` (auto-start), envia inventário/heartbeat a `/native/windows`, retira cupom em `/native/next` (somente estação/revisão designada), imprime em processo filho (serial COM, fila Windows ou TCP 9100), confirma em `/native/result` (`accepted=true/false`). Servidor devolve atualização de script no `/native/windows` quando versão difere.
- **Seleção:** painel → Agente de impressão → Computador coletor; seleção `station` + impressora + modo (`manual`, `default`, `paused`), lease/revisão; somente um coletor ativo. Lista impressoras USB/Serial, Windows e rede/IP; teste de impressão isolado sem pedido/estoque; diagnóstico de pré-requisitos.
- **Token nativo:** `/run/secrets/native-printer-token` no painel (cópia host em `stack/secrets/native-printer-token`); reinstalar/recriar se o container for recriado sem volume. O proxy encaminha Bearer apenas para os três POSTs nativos.
- **Cupom oficial:** 80 mm, 2 vias (cliente/loja), ESC/POS com CP860, corte parcial/total; fonte de verdade `PADRAO_CUPOM_OFICIAL.md`. Não incluir propaganda/rodapé do bot.
- **Coleta WA4:** loops do painel (`orders_only_loop`/`receive_only_loop`) consultam WAHA a cada ~0,5–30 s conforme modo; parser de mensagens das vendedoras, assistente, outbox, fila de impressão e logs. `wa4_collection_assistant_v1` desliga para “somente recepção”. `WA4_RECEIVE_ONLY`, `WA4_ORDERS_ONLY`, `WA4_TEST_SENDERS`, `WA4_FUTURE_STARTS` controlam o modo.
- **Sem impressão automática:** painel também gera comprovantes/cupons via navegador (iframe 80 mm) para comprovante de pagamento, cupom de devolução/troca e orçamento.

## 8. Autenticação, segurança e permissões

- **Portal admin:** login `POST /login`; hash Argon2id; sessão `itsdangerous` assinada com `SESSION_SECRET`; cookie `HttpOnly`/SameSite (configurável `COOKIE_SECURE`); proteção de tentativas e confirmação administrativa.
- **Proxy do painel:** HMAC SHA-256 sobre timestamp + nonce + método + path + query + sha256(body), segredo compartilhado `panel-proxy-hmac` (≥32 bytes), skew 60 s e nonce de uso único; somente usuário mestre/delegado autorizado recebe asserção.
- **Painel:** login próprio em `/api/auth/login`; senha PBKDF2-SHA256 600.000 iterações; sessão cookie HttpOnly `atual_panel_session` 12 h; CSRF `atual_panel_csrf` em mutações; bootstrap público desabilitado (410). A sessão do mestre pode vir do proxy assinado.
- **Política de rotas:** `panel_auth.py` define `route_policy` por prefixo/método; rota desconhecida sob `/api/` nega (fail closed). Permissões por ação (`orders:*`, `returns:*`, `customers:*`, `inventory:*`, `collaborators:*`, `settings:*`); `admin` total; `delegated_admin`/`combined` por permissão; `seller` limitado a pedidos + devolução básica; `mobile_stock` limitado a estoque.
- **Senhas especiais:** Financeiro e Estatísticas têm hash PBKDF2 próprio em `panel_finance_security`/`panel_statistics_security`, bloqueio 5 tentativas/15 min, cookie de desbloqueio (30 min para Financeiro), auditoria; cancelamento de pedido reutiliza a senha do Financeiro.
- **Segredos (somente localização):**
  - `bd/secrets/postgres_password` → `/run/secrets/bd_postgres_password` (bd) e `/run/secrets/db-password` (painel);
  - `bot-catalog-api-token`, `bot-console-preview-token`, `panel-proxy-hmac`, `native-printer-token`, `waha-photo-access.json` em `/run/secrets/` / `stack/secrets/`;
  - `WAHA_API_KEY` em WAHA, bot-api, admin, `.atual_waha_api_key` e `waha-photo-access.json`;
  - `DATABASE_URL`/`OPS_DB_PASSWORD` (não logar);
  - `atual-cloudhoster.token` (cloudflared);
  - `.ops_identity_config.json` (volume `atual_basic_api`);
  - `admin.env` legado (lab-private).
- **Regra:** nunca copiar valores de segredos, senhas, tokens, hashes ou dumps de dados para documentos, logs, issues ou Git. Este repositório contém apenas caminhos, nomes e exemplos (`env/*.env.example`).
- **Dados pessoais:** nomes/telefones de clientes, mensagens e sessões WAHA ficam apenas em banco/volume/backup criptografado; logs de impressão seguem retenção configurável.

## 9. Deploy, operação e rollback

### 9.1 Como o código é publicado
- O painel em produção pode ter arquivos alterados por `docker cp` na camada gravável do container (além da imagem). **Recriar o container sem copiar os arquivos versionados perde essas alterações.** Sempre manter cópias em `coletor-windows-20261231/` (raiz do painel) e/ou no snapshot.
- Alterações de bot-api podem estar em bind mounts no host (`/home/master/runtime-releases/...`, `/home/master/overlays/...`, `/home/master/projetos/AtualPecas/stack/runtime-releases/...`); o caminho exato está em `ESTADO_FUNCIONAL_BOT_20261231.md` e `container_inventory.json`.
- Procedimento padrão de publicação (somente stack `atual-pecas-basic`):
  1. backup dos arquivos/tabelas em `/home/backups/atualpecas/<slug>-<data>/`;
  2. editar cópia local versionada; validar sintaxe (`ast.parse`/`py_compile`, `node --check`) e teste transacional com rollback;
  3. copiar ao host remoto via `scp` e ao container via `docker cp`;
  4. `docker exec <container> chown 1000:1000 <arquivos>`;
  5. reiniciar somente o container afetado (`docker restart ...`); nunca reiniciar/tocar outras stacks;
  6. conferir health/readyz e logs;
  7. gerar patch, atualizar docs/VERSION/CHANGELOG/manifest/snapshot e commitar/tag/push no Git;
  8. validar em navegador autenticado quando houver UI (Ctrl+F5 se cache).
- Health checks:
  - painel: `GET /health` → `{"status":"ok",...}`; via ingress/admin `/painel-operacional/health`;
  - bot: `GET /health` → `{"status":"healthy"}`; `GET /readyz` → `{"status":"ready","checks":{"postgres":"ok","redis":"ok"}}`;
  - admin: `GET /health` (valida WAHA/sessões);
  - banco: `docker ps` healthy + consultas de contagem/constraints.
- Cache-busting: qualquer mudança em estáticos exige novo `?rev=` em `static/index.html` (e nos pontos que montam URL, ex.: iframe de canais).

### 9.2 Backup e recuperação de desastre
- **Runbook mestre:** `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md` (seção 13) + `reconstrucao/20270102/README.md`.
- Artefatos que precisam existir fora do GitHub (off-site, cifrados):
  1. dump de dados do banco `atual_pecas_bd` (preferencialmente `pg_dump -Fc`; `scripts/backup_completo.sh` gera);
  2. segredos/arquivos privados (tar de `stack/secrets`, `bd/secrets`, `tunnel-runtime`, `lab-private/admin.env`, `bot-catalog-api-token`, `.ops_identity_config.json`, `.atual_waha_api_key`) ou capacidade de regenerá-los de forma consistente;
  3. volume WAHA (`/app/.sessions`) ou os 4 celulares para reemparelhar QR;
  4. token do túnel Cloudflare ou acesso à conta/DNS `atual.cloudhoster.app`;
  5. agente Windows/instalador, token nativo, config de impressoras/drivers/rede e acesso ao PC da loja;
  6. imagens customizadas (`docker save`) ou build a partir dos snapshots/Dockerfiles;
  7. credencial Google Sheets somente se voltar a usar importação (hoje pausada).
- **Reconstrução resumida (9 fases do RAIO X):** preparar host limpo → preencher envs/segredos → buildar imagens a partir do snapshot → subir banco e restaurar schema+dump → subir Redis/WAHA/painel/bot/admin/ingress e validar health → subir auxiliares/túnel → restaurar rotinas host → instalar/validar agente Windows e impressão → checklist de validação (health, WAHA 4 sessões, login, catálogo/bot, venda/estoque/cupom, devolução/troca/película, lista de compras, impressão física, backup/restauração).
- **Atenção operacional atual (02/01/2027):**
  - cron `/etc/cron.d/atual-pecas-backup` aponta para containers antigos inexistentes (`atual-postgres`/`atual-redis`) — **não há backup diário automático válido do banco atual**;
  - timers `atualpecas-contatos-backup` e `atualpecas-storage-metrics` estão falhando;
  - volume WAHA e segredos não têm backup automático; manter cópia off-site e testar restauração periodicamente.
- **Rollback de código:** restaurar `.before` do backup no container/host afetado, `chown 1000:1000`, reiniciar somente o container, conferir health/readyz; para banco, aplicar SQL de rollback da release ou restaurar dump/tabelas do backup. Sempre registrar o rollback em `audit_events`/documento quando aplicável.

## 10. Matriz de componentes e responsabilidades

| Necessidade | Onde fica |
|---|---|
| Regra comercial / dados | Banco `atual_pecas_bd` + `main.py` + módulos de domínio |
| Tela e navegação | `static/index.html` + JS/CSS em `static/` + proxy do admin |
| Autenticação do painel | `main.py` + `panel_auth.py` + `auth.js` |
| Autenticação do portal/proxy | `admin` (`app.py`, `pair3.py`) + HMAC `panel-proxy-hmac` |
| Atendimento WhatsApp 1–3 | `bot-api` + módulos bind-mounted + WAHA + filtro linha 3/router |
| Coletor/assistente WhatsApp 4 | `panel-primary` (`print_agent.py`) + WAHA `atual-04` |
| Impressão | `print_agent.py` + `print-agent-windows.ps1` + agente no PC + fila/tabelas |
| Catálogo do bot | Banco do painel + endpoints internos `/api/bot/panel-catalog/*` |
| Métricas/custos de canais | `whatsapp_canais_ui.py` + `ops.attendance_messages` + `print_agent_queue` + outbox |
| Backup/reconstrução | `reconstrucao/20270102/` + `RAIO_X_*` + `/home/backups/atualpecas/` |

## 11. Limites e cuidados de evolução

- **Isolamento absoluto:** alterar somente `atual-pecas-basic` (painel, banco, bot-api quando necessário); nunca tocar `ponto7`, `servmil`, `abbade`, `logcol`, `portainer` ou outras stacks.
- **R-40:** proibido alterar com risco de falha sem backup, rollback e teste; em dúvida, parar e perguntar ao proprietário.
- **Código histórico em bind mounts:** o bot-api depende de caminhos de releases no host; o snapshot `bot-api-app.tar.gz` é a referência portátil. Não montar diretório de volume como bind de arquivo.
- **Mudanças de schema:** aditivas/idempotentes, com migração versionada em `coletor-windows-20261231/` e rollback correspondente; o dump de schema é a autoridade para reconstrução.
- **Recriar container do painel:** recopiar todos os arquivos versionados alterados (principalmente `main.py`, `print_agent.py`, `whatsapp_canais_ui.py`, `static/*`) e recriar `/run/secrets/native-printer-token`, `db-password`, `panel-proxy-hmac`, tokens de bot etc.
- **Segredos e PII nunca no Git:** manter o bundle de reconstrução sanitizado.
