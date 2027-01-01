# Memória do Projeto Atual Peças — 31/12/2026

## Ambiente
- **Servidor de todos os sistemas:** `wyse1` (192.168.0.152) — Dell Wyse 5070 Thin Client, Ubuntu 22.04.5, 29 GiB RAM — hospeda 36 containers de várias stacks (Atual Peças, Servmil, Ponto7, Abbade, Logcol, Portainer). **NÃO está fisicamente na loja** (rede diferente).
- **Atual Peças (stack):** `atual-pecas-basic` — containers: `bot-api`, `panel-primary`, `bd`, `redis`, `bot-router`, `ingress-primary`, `admin-primary`, `log-exporter`, `filtro-eventos-corte`, `cloudflared`; WAHA `atual-waha-webjs-canais` (4 sessões).
- **PC atual do agente/proprietário:** Ubuntu `master-A320` (192.168.0.100) com a **impressora Bematech MP-4200 TH USB** conectada (`/dev/ttyACM0`, 115200 8N1; CUPS `Bematech4200` bloqueado por AppArmor).
- **PC da loja:** Windows 10 (app de impressão). Loja acessa o sistema via túnel `https://atual.cloudhoster.app/painel-operacional/` (LAN remota não acessível).
- **Continuidade (31/12/2026):** impressora Bematech MP-4200 TH conectada fisicamente ao **notebook Windows 10 (`192.168.1.116`, nome DESKTOP-R7R6ECC)**; reconhecida como **Bematech MP-4200 TH (COM3)** (USB serial virtual, 115200 8N1, driver `bematech-usbcom`) e também como impressora **padrão do Windows** `MP-4200 TH` na porta `Bematech_COM3:`. Cupom oficial completo (2 vias, 1367 bytes) impresso com sucesso pela COM3 e pela fila padrão do Windows — ver `WINDOWS_IMPRESSAO_VALIDADO_20261231.md`.
- **Acesso:** SSH `master@192.168.0.152` com chave `~/.ssh/ssh-key-wyse-152`; painel LAN `http://192.168.0.152:8089/painel-operacional/`; login admin `SILVANA/SILVANA` (portal admin também).

## Bot / WhatsApp
- 3 canais no bot-api: `atual` (WhatsApp 1 – Yasmin), `atual-02` (WhatsApp 2 – Jessica), `atual-03` (WhatsApp 3 – Eduarda). Sessão `atual-04` (WhatsApp 4 – Isabela, 5512991350730) é o **coletor WA4** (sem webhook; polling do painel).
- **Estado funcional do bot-api restaurado (31/12 ~11:55):** montagens exatas do `restore-mounts.json` do estado funcional documentado; ver `ESTADO_FUNCIONAL_BOT_20261231.md` e `/home/master/projetos/AtualPecas/stack/runtime-releases/estado-funcional-bot-api-20261231/`.
- **Incidente 31/12:** versão errada de `pending_human_runtime.py` (wa4-bot-separa-20261207-v2 em vez de tem-sjc-20261213/candidate) causou `HUMAN_LOCK` em massa; corrigido com remontagem exata do estado funcional. Regra R-40 criada.
- **Campanha/rodapé:** rodapé permanente em `app_settings.mensagem_promocional`; campanha Ano Novo (programa 1) ativa até 03/01/2027 23:59 BRT, horário 09:00–23:59, `all_messages`, repeat 10 dias. Dedupe por cliente+session (coluna `session` em `promotional_sent_log`).
- **Saudação/produto:** respostas padrão funcionando ("Bom dia amg! Tem Sim", preços, rodapé). `tela a51` → resposta completa com 3 preços.
- **Contrato:** `CONTRATO-AGENTES.md` v2.3.0 (R-30–R-40) e `CONTRATO-TRABALHO-GENERICO.md` v2.2.0; regra de versionamento agressivo; proibição de alterações de risco (R-40).

## Coletor WA4 / Impressão
- Fila `print_agent_queue`: 47 recebidas, 44 sem vínculo, 3 vinculadas, 0 cupons preparados, 42 em “Conferir lista”.
- Designação do coletor: `print_agent_printer_lease` atualmente designado `servidorlink` (`1eac42e3-...`) sem lease ativo; inventário Windows vazio/offline.
- **Testes de impressão USB bem-sucedidos no Ubuntu:**
  - Envio direto ESC/POS para `/dev/ttyACM0` (CUPS bloqueado por AppArmor).
  - Corte: `ESC m` = parcial (ponto unido) / `ESC i` = total **no modo ESC/Bema**; **no modo ESC/POS** (ativado com `GS F9 20 31` + `ESC @`): `GS V 1` parcial / `GS V 0` total.
  - Fonte: modo ESC/POS necessário para `GS !` (tamanho). Testados comandos que **não funcionam/travam**: `ESC !`, `ESC W`, `GS w`, `GS V` sem modo ESC/POS.
