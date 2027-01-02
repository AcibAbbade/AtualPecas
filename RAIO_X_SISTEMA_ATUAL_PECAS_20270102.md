# RAIO X DO SISTEMA — Atual Peças (`atual-pecas-basic`)

**Data do retrato:** 02/01/2027 (horário de Brasília)  
**Versão do repositório:** 1.5.5 (documentação gerada sobre a produção 1.5.1, com snapshot do painel atualizado pelas correções 1.5.1–1.5.3 e documentação funcional completa em `documentacao/`; ver `VERSION`)  
**Escopo:** stack de produção `atual-pecas-basic` no servidor `wyse1` (`192.168.0.152`), incluindo painel operacional, portal administrativo, ingress, banco, Redis, bot-api, WAHA/GOWS, filtros, coletor de impressão, rotinas do host e integrações.

> **Objetivo deste documento:** permitir entender o sistema ponta a ponta e reconstruí-lo em caso de perda total ou parcial (servidor, container, imagem, banco, WAHA, segredos ou coletor Windows).  
> **Complementos versionados:**
> - `RAIO_X_INVENTARIO_TECNICO_20270102.md` — inventário detalhado (containers, redes, mounts, variáveis, endpoints, tabelas, assets, timers).
> - `reconstrucao/20270102/` — snapshot de código/configuração, schema SQL, endpoints, Dockerfiles, compose blueprint e scripts de backup/verificação.
> - `documentacao/` — regras comerciais completas, comportamento do bot/WA4, construção do sistema, mini guia Git, roadmap e site map.
> - Documentos de release em `CHANGELOG.md` e `INDICE_DOCUMENTOS.md`.

---

## 1. Resumo executivo

O Atual Peças é um sistema de gestão para loja de peças de celular com:

1. **Painel operacional** (FastAPI + SPA estática) para catálogo, vendas de balcão, pedidos, estoque, contagem física, lista de compras, reposição, devoluções, trocas, créditos, garantias, financeiro, promoções, mensagens, Canais WhatsApp e console do bot.
2. **Portal administrativo** (FastAPI) que autentica o administrador e publica o painel em `/painel-operacional/` via proxy reverso assinado por HMAC, além de telas administrativas/legadas e cardápio de sessões WhatsApp.
3. **Bot-api** (FastAPI + módulos Python) que atende mensagens WhatsApp pelo WAHA/GOWS, consulta o catálogo comercial do banco do painel, registra pedidos recebidos de vendedoras, mantém o outbox do assistente WA4 e expõe readiness.
4. **WAHA/GOWS** (WhatsApp HTTP API) com 4 sessões ativas: `atual`, `atual-02`, `atual-03` (atendimento/bot) e `atual-04` (coletor/agente de impressão consultado pelo painel).
5. **Coletor de impressão Windows** e agente térmico 80 mm integrados ao painel (fila, leases, logs, impressoras USB/Serial/Rede, atualização automática).
6. **Infraestrutura Docker** com banco PostgreSQL 16.15, Redis 7.4.11, ingress Nginx, Cloudflare Tunnel (`atual.cloudhoster.app`), HAProxy para webhooks e exportador de logs.
7. **Rotinas do host** systemd/cron para contatos WhatsApp, backup de contatos e métricas de armazenamento (com falhas atuais documentadas na seção 12).

### 1.1 Fontes de verdade

| Assunto | Fonte de verdade |
|---|---|
| Código e documentação versionados | GitHub `git@github.com:AcibAbbade/AtualPecas.git` (branch `master`) |
| Código efetivamente em execução em 02/01/2027 | `reconstrucao/20270102/*.tar.gz` + `container_inventory.json` |
| Estrutura do banco | `reconstrucao/20270102/schema_atual_pecas_bd.sql` + banco `atual_pecas_bd` |
| Rotas do painel | `reconstrucao/20270102/endpoints_painel.tsv` (303 rotas) e `endpoints_admin.tsv` |
| Tabelas e tamanhos | `reconstrucao/20270102/inventario_tabelas_banco.tsv` (261 relações) |
| Configuração de infraestrutura | `reconstrucao/20270102/config/`, `docker-compose.reconstrucao.yml` e `env/*.example` |
| Dados operacionais, senhas e sessões WAHA | **Somente banco/volumes/backups criptografados off-site**, nunca no GitHub |

---

## 2. Arquitetura lógica e fluxo de requisições

```
Internet / operadores
        │  HTTPS https://atual.cloudhoster.app
        ▼
Cloudflare Tunnel (cloudflared, host network, token file)
        │
        ▼
atual-pecas-basic-ingress-primary-1  (Nginx 1.31.8, :8080 interno;
        │                            host 127.0.0.1:8089, 127.0.0.1:18089,
        │                            192.168.0.152:8089)
        ▼
atual-pecas-basic-admin-primary-1    (FastAPI, login/admin, health, cards,
        │                            proxy /painel-operacional/* com HMAC)
        ├── /, /login, /api/cards, /avancado, /admin-novo ... (portal admin)
        └── /painel-operacional/* ──► atual-pecas-basic-panel-primary-1 (FastAPI 8080)
                                         │
                                         ├── PostgreSQL 16.15 (atual_pecas_bd)
                                         ├── Redis 7.4.11
                                         ├── WAHA/GOWS (consulta/status/coleta WA4)
                                         ├── bot-api (preview de console, catálogo interno)
                                         └── arquivos estáticos (SPA)

WhatsApp ──WAHA/GOWS (sessões atual, atual-02, atual-03)──► webhooks
   ├── atual/atual-02 ──► http://atual-basic-api:8000/webhooks/waha
   │                        (alias Docker de bot-router → bot-api:8000)
   └── atual-03 ─────────► http://atual-filtro-eventos-03:8095/webhooks/waha
                            (filtro encaminha para bot-api:8000)
   └── atual-04 ─────────► sem webhook: painel (print_agent.py) consulta
                            WAHA periodicamente para o coletor WA4

Windows (loja) ──HTTPS──► /painel-operacional/api/print-agent/native/*
   (agente PowerShell, Bearer native token) ◄── fila print_agent_queue
```

### 2.1 Redes Docker

- `atual-pecas-basic_recovery` (subnet `172.18.0.0/16`): rede principal da stack; contém painel, banco, bot-api, admin, ingress, WAHA, Redis, bot-router, filtros, log-exporter.
- `atual-pecas-basic_default` (subnet `172.19.0.0/16`): usada por WAHA, ingress e bot-router para aliases compatíveis com WAHA (`waha-canais`, `waha-contingencia-03`, `atual-basic-api`).
- `cloudflared` roda em `network_mode: host` e usa o token em arquivo.

### 2.2 Portas e publicação

| Serviço | Porta | Exposição |
|---|---|---|
| `ingress-primary` | 8080/tcp | host `127.0.0.1:8089`, `127.0.0.1:18089`, `192.168.0.152:8089` |
| `admin-primary` | 8080/tcp | apenas rede Docker |
| `panel-primary` | 8080/tcp | apenas rede Docker |
| `bot-api` | 8000/tcp | apenas rede Docker |
| `bot-router` | 8000/tcp | host `127.0.0.1:8201` |
| `atual-filtro-eventos-03` | 8095/tcp | `8095` no host (publicação atual) |
| `bd` | 5432/tcp | apenas rede Docker |
| `redis` | 6379/tcp | apenas rede Docker |
| `waha-canais` | 3000/tcp | apenas rede Docker |
| `cloudflared` | métricas `127.0.0.1:20246` | host network |

---

## 3. Containers e imagens em produção

Inventário completo (comandos, mounts, aliases, env keys) em `reconstrucao/20270102/container_inventory.json`. Resumo:

