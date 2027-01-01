# Documentação Completa — Impressão do Coletor WhatsApp 4

**Data:** 31/12/2026  
**Projeto:** Atual Peças (`atual-pecas-basic`)  
**Escopo:** subsistema de coleta WA4, fila de impressão, agente local Ubuntu, app Windows (planejado), padrão do cupom e regras operacionais.

> Ver também: `PADRAO_CUPOM_OFICIAL.md` (layout e comandos do cupom), `ESPEC_WIN_APP.md` (app Windows), `INFRA_COLETOR_IMPRESSAO.md` (ambiente), `COMPROMISSO_IMPRESSAO_USB.md` (regras de isolamento), `ESTADO_FUNCIONAL_BOT_20261231.md` (bot-api).

---

## 1. Visão geral da arquitetura

```
Vendedora envia pedido no WhatsApp 4 (sessão WAHA atual-04, Isabela 5512991350730)
        │
        ▼
WAHA (Docker, host 192.168.0.152) — sessão atual-04 WORKING
        │  (coletor do painel consulta WAHA via API a cada ~30s)
        ▼
Painel operacional (container atual-pecas-basic-panel-primary-1)
  • print_agent.py: sincroniza mensagens autorizadas → print_agent_queue
  • classifica: pedido reconhecido (parse_text_order) ou pendência (wa4_review)
  • registro automático do pedido quando o remetente e o formato são válidos
  • prepara snapshot do cupom (payload_snapshot) quando o pedido é vinculado
        │
        ▼
Agente de impressão no computador que tem a impressora (USB ou rede/IP)
  • Ubuntu master-A320 (teste atual): leitura fila/API + gravação direta ESC/POS /dev/ttyACM0
  • Windows 10 da loja (planejado): app tray, ESC/POS via fila Windows ou TCP/IP:9100
        │
        ▼
Cupom 80 mm, 2 vias (CLIENTE e LOJA), corte parcial entre vias e corte total no fim
```

O **servidor Wyse (`wyse1`, 192.168.0.152)** é o servidor de todos os sistemas (Atual Peças + ponto7 + servmil + abbade + logcol + portainer) — **nunca tocar em outras stacks**. O Wyse **não tem impressora física**; ele só hospeda o painel, banco, bots e WAHA.

---

## 2. Coletor WhatsApp 4 (WA4)

- **Sessão dedicada:** `atual-04` — WhatsApp 4 (Isabela), número receptor `5512991350730`.
- **Configuração no banco (`app_settings`):**
  - `print_agent_receiver` = `5512991350730`
  - `print_agent_settings` = `{copies: 2, senders: [6 números], include_bot_numbers: true, retention_days: 365}`
- **Webhook WAHA:** sessão `atual-04` sem webhook (config `{}`); a coleta é feita por **polling** do painel (`print_agent.synchronize_messages`). O bot-api não precisa da sessão atual-04.
- **Tabelas principais:**
  - `print_agent_queue` — mensagens recebidas/pedidos/cupons (`id`, `message_id`, `sender`, `message_text`, `suggested_order_number`, `order_id`, `sale_origin`, `linked_by`, `issued_by`, `issued_at`, `payload_snapshot`, `copies`, `message_occurred_at`, `wa4_intake`, `wa4_review`, `wa4_key_hash`)
  - `print_agent_queue_events` — auditoria (`order_linked`, `coupon_prepared`, `coupon_print_authorized`, `coupon_reprinted`, `print_dialog_closed`, `wa4_review`, etc.)
  - `print_agent_printer_lease` — designação do computador coletor + posse (lease) exclusiva
  - `print_agent_receiver_sync_state` — cursor de sincronização por remetente
  - `wa4_windows_inventory_v1` / `wa4_windows_selection_v1` (app_settings) — inventário/seleção de impressora Windows (agente nativo)
- **Estado atual (31/12/2026):** 47 recebidas; 44 sem vínculo; 3 vinculadas; 0 cupons preparados; 42 itens em `wa4_review` (“Conferir lista”).
- **Remetentes autorizados:** lista manual de 6 números + opção `include_bot_numbers` (inclui canais 1–3).
- **Destinatário de teste:** `5512988974666` (regra do proprietário: tratado como número de teste) e `5512991151732`.
- **Separação de itens em mensagem WA4:** separador `;` (mantido).