- **Layout oficial aprovado do cupom:** `PADRAO_CUPOM_OFICIAL.md` (80 mm, 2 vias, título ATUAL PECAS clássico negrito 2x2 centralizado, corpo Font A normal 40+2 colunas, valores à direita na mesma linha do item, sem contadores, sem texto promocional, Vendedora/Pagamento/Tipo pedido no fim, 3 linhas antes do corte).
- **Documentação de impressão:** `DOCUMENTACAO_IMPRESSAO_COMPLETA.md`; **runbook de recuperação de desastres:** `RECUPERACAO_DESASTRES_IMPRESSAO_WINDOWS.md`; resultado do teste Etapa 2 em `ETAPA2_RESULTADO_20261231.md`; validação física no Windows em `WINDOWS_IMPRESSAO_VALIDADO_20261231.md`; deploy/rollback do coletor em `coletor-windows-20261231/DEPLOY_ROLLBACK.md`.
- **Agente Windows nativo v20261231.15 (implementado 31/12/2026, atualizado 01/01/2027):** instalado no notebook via botão **Baixar agente Windows** do painel; roda em `%LOCALAPPDATA%\AtualPecas\Agente` com startup automático; auto-atualização validada (.2→.3→.4→.5→.6→.7→.8→.9→.10→.11→.12→.14; .15 publicado em 01/01/2027 aguardando reconexão do notebook). Painel **Agente de impressão → Computador coletor** lista computadores/impressoras (USB/Serial + filas Windows com **padrão do Windows**) e troca o coletor com 1 clique (`Usar como coletor` / `Usar padrão do Windows` / `Pausar impressão`). Impressão isolada com timeout e fallback COM ↔ fila Windows; diagnóstico do dispositivo enviado ao painel. Seleção atual: `manual` em **Bematech MP-4200 TH (COM3)**. Token nativo em `/run/secrets/native-printer-token` (cópia host em `stack/secrets/native-printer-token`). Fontes versionadas em `coletor-windows-20261231/`; backups em `/home/backups/atualpecas/coletor-windows-panel-20261231/`. Testes reais do pedido 183 (2 vias) confirmados fisicamente; banco restaurado após cada teste.
- **Scripts locais:** `/home/master/atual-pecas-print-agent-20261231/` (`agent_readonly.py`, `agent_order_readonly.py`, `test_print.py`, testes de calibração, `NOTES.md`, `ROLLBACK.md`).
- **Backups:** `/home/backups/atualpecas/` (código/DB), `print-etapa2-20261231/` (lease-row, queue3-row, tables-backup.sql, max-event-id). Nenhuma alteração de DB feita na Etapa 1.

## Regra WA4 (31/12/2026)
- **Mensagem de vendedora autorizada no WhatsApp 4 = pagamento já recebido**: pedido é criado/confirmado automaticamente como pago (`nao_informado` por padrão; respeita `pix`/`dinheiro` declarado), **estoque é baixado uma única vez** (`_stage_whatsapp_stock`, `paid_print_stock_applied=true`), cupom é preparado (`native_eligible=true`) e impresso pelo agente Windows. Trigger `wa4_guard_payment` atualizado para aceitar vendedor autorizado; backup `/home/backups/atualpecas/wa4-auto-paid-20261231/`; teste transacional com rollback OK; documentado em `REGRA_WA4_PAGO_ESTOQUE.md`. Mensagens sem formato válido/conversa continuam em conferência sem baixar estoque; mensagens antigas não são reprocessadas.

## Admin de testes 666 (31/12/2026)
- Número **5512988974666** reconhecido como **Admin de Testes**; removido do modo treino (`wa4_training_since_v1={}`). Mensagem válida do 666 segue o fluxo real (pedido pago + baixa de estoque + cupom impresso automaticamente) e recebe `metadata.admin_test=true`.
- Botão **Cancelar teste (estornar estoque)** no painel (fila): `POST /api/print-agent/queue/{id}/cancel-admin-test` devolve ao estoque as quantidades de `order_stock_outflow`, grava `order_stock_reversal`/`admin_test_order_cancelled`, cancela pedido/itens e marca snapshot `cancelled`; idempotente. Documentado em `REGRA_ADMIN_TESTES_666.md`; backup `/home/backups/atualpecas/admin-test-666-20261231/`; teste transacional com rollback OK.

- Teste real do admin 666: pedido 194 (reenvio idêntico permitido para admin, id 134) também criado/pago/estoque baixado/impresso; v20261231.14 com polling rápido (painel 0,5 s; agente ~0,4 s no /native/next). mensagem id 131 virou **pedido 193** (Eduardo Teodoro, R$ 125,00, `admin_test=true`, `paid_print_stock_applied=true`, cupom `spooled` impresso em 2 vias); ids 127/129/130 duplicadas marcadas e ignoradas; parser flexível para `... do CLIENTE recebido e organizado:` e catálogo case-insensitive (`DISPONÍVEL`/NULL). Botão de cancelar teste com estorno disponível no painel.

