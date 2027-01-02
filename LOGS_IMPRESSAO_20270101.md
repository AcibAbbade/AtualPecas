# Logs de impressão — gerador, limpeza e retenção (01/01/2027)

**Versão:** 1.2.0  
**Stack:** somente `atual-pecas-basic` (`panel-primary` + `atual_pecas_bd`)  
**Agente Windows:** `20270101.1`  
**Tabela:** `public.print_agent_print_logs` (+ índices)  
**Migração:** `coletor-windows-20261231/impressao_logs_20270101.sql`  
**Patch:** `coletor-windows-20261231/logs_impressao_20270101.patch`  
**Backup:** `/home/backups/atualpecas/logs-impressao-20270101/`

## 1. O que foi feito

- Criado um **gerador/visualizador de logs de impressão** na tela do agente de impressão (aba **Logs de impressão**), acessível pelo botão **Configurações** do cartão Coletor em Canais WhatsApp.
- Cada evento de impressão passa a ser gravado de forma estruturada em `print_agent_print_logs`, com dados completos de pedido, cliente, operador, impressora, estação, vias, job, status, diagnóstico e todos os dados contextuais disponíveis.
- O gerador permite filtrar por **período** (7/30/90/180/365 dias ou tudo), **situação**, **tipo de evento** e **número do pedido**, visualizar resumo com totais e tabela detalhada, e **baixar CSV, TXT ou JSON**.
- Dentro da aba de logs estão as configurações de **limpeza manual** (todos os logs ou logs com mais de 7/30/90/180/365 dias) e **limpeza automática** (reter 7/15/30/60/90/180/365 dias ou desativar).
- O agente Windows passou a informar no resultado da impressão a impressora/porta/tipo/modo realmente usados, estação, versão do agente, duração e detalhe de sucesso/falha.
- Logs históricos existentes (eventos da fila + auditoria de impressão nativa + alterações de cliente) foram importados de forma idempotente: **125 registros** iniciais.

## 2. Dados gravados em cada log

Campos estruturados:
- **Data/hora** (`created_at` UTC + exibição em `America/Sao_Paulo` como Data e Hora separadas)
- **Evento** (`event_type` + rótulo em português) e **Situação** (`status`)
- **Pedido** (`order_number`, `order_status`, `order_id`, fila `queue_id`)
- **Cliente**: nome, telefone, **Cliente encontrado (S/N)** (`customer_found`)
- **Operador**: nome (`actor`), **Operador atuou (S/N)** (`operator_acted`) e **Operador atualizou (S/N)** (`operator_updated`)
- **Impressão concluída (S/N)** (`printed`), vias (`copies`), `job_id`, duração em ms
- **Impressora**: nome, porta, tipo (serial/spooler/network), host, modo, hardware_id
- **Estação/computador**: nome (`station_label`), `device_id`, versão do agente
- **Canal** (WhatsApp 4/painel), origem da venda, mensagem/remetente
- **Itens** (quantidade total) e **valor total**
- **Detalhes JSON** com snapshot do pedido, itens, coletor, seleção de impressora, payload do agente e dados específicos do evento

Eventos registrados:
- `coupon_prepared` — Cupom preparado
- `order_linked` — Cliente/pedido vinculado
- `customer_updated` — Cliente atualizado pelo operador (marca **Operador atualizou = Sim**)
- `coupon_print_authorized` — Impressão autorizada
- `coupon_reprinted` — Reimpressão solicitada
- `print_dialog_closed` — Janela de impressão fechada (painel; não confirma papel físico)
- `native_print_spooled` — **Impressão concluída** (S/N = Sim)
- `native_print_needs_review` — **Falha na impressão** (S/N = Não)
- `teste_impressao_solicitado` / `teste_impressao_resultado` — Teste de impressão pelo painel
- Eventos de configuração/conexão do coletor: impressora designada/reatribuída, coletor assumiu/liberou, revisão WA4

## 3. Endpoints

