# Inventário técnico — Atual Peças (`atual-pecas-basic`) — 02/01/2027

Complemento do `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md`. Este arquivo concentra os detalhes operacionais e referências de máquina. **Nenhum valor de segredo é reproduzido aqui.**

---

## 1. Containers ativos

Fonte detalhada (comandos, entrypoint, env keys, mounts, aliases, IPs, portas, labels): `reconstrucao/20270102/container_inventory.json`.

| Container | Serviço/Compose | Imagem (tag/digest local) | Redes / aliases | Portas host | Mounts/volumes persistentes | Restart | Saúde/estado |
|---|---|---|---|---|---|---|---|
| `atual-pecas-basic-panel-primary-1` | sem label compose atual | `atualpecas-painel:wa4-fila-2cae790` / `sha256:bcd49f98…` | `recovery` (`panel-primary`) | — | binds: 7 (segredos, contact-collection, system-storage) | unless-stopped | running; sem healthcheck Docker |
| `atual-pecas-basic-bd-1` | `atual-pecas-basic/bd` | `sha256:cf78e766…` (PostgreSQL 16.15) | `recovery` (`bd`) | — | volume `atual-pecas-basic_bd_data` → `/var/lib/postgresql/data`; segredo bd | unless-stopped | healthy |
| `atual-pecas-basic-bot-api-1` | `atual-pecas-basic/bot-api` | `atual-bot-api-simple-query-rollback:20261117` | `recovery` (`bot-api`) | — | ~50 binds de código/módulos + volume `atual-pecas-basic_atual_basic_api` + 3 segredos | unless-stopped | healthy (`/readyz`) |
| `atual-pecas-basic-admin-primary-1` | `atual-pecas-basic/admin-primary` | `atualpecas-admin:wa4-869d864-1612-p1` / `sha256:0b0b2f2d…` | `recovery` (`admin-primary`) | — | `/data` (bind `admin-cards-data`), segredo HMAC, `admin.env` legado | unless-stopped | healthy |
| `atual-pecas-basic-ingress-primary-1` | sem label compose atual | `sha256:2db7d285…` (Nginx 1.31.8) | `default`, `recovery` (`ingress-primary`) | `127.0.0.1:8089`, `127.0.0.1:18089`, `192.168.0.152:8089` → 8080 | bind `ingress-primary.conf` | unless-stopped | running |
| `atual-waha-webjs-canais` | `atual-pecas-basic/waha-canais` | `devlikeapro/waha:latest` / `sha256:2fc1787d…` | `default`+`recovery` (`waha-canais`, `waha-contingencia-03`, `atual-waha-contingencia-03`) | — | volume `atual-waha-webjs-canais-gows` → `/app/.sessions` | unless-stopped | running; 4 sessões WORKING |
| `atual-pecas-basic-bot-router-1` | `atual-pecas-basic/bot-router` | `sha256:58938405…` (HAProxy 3.2.26) | `default`+`recovery` (`atual-basic-api`, `bot-router`) | `127.0.0.1:8201` → 8000 | bind `bot-router.final.cfg` | unless-stopped | running |
| `atual-filtro-eventos-03` | standalone (sem label compose) | `atual-linha3-filter:production` | `recovery` (nome DNS próprio) | `8095` → 8095 | nenhum | no | running |
| `atual-pecas-basic-filtro-eventos-corte-1` | `atual-pecas-basic/filtro-eventos-corte` | `atualpecas/filtro-eventos:20261105` | `recovery` (`filtro-eventos-corte`, `atual-filtro-eventos`) | — | nenhum | unless-stopped | running |
| `atual-pecas-basic-redis-1` | `atual-pecas-basic/redis` | `sha256:ff02b58f…` (Redis 7.4.11) | `recovery` (`redis`, `atual-basic-redis`) | — | volume `atual-pecas-basic_atual_basic_redis` → `/data` | unless-stopped | running |
| `atual-pecas-basic-cloudflared-1` | `atual-pecas-basic/cloudflared` | `sha256:0aa26e28…` | `host` | métricas `127.0.0.1:20246` | bind `tunnel-runtime` → `/etc/cloudflared` (token) | unless-stopped | running |
| `atual-pecas-basic-log-exporter-1` | `atual-pecas-basic/log-exporter` | `atual-bot-api-simple-query-rollback:20261117` | `recovery` | — | bind `/export/export_logs.py` ro; `/logs` rw | unless-stopped | running |

