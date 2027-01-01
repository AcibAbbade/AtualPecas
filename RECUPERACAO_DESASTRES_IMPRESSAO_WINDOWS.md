# Recuperação de Desastres — Impressão WA4 / Coletor Windows (Atual Peças)

**Data:** 31/12/2026  
**Versão de referência:** agente Windows **v20261231.10**, painel `atual-pecas-basic`  
**Objetivo:** permitir reconstruir e recuperar todo o subsistema de impressão (painel, agente Windows, token, impressora, cupom, banco e configuração) após qualquer desastre, com o mínimo de cliques e sem conhecimento técnico na loja.

> Reformulação da tela do agente: ver `UI_AGENTE_IMPRESSAO_REFORMULADA.md`.
>
> Regra de negócio WA4 (mensagem de vendedora = pago + baixa de estoque): ver `REGRA_WA4_PAGO_ESTOQUE.md`.
>
> Este é o runbook mestre de recuperação. Documentos complementares: `PADRAO_CUPOM_OFICIAL.md` (layout/comandos do cupom), `coletor-windows-20261231/LICOES_E_PREVENCAO.md` (causas raízes e checklist), `coletor-windows-20261231/DEPLOY_ROLLBACK.md` (deploy/rollback), `DOCUMENTACAO_IMPRESSAO_COMPLETA.md` (visão geral), `INFRA_COLETOR_IMPRESSAO.md`.

---

## 1. Visão geral do funcionamento

```
WhatsApp 4 (WA4) → painel operacional (fila print_agent_queue)
        │
        ├─ Agente Windows em cada PC candidato (PowerShell, auto-start, auto-update)
        │    POST /painel-operacional/api/print-agent/native/windows  (inventário + seleção)
        │    POST /painel-operacional/api/print-agent/native/next     (retira próximo cupom)
        │    imprime em processo filho (timeout 20 s), com fallback COM ↔ fila Windows
        │    POST /painel-operacional/api/print-agent/native/result   (confirma accepted true/false)
        │
        └─ Impressora Bematech MP-4200 TH (USB) no PC escolhido como coletor
```

- **Servidor:** `wyse1` (`192.168.0.152`), stack `atual-pecas-basic`; painel no container `atual-pecas-basic-panel-primary-1` (porta interna 8080; ingresso público `https://atual.cloudhoster.app/painel-operacional/` via `cloudflared`/`admin-primary`).
- **Banco:** PostgreSQL no container `atual-pecas-basic-bd-1` (db `atual_pecas_bd`, usuário `painel`, senha em `/home/master/projetos/AtualPecas/stack/secrets/db-password` — nunca documentar o valor).
- **Isolamento:** somente stack `atual-pecas-basic`; **nunca** tocar em `ponto7`, `servmil`, `abbade`, `logcol`, `portainer` nem reiniciar containers fora da stack.
- **Troca de coletor:** administrador escolhe no painel (`Agente de impressão → Computador coletor`) qual computador/impressora está ativo. Não há script no PC; a seleção usa a estação (`station`) do agente + `revision` e só o escolhido retira cupons (`/native/next` retorna 409 para os demais).

## 2. Componentes e localizações

### 2.1 Repositório GitHub (fonte de verdade para restauração)
Repositório: `git@github.com:AcibAbbade/AtualPecas.git` (branch `master`, workspace local `/home/master/Documentos/Projeto Padrão`).

Arquivos versionados do subsistema:
- `coletor-windows-20261231/print_agent.py` — **cópia integral** do `/app/app/print_agent.py` do painel (contém endpoints nativos, versão `AGENT_VERSION`, instalador ZIP, heartbeat).
- `coletor-windows-20261231/windows_collector.py` — inventário multi-computador, seleção/validação, modelos (`Device`, `Inventory`, `Selection`).
- `coletor-windows-20261231/static/print-agent.js` — tela **Computador coletor** (lista de PCs/impressoras, botões).
- `coletor-windows-20261231/static/print-agent-windows.ps1` — agente Windows com renderizador do cupom, impressão isolada, fallback, diagnóstico e auto-atualização.
- `coletor-windows-20261231/DEPLOY_ROLLBACK.md`, `coletor-windows-20261231/LICOES_E_PREVENCAO.md`, `coletor-windows-20261231/MANIFEST_SHA256.txt`.
- `PADRAO_CUPOM_OFICIAL.md` — padrão oficial do cupom (layout, comandos, regras de conteúdo, vetor de teste).
- `WINDOWS_IMPRESSAO_VALIDADO_20261231.md` — histórico dos testes físicos.
- `MEMORIA_ATUALPECAS_20261231.md`, `INDICE_DOCUMENTOS.md`, `DOCUMENTACAO_IMPRESSAO_COMPLETA.md`, `ESPEC_WIN_APP.md`, `INFRA_COLETOR_IMPRESSAO.md`, `ETAPA2_RESULTADO_20261231.md`.

