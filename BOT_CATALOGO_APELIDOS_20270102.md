# Catálogo do bot, apelidos de produtos e famílias de acessórios (02/01/2027)

**Escopo:** somente stack `atual-pecas-basic` (`atual-pecas-basic-panel-primary-1`, `atual-pecas-basic-bd-1` e `atual-pecas-basic-bot-api-1`). Nenhuma outra stack foi alterada.  
**Objetivo:** fazer o bot reconhecer acessórios, plaquinhas de carga, carcaça/aro, câmeras, lentes, tampas, conectores avulsos e apelidos de produtos cadastrados no painel, documentando todo o caminho de pesquisa para facilitar futuras alterações.

## 1. Resultado funcional

O bot passou a responder, pelo fluxo real de prévia/WAHA, consultas como:

| Consulta | Resposta validada |
|---|---|
| `plaquinha de carga a15` / `placa de carga a15` / `dock de carga a15` | `Tem Sim` + `SUB PLACA SAMSUNG A15 - R$ 15,00` |
| `carcaça aro G84` / `chassis aro G84` / `aro G84` | `Temos CHASSIS/ARO G84 — R$ 25,00 (disponível) amg.` |
| `lente de camera A51` | `Temos Lente de câmera A51 — R$ 10,00 (disponível) amg.` |
| `camera frontal A01` | lista `Câmera frontal A01` / `Câmera frontal A01 core` (ou pergunta a marca quando o modelo é compartilhado) |
| `camera traseira S10` | lista `Câmera traseira S10` e `Câmera traseira S10 plus` |
| `tampa traseira E32` | lista cores `Azul`, `Rose`, `Verde` |
| `conector de carga avulso T285` | `Temos Conector de carga avulso T285 — R$ 15,00 (disponível) amg.` |
| `capa case LG K22` / `capinha LG K22` | `Capa case LG K22` / opções de capa do modelo |
| `pelicula 3D fina G54` | `Temos Película 3D Fina G54 — R$ 2,50 (disponível) amg.` |
| `suporte veicular` | pergunta modelo/característica (21 opções na categoria) |
| `caixa de som` | pergunta item/modelo |
| `fone bluetooth` | pergunta modelo/característica |
| `carregador portatil` | pergunta item/modelo |
| `tela A51` / `bateria A51` | fluxo legado de telas/baterias preservado |

Também foi corrigida a codificação dupla (mojibake) dos textos de `atual_catalogo_painel.py`: respostas agora exibem `disponível`, `várias`, `característica`, `opções`, etc. corretamente.

## 2. Arquitetura ponta a ponta

### 2.1 Entrada e guarda de escopo (`waha.py`)

1. A mensagem chega em `_processar_evento_waha_impl` (`/app/modules/waha.py`).
2. Antes de consultar o catálogo, o guard `_tem_pista_de_peca_conhecida(mensagem)` decide se a mensagem é uma consulta comercial:
   - termos fixos em `_TERMOS_PECA_CONHECIDA` (agora inclui acessórios, suporte/suporte veicular, caixa de som, fone/bluetooth, carregador portátil, carcaça/chassis/frame/aro, lentes, tampas, dock, placa-mãe etc.);
   - `atual_detectar_tipo` / `atual_detectar_marca_flexivel`;
   - modelo presente no índice legado;
   - **apelido de produto ativo no painel** via `atual_catalogo_painel.tem_alias_produto_painel(mensagem)` → endpoint leve `GET /api/bot/panel-catalog/alias-match`.
3. Mensagens sem pista comercial continuam indo para o fallback seguro, preservando pausa/atendimento humano, registro de pendência, contagem de fallback e o fallback temporário configurado.

