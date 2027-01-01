# Estado Funcional Confirmado — bot-api Atual Peças — 31/12/2026

## Status: ✅ FUNCIONANDO PERFEITAMENTE (confirmado em 31/12/2026 ~12:00 BRT)

### Containers ativos no momento da confirmação

| Container | Status |
|-----------|--------|
| atual-pecas-basic-bot-api-1 | Up (healthy) — imagem `atual-bot-api-simple-query-rollback:20261117` |
| atual-pecas-basic-panel-primary-1 | Up |
| atual-pecas-basic-bd-1 | Up (healthy) |
| atual-pecas-basic-redis-1 | Up |
| atual-pecas-basic-bot-router-1 | Up |
| atual-pecas-basic-ingress-primary-1 | Up |
| atual-pecas-basic-admin-primary-1 | Up (healthy) |
| atual-waha-webjs-canais | Up |

### WAHA — Sessões

| Sessão | Nome | Status | Webhook |
|--------|------|--------|---------|
| atual | Atual Peças Yasmin👑💗 | WORKING | `http://atual-basic-api:8000/webhooks/waha` |
| atual-02 | Atual Peças Jessica | WORKING | `http://atual-basic-api:8000/webhooks/waha` |
| atual-03 | ATUAL PEÇAS EDUARDA👑💚 | WORKING | `http://atual-filtro-eventos-03:8095/webhooks/waha` |
| atual-04 | Atual Peças Isabela🩵 | WORKING | (coletor WA4 via polling do painel) |

### bot-api — Configuração do container

- **Imagem:** `atual-bot-api-simple-query-rollback:20261117`
- **Rede:** `atual-pecas-basic_default`
- **Sessões roteadas (`WAHA_SESSION_URLS_JSON`):** `atual`, `atual-02`, `atual-03`
- **Health:** `GET /health` → `{"status":"healthy"}`

### Montagens (35 binds + 3 volumes) — snapshot em `mounts-working-20261231.txt`

Fontes principais (todas verificadas existentes):
- `/home/master/runtime-releases/tem-sjc-20261213/candidate/`:
  - `waha.py`, `main.py`, `pending_human_runtime.py`, `ops_help.py`, `ops_human_bridge.py`, `continuidade.py`, `fallback_sjc.py`
- `/home/master/runtime-releases/continuidade-20261213/candidate/modules/`:
  - `saudacao_p0.py`, `atual_resiliencia.py`
- `/home/master/runtime-releases/catalogo-6f85dca/`:
  - `modules/atual_catalogo_painel.py`, `modules/atual_consulta_catalogo_final.py`, `core_bot/modelos.py`
- `/home/master/runtime-releases/wa4-bot-separa-20261207-v2/`:
  - `atual_config.py`
- `/home/master/atual-pecas-bot-runtime-20261121T1704Z/modules/`:
  - `atual_estilo.py`, `atual_classificacao.py`, `pecas_taxonomia.py`, `chatbot/runtime.py`
- `/home/master/atual-pecas-bot-contracts-20261121T1716Z/modules/`:
  - `atendimento.py`, `atual_pre_fluxo.py`, `respostas_produtos.py`
- `/home/master/atual-screen-authority-20261119T1905Z-v5/`:
  - `atual_modelo_textual.py`, `atual_dialogo_humano.py`
- `/home/master/atual-pecas-separa-context-fix-20261122-v2/modules/`:
  - `atual_separacao.py`
- `/home/master/atual-pecas-waha-session-routing-20261121/modules/`:
  - `waha_session_routing.py`
- `/home/master/overlays/atual-pecas-bot-query-correctness-20261125-v1/release/`:
  - `atual_saudacoes.py`, `atual_saudacao_guard.py`, `panel_db_catalog.py`
- `/home/master/overlays/atual-pecas-bot-numeric-discovery-20261126-v1/release/`:
  - `atual_descoberta.py`
- `/home/master/overlays/atual-pecas-bot-console-deploy-20261125-v4/release/runtime/modules/`:
  - `bot_console_preview.py`, `bot_console_preview_context.py`
- `/home/master/projetos/AtualPecas/stack/runtime-releases/atual-pecas-bot-conversational-ack-20261126-v1/release/`:
  - `runtime_guard.py`
- `/home/master/projetos/AtualPecas/stack/runtime-releases/atual-pecas-bot-exact-supplier-power-20261126-v1/release/`:
  - `core_bot/variantes.py`
- Volumes nomeados (subpath) do Docker: `/app/data`, `/app/.atual_waha_api_key`, `/app/.ops_identity_config.json` (via compose base — NÃO montar como bind de diretório, pois gera IsADirectoryError)
- Secrets: `/run/secrets/atual_catalog_token`, `/run/secrets/bot_console_preview_token`, `/run/secrets/db-password`

### Comportamento verificado