### 2.2 Servidor Wyse (cópias operacionais)
- Código em uso dentro do container: `/app/app/print_agent.py`, `/app/app/windows_collector.py`, `/app/app/static/print-agent.js`, `/app/app/static/print-agent-windows.ps1`.
- **Importante:** essas alterações estão na camada gravável do container (via `docker cp`), **não** na imagem `atualpecas-painel:wa4-fila-2cae790`. Se o container for recriado da imagem antiga, o código novo some e precisa ser recopiado deste repositório/backup.
- Backups:
  - `/home/backups/atualpecas/coletor-windows-panel-20261231/`: `print_agent.py.before`, `windows_collector.py.before`, `print-agent.js.before` (estado **antes** de qualquer alteração), backups de fila/pedido 183, `fresh-*`, `final/` (fontes/documentos finais).
  - `/home/master/Documentos/Projeto Padrão/` no servidor: documentos copiados.
  - Fontes finais também em `/home/backups/atualpecas/coletor-windows-panel-20261231/final/` e `final/static/`.
- Segredo do coletor nativo: cópia estável no host em `/home/master/projetos/AtualPecas/stack/secrets/native-printer-token` (modo 600) e no container em `/run/secrets/native-printer-token` (dono 1000:1000, modo 600). **Nunca** colocar o valor em documento/log/chat.

### 2.3 Notebook / PC coletor (Windows 10, exemplo atual `DESKTOP-R7R6ECC`)
- Agente instalado em `%LOCALAPPDATA%\AtualPecas\Agente\`: `agente.ps1`, `config.json`, `station.txt`, `agente.log`, `update-agent.ps1` (temporário), `agente.new.ps1` (temporário de update).
- Inicialização automática: `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AtualPecasAgente.vbs` (executa PowerShell oculto).
- Impressora: **Bematech MP-4200 TH** via USB; no Windows atual reconhecida como:
  - **USB/Serial:** `Bematech MP-4200 TH (COM3)` — `USB\VID_0B1B&PID_0003...`, serviço `bematech-usbcom`, COM3 115200 8N1;
  - **Fila Windows (padrão):** `MP-4200 TH` — porta `Bematech_COM3:` (driver Bematech 4.0.1.36025).
- O agente **não fixa COM3**: detecta a porta COM dinamicamente pelo VID/PID/nome; em outro PC/porta COM diferente continua funcionando.

## 3. Funcionamento do agente (contrato de API)

Todos os endpoints ficam sob `https://atual.cloudhoster.app/painel-operacional/api/print-agent/native/...` e exigem `Authorization: Bearer <native-printer-token>` (o proxy administrativo encaminha Authorization apenas para os três endpoints nativos POST).

1. **`POST /native/windows`** — corpo JSON:
   ```json
   {"station":"<UUID do PC>","label":"NOME-DO-PC","agent_version":"20261231.10","diagnostics":"...","environment":"...","printers":[{"name":"...","port":"...","default":false,"offline":false,"kind":"serial","hardware_id":"..."}]}
   ```
   Resposta: `selection` (computador/impressora/revisão escolhidos), `server_time`, `agent_version` atual do servidor e, se a versão do agente for diferente, `agent_update` (script novo em gzip+base64).
   - O agente roda a cada ~4 s; envia inventário e recebe a seleção.
   - Guarda `station.txt` (UUID persistente do PC); `config.json` tem `base_url`, token e `poll_seconds`.
   - Se `selection.station == station` e `selection.mode != paused`, chama `/native/next` com `?station=<>&revision=<>`.