> **Observação sobre tempos/timeout:** `ConnectTimeout=8` do SSH vale somente para abrir a conexão TCP. As prévias do bot executam o processamento completo da mensagem (leitura do catálogo no painel/banco, montagem de índices em memória e eventual pesquisa de produtos). A primeira consulta após reinício e consultas legadas de tela/bateria podem levar alguns segundos (por exemplo, 7–17 s em consultas de teste); as consultas de acessórios já aquecidas ficam em ~2–3 s. Por isso comandos de teste longos devem rodar com timeout maior ou em segundo plano; não é falha do handshake SSH.

### 2.2 Roteamento da consulta (`atual_consulta_catalogo_final.py`)

`processar_consulta_catalogo_final` (wrapper final) executa:

1. `preparar_consulta_pecas` e normalização de tela;
2. `_bot_conversation_gate` (saudação, contexto, pedido, etc.);
3. `_resolver_subplaca_categoria_api` para rotas explícitas de subplaca/placa de carga;
4. `_resolver_categoria_painel_prioritaria(chat_id, mensagem, contexto, gate)`:
   - para `tela`/`bateria`, só segue para o painel se houver apelido de operador ativo na mensagem (`tem_alias_produto_painel`); caso contrário retorna `None` e o fluxo legado continua intacto;
   - para as demais famílias, abre `catalog_fresh_read_scope()`, lê o índice de categorias do painel (`atual_catalogo_painel.carregar_indice()` → `GET /api/bot/panel-catalog/categories`) e usa `_categorias_correspondentes(..., include_legacy=True)`;
   - aceita a rota do painel quando **todas** as categorias encontradas estão em `PANEL_PRIORITY_CATEGORY_NAMES` (Acessórios, Capas e proteção, Películas, caixa som, Carregadores e fontes, Cabos e adaptadores, Energia portátil, Suportes e acessórios veiculares, Memória e armazenamento, Subplacas e conectores, Subplaca de carga, Dock de carga, Conector de carga avulso, Chassis e estrutura, Frames e aros, Câmeras, Câmera frontal, Câmera traseira, Lentes e vidros de câmera, Tampas e vidros traseiros, Tampas traseiras) **ou** quando o alias casado é um apelido cadastrado pelo operador (`custom_aliases`) — este segundo caso cobre também apelidos de telas/baterias;
   - chama `responder_consulta_categoria_painel` e devolve `acao = responder_catalogo_painel` se houver resposta útil (nunca consome `Vou verificar !`);
5. se não houver rota prioritária, segue para `_resolver_categoria_explicita_por_codigo`, índice legado e demais regras já existentes.

### 2.3 Índice de categorias do painel (`panel_bot_catalog_api.py`)

Endpoint protegido por token de serviço: `GET /api/bot/panel-catalog/categories` (rota em `BOT_CATALOG_SERVICE_PATHS`).

A projeção `_visible_categories` lê a política de visibilidade do catálogo de Pedidos e devolve, por categoria habilitada no caminho do bot (`category_tree.bot_path_enabled`):

- `id`, `canonical_key`, `name`, `path`, `parent_id`, `root_id`, `depth`;
- `active`, `visible`;
- `aliases`: `normalization_tags` da categoria;
- `product_aliases`: nomes de produtos elegíveis **união** apelidos ativos em `bot_product_aliases`;
- `custom_aliases`: somente apelidos ativos cadastrados pelo operador (`bot_product_aliases.alias`);
- `product_count`;
- `manufacturers` (marcas/fabricantes elegíveis).

Critérios de elegibilidade do produto no índice: produto ativo, preço > 0, `availability_label` normalizado em `DISPONÍVEL`/`DISPONIVEL`, categoria atribuída com visibilidade efetiva e `bot_path_enabled`.

### 2.4 Pesquisa de produtos no painel (`main.py` + `panel_bot_catalog_api.py`)

Endpoint: `GET /api/bot/panel-catalog/products?category_id=...&q=...&limit=...&offset=...`.