- Container extra parado: `atual-pecas-basic-bot-catalogo-laboratorio-1` (exited, imagem local de laboratório; não faz parte do fluxo ativo).
- Container `atual-filtro-eventos-03` está fora de label Compose, mas é necessário ao webhook da sessão `atual-03`; seu `/app` foi incluído no snapshot `filtro-eventos-03-app.tar.gz`.
- `atual-basic-api` resolve para `atual-pecas-basic-bot-router-1` (172.19.0.4 na rede default); `bot-router` usa `bot-api`/`atual-pecas-basic-bot-api-1:8000`.

---

## 2. Imagens e dependências

| Componente | Python/base | Requirements de referência |
|---|---|---|
| Painel | Python 3.12.14 | `reconstrucao/20270102/requirements/panel.txt` (40 linhas, inclui FastAPI 0.115.6, Uvicorn 0.34.0, psycopg 3.2.3, Google APIs) |
| Bot-api | Python 3.12.13 | `requirements/bot-api.txt` (16 linhas; FastAPI, Uvicorn, psycopg2-binary, redis) |
| Admin | Python 3.12.14 | `requirements/admin.txt` (32 linhas; Argon2, httpx, itsdangerous, psycopg2-binary) |
| Filtros | Python 3.12.13 | `requirements/filtro-eventos-03.txt` (16 linhas) |
| PostgreSQL | 16.15 | imagem `postgres:16.15` (local `sha256:cf78e766…`) |
| Redis | 7.4.11 | imagem local `sha256:ff02b58f…` |
| Nginx ingress | 1.31.8 | imagem local `sha256:2db7d285…` |
| HAProxy | 3.2.26 | imagem local `sha256:58938405…` |
| WAHA | `devlikeapro/waha` (GOWS) | digest `sha256:2fc1787ddbd343ed2e7d59482846d1b22aa5ca134e29aa8d42d0e88c54e24779` |
| Cloudflared | `cloudflare/cloudflared:latest` local `sha256:0aa26e28…` | comando `--no-autoupdate tunnel --metrics 127.0.0.1:20246 run --token-file /etc/cloudflared/atual-cloudhoster.token` |

Dockerfiles de reconstrução: `reconstrucao/20270102/Dockerfile.{painel,bot-api,admin,filtro-eventos-03,filtro-eventos-corte}`.

---

## 3. Redes, portas e DNS internos

- `atual-pecas-basic_recovery`: `172.18.0.0/16`; aliases/endereços observados:
  - `panel-primary` `.5`
  - `bd` `.4`
  - `bot-api` `.3`
  - `admin-primary` `.7`
  - `ingress-primary` `.11`
  - `atual-waha-contingencia-03`/`waha-canais` `.8`
  - `bot-router`/`atual-basic-api` `.6`
  - `atual-filtro-eventos`/`filtro-eventos-corte` `.10`
  - `atual-filtro-eventos-03` `.9`
  - `redis` `.2`
  - `log-exporter` `.13`
- `atual-pecas-basic_default`: `172.19.0.0/16`; `ingress` `.2`, `waha` `.3`, `bot-router` (`atual-basic-api`) `.4`.
- Publicação host: ingress `8089`/`18089`, bot-router `127.0.0.1:8201`, filtro linha3 `8095`, Portainer/outras stacks fora do escopo não alterar.
- Cloudflared roda em `host`; túnel público `atual.cloudhoster.app` deve apontar para `http://127.0.0.1:8089` (ou `192.168.0.152:8089`) no painel Cloudflare.
- Resolução interna importante: `waha-contingencia-03`, `atual-waha-contingencia-03`, `waha-canais`, `panel-primary`, `admin-primary`, `bot-api`, `atual-basic-api`, `bd`, `redis`.

---

## 4. Variáveis de ambiente por componente

Lista completa de chaves em `container_inventory.json`; modelos preenchíveis em `reconstrucao/20270102/env/*.env.example`.

### 4.1 Painel (`panel-primary`)