2. **`POST /native/next?station=...&revision=...`** — retira o próximo cupom elegível (`issued_at IS NULL`, `payload_snapshot.native_eligible=true`, pedido com checkout/validação WA4) ou um treino (`training_state=queued`). Atualiza `native_printer_heartbeat`, marca `native_state=claimed` e grava evento `coupon_print_authorized`. Retorna `null` quando não há cupom. Para estação/revisão diferente retorna 409 (sem atualizar heartbeat).
3. **`POST /native/result`** — `{ "job_id": <queue_id>, "accepted": true|false }`; grava `native_state=spooled` ou `needs_review` e `audit_events` (`native_print_spooled`/`native_print_needs_review`).
4. **`GET /printer/windows`** (admin): retorna `stations` (inventário por computador, `online`, `diagnostics`, `environment`, `agent_version`), `selection`, `tests`, `senders`.
5. **`PUT /printer/windows`** (admin + CSRF): salva a seleção (`station`, `mode`=`manual|default|paused`, `name`, `port`, `width=42`, `kind`), gera nova `revision` e valida contra o inventário recente.
6. **`GET /native/agent-installer`** (admin): gera ZIP `Agente_AtualPecas_Windows.zip` com `agente.ps1`, `config.json` (token/base URL), `instalar.ps1`, `INSTALAR.cmd`, `LEIA-ME.txt`.

### 3.1 Impressão, fallback e watchdog
- O agente monta os bytes do cupom no processo principal e executa a impressão em **processo filho** (`powershell.exe -File agente.ps1 -PrintBytes ... -PrinterKind ... -PrinterName ... -PrinterPort ... -ResultFile ...`) com espera máxima de 20 s; se estourar, mata o filho e continua vivo.
- Candidatos de impressão:
  1. alvo selecionado (serial COM ou fila Windows);
  2. fallback compatível: COM3 ↔ fila cujo nome/porta contenha `Bematech_COM3:` / `COM3`; ou, se nada selecionado, padrão do Windows e serial detectado.
- Serial usa `System.IO.Ports.SerialPort` (115200 8N1, DTR/RTS true, 3 tentativas).
- Fila Windows usa P/Invoke `winspool.drv` (`OpenPrinter`/`StartDocPrinter`/`WritePrinter` RAW) com `DOC_INFO_1` **struct**.
- Falha em todos os candidatos → `accepted=false` (`needs_review`), diagnóstico no painel; o loop continua.
- `diagnostics` e `environment` sobem no próximo `/native/windows` (portas COM, PnP, driver, fila, jobs, eventos).
- Log local no PC: `%LOCALAPPDATA%\AtualPecas\Agente\agente.log`.

### 3.2 Auto-atualização (sem ação no PC)
- Servidor: constante `AGENT_VERSION` em `print_agent.py`; script: `$script:AgentVersion` em `print-agent-windows.ps1` — **sempre iguais**.
- Quando diferem, `/native/windows` devolve `agent_update` (gzip+base64). O agente grava `agente.new.ps1`, cria `update-agent.ps1` (espera 2 s, move o novo sobre `agente.ps1`, reinicia via VBS/PowerShell) e encerra. `config.json` e `station.txt` são preservados.
- Histórico validado: `.2 → .3 → .4 → .5 → .6 → .7 → .8 → .9 → .10` sem tocar no notebook.
- Procedimento para publicar correção: editar script + subir versão nos dois lugares → copiar para o container → `docker restart` apenas do painel → health 200 → conferir `version` no painel.

## 4. Métodos de operação no painel (usuário da loja)
1. Login admin no painel (`SILVANA`), aba **Agente de impressão → Computador coletor**.
2. O painel mostra todos os computadores com agente online, cada um com:
   - **impressoras USB/Serial** detectadas (ex.: `Bematech MP-4200 TH (COM3)`);
   - **impressoras do Windows**, com a **padrão do Windows** marcada (ex.: `MP-4200 TH — Bematech_COM3:`);
   - último status (`diagnostics`).
3. Botões:
   - **Baixar agente Windows**: baixa ZIP; no PC, extrair e executar `INSTALAR.cmd` (uma vez por PC; atualiza/reinicia versão antiga se existir).
   - **Atualizar computadores**: recarrega inventário.
   - **Usar como coletor** (impressora serial/manual) ou **Usar padrão do Windows**: define o PC/impressora ativo; o anterior para de retirar cupons automaticamente.
   - **Pausar impressão**: nenhum PC retira cupons até nova escolha.
4. Trocar de computador dezenas de vezes: basta repetir o clique **Usar como coletor** no PC/impressora desejada; todos os agentes permanecem online reportando inventário e apenas o selecionado (station + revision) imprime.
5. Usuários da loja **não** executam PowerShell, não editam arquivos, não instalam certificados; somente cliques no painel e, na primeira vez em cada PC, o instalador baixado pelo botão.

