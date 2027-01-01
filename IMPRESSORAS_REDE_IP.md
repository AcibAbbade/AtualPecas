# Impressoras de Rede (IP / TCP 9100) — suporte, busca e cadastro manual

**Data:** 01/01/2027  
**Versão do agente:** `20261231.15`  
**Escopo:** impressoras térmicas conectadas por cabo de rede/IP, descoberta pelo agente Windows, cadastro manual no painel e impressão direta ESC/POS TCP 9100.

## 1. Arquitetura e limitação do container
- O **painel roda no container** `atual-pecas-basic-panel-primary-1` na rede Docker `atual-pecas-basic_recovery` (`172.18.0.5`), **sem rota** para a LAN (`192.168.0.31` retorna rede inalcançável). O mesmo vale para o admin (`172.18.0.7`). Portanto, o container do painel **não varre a LAN diretamente**.
- Quem executa a busca e imprime é o **agente Windows no computador coletor/candidato**, que está na rede local/Wi-Fi.
- O **servidor/Ubuntu** (rede `192.168.0.0/24`) alcança a impressora; a descoberta inicial de verificação encontrou:
  - **Elgin i9** — IP **192.168.0.31**, porta **TCP 9100** aberta, WebConfig HTTP 80, MAC `FC:0F:E7:58:D5:57`.

## 2. Busca automática pelo agente (botão no painel)
- Botão **Buscar impressoras de rede** (aba Computador coletor → seção **Impressoras de rede (IP / cabo)**) chama `POST /api/print-agent/printer/windows/scan-network` (somente admin).
- O painel grava a solicitação em `app_settings.wa4_windows_scan_request_v1`; a resposta de `/native/windows` leva `scan_request` ao agente.
- O agente v20261231.15 executa a varredura em **processo filho isolado** (timeout 30 s):
  - pega sub-redes IPv4 privadas das interfaces com rota padrão (fallback WMI/adaptação física);
  - limita a no máximo 2 blocos `/24` (até 510 hosts), exclui o próprio IP;
  - testa **somente TCP 9100** (timeout 220 ms, 64 conexões paralelas, sem enviar dados de impressão);
  - grava `network_printers.json` e reporta cada IP como `kind="network"` (`Impressora de rede <IP>`, porta `<IP>:9100`).
- Requisição de varredura **já enfileirada** em 01/01/2027 02:29 UTC; será executada quando o notebook reconectar/auto-atualizar.

## 3. Cadastro manual de IP no painel (para outra sub-rede)
- Nova seção **Impressoras de rede (IP / cabo)** no painel:
  - campo **IP:porta** (ex.: `192.168.0.31:9100`; porta padrão 9100);
  - campo **Nome (opcional)** (ex.: `Elgin i9`);
  - botão **Adicionar IP**; lista das impressoras IP cadastradas com botão **Remover**.
- Endpoints (somente admin + CSRF):
  - `POST /api/print-agent/printer/windows/network-printers` — corpo `{host, port, label}`; valida **IPv4 privado** (rejeita público, loopback, link-local, multicast, inválido), porta 1–65535, duplicidade (409), limite 30.
  - `DELETE /api/print-agent/printer/windows/network-printers?host=...&port=...` — remove; **bloqueia (409)** se a impressora IP estiver em uso pelo coletor ativo (selection kind=network e mesmo host:porta), exigindo trocar/pausar antes.
  - `GET /api/print-agent/printer/windows` retorna `manual_network_printers`.
  - `/native/windows` envia `manual_network_printers` ao agente; o agente v20261231.15 guarda em `manual_network_printers.json` e mescla com as impressoras detectadas (cache local), sem precisar rodar varredura.
- A impressora cadastrada aparece na lista do computador coletor quando o agente atualizar (precisa conseguir alcançar o IP pela rede dele).
- **Elgin i9 `192.168.0.31:9100` já cadastrada** via painel (nome `Elgin i9`).

## 4. Impressão direta por rede
- Na seleção do coletor, a impressora de rede aparece como **Rede / IP (TCP 9100)** e o botão **Usar esta impressora** grava `kind="network"`, `port="IP:porta"` (modo manual).
- O agente imprime os mesmos bytes ESC/POS oficiais (2 vias, CP860, cortes, layout aprovado) em **processo filho isolado** via `TcpClient` TCP 9100, timeout de conexão 5 s, `Write` + `Flush` + espera 0,5 s.
- **Sem fallback automático para outra impressora** quando o alvo é rede (evita imprimir em lugar errado); falha gera `needs_review` e diagnóstico no painel.
- Portas 515/631/161 não são usadas pela impressão direta; impressoras instaladas no Windows (WSD/IPP/TCP) continuam aparecendo como filas Windows e podem ser escolhidas pelo botão **Usar padrão do Windows**/impressora.