### Fluxo de sincronização (print_agent.py)
1. `discover()` lê WAHA `/api/sessions` e confirma que a sessão `atual-04` está WORKING com o número receptor configurado.
2. Consulta páginas de mensagens dos remetentes autorizados via WAHA API (`/api/atual-04/chats/{sender}@c.us/messages`), resolve `@lid` via `/api/atual-04/lids/...`.
3. Deduplica por `message_id` e hash; mensagens com mídia entram como `[Mensagem com mídia/anexo; conferir no WhatsApp]`.
4. Pedidos reconhecidos podem ser registrados automaticamente (`_register_text_order`, `automatic=True`) quando as verificações de identidade/segurança passam; caso contrário ficam em `wa4_review`.
5. Itens fora do formato ou sem vínculo ficam para revisão no painel (aba **Pedidos e cupons**).

---

## 3. Designação do computador coletor e troca de computador

- **Mecanismo:** tabela singleton `print_agent_printer_lease`:
  - `designated_device_id` + `designated_owner_label` → computador oficialmente designado como servidor de impressão.
  - `device_id`, `owner_label`, `token_hash`, `acquired_at`, `lease_until` → posse ativa temporária (lease 180 s, heartbeat renova).
- **API do painel (admin):**
  - `GET /api/print-agent/printer/status`
  - `POST /api/print-agent/printer/designate` (fixar primeiro computador)
  - `POST /api/print-agent/printer/reassign` (transferir para outro computador; revoga lease anterior)
  - `POST /api/print-agent/printer/claim` (pega a posse; retorna token)
  - `POST /api/print-agent/printer/heartbeat` (renova lease 180 s)
  - `POST /api/print-agent/printer/release` (libera posse)
- **Como o sistema sabe qual é o servidor:** cada computador/agente tem um `device_id` persistente; o admin escolhe o computador no painel; só o designado com lease válido pode emitir/imprimir. Troca de computador = selecionar o novo computador no painel (1 clique); o antigo perde a designação/posse automaticamente.
- **Estado atual:** designado `servidorlink` (`1eac42e3-f7f7-4bf8-93f7-8839dde1c254`), sem lease ativo; inventário Windows vazio/offline.
- **API nativa (agente Windows):** `/api/print-agent/native/windows`, `/native/next` e `/native/result` exigem Bearer do arquivo `/run/secrets/native-printer-token` (habilitado em 31/12/2026; cópia no host em `/home/master/projetos/AtualPecas/stack/secrets/native-printer-token`). O agente Windows usa essa via; o caminho lease/issue/printed ficou como legado/teste.

---

## 4. Agente local de impressão (Ubuntu master-A320 — teste atual)

**Máquina:** `master-A320` (Ubuntu 26.04, IP 192.168.0.100), com a impressora USB conectada.
**Impressora:** Bematech MP-4200 TH — USB `0b1b:0003`, `/dev/ttyACM0`, 115200 8N1.
**CUPS:** fila `Bematech4200` existe, mas o backend é bloqueado pelo **AppArmor** (`profile="/usr/sbin/cupsd"` nega `/dev/ttyACM0`). Solução: gravação direta serial ESC/POS.

### Arquivos (isolados)
Diretório: `/home/master/atual-pecas-print-agent-20261231/`

| Arquivo | Função |
|---|---|
| `PADRAO_CUPOM_OFICIAL.md` | Padrão oficial do layout (fonte de verdade) |
| `agent_readonly.py` | Login painel, **GET** fila WA4, renderiza/print cupom; funções reutilizáveis `render_coupon`, `montar_bytes`, `enviar_direto`; `--dry-run` gera binário sem imprimir |
| `agent_order_readonly.py` | **GET** de um pedido real (`/api/orders/{uuid}`) e imprime cupom (somente leitura) |
| `agent_auto.py` | Agente automático (loop): modo padrão **DRY-RUN** (só GET); `--execute` opera com lease/issue/printed; `--designate` só com autorização expressa |
| `device.json` | Identidade persistente do computador (`device_id` + rótulo) para o agente |
| `test_print.py` | Cupom de teste fixo 2 vias |
| `test_*.py` | Scripts de calibração/testes (largura, margem, corte, título, formato) |
| `cupom_*.bin` | Últimos arquivos ESC/POS gerados |
| `NOTES.md`, `ROLLBACK.md` | Histórico técnico e como desfazer |
| `ROLLBACK.md` | `rm -rf` da pasta; nada instalado no sistema |

