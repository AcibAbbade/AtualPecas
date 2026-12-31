# REGRA CRÍTICA — PROIBIÇÃO DE ALTERAÇÕES COM RISCO DE FALHA

**Data:** 31/12/2026  
**Origem:** Incidente de 31/12/2026 no bot-api Atual Peças (respostas interrompidas por versão errada de `pending_human_runtime.py`)  
**Status:** VIGENTE — OBRIGATÓRIA E INEGOCIÁVEL

---

## 1. PROIBIÇÃO ABSOLUTA

É **PROIBIDO** qualquer agente (humano ou IA) executar alteração em produção que ofereça risco de causar falha como a do incidente de 31/12/2026 — parada silenciosa do atendimento por divergência de versão de módulo, montagem incorreta ou bloqueio indevido de respostas.

**Em caso de dúvida sobre o risco: NÃO alterar. Perguntar ao proprietário antes.**

---

## 2. O QUE É PROIBIDO (sem exceção)

1. **Trocar/substituir versões de módulos montados** (`*.py`, `*.js`, `*.html`) por arquivos de diretórios diferentes sem conferir compatibilidade e sem provar que são do mesmo conjunto funcional.
2. **Montar arquivo de módulo vindo de release/overlay diferente** daquele que compõe o estado funcional documentado, exceto se for o próprio objetivo da alteração aprovada — e com teste obrigatório em ambiente controlado.
3. **Recriar containers de produção** sem antes:
   - salvar o override/compose exato em uso;
   - salvar snapshot de mounts e env;
   - ter teste de aceite definido;
   - ter rollback pronto (comando único testado);
   - ter janela e autorização explícita do proprietário.
4. **Alterar regras de pausa/handoff humano** (`pending_human_runtime.py`, `op_help.py`, `ops_human_bridge.py`, `fallback_sjc.py`, `continuidade.py`) sem teste explícito com conversa pausada e não pausada.
5. **Alterar `waha.py` / `main.py` / `atendimento.py`** sem rodar o teste de aceite das 3 sessões (saudação + produto + campanha + rodapé) e sem confirmar logs limpos (sem `HUMAN_LOCK` generalizado, sem `TypeError`, sem `ImportError`).
6. **Montar diretório de volume do Docker como bind de arquivo** (`/var/lib/docker/volumes/.../_data` em alvos como `/app/data`, `/app/.atual_waha_api_key`, `/app/.ops_identity_config.json`), que gera `IsADirectoryError` — esses alvos DEVEM vir do compose base (volume + subpath).
7. **Usar `sudo`/filesystem para acessar diretórios restritos e copiar arquivos para produção** sem verificar se o arquivo é mesmo o original da versão em uso.
8. **Executar "tentativa rápida" em produção** para adicionar sessão/canal/funcionalidade ao mesmo tempo que mexe em módulos do bot em operação.
9. **Fundir/reiniciar serviços vizinhos** (painel, admin, filtro-eventos-03, WAHA) durante correção do bot-api, salvo necessidade comprovada e autorizada.
10. **Deixar de verificar logs após qualquer deploy**: é proibido considerar deploy concluído sem checar logs de erro e sem testar resposta real.

---

## 3. PRÉ-REQUISITOS OBRIGATÓRIOS ANTES DE QUALQUER ALTERAÇÃO

- [ ] Li e comparei os arquivos que serão montados com o **estado funcional documentado** em `/home/master/projetos/AtualPecas/stack/runtime-releases/estado-funcional-bot-api-20261231/`.
- [ ] Sei exatamente qual conjunto de montagens/env compõe o estado atual (`mounts-working-20261231.txt`, `compose.override.working.json`).
- [ ] Tenho **backup** do estado atual (arquivos + override + snapshot).
- [ ] Tenho **rollback em 1 comando** já preparado e validado.
- [ ] Defini o **teste de aceite** (ex.: saudação + `tela a51` nas 3 sessões + mensagem real > resposta).
- [ ] Verifiquei se o arquivo novo é **compatível** com todas as importações cruzadas (`grep` de imports/funções usadas).
- [ ] Autorização explícita do proprietário para a alteração.

---

## 4. TESTE DE ACEITE MÍNIMO OBRIGATÓRIO (após qualquer mudança no bot-api)

1. `GET /health` no bot-api → `{"status":"healthy"}`.
2. `atender_mensagem('tela a51', chat_id=...)` nas 3 sessões (`atual`, `atual-02`, `atual-03`) → resposta completa com preços e rodapé.
3. Teste de saudação (`Bom dia` / `Tem Sim`) e campanha ativa.
4. Logs limpos: sem `HUMAN_LOCK` generalizado, sem `ImportError`, sem `TypeError`, sem `IsADirectoryError`.
5. Mensagem real de cliente → confirmar `direction=OUT` correspondente em `ops.attendance_messages`.
6. Human gate: conversa pausada e conversa não pausada testadas (quando o arquivo de human gate for tocado).

---

## 5. INCIDENTE DE REFERÊNCIA (31/12/2026)

- **O que houve:** ao restaurar o bot-api, foi montado `pending_human_runtime.py` da versão `wa4-bot-separa-20261207-v2` no lugar da original `tem-sjc-20261213/candidate`. A versão errada bloqueava **todas** as 984 conversas em `ops.bot_human_pauses` com `HUMAN_LOCK`, causando parada silenciosa das respostas. Também havia mismatch de `waha.py`/`ops_help.py` (`TypeError: observe_outbound_text() got unexpected keyword argument 'original'`).
- **Causa:** versões de módulo de origens diferentes misturadas sem verificação; existência do arquivo original não confirmada por permissão de leitura (parecia ausente).
- **Correção:** restauração do conjunto exato de montagens do estado funcional (`estado-funcional-bot-api-20261231/compose.override.working.json`).
- **Lição:** nunca assumir que "arquivo com o mesmo nome" é a mesma versão; confirmar pelo conjunto de montagens do estado funcional.

---

## 6. PENALIDADE / CONDUTA

- Qualquer alteração sem os pré-requisitos acima deve ser **revertida imediatamente**.
- O agente deve reportar ao proprietário o que mudou, o risco e o estado atual antes de prosseguir.
- Registrar o incidente em `CHANGELOG.md` e atualizar o estado funcional documentado após correção.

---

*Documento gerado em 31/12/2026 — parte obrigatória das regras do projeto Atual Peças.*
