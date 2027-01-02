# Roadmap — Atual Peças

**Versão do repositório:** 1.5.5  
**Data de referência:** 02/01/2027  
**Escopo:** stack `atual-pecas-basic`. Itens de outras stacks do servidor não entram neste roadmap.

## 1. Onde estamos

- **Painel operacional:** em produção com catálogo no banco do painel como fonte única, vendas de balcão/atendimento, pedidos com numeração aleatória de 5 dígitos, reservas configuráveis (5 dias), checkout/entrega, devoluções/trocas/garantias, película de tela, créditos, estoque/contagem/lista de compras/reposição, fila de trocas e ressarcimento de telas, financeiro protegido por senha, estatísticas, mensagens programadas, Canais WhatsApp (4 iPhones) e console do bot.
- **Bot (WhatsApp 1–3):** atendimento por catálogo do banco do painel, saudações, horários/almoço/fechamento programado, fallback com pausa humana, mensagens programadas/rodapé, apelidos e categorias dinâmicas; 4 sessões WAHA `WORKING`.
- **Coletor WhatsApp 4:** mensagens de vendedoras autorizadas viram pedido pago + baixa única de estoque + cupom 2 vias; assistente de coleta (cliente técnico oculto, mesclagem/rollback), opções clicáveis de retirada/Uber e Pix/Dinheiro, admin de testes 666 com estorno; modo “somente recepção”.
- **Impressão:** agente Windows nativo com auto-atualização, inventário de impressoras USB/Serial/Windows/rede IP, seleção de coletor, teste de impressão, logs exportáveis e cupom oficial 80 mm 2 vias.
- **Documentação/recuperação:** raio X completo, inventário técnico e bundle de reconstrução `reconstrucao/20270102/` versionados no GitHub; documentação funcional completa em `documentacao/`.

### Releases recentes (ver `CHANGELOG.md`)
| Versão | Entrega |
|---|---|
| 1.5.0 | Devoluções/trocas com película, diferença paga, crédito, lista de compras com saldo negativo, correções de settings/estoque |
| 1.5.1 | Entrega de pedido de balcão sem reimpressão e baixa de estoque inclusive produto sem contagem |
| 1.5.2 | Raio X do sistema + inventário técnico + bundle de reconstrução de desastres |
| 1.5.3 | 4 iPhones dos Canais limitados a 860 px em monitores largos + cache no-store |
| 1.5.4 | Rótulo padronizado “Entregar Pedido” |
| 1.5.5 | Documentação completa (regras comerciais, bot, construção, mini Git, roadmap, sitemap) |

## 2. Prioridades imediatas (P0 — risco operacional)

| Item | Situação em 02/01/2027 | Ação / critério de aceite |
|---|---|---|
| Backup automático válido do banco atual | Cron `/etc/cron.d/atual-pecas-backup` aponta para containers antigos (`atual-postgres`/`atual-redis`) e falha; único backup amplo recente é manual (30/12/2026) | Revisar/agendar `reconstrucao/20270102/scripts/backup_completo.sh` (ou equivalente), gerar dump `pg_dump -Fc` diário, copiar para destino externo cifrado e **testar restauração** em banco temporário; remover/desativar cron antigo |
| Timers systemd com falha | `atualpecas-contatos-backup.service` e `atualpecas-storage-metrics.service` falhando | Corrigir caminhos/credenciais/containers (`journalctl -u ...`), validar execução e registrar evidência; ou substituir por rotinas compatíveis com `atual_pecas_bd`/containers atuais |
| Backup do volume WAHA e segredos | Sem backup automático do volume `atual-waha-webjs-canais-gows` nem dos segredos/arquivos privados | Incluir volume WAHA e diretórios de segredos no backup off-site cifrado (ou procedimento documentado de reemparelhamento QR e regeneração consistente); testar restauração |
| Teste de restauração | Sem rotina periódica comprovada | Executar restauração trimestral em host/banco temporário cobrindo login admin, WAHA, catálogo/bot, venda, estoque, cupom, devolução/troca |
| Reconciliar coletor Windows | Agente `.15` publicado; última validação física documentada com versão anterior; notebook pode estar offline | Reconectar/atualizar o PC da loja, confirmar heartbeat/versão, testar impressão física (USB/COM e rede/IP se usada) e registrar resultado |

> **RPO/RTO:** enquanto o backup diário não estiver ativo e testado, o RPO do banco é incerto. Meta após P0: RPO ≤ 24 h e RTO de algumas horas (incluindo eventual reemparelhamento WhatsApp e reinstalação do agente).

## 3. Curto prazo (P1 — qualidade e operação)