| Container | Papel | Imagem | Persistência / montagens principais | Estado em 02/01/2027 |
|---|---|---|---|---|
| `atual-pecas-basic-panel-primary-1` | Painel operacional FastAPI/SPA | `atualpecas-painel:wa4-fila-2cae790` (local; digest `sha256:bcd49f98…`) | código em `/app/app`; bind de segredos; `/app/contact-collection` e `/app/system-storage` read-only | Up; sem healthcheck Docker próprio |
| `atual-pecas-basic-bd-1` | PostgreSQL 16.15 | `sha256:cf78e766…` | volume `atual-pecas-basic_bd_data` → `/var/lib/postgresql/data`; segredo `/run/secrets/bd_postgres_password` | Up healthy |
| `atual-pecas-basic-bot-api-1` | API do bot/WhatsApp | `atual-bot-api-simple-query-rollback:20261117` (local) | `/app` com módulos montados; volume `atual-pecas-basic_atual_basic_api` (`.ops_identity_config.json`, `.atual_waha_api_key`, `data`); segredos | Up healthy (`/readyz`) |
| `atual-pecas-basic-admin-primary-1` | Portal admin + proxy do painel | `atualpecas-admin:wa4-869d864-1612-p1` (local) | `/data` (cards); segredo HMAC e `admin.env` legado | Up healthy |
| `atual-pecas-basic-ingress-primary-1` | Nginx reverse proxy | `sha256:2db7d285…` (nginx/1.31.8) | `/etc/nginx/nginx.conf` bind de `ingress-primary.conf` | Up |
| `atual-waha-webjs-canais` | WAHA/GOWS (4 sessões) | `devlikeapro/waha@sha256:2fc1787d…` (tag `latest` local) | volume `atual-waha-webjs-canais-gows` → `/app/.sessions` | Up; 4 sessões `WORKING` + 1 `STOPPED` residual |
| `atual-pecas-basic-bot-router-1` | HAProxy webhooks/API | `sha256:58938405…` (HAProxy 3.2.26) | `bot-router.final.cfg`; networks default+recovery; alias `atual-basic-api` | Up |
| `atual-filtro-eventos-03` | Filtro de eventos linha 3 | `atual-linha3-filter:production` (local) | código próprio no container; sem mount | Up; porta 8095 publicada |
| `atual-pecas-basic-filtro-eventos-corte-1` | Filtro de corte de eventos antigos | `atualpecas/filtro-eventos:20261105` (local) | código no container | Up |
| `atual-pecas-basic-redis-1` | Cache/fila Redis 7.4.11 | `sha256:ff02b58f…` | volume `atual-pecas-basic_atual_basic_redis` | Up |
| `atual-pecas-basic-cloudflared-1` | Cloudflare Tunnel | `sha256:0aa26e28…` | `/etc/cloudflared` com `atual-cloudhoster.token` (secret) | Up |
| `atual-pecas-basic-log-exporter-1` | Exportador de logs operacionais | `atual-bot-api-simple-query-rollback:20261117` | `/export/export_logs.py` ro; `/logs` → `/home/master/projetos/AtualPecas/stack/logs-export` | Up |

> **Observação de fidelidade:** os containers `panel-primary` e `ingress-primary` não têm label de projeto Compose atual; o `admin-primary` foi criado por uma cadeia histórica de muitos arquivos Compose/overlays (ver `container_inventory.json`). Por isso o snapshot em `reconstrucao/20270102/` foi extraído dos containers em execução, e não apenas dos arquivos Compose antigos.

### 3.1 Imagens e builds

- Painel: Python 3.12.14; `requirements` congelado em `reconstrucao/20270102/requirements/panel.txt`; run como `1000:1000`; comando `python -m uvicorn app.main:app --host 0.0.0.0 --port 8080 --no-access-log`.
- Bot-api: Python 3.12.13; `requirements/bot-api.txt`; comando `python -m uvicorn main:app --host 0.0.0.0 --port 8000 --no-access-log`.
- Admin: Python 3.12.14; `requirements/admin.txt`; comando `python -m uvicorn app:app --host 0.0.0.0 --port 8080 --no-access-log`.
- Filtros: Python 3.12.13; `requirements/filtro-eventos-03.txt`; Uvicorn `filtrar_linha3:app` / `filtrar_eventos_antigos:app` na porta 8095.
- Dockerfiles de reconstrução em `reconstrucao/20270102/Dockerfile.*`.
- Imagens externas fixadas por versão/digest no documento e no compose blueprint; para reconstrução offline, manter também `docker save` das imagens customizadas (o script de backup faz isso).

---

## 4. Autenticação, sessões e segurança

### 4.1 Fluxo de login

1. O usuário acessa `https://atual.cloudhoster.app/` → Cloudflare → ingress → `admin-primary`.
2. O admin faz login no portal (`POST /login`, username/senha verificados contra `ADMIN_USERNAME`/`ADMIN_PASSWORD_HASH`; hash Argon2id via `argon2.PasswordHasher`, `SESSION_SECRET` assina o cookie de sessão `itsdangerous.SessionMiddleware`).
3. O portal expõe o link `/painel-operacional/`; para o usuário mestre autenticado, o proxy adiciona cabeçalhos HMAC (`x-atual-panel-proxy-ts`, `nonce`, `signature`) usando `/run/secrets/panel-proxy-hmac`; o painel valida a assinatura e cria/aceita a sessão de painel.
4. Vendedores e demais usuários entram pelo login próprio do painel (`/api/auth/login`), com sessão `atual_panel_session` (cookie HttpOnly, 12h), CSRF `atual_panel_csrf` e senhas PBKDF2-SHA256 (600.000 iterações). O painel não usa mais bootstrap público (`/api/auth/bootstrap` retorna 410); a conta mestre é a do portal administrativo.
5. Permissões são definidas por níveis (`panel_access_levels`, `panel_access_permissions`, `panel_user_permissions`, perfis etc.): `admin`, `delegated_admin`, `seller`, `mobile_stock`, `combined`; rotas são autorizadas em `panel_auth.py` (`route_policy`/`permissions_allow`).
6. Ações críticas usam senha do Financeiro (`panel_finance_users`, hash PBKDF2, bloqueio de 5 tentativas/15 min, auditoria `panel_finance_attempts`), inclusive cancelamento de pedidos e ajustes financeiros.

### 4.2 Segredos e tokens (sem valores neste documento)

| Nome/localização no host | Consumidor | Uso / observação |
|---|---|---|
| `/home/master/projetos/AtualPecas/stack/bd/secrets/postgres_password` | `bd`, `panel` | senha do usuário `painel` do PostgreSQL; montada em `/run/secrets/bd_postgres_password` (bd) e `/run/secrets/db-password` (panel) |
| `/home/master/recovery-atualpecas-20261105/private-release/bot-catalog-api-token` | painel, bot-api | token do contrato interno de catálogo do bot (`BOT_CATALOG_API_TOKEN_FILE`; bot monta como `/run/secrets/atual_catalog_token`) |
| `/home/master/projetos/AtualPecas/stack/secrets/bot-console-preview-token` (e `bot_console_preview_token`) | painel, bot-api | token do preview interno do console do bot |
| `/home/master/projetos/AtualPecas/stack/secrets/panel-proxy-hmac` | admin, painel | segredo HMAC ≥32 bytes que assina requisições do proxy `/painel-operacional/*`; **os dois lados precisam do mesmo valor** |
| `/run/secrets/native-printer-token` (cópia host `/home/master/projetos/AtualPecas/stack/secrets/native-printer-token`) | painel, coletor Windows | Bearer token dos endpoints `/api/print-agent/native/*`; também baixado/instalado no PC da loja |
| `/home/master/projetos/AtualPecas/stack/secrets/waha-photo-access.json` | painel | config de acesso à foto/status das sessões WAHA (`waha`/`gows_url`/chave) |
| `WAHA_API_KEY` (env do WAHA, bot-api, admin) | WAHA, bot, admin | chave `X-Api-Key` do WAHA; precisa ser idêntica nos três |
| `ATUAL_LINHA3_GOWS_KEY` (env bot-api/admin) | bot, admin | chave do gateway GOWS/linha 3 (se aplicável) |
| `/home/master/recovery-atualpecas-20261105/tunnel-runtime/atual-cloudhoster.token` | cloudflared | token do túnel Cloudflare `atual.cloudhoster.app` (montado em `/etc/cloudflared/...`) |
| `/home/master/recovery-atualpecas-20261105/lab-private/admin.env` | admin-primary | arquivo privado legado montado em `/run/secrets/atual-waha-lab.env` |
| `ADMIN_PASSWORD_HASH`, `SESSION_SECRET`, `PDV_INTERNAL_SECRET`, `OPS_DB_PASSWORD`, `WAHA_API_KEY` (env do admin) | admin | credenciais do portal; não ficam no Git |
| `/app/.atual_waha_api_key` (volume `atual_basic_api`) | bot-api | chave WAHA usada por rotinas fora de horário; mesmo valor do `WAHA_API_KEY` |
| `/app/.ops_identity_config.json` (volume `atual_basic_api`) | bot-api | JSON com chaves `db_host`, `db_port`, `db_name`, `db_user`, `db_password`, `waha_base_url`, `waha_api_key` |
| `DATABASE_URL` (env bot-api/admin/log-exporter) | bot/admin/log | DSN completo com senha do banco; gerar novamente no restore e **não logar** |
| `/home/master/projetos/AtualPecas/stack/admin-cards-data` | admin | dados do portal administrativo (`/data`), não secreto, mas persistente |
| Segredo do coletor Windows | PC da loja | token nativo e `config.json`/`station.txt` do agente; reinstalar pelo painel ou backup do PC |

> **Regra:** nunca copiar valores de segredos para issues, documentação, logs ou Git. O bundle `reconstrucao/20270102/` foi montado sem segredos (`env/*.example` e snapshots sem `.atual_waha_api_key`, `.ops_identity_config.json` ou tokens).

---

## 5. Banco de dados (`atual_pecas_bd`)

