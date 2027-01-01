# Mensagens programadas no painel + entrega automática restaurada

**Data:** 01/01/2027  
**Escopo:** Configurações → **Atendimento Automático** no painel operacional (`panel-primary`), API `/api/promotional-programs` e entrega automática no bot-api (`bot-api`).  
**Backup pré-alteração:** `/home/backups/atualpecas/bot-mensagens-programadas-20270101/` (`main.py.before`, `bot-panel.js.before`, `management-panel.js.before`, `index.html.before`, `waha.py.before`, `promotional_program_5.json`).

## 1. Novo menu no painel
- Adicionado o item **Mensagens programadas** diretamente em **Configurações → Atendimento Automático → Função do atendimento** (ao lado de Painel e respostas, Fallbacks, Categorias, etc.).
- A tela reutiliza os 5 programas independentes já existentes (`promotional_programs`), com:
  - título interno e texto da mensagem que o cliente recebe (até 2.000 caracteres);
  - imagem opcional (JPEG/PNG/WebP/GIF até ~3 MB);
  - **Início do disparo** e **Fim do disparo** (datas; fim opcional);
  - **Enviar após / Enviar antes** (janela de horário em Brasília);
  - **Quando enviar** (primeiro contato do dia / primeira da manhã/tarde/noite / todas as mensagens) e **Repetir a cada (dias)**;
  - estatísticas de envios, clientes únicos, hoje, 7 dias e último envio;
  - botões **Salvar**, **Salvar e programar** e **Pausar**.
- Status visual no cartão: `⚪ Parada`, `🟡 Programada para DD/MM/AAAA`, `🟢 Ativa agora` ou `🔴 Prazo encerrado`.
- **Salvar** guarda sem ativar; **Salvar e programar** salva e marca `active=TRUE` (se a data inicial for futura, o envio começa automaticamente nessa data e encerra na data final); **Pausar** marca `active=FALSE`.
- Entrega **automática nas respostas**: dentro do período e horário configurados, a mensagem é anexada automaticamente às respostas enviadas aos clientes, respeitando frequência e sessão/canal (uma vez por cliente/canal no intervalo configurado) — **nunca em massa**.
- O menu antigo **Painel e respostas → Mensagens programadas** (antes “Campanhas”) continua disponível com o mesmo componente.

## 2. Datas em horário de Brasília e validação
- A API `/api/promotional-programs` agora:
  - retorna `start_date`/`end_date` convertidos para `America/Sao_Paulo` (ISO com `-03:00`), evitando deslocamento de dia na tela;
  - interpreta datas puras `AAAA-MM-DD` como `00:00:00-03:00` no início e `23:59:59-03:00` no fim;
  - aceita ISO completo com fuso;
  - rejeita data inválida (**422**) e data final anterior à inicial (**422**).
- O bot (`atual_estilo._programas_ativos`) mantém o filtro `active=TRUE`, `start_date <= NOW() <= end_date`, janela de horário, regra de momento e `promotional_sent_log` por sessão/canal.

## 3. Entrega automática restaurada no bot-api
- O restore do bot-api de 31/12/2026 havia deixado o `waha.py` sem a integração de campanhas (`saudacao_p0` chegava a importar `_aplicar_campanha_no_texto`, que não existia). A mensagem promocional só foi entregue até o restore anterior.
- Reintegrado em `modules/waha.py` (mesmo bind `/home/master/runtime-releases/tem-sjc-20261213/candidate/waha.py`):
  - `_aplicar_campanha_no_texto(chat_id, texto, session=None)` — usa `atual_estilo.iniciar_chat_atual/campanha_atual` por sessão, insere a mensagem antes do rodapé permanente e evita duplicar se já presente;
  - chamada no fluxo normal de `enviar_texto` antes dos observadores/registro de atendimento;
  - envio de imagem pendente do programa via `/api/sendImage` após o texto (helper `_enviar_imagem_promo_pendente`);
  - compatível com a chamada de `saudacao_p0.em_pausa` (`session=...`), corrigindo também o import latente.
- O aviso de fechamento programado do Ano Novo continua funcionando; `_texto_para_cliente` evita duplicar a mensagem caso a campanha já esteja no corpo.
- Reiniciado somente `atual-pecas-basic-bot-api-1`; `atual_saudacoes.py`/closure não foram alterados nesta etapa.