- **Banco:** `DATABASE_HOST=bd`, `DATABASE_PORT=5432`, `DATABASE_NAME=atual_pecas_bd`, `DATABASE_USER=painel`, `DATABASE_PASSWORD_FILE=/run/secrets/db-password`.
- **Execução:** `PANEL_BACKGROUND_TASKS=1`, `APP_NAME=Atual Peças · Painel Operacional`, `PYTHONUNBUFFERED=1`, `PYTHONDONTWRITEBYTECODE=1`.
- **Proxy/console/catálogo:** `PANEL_PROXY_HMAC_FILE=/run/secrets/panel-proxy-hmac`, `BOT_CONSOLE_PREVIEW_TOKEN_FILE=/run/secrets/bot_console_preview_token`, `BOT_CONSOLE_PREVIEW_URL=http://bot-api:8000/internal/bot-console/preview`, `BOT_CATALOG_API_TOKEN_FILE=/run/secrets/bot-catalog-api-token`, `BOT_CATALOG_LIVE_CUTOVER=1`, `BOT_CATALOG_LEGACY_GET_COMPAT=1`, `ATUAL_BOT_SCREEN_DATASET_SHA256=6ddb0f7e…`.
- **WA4:** `WA4_RECEIVE_ONLY=0`, `WA4_ORDERS_ONLY=1`, `WA4_TEST_SENDERS` (JSON; valores atuais somente no ambiente/backup), `WA4_FUTURE_STARTS` (JSON; idem).
- **Catálogo/Sheets:** `OPERATIONAL_CATALOG_DSN=`, `OPERATIONAL_CATALOG_DSN_FILE=`, `GOOGLE_SERVICE_ACCOUNT_FILE=`, `GOOGLE_SYNC_INTERVAL_MINUTES=0` (importação Sheets desativada em código).
- **Segredos montados:** `/run/secrets/db-password`, `/run/secrets/panel-proxy-hmac`, `/run/secrets/bot_console_preview_token`, `/run/secrets/bot-catalog-api-token`, `/run/secrets/waha-photo-access.json`.
- **Mounts:** `/app/contact-collection` (ro), `/app/system-storage` (ro).
- **Sem env de porta/senha hardcoded;** `main.py` lê `DATABASE_PASSWORD_FILE` ou `DATABASE_URL`.

### 4.2 Bot-api

- `DATABASE_URL=postgresql://painel:<senha>@bd:5432/atual_pecas_bd` (segredo).
- `WAHA_API_KEY` (segredo; igual ao WAHA), `WAHA_URL=http://waha-contingencia-03:3000`, `WAHA_SESSION_URLS_JSON={"atual":"http://waha-contingencia-03:3000","atual-02":"http://waha-contingencia-03:3000","atual-03":"http://waha-contingencia-03:3000"}`.
- `ATUAL_LINHA1_GOWS_ENABLED=false`, `ATUAL_LINHA2_GOWS_ENABLED=false`, `ATUAL_LINHA3_GOWS_ENABLED=true`, `ATUAL_LINHA3_GOWS_URL=http://atual-waha-contingencia-03:3000`, `ATUAL_LINHA3_GOWS_KEY` (segredo).
- `ATUAL_PANEL_DATABASE_API_URL=http://panel-primary:8080`, `ATUAL_CATALOG_TEXT_PREWARM=1`, `ATUAL_AFTER_HOURS_ALLOWLIST` (lista de números internos; ver ambiente/backup).
- `REDIS_HOST=redis`, `REDIS_PORT=6379`.
- `BOT_CATALOG_API_TOKEN_FILE=/run/secrets/bot-catalog-api-token` (o arquivo é montado no container como `/run/secrets/atual_catalog_token`), `BOT_CONSOLE_PREVIEW_TOKEN_FILE=/run/secrets/bot_console_preview_token`.
- Arquivos privados no volume/arquivo: `/app/.atual_waha_api_key` (chave WAHA), `/app/.ops_identity_config.json` (chaves: `db_host`, `db_port`, `db_name`, `db_user`, `db_password`, `waha_base_url`, `waha_api_key`), `/app/data/mensagens.json` e `/app/data/sinonimos.json` (configs não secretas).
- Code snapshot já contém os arquivos ativos de `/app/modules` e `/app/core_bot` (originalmente bind mounts de dezenas de releases no host; caminhos exatos em `container_inventory.json`).

