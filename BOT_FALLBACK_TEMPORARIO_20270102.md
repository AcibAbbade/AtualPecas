# Fallback temporário do bot — mensagem de Ano Novo configurada (02/01/2027)

**Escopo:** somente `atual-pecas-basic-bot-api-1` (módulo `waha.py`, montado de `/home/master/runtime-releases/tem-sjc-20261213/candidate/waha.py`). Nenhuma outra stack/container foi alterada.  
**Backup:** `/home/backups/atualpecas/bot-fallback-temporario-20270102/` (`waha.py.before`, `waha.py.after`).  
**Patch:** `coletor-windows-20261231/bot_fallback_temporario_20270102.patch`.  
**Arquivo versionado:** `coletor-windows-20261231/waha.py`.

## 1. Comportamento ajustado
- Quando o bot cair no **fallback** (resposta canônica `Vou Verificar`) e houver **fechamento programado vigente** (ex.: configuração `bot_fechamentos_programados_v1` / programa promocional de Ano Novo), a mensagem enviada ao cliente passa a ser **somente a mensagem configurada** do programa (ex.: “Queridos clientes, nos dias 1º e 2 de janeiro estaremos fechados...”).
- Não é mais enviado `Vou Verificar` junto com a mensagem de Ano Novo; a mensagem temporária é somente a configurada.
- **Seguindo a mesma regra:** o texto é lido via `atual_saudacoes.aviso_fechamento` (mesmo intervalo/data configurado em `bot_fechamentos_programados_v1` e mesma mensagem original do `promotional_programs`), com expiração automática ao fim do período configurado. O fallback temporário não usa campanha/rodapé adicional.
- **Depois que a mensagem promocional vencer:** `aviso_fechamento` deixa de retornar texto e o bot volta ao **fallback único e original** (`Vou Verificar`), mantendo as regras existentes: pausa/atendimento humano, registro de pendência/observador, contagem de fallback e saudação normal.
- **Regras preservadas:** o fluxo de `fallback_envio` continua marcando a conversa como fallback/pendente; o observador e o registro de atendimento recebem o texto canônico de fallback (`FALLBACK_TEXT`) para manter contagem e estado `PENDING_HUMAN`; o follow-up (`NOTICE`) continua com sua regra própria.
- Ajustes no código (`waha.py`):
  - `_texto_para_cliente(texto, *, somente_texto=False)` para permitir envio apenas do texto configurado no fallback temporário.
  - `_mensagem_fallback_temporaria()` com leitura do aviso de fechamento programado.
  - `enviar_texto`: no ramo de fallback (normal e prévia do painel), substitui pelo texto temporário quando ativo; não aplica campanha adicional nesse caso; usa `somente_texto=True` no payload.
  - Simulação de expiração retorna `Boa noite, amg!\nVou Verificar` (fallback original com regras normais).

## 2. Testes realizados
- `py_compile` OK no `waha.py` patchado antes da publicação.
- Bot-api reiniciado somente `atual-pecas-basic-bot-api-1`; `/health` → `200 {"status":"healthy"}`; `/readyz` → `200 {"status":"ready","checks":{"postgres":"ok","redis":"ok"}}`; logs sem traceback.
- Prévia interna (sem envio externo) com fallback ativo: resposta **exatamente** a mensagem de Ano Novo configurada (311 caracteres), sem `Vou Verificar`.
- Simulação de expiração do programa/fechamento: resposta volta a `Boa noite, amg!\nVou Verificar` (fallback único original).
- Ramo normal de envio com mocks (sem WAHA): payload `text` contém somente a mensagem de Ano Novo configurada.
- Nenhuma mensagem real de teste foi enviada a clientes.

## 3. Rollback
```bash
BK=/home/backups/atualpecas/bot-fallback-temporario-20270102
sudo -n cp "$BK/waha.py.before" /home/master/runtime-releases/tem-sjc-20261213/candidate/waha.py
docker restart atual-pecas-basic-bot-api-1
```
Conferir `/health` e `/readyz` do bot e `health` do painel (`200 {"status":"ok","sessions":4}`).