## 5. Cupom — resumo completo (detalhes em `PADRAO_CUPOM_OFICIAL.md`)
- Papel 80 mm, **2 vias**: `VIA CLIENTE` e `VIA LOJA` no mesmo trabalho; corte parcial (`GS V 1`) entre vias e corte total (`GS V 0`) no fim; 3 linhas em branco antes de cada corte.
- Início de cada trabalho: `GS F9 20 31` (entra em ESC/POS) + `ESC @` (reset).
- **Codificação:**
  - resposta HTTP/JSON lida como **UTF-8 explícito** no agente (`HttpWebRequest` + `StreamReader` UTF-8);
  - texto do cupom em **CP860** e comando **`ESC t 04`** (`1B 74 04`) no início do corpo de **cada via** (a impressora inicia em CP850);
  - `ã` = `0x84` em CP860 (`Balcão`); nunca enviar UTF-8 cru para a impressora.
- **Título `ATUAL PECAS`:** 2x2 (`GS ! 0x11`), negrito (`ESC E 1`), Font A (`ESC M 0`), **5 espaços à esquerda** (`"     ATUAL PECAS\n"`, 11 chars + 10 espaços = 21 colunas 2x2 ⇒ centro exato), reset (`GS ! 0`, `ESC E 0`), **uma linha em branco** (`\n`) antes do endereço.
- **NÃO usar `ESC a` (`1B 61`)**: nesta MP-4200 TH/firmware gerou dois caracteres/quadradinhos impressos abaixo do título. Centralização do cabeçalho (endereço 2 linhas, VIA, faixa de teste, PEDIDO) é feita **por espaços** em 42 colunas; corpo à esquerda com margem de 2 espaços.
- Corpo: Font A normal, largura útil 40 colunas + 2 de margem = 42; itens `quantidade x nome` com valor alinhado à direita na mesma linha; sem contadores; nome longo quebra mantendo o valor na última linha; sem texto promocional; `TOTAL` à direita; `Vendedora`/`Pagamento`/`Tipo pedido` no fim (mapeamentos: pix→Pix, dinheiro→Dinheiro, credito→Credito, nao_informado→Pago - meio nao informado; whatsapp→Online, presencial→Balcao).
- Treino: `*** TESTE - SEM VALOR COMERCIAL ***` centralizado entre separadores, após o cabeçalho.
- **Vetor de teste (pedido 183, payload `cupom_issue_payload.json`):** **1365 bytes**, SHA-256 `d5758dce4b37b560ec73d5064fbeba27cf8c04b35f40c90f790395ae7be52ae1`; **não** contém `1B 61`; contém `1B 74 04` em cada via, `"     ATUAL PECAS\n\n"` e `Balcão` (`0x84`). Renderizador do agente validado byte a byte contra `agent_readonly.py`.

## 6. Procedimentos de recuperação de desastres

### 6.1 Painel perdeu as alterações (container recriado da imagem antiga / redeploy / servidor reiniciado)
Sintoma: tela **Computador coletor** antiga, endpoints `/native/*` retornam 404, `agent_version` não aparece.
```bash
C=atual-pecas-basic-panel-primary-1
# Backup antes
docker cp $C:/app/app/print_agent.py /tmp/print_agent.before.py 2>/dev/null || true
# Restaurar fontes do repositório/backup final (nunca de segredos)
SRC=/home/backups/atualpecas/coletor-windows-panel-20261231/final
# se o servidor não tiver o backup, copie os arquivos do repositório GitHub para $SRC
docker cp $SRC/print_agent.py $C:/app/app/print_agent.py
docker cp $SRC/windows_collector.py $C:/app/app/windows_collector.py
docker cp $SRC/static/print-agent.js $C:/app/app/static/print-agent.js
docker cp $SRC/static/print-agent-windows.ps1 $C:/app/app/static/print-agent-windows.ps1
docker exec $C chown 1000:1000 /app/app/print_agent.py /app/app/windows_collector.py /app/app/static/print-agent.js /app/app/static/print-agent-windows.ps1
# Restaurar token (se ausente)
docker cp /home/master/projetos/AtualPecas/stack/secrets/native-printer-token $C:/run/secrets/native-printer-token
docker exec $C chown 1000:1000 /run/secrets/native-printer-token
docker exec $C chmod 600 /run/secrets/native-printer-token
docker restart $C
# validar
curl -s http://127.0.0.1:8089/health   # deve retornar {"status":"ok","sessions":4}
```
Os agentes Windows reconectam em ~4 s e se auto-atualizam se a versão do script mudar. A seleção fica em `app_settings` (`wa4_windows_selection_v1`); se o banco também foi restaurado antigo, o administrador só precisa clicar **Usar como coletor** novamente.