### 4.3 Admin

- `ATUAL_CURRENT_PROJECT=atual-pecas-basic`, `COMPANY_NAME=Atual Peças`, `ADMIN_USERNAME=SILVANA` (nome de login do admin atual; ajustável), `ADMIN_PASSWORD_HASH` (Argon2id), `SESSION_SECRET` (segredo), `COOKIE_SECURE=false` (produção atual; revisar se HTTPS direto), `ATUAL_PUBLIC_URL=https://atual.cloudhoster.app`.
- `ATUAL_OPERATIONAL_PANEL_UPSTREAM=http://panel-primary:8080`, `PANEL_PROXY_HMAC_FILE=/run/secrets/panel-proxy-hmac`.
- `WAHA_BASE_URL=http://waha-contingencia-03:3000`, `WAHA_API_KEY` (segredo), `WHATSAPP_SLOTS=atual,atual-2,atual-3`, `WHATSAPP_MANAGED_SLOTS=atual`, `WHATSAPP_LABELS=WhatsApp 1,WhatsApp 2,WhatsApp 3`.
- `OPS_DB_HOST=bd`, `OPS_DB_PORT=5432`, `OPS_DB_NAME=atual_pecas_bd`, `OPS_DB_USER=painel`, `OPS_DB_PASSWORD` (segredo).
- `PDV_INTERNAL_SECRET` (segredo), `PDV_API_BASE_URL=http://atual-pdv-api:8000` (legado/integrado), `ATUAL_LINHA1/2/3_GOWS_*` (linha3 habilitada).
- Bind `/data` → host `stack/admin-cards-data`; bind `/run/secrets/atual-waha-lab.env` → `recovery/lab-private/admin.env`.

### 4.4 WAHA

- `WHATSAPP_DEFAULT_ENGINE=GOWS`, `WAHA_API_KEY` (segredo), `WAHA_SESSION_CONFIG_IGNORE_STATUS=true`, `WHATSAPP_HOOK_EVENTS=message`, `WAHA_EVENTS_DOWNLOAD_MEDIA=false`, `WAHA_DASHBOARD_ENABLED=false`, `NODE_OPTIONS=--max-old-space-size=16384`, `WAHA_GOWS_PATH=/app/gows`, `WAHA_GOWS_SOCKET=/tmp/gows.sock`, `CHOKIDAR_USEPOLLING=1`, `CHOKIDAR_INTERVAL=5000`, `WAHA_ZIPPER=ZIPUNZIP`, `GODEBUG=netdns=cgo`.
- Volume de sessões `atual-waha-webjs-canais-gows` → `/app/.sessions` (contém estado de pareamento; backup off-site crítico).

### 4.5 Filtros / bot-router / log-exporter / banco

- `bot-router`: `CANDIDATE_API_HOST=bot-api`; config HAProxy em `config/bot-router.final.cfg`; imagem HAProxy 3.2.26.
- `atual-filtro-eventos-03`: `WAHA_CUTOFF_UNIX=1734835200`, `UPSTREAM=http://172.18.0.3:8000` (em produção IP fixo do bot-api; no compose reconstruído `http://bot-api:8000`).
- `atual-pecas-basic-filtro-eventos-corte-1`: `WAHA_CUTOFF_UNIX=1793900966`.
- `log-exporter`: `DATABASE_URL` (segredo DSN), `LOG_EXPORT_DIR=/logs`, `LOG_EXPORT_INTERVAL=300`.
- `bd`: `POSTGRES_DB=painel_atual_pecas` (criação inicial; banco real `atual_pecas_bd` existe na instância), `POSTGRES_USER=painel`, `POSTGRES_PASSWORD_FILE=/run/secrets/bd_postgres_password`, `PGDATA=/var/lib/postgresql/data/pgdata`.

---

## 5. Chaves de `app_settings` (tabela pública)

Lista observada em 02/01/2027 (valores considerados operacionais/PII ficam no banco/backup, não neste documento):