### Execução de teste (sem alterar servidor/banco)
```bash
# cupom de treino da fila (somente leitura)
PANEL_BASE_URL=http://192.168.0.152:8089 PANEL_USER=SILVANA PANEL_PASS=SILVANA \
  python3 /home/master/atual-pecas-print-agent-20261231/agent_readonly.py

# cupom de pedido real (GET)
PANEL_USER=SILVANA PANEL_PASS=SILVANA \
  python3 /home/master/atual-pecas-print-agent-20261231/agent_order_readonly.py <order_uuid>

# só gerar arquivo, sem imprimir
... --dry-run
```
- Senha não fica salva em arquivo (passada por variável de ambiente).
- **Logs/efeitos:** apenas sessão normal de login no painel + requisição GET (logs de acesso); nenhum INSERT/UPDATE/DELETE no banco.
- **Rollback:** `rm -rf /home/master/atual-pecas-print-agent-20261231` (não há serviço/systemd/CUPS alterado).

---

## 5. Padrão do cupom (resumo)

Documento completo e comandos: **`PADRAO_CUPOM_OFICIAL.md`**. Resumo:
- Impressora 80 mm, 2 vias (VIA CLIENTE / VIA LOJA).
- Modo ESC/POS: `GS F9 20 31` + `ESC @`.
- Título **ATUAL PECAS**: Font A clássica, negrito (`ESC E 1`), 2x2 (`GS ! 0x11`), centralizado (`ESC a 1`), primeira linha.
- Corpo: Font A normal (“fonte comercial clássica”), 40 colunas + 2 espaços margem = 42; valores alinhados à direita; item e valor sempre na mesma linha (nunca quebrar o valor); nome longo quebra mantendo o valor na última linha.
- Estrutura: título → endereço (2 linhas) → VIA → separador → PEDIDO/Data/Cliente → separador → ITENS → separador → TOTAL → separador → Vendedora/Pagamento/Tipo pedido → 3 linhas em branco → corte.
- Cortes: `GS V 1` parcial entre vias (ponto unido) e `GS V 0` total no final.
- **Não imprimir texto promocional** no cupom (somente nas respostas do bot).
- **Sem contadores** nos itens (sem “1.”, “2.”).
- Treino: faixa `*** TESTE - SEM VALOR COMERCIAL ***` entre endereço e PEDIDO.
- Mapeamentos: pagamento (`pix`→Pix, `dinheiro`→Dinheiro, `credito`→Credito, `nao_informado`→Pago - meio nao informado, vazio→A confirmar); origem (`whatsapp`→Online, `presencial`→Balcao).

---

## 6. App Windows (loja) — planejado

Ver `ESPEC_WIN_APP.md` (especificação v1.0). Resumo:
- Windows 10/11 x64, `.exe` autocontido (.NET 8), bandeja, início automático, login admin do painel (nunca salva senha; token do dispositivo protegido pelo Windows).
- Suporta impressora **USB (fila Windows)** e **Rede/IP (TCP 9100)**, largura 80 mm, 2 vias.
- Heartbeat 180 s, posse exclusiva (lease), polling de cupons (`/api/print-agent/native/next`), impressão silenciosa ESC/POS, confirmação (`/native/result`).
- Deve reproduzir exatamente o padrão do cupom (`PADRAO_CUPOM_OFICIAL.md`).
- Conexão com o servidor na loja: por rede local (`http://<ip-servidor>:8089`) ou pelo túnel `https://atual.cloudhoster.app/painel-operacional/` quando o Wyse estiver remoto.

---

## 7. Regras e proibições (resumo operacional)