- **Engine:** PostgreSQL 16.15, banco `atual_pecas_bd`, usuário `painel`; volume `atual-pecas-basic_bd_data` (`/var/lib/postgresql/data/pgdata`). Tamanho observado: ~385 MB.
- **Extensões:** `pgcrypto 1.3`, `pg_trgm 1.6`, `plpgsql 1.0`.
- **Schemas:** `public`, `ops`, `catalog`, `device_registry`, `purchasing`, `sales`, `staging`.
- **Objetos:** 136 tabelas `public` (inclui tabelas de backup/legado `bak_*`, `*_before_*`, `catalogo_sync_auditoria_*`), 51 tabelas `ops` + 3 views, 38 tabelas `catalog` + 6 views, `device_registry` 5, `purchasing` 5, `sales` 16, `staging` 1.
- **Schema completo:** `reconstrucao/20270102/schema_atual_pecas_bd.sql` (14.350 linhas, gerado com `pg_dump --schema-only --no-owner --no-privileges --no-comments`; não contém dados).
- **Inventário de tamanho/linhas:** `reconstrucao/20270102/inventario_tabelas_banco.tsv`.
- **Migrations locais no container:** `/app/app/migrations/*.sql` (18 arquivos, incluindo `20261206_customer_credits.sql`, `20261215_wa4_orders.sql`, `20261216_wa4_confirmed.sql`, `20261216_wa4_start.sql`, `20270102_returns_film_default_payment.sql`); rollback em `/app/app/migrations/rollback/` (3 arquivos). O schema dump é a autoridade para o estado atual; migrations históricas são referência.

### 5.1 Domínios e tabelas centrais

| Domínio | Tabelas principais |
|---|---|
| Catálogo e comercial | `products`, `produtos` (legado/espelho), `product_categories`, `product_category_links`, `brands`, `manufacturers`, `quality_levels`, `product_suppliers`, `suppliers`, `product_sources`, `product_identifiers`, `product_attributes`, `product_device_models`, `device_models`, `device_model_aliases`, `product_management_profiles`, `product_photos`, `product_relations`, `order_catalog_category_visibility_overrides`, `order_catalog_category_brand_policies`, `order_catalog_category_brand_exclusions`, `panel_catalog_authority`, `panel_catalog_source_settings` |
| Clientes e créditos | `contacts`, `contact_aliases`, `customer_credit_entries`, `panel_collaborator_profiles`, `panel_users`, `panel_access_levels`, `panel_access_permissions`, `panel_user_permissions`, `panel_user_temporary_permissions`, `panel_owner_equivalences`, `panel_sessions` |
| Pedidos e vendas | `customer_orders`, `customer_order_items`, `customer_order_events`, `customer_order_checkouts`, `customer_order_stock_reservations`, `customer_order_sellers`, `customer_order_number_ledger`, `customer_order_number_reservations`, `sales_quotes`, `sales_staff`, `order_catalog_*` |
| Estoque e compras | `products.stock_quantity/stock_counted_at/minimum_stock`, `minimum_stock_rules`, `minimum_stock_rule_assignments`, `shopping_manual_items`, `shopping_quantity_overrides`, `physical_inventory_sessions`, `physical_inventory_session_items`, `physical_inventory_scans`, `replenishment_documents`, `replenishment_document_items`, `replenishment_purchase_offsets`, `replenishment_receipt_items`, `supplier_exchange_queue`, `supplier_screen_refund_lists/items/payments` |
| Devoluções, trocas e garantias | `customer_returns`, `customer_return_events`, `customer_return_refund_vouchers`, `customer_return_sellers`, `warranties`, `warranty_events`, `warranty_claims`, `warranty_claim_events` |
| Financeiro/auditoria | `audit_events`, `panel_finance_users`, `panel_finance_attempts`, `panel_finance_unlocks`, `panel_finance_security`, `panel_statistics_*`, `supplier_screen_refund_*` |
| Impressão e bot | `print_agent_queue`, `print_agent_queue_events`, `print_agent_print_logs`, `print_agent_printer_lease`, `print_agent_storage_samples`, `print_agent_receiver_sync_state`, `print_agent_expired_keys` |
| WA4, bot e WhatsApp | `wa4_assistant_sessions`, `wa4_assistant_messages`, `wa4_assistant_outbox`, `wa4_intake_conversations`, `wa4_activation`, `wa4_sender_start`, `bot_product_aliases`, `bot_keyword_rules`, `bot_fallback_audit`, `bot_order_message_events`, `bot_catalog_visibility_rules`, `bot_model_code_brands` |
| Ops/admin/bot | schema `ops` (atendimentos, clientes, identidades, mensagens, permissões, aprendizado do bot, filas, etc.) — 51 tabelas + 3 views |
| Legado/outros | schemas `catalog`, `device_registry`, `purchasing`, `sales`, `staging`; tabelas `bak_*`, `*_before_*`, `*_v*` de migrações históricas |

### 5.2 Funções e triggers relevantes

- Funções: `next_customer_order_number_5digits()` (numeração aleatória de pedidos), `guard_product_barcode_collision`, `guard_product_identifier_collision`, `products_search_tags_auto`, `suppliers_sync_contato`, `atual_notify_catalog_changed`, `fn_bot_fallback_audit`, `wa4_capture`, `wa4_guard_payment`, `wa4_keep_key`, `bot_keyword_rules_touch` + funções de extensões `pgcrypto`/`pg_trgm`.
- Triggers principais: `wa4_guard_payment` em `customer_order_checkouts` (imutabilidade de checkout WA4 com exceção estreita de pagamento respondido), `wa4_capture`/`wa4_keep_key` em `print_agent_queue`, `trg_notify_catalog_changed` em tabelas de catálogo, `trg_refresh_bot_compat_*`, guards de identificadores/barcodes, mirror `produtos`/`catalog` etc.
- O dump de schema inclui todas as definições e comentários; para restaurações usar o mesmo dump em vez de recriar SQL manualmente.

### 5.3 Acesso ao banco em produção

- `bd` usa `POSTGRES_USER=painel`, `POSTGRES_DB=painel_atual_pecas` na criação inicial do container, mas o banco realmente usado pela aplicação é **`atual_pecas_bd`** (criado/restaurado na instância). Em uma reconstrução, definir `POSTGRES_DB=atual_pecas_bd` (como no compose blueprint) ou criar/restaurar `atual_pecas_bd` explicitamente.
- A senha do banco fica em `/home/master/projetos/AtualPecas/stack/bd/secrets/postgres_password` (host) e em `/run/secrets/...` nos containers. Não usar valores de DSN em logs/documentos.

---

## 6. Painel operacional (`panel-primary`)

**Código:** `/app/app` (snapshot `reconstrucao/20270102/panel-app.tar.gz`).  
**Stack:** FastAPI 0.115.6, Uvicorn 0.34.0, Python 3.12.14, Psycopg 3.2.3, SPA HTML/JS/CSS sem build (arquivos estáticos versionados por query `?rev=`).

### 6.1 Módulos Python

| Arquivo | Responsabilidade |
|---|---|
| `main.py` | Núcleo da API: autenticação/sessão/CSRF, catálogo, produtos, pedidos, vendas de balcão, estoque, contagem física, compras, devoluções/trocas, garantias, financeiro, promoções, clientes, configurações, rotas estáticas e middlewares |
| `panel_auth.py` | Hashes PBKDF2, política de rotas/permissões, CSRF, verificação de assinatura do proxy HMAC |
| `panel_bot_catalog_api.py` | Projeção do catálogo do painel para o bot (`/api/bot/panel-catalog/*`, `alias-match`, identify-code, separação de pedidos) |
| `atual_catalogo_painel.py` / `atual_consulta_catalogo_final.py` | Índice/roteamento dinâmico de categorias, produtos, apelidos e normalização para o bot (no bot-api há cópias/módulos ativos) |
| `print_agent.py` | Fila/lease de impressão, coletor WA4 (polling WAHA `atual-04`), parser de pedidos, outbox/opções clicáveis, agente nativo, logs, impressoras Windows/rede, cupom 80 mm |
| `windows_collector.py` | Inventário e seleção de computadores/impressoras Windows, heartbeat e validação de impressoras físicas |
| `whatsapp_canais_ui.py` | Tela/iframe Canais WhatsApp, métricas por sessão, custos API Oficial, fallbacks, foto/perfil |
| `replenishment_api.py`, `replenishment_store.py`, `replenishment_rules.py` | Documentos persistentes de lista de compras e trocas, abatimentos/recebimentos transacionais |
| `shopping_list.py` | Cálculo da lista de compras (mínimos, reservas, saldo sinalizado, sugestão de compra) |
| `supplier_screen_refund_api.py`, `supplier_screen_refund_store.py`, `supplier_screen_refund_rules.py` | Lista de ressarcimento de telas defeituosas: inspeção, custo, pagamentos, encerramento |
| `customer_credits.py` | Lançamentos de crédito/compra/retirada e saldo do cliente |
| `customer_directory.py`, `customer_directory_api.py`, `customer_full_backup.py`, `whatsapp_customer_sync.py` | Diretório de clientes, sincronização de contatos WhatsApp, backup comercial completo/atividade |
| `commercial_backup.py` | Geração de backup lógico recuperável do banco comercial |
| `orders_lifecycle.py` | Condições de ciclo de vida dos pedidos |
| `catalog_settings_atomic.py`, `operational_catalog.py`, `catalog_service_auth.py`, `catalog_global_sql.py` | Configuração atômica de catálogo, catálogo operacional legado/Sheets, autenticação do contrato interno |
| `product_codes.py`, `product_dimensions.py`, `product_merge_rules.py` | Código de produto por categoria/fabricante, dimensões/frame/tipo, regras de mesclagem de duplicados |
| `bot_console_api.py`, `bot_console_preview.py` (bot) | Proxy/preview do console do bot |
| `atributos_api.py`, `bot_order_intake.py`, `cost_guard.py`, `error_audit.py`, `about_storage.py` | Atributos de produto, entrada de pedidos do bot, ocultação/auditoria de custo, registro de erros, armazenamento |
| `whatsapp_customer_sync.py` | Sincronização host → painel do arquivo `whatsapp-directory.json` (contatos coletados) |

