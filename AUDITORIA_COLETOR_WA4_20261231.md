# Auditoria e Melhorias do Coletor WhatsApp 4 — 31/12/2026

**Versão final:** agente Windows **v20261231.15**, painel `atual-pecas-basic` (histórico de auditoria até v20261231.14; melhorias v20261231.15 em `MELHORIAS_PREVENTIVAS_20270101.md` e cancelamento com senha do Financeiro em `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md`)  
**Escopo:** tela de configurações do agente de impressão, fila WA4, admin de testes 666, cancelamento com estoque, latência e correções de falhas.

## 1. Mudanças de interface (painel)
- **Aba “WhatsApp 4” removida** da tela **Agente de impressão** — os pedidos já aparecem na tela de Pedidos. A tela agora tem **3 abas**:
  1. **Computador coletor** (lista de PCs/impressoras, USB/Serial + padrão do Windows, baixar agente, usar como coletor, pausar, remetentes de teste)
  2. **Pedidos e cupons** (fila, busca de pedidos, conferência)
  3. **Armazenamento** (retenção)
- Removidos o markup da aba e os códigos mortos associados no `print-agent.js`: pareamento/QR, desconectar, sincronizar manualmente, gerenciador de remetentes (`wa4-senders`), `recentSenderTickets` e listeners associados. Endpoints de backend (`/pair`, `/disconnect`, `/sync`, `/settings`) permanecem por compatibilidade/diagnóstico.
- A fila **Pedidos e cupons** deixou de exibir o botão legado de impressão pelo navegador (sempre desabilitado atrás do proxy) e passou a mostrar o **status automático do coletor**:
  - `Cupom aguardando retirada pelo coletor`
  - `Cupom em impressão pelo coletor`
  - `Cupom impresso pelo coletor (2 vias)`
  - `Falha na impressão — verifique o coletor`
  - `Pedido cancelado` / `Cupom ainda não preparado para o coletor`
- Pedido do **admin 666** mostra o botão **Cancelar teste (estornar estoque)**; cancelados exibem aviso de estoque estornado.

## 2. Falhas encontradas e corrigidas
| # | Falha | Correção |
|---|---|---|
| 1 | Aba WhatsApp 4 obsoleta e código de pareamento/gerenciador de remetentes sem uso | Removida da UI e do JS; 3 abas; `initialPane='whatsapp'` cai para `printer` |
| 2 | Botão legado “Imprimir pedido” na fila dependia de lease de navegador (bloqueado pelo proxy) e não refletia a impressão automática | Substituído por status do coletor automático (spooled/claimed/needs_review/cancelado) |
| 3 | Mensagens marcadas como “Duplicata processada nesta execução” ainda apareciam na fila e no contador de pendências | Excluídas das consultas de fila/pendências (`_DUPLICATE_REVIEW`), mantidas no banco para auditoria |
| 4 | `_test_senders()` tinha precedência incorreta (`or` antes de `and`) podendo aceitar timestamps inválidos | Condição corrigida para exigir número válido **e** timestamp inteiro no intervalo |
| 5 | Reenvio idêntico do admin 666 era barrado como “lista repetida” | `_guard_list(..., allow_repeat=True)` apenas para admin 666; vendedoras normais mantêm proteção; cada nova mensagem gera pedido/estoque cancelável |
| 6 | Cabeçalhos variantes recebidos no teste (`... do CLIENTE recebido e organizado:`; linha `Pedido` isolada) caíam em “Conferir lista” | Parser normaliza essas variações para o formato oficial de lista |
| 7 | Catálogo com `availability_label` em maiúsculas (`DISPONÍVEL`) ou `NULL` bloqueava pedido pago com preço correto | Comparação case-insensitive aceitando `NULL` (`disponível`/`disponivel`), mantendo produto ativo e preço atual |
| 8 | Erros transitórios HTTP 502/503/504 (reinício do painel) ficavam gravados no diagnóstico do agente | Agente v20261231.14 ignora 502/503/504/409 no diagnóstico; limpa ao reiniciar |
| 9 | Latência de impressão (polling 2 s no painel + 4 s no agente + espera serial 1,2 s) | Painel sincroniza WhatsApp 4 a cada **0,5 s**; agente v20261231.14 consulta `/native/next` a cada ~0,4 s quando coletor ativo e aguarda 0,5 s após escrita serial |
| 10 | Teste de parser/catálogo/duplicatas podia gerar pedido/estoque duplicado | Testes em transação com rollback; duplicatas de mensagens antigas marcadas; apenas uma mensagem vira pedido |

