# Correção do aviso de fechamento do bot — Ano Novo 2027

**Data:** 01/01/2027  
**Escopo:** atendimento automático do `atual-pecas-basic-bot-api-1` (3 sessões: `atual`, `atual-02`, `atual-03`).  
**Backup pré-alteração:** `/home/backups/atualpecas/bot-fechamento-ano-novo-20270101/` (`waha.py.before`, `atual_saudacoes.py.before`, `SHA256.before`, `promotional_program_1.json`, `app_settings_bot_fechamentos_before.txt`, `compose.override.working.json.before`, `mounts-working-20261231.txt`).

## 1. Problema encontrado
- O aviso de porta fechada era calculado apenas por dia da semana/horário em `waha._aviso_loja()`, sem considerar feriados/férias.
- Na madrugada de 01/01/2027 (sexta), o bot respondia aos clientes:
  - `A loja está fechada agora. Voltamos hoje às 8h30!`
- Isso contradizia a mensagem promocional já configurada no painel, programa **#1 “Fechamento Ano Novo”** (`promotional_programs`), que informa:
  > Queridos clientes, nos dias *1º e 2 de janeiro* estaremos fechados para descanso de Ano Novo.
  >
  > Retornaremos no dia *4 de janeiro*, em horário normal, prontos para atender vocês com o carinho de sempre!
  >
  > Agradecemos a parceria em 2026 e desejamos a todos um Feliz Ano Novo, com muita saúde, paz e prosperidade! 🎉

## 2. Correção aplicada
- Criada a configuração em `app_settings` **`bot_fechamentos_programados_v1`**:
  - `inicio`: `2027-01-01T00:00:00-03:00` (madrugada de 01/01, horário de Brasília);
  - `fim`: `2027-01-04T00:00:00-03:00` (a partir de 04/01 volta a regra normal de horário — “Voltamos hoje às 8h30!” na madrugada e aberto a partir das 8h30);
  - `programa_id`: `1` — o bot lê a **mensagem original configurada** em `promotional_programs` (não foi criada uma mensagem nova nem alterada a campanha);
  - `aviso_fallback`: texto de segurança caso o programa seja removido.
- `modules/atual_saudacoes.py` (arquivo montado em `/home/master/overlays/atual-pecas-bot-query-correctness-20261125-v1/release/atual_saudacoes.py`):
  - `fechamentos_programados()` lê a configuração do banco com cache de 60 s;
  - `fechamento_ativo(agora)` verifica o intervalo `inicio <= agora < fim`;
  - `aviso_fechamento(agora)` retorna a mensagem do programa promocional (`programa_id`) ou o fallback;
  - `_mensagem_programa_fechamento()` lê `promotional_programs.message_text` com cache de 60 s.
- `modules/waha.py` (arquivo montado em `/home/master/runtime-releases/tem-sjc-20261213/candidate/waha.py`):
  - `_aviso_loja(momento)` prioriza `atual_saudacoes.aviso_fechamento(momento)` antes da regra normal de almoço/horário;
  - `_texto_para_cliente()` evita duplicar a mensagem caso ela já esteja presente no corpo (ex.: campanha promocional anexada).
- **Comportamento dos clientes durante 01–03/01:**
  - continua respondendo preços/catálogo normalmente (`Tem Sim...`) + rodapé permanente;
  - antes do corpo, recebe a mensagem promocional original de fechamento (1º e 2 de janeiro, retorno 4 de janeiro em horário normal) e **não** recebe mais “Voltamos hoje às 8h30!”;
  - ao perguntar horário de funcionamento, recebe a mensagem de fechamento + horário normal.
- **A partir de 04/01/2027 00:00 BRT:** o fechamento programado expira e o cálculo normal volta a valer (madrugada: “Voltamos hoje às 8h30!”; aberto a partir das 8h30). Se as férias se estenderem além de 04/01, basta atualizar `fim`/`programa_id` na configuração (ou solicitar ajuste).

## 3. Testes de aceite realizados
- **Pré-restart** (processo Python separado no container, sem afetar o serviço em execução):
  - AST/sintaxe OK nos dois módulos;
  - `aviso_fechamento`: 31/12 10h → vazio; 01/01 01h/10h, 02/01 10h, 03/01 23h → mensagem original; 04/01 00h01 e 10h → vazio;
  - `waha._aviso_loja`: 01/01 10h → mensagem promocional original; 04/01 00h01 → “Voltamos hoje às 8h30!”; 04/01 10h → vazio;
  - `_texto_para_cliente`: mensagem original presente, aviso antigo ausente.
- **Deploy:** reiniciado somente `atual-pecas-basic-bot-api-1`; inodes dos binds preservados (`atual_saudacoes.py` 1057111; `waha.py` 272005).
- **Pós-restart:**
  - `/health` → `{"status":"healthy"}`; `/readyz` → `{"status":"ready","checks":{"postgres":"ok","redis":"ok"}}`;
  - prévia interna (`capture_output`, sem envio externo) nas 3 sessões (`atual`, `atual-02`, `atual-03`) com “Bateria iPhone XR”: resposta com preços (`BATERIA IPHONE XR`, `R$ 75,00`...), rodapé, mensagem original de fechamento exatamente **1 vez**, sem “Voltamos hoje às 8h30”;
  - pergunta “qual o horario de funcionamento?”: mensagem de fechamento + horários normais;
  - logs sem `Traceback`, `ImportError`, `TypeError`, `IsADirectoryError` ou `HUMAN_LOCK`;
  - `promotional_programs` id=1 permaneceu ativo e com o texto original (311 caracteres); `promotional_sent_log` sem novas linhas (81) e `ops.attendance_messages` sem linhas sintéticas (max id 713369) após as prévias.
- Nenhuma mensagem real foi enviada a clientes durante o teste.

## 4. Arquivos, backup e rollback
- Patch versionado: `coletor-windows-20261231/bot_fechamento_ano_novo.patch`.
- Backup final (`after`): `/home/backups/atualpecas/bot-fechamento-ano-novo-20270101/after/` (`waha.py`, `atual_saudacoes.py`, `app_settings_bot_fechamentos.json`).
- Rollback (restaura os arquivos no mesmo caminho/inode e reinicia somente o bot-api):
  ```bash
  BK=/home/backups/atualpecas/bot-fechamento-ano-novo-20270101
  SAUD=/home/master/overlays/atual-pecas-bot-query-correctness-20261125-v1/release/atual_saudacoes.py
  WAHA=/home/master/runtime-releases/tem-sjc-20261213/candidate/waha.py
  cat "$BK/atual_saudacoes.py.before" > "$SAUD"
  sudo -n sh -c "cat '$BK/waha.py.before' > '$WAHA'"
  docker restart atual-pecas-basic-bot-api-1
  ```
  Opcional: remover a configuração de fechamento:
  ```sql
  DELETE FROM app_settings WHERE chave='bot_fechamentos_programados_v1';
  ```
- Estado funcional das montagens e override permanece o documentado em `ESTADO_FUNCIONAL_BOT_20261231.md`; nenhum outro container/serviço foi reiniciado e nenhuma outra stack foi tocada.
