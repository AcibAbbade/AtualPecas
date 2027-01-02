# Documentação do Projeto Atual Peças

**Versão do repositório:** 1.5.5  
**Data de consolidação:** 02/01/2027  
**Escopo:** stack `atual-pecas-basic` — painel operacional, banco PostgreSQL, bot-api/WAHA, portal administrativo, coletor WhatsApp 4 e agente de impressão Windows.

Esta pasta concentra a documentação funcional e técnica completa do sistema, mantida **dentro do próprio repositório do projeto** (`git@github.com:AcibAbbade/AtualPecas.git`, branch `master`). Ela complementa — e não substitui — os documentos de release, patches, backups e o bundle de reconstrução em `reconstrucao/20270102/`.

## Arquivos

| Arquivo | Conteúdo |
|---|---|
| `REGRAS_COMERCIAIS.md` | Todas as regras comerciais: catálogo, clientes, créditos, pedidos, reservas, pagamentos, entrega, estoque, compras, devoluções, trocas, película, garantias, financeiro, WA4, impressão, acesso e auditoria |
| `COMPORTAMENTO_BOT.md` | Comportamento do atendimento automático (WhatsApp 1–3) e do coletor/assistente do WhatsApp 4: roteamento, horários, catálogo, apelidos, fallback, pausa humana, promoções, mensagens programadas, fechamentos e opções clicáveis |
| `CONSTRUCAO_SISTEMA.md` | Como o sistema é construído: arquitetura, containers, redes, banco, módulos, autenticação, proxy, impressão, deploy, backup e recuperação de desastre |
| `MINI_GIT.md` | Mini guia Git do projeto: conceitos, comandos essenciais, fluxo de trabalho, versionamento, tags, patches, manifesto, deploy e rollback |
| `ROADMAP.md` | Estado atual, entregas concluídas, prioridades, riscos, pendências e próximas fases |
| `SITE_MAP.md` | Mapa completo de telas, menus, submenus, modais, rotas do painel/portal/bot/WA4 e grupos de API |
| `DOCUMENTACAO_COMPLETA_ATUAL_PECAS.md` | Versão consolidada de todos os arquivos acima em um único documento |

Na raiz do repositório há também a cópia consolidada `DOCUMENTACAO_COMPLETA_ATUAL_PECAS_20270102.md`.

## Fontes de verdade

| Assunto | Fonte |
|---|---|
| Regras comerciais e operação | Este conjunto (`documentacao/`) + banco `atual_pecas_bd` + código do painel |
| Código em produção (snapshot 02/01/2027) | `reconstrucao/20270102/panel-app.tar.gz`, `bot-api-app.tar.gz`, `admin-app.tar.gz` e demais snapshots |
| Estrutura do banco | `reconstrucao/20270102/schema_atual_pecas_bd.sql` e `inventario_tabelas_banco.tsv` |
| Rotas HTTP | `reconstrucao/20270102/endpoints_painel.tsv` (303 rotas) e `endpoints_admin.tsv` |
| Infraestrutura e inventário | `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md`, `RAIO_X_INVENTARIO_TECNICO_20270102.md` e `container_inventory.json` |
| Histórico de releases | `CHANGELOG.md`, `VERSION`, tags `vX.Y.Z` e `INDICE_DOCUMENTOS.md` |
| Backup/rollback | `ROLLBACK_GUIDE.md`, `RECUPERACAO_DESASTRES_IMPRESSAO_WINDOWS.md`, `coletor-windows-20261231/DEPLOY_ROLLBACK.md` e backups em `/home/backups/atualpecas/` |

## Regras de manutenção

1. Toda alteração de regra comercial, comportamento do bot, tela ou infraestrutura deve atualizar o arquivo correspondente desta pasta, `CHANGELOG.md`, `VERSION`, `INDICE_DOCUMENTOS.md` e `coletor-windows-20261231/MANIFEST_SHA256.txt`.
2. Nunca colocar senhas, tokens, chaves, hashes de senha, dumps de dados ou dados pessoais nesta pasta ou no Git. Documentar apenas **caminhos** e **nomes** de segredos.
3. Alterações na stack `atual-pecas-basic` devem seguir `MINI_GIT.md`: backup antes, teste transacional com rollback, deploy somente no container afetado, health check, patch, documentação, commit, tag e push.
4. Não tocar em outras stacks (`ponto7`, `servmil`, `abbade`, `logcol`, `portainer` etc.).
5. Em caso de dúvida ou risco de falha (R-40), parar e confirmar com o proprietário antes de alterar.