## Interface e auditoria do coletor (31/12/2026)
- Removida a aba **WhatsApp 4** da tela de configurações do agente; restam **Computador coletor**, **Pedidos e cupons**, **Armazenamento**; removidos pareamento/QR/sync/gerenciador de remetentes do frontend (endpoints mantidos).
- Fila **Pedidos e cupons** mostra status automático do coletor (spooled/claimed/needs_review/aguardando/cancelado), sem botão legado de impressão pelo navegador; duplicatas de teste ocultas da fila/pendências; `_test_senders` corrigido; agente v20261231.14 ignora 502/503/504 transitórios no diagnóstico; polling rápido (painel 0,5 s; agente ~0,4 s no /native/next).
- Pedido 195 (id 135) do admin 666 foi processado e impresso automaticamente (~2,6 s do registro do pedido às 2 vias). Auditoria completa em `AUDITORIA_COLETOR_WA4_20261231.md`.

- **Reformulação da tela Agente de impressão (31/12/2026):** 3 abas (Computador coletor, Fila e cupons, Armazenamento); coletor ativo destacado; filtros da fila (Pedidos e cupons / Em conferência / Tudo) com `queue?linked=true`; removido todo o código legado de impressão pelo navegador e da aba WhatsApp 4; admin 666 excluído dos remetentes de teste; validado via proxy/admin e `node --check`. Documento: `UI_AGENTE_IMPRESSAO_REFORMULADA.md`.

- **Impressoras de rede/IP (01/01/2027):** painel ganhou seção "Impressoras de rede (IP / cabo)" com busca TCP 9100 no agente v20261231.14+ e cadastro manual de IP:porta (validação IPv4 privado, remoção bloqueada em uso). Impressora **Elgin i9 — 192.168.0.31:9100** encontrada na rede do servidor e cadastrada manualmente; notebook offline, aceite físico pendente de reconexão. Documentado em `IMPRESSORAS_REDE_IP.md`.
- **Melhorias preventivas v20261231.15 (01/01/2027):** botão **Testar impressão** por impressora (cupom TESTE 2 vias sem pedido/estoque, processo filho isolado, sem fallback), alerta destacado de coletor offline, polling adaptativo (2/4/8/15 s por PCs online; coletor ativo 2 s) e diagnóstico de pré-requisitos do PC no cartão (Windows/PowerShell, Spooler, pasta temporária, impressoras, USB/driver, fila, rede/IP). Testado com estação fake e restaurado exatamente; layout oficial inalterado (1365 bytes/`d5758dce…`). Documentado em `MELHORIAS_PREVENTIVAS_20270101.md`.
- **Cancelamento de pedidos com senha do Financeiro (01/01/2027):** `PATCH /api/orders/{id}/status` com `status='cancelado'` exige a mesma senha do Financeiro (hash PBKDF2 existente, bloqueio 5 tentativas/15 min no servidor), com auditoria `order_cancelled_with_finance_password`; pedidos pagos continuam pelo fluxo de devolução. Testado positivo/negativo em pedido temporário com restauração de hash e limpeza. Documentado em `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md`.

## Pendências
1. **Etapa 2 / fluxo automático:** **validado em 31/12/2026** — teste lease/issue/printed e depois fluxo nativo definitivo (`/native/windows` → `/native/next` → impressão → `/native/result`) com o pedido 183, 2 vias confirmadas fisicamente pela COM3 e pela impressora padrão do Windows; banco restaurado/verificado após cada teste. Token nativo provisionado no painel; pendência apenas de recriar `/run/secrets/native-printer-token` se o container do painel for recriado (procedimento documentado).
2. **Numeração do pedido** letra + 4 dígitos em todo o sistema — aguardar definição da letra/regra (pedidos existentes? após 9999?).
3. **Agente Windows:** implementado e funcionando em PowerShell com auto-atualização e seleção pelo painel (v20261231.15, com rede IP 9100 e teste de impressão). Evolução opcional: `.exe` autocontido com bandeja/ícone (ESPEC_WIN_APP.md) e app para outros PCs candidatos.
4. **Tela de configuração de impressora** no painel: USB/Rede, IP:porta, testar impressão e diagnóstico de pré-requisitos implementados; seguem como evolução o manual operacional embutido e o indicador de última sincronização.
5. Revisão dos 42 itens “Conferir lista” (formato de pedido das vendedoras).

## Regras críticas
- **Isolamento absoluto** (D-007/R-29/R-34–R-37): só stack `atual-pecas-basic`; nunca tocar em ponto7/servmil/abbade/logcol/portainer.
- **R-40:** proibido alteração com risco de falha (trocar módulos/versões, recriar container sem backup/rollback/teste, mexer em human gate sem teste, montar volume Docker como bind de arquivo); em dúvida, parar e perguntar.
- **Versionamento agressivo:** Git + GitHub reconciliado a cada mudança; commits semânticos; documentar tudo.
- **Segredos:** apenas localização, nunca valores.
