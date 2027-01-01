# Coletor Windows — Deploy, operação e rollback (v20261231.15)

## Arquitetura
- Agente PowerShell instalado em cada PC Windows candidato em `%LOCALAPPDATA%\AtualPecas\Agente` (agente.ps1, config.json, station.txt).
- Inicialização automática por `AtualPecasAgente.vbs` na pasta Inicializar do usuário.
- O agente fala com o painel por HTTPS (`https://atual.cloudhoster.app/painel-operacional/api/print-agent/native/*`) usando `Authorization: Bearer <native-printer-token>`.
- Endpoints nativos usados: `POST /native/windows` (inventário + seleção + auto-atualização), `POST /native/next` (retirada do cupom), `POST /native/result` (confirmação).
- No painel: **Agente de impressão → Computador coletor** lista os computadores/agentes online, impressoras USB/Serial e filas do Windows (marcando a **padrão do Windows**), com botões:
  - **Baixar agente Windows** (ZIP com INSTALAR.cmd; instala/atualiza uma vez),
  - **Atualizar computadores**,
  - **Usar como coletor** / **Usar padrão do Windows** (define o computador/impressora ativo),
  - **Testar impressão** (cupom TESTE em 2 vias, sem pedido/estoque, somente na impressora escolhida),
  - **Pausar impressão**.
- Trocar de computador coletor = clicar no botão do novo computador/impressora no painel. O agente antigo continua reportando inventário, mas para de retirar cupons porque a estação selecionada/revisão não confere (`/native/next` retorna 409); o novo assume imediatamente.
- O agente imprime em processo filho isolado com tempo limite (20 s); candidatos: impressora selecionada e fallback automático entre **COM serial** e **fila do Windows** (ex.: COM3 ↔ MP-4200 TH / Bematech_COM3:). Em falha registra diagnóstico e envia `accepted=false` (needs_review).
- Auto-atualização: o servidor (constante `AGENT_VERSION` em `print_agent.py`) envia o novo `print-agent-windows.ps1` comprimido na resposta de `/native/windows` quando a versão do agente difere; o agente grava `agente.new.ps1`, agenda a troca e reinicia sozinho. **Nunca exige script manual no PC para correções futuras.**

## Arquivos alterados no painel (stack atual-pecas-basic)
- `/app/app/print_agent.py` (endpoints nativos, versão do agente, installer ZIP, heartbeat/ready)
- `/app/app/windows_collector.py` (inventário multi-computador, seleção/validação, campos kind/default/agent_version/diagnostics/environment)
- `/app/app/static/print-agent.js` (tela Computador coletor com lista de PCs/impressoras e botões)
- `/app/app/static/print-agent-windows.ps1` (agente Windows, template do instalador)

Cópias versionadas neste diretório: `print_agent.py`, `windows_collector.py`, `static/print-agent.js`, `static/print-agent-windows.ps1`.

## Segredo do coletor nativo
- Caminho no container: `/run/secrets/native-printer-token` (dono 1000:1000, modo 600).
- Cópia estável no host: `/home/master/projetos/AtualPecas/stack/secrets/native-printer-token`.
- **Nunca** documentar/imprimir o valor.
- Se o container do painel for recriado, o arquivo `/run/secrets/native-printer-token` deve ser recriado a partir da cópia do host (o container atual não tem mount para ele):
  ```bash
  docker cp /home/master/projetos/AtualPecas/stack/secrets/native-printer-token atual-pecas-basic-panel-primary-1:/run/secrets/native-printer-token
  docker exec atual-pecas-basic-panel-primary-1 chown 1000:1000 /run/secrets/native-printer-token
  docker exec atual-pecas-basic-panel-primary-1 chmod 600 /run/secrets/native-printer-token
  ```
- Token nativo é necessário para `/native/*`; o proxy administrativo encaminha `Authorization: Bearer` somente para os três endpoints nativos POST.

## Backup e rollback
- Backup original (antes de qualquer alteração): `/home/backups/atualpecas/coletor-windows-panel-20261231/` (`print_agent.py.before`, `windows_collector.py.before`, `print-agent.js.before`, `app_settings-before.jsonl`, `queue3-before.json`, `order183-metadata-before.json`, `max-event-id-before.txt`).
- Versão intermediária `.2`: `/home/backups/atualpecas/coletor-windows-panel-20261231/v2-prev/`.
- Rollback do painel (restaura código original e reinicia apenas o container do painel):
  ```bash
  C=atual-pecas-basic-panel-primary-1
  BK=/home/backups/atualpecas/coletor-windows-panel-20261231
  docker cp $BK/print_agent.py.before $C:/app/app/print_agent.py
  docker cp $BK/windows_collector.py.before $C:/app/app/windows_collector.py
  docker cp $BK/print-agent.js.before $C:/app/app/static/print-agent.js
  docker exec $C rm -f /app/app/static/print-agent-windows.ps1 /run/secrets/native-printer-token
  docker restart $C
  ```
  Opcionalmente apagar as chaves novas em `app_settings`: `wa4_windows_collectors_v1`, `wa4_windows_selection_v1`, `wa4_windows_inventory_v1` (somente após parar os agentes).