- `GET /api/print-agent/print-logs?days=&status=&event_type=&order_number=&limit=&format=json|csv|txt`
  - Retorna resumo (`total`, impressões concluídas, falhas, reimpressões, clientes encontrados, operadores atuaram/atualizaram, total de vias), opções e entradas.
  - `format=csv` gera CSV com `;` e BOM UTF-8 (Excel pt-BR); `format=txt` gera log textual legível; `format=json` retorna JSON estruturado.
- `GET/PUT /api/print-agent/print-logs/settings` — lê/salva `retention_days` (7, 15, 30, 60, 90, 180, 365 ou `null` para desativar). PUT exige administrador.
- `POST /api/print-agent/print-logs/clear` — `{clear_all: true}` ou `{older_than_days: N}`; exige administrador; registra auditoria `print_logs_cleared`.
- Limpeza automática: executada pelo `maintenance_sweep()` do painel (loop horário), removendo logs mais antigos que `retention_days`.

## 4. Configuração na tela (dentro de Configurações do agente de impressão)

Aba **Logs de impressão**:
- Filtros + botões **Gerar logs**, **Baixar CSV**, **Baixar TXT**, **Baixar JSON**.
- Resumo em cartões e tabela com Data, Hora, Evento, Situação, Pedido, Cliente, Cliente encontrado (S/N), Operador, Operador atualizou (S/N), Impressão concluída (S/N), Vias, Impressora, Porta, Tipo, Estação, Job e Detalhes.
- Seção **Limpeza dos logs de impressão**:
  - **Limpeza automática**: salvar retenção (7/15/30/60/90/180/365 dias ou desativar).
  - **Limpar logs**: escolher todos ou com mais de 7/30/90/180/365 dias e confirmar a limpeza manual.

## 5. Validação realizada

- Migração aditiva aplicada em `atual_pecas_bd`; tabela `print_agent_print_logs` criada com 7 índices.
- Backfill idempotente: 125 logs (eventos + resultados nativos + alterações de cliente); verificado resumo (11 impressões concluídas, 116 vias, 53 clientes encontrados).
- Testes de API: JSON, CSV (200, `Content-Disposition`, cabeçalho UTF-8), TXT (200), settings GET/PUT (200), clear com `older_than_days=3650` retornou `{"ok":true,"deleted":0}` e auditou a ação.
- Teste de navegador: aba Logs de impressão abre, botão Gerar logs carrega 125 linhas e cartões de resumo; visual sem erros.
- Agente Windows atualizado automaticamente para `20270101.1` (confirmado no inventário do coletor: `DESKTOP-R7R6ECC`, seleção `Bematech MP-4200 TH (COM3)`, `COM3`, `serial`).
- Health do painel: `200 {"status":"ok","sessions":4}`.
- Sintaxe validada: `python -m py_compile` e `node --check`.

## 6. Rollback

Arquivos originais em `/home/backups/atualpecas/logs-impressao-20270101/`:
- `print_agent.py.before`, `print-agent.js.before`, `print-agent-windows.ps1.before`, `index.html.before`.
- Para voltar código: copiar `.before` ao container, `chown 1000:1000`, reiniciar apenas `atual-pecas-basic-panel-primary-1` e conferir health.
- A tabela é aditiva; para remover (opcional e somente após rollback do código):
  `DROP TABLE IF EXISTS public.print_agent_print_logs;`
  (isso apaga os logs de impressão; pedidos, fila e auditoria existentes não são afetados).
- O agente Windows volta sozinho à versão anterior quando o painel voltar a `AGENT_VERSION` anterior (auto-atualização).

## 7. Observações

- O painel mede o que o coletor confirma (`accepted=true` após escrita serial/spooler/rede); a confirmação física do papel continua sendo visual, como já documentado em `LICOES_E_PREVENCAO.md`.
- Logs podem conter dados pessoais (nome/telefone) e devem seguir a política de retenção escolhida. A limpeza automática padrão é de 90 dias.
