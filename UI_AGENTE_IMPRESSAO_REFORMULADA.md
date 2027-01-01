# Reformulação da tela “Agente de impressão” — 31/12/2026

## Estrutura lógica (3 abas)
1. **Computador coletor**
   - Status destacado do coletor ativo (computador online/offline, impressora, porta, padrão do Windows, 42 colunas) ou “Impressão pausada”.
   - Ações principais: **Baixar agente Windows**, **Atualizar computadores**, **Pausar impressão**.
   - Cartões de computadores: badge online/offline, badge **coletor ativo/pausado**, cartão destacado para o computador selecionado.
   - Impressoras por computador: USB/Serial, Windows, **Padrão do Windows**, botões **Usar esta impressora** / **Usar padrão do Windows** / **Em uso** e **Testar impressão** (cupom TESTE em 2 vias, sem pedido/estoque, com resultado no cartão).
   - **Alerta destacado** quando o coletor ativo está sem comunicação (ou sem coletor configurado).
   - **Diagnóstico de pré-requisitos** recolhível por computador (online, versão do agente, Windows/PowerShell, Spooler, pasta temporária, impressoras, USB/driver, fila e rede/IP) e ambiente técnico bruto.
   - Instruções recolhíveis **Como adicionar outro computador**.
   - Seção recolhível **Impressoras de rede (IP / cabo)**: botão **Buscar impressoras de rede**, formulário **IP:porta** + **Nome (opcional)** + **Adicionar IP** e lista de IPs cadastrados com **Remover**.
   - Seção recolhível **Testes de impressão (WhatsApp)**: linhas de teste sem venda/estoque; explica que o admin **666** segue fluxo real cancelável com estorno. O 666 não aparece mais na lista de remetentes de teste.
2. **Fila e cupons**
   - Filtros lógicos: **Pedidos e cupons** (vinculados; padrão), **Em conferência** (mensagens sem pedido) e **Tudo**.
   - Nota dinâmica do filtro ativo.
   - Pedidos mostram status automático do coletor: aguardando retirada, em impressão, impresso 2 vias, falha, cancelado, além de “Admin de testes (666)” e botão **Cancelar teste (estornar estoque)**.
   - Removido o botão legado de impressão pelo navegador (não funciona atrás do proxy e foi substituído pelo coletor automático).
3. **Armazenamento**
   - Medidas do banco/fila e retenção automática (mantidos).

## Remoções de código legado
- Removida a aba **WhatsApp 4**, o pareamento/QR, desconectar, sincronizar manual, gerenciador de remetentes (`wa4-senders`), `recentSenderTickets`, `issueTicket`, `printAgentReceipt` e o bloco oculto de impressão manual pelo navegador.
- `openPrintAgent({initialPane:'whatsapp'})` agora abre `printer` (compatibilidade).
- Endpoints de backend `/pair`, `/disconnect`, `/sync`, `/settings` e `/printer/status` permanecem para diagnóstico/compatibilidade; a UI usa `/printer/status` apenas para verificar permissão admin.

## Backend
- `GET /api/print-agent/queue` ganhou `linked=true` para retornar somente pedidos vinculados (usado pelo filtro **Pedidos e cupons**); `pending=true` continua filtrando conferência; duplicatas de teste e treino continuam ocultas.
- `AGENT_VERSION` atual: **`20261231.15`** (o script do agente recebe auto-atualização; ver `MELHORIAS_PREVENTIVAS_20270101.md`).

## Validação
- `node --check` OK; `py_compile` OK.
- Health do painel `200 {"status":"ok","sessions":4}`.
- Endpoints testados via proxy admin: `/printer/windows` (1 estação, seleção Bematech COM3), `/queue?linked=true` (6 pedidos), `/queue?wa4=true&pending=true` (38 pendências), `/queue?wa4=true` (44 itens).
- JS servido contém `Fila e cupons`, `data-queue-filter`, `Como adicionar outro computador` e **não** contém `data-pane-target="whatsapp"`, `data-legacy-print`, `printAgentReceipt` nem `wa4-senders`.
- Agente Windows permaneceu em `20261231.12` online, sem loop de atualização.

## Arquivos versionados
- `coletor-windows-20261231/static/print-agent.js`
- `coletor-windows-20261231/print_agent.py`
- Documentos atualizados/MANIFEST_SHA256.txt; backups no servidor em `/home/backups/atualpecas/admin-test-666-20261231/` e `/home/backups/atualpecas/coletor-windows-panel-20261231/final/`.

## Melhorias preventivas v20261231.15 (01/01/2027)
- Botão **Testar impressão** em cada impressora física (processo filho isolado, sem fallback, somente na impressora escolhida).
- Alerta vermelho de **coletor sem comunicação** acima da lista, indicando que os cupons aguardam a reconexão.
- Polling adaptativo por quantidade de computadores online (2/4/8/15 s; coletor ativo permanece rápido).
- Diagnóstico de pré-requisitos do PC e ambiente técnico visíveis no cartão do computador.
- Cancelamento de pedido no painel de Pedidos agora pede a **senha do Financeiro** (ver `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md`).
- Testes e rollback: `MELHORIAS_PREVENTIVAS_20270101.md`.