- Rollback nos PCs: apagar `%LOCALAPPDATA%\AtualPecas\Agente` e o arquivo `AtualPecasAgente.vbs` em `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`.

## Deploy de nova versão do agente (sem tocar nos PCs)
1. Editar `static/print-agent-windows.ps1` e incrementar `$script:AgentVersion`.
2. Incrementar `AGENT_VERSION` em `print_agent.py` para o mesmo valor.
3. Copiar os dois arquivos para o container do painel e reiniciar apenas o painel (com backup prévio e health check).
4. Os agentes recebem atualização no próximo ciclo de `/native/windows` e reiniciam sozinhos; `station.txt` e `config.json` são preservados.

## Testes realizados em 31/12/2026
- Fila id=3 / pedido 183: retirada automática via `/native/next`, impressão em 2 vias confirmada fisicamente pelo proprietário:
  - via **COM3 serial** (Bematech MP-4200 TH, 115200 8N1);
  - via **impressora padrão do Windows** (`MP-4200 TH`, porta `Bematech_COM3:`) — botão/estado `mode=default`.
- Após cada teste, banco restaurado (metadata do pedido 183, fila id=3, eventos > 175, audit events nativos) e conferido; seleção/cadastro do coletor preservados.
- Auto-atualização testada de `.2 → .3 → .4 → .5 → .6 → .7 → .8 → .9 → .10 → .11 → .12 → .14 → .15` sem ação no notebook.
- Observação: após o Windows instalar o driver Bematech (`bematech-usbcom`), foi necessário um ciclo de energia/reconexão USB uma vez para o dispositivo voltar a responder; o agente tem fallback COM ↔ fila do Windows e diagnóstico no painel.

## Diagnóstico exibido no painel
- `diagnostics`: último resultado de impressão/erro (`OK: cupom ... impresso em ...` ou `ERRO impressao...`).
- `environment`: relatório coletado pelo agente (portas COM, PnP, driver, fila Windows, jobs, eventos).


## Rede/IP (v20261231.14)
- Ver `IMPRESSORAS_REDE_IP.md`: busca TCP 9100 no agente (`wa4_windows_scan_request_v1`) + cadastro manual (`wa4_windows_manual_network_printers_v1`), impressão TCP 9100 (sem fallback para outra impressora), backup `/home/backups/atualpecas/network-manual-ip-20270101/`.

## Melhorias preventivas (v20261231.15)
- Ver `MELHORIAS_PREVENTIVAS_20270101.md`: botão **Testar impressão** (`POST /printer/windows/test-print`, `wa4_windows_test_print_v1`), alerta destacado de coletor offline, polling adaptativo (`poll_seconds` 2/4/8/15 s; coletor ativo 2 s), diagnóstico de pré-requisitos (SYS/SPOOLER/TEMP no ambiente + checks no backend/UI).
- Backup: `/home/backups/atualpecas/preventive-20270101/`.
- Rollback: restaurar `print_agent.py.before`, `windows_collector.py.before`, `static/print-agent.js.before` e `static/print-agent-windows.ps1.before` do backup no container do painel, `chown 1000:1000` e reiniciar somente `atual-pecas-basic-panel-primary-1`; opcionalmente remover `wa4_windows_test_print_v1` de `app_settings`. Manter versão correspondente em `AGENT_VERSION`/`$script:AgentVersion`.

## Cancelamento de pedidos com senha do Financeiro (v20261231.15)
- Ver `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md`: `PATCH /api/orders/{id}/status` com `status='cancelado'` exige `finance_password` (hash/senha do Financeiro, bloqueio de 5 tentativas/15 min, auditoria `order_cancelled_with_finance_password`).
- Arquivos: `/app/app/main.py` e `/app/app/static/orders-panel.js`; patch versionado neste diretório em `panel_order_cancel_finance.patch`.
- Backup/rollback: `/home/backups/atualpecas/order-cancel-finance-20270101/` (`main.py.before`, `orders-panel.js.before`); copiar os `.before` ao container, `chown 1000:1000` e reiniciar somente o painel.

## Acentuação (v20261231.7)
- Cada via envia `ESC t 04` (seleciona CP860 — Portuguese) antes do corpo e codifica o texto em CP860. A impressora inicia em CP850; sem o comando, `Balcão`/`ã`/`ç` saem trocados.
- O agente lê a resposta JSON como UTF-8 explícito (`HttpWebRequest` + `StreamReader` UTF-8) e envia JSON em UTF-8; sem isso o PowerShell 5.1 pode gerar mojibake antes de imprimir.
- Ver checklist completo em `LICOES_E_PREVENCAO.md`.


## Cabeçalho centralizado (v20261231.14)
- Título usa 5 espaços em 2x2 + linha em branco (v20261231.14); endereço, VIA, faixa de teste e PEDIDO centralizados por espaços em 42 colunas; corpo à esquerda com margem de 2 espaços. **Não usar `ESC a`** (gerou dois quadradinhos nesta MP-4200 TH).
- Vetor de teste do pedido 183: 1337 bytes, SHA-256 `f0bb87bc892c2cab37e71a83669c1ab5e66996bc3b1e1a84a58674997ac8854a`.
- Auto-atualização completa validada: `.2 → .3 → .4 → .5 → .6 → .7 → .8 → .9 → .10 → .11 → .12`.