1. **Isolamento absoluto** (D-007/R-29/R-34–R-37): mexer **somente** na stack `atual-pecas-basic`; proibido tocar em `ponto7`, `servmil`, `abbade`, `logcol`, `portainer` (o Wyse é compartilhado).
2. **R-40 / `REGRA_PROIBICAO_ALTERACOES_RISCO.md`**: proibido alterar módulos/versões/human gate sem conferir compatibilidade e testar; proibido recriar container de produção sem backup + rollback + teste de aceite + autorização; proibido montar diretório de volume Docker como bind de arquivo; em dúvida, **parar e perguntar**.
3. **R-16/R-18**: operação em produção só com autorização do proprietário; backup e rollback compreendidos; smoke tests.
4. **R-15/R-32/R-35**: versionar tudo no Git/GitHub com commits semânticos e repositório reconciliado.
5. **R-11**: nunca expor segredos; documentar apenas o caminho (ex.: `/home/master/projetos/AtualPecas/stack/secrets/db-password`).
6. **Cupom**: não incluir texto promocional; não usar comandos ESC/POS não validados; não alterar CUPS/AppArmor/servidor para imprimir; item+valor sempre na mesma linha; 80 mm; 2 vias; cortes parcial/total.
7. **Testes de impressão** somente com item de treino ou leitura (GET) de pedido, nunca gravando no banco/fila sem backup/restauração e autorização.
8. **Envio de mensagens** de teste somente para remetente de teste; nunca disparar mensagens a clientes reais.

---

> Recuperação de desastres: ver `RECUPERACAO_DESASTRES_IMPRESSAO_WINDOWS.md`. Regra de pagamento/estoque WA4: ver `REGRA_WA4_PAGO_ESTOQUE.md`.

## 7.0 Interface do agente de impressão (31/12/2026)
- Tela **Agente de impressão** com 3 abas: **Computador coletor**, **Fila e cupons**, **Armazenamento**. A antiga aba **WhatsApp 4** foi removida (pedidos já aparecem na tela de Pedidos).
- **Fila e cupons** (filtro **Pedidos e cupons**) mostra o status automático do coletor (aguardando, em impressão, impresso 2 vias, falha, cancelado); o botão legado de impressão pelo navegador foi removido da fila. Pedidos do admin 666 têm **Cancelar teste (estornar estoque)**.
- Auditoria completa: `AUDITORIA_COLETOR_WA4_20261231.md`. Impressoras de rede/IP: `IMPRESSORAS_REDE_IP.md` (busca TCP 9100 pelo agente + cadastro manual IP no painel + impressão direta; Elgin i9 192.168.0.31:9100 cadastrada). Reformulação da tela: `UI_AGENTE_IMPRESSAO_REFORMULADA.md` (3 abas; filtros Pedidos e cupons / Em conferência / Tudo; remoção total do legado de impressão pelo navegador; cartões com coletor ativo destacado; admin 666 fora da lista de remetentes de teste).
- Melhorias preventivas v20261231.15: `MELHORIAS_PREVENTIVAS_20270101.md` (botão **Testar impressão** por impressora, alerta de coletor offline, polling adaptativo, diagnóstico de pré-requisitos do PC). Cancelamento de pedido com senha do Financeiro: `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md`.

## 7.1 Agente Windows nativo (implementado em 31/12/2026 — v20261231.15)

- **Instalação:** botão **Baixar agente Windows** no painel gera ZIP (`INSTALAR.cmd`) com `agente.ps1`, `config.json` e inicialização automática (`AtualPecasAgente.vbs` na pasta Iniciar). Uma instalação por PC; futuras correções são aplicadas por **auto-atualização** (servidor envia script novo em `/native/windows`; agente troca e reinicia sozinho).
- **Configuração no painel:** aba **Agente de impressão → Computador coletor** lista todos os computadores/agentes online e reconhece:
  - impressoras USB/Serial (Bematech MP-4200 TH — COMx, VID_0B1B/PID_0003);
  - impressoras instaladas no Windows, marcando a **padrão do Windows** (ex.: `MP-4200 TH` — porta `Bematech_COM3:`).
  Botões: **Usar como coletor**, **Usar padrão do Windows**, **Atualizar computadores**, **Pausar impressão**. Trocar de computador = um clique; o antigo para de retirar cupons e o novo assume sem reinstalar/configurar nada.