- `_category_products` valida categoria, aplica visibilidade de Pedidos e monta os itens com, entre outros campos: `name`, `description`, `product_code`, `sku`, `manufacturer_name`, `quality_name`, `price`, `availability_label`, `active`, `search_tags` (de `products.metadata->'search_tags'`) e **`bot_product_aliases`** (apelidos ativos do produto).
- Busca (`main.py`):
  - `_product_text_search_clause(search)`: usada para categorias em `NON_DEVICE_SEARCH_CATEGORY_KEYS` (capas, películas, cabos, carregadores, suporte, energia, acessório, caixa_som, gadget, eletrônico etc.). Exige que **todos** os tokens da pesquisa apareçam (com fronteira de palavra) em nome, descrição, código, SKU, código de fabricante, nome comercial, `metadata.search_tags` ou nos `bot_product_aliases` ativos do produto.
  - `_product_alias_search_clause(search)`: para as demais categorias (com vínculo de device model), combina a busca de identidade (`_product_identity_search_clause`) com busca por apelido ativo (`bot_product_aliases`).
  - Fallback textual: se a busca principal retornar 0 em categoria de `TEXT_SEARCH_FALLBACK_CATEGORIES`, o endpoint refaz a consulta com `_product_text_search_clause`.
- No bot, `atual_catalogo_painel._responder_consulta_categoria_painel_item` pós-filtra os itens por tokens e regras de modelo/qualidade/disponibilidade; `_tokens_produto` agora inclui `search_tags`, `bot_product_aliases`, `product_aliases`, `aliases` e `normalization_tags`, permitindo que o apelido cadastrado identifique o produto.

### 2.5 Busca textual e tokens (`atual_catalogo_painel.py`)

Fluxo da consulta de categoria:

1. `_separar_peca_modelo` separa categoria/modelo quando aplicável.
2. `_roteamento_ocorrencias` localiza ocorrências de aliases no texto, escolhendo o alias mais longo (maior número de palavras e caracteres) e a categoria mais profunda em empate.
3. `_categorias_correspondentes` devolve as categorias empatadas no melhor alias; alias de `product_aliases`/`custom_aliases` mantém os tokens da consulta para filtrar o SKU específico.
4. Regras de modelo:
   - categorias com vínculo de aparelho exigem identidade/modelo compatível (`_categoria_exige_modelo`), com filtros de qualidade/cor/aro;
   - quando a mensagem casou um apelido de operador (`custom_aliases`), os tokens do apelido também entram em `termos_filtro` e o termo de busca prioriza os tokens específicos do apelido (evitando buscas genéricas como “tela”);
   - para telas/baterias, o fluxo legado continua respondendo consultas normais (ex.: `tela A51`, `bateria A51`); apelidos de operador nesses produtos são resolvidos pelo painel para apontar o SKU específico.
5. Disponibilidade: o bot só cota produtos com `availability_label` disponível; demais casos retornam fallback/indisponível conforme regras existentes.

### 2.5.1 Gestão manual nas telas e categorias dinâmicas (02/01/2027)

- Todo dado comercial consumido pelo bot é o mesmo cadastrado nas telas do painel: categoria ativa/visível/habilitada para o bot, **Termos de normalização** (`normalization_tags`), produto ativo/preço/disponibilidade, **Apelidos para busca** do produto (`metadata.search_tags`), **Apelidos de produtos** (`bot_product_aliases`) e visibilidade do catálogo de Pedidos. Nenhuma lista paralela de produtos/categorias é mantida no bot.
- O endpoint leve `GET /api/bot/panel-catalog/alias-match` agora confere também os `normalization_tags` e nomes de categorias ativas/habilitadas no bot; assim, um termo novo cadastrado manualmente em **Termos de normalização** passa pela guarda de escopo sem alteração de código.
- `_resolver_categoria_painel_prioritaria` aceita dinamicamente qualquer categoria **não legada** presente no índice do painel (mantendo `tela`/`bateria` no fluxo legado, salvo apelido de operador). Categorias novas criadas/habilitadas nas telas passam a ser respondidas pelo painel sem precisar editar `PANEL_PRIORITY_CATEGORY_NAMES`.
- Testes: `alias-match` reconheceu o termo `estrutura do celular` (categoria Frames e aros) e recusou termo inexistente; `falante de música M52` (categoria fora da lista antiga) passou a ser resolvida por `responder_catalogo_painel`.