## 5. Lógica e disposição dos botões/funcionalidades (revisão)
Aba **Computador coletor**:
1. **Status** do coletor ativo (ou impressão pausada) em destaque.
2. **Barra principal:** `Baixar agente Windows`, `Atualizar computadores`, `Pausar impressão`.
3. **Lista de computadores** com cartões (online/offline, coletor ativo/pausado, impressoras USB/Serial, Windows e Rede/IP; botão de uso por impressora).
4. **Impressoras de rede (IP / cabo)** (recolhível): `Buscar impressoras de rede` + formulário `IP:porta`/`Nome` + `Adicionar IP` + lista com `Remover`.
5. **Como adicionar outro computador** (passo a passo).
6. **Testes de impressão (WhatsApp)** (admin 666 fora da lista de teste; explica fluxo real cancelável).
Aba **Fila e cupons:** filtros `Pedidos e cupons` / `Em conferência` / `Tudo`; pedidos com status automático (`spooled`, `claimed`, `needs_review`, aguardando, cancelado) e `Cancelar teste (estornar estoque)` para admin 666.
Aba **Armazenamento:** medidas e retenção.
- Removidos: aba WhatsApp 4, pareamento/QR/desconectar/sync manual, gerenciador de remetentes, impressão legada pelo navegador.
- `AGENT_VERSION` = `20261231.15` no servidor e `$script:AgentVersion = '20261231.15'` no agente (compatíveis; sem loop de atualização).

## 6. Testes realizados
- Rede/descoberta manual: TCP 9100 aberto em `192.168.0.31`; HTTP 80 respondeu `Ethernet WebConfig Ver.1.00` / `General Information: Interface Card Model Name i9`, MAC `FC:0F:E7:58:D5:57`.
- Container do painel/admin: conexão a `192.168.0.31:9100` retorna rede inalcançável (por isso a busca roda no agente).
- Backend: `POST network-printers` para `192.168.0.31:9100` → **200**; IP público `8.8.8.8` → **422**; duplicado → **409**; adicionar/remover temporário `192.168.0.250` → **200**; `GET /printer/windows` retorna `manual_network_printers` com Elgin i9.
- Frontend: `node --check` OK; JS servido contém `Impressoras de rede (IP / cabo)`, `data-manual-ip-form`, `Adicionar IP`, `Buscar impressoras de rede`, `data-remove-manual`, `data-collector-scan`.
- Agente: parse PowerShell OK; renderizador do cupom continua **1365 bytes / SHA-256 `d5758dce…`** (inalterado).
- **Pendente de aceite físico/final:** notebook está offline desde ~00:10 UTC; quando conectar, auto-atualiza para `20261231.15`, executa a varredura enfileirada e reporta a Elgin i9/manual; então selecionar no painel e validar impressão TCP 9100 (2 vias).

## 7. Backup e rollback
- Backup código pré-alteração de rede: `/home/backups/atualpecas/network-scan-20261231/`.
- Backup pré-cadastro manual: `/home/backups/atualpecas/network-manual-ip-20270101/` (`print_agent.py.before`, `windows_collector.py.before`, `print-agent.js.before`, `print-agent-windows.ps1.before`, `app_settings-wa4-before.jsonl`).
- Rollback de código: copiar os `.before` para o container do painel e reiniciar; opcionalmente remover `wa4_windows_scan_request_v1` e `wa4_windows_manual_network_printers_v1` de `app_settings`. Agentes Windows revertem por auto-atualização para versão anterior (ou instalação do ZIP se necessário).
- Nenhuma outra stack/container do Wyse foi tocada; somente stack `atual-pecas-basic`.

## 8. Evolução v20261231.15 (01/01/2027)
- A v20261231.15 mantém a busca TCP 9100, o cadastro manual e a impressão direta por rede, e acrescenta **Testar impressão** por impressora, alerta destacado de coletor offline, polling adaptativo e diagnóstico de pré-requisitos do PC. Ver `MELHORIAS_PREVENTIVAS_20270101.md`.
- O layout oficial do cupom continua inalterado (2 vias, CP860, `ESC t 04`, sem `ESC a`).
- O notebook ainda estava offline na publicação; o aceite físico da Elgin i9 por rede continua pendente da reconexão/auto-atualização do agente.