### 6.2 Principais grupos de rotas (303 rotas; lista completa em `endpoints_painel.tsv`)

- `print-agent` (43), `admin` (42), `bot` (38), `inventory` (30), `orders` (15), `returns` (13), `products` (13), `stock-replenishment` (11), `shopping-list` (11), `promotional-programs` (9), `customers` (9), `whatsapp-canais` (6), `catalog` (6), `auth` (6), `atributos` (6), `warranties` (4), `suppliers` (4), `sync` (3), `supplier-exchange-queue` (3), `quality-suppliers` (3), `warranty-claims` (2), `settings` (2), `sales-staff` (2), `requirements` (2), `qualities` (2), `interactions` (2), `docs` (2), `sales-quotes` (1), `runtime` (1), `{path:path}` (SPA).
- Rotas de saúde: `GET /health`, `GET /healthz`, `GET /api/runtime`, `GET /api/auth/status`, `GET /api/auth/session`, `GET /api/whatsapp-canais/metrics`.
- Rotas de catálogo/bot: `/api/bot/catalog-source`, `/api/bot/panel-catalog/{categories,alias-match,products,identify-code}`, `/api/bot/orders/separate`, `/api/bot/categories`, `/api/bot/catalog`, `/api/bot/console/chat`.
- Rotas de atendimento/negócio: `/api/orders*`, `/api/orders/counter-sale`, `/api/orders/{id}/{payment-voucher,checkout,dispatch}`, `/api/returns*`, `/api/shopping-list*`, `/api/stock-replenishment*`, `/api/supplier-exchange-queue*`, `/api/supplier-screen-refunds*` (via router `/api/stock-replenishment/supplier-screen-refunds`), `/api/inventory*`, `/api/warranties*`, `/api/sales-quotes`.

### 6.3 Funcionalidades de negócio (mapa funcional)

- **Venda rápida / balcão:** rascunho com cliente, busca por categoria/produto, venda negativa aprovada para produto contado/Disponível com saldo 0, barra “Pagamento do balcão” (Vendedor/Pagamento/Crédito/Crédito usado/Cancelar/Salvar/Finalizar e imprimir), popup “Digite o Valor recebido” para dinheiro, **venda direta** (`/api/orders/counter-sale`) quando coletor térmico está online (cria pedido, pagamento, baixa de estoque, entrega e enfileira cupom) e fluxo normal com comprovante para pagamento quando offline. Pedido de balcão já impresso: botão **Entregar Pedido** registra pagamento+saída, movimenta estoque, **não reimprime** e não abre comprovante final; produto de balcão sem contagem prévia inicia contagem no saldo (ex.: 0 → -1).
- **Pedidos:** criação, numeração 5 dígitos aleatória, reservas, comprovante para pagamento, checkout/caixa, expedição/entrega, cancelamento com senha do Financeiro, pedidos WA4 em conferência, itens, garantias, histórico/eventos.
- **Estoque e contagem física:** contagem por sessão, itens/scaneamento, aprovação/rejeição, ajuste de saldo auditado, movimentos, mínimos individuais/categoria/lote, lista de compras por categoria/fornecedor, sugestão de compra com reservas e saldo negativo, lista de compras persistida/recebida, trocas com fornecedor e ressarcimento de telas.
- **Devoluções e trocas:** devolução simples com reembolso via cupom de saída de caixa (validade diária, autorização gerencial opcional, pagamento único no balcão), troca pela mesma peça, troca por outra peça com crédito ou cupom de diferença, modelo mais caro com pagamento da diferença (Pix/Dinheiro/Cartão), fila de trocas do fornecedor, **regras de película**: pergunta se devolveu, valor obrigatório quando não devolvida, valor padrão salvo em `panel_return_settings.screen_film_charge_default`, abatimento do reembolso/crédito e cobrança da película em troca.
- **Financeiro:** custos de produto (ocultos por permissão), relatórios de vendas/lucro por período, créditos de clientes/extratos/retiradas com recibo, senha do Financeiro, bloqueios e auditoria.
- **Catálogo e bot:** categorias/árvore, produtos/atributos/fotos/fornecedores, modelos de aparelho e apelidos, `normalization_tags`, `bot_product_aliases`, visibilidade de categorias/marcas em Pedidos, fonte do catálogo (banco comercial como autoridade), projeção segura para o bot sem listas paralelas fixas.
- **Clientes/WhatsApp:** cadastro/edição, duplicidades/mesclagem com rollback, ficha do cliente a partir do pedido, histórico, atividade, sincronização de contatos coletados (`whatsapp-directory.json`), créditos, etiqueta/badge WhatsApp, modo somente impressão/atendimento bot.
- **Canais WhatsApp:** tela iPhone com iframe transparente dos 4 canais, status real das sessões WAHA, métricas/custos API Oficial (tarifa de serviço R$ 0,035, 1.000 grátis/mês por número), resumo, fallbacks, foto do perfil.
- **Comunicação/promoções:** programas promocionais com imagem, envio, histórico/log (`promotional_sent_log`), mensagens programadas, rodapé permanente das respostas (`app_settings.mensagem_promocional`), fechamentos programados, requisitos do sistema.
- **Impressão:** agente nativo Windows, fila, lease, reimpressão, logs, teste de impressão, impressoras USB/Serial/Rede IP, opções de layout/cupom 80 mm em 2 vias com CP860.

### 6.4 Estáticos e cache-busting

- `index.html` carrega 105 assets versionados (`?rev=...`) entre CSS/JS; `static_files_painel.tsv` lista os 131 arquivos do snapshot (105 referenciados + 26 auxiliares/legados, incluindo `print-agent-windows.ps1`, logos, `panel-param-fix.js`, etc.).
- `index.html` é servido com `Cache-Control: no-store`; estáticos são versionados por query string. Após qualquer alteração de JS/CSS, atualizar a revisão em `static/index.html`.
- SPA usa `api()` com cookie de sessão e CSRF; o proxy do admin reescreve `/api/` e `/static/` para `/painel-operacional/api/` e `/painel-operacional/static/` no HTML/CSS/JS retornado.

---

## 7. Portal administrativo (`admin-primary`)

- **Código:** `/app` (snapshot `reconstrucao/20270102/admin-app.tar.gz`); entrypoint `app:app`; Python 3.12.14.
- **Função:** login do administrador (Argon2id), dashboard/cards, menus administrativos (`/avancado`, `/dashboard-3`, `/admin-novo`, `/admin/fontes-dados`, `/admin/apis`), proxy assinado do painel, rotas de pareamento/QR de canais (`pair3.py`, `/api/session/...`), integração com `ops` e dashboard de aprendizado do bot.
- **Rotas principais:** `GET /health` (valida WAHA e retorna `status/sessions`), `/login`, `/logout`, `/api/cards`, `/api/message-counts`, `/health/advanced`, `/api/advanced/*`, `/api/session/{session}/{alias,test,action,qr,profile-picture}`, `/painel-operacional/*` (proxy), além de legado (`phase11a`, `phase12_4`, `phase_bot_learning`). Lista em `endpoints_admin.tsv`.
- **Snapshot contém** todos os módulos Python/HTML/CSS/JS do container, inclusive `requirements.txt` original e `tests/`; não contém segredos (passados por env).
- **Dependências de ambiente:** `ATUAL_OPERATIONAL_PANEL_UPSTREAM=http://panel-primary:8080`, `PANEL_PROXY_HMAC_FILE`, `WAHA_BASE_URL`, `WAHA_API_KEY`, `OPS_DB_*` (banco `atual_pecas_bd`), `ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH`, `SESSION_SECRET`, `WHATSAPP_SLOTS/LABELS`, `COOKIE_SECURE`, `ATUAL_PUBLIC_URL`, `ATUAL_LINHA*_GOWS_*`.
- **Pareamento/QR:** rotas em `pair3.py` usam WAHA (`/api/sessions`, QR, ações da sessão); o portal também exibe cartões de sessões.

---

## 8. Bot-api e automação WhatsApp