| Chave | Uso |
|---|---|
| `mensagem_promocional` | Rodapé permanente das respostas encontradas do bot |
| `opcoes_pecas_bot` | Configuração/opções do atendimento do bot |
| `bot_fallback_coleta` | Configuração de fallback/coleta |
| `bot_fechamentos_programados_v1` | Fechamentos programados/avisos (ex.: Ano Novo) |
| `print_agent_settings` | Cópias, remetentes autorizados, retenção, impressão direta, impressora/rede |
| `print_agent_receiver` | Número/identidade do recebedor WA4 |
| `native_printer_heartbeat` | Último heartbeat do coletor nativo (ISO UTC) |
| `print_agent_print_log_settings` | Retenção/limpeza dos logs de impressão |
| `wa4_print_console` | Estado do console de impressão WA4 |
| `wa4_training_since_v1` | Marco de treinamento/testes WA4 |
| `wa4_windows_collectors_v1` | Inventário de PCs coletores Windows por estação |
| `wa4_windows_inventory_v1` | Inventário legado de impressoras do coletor |
| `wa4_windows_selection_v1` | Seleção ativa (estação/impressora/modo/largura/revisão) |
| `wa4_windows_manual_network_printers_v1` | Impressoras de rede cadastradas manualmente (IP/porta) |
| `wa4_windows_scan_request_v1` | Solicitação de varredura de rede pelo agente |
| `wa4_windows_test_print_v1` | Último teste de impressão solicitado/resultado |

Outras configurações ficam em tabelas dedicadas: `panel_return_settings` (`refund_requires_manager_approval`, `screen_film_charge_default`), `order_reservation_settings`, `panel_auto_refresh_settings`, `panel_catalog_source_settings`, `order_catalog_category_visibility_overrides`, `minimum_stock_rules`, etc.

---

## 6. Endpoints

- **Painel completo:** `reconstrucao/20270102/endpoints_painel.tsv` — 303 rotas; grupos:

| Prefixo/grupo | Rotas |
|---|---:|
| print-agent | 43 |
| admin | 42 |
| bot | 38 |
| inventory | 30 |
| orders | 15 |
| returns | 13 |
| products | 13 |
| stock-replenishment | 11 |
| shopping-list | 11 |
| promotional-programs | 9 |
| customers | 9 |
| whatsapp-canais | 6 |
| catalog | 6 |
| auth | 6 |
| atributos | 6 |
| warranties | 4 |
| suppliers | 4 |
| sync | 3 |
| supplier-exchange-queue | 3 |
| quality-suppliers | 3 |
| warranty-claims / settings / sales-staff / requirements / qualities / interactions / docs | 2 cada |
| sales-quotes / runtime / SPA catch-all | 1 cada |

- **Portal administrativo:** `reconstrucao/20270102/endpoints_admin.tsv` (rotas extraídas do `app.py`; há rotas adicionais em módulos `phase*`, `users_module.py`, `pair3.py`).
- **Bot-api:** `GET /`, `GET /health`, `POST /atender`, `POST /webhooks/waha`, `POST /internal/bot-console/preview`, `GET /readyz`, `/api/notificacoes` (GET/PUT), `micro_auth` (`/health`, `/login`, `/session`, `/logout` quando habilitado).
- **WAHA:** API padrão (`/api/sessions`, `/api/sessions/{name}`, `/api/sendText`, `/api/sendList`, `/api/{session}/chats/.../messages`, webhooks).

---

## 7. Inventário do banco

Arquivos de referência:
- `reconstrucao/20270102/schema_atual_pecas_bd.sql` — definição completa (14.350 linhas, ~442 KB, sem dados).
- `reconstrucao/20270102/inventario_tabelas_banco.tsv` — 261 relações com schema, tipo, nome, colunas, estimativa de linhas e tamanho.

### 7.1 Resumo por schema

