# Índice da Documentação — Atual Peças (01/01/2027)

| Documento | Conteúdo |
|---|---|
| `PADRAO_CUPOM_OFICIAL.md` | **Fonte de verdade do cupom**: layout aprovado, fontes, comandos ESC/POS, cortes, regras de conteúdo |
| `DOCUMENTACAO_IMPRESSAO_COMPLETA.md` | Visão completa da impressão: coletor WA4, fila, lease/designação, agente Ubuntu, app Windows, regras e pendências |
| `ETAPA2_RESULTADO_20261231.md` | Resultado do teste real da fila (reassign/claim/issue/printed), restauração verificada e bloqueio do proxy/token nativo |
| `WINDOWS_IMPRESSAO_VALIDADO_20261231.md` | Validação física no notebook Windows 10: Bematech MP-4200 TH na COM3 e padrão do Windows, cupom oficial 2 vias, agente v20261231.5 |
| `coletor-windows-20261231/DEPLOY_ROLLBACK.md` | Deploy, operação, token nativo, auto-atualização, backup e rollback do agente/coletor Windows (fontes versionadas em `coletor-windows-20261231/`) |
| `coletor-windows-20261231/LICOES_E_PREVENCAO.md` | Lições aprendidas e checklist anti-regressão (UTF-8/CP860, 422, AccessViolation, timeout, fallback, driver, testes, troca de computador) |
| `RECUPERACAO_DESASTRES_IMPRESSAO_WINDOWS.md` | **Runbook mestre de recuperação de desastres**: arquitetura, arquivos, token, banco, agente, cupom, cenários de desastre, rollback e testes |
| `REGRA_WA4_PAGO_ESTOQUE.md` | Regra de negócio: mensagem de vendedora autorizada no WhatsApp 4 = pagamento recebido, baixa de estoque automática, cupom pronto; trigger e backup/teste |
| `REGRA_ADMIN_TESTES_666.md` | Número admin de testes final 666 (`5512988974666`): pedido real pago + estoque + cupom e botão de cancelar teste com estorno de estoque |
| `AUDITORIA_COLETOR_WA4_20261231.md` | Auditoria do coletor WA4: remoção da aba WhatsApp 4, status automático na fila, falhas encontradas/corrigidas, testes e evidências (v20261231.12) |
| `UI_AGENTE_IMPRESSAO_REFORMULADA.md` | Reformulação lógica da tela Agente de impressão: 3 abas, filtros da fila, coletor ativo em destaque, remoção do legado e validação |
| `IMPRESSORAS_REDE_IP.md` | Suporte a impressoras de rede/IP: varredura TCP 9100 pelo agente, cadastro manual de IP no painel, impressão direta, lógica dos botões, testes e rollback (agente v20261231.15) |
| `MELHORIAS_PREVENTIVAS_20270101.md` | Teste de impressão pelo painel, alerta de coletor offline, polling adaptativo para vários PCs, diagnóstico de pré-requisitos e rollback (agente v20261231.15) |
| `CANCELAMENTO_PEDIDOS_SENHA_FINANCEIRO.md` | Cancelamento de pedido com a mesma senha do Financeiro (validação no servidor, bloqueio de tentativas, auditoria, testes e rollback) |
| `BOT_FECHAMENTO_ANO_NOVO_20270101.md` | Correção do aviso de fechamento do bot no Ano Novo: usa a mensagem promocional original (fechado 1º e 2 de janeiro; retorno 4 de janeiro em horário normal), configuração de fechamentos programados, testes nas 3 sessões e rollback |
| `MENSAGENS_PROGRAMADAS_PAINEL_20270101.md` | Menu Mensagens programadas em Configurações → Atendimento Automático, datas/horários em Brasília, salvar/programar/pausar, entrega automática de campanhas restaurada no bot-api, verificação do histórico de almoço/sábado e rollback |
| `FICHA_CLIENTE_E_MODO_SOMENTE_IMPRESSAO_20270101.md` | Ficha/edição do cliente a partir do pedido (reconhecimento futuro) e chave reversível Assistente de coleta / somente impressão do WhatsApp 4, com testes e rollback |
| `NUMERO_PEDIDO_5_DIGITOS_20270101.md` | Correção urgente da numeração: novos pedidos com 5 dígitos aleatórios únicos (10000–99999), nunca sequenciais; ledger/função no banco, reservas antigas regeneradas, pedidos históricos preservados, testes e rollback |
| `CANAIS_WHATSAPP_IPHONE_20270101.md` | 4 iPhones realistas em Canais WhatsApp, integrados diretamente à tela (iframe transparente, sem segunda janela), maior espaçamento e molduras metálicas detalhadas |
| `CONFIGURACOES_ORGANIZACAO_20270101.md` | Organização visual da tela de Configurações (Geral 2 colunas, Pedidos alinhados, Catálogo sem estouro horizontal, Backup em dois grupos), com análise prévia e verificação de todas as abas/funções |
| `CANAIS_WHATSAPP_4_APARELHOS_20270101.md` | Tela Canais WhatsApp (Atendimento Automático) exibindo os 4 aparelhos juntos na mesma tela, grade compacta de 4 colunas sem rolagem e contagem de 4 canais (WhatsApp 1 a 4) |
| `FIORI_LAUNCHPAD_ATENDIMENTO_AUTOMATICO_20270101.md` | Estilo Fiori Launchpad na página de configurações do menu Atendimento Automático (aba completa, com todas as funções): shellbar, título da função, seletor restilizado, tiles em Mensagens programadas; classe condicional `automatic-fiori-launchpad`, reversível, sem afetar outras abas/telas |
| `WA4_ASSISTENTE_FASE1_20270101.md` | Fase 1 do assistente de coleta do WhatsApp 4: verificação de cliente por nome/comercial/telefone/aliases, cliente técnico oculto, confirmação/telefone uma única vez, opção 1, outbox persistente, mesclagem manual de clientes com auditoria/rollback, testes e rollback |
| `VERIFICACAO_PRODUCAO_GITHUB_20270101.md` | Conferência SHA-256 entre produção (container) e GitHub dos arquivos de código/estáticos do painel; versão 1.2.1 |
| `BOT_FALLBACK_TEMPORARIO_20270102.md` | Fallback temporário do bot-api: usa somente a mensagem configurada de fechamento/Ano Novo enquanto vigente e volta ao fallback único original ao expirar, preservando as regras |
| `BOT_CATALOGO_APELIDOS_20270102.md` | Catálogo do bot e apelidos de produtos: arquitetura ponta a ponta (guarda de escopo, índice do painel, busca SQL/tokens, apelidos, cache por mensagem, precedência, checklist, testes e rollback), famílias de acessórios/plaquinhas/carcaça-aro/câmeras, gestão manual nas telas e categorias/termos dinâmicos |
| `WA4_ASSISTENTE_OPCOES_20270102.md` | Coletor WhatsApp 4: pagamento já realizado, palavras pix/din/dinheiro nos pedidos, perguntas clicáveis de retirada/Uber e pagamento via `/api/sendList`, atualização do checkout/snapshot, trigger, testes, backup e rollback |
| `AJUSTE_BARRA_PAGAMENTO_BALCAO_20270102.md` | Tela de vendas/balcão: barra cinza “Pagamento do balcão” compactada, campos e botões (Vendedor, Pagamento, Crédito, Crédito usado, Cancelar, Salvar, Finalizar e imprimir) em uma linha com o mesmo tamanho, títulos dentro dos controles, cache-busting, backup e rollback |
| `POPUP_PAGAMENTO_DINHEIRO_20270102.md` | Tela de vendas/balcão: popup simples “Digite o Valor recebido” para pagamento em dinheiro, com Continuar, Alterar Forma de Pgt e × Fechar sem fundo, barra de título com a paleta ativa (compacta), validação/retomada da finalização, testes, backup e rollback |
| `DEVOLUCOES_TROCAS_PELICULA_AUDITORIA_20270102.md` | Devoluções/trocas de telas com pergunta e valor da película guardado para próximas operações, abatimento no reembolso/crédito, troca por modelo mais caro com pagamento da diferença, auditoria de vendas negativas e lista de compras (saldo negativo), lista de trocas com fornecedor, testes transacionais, migração, backup e rollback |
| `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md` | **Raio X completo do sistema e runbook de reconstrução:** arquitetura ponta a ponta, containers/redes/portas, autenticação e segredos (sem valores), banco e domínios, painel/bot-api/admin/WAHA/coletor, fluxos críticos, diagnóstico de riscos, matriz de desastres, reconstrução do zero em 9 fases e checklist de validação |
| `RAIO_X_INVENTARIO_TECNICO_20270102.md` | Inventário técnico detalhado: containers/imagens/digests/redes/mounts, variáveis por componente, chaves de `app_settings`, 303 rotas do painel, 47 rotas do admin, schema/objetos do banco, 131 estáticos do painel, sessões WAHA/webhooks, systemd/cron e backups existentes |
| `reconstrucao/20270102/README.md` | Bundle de reconstrução: snapshots de código (painel, bot-api, admin, filtros), schema-only SQL, inventários, configs, Dockerfiles, compose blueprint, env examples e scripts de backup/saúde, com manifesto SHA-256 próprio |
| `ENTREGA_PEDIDO_BALCAO_SEM_REIMPRESSAO_20270102.md` | Pedido de balcão já impresso: botão Entregar Pedido movimenta estoque e conclui sem nova impressão/comprovante final; baixa de estoque também para produto de balcão sem contagem prévia (0 → -1) com auditoria, testes transacionais, backup e rollback |
| `LOGS_IMPRESSAO_20270101.md` | Gerador de logs de impressão (cliente encontrado S/N, operador atualizou S/N, impressão concluída S/N, data/hora, pedido, impressora/estação, vias, job, detalhes), exportação CSV/TXT/JSON, limpeza manual e retenção automática configurável |
| `documentacao/README.md` | Portal da documentação funcional/técnica completa dentro do projeto (índice, fontes de verdade e regras de manutenção) |
| `documentacao/REGRAS_COMERCIAIS.md` | Todas as regras comerciais: catálogo, clientes/créditos, pedidos/reservas/pagamento/entrega, estoque/inventário/lista de compras/reposição, fornecedores/ressarcimento, devoluções/trocas/película/garantias, financeiro, promoções, WA4, impressão, permissões e auditoria |
| `documentacao/COMPORTAMENTO_BOT.md` | Comportamento do bot (WhatsApp 1–3) e do coletor/assistente WhatsApp 4: roteamento, horários, fechamentos, catálogo, apelidos, fallback, pausa humana, promoções, opções clicáveis e admin 666 |
| `documentacao/CONSTRUCAO_SISTEMA.md` | Arquitetura e construção do sistema: containers/redes, banco/domínios, módulos, autenticação/HMAC/segredos (sem valores), impressão/agente Windows, deploy, backup e recuperação |
| `documentacao/MINI_GIT.md` | Mini guia Git do projeto: conceitos, comandos, fluxo de alteração, backup, testes, patches, manifesto, SemVer, tags, push, rollback e checklist |
| `documentacao/ROADMAP.md` | Estado atual, releases recentes, prioridades P0–P3, riscos, pendências, requisitos registrados e proibições |
| `documentacao/SITE_MAP.md` | Mapa de telas/menus/submenus/modais do painel, portal admin, rotas bot/WAHA/impressão, grupos de API e permissões por área |
| `documentacao/DOCUMENTACAO_COMPLETA_ATUAL_PECAS.md` | Versão consolidada de toda a documentação de `documentacao/` em um único arquivo |
| `DOCUMENTACAO_COMPLETA_ATUAL_PECAS_20270102.md` | Cópia consolidada na raiz do repositório (versão 1.5.5, 02/01/2027) |
| `CHANGELOG.md` | Histórico versionado das releases (SemVer); `[1.1.0]` consolidada em 01/01/2027 |
| `VERSION` | Versão atual do repositório/release (`1.5.5`) |
| `RELATORIO_RELEASE_20270101.md` | Relatório completo da release v1.1.0: todas as alterações, método adotado, prevenção de falhas, rollback e anexo de commits |
| `coletor-windows-20261231/MANIFEST_SHA256.txt` | Manifesto SHA-256 dos fontes/documentos para conferência na recuperação |
| `MEMORIA_ATUALPECAS_20261231.md` | Memória consolidada do projeto em 31/12/2026 (ambiente, bot, impressão, pendências) |
| `ESPEC_CUPOM_LAYOUT.md` | Especificação resumida do layout do cupom (histórico) |
| `ESPEC_WIN_APP.md` | Especificação do aplicativo Windows de impressão (USB + IP, 80 mm, admin, bandeja) |
| `INFRA_COLETOR_IMPRESSAO.md` | Ambiente: servidor Wyse, Ubuntu master-A320, Windows 10 da loja, impressora Bematech |
| `COMPROMISSO_IMPRESSAO_USB.md` | Compromisso de isolamento/segurança na implantação da impressão USB |
| `ESTADO_FUNCIONAL_BOT_20261231.md` | Estado funcional confirmado do bot-api + comando de redeploy + causa do incidente |
| `CHANGELOG_CAMPANHA_SESSAO.md` | Mudanças da campanha por sessão (coluna session em promotional_sent_log) |
| `REGRA_VERSIONAMENTO_CRITICO.md` | Regra crítica de versionamento agressivo e documentação obrigatória |
| `REGRA_PROIBICAO_ALTERACOES_RISCO.md` | R-40 — proibição de alterações com risco de falha (incidente 31/12/2026) |
| `ROLLBACK_GUIDE.md` | Guia de rollback das mudanças (DB, código, painel, impressão) |
| `RESUMO_FINAL_31122026.md` | Resumo executivo dos trabalhos de 31/12/2026 |
| `CONTRATO-AGENTES.md` | Contrato de agentes v2.3.0 (Seções 16–26 + R-30–R-40) |
| `CONTRATO-TRABALHO-GENERICO.md` | Contrato de trabalho padrão v2.2.0 |
| `README_organizacional.md`, `START.md` | Documentos organizacionais do Kit-Start |

## Cópias operacionais
- Scripts locais do agente de impressão: `/home/master/atual-pecas-print-agent-20261231/`
- Estado funcional bot-api: `/home/master/projetos/AtualPecas/stack/runtime-releases/estado-funcional-bot-api-20261231/`
- Backups: `/home/backups/atualpecas/`
- Repositório GitHub: `git@github.com:AcibAbbade/AtualPecas.git` (branch `master`)