- **Container:** `atual-pecas-basic-bot-api-1`; imagem `atual-bot-api-simple-query-rollback:20261117`; Python 3.12.13; Uvicorn `main:app` porta 8000; `GET /health` → `{"status":"healthy"}`, `GET /readyz` verifica Postgres e Redis (timeouts curtos, resposta sanitizada).
- **Rotas:** `GET /`, `POST /atender`, `POST /webhooks/waha`, `POST /internal/bot-console/preview`, `/api/notificacoes` (GET/PUT), `/readyz` (readiness router), `/health` e `/login`/`/session`/`/logout` do `micro_auth` se habilitado.
- **Dependências:** PostgreSQL (`DATABASE_URL`, banco `atual_pecas_bd`), Redis (`REDIS_HOST=redis`), WAHA (`WAHA_URL=http://waha-contingencia-03:3000`), painel (`ATUAL_PANEL_DATABASE_API_URL=http://panel-primary:8080` para catálogo/preview), tokens de catálogo/preview.
- **Módulos principais (todos no snapshot `bot-api-app.tar.gz`):**
  - `main.py`: FastAPI + `/atender` + política fora de horário (horário comercial seg–sex 08:00–18:30, sáb 08:30–15:00, dom fechado; allowlist de números; bloqueio de horário atualmente desativado no código; avisos e cache de deduplicação).
  - `modules/chatbot/runtime.py` + `transport.py`: atendimento comercial, webhook WAHA.
  - `modules/atual_consulta_catalogo_final.py`, `modules/atual_catalogo_painel.py`, `modules/panel_db_catalog.py`, `modules/atual_*`: consulta/resposta de catálogo, famílias/modelos, normalização, fallback, pistas, alias/apelidos do painel, compatibilidade e variantes de aparelho.
  - `modules/ops_identity.py`, `ops_attendance.py`, `ops_groups.py`, `ops_human_bridge.py`, `pending_human_runtime.py`, `continuidade.py`, `waha.py`: identidade de clientes/ops (LID ≠ telefone), atendimentos, pausa humana, continuidade, integração WAHA, linhas 1/2/3.
  - `modules/atual_resiliencia.py`, `runtime_guard.py`, `fallback_sjc.py`, `saudacao_p0.py`, `atual_saudacoes.py`, `atual_saudacao_guard.py`: fallback, resiliência, saudações e avisos de fechamento.
  - `modules/bot_console_preview.py`, `bot_console_preview_context.py`: preview do console.
  - `modules/notificacoes_api.py`, `micro_auth.py`, `readiness.py`: notificações, autenticação interna e readiness.
- **Montagens vs. snapshot:** em produção muitos arquivos de `/app/modules` e `/app/core_bot` são bind mounts de releases históricas no host (lista completa em `container_inventory.json`). O `bot-api-app.tar.gz` já contém o conteúdo efetivo de `/app` no momento do snapshot, então a reconstrução não depende desses caminhos históricos.
- **Arquivos privados do bot:** `/app/.atual_waha_api_key` e `/app/.ops_identity_config.json` **não** estão no tar; devem vir do backup seguro ou ser recriados com `WAHA_API_KEY`, `WAHA_URL` e credenciais do banco.

### 8.1 Sessões WAHA e webhooks atuais

| Sessão | Status em 02/01/2027 | Uso | Webhook configurado |
|---|---|---|---|
| `atual` | WORKING | Atendimento/bot (WhatsApp 1) | `http://atual-basic-api:8000/webhooks/waha` (evento `message`) |
| `atual-02` | WORKING | Atendimento/bot (WhatsApp 2) | `http://atual-basic-api:8000/webhooks/waha` |
| `atual-03` | WORKING | Atendimento/bot (WhatsApp 3) | `http://atual-filtro-eventos-03:8095/webhooks/waha` |
| `atual-04` | WORKING | Coletor/Agente de impressão (WhatsApp 4) | sem webhook; painel consulta periodicamente via `print_agent.py` |
| `session_01m8snzqkjf8mz6f3njxagfex` | STOPPED | resíduo de sessão antiga | — |

- WAHA roda `devlikeapro/waha` com `WHATSAPP_DEFAULT_ENGINE=GOWS`, volume de sessões `atual-waha-webjs-canais-gows`; API key via `WAHA_API_KEY`; dashboard desabilitado; `WHATSAPP_HOOK_EVENTS=message`; sem download de mídia.
- `atual-basic-api` é um **alias Docker** do container `atual-pecas-basic-bot-router-1` (HAProxy) nas redes default/recovery; o HAProxy encaminha para `atual-pecas-basic-bot-api-1:8000`.
- `atual-filtro-eventos-03` recebe webhooks da linha 3 e encaminha para `UPSTREAM` (em produção fixado em `http://172.18.0.3:8000`; no compose de reconstrução usar `http://bot-api:8000`).
- Ao reconstruir sem backup do volume WAHA, é necessário reemparelhar as 4 sessões via QR no portal/painel e reconfigurar os webhooks (`PUT /api/sessions/{name}` com `config.webhooks`). A sessão `atual-04` não precisa de webhook; precisa estar `WORKING` para o coletor WA4 e o assistente de coleta.

---

## 9. Coletor de impressão e agente Windows

- **No painel:** `print_agent.py` (router `/api/print-agent/*`), tabelas `print_agent_queue`, `print_agent_queue_events`, `print_agent_print_logs`, `print_agent_printer_lease`, `print_agent_storage_samples`, `print_agent_expired_keys`, `print_agent_receiver_sync_state`.
- **Configurações em `app_settings`:** `print_agent_settings` (cópias, remetentes, retenção, impressão direta, impressora/rede), `native_printer_heartbeat`, `print_agent_receiver`, `wa4_windows_collectors_v1`, `wa4_windows_inventory_v1`, `wa4_windows_selection_v1`, `wa4_windows_manual_network_printers_v1`, `wa4_windows_scan_request_v1`, `wa4_windows_test_print_v1`, `print_agent_print_log_settings`, `wa4_print_console`, `wa4_training_since_v1`, `wa4_future_starts`/`WA4_FUTURE_STARTS` (env), etc.
- **Agente Windows:** `static/print-agent-windows.ps1` (versão embutida `AGENT_VERSION` em `print_agent.py`), instalador ZIP baixado pelo painel via `/api/print-agent/native/agent-installer` (ou cópia no repo). O agente roda em PowerShell 5.1/Windows, usa token Bearer nativo, envia inventário/heartbeat a `/api/print-agent/native/windows` a cada ciclo, retira jobs em `/native/next` e confirma em `/native/result`; imprime em COM serial, fila do Windows ou TCP 9100 (rede), com fallback e diagnóstico. Em produção a estação ativa e a impressora são gravadas no banco (`app_settings`), e o PC da loja tem o token em `config.json`/`station.txt`.
- **Token nativo:** `/run/secrets/native-printer-token` no painel (precisa ser copiado/recriado se o container for recriado sem volume; cópia host em `stack/secrets/native-printer-token`). O proxy do admin só encaminha `Authorization: Bearer` para os 3 endpoints POST nativos.
- **Fluxos:** pedidos WA4 (impressão automática na recepção), venda direta de balcão (`/api/orders/counter-sale` enfileira 1 cupom após baixar estoque e entregar), reimpressão/teste, logs completos exportáveis CSV/TXT/JSON, limpeza manual/automática; cupom 80 mm em 2 vias com CP860/ESC-POS (detalhes em `DOCUMENTACAO_IMPRESSAO_COMPLETA.md` e `PADRAO_CUPOM_OFICIAL.md`).
- **Sem impressão automática:** o painel também gera cupons/comprovantes via navegador (iframe/80 mm) para comprovantes de pagamento, cupons de devolução, troca e orçamento.

---

## 10. Exportador de logs e rotinas do host

### 10.1 Exportador de logs (`log-exporter`)
- Container `atual-pecas-basic-log-exporter-1`, roda `python3 /export/export_logs.py` com `LOG_EXPORT_DIR=/logs` (bind host `/home/master/projetos/AtualPecas/stack/logs-export`), intervalo `LOG_EXPORT_INTERVAL=300`; consulta `public.bot_fallback_audit`, `public.bot_order_message_events`, `public.customer_orders` e `ops.attendance_messages`; gera CSV/JSON organizados por dia, com proteção de telefone/e-mail em CSV.
- Script versionado em `reconstrucao/20270102/config/export_logs.py`.

### 10.2 Systemd (host `wyse1`)

| Unit | Agenda | Comando | Estado observado em 02/01/2027 |
|---|---|---|---|
| `atualpecas-cadastro-whatsapp.timer/.service` | a cada 5 min | `docker exec atual-pecas-basic-panel-primary-1 python -m app.whatsapp_customer_sync` | ativo (sync de `whatsapp-directory.json` para `contacts`) |
| `atualpecas-contatos.timer/.service` | a cada 5 min | `/home/master/recovery-atualpecas-20261105/contacts-collection/export_whatsapp_directory.py` | ativo (exporta contatos via bot-api para JSON privado) |
| `atualpecas-contatos-backup.timer/.service` | diário 02:00 | `backup_whatsapp_database_v2.py` | **falhando** (erro ao gerar backup; investigar permissões/ambiente/DB) |
| `atualpecas-storage-metrics.timer/.service` | cada 15 min | `collect_storage.py` | **falhando** (script legado consulta banco `painel_atual_pecas`/container `bd`; ajustar para `atual_pecas_bd`/container atual) |