| Schema | Tabelas | Views | Observação |
|---|---:|---:|---|
| `public` | 136 | 0 | Núcleo do painel/comercial + tabelas de backup/legado `bak_*`, `*_before_*`, `catalogo_sync_auditoria_*` |
| `ops` | 51 | 3 | Clientes/atendimentos/identidades WAHA, permissões, aprendizado do bot, help, grupos, presença, etc.; `schema_version` em `12.4.0` (histórico até id 18) |
| `catalog` | 38 | 6 | Catálogo operacional espelhado/Sheets (legado/transição); `products`, `categories`, `device_models`, `inventory_*`, `sync_*`, `product_sources` |
| `device_registry` | 5 | 0 | `brands`, `models`, `technical_codes`, `legacy_map`, `import_batches` |
| `purchasing` | 5 | 0 | Compras/fornecedores legados |
| `sales` | 16 | 0 | Vendas/PDV legado (`orders`, `payments`, `cash_sessions`, `returns`, etc.) |
| `staging` | 1 | 0 | `telas_google` |

### 7.2 Tabelas/objetos críticos

- **Usuários/sessões:** `panel_users`, `panel_sessions`, `panel_access_levels`, `panel_access_permissions`, `panel_user_permissions`, `panel_user_temporary_permissions`, `panel_owner_equivalences`, `panel_finance_users`, `panel_finance_attempts`, `panel_finance_unlocks`, `panel_finance_security`, `panel_statistics_*`, `panel_collaborator_profiles`.
- **Configurações:** `app_settings`, `panel_return_settings`, `order_reservation_settings`, `panel_auto_refresh_settings`, `panel_catalog_source_settings`, `panel_catalog_authority`, `panel_physical_inventory_settings`, `minimum_stock_rules`, `minimum_stock_rule_assignments`.
- **Catálogo:** `products`, `produtos`, `product_categories`, `product_category_links`, `brands`, `manufacturers`, `quality_levels`, `suppliers`, `product_suppliers`, `product_sources`, `product_identifiers`, `product_attributes`, `product_photos`, `product_relations`, `product_device_models`, `device_models`, `device_model_aliases`, `product_management_profiles`, `order_catalog_*`, `bot_*`.
- **Pedidos/estoque:** `customer_orders`, `customer_order_items`, `customer_order_checkouts`, `customer_order_events`, `customer_order_sellers`, `customer_order_stock_reservations`, `customer_order_number_ledger`, `customer_order_number_reservations`, `physical_inventory_sessions`, `physical_inventory_session_items`, `physical_inventory_scans`, `replenishment_documents/items/offsets/receipts`, `supplier_exchange_queue`.
- **Devoluções/garantias/financeiro:** `customer_returns`, `customer_return_events`, `customer_return_refund_vouchers`, `customer_return_sellers`, `customer_credit_entries`, `warranties`, `warranty_events`, `warranty_claims`, `warranty_claim_events`, `supplier_screen_refund_lists/items/payments`, `audit_events`.
- **WA4/impressão:** `print_agent_queue`, `print_agent_queue_events`, `print_agent_print_logs`, `print_agent_printer_lease`, `print_agent_storage_samples`, `print_agent_receiver_sync_state`, `print_agent_expired_keys`, `wa4_assistant_sessions`, `wa4_assistant_messages`, `wa4_assistant_outbox`, `wa4_intake_conversations`, `wa4_activation`, `wa4_sender_start`.
- **Legado/backup:** qualquer tabela com prefixo `bak_`, `*_before_*`, `*_bak_*`, `*_v\d+` ou `catalogo_sync_auditoria_*` **não é usada pelo fluxo atual**; preservada no schema/dump para auditoria/rollback. Não confundir com tabelas ativas de mesmo domínio.

### 7.3 Extensões, funções e triggers

- Extensões: `pgcrypto`, `pg_trgm`, `plpgsql`.
- Funções próprias: `next_customer_order_number_5digits`, `guard_product_barcode_collision`, `guard_product_identifier_collision`, `products_search_tags_auto`, `suppliers_sync_contato`, `atual_notify_catalog_changed`, `fn_bot_fallback_audit`, `wa4_capture`, `wa4_guard_payment`, `wa4_keep_key`, `bot_keyword_rules_touch`, `trg_refresh_*` (funções de trigger) e funções de extensão.
- Triggers: notificação de catálogo (`trg_notify_catalog_changed`), refresh de compatibilidade do bot, guarda de checkout WA4, captura/proteção de fila WA4, guarda de códigos de barras/identificadores, sincronização de fornecedor, legado `produtos` → `catalog` etc. O dump SQL contém todas as definições.

---

## 8. Estáticos do painel