### 6.2 Token nativo ausente / inválido (agentes recebem 401)
- Sintoma: agentes não aparecem, log local com `HTTP 401`; painel sem `stations`.
- Se a cópia do host existe: copiar para o container (comandos em 6.1). Não precisa reiniciar; o backend lê o arquivo a cada requisição.
- Se o host também perdeu o token (**rotação**):
  ```bash
  umask 077
  python3 -c 'import secrets; print(secrets.token_urlsafe(48))' > /home/master/projetos/AtualPecas/stack/secrets/native-printer-token
  ```
  copiar para `/run/secrets/native-printer-token` no container (dono 1000:1000, 600). Os agentes antigos continuarão com 401 até receberem novo `config.json`: no painel, para cada PC, clique **Baixar agente Windows**, extraia e execute `INSTALAR.cmd` uma vez (renova token e inicia); depois clique **Usar como coletor**. Nunca documentar/imprimir o valor do token.

### 6.3 PC coletor perdido/trocado ou Windows reinstalado
1. Conecte a impressora USB ao novo PC, ligue-a. Se o Windows instalar o driver Bematech e a COM3 falhar, **desligue/ligue a impressora e reconecte o USB uma vez**.
2. No painel (de qualquer navegador admin), **Agente de impressão → Computador coletor → Baixar agente Windows**.
3. No novo PC: extraia o ZIP e execute `INSTALAR.cmd` (uma vez).
4. No painel: **Atualizar computadores** → aparecerá o novo nome/PC com a impressora COM e a padrão do Windows; clique **Usar como coletor** (ou **Usar padrão do Windows**).
5. O PC antigo, se existir, para de imprimir sozinho (não é selecionado). Nada mais a instalar.

### 6.4 Agente corrompido/lento/travado no PC
- Observação: falhas de impressão não travam mais o loop (processo filho com timeout 20 s e fallback); mesmo assim, para reinstalar: execute novamente **INSTALAR.cmd** do ZIP baixado pelo painel (ele mata o processo antigo, copia arquivos e inicia).
- Alternativa manual no PC (se necessário): apagar `%LOCALAPPDATA%\AtualPecas\Agente` e o atalho `AtualPecasAgente.vbs` da pasta Iniciar; reinstalar pelo botão do painel.
- Não pedir ao usuário da loja para editar scripts: o botão + `INSTALAR.cmd` é o procedimento padrão.

### 6.5 Impressora sem imprimir / erro de dispositivo / fila presa
1. No painel, veja o **Último status** do computador (`diagnostics`/`environment`): porta COM, PnP status, driver, fila Windows, jobs.
2. No PC: verifique papel, tampa, luz de erro; **desligue a impressora, desconecte/reconecte o USB e ligue** (foi necessário uma vez após o driver Bematech ser instalado pelo Windows).
3. Se houver trabalho preso na fila do Windows: cancele a fila da impressora `MP-4200 TH` (ou reinicie o serviço de spooler, se tiver permissão).
4. O agente tenta automaticamente COM e fila Windows; após normalizar, dispare um teste pela fila (seção 9) e confirme o papel físico.
5. Se quebrou o cabo/impressora: troque o equipamento USB; o agente detecta a nova COM/driver dinamicamente; no painel **Atualizar computadores** e clique **Usar como coletor**.

### 6.6 Banco / fila / seleção
- Não há migração de schema para este subsistema; usa `app_settings` e tabelas existentes.
- Chaves relevantes: `wa4_windows_collectors_v1` (inventário por estação), `wa4_windows_inventory_v1` (legado/último), `wa4_windows_selection_v1` (computador/impressora/revisão selecionados), `native_printer_heartbeat`, `wa4_training_since_v1`, `print_agent_queue`, `print_agent_queue_events`, `audit_events`.
- Se a seleção for perdida, o administrador recompõe em 1 clique no painel; inventário é reenviado pelos agentes a cada 4 s.
- Antes de qualquer teste/manutenção de fila, fazer backup conforme seção 9; restaurar exatamente o estado ao final.