### 10.3 Cron
- `/etc/cron.d/atual-pecas-backup` executa às 03:37 `/srv/docker/clientes/atual-pecas/scripts/backup.sh`.
- **Alerta crítico:** o script aponta para containers antigos (`atual-postgres`, `atual-redis`) inexistentes e registra erro em `/var/log/atual-pecas-backup.log`; portanto **não há backup diário automático válido do banco atual**. O script de backup recomendado está em `reconstrucao/20270102/scripts/backup_completo.sh`; deve ser revisado, agendado e testado com restauração.
- Crontabs de `master` incluem `sync-baterias-periodico.sh` legado (`atual-basic-sync`) e exportação externa de entrevistas; não fazem parte do fluxo principal atual e podem falhar se containers antigos não existirem.

### 10.4 Diretórios relevantes no host
- `/home/master/projetos/AtualPecas/stack/`: segredos, `bd/secrets`, `logs-export`, `admin-cards-data`, `releases`, `operations`, backups históricos.
- `/home/master/recovery-atualpecas-20261105/`: `contacts-collection`, `sobre-metrics`, `tunnel-runtime`, `private-release`, `lab-private`, `release-simple-query-500-20261117` (imagem/compose do bot), backups antigos.
- `/home/master/Documentos/Projeto Padrão/`: repositório Git/docs/patchs, incluindo `reconstrucao/20270102/`.
- `/home/backups/atualpecas/`: backups de releases/código/DB manuais (~1 GB em 02/01/2027; contém `stack-atual-pecas-20261230.tar.gz` de 30/12/2026 e backups por release).
- `/home/master/Documentos/Projeto Padrão/coletor-windows-20261231/`: fontes/patches/documentação versionados do coletor/painel.

---

## 11. Fluxos críticos passo a passo

### 11.1 Venda de balcão (rápida) e impressão
1. Operador seleciona cliente/produtos; se produto sem contagem, o modal oferece ajustar/continuar; se contado com estoque 0, permite confirmar estoque negativo (grava aprovação no metadata do pedido).
2. Com coletor térmico online (`GET /api/orders/direct-print-status` → `ready=true`), botão **Finalizar e imprimir** chama `POST /api/orders/counter-sale`: cria pedido (`source=balcao`, `sale_origin=presencial`), emite comprovante interno, registra checkout, chama `/dispatch` (baixa estoque/entrega; produto de balcão sem contagem inicia contagem) e enfileira 1 cupom (`print_agent_queue`).
3. Sem coletor online, **Finalizar** cria pedido, emite comprovante de pagamento e abre o comprovante 80 mm no navegador; o operador imprime. Ao abrir o pedido e clicar **Entregar Pedido**, o sistema registra checkout + dispatch, movimenta estoque e encerra sem nova impressão.
4. Se o pedido fica em `Pedidos` aguardando pagamento, o vendedor também pode usar “Outra retirada” (sem prévia/impressão para balcão) e confirmar a entrega; qualquer reimpressão é opcional via “2ª via do cupom”.

### 11.2 Devolução/troca de tela
1. Vendedor busca cliente/pedido entregue em Devoluções → escolhe item → Devolver ou Trocar.
2. Para tela, responde se devolveu a película; se não, informa valor (ou busca película do catálogo). O valor fica padrão em `panel_return_settings.screen_film_charge_default`.
3. Devolução: calcula diferença com valor pago histórico − película; se sobra valor, emite cupom de saída de caixa (dia), autorização opcional via `panel_return_settings.refund_requires_manager_approval`, pagamento validado uma vez.
4. Troca: mesmo produto, outra peça crédito/diferença ou modelo mais caro com pagamento da diferença; estoque/substituição e fila de fornecedor (`supplier_exchange_queue`) são aplicados na mesma transação; tela defeituosa segue para lista de ressarcimento de fornecedor (`/api/stock-replenishment/supplier-screen-refunds`).

### 11.3 Pedido recebido no WhatsApp 4 (coletor)
1. Painel consulta a sessão `atual-04` no WAHA, recebe mensagens de remetentes autorizados (`print_agent_settings.senders` / regex), interpreta itens, quantidades, preços, pagamento (`pix`/`din`/`dinheiro`/`nao_informado`), vínculo de cliente e outbox do assistente (`wa4_assistant_*`).
2. Pedido pago confirmado é criado/associado, estoque é baixado via estágio WA4 (trigger/guardas), cupom entra na fila do agente Windows; perguntas clicáveis (Retirada/Uber e Pix/Dinheiro) são enviadas via `/api/sendList` com fallback de texto.
3. Operador acompanha em Pedidos/Fila WhatsApp 4 e pode corrigir vínculo/cliente/cancelar teste admin com estorno; logs/áudios ficam em `print_agent_queue_events`/`audit_events`.

### 11.4 Atendimento automático do bot (sessões atual/atual-02/atual-03)
1. WAHA recebe mensagem e envia webhook; sessões linha 1/2 vão ao bot-router→bot-api `/webhooks/waha`; linha 3 passa pelo filtro `atual-filtro-eventos-03` (descarta eventos antigos antes de encaminhar).
2. `bot-api` carrega catálogo autorizado no banco do painel (ou fallback configurado), verifica horário/allowlist, identidade do contato/WAHA, regras de intenção, consulta produtos/modelos/apelidos e responde via WAHA; registra eventos em `ops.*`/`bot_*`; fallback e avisos são configuráveis no painel.
3. O painel fornece o console/preview do bot via proxy interno (`/api/bot/console/chat`, token) e a tela Canais WhatsApp lê status/métricas/custos das sessões.

---

## 12. Diagnóstico e pendências operacionais (02/01/2027)

### 12.1 Saúde observada
- Painel: `GET /health` → `{"status":"ok","service":"Atual Peças · Painel Operacional"}`; `GET /painel-operacional/health` via ingress/admin OK.
- Bot-api: container healthy (`/readyz` OK); `/health` → `{"status":"healthy"}`.
- Admin: container healthy; `/health` OK; WAHA com 4 sessões `WORKING`.
- Banco: healthy, `atual_pecas_bd` ~385 MB; painel e bot conectados.

### 12.2 Lacunas e riscos encontrados (documentados, não alterados nesta entrega)
1. **Backup automático do banco atual não funciona:** cron `/etc/cron.d/atual-pecas-backup` usa containers antigos (`atual-postgres`/`atual-redis`). O único backup recente amplo é `/home/backups/atualpecas/stack-atual-pecas-20261230.tar.gz` (30/12/2026) e snapshots manuais por release; não há garantia diária off-site. **Ação recomendada:** rodar/agendar `reconstrucao/20270102/scripts/backup_completo.sh`, copiar para armazenamento externo cifrado e testar restauração.
2. **`atualpecas-contatos-backup.service` falhando** (02:00): investigar `journalctl -u atualpecas-contatos-backup` e espaço/permissões; o backup da base WhatsApp não está sendo gerado.
3. **`atualpecas-storage-metrics.service` falhando:** script legado (`collect_storage.py`) consulta banco/containers antigos (`painel_atual_pecas`, `bd`); ajustar `DATABASES`/container ou substituir por métrica do banco atual.
4. **Sessões WAHA não têm backup automático:** o volume `atual-waha-webjs-canais-gows` precisa ser copiado (ou reemparelhar as 4 sessões por QR) em recuperação; o script de backup recomendado inclui `docker cp` do volume.
5. **Túnel Cloudflare é remoto:** o token em `tunnel-runtime/atual-cloudhoster.token` é necessário; sem ele será preciso criar/rodar novo túnel e apontar DNS `atual.cloudhoster.app` para o ingress local (porta 8089).
6. **Segredos e dados fora do Git:** sem backup off-site de `stack/secrets`, `bd/secrets`, `tunnel-runtime`, `lab-private/admin.env`, `private-release/bot-catalog-api-token`, `.ops_identity_config.json` e `.atual_waha_api_key`, uma perda do host impede autenticação/criptografia/WAHA sem regenerar tudo.
7. **Cadeia Compose histórica:** o admin/panel/ingress atuais foram atualizados por overlays/Compose antigos; não confiar apenas no Compose original de recuperação. O snapshot `reconstrucao/20270102/` + `container_inventory.json` é a referência fiel.
8. **Código não integralmente no Git antes deste snapshot:** partes do painel/admin/bot estavam apenas nos containers/imagens; com este bundle, o estado de 02/01/2027 passa a estar versionado (sem segredos/PII). Manter snapshots periódicos.

---

## 13. Procedimento de recuperação de desastre / reconstrução do zero