| Item | Objetivo | Critério de aceite |
|---|---|---|
| Suíte de regressão versionada | Transformar os scripts transacionais de 55 verificações e testes pontuais em suíte reproduzível no repositório | Script único em transação com rollback cobrindo pedidos, estoque, devoluções/trocas/película, créditos, compras, fornecedores, permissões; executável antes de cada deploy |
| Triagem dos itens WA4 em conferência | Revisar fila de mensagens antigas “Conferir lista” e definir descarte/conferência assistida | Relatório de pendências, procedimento operacional e limpeza/regularização sem baixa indevida |
| Monitoramento e alertas | Health/readyz, espaço em disco, containers, fila de impressão, sessões WAHA e erros do bot | Painel/checagem periódica + alerta (ex.: coletor offline, WAHA desconectado, fila parada, backup falhou) |
| Observabilidade do bot | Centralizar logs de fallback, erros e latência de atendimento | Consulta simples por período/sessão e alerta para picos de fallback/erro |
| Revisão de segurança | Revisar `COOKIE_SECURE`, rotação de segredos, permissões de arquivos (600/700), acessos de colaboradores e senhas especiais | Checklist aplicado, segredos rotacionados quando necessário, sem exposição no Git/logs |
| Manual operacional embutido na tela de impressão | Ajuda rápida no painel para trocar coletor/impressora e interpretar diagnóstico | Texto/guia na tela + link para `PADRAO_CUPOM_OFICIAL.md`/runbook |

## 4. Médio prazo (P2 — evolução comercial)

| Item | Objetivo | Observação |
|---|---|---|
| Cancelamento de pedido pago com reembolso/crédito | Fluxo guiado para pedido já pago/entregue escolher devolução, crédito ou cupom conforme elegibilidade | Hoje pedido pago segue fluxo de devolução/troca; o texto de ajuda menciona essa opção como “em preparação” |
| Mais automação de reposição | Aproveitar melhor listas de compras/trocas, abatimentos e recebimento parcial | Regras transacionais já existem; evoluir UX e relatórios de compras |
| Governança de catálogo e apelidos | Relatórios de categorias sem produto elegível, conflitos de alias e produtos sem fornecedor/mínimo | Reduzir fallbacks e melhorar acerto do bot |
| Relatórios gerenciais | Ampliar rankings, curva de vendas/devoluções e comparativos por período/fornecedor | Financeiro/estatísticas já têm base; validar necessidades com o proprietário |
| Empacotamento do agente Windows | Evoluir de PowerShell + instalador ZIP para `.exe` autocontido com bandeja/ícone | Especificação em `ESPEC_WIN_APP.md`; manter compatibilidade com auto-atualização |
| Melhorias de UX Mobile/estoque | Fluxos de contagem, conferência e lista de compras em telas menores | Seguir padrões de acessibilidade e evitar regressões de layout |

## 5. Longo prazo (P3 — estrutura e continuidade)

- **Backup imutável/off-site automático** com verificação de integridade e painel de status.
- **Runbook de recuperação ensaiado** com registro de tempos reais (RTO) e responsáveis por celulares/QR/segredos.
- **Testes automatizados de UI** para jornadas críticas (venda rápida, balcão, entrega, devolução/troca, Canais WhatsApp, impressão).
- **Padronização de ambientes** e redução da dependência de bind mounts históricos do bot-api (imagem reproduzível a partir do snapshot).
- **Analytics/BI** para decisões comerciais (giro, margem, ruptura, devoluções por fornecedor/modelo).
- **App/atalho de balcão** e melhorias de ergonomia para operação diária.

## 6. Requisitos registrados no sistema (`system_requirements`)

| Requisito | Situação funcional em 02/01/2027 |
|---|---|
| Pedidos preservam cliente, telefone, data, itens, fornecedor e valor pago para garantia, troca e devolução | Atendido por snapshots de pedido/item/checkout e históricos |
| Toda peça precisa de fornecedor associado, quantidade mínima, saldo real e histórico de movimentações | Atendido por `product_suppliers`, `minimum_stock`, `stock_quantity/stock_counted_at` e `audit_events`; manter cadastro em dia |
| Devolução normal aprovada retorna a peça ao estoque e emite cupom pelo valor pago histórico | Atendido pela regra de devolução/cupom (seção 6 das Regras Comerciais) |
| Troca por defeito de fábrica baixa a substituta do estoque e inclui a defeituosa na lista de envio ao fornecedor | Atendido pela fila `supplier_exchange_queue` e fluxos de troca/ressarcimento |

Próximo passo sugerido: homologar formalmente esses requisitos e atualizar seus status/observações na tela Requisitos, mantendo o registro como histórico.

## 7. Fora de escopo / proibições permanentes

- Não alterar stacks `ponto7`, `servmil`, `abbade`, `logcol`, `portainer` ou qualquer container fora de `atual-pecas-basic`.
- Não publicar segredos, dumps, PII ou credenciais no Git/documentação.
- Não alterar layout oficial do cupom, human gate/pausa ou regras financeiras sem backup, teste e aprovação (R-40).
- Não reescrever histórico publicado da branch `master` nem remover tags.