### 2.6 Apelidos de produtos (painel → bot)

- Tela do painel: `bot-panel.js` → aba **Apelidos de produtos** (`Normalização de produtos`), busca em `/api/products` e grava via `POST /api/bot/product-aliases`.
- Endpoints administrativos (`main.py`):
  - `GET /api/bot/product-aliases?search=...&limit=...`
  - `POST /api/bot/product-aliases` (lista `aliases` + `product_id`) → `INSERT ... ON CONFLICT (product_id, normalized_alias) DO UPDATE SET alias=EXCLUDED.alias, active=TRUE`
  - `DELETE /api/bot/product-aliases/{alias_id}`
- Tabela `public.bot_product_aliases`:
  - `id bigint` (PK, sequence), `product_id uuid` (FK `products(id) ON DELETE CASCADE`), `alias text`, `normalized_alias text`, `active boolean default true`, `created_at timestamptz default now()`;
  - único: `(product_id, normalized_alias)`;
  - índice parcial: `bot_product_aliases_norm_idx (normalized_alias) WHERE active`.
- Normalização do alias no painel: `_bot_alias_norm` = remoção de tudo que não é `[a-z0-9]` após `casefold()`.
- Leitura no bot:
  - índice de categorias inclui o apelido em `product_aliases` e `custom_aliases`;
  - endpoint leve `GET /api/bot/panel-catalog/alias-match?q=...` (cliente `CatalogApiClient.match_product_alias` → `atual_catalogo_painel.tem_alias_produto_painel`) verifica se a mensagem contém um apelido ativo, normalizando acentos/pontuação com fronteira de frase;
  - busca de produtos no painel consulta `bot_product_aliases` no SQL;
  - pós-filtro do bot usa os tokens do apelido.

**Precedência prática:** nome da categoria e `normalization_tags` roteiam a família; nomes de produtos e apelidos cadastrados podem rotear e filtrar o SKU; o alias mais longo vence. Em caso de múltiplas categorias empatadas, o bot retorna fallback seguro.

**Atualização sem reinício:** o bot usa escopo por mensagem (`catalog_request_scope` + `catalog_fresh_read_scope`) e lê o catálogo atualizado a cada mensagem; cadastrar/remover apelido no painel já vale na próxima consulta do bot (não requer restart). O cache `_MARKER_PATTERN_CACHE` guarda apenas padrões derivados do texto puro dos aliases e invalida automaticamente quando a assinatura do índice (inclui `custom_aliases`) muda.

## 3. Ajustes de dados aplicados (SQL versionado)

Arquivo: `coletor-windows-20261231/bot_catalogo_apelidos_20270102.sql` (idempotente). Backups: `/home/backups/atualpecas/bot-produtos-apelidos-20270102/db_backup_bot_produtos.json` e arquivos `.before`.

- 9 categorias de Acessórios/descendentes habilitadas no bot (`bot_enabled=true`) e visíveis em `order_catalog_category_visibility_overrides`: Acessórios, Cabos e adaptadores, Capas e proteção, Carregadores e fontes, Energia portátil, Memória e armazenamento, Películas, Suportes e acessórios veiculares, caixa som.
- `Dock de carga` (`a05582ca-...`) desativado (`active=false`, `bot_enabled=false`), deixando de roubar aliases de `Subplaca de carga`.
- Sinônimos (`normalization_tags`) revisados em: Acessórios, Cabos e adaptadores, Capas e proteção, Carregadores e fontes, Energia portátil, Películas, Suportes e acessórios veiculares, caixa som, Chassis e estrutura, Frames e aros, Câmeras, Câmera frontal, Câmera traseira, Lentes e vidros de câmera, Tampas traseiras.
- 956 produtos ativos de Acessórios/descendentes sem `availability_label` receberam `Disponível` (13 produtos inativos permanecem sem rótulo, total 969 conferido contra o backup).
- `bot_product_aliases` estava vazia (0 registros) antes e depois dos testes (apelidos temporários de teste foram removidos).