- **Impressão:** layout oficial (2 vias, ESC/POS); o agente imprime em processo filho isolado (timeout 20 s) e tenta automaticamente o alvo selecionado e o fallback COM ↔ fila do Windows. Erros vão para o diagnóstico exibido no painel (`environment`/`diagnostics`).
- **Validado fisicamente:** pedido 183 pela COM3 serial e pela impressora padrão do Windows; banco restaurado após cada teste.
- **Arquivos/rollback/lições:** `coletor-windows-20261231/DEPLOY_ROLLBACK.md` e `coletor-windows-20261231/LICOES_E_PREVENCAO.md` (checklist anti-regressão); backups em `/home/backups/atualpecas/coletor-windows-panel-20261231/`.
- **v20261231.15 (01/01/2027):** teste de impressão pelo painel, alerta de coletor offline, polling adaptativo (2/4/8/15 s por quantidade de PCs online; coletor ativo 2 s), diagnóstico de pré-requisitos do PC (Windows/PowerShell, Spooler, pasta temporária, USB/driver, fila e rede/IP). Ver `MELHORIAS_PREVENTIVAS_20270101.md`.
- **Cancelamento de pedidos (01/01/2027):** `PATCH /api/orders/{id}/status` com `status='cancelado'` exige a mesma senha do Financeiro no servidor (PBKDF2 existente, bloqueio de 5 tentativas/15 min, auditoria `order_cancelled_with_finance_password`). Pedido pago continua pelo fluxo de devolução. Ver `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md`.

## 8. Pontos ainda pendentes (não implementados)

- **Etapa 2** do fluxo real da fila: **validada em 31/12/2026** (reassign → claim → issue → impressão física → printed) e banco restaurado ao estado anterior; ver `ETAPA2_RESULTADO_20261231.md`. Obs.: `_guard_wa4` exige `paid_print_stock_applied=true` em pedidos WA4 para `/issue` (definido temporariamente só no teste e restaurado).
- **Autenticação do agente automático:** resolvida em 31/12/2026 pelo caminho nativo: token `/run/secrets/native-printer-token` habilitado no container do painel (cópia no host em `stack/secrets/native-printer-token`), proxy administrativo encaminha `Authorization: Bearer` para `/api/print-agent/native/{windows,next,result}`. Observação: se o container do painel for recriado, recriar o arquivo do token a partir da cópia do host (procedimento em `coletor-windows-20261231/DEPLOY_ROLLBACK.md`).
- **Numeração do pedido** no formato **letra + 4 dígitos** em todo o sistema — aguardando definição da letra, se pedidos existentes são renumerados e regra pós-9999.
- **Agente Windows:** versão atual é PowerShell + instalador ZIP/CMD + auto-atualização, validada; evolução futura para `.exe` autocontido com bandeja/ícone conforme `ESPEC_WIN_APP.md` (não obrigatória para operar).
- **Configuração de impressora USB/IP no painel:** rede/IP com busca TCP 9100, cadastro manual IP:porta e **Testar impressão** implementados; manual operacional embutido e indicador de última sincronização seguem como evolução.
- **Manual operacional embutido** na tela de configurações do coletor e **indicador de última sincronização**.
- **Registro automático**: 42 itens “Conferir lista” — revisar formato de pedido das vendedoras.

---

## 9. Referências de arquivos

- Padrão do cupom: `/home/master/Documentos/Projeto Padrão/PADRAO_CUPOM_OFICIAL.md` (e cópia em `atual-pecas-print-agent-20261231/`)
- Melhorias preventivas: `MELHORIAS_PREVENTIVAS_20270101.md`
- Cancelamento com senha do Financeiro: `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md`
- Espec cupom anterior: `ESPEC_CUPOM_LAYOUT.md`
- App Windows: `ESPEC_WIN_APP.md`
- Ambiente: `INFRA_COLETOR_IMPRESSAO.md`
- Compromisso de isolamento: `COMPROMISSO_IMPRESSAO_USB.md`
- Estado funcional bot: `ESTADO_FUNCIONAL_BOT_20261231.md`
- Regras: `CONTRATO-AGENTES.md`, `CONTRATO-TRABALHO-GENERICO.md`, `REGRA_VERSIONAMENTO_CRITICO.md`, `REGRA_PROIBICAO_ALTERACOES_RISCO.md`
- Scripts locais: `/home/master/atual-pecas-print-agent-20261231/`
- Backups: `/home/backups/atualpecas/` (código/config/DB); `/home/backups/atualpecas/print-etapa2-20261231/` (backup pré-etapa2)
- Servidor/painel: `192.168.0.152:8089/painel-operacional/` (LAN) e `https://atual.cloudhoster.app/painel-operacional/` (túnel)

---
*Documento gerado em 31/12/2026 para consolidar memória e documentação de impressão, regras e pendências.*