## 4. Histórico de almoço e sábado (verificação — lógica preservada)
Mensagens encontradas em `ops.attendance_messages` (saída do bot, 14/12/2026 a 31/12/2026):
- **41 ocorrências:** `De segunda a sexta, atendemos das 8h30 às 18h30, com almoço das 12h às 13h.` + `Aos sábados, das 8h30 às 15h, com almoço das 12h às 12h30. Domingo não abrimos.` (e variações com saudação Bom dia/Boa tarde/Boa noite).
- Não há registro da frase curta de almoço no histórico armazenado porque ela é inserida no envelope final de envio (`_texto_para_cliente`), não no texto cru gravado; porém a regra continua no código e foi validada sem alteração:
  - segunda a sexta, 12h–13h: `Estamos fechados para almoço desde as 12h. Voltamos hoje às 13h!`;
  - sábado, 12h–12h30: `Estamos fechados para almoço desde as 12h. Voltamos hoje às 12h30!`;
  - sábado aberto 8h30–12h e 12h30–15h; domingo fechado (`Voltamos na segunda-feira às 8h30!`).
- Nenhuma lógica de almoço/horário foi alterada nesta entrega.

## 5. Testes realizados
- Sintaxe: `py_compile` main.py e waha.py; `node --check` bot-panel.js e management-panel.js.
- Painel: `/health` → `200 {"status":"ok","sessions":4}`.
  - API de programas retornou programa 1 com datas locais corretas (`2026-12-31T09:00:00-03:00` / `2027-01-03T23:59:59-03:00`) e mensagem original intacta;
  - programa 5 usado como teste temporário: salvar `2027-01-02`/`2027-01-04` gravou `00:00:00-03:00` / `23:59:59-03:00`; aplicar ativou; intervalo invertido retornou **422**; pausar desativou; programa 5 restaurado ao estado original (vazio/inativo);
  - JS/HTML servidos contêm **Mensagens programadas**, **Salvar e programar**, **Início do disparo**, **Fim do disparo** e os novos `rev` de cache.
- Bot-api **antes do restart** (processo separado, sem afetar o serviço): import OK; com programa 5 temporariamente ativo, `_aplicar_campanha_no_texto` inseriu a mensagem antes do rodapé, uma única vez; segunda chamada no mesmo cliente/sessão não duplicou; outra sessão recebeu; texto já contendo a mensagem permaneceu com 1 ocorrência; programa 5 e `promotional_sent_log` de teste restaurados.
- Bot-api **após restart**: `/health` healthy; `/readyz` postgres/redis ok; prévia HTTP no processo real (sem WAHA) com “Bateria iPhone XR” manteve aviso de fechamento original + preços + rodapé; logs sem `Traceback`, `ImportError`, `TypeError`, `IsADirectoryError` ou `HUMAN_LOCK`.
- Testes de almoço/sábado acima confirmados por função no container sem alterar o código de horário.
- Nenhuma mensagem real foi enviada a clientes durante os testes.

## 6. Rollback
- Backup pré-alteração: `/home/backups/atualpecas/bot-mensagens-programadas-20270101/` (e cópia final em `after/`).
- Patch versionado: `coletor-windows-20261231/mensagens_programadas_painel.patch`.
- Rollback do painel:
  ```bash
  BK=/home/backups/atualpecas/bot-mensagens-programadas-20270101
  C=atual-pecas-basic-panel-primary-1
  docker cp "$BK/main.py.before" $C:/app/app/main.py
  docker cp "$BK/bot-panel.js.before" $C:/app/app/static/bot-panel.js
  docker cp "$BK/management-panel.js.before" $C:/app/app/static/management-panel.js
  docker cp "$BK/index.html.before" $C:/app/app/static/index.html
  docker exec $C chown 1000:1000 /app/app/main.py /app/app/static/bot-panel.js /app/app/static/management-panel.js /app/app/static/index.html
  docker restart $C
  ```
- Rollback do bot-api (mantém a correção de fechamento do Ano Novo que já estava no `.before`):
  ```bash
  cat /home/backups/atualpecas/bot-mensagens-programadas-20270101/waha.py.before \
    | sudo -n tee /home/master/runtime-releases/tem-sjc-20261213/candidate/waha.py >/dev/null
  docker restart atual-pecas-basic-bot-api-1
  ```
- Conferir depois: health do painel `200/4 sessões`, `/health` do bot-api `healthy`, logs limpos.