## 4. Testes realizados (02/01/2027)

- `py_compile`/`ast.parse` OK nos arquivos Python alterados antes da publicação.
- Health check após cada deploy: painel `200 {"status":"ok",...}`; bot `/health` `{"status":"healthy"}`; `/readyz` com `postgres: ok`, `redis: ok`.
- Prévia real via `_processar_evento_waha_impl` (sem envio externo) cobrindo plaquinhas, carcaça/aro, câmeras, lentes, tampas, conectores, capas, películas, suportes, caixa de som, fone bluetooth, carregador portátil, tela A51 e bateria A51 — respostas conferidas na seção 1.
- Teste de apelido personalizado no painel (inserido via mesma tabela/valores do endpoint, depois removido):
  - `capa blindada xyz` e `blindada xyz` em `Capa case LG K22` → `Temos Capa case LG K22 — R$ 5,00 (disponível) amg.` (inclusive só com o apelido, sem termo de categoria);
  - `tela top xyz A51` em `Tela Samsung A51 WEFIX/oled/c/aro/b/grossa` → `Temos Tela Samsung A51 WEFIX/oled/c/aro/b/grossa — R$ 200,00 (disponível) amg.` (SKU específico);
  - `tela top xyz` sem modelo → pergunta fabricante/modelo;
  - após remover o apelido, o bot deixa de reconhecer o termo (volta ao fallback seguro).
- Fallback temporário de Ano Novo segue ativo enquanto o fechamento programado vigere, enviando somente a mensagem configurada; ao expirar, volta a `Vou Verificar` (regras preservadas; ver `BOT_FALLBACK_TEMPORARIO_20270102.md`).
- Nenhuma mensagem real de teste foi enviada a clientes.

## 5. Checklist para futuras alterações

1. **Nova família/categoria**: cadastrar/ajustar `product_categories.normalization_tags` (sinônimos) e garantir `active=true`, `bot_enabled=true` e visibilidade em `order_catalog_category_visibility_overrides`.
2. **Nova família não legada**: basta cadastrar/habilitar a categoria e seus termos nas telas (o roteamento prioritário do painel aceita dinamicamente categorias não legadas); `PANEL_PRIORITY_CATEGORY_NAMES` permanece como lista de compatibilidade.
3. **Novo termo genérico de peça**: incluir em `_TERMOS_PECA_CONHECIDA` (`waha.py`) e, se for categoria sem vínculo de aparelho, em `NON_DEVICE_SEARCH_CATEGORY_KEYS`/`CATEGORY_SEARCH_SYNONYMS` (`main.py`).
4. **Categoria textual**: avaliar inclusão em `TEXT_SEARCH_FALLBACK_CATEGORIES` (`main.py`) para fallback de busca por tokens/apelidos.
5. **Apelido de produto**: cadastrar preferencialmente frases que o cliente realmente digita; o bot normaliza acentos/pontuação e casa o apelido como frase (fronteira de palavra). Após salvar no painel, testar a próxima mensagem de prévia (não precisa reiniciar).
6. **Produto**: manter `active=true`, `price>0` e `availability_label` em `Disponível`/`DISPONIVEL`; caso contrário o produto é invisível para cotação.
7. **Evitar colisões**: não cadastrar aliases compostos genéricos que consumam a consulta inteira (ex.: frases que incluem o modelo) quando o objetivo for só a categoria; para apelido de SKU específico, usar o apelido do produto.
8. **Sempre testar pelo fluxo real** (`_processar_evento_waha_impl`/prévia), além de chamadas diretas em `atual_catalogo_painel`, pois o fluxo WAHA tem guarda de escopo e camadas legadas.
9. **Publicação**: backup → `py_compile` → deploy apenas dos containers necessários → health/readyz → atualizar docs, `CHANGELOG.md`, `VERSION`, `MANIFEST_SHA256.txt`, patch e copiar arquivos de produção para o repositório.
10. **Tempo de prévia**: a primeira consulta após restart pode demorar mais (aquecimento de índices do painel/legado); use timeout adequado ou segundo plano. `ConnectTimeout=8` do SSH não limita o tempo de execução do comando remoto.