- **Saudação:** `"Bom dia amg! Tem Sim"` / `"Bom dia amg"` + `"Como podemos ajudar?"` (conforme horário)
- **Consulta de produto:** resposta padronizada com preços:
  ```
  Tem Sim

  FRONTAL SAMSUNG A51

  * OLED/WEFIX/C/ARO - R$ 200,00
  * INCEL/INCELL/C/ARO - R$ 51,00
  * CHINA/ORIGINAL/C/ARO - R$ 142,00

  Encontrou preço mais baixo em outro lugar? Envie o print e analisaremos para igualar ou superar a oferta!
  *Aqui na Atual Peças o foco é elevar o seu negócio  👑*
  ```
- **Campanha Ano Novo** (`program-1`, ativa, 09:00–23:59 BRT, até 03/01/2027): anexada conforme regras (global neste estado de 3 sessões)
- **Rodapé permanente:** incluído em todas as respostas
- **Fallback:** `"Vou Verificar"` + pendência de ajuda criada para atendimento humano
- **Human gate:** funcionando com lógica original (`tem-sjc-20261213/pending_human_runtime.py`) que libera contexto privado permitido; sem `HUMAN_LOCK` generalizado

### Causa do incidente anterior (para referência)

Durante tentativas de adicionar a 4ª sessão (`atual-04`) ao bot-api, foi montado `pending_human_runtime.py` de versão errada (`wa4-bot-separa-20261207-v2`), que bloqueava todas as 984 conversas em `ops.bot_human_pauses` com `HUMAN_LOCK`, parando as respostas. Também havia mismatch de versões de `waha.py`/`ops_help.py` gerando `TypeError` no observer.

### Restauração aplicada

Deploy do bot-api usando:
- Base: `/home/master/recovery-atualpecas-20261105/release-simple-query-500-20261117/stack.runtime-exact-v2.baseline.private.json`
- Override: `compose.override.working.json` (neste diretório) — contém imagem, environment e os 35 binds exatos do `restore-mounts.json`, excluindo os 3 binds de diretório de volume (que são tratados pelo compose base via subpath).

Comando de redeploy do estado funcional:
```bash
docker rm -f atual-pecas-basic-bot-api-1 2>/dev/null || true
docker compose -p atual-pecas-basic \
  -f /home/master/recovery-atualpecas-20261105/release-simple-query-500-20261117/stack.runtime-exact-v2.baseline.private.json \
  -f /home/master/projetos/AtualPecas/stack/runtime-releases/estado-funcional-bot-api-20261231/compose.override.working.json \
  up -d --force-recreate --no-deps bot-api
```

### Testes de aceite realizados

1. `GET http://localhost:8000/health` (dentro do container) → `{"status":"healthy"}`
2. `atender_mensagem('tela a51', chat_id=...)` em cada sessão (`atual`, `atual-02`, `atual-03`) → resposta completa
3. Mensagem real recebida via webhook → processada e respondida (ex.: "Módulo g47" → "Vou Verificar" 11:52:08)
4. WAHA: 4 sessões WORKING; webhooks ativos para 1, 2 e 3
5. Sem erros de `HUMAN_LOCK`/TypeError nos logs após restauração

### Pendências (não afetam o estado funcional atual)

- Adicionar `atual-04` (WhatsApp 4 - Isabela) ao `WAHA_SESSION_URLS_JSON` do bot-api para campanha/respostas no 4º canal (o coletor WA4 já funciona via panel/polling)
- WhatsApp 3 (`atual-03`) usa webhook para `atual-filtro-eventos-03:8095` — comportamento próprio do filtro
- Revisão visual do cupom 80 mm e app Windows de impressão (USB + IP) seguem como itens de projeto separados

---
*Documento gerado em 31/12/2026 — fonte de verdade do estado funcional do bot-api.*

## Atualização 01/01/2027 — fechamento programado (Ano Novo)
- Aviso de fechamento agora considera `app_settings.bot_fechamentos_programados_v1`; entre 01/01 00:00 e 04/01 00:00 BRT o bot envia a mensagem promocional original do programa #1 (“Fechamento Ano Novo”: fechado 1º e 2 de janeiro; retorno 4 de janeiro em horário normal) em vez de “Voltamos hoje às 8h30!”.
- Alterados `modules/atual_saudacoes.py` e `modules/waha.py` (mesmos binds documentados acima); `atual-pecas-basic-bot-api-1` reiniciado e validado nas 3 sessões por prévia, sem envio real. Ver `BOT_FECHAMENTO_ANO_NOVO_20270101.md`.

## Atualização 01/01/2027 — entrega automática de mensagens programadas
- Reintegrado em `modules/waha.py` o `_aplicar_campanha_no_texto` (por sessão, antes do rodapé, sem duplicar) e o envio de imagem pendente do programa; compatível com `saudacao_p0.em_pausa`.
- Menu **Configurações → Atendimento Automático → Mensagens programadas** no painel; datas em horário de Brasília com validação. Testes nas 3 sessões, logs limpos; nenhum envio real nos testes. Ver `MENSAGENS_PROGRAMADAS_PAINEL_20270101.md`.