### Fase 0 — Artefatos que precisam existir fora do GitHub (off-site, cifrados)
- Dump de dados do banco `atual_pecas_bd` (formato custom `pg_dump -Fc` preferencial; pode ser gerado com `scripts/backup_completo.sh`).
- Backup dos segredos/arquivos privados (tar dos diretórios listados na seção 4.2) ou capacidade de **regenerar** todos os valores de forma consistente (ver 13.3).
- Volume WAHA (`/app/.sessions` do container `atual-waha-webjs-canais`) ou os 4 celulares disponíveis para reemparelhar as sessões via QR.
- Token do túnel Cloudflare (`atual-cloudhoster.token`) ou acesso à conta Cloudflare/DNS de `atual.cloudhoster.app`.
- Agente Windows/PC da loja: `print-agent-windows.ps1`/ZIP (também está no snapshot), token nativo, configuração de impressoras/rede, drivers Bematech/Elgin e acesso ao PC.
- Se houver uso de Google Sheets/serviço externo: credencial `GOOGLE_SERVICE_ACCOUNT_FILE` (atualmente vazio na produção; `GOOGLE_SHEETS_IMPORT_ENABLED=False` em código).
- Contas/senhas administrativas: usuário mestre `ADMIN_USERNAME` e senha (ou hash Argon2) do portal; senha do Financeiro e usuários do painel ficam no banco (`panel_users`, `panel_finance_users`).

### Fase 1 — Preparar host limpo
- Ubuntu/Debian com Docker Engine + Compose plugin; criar `/home/master/Documentos/Projeto Padrão`, `/home/master/projetos/AtualPecas/stack`, `/home/master/recovery-atualpecas-20261105` e `/home/backups/atualpecas`.
- Clonar este repositório no host (ou copiar o bundle `reconstrucao/20270102/`).
- Instalar dependências do host: `python3`, `tar`, `gzip`, `flock`, `curl`/`wget` para health; Docker.
- Conferir espaço em disco (recomendado >20 GB livres; WAHA/imagens podem passar de 1 GB; backups WAHA/BD crescem).

### Fase 2 — Preparar diretório de reconstrução
```bash
cd "/home/master/Documentos/Projeto Padrão/reconstrucao/20270102"
cp env/painel.env.example env/painel.env
cp env/bot-api.env.example env/bot-api.env
cp env/admin.env.example env/admin.env
cp env/waha.env.example env/waha.env
cp env/filtro-eventos-03.env.example env/filtro-eventos-03.env
cp env/filtro-eventos-corte.env.example env/filtro-eventos-corte.env
cp env/log-exporter.env.example env/log-exporter.env
mkdir -p secrets runtime/logs-export runtime/admin-cards-data runtime/system-storage
# Preencher os arquivos env/*.env e colocar em secrets/ os arquivos restaurados do backup:
# postgres_password, bot-catalog-api-token, bot-console-preview-token, panel-proxy-hmac,
# waha-photo-access.json, ops_identity_config.json, atual_waha_api_key,
# atual-waha-lab.env, atual-cloudhoster.token (chmod 600)
chmod 600 secrets/*
```
- Ajustar `CONTACT_COLLECTION_DIR`/`SYSTEM_STORAGE_DIR`/`LOG_EXPORT_DIR` se usar os caminhos de produção (`/home/master/recovery-atualpecas-20261105/contacts-collection`, `/home/master/recovery-atualpecas-20261105/sobre-metrics`, `/home/master/projetos/AtualPecas/stack/logs-export`).
- O arquivo `secrets/atual-cloudhoster.token` é lido pelo container `cloudflared` como usuário `65532`; no bind mount, garantir leitura (`chown 65532:65532` ou permissão 0400 para o UID do cloudflared) sem expor o conteúdo.
- `postgres_password` deve ser igual em `bd`, `panel` (`db-password`), `bot-api` (`DATABASE_URL`/`ops_identity_config.json`) e admin (`OPS_DB_PASSWORD`).
- `WAHA_API_KEY` deve ser igual em `waha`, `bot-api`, `admin`, `waha-photo-access.json`, `.atual_waha_api_key` e (se aplicável) `ATUAL_LINHA3_GOWS_KEY`.
- `panel-proxy-hmac` deve ser igual no admin e no painel.

### Fase 3 — Build das imagens a partir do snapshot
```bash
cd "/home/master/Documentos/Projeto Padrão/reconstrucao/20270102"
docker build -f Dockerfile.painel -t atualpecas-painel:reconstrucao-20270102 .
docker build -f Dockerfile.bot-api -t atual-bot-api:reconstrucao-20270102 .
docker build -f Dockerfile.admin -t atualpecas-admin:reconstrucao-20270102 .
docker build -f Dockerfile.filtro-eventos-03 -t atual-linha3-filter:reconstrucao-20270102 .
docker build -f Dockerfile.filtro-eventos-corte -t atual-filtro-eventos:reconstrucao-20270102 .
```
- `docker compose -f docker-compose.reconstrucao.yml pull` para `postgres:16.15`, `redis:7.4.11`, `nginx:1.31.8`, `haproxy:3.2` e `cloudflare/cloudflared:latest`; para WAHA fixar o digest informado.
- Alternativa offline: restaurar as imagens customizadas do backup (`docker load < imagens-customizadas.tar.gz`).

### Fase 4 — Banco: subir, criar/restaurar schema e dados
```bash
docker compose -f docker-compose.reconstrucao.yml up -d bd
# Aguarde healthcheck ficar healthy
docker compose -f docker-compose.reconstrucao.yml ps bd
# Restaurar schema (se banco novo/limpo):
docker exec -i atual-pecas-basic-bd-1 sh -c \
  'PGPASSWORD="$(cat /run/secrets/bd_postgres_password)" psql -U painel -d atual_pecas_bd -v ON_ERROR_STOP=1' \
  < schema_atual_pecas_bd.sql
# Restaurar dados (dump custom gerado no backup; substitua o caminho):
docker exec -i atual-pecas-basic-bd-1 sh -c \
  'PGPASSWORD="$(cat /run/secrets/bd_postgres_password)" pg_restore -U painel -d atual_pecas_bd --no-owner --no-privileges --clean --if-exists' \
  < /caminho/backup/atual_pecas_bd-AAAAmmdd-HHMMSS.dump
```
- Se o dump já contiver schema+dados, o `pg_restore` sozinho basta (o `schema_atual_pecas_bd.sql` é fallback/documentação; não rodar `--clean` duas vezes sem backup).
- Confirmar bancos: `atual_pecas_bd` precisa existir e ser o mesmo nome nas variáveis e DSNs.
- Validar contagens-chave: `SELECT count(*) FROM contacts; SELECT count(*) FROM customer_orders; SELECT count(*) FROM products; SELECT max(order_number) FROM customer_orders;` e `SELECT * FROM panel_return_settings;` / `SELECT * FROM order_reservation_settings;`.

### Fase 5 — Serviços principais (Redis, WAHA, painel, bot, admin, ingress)
```bash
docker compose -f docker-compose.reconstrucao.yml up -d redis waha-canais
# Se houver backup do volume WAHA: restaurar arquivos em runtime/volume antes de subir,
# ou copiar o volume de produção com docker cp para /app/.sessions do novo container.
docker compose -f docker-compose.reconstrucao.yml up -d painel bot-api admin-primary ingress-primary
docker compose -f docker-compose.reconstrucao.yml ps
docker compose -f docker-compose.reconstrucao.yml logs --tail=100 painel bot-api admin-primary
```
- Verificar WAHA:
```bash
docker exec atual-pecas-basic-bot-api-1 python - <<'PY'
import os,urllib.request,json
u=os.environ['WAHA_URL'].rstrip('/'); k=os.environ['WAHA_API_KEY']
r=urllib.request.Request(u+'/api/sessions?all=true',headers={'X-Api-Key':k})
print([(s['name'],s['status'],(s.get('me') or {}).get('pushName')) for s in json.load(urllib.request.urlopen(r,timeout=10))])
PY
```
- Se sessões não existirem/pareadas: abrir o portal/painel (ou usar rotas `/api/sessions` do WAHA) e parear por QR as sessões `atual`, `atual-02`, `atual-03`, `atual-04`; reconfigurar webhooks:
  - `atual` e `atual-02`: `http://atual-basic-api:8000/webhooks/waha` (evento `message`);
  - `atual-03`: `http://atual-filtro-eventos-03:8095/webhooks/waha`;
  - `atual-04`: sem webhook.
  - O `atual-basic-api` só resolve se `bot-router` estiver rodando com o alias na rede `atual-pecas-basic_default` (ou trocar URL para `http://bot-api:8000/webhooks/waha`).
- Verificar health:
```bash
docker exec atual-pecas-basic-panel-primary-1 python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5).read().decode())"
docker exec atual-pecas-basic-bot-api-1 python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=10).read().decode())"
docker exec atual-pecas-basic-admin-primary-1 python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5).read().decode())"
```
- Login admin: o `ADMIN_PASSWORD_HASH` deve ser um hash Argon2id gerado assim (exemplo sem gravar senha em log):
```bash
python3 - <<'PY'
from argon2 import PasswordHasher
from getpass import getpass
print(PasswordHasher().hash(getpass('Senha do admin: ')))
PY
```
Se o backup do banco preservou usuários do painel, os logins de vendedores e senha do Financeiro continuam válidos; só o admin do portal depende de `ADMIN_PASSWORD_HASH`/`SESSION_SECRET`.