- Snapshot: `panel-app.tar.gz` contém 131 arquivos em `/app/app/static` (fora `.bak/.pre-*`).
- `index.html` referencia 105 assets com `?rev=` (`static_files_painel.tsv` fornece caminho, rev, bytes e SHA-256); 26 arquivos auxiliares/legados não referenciados no HTML (ex.: `print-agent-windows.ps1`, logos extras, `panel-param-fix.js`, vários helpers JS/CSS).
- Principais arquivos/áreas:
  - `app.js`: shell SPA, `api()`, render de views, modais, helpers; `auth.js`: login/sessão; `access-admin.js`: configurações/admin/backup; `management-panel.js`, `store-panel.js`, `inventory-panel.js`, `mobile-stock.js`; `product-records.js`, `product-edit-layout.js`, `piece-classification.js`, `product-filter-ux.js`; `sales-workbench.js`: venda rápida/PDV/barra de pagamento/popup dinheiro; `orders-panel.js`: pedidos/checkout/entrega/garantias/impressão; `returns-panel.js`: devoluções/trocas/listas; `replenishment-panel.js`; `supplier-screen-refunds.js`; `customer-credits.js`; `customer-autocomplete.js`; `bot-panel.js`/`bot-console.js`; `whatsapp-customer-badge.js`; `print-agent.js`; `fiori-launchpad-automatico.css`; `styles.css`; `uniform-fields.css`; `fichario.css`; `return-*.css`; `orders-*.css`; `sales-*.css`; `settings-organize.css`; `palette-gradients-color.css`.
- `index.html` atual (02/01/2027) tem revs relevantes: `orders-panel.js?rev=20270102-entrega-balcao-sem-reimpressao`, `returns-panel.js?rev=20270102-pelicula-diferenca`, `access-admin.js?rev=20270102-pelicula-padrao`, `sales-workbench.js?rev=20270102-pagamento-dinheiro-popup-v1`, `uniform-fields.css?rev=20270102-popup-paleta-v2`, `fichario.css?rev=20261206-banco-creditos-amplo`, etc. A lista completa está no TSV e no `index.html` do snapshot.
- Cache: `index.html` é `no-store`; após alterar estáticos, atualizar `?rev=` em `static/index.html`.

---

## 9. WAHA/GOWS — detalhes atuais

- Sessões retornadas por `GET /api/sessions?all=true` em 02/01/2027:

| Sessão | Status | Conta/conexão | Config webhook |
|---|---|---|---|
| `atual` | WORKING | pushName `Atual Peças Yasmin👑💗` | `http://atual-basic-api:8000/webhooks/waha` (`message`) |
| `atual-02` | WORKING | pushName `Atual Peças Jessica ` | `http://atual-basic-api:8000/webhooks/waha` (`message`) |
| `atual-03` | WORKING | pushName `ATUAL PEÇAS EDUARDA👑💚 ` | `http://atual-filtro-eventos-03:8095/webhooks/waha` (`message`) |
| `atual-04` | WORKING | pushName `Atual Peças Isabela🩵` | nenhum (polling do painel/coletor WA4) |
| `session_01m8snzqkjf8mz6f3njxagfex` | STOPPED | — | resíduo |

- Para reconfigurar webhook via API WAHA (exemplo, usar a chave do ambiente):
  `PUT {WAHA_URL}/api/sessions/atual` com JSON `{"config":{"webhooks":[{"url":"http://atual-basic-api:8000/webhooks/waha","events":["message"]}]}}` (conferir também `atual-02`; `atual-03` aponta para o filtro; `atual-04` sem webhook).
- Sessões `atual`, `atual-02`, `atual-03` são de atendimento (bot); `atual-04` é “Agente de impressão”/coletor WA4.

---

## 10. Rotinas do host e arquivos de configuração

- Units/timers em `reconstrucao/20270102/config/systemd/`:
  - `atualpecas-cadastro-whatsapp.{service,timer}` — executa `python -m app.whatsapp_customer_sync` no painel a cada 5 min (sincroniza contatos do JSON privado para `contacts`).
  - `atualpecas-contatos.{service,timer}` — executa `export_whatsapp_directory.py` a cada 5 min (consulta `ops` no bot-api e grava JSON privado).
  - `atualpecas-contatos-backup.{service,timer}` — diário 02:00, `backup_whatsapp_database_v2.py` (atualmente falhando no host).
  - `atualpecas-storage-metrics.{service,timer}` — a cada 15 min, `collect_storage.py` (atualmente falhando; script legado espera containers/banco antigos).