### 6.7 Regressão de layout/acentuação
- Seguir `coletor-windows-20261231/LICOES_E_PREVENCAO.md` (checklist). Conferir: leitura UTF-8, `ESC t 04` em cada via, texto CP860, **nenhum `ESC a`**, título 5 espaços + linha em branco, vetor de teste 1365 bytes/hash `d5758d...`.
- Corrigir via nova versão (subir `AGENT_VERSION` e `$script:AgentVersion`); o PC se atualiza sozinho.
- **Nunca** voltar a usar `Invoke-WebRequest.Content` sem charset no Windows PowerShell 5.1 nem `ESC a`.

### 6.8 Servidor Wyse fora / túnel público fora
- O agente precisa alcançar `https://atual.cloudhoster.app/painel-operacional` (config em `config.json`). Sem internet/túnel, os agentes não retiram cupons; a fila permanece no banco.
- Ao restabelecer o túnel/ingress, os agentes reconectam sozinhos em ~4 s; não precisam ser reinstalados.
- Se o endereço público mudar permanentemente, gerar novo instalador pelo painel (config base_url vem do servidor) ou atualizar `base_url` no `config.json` por reinstalação via botão.

## 7. Rollback completo (código do painel)
- Backup original: `/home/backups/atualpecas/coletor-windows-panel-20261231/{print_agent.py.before,windows_collector.py.before,print-agent.js.before}`.
- Procedimento:
  ```bash
  C=atual-pecas-basic-panel-primary-1
  BK=/home/backups/atualpecas/coletor-windows-panel-20261231
  docker cp $BK/print_agent.py.before $C:/app/app/print_agent.py
  docker cp $BK/windows_collector.py.before $C:/app/app/windows_collector.py
  docker cp $BK/print-agent.js.before $C:/app/app/static/print-agent.js
  docker exec $C rm -f /app/app/static/print-agent-windows.ps1 /run/secrets/native-printer-token
  docker restart $C
  curl -s http://127.0.0.1:8089/health
  ```
  Opcional: `DELETE FROM app_settings WHERE chave IN ('wa4_windows_collectors_v1','wa4_windows_selection_v1','wa4_windows_inventory_v1');` (somente depois de parar os agentes).
- Nos PCs: apagar `%LOCALAPPDATA%\AtualPecas\Agente` e `AtualPecasAgente.vbs` da pasta Iniciar.
- Agentes em PCs não são afetados por rollback do servidor até o token ser removido; remova/atualize conforme acima.

## 8. Segurança e proibições
- Isolamento absoluto: somente stack `atual-pecas-basic`; proibido prune/restart global/reboot ou tocar outras stacks.
- R-40: qualquer alteração de produção com risco exige backup, rollback, teste de aceite e autorização; em dúvida, parar e perguntar.
- Nunca expor valores de segredos (token nativo, senha do banco, HMAC do proxy, senhas de painel); documentar apenas caminhos.
- Não usar comandos ESC/POS não validados; não usar `ESC a` nesta impressora; não remover validação de token/administrador.
- Antes de reiniciar o container do painel, confirmar que não há deploy de outra stack em andamento e fazer backup dos arquivos/DB relevantes.

## 9. Protocolo de teste de aceite e restauração (usado em 31/12/2026)
1. Backup: `/home/backups/atualpecas/coletor-windows-panel-20261231/teste-impressao/` (`queue3-before.json`, `order183-metadata-before.json`, `max-queue-event-before.txt`, `max-audit-created-before.txt`).
2. Preparar teste sem alterar produção permanente:
   - `paid_print_stock_applied=true` temporário no pedido 183;
   - `payload_snapshot` nativo do pedido 183 na fila id=3;
   - aguardar o agente retirar (`/native/next`), imprimir 2 vias e confirmar (`/native/result` → `spooled`).
3. Confirmar **fisicamente** o papel (título centralizado, linha em branco, `Balcão` correto, 2 vias, cortes). `spooled` sozinho **não** confirma impressão física.
4. Restaurar: metadata do pedido 183, fila id=3 (`issued_at/by=NULL`, `payload_snapshot=NULL`, `copies=2`), apagar `print_agent_queue_events` com id > backup e `audit_events` nativos criados após o backup; conferir igualdade com backup. Manter a seleção/configuração do coletor.
5. Testar troca de coletor (com 2 PCs): clicar no outro PC/impressora, confirmar que o antigo deixa de retirar cupons (409) e o novo imprime; depois deixar o coletor desejado ativo.