### Fase 6 — Serviços auxiliares e túnel
```bash
docker compose -f docker-compose.reconstrucao.yml up -d bot-router filtro-eventos-03 filtro-eventos-corte log-exporter cloudflared
```
- `cloudflared` usa `network_mode: host`; verifica se `127.0.0.1:8089` responde e se o túnel `atual.cloudhoster.app` está roteando para o ingress (porta 8089/18089).
- Se o token/registro do túnel não existir mais, criar novo túnel no Cloudflare, copiar o novo token para `secrets/atual-cloudhoster.token` (ou `tunnel-runtime/atual-cloudhoster.token`), apontar o DNS público para o túnel e reiniciar o cloudflared.
- `log-exporter` grava em `LOG_EXPORT_DIR` (produção `/home/master/projetos/AtualPecas/stack/logs-export`).

### Fase 7 — Rotinas do host (systemd/cron)
- Copiar units de `config/systemd/` para `/etc/systemd/system/`, revisar caminhos/scripts (`/home/master/recovery-atualpecas-20261105/contacts-collection/...`) e executar `systemctl daemon-reload && systemctl enable --now atualpecas-cadastro-whatsapp.timer atualpecas-contatos.timer atualpecas-contatos-backup.timer atualpecas-storage-metrics.timer`.
- Copiar `config/contact-collection/*.py` para `/home/master/recovery-atualpecas-20261105/contacts-collection/` (já estão no snapshot; dados `whatsapp-directory.json` vêm do backup/DB ou são regenerados pelo timer), `config/collect_storage.py` para `.../sobre-metrics/`.
- Ajustar os scripts legados com problema (backup de contatos e storage metrics) antes de confiar neles; documentar/agendar o novo backup completo (`scripts/backup_completo.sh`).
- Copiar `config/cron-atual-pecas-backup` apenas se substituir o comando antigo quebrado pelo backup novo; hoje ele referencia containers inexistentes.

### Fase 8 — Coletor Windows e impressão
1. No painel, acessar **Agente de impressão** e baixar o instalador do agente (`/api/print-agent/native/agent-installer`) ou usar `static/print-agent-windows.ps1`; instalar no PC da loja (`%LOCALAPPDATA%\AtualPecas\Agente`, startup automático).
2. Garantir que o token nativo em `/run/secrets/native-printer-token` exista no painel e seja o mesmo configurado no agente (`config.json`/`station.txt`). Se necessário, copiar do backup ou gerar novo e reinstalar o agente.
3. Selecionar computador/impressora (Bematech MP-4200 TH COM3, Elgin i9 IP 192.168.0.31:9100 ou padrão do Windows), testar impressão (`Testar impressão`), conferir heartbeat (≤45 s) e logs.
4. Validar cupom de venda de balcão/WA4, texto CP860/acentuação, 2 vias e fila `print_agent_queue`.

### Fase 9 — Checklist de validação pós-reconstrução
- [ ] `docker ps`/healthcheck: painel, banco, bot, admin, WAHA; bot `/readyz` ready (Postgres+Redis).
- [ ] `GET /health` do painel = `{"status":"ok"}`; `/painel-operacional/health` via ingress/admin = ok; login mestre no portal e login de vendedor no painel.
- [ ] WAHA: 4 sessões `WORKING`; testar mensagem de entrada em `atual`/`atual-02`/`atual-03` e conferir resposta/log no bot; testar coleta WA4 `atual-04` com pedido de teste autorizado (sem enviar mensagem real se não desejado; usar simulação/QA).
- [ ] Catálogo no painel e no bot: busca de produto/categoria/apelido, alias-match, disponibilidade, preços; `panel_catalog_authority=database`.
- [ ] Vendas: abrir venda rápida, vender item contado (incl. negativo aprovado) e item sem contagem no balcão; conferir pedido, estoque, cupom/fila e ausência de reimpressão ao entregar pedido já impresso.
- [ ] Devolução/troca de tela: película devolvida/não devolvida, valor padrão salvo, reembolso/cupom, crédito, troca modelo mais caro/mais barato, fila de fornecedor e ressarcimento.
- [ ] Lista de compras: saldo negativo, mínimo, quantidade a comprar, documento de reposição e confirmação de recebimento.
- [ ] Impressão: fila nativa, lease, logs, teste físico no PC da loja; network printer se usada.
- [ ] Backup: rodar `scripts/backup_completo.sh` para destino de teste, copiar para off-site cifrado, testar restauração do dump em banco temporário.
- [ ] Segurança: confirmar que nenhum segredo/PII foi para o Git; revisar permissões de `secrets/` (600/700); aplicar rotação se algum segredo foi exposto.

---

## 14. Matriz de desastres

| Cenário | Impacto | Recuperação resumida |
|---|---|---|
| Container do painel removido/corrompido | Painel fora; banco intacto | Rebuild `Dockerfile.painel` + subir com as mesmas env/mounts/segredos; healthcheck e validar login/rotas |
| Imagem local perdida (host formatado) | Todos containers | Rebuild dos snapshots em `reconstrucao/20270102`; `docker save` das imagens customizadas em backup; baixar imagens base fixadas |
| Banco corrompido/perdido | Perda de dados desde último backup | Subir Postgres novo, restaurar dump custom/plain off-site, validar contagens e constraints/triggers; iniciar serviços |
| Volume WAHA perdido | Sessões caem/desconectam | Restaurar volume se houver backup; senão reemparelhar 4 sessões por QR e reconfigurar webhooks; validar webhook/router |
| Segredo perdido (HMAC/token/API key) | Login mestre/proxy/agente/WAHA falham | Restaurar do backup off-site; se perdido, gerar novos valores consistentes em todos os consumidores (seção 13.2/4.2) |
| PC Windows/coletor perdido | Sem impressão automática térmica | Reinstalar agente pelo painel, copiar token/config/estação, selecionar impressora e testar; ou usar impressão navegador temporariamente |
| Túnel Cloudflare perdido | URL pública indisponível | Restaurar token ou criar novo túnel/DNS para ingress `192.168.0.152:8089`; validar TLS/HTTPS |
| Host wyse1 perdido | Tudo fora | Seguir Fases 1–9 em novo host; requer backups off-site de banco, segredos, volume WAHA (ou celulares) e token Cloudflare |
| Repositório GitHub perdido | Documentação/código versionado | Recuperar de clone/mirror/backup do host; manter cópia off-site do bundle `reconstrucao/20270102` |

**RPO/RTO de referência:** hoje o RPO do banco é incerto (sem backup diário automático funcionando); ao ativar o backup recomendado diário + cópia off-site, buscar RPO ≤ 24 h e RTO de algumas horas (dependendo de reemparelhamento WhatsApp/instalação Windows).

---

## 15. Recomendações prioritárias (pós-documentação)

1. **Ativar e testar backup diário do banco atual** com `reconstrucao/20270102/scripts/backup_completo.sh` (ou equivalente) + cópia externa criptografada; corrigir/desativar o cron antigo quebrado.
2. **Corrigir os systemd timers** de backup de contatos e métricas de armazenamento (seção 12.2), ou substituí-los por rotinas compatíveis com os nomes atuais.
3. **Incluir volume WAHA** (`atual-waha-webjs-canais-gows`) e segredos no backup off-site; documentar responsáveis pelos celulares/QR.
4. **Guardar off-site** as imagens customizadas (`docker save`) e o bundle `reconstrucao/20270102` (já no GitHub, mas manter cópia local).
5. **Teste de restauração anual/trimestral** em host ou banco temporário, incluindo login admin, WAHA, impressão e venda/devolução.
6. **Revisar segredos** periodicamente e nunca commitar dados de produção/PII; este documento e o bundle foram sanitizados.

---

## 16. Referências internas

- `RAIO_X_INVENTARIO_TECNICO_20270102.md` — inventário detalhado (containers, mounts, envs, endpoints, banco, estáticos, timers).
- `reconstrucao/20270102/README.md` — índice do bundle de reconstrução.
- `CHANGELOG.md`, `INDICE_DOCUMENTOS.md`, `VERSION` — histórico e versão.
- `DOCUMENTACAO_IMPRESSAO_COMPLETA.md`, `PADRAO_CUPOM_OFICIAL.md`, `ESPEC_CUPOM_LAYOUT.md`, `ESPEC_WIN_APP.md`, `DEPLOY_ROLLBACK.md` — impressão/agente.
- `BOT_CATALOGO_APELIDOS_20270102.md`, `WA4_ASSISTENTE_OPCOES_20270102.md`, `REGRA_WA4_PAGO_ESTOQUE.md`, `REGRA_ADMIN_TESTES_666.md` — bot/WA4.
- `DEVOLUCOES_TROCAS_PELICULA_AUDITORIA_20270102.md`, `ENTREGA_PEDIDO_BALCAO_SEM_REIMPRESSAO_20270102.md` — devoluções/trocas/vendas balcão.
- `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md`, `MEMORIA_ATUALPECAS_20261231.md`, `ROLLBACK_GUIDE.md` — operação/histórico.
- `reconstrucao/20270102/scripts/verificar_saude_stack.sh` — checagem somente leitura da stack.