## 3. Evidências de teste (31/12/2026)
- **Health do painel:** `200 {"status":"ok","sessions":4}` após cada restart.
- **UI/JS:** `node --check` OK; JS servido pelo proxy **não** contém `data-pane-target="whatsapp"` nem `wa4-senders`, e contém `collector-list`.
- **Endpoints (admin via proxy):** `/printer/windows`, `/wa4-review`, `/queue?wa4=true&pending=true`, `/queue?wa4=true` → **200**; duplicatas ocultas (ids 127/129/130 fora da fila; 38 pendências restantes legítimas).
- **Parser/PowerShell:** parse OK; cupom v20261231.10/12 continua **1365 bytes**, SHA-256 `d5758dce4b37b560ec73d5064fbeba27cf8c04b35f40c90f790395ae7be52ae1` (sem `ESC a`).
- **Pedidos reais admin 666:** pedido **193** (id 131), **194** (id 134, repetição permitida) e **195** (id 135, automático em produção) criados como `pronto`, `admin_test=true`, `paid_print_stock_applied=true`, cupons em 2 vias `spooled`; id 135 foi processado automaticamente e impresso **~2,6 s após o registro do pedido**.
- **Auto-atualização:** notebook atualizou sozinho `.10 → .11 → .12 → .14`; `version=20261231.15` no painel (notebook ficou offline antes de aplicar .15) e `DIAG` limpo.
- **Banco:** testes transacionais com rollback (pedido/estoque/reversão) confirmaram estoque `20→19→20` sem resíduos.

## 4. Documentação e versionamento
- Fontes atualizadas e versionadas em `coletor-windows-20261231/`: `print_agent.py`, `windows_collector.py`, `static/print-agent.js`, `static/print-agent-windows.ps1`, `wa4_guard_payment_trusted_seller.sql`, `DEPLOY_ROLLBACK.md`, `LICOES_E_PREVENCAO.md`, `MANIFEST_SHA256.txt`.
- Documentos atualizados: `DOCUMENTACAO_IMPRESSAO_COMPLETA.md`, `RECUPERACAO_DESASTRES_IMPRESSAO_WINDOWS.md`, `REGRA_WA4_PAGO_ESTOQUE.md`, `REGRA_ADMIN_TESTES_666.md`, `WINDOWS_IMPRESSAO_VALIDADO_20261231.md`, `MEMORIA_ATUALPECAS_20261231.md`, `INDICE_DOCUMENTOS.md`.
- Backups: `/home/backups/atualpecas/admin-test-666-20261231/`, `/home/backups/atualpecas/wa4-auto-paid-20261231/`, `/home/backups/atualpecas/coletor-windows-panel-20261231/`.

## 5. Observações / dívida técnica de baixo risco
- A seção **oculta** de impressão manual legada pelo navegador e seu código associado continuam no DOM/JS sem exposição visual; não interfere na operação automática e pode ser removida em limpeza futura.
- O número de teste técnico `5512991151732` continua como treino sem efeito comercial; o admin `5512988974666` é o único que gera pedido real repetível e cancelável.
- Produtos sem saldo contado podem ficar negativos ao vender (comportamento já existente do fluxo WA4 pago); o cancelamento do teste devolve a quantidade e zera o saldo negativo.