- Cron `/etc/cron.d/atual-pecas-backup`: 03:37 diário `/srv/docker/clientes/atual-pecas/scripts/backup.sh` (atualmente falhando por containers `atual-postgres`/`atual-redis` inexistentes; copiado em `config/cron-atual-pecas-backup`).
- Crontab de `master`: exportação externa `export-stark-interviews.sh` e `sync-baterias-periodico.sh` legado (`atual-basic-sync`), fora do fluxo atual.
- Configs copiadas: `config/ingress-primary.conf`, `config/bot-router.final.cfg`, `config/export_logs.py`, `config/contact-collection/*.py`, `config/collect_storage.py`.

---

## 11. Backups e artefatos existentes em 02/01/2027

| Caminho | Conteúdo observado | Observação |
|---|---|---|
| `/home/backups/atualpecas/` (~1 GB) | backs por release/código (20261230–20270102), `stack-atual-pecas-20261230.tar.gz` (302 MB) | backup manual por alteração; não é snapshot diário do banco atual |
| `/home/master/recovery-atualpecas-20261105/backups/` (~4.5 GB) | `stack-atual-20261106...tar` (4.5 GB), dumps antigos, `whatsapp-contatos-20261107...dump` | histórico de novembro/2026 |
| `/home/master/recovery-atualpecas-20261105/contacts-collection/backups/` | dumps `whatsapp-contatos-*.dump` até 27/11/2026 | timer de backup diário está falhando em 02/01/2027 |
| `/srv/docker/backups/atual-pecas/` | destino do cron antigo | cron falha antes de gerar (containers antigos) |
| `/home/master/projetos/AtualPecas/stack/backups/` | backups/overlays antigos de deploys | não é backup de dados |
| `reconstrucao/20270102/` | snapshot de código/schema/configs criado nesta entrega | sem dados/segredos; versionado no Git |

**Ação:** executar `reconstrucao/20270102/scripts/backup_completo.sh` e armazenar em cópia externa cifrada; testar restauração. O backup completo inclui dump custom do banco atual, schema, volume WAHA, Redis, cards admin, segredos do host, imagens customizadas e configs.

---

## 12. Snapshot de reconstrução — inventário de arquivos

`reconstrucao/20270102/` contém:

- `schema_atual_pecas_bd.sql` (442 KB; 14.350 linhas)
- `panel-app.tar.gz` (~853 KB; 193 entradas, `/app/app` ativo sem caches/baks)
- `bot-api-app.tar.gz` (~280 KB; 98 entradas, `/app` efetivo sem `.atual_waha_api_key`/`.ops_identity_config.json`)
- `admin-app.tar.gz` (~2.2 MB; 153 entradas, `/app` do portal)
- `filtro-eventos-03-app.tar.gz` / `filtro-eventos-corte-app.tar.gz` (~189 KB cada)
- `container_inventory.json` (12 containers; sem valores de env)
- `endpoints_painel.tsv` (303 rotas), `endpoints_admin.tsv` (47 rotas), `inventario_tabelas_banco.tsv` (261 relações), `static_files_painel.tsv` (131 arquivos)
- `config/` (ingress, haproxy, exportação de logs, contatos, métricas, systemd, cron)
- `requirements/` (`panel.txt`, `bot-api.txt`, `admin.txt`, `filtro-eventos-03.txt`)
- `Dockerfile.*` (5 Dockerfiles)
- `env/*.env.example` (8 modelos)
- `docker-compose.reconstrucao.yml`
- `scripts/backup_completo.sh`, `scripts/verificar_saude_stack.sh`
- `MANIFEST_SHA256.txt` (checksums do bundle)

Hashe dos arquivos do bundle: ver `reconstrucao/20270102/MANIFEST_SHA256.txt`; checksums dos fontes versionados no repositório: `coletor-windows-20261231/MANIFEST_SHA256.txt`.