## 9.1 Regra WA4 — pagamento recebido + baixa de estoque
- Mensagem válida de vendedora autorizada no WhatsApp 4 cria pedido pago, baixa estoque uma vez e prepara cupom automaticamente (ver `REGRA_WA4_PAGO_ESTOQUE.md`).
- Trigger `public.wa4_guard_payment()` atualizado (SQL em `coletor-windows-20261231/wa4_guard_payment_trusted_seller.sql`); backup da função em `/home/backups/atualpecas/wa4-auto-paid-20261231/wa4_guard_payment.before.sql`; backup `print_agent.py.before` e `tables.sql` no mesmo diretório.
- Se o banco for restaurado de dump antigo, reaplicar `print_agent.py` atual (repo) e o SQL do trigger; testar em transação com rollback antes de liberar.

## 10. Histórico de versões do agente (31/12/2026)
- `.2` — primeira versão nativa com inventário/auto-update; corrigido JSON aninhado (422).
- `.3` — impressão em processo filho isolado com timeout + stderr + espião de ambiente.
- `.4` — corrigido `DOC_INFO_1` (struct) para fila Windows (AccessViolation).
- `.5` — ambiente/diagnóstico (PnP/driver/fila/jobs/eventos) no painel.
- `.6` — `ESC t 04` (CP860) antes do corpo de cada via.
- `.7` — leitura UTF-8 explícita das respostas JSON no PowerShell 5.1.
- `.8` — cabeçalho centralizado (tentativa com `ESC a`) / instabilidade observada.
- `.9` — título centralizado por 5 espaços + linha em branco; `ESC a` ainda presente no cabeçalho → gerou dois quadradinhos.
- `.10` — remoção total de `ESC a`; todo o cabeçalho centralizado por espaços em 42 colunas; título 2x2 com 5 espaços + linha em branco; acentuação UTF-8+CP860 validada; **1365 bytes / SHA-256 `d5758dce4b37b560ec73d5064fbeba27cf8c04b35f40c90f790395ae7be52ae1`**.
- `.11`/`.12` — correções de fila/parser/admin 666 e polling rápido.
- `.13` — busca de impressoras de rede TCP 9100 e impressão direta TCP 9100.
- `.14` — cadastro manual de IP:porta no painel e sincronização com o agente.
- **`.15` (atual)** — **Testar impressão** por impressora, alerta de coletor offline, polling adaptativo (2/4/8/15 s; coletor ativo 2 s), diagnóstico de pré-requisitos (Windows/PowerShell, Spooler, pasta temporária, USB/driver, fila, rede/IP). Layout do cupom permanece 1365 bytes/`d5758dce…`. Ver `MELHORIAS_PREVENTIVAS_20270101.md`.
- Cancelamento de pedidos: protegido pela senha do Financeiro (v20261231.15, `main.py`/`orders-panel.js`); ver `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md` e backup `/home/backups/atualpecas/order-cancel-finance-20270101/`.

## 11. Contatos de emergência / onde olhar primeiro
- Status painel: `GET http://127.0.0.1:8089/health` (no servidor) ou `https://atual.cloudhoster.app/painel-operacional/`.
- Diagnóstico do coletor: painel → **Agente de impressão → Computador coletor** (`Último status`, **Diagnóstico de pré-requisitos** e **Ambiente técnico** por computador) e `app_settings.wa4_windows_collectors_v1`.
- Teste de impressão: botão **Testar impressão** no cartão de cada impressora física (cupom TESTE 2 vias sem pedido/estoque); estado em `app_settings.wa4_windows_test_print_v1`.
- Log do agente no PC: `%LOCALAPPDATA%\AtualPecas\Agente\agente.log`.
- Logs do painel: `docker logs --since 10m atual-pecas-basic-panel-primary-1`.
- Backups: `/home/backups/atualpecas/coletor-windows-panel-20261231/`.
- Repositório GitHub: `AcibAbbade/AtualPecas` — `RECUPERACAO_DESASTRES_IMPRESSAO_WINDOWS.md`, `PADRAO_CUPOM_OFICIAL.md`, `coletor-windows-20261231/`.