## 6. Arquivos alterados e cópias de produção

Produção:
- painel: `/app/app/main.py`, `/app/app/panel_bot_catalog_api.py`, `/app/app/catalog_service_auth.py` (container `atual-pecas-basic-panel-primary-1`);
- bot-api: módulos montados de `/home/master/runtime-releases/catalogo-6f85dca/modules/`: `atual_consulta_catalogo_final.py`, `atual_catalogo_painel.py`; `/home/master/overlays/atual-pecas-bot-query-correctness-20261125-v1/release/panel_db_catalog.py`; `/home/master/runtime-releases/tem-sjc-20261213/candidate/waha.py`.

Cópias versionadas em `coletor-windows-20261231/`:
- `main.py`, `panel_bot_catalog_api.py`, `catalog_service_auth.py`, `waha.py`, `panel_db_catalog.py`, `atual_catalogo_painel.py`, `atual_consulta_catalogo_final.py`;
- SQL de dados: `bot_catalogo_apelidos_20270102.sql`;
- patch: `bot_catalogo_apelidos_20270102.patch`.

Backups em `/home/backups/atualpecas/bot-produtos-apelidos-20270102/`:
- `main.py.before`, `panel_bot_catalog_api.py.before`, `catalog_service_auth.py.before`, `waha.py.before`, `panel_db_catalog.py.before_alias_endpoint`, `atual_catalogo_painel.py.before`, `atual_consulta_catalogo_final.py.before`, `db_backup_bot_produtos.json` e versões `.after*` para conferência.

## 7. Rollback

1. Código do painel:
```bash
BK=/home/backups/atualpecas/bot-produtos-apelidos-20270102
C=atual-pecas-basic-panel-primary-1
docker cp "$BK/main.py.before" "$C:/app/app/main.py"
docker cp "$BK/panel_bot_catalog_api.py.before" "$C:/app/app/panel_bot_catalog_api.py"
docker cp "$BK/catalog_service_auth.py.before" "$C:/app/app/catalog_service_auth.py"
docker exec "$C" chown 1000:1000 /app/app/main.py /app/app/panel_bot_catalog_api.py /app/app/catalog_service_auth.py
docker restart "$C"
```
2. Código do bot-api:
```bash
sudo -n cp "$BK/atual_consulta_catalogo_final.py.before" /home/master/runtime-releases/catalogo-6f85dca/modules/atual_consulta_catalogo_final.py
sudo -n cp "$BK/atual_catalogo_painel.py.before" /home/master/runtime-releases/catalogo-6f85dca/modules/atual_catalogo_painel.py
cp "$BK/panel_db_catalog.py.before_alias_endpoint" /home/master/overlays/atual-pecas-bot-query-correctness-20261125-v1/release/panel_db_catalog.py
sudo -n cp "$BK/waha.py.before" /home/master/runtime-releases/tem-sjc-20261213/candidate/waha.py
docker restart atual-pecas-basic-bot-api-1
```
3. Dados: restaurar as tabelas a partir de `db_backup_bot_produtos.json` ou desfazer os blocos do SQL conforme necessário (manter backup antes de qualquer reversão).
4. Conferir `/health` do painel e `/health` + `/readyz` do bot; repetir as prévias da seção 1.
