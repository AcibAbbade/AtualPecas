# CONTRATO-AGENTES — DOCUMENTO ÚNICO, UNIFICADO E COMPLETO

**Versão:** 2.3.0  
**Data:** 30/12/2026  
**Autoridade final:** Acib Abbade de Castro — Abbade Técnologies  
**Local oficial:** `/home/master/Documentos/Projeto Padrão/` (atalho `/home/master/Documentos/Kit-Start`)  
**Status:** VIGENTE — OBRIGATÓRIO PARA TODOS OS AGENTES (HUMANOS E DE IA)  
**Base:** Consolidado de CONTRATO-UNICO, CONTRATO-PADRAO, kit-start, AGENTS, docs/01-06, prompts e recursos terceiros

---

# SUMÁRIO

| Seção | Título |
|-------|--------|
| 01 | Princípio Fundamental (Regra de Ouro) |
| 02 | Autoridade e Hierarquia |
| 03 | Escopo e Aplicabilidade |
| 04 | Regra Mestra (D-007) — Inviolável |
| 05 | Regras Invioláveis (R-01 a R-29) — Catálogo Completo |
| 06 | Decisões do Proprietário (D-004 a D-009) |
| 07 | Recursos Terceiros (D-008) — Definição, Lista RT-01 a RT-22 e Regras |
| 08 | Preparação Obrigatória (§0 — Fases A a G) |
| 09 | Verificação Prévia em Projetos (10 Itens Obrigatórios) |
| 10 | Fluxo de Trabalho (Etapas 0 a 10) |
| 11 | Definição de Pronto (DoD) |
| 12 | Segurança, Segredos e LGPD |
| 13 | Backup Obrigatório e Reversibilidade Total |
| 14 | Nomeação de Stack, Containers e Banco de Dados |
| 15 | Túnel Cloudflare e Isolamento de Rede/IP |
| 16 | **Versionamento Git/GitHub Obrigatório** |
| 17 | **Manual de Usuário Operacional** |
| 18 | **Stack Única por Projeto e Isolamento de Agentes** |
| 19 | Quando Parar e Perguntar |
| 20 | Assinatura do Agente |
| 21 | Índice Cruzado por Tema |
| 22 | Checklists Rápidos (§0, Backup, Acesso) |
| 23 | Serviços e Acessos Necessários |
| 24 | Servidores MCP (Cloudflare, GitHub) |
| 25 | Documentação de Stack Docker e Recuperação de Desastre |
| 26 | Projetos Ocultos — Documentação Encaminhada |

---

# SEÇÃO 16 — Versionamento Git/GitHub Obrigatório

> **Regra RT-01:** Todo projeto MUST ter repositório GitHub oficial público. A incompatibilidade desse requisito configurará projeto sem repositório oficial, impossibilitando trabalho agente.

> **Regra R-30 (nova):** Cada projeto deve ter exatamente UM repositório GitHub na organização do proprietário. Repositórios fora dessa convenção serão removidos.

> **Regra R-31 (nova):** Todo agente deve versionar todo código/modificação crítica no repositório do projeto que está trabalhando. Commits devem ser semânticos e seguindo o padrão: `tipo: descrição curta`.

> **Regra R-32 (nova):** O Git e o GitHub devem ser capazes de conduzir a **reconstrução completa do sistema** em casos de desastre. Isso significa que, a partir do repositório e do histórico de commits, é possível:
> - Reinstalar todas as stacks Docker
> - Recriar todos os containers e redes
> - Restaurar bancos de dados a partir de backups referenciados no git (via labels/annotations)
> - Reaplicar todas as configurações de túnel, IPs, port bindings

> **Checklist R-30/R-32:**
> - [ ] Repositório GitHub existe e é público (exceto projetos com dado sensível que justifiquem privado com aprovação do proprietário)
> - [ ] `README.md` contém: nome da stack, versão Docker, comando `docker-compose up -d`
> - [ ] `docker-compose.yml` está versionado no repo raiz
> - [ ] Backups são referenciados no repo (caminhos e hashes MD5/SHA256)
> - [ ] Tags de versão existem para releases críticos
> - [ ] Pelo menos um agente do projeto tem `gh` CLI configurada e autenticada

> **Aviso R-30:** Agentes devem verificar a existência de repositório antes de iniciar trabalho em projeto novo (P-027). Se repositório não existir, parar e solicitar criação ao proprietário.

---

# SEÇÃO 17 — Manual de Usuário Operacional

> **Regra R-33 (nova):** Deve ser elaborado um **Manual de Usuário Operacional** do sistema, contendo:
> - Instruções passo-a-passo para inicialização de stack (`docker-compose up -d`)
> - Procedimento de emergência para recuperação de container (`docker restart <nome>`)
> - Como verificar saúde dos serviços (`/health` endpoints)
> - Como acessar cada projeto via Cloudflare tunnel (`<projeto>.cloudhoster.app`)
> - Como rodar os 10 testes de acesso obrigatórios (SSH, Git, GitHub, Cloudflare tunnel, Docker, DB)
> - Procedimento de backup e restore
> - Tabela de portas e IPs de cada container

> **Conteúdo mínimo do manual:**
> 1. **Ínicio Rápido:** `cd /home/master/Documentos/Projeto Padrão && ./scripts/coleta-ambiente.sh`
> 2. **Pilas por projeto:** Atual Pecas (`atual-pecas-basic`), Ponto7, Servmil, ponto7, chatbot, bots
> 3. **Tabela de stacks:** Nome da stack Docker, usuário, caminho do docker-compose, comando de inicialização
> 4. **Tabela de containers:** Nome do container, IP interno, IP externo (túnel), portas bindings
> 5. **Tabela de bancos:** Nome do banco, container, usuário, senha (caminho do secret)
> 6. **Túnel Cloudflare:** Rota por projeto (`<projeto>.cloudhoster.app` → porta interna)
> 7. **Testes de acesso:** SSH wyse, Git, GitHub, Cloudflare tunnel, Docker, DB — falhar qualquer um = BLOCKED
> 8. **Backup e restore:** Onde stored, como restaurar, política de retenção
> 9. **Rollback:** Como reverter mudanças produzidas por agente (git checkout, backup directory)
> 10. **Contato do proprietário:** Para decisões que bloqueiam workflow (R-16/R-18)

> **O manual deve ser salvo em:** `/home/master/Documentos/Projeto Padrão/MEAN-MANUAL-OPERACIONAL.md` e versionado no repositório Git do projeto.

---

# SEÇÃO 18 — Stack Única por Projeto e Isolamento de Agentes

> **Regra R-34 (nova — reforço de D-007/R-29):** **ABSOLUTA ISOLAMENTO DE PILAS.** Stack Docker nomeada deve ser **exatamente igual ao nome do projeto**. Exemplo:
> - Projeto `Atual Pecas` → stack `atual-pecas-basic`
> - Projeto `ponto7` → stack `ponto7-basic`
> - Projeto `servmil` → stack `servmil-basic`
> - Projeto `abbade` → stack `abbade-basic`

> **Regra R-35 (nova):** **Containers devem permanecer sempre dentro da stack do projeto.** Nenhum container pode ser criado fora dos parâmetros da stack do projeto. Isso inclui:
> - Nome do container: deve conter o nome do projeto como prefixo (ex: `atual-pecas-basic-panel-primary-1`)
> - Rede Docker: deve ser a rede user-defined da stack do projeto
> - Banco de dados: deve ser `<projeto>_bd` no container `<projeto>-bd-1`

> **Regra R-36 (nova):** **Agentes estão proibidos de:**
> - Mexer em projetos que não estejam sendo trabalhados ativamente naquele momento
> - Criar arquivos, código ou configurações fora da stack do projeto (`/home/master/Documentos/Projetos/<projeto>/`)
> - Alterar stack, nome de container ou configuração de rede de projeto alheio
> - Compartilhar credenciais, secrets ou tokens entre projetos

> **Regra R-37 (nova):** **Inviolável:** Stack Docker = Nome do Projeto. Qualquer tentativa de desvirtuar essa nomenclatura configurará bloqueio imediato do agente e solicitação de rollback ao estado original do compose.json.

> **Checklist R-34/R-36:**
> - [ ] Nome da stack Docker coincide com nome do projeto (ex: `atual-pecas-basic` para projeto `Atual Pecas`)
> - [ ] Todos os containers do projeto têm prefixo do nome da stack
> - [ ] Banco de dados se chama `<projeto>_bd`
> - [ ] Nenhum container foi criado fora da rede da stack do projeto
> - [ ] Agente não tocou em diretórios de outros projetos sem autorização explícita

---

# SEÇÃO 25 — Documentação de Stack Docker e Recuperação de Desastre

> **Regra R-38 (nova):** Deve ser mantida documentação técnica de cada stack Docker, contendo:
> - Nome da stack e versão
> - Arquivo `docker-compose.yml` completo (versionado no GitHub)
> - Lista de containers com: nome, propósito, IP interno, IP externo (se houver), port bindings
> - Senhas/secrets: localização apenas (nunca valores), caminho no host e no container
> - Variáveis de ambiente críticas e seus valores esperados
> - Scripts de init e saúde-check
> - Backup: localização (3 cópias mínimas: servidor, local, project root), política de retenção, hashes MD5/SHA256
> - Comandos de emergência: restart, stop, start de cada container
> - Endpoints de saúde e como acessá-los via Cloudflare tunnel

> **Formato recomendado:** Markdown salvo em `/home/master/Documentos/Projeto Padrão/docs-stack/<nome-da-stack>/`, versionado no repositório do projeto.

> **Exemplo de estrutura:**
> ```
> /docs-stack/atual-pecas-basic/
>   docker-compose.yml
>   containers.md
>   backups.md
>   health-endpoints.md
>   cloudflare-routes.md
> ```

---

# SEÇÃO 26 — Projetos Ocultos — Documentação Encaminhada

> **Regra R-39 (nova):** Alguns projetos do usuário podem ser **ocultos** da visão pública de agentes, mas devem estar **documentados e versionados** da mesma forma. Isso significa:
> - O agente não deve tentar acessar ou modificar projetos que não esteja explicitamente atribuído
> - A existência do projeto deve estar registrada no CONTRATO-AGENTES.md como "projeto oculto"
> - O repositório GitHub existe e é privado, com acesso restrito ao proprietário e ao agente atribuído
> - A documentação do manual operacional inclui a seção do projeto oculto, mas sem detalhes sensíveis visíveis para agentes não autorizados
> - O acesso ao repositório e ao servidor é controlado via chaves SSH individuais e lista de permitir (whitelist)
> - Ao final de cada sessão, o agente deve verificar se há projetos "pendentes" e reportar ao proprietário

> **Checklist R-39:**
> - [ ] Projetos não atribuídos atuais são listados como "ocultos" no contrato
> - [ ] Repositório GitHub existe (público ou privado conforme classificação)
> - [ ] Manual operacional tem seção sobre o projeto, sem dados sensíveis expostos
> - [ ] Agente recebeu instrução explícita sobre projeto antes de tocar nele
> - [ ] Caso agente encontre projeto não identificado, parar e perguntar ao proprietário

---

# ATUALIZAÇÃO DE METADADOS

| Metadado | Valor |
|----------|-------|
| Versão anterior | 2.0.0 |
| Versão nova | 2.1.0 |
| Data da atualização | 30/12/2026 |
| Mudanças principais | Adicionadas Seções 16-26: versionamento Git/GitHub, manual operacional, stack única por projeto, isolamento de agentes, recuperação de desastre, projetos ocultos |
| Regras novas | R-30 a R-39 |
| Backup anterior | `/home/backups/atualpecas/backup-pre-promocional-20261230/` |
| Nova política de backup | *Ver Seção 13 + R-38 (documentação de stack)* |

---

Assinatura do Agente: ___________________________ Data: ___________

*Este documento é de obrigatório cumprimento por todos os agentes (humanos e de IA) que trabalham com projetos Abbade Técnologies. Leitura obrigatória §0 (fases A-G) antes de qualquer ação.*
### R-39 — Documentação obrigatória do workspace local e remotos GitHub
**Origem:** Solicitação do proprietário (30/12/2026).  
Todo agente deve documentar de forma clara e atualizada:
- **Local físico do workspace local**: caminho completo no servidor onde o projeto está instalado (ex: `/home/master/Documentos/Projetos/<projeto>/`).
- **Remotos GitHub**: URL completa do repositório GitHub (`git remote -v`), nome do repositório, organização/usuário proprietário, e se é público ou privado.
- **URL do repositório**: link completo para o repositório no GitHub (ex: `https://github.com/AcibAbbade/Atual-Pecas-Oficial.git`).
- **Branches principais**: branches principais e suas finalidades.
- **Estado atual do Git**: último commit, mensagens recentes, arquivos não commitados.

Essa documentação deve estar no `dados-projeto.md` do projeto e também ser comunicada ao proprietário sempre que houver alteração de workspace ou remoto.

---

## ATUALIZAÇÃO DE METADADOS

| Metadado | Valor |
|----------|-------|
| Versão anterior | 2.2.0 |
| Versão nova | 2.3.0 |
| Data da atualização | 31/12/2026 |
| Mudanças principais | Adicionada R-40: proibição de alterações com risco de falha (incidente 31/12/2026) |
| Regras novas | R-40 |
| Backup anterior | `/home/backups/atualpecas/backup-pre-promocional-20261230/` |
| Nova política de backup | *Ver Seção 13 + R-38 (documentação de stack)* |

---

Assinatura do Agente: ___________________________ Data: ___________

*Este documento é de obrigatório cumprimento por todos os agentes (humanos e de IA) que trabalham com projetos Abbade Técnologies. Leitura obrigatória §0 (fases A-G) antes de qualquer ação.*

---

### R-40 — Proibição de alterações com risco de falha (INCIDENTE 31/12/2026)
**Origem:** Solicitação do proprietário (31/12/2026) após incidente que parou as respostas do bot-api.  
É **proibido** qualquer agente executar, em produção, alteração que ofereça risco de causar falha como a do incidente de 31/12/2026 (bloqueio silencioso das respostas por versão errada de `pending_human_runtime.py` / mismatch de módulos / montagem incorreta).

Regras obrigatórias:
- Proibido substituir arquivos de módulos montados por versões de releases/overlays diferentes sem conferir compatibilidade e sem teste de aceite.
- Proibido recriar container de produção sem backup do estado atual, rollback em 1 comando testado, teste de aceite definido e autorização explícita do proprietário.
- Proibido alterar regras de human gate/handoff (`pending_human_runtime.py`, `ops_help.py`, `ops_human_bridge.py`, `fallback_sjc.py`, `continuidade.py`) sem testar conversa pausada e não pausada.
- Proibido montar diretório de volume Docker como bind de arquivo (`/var/lib/docker/volumes/.../_data`) — deve vir do compose base (volume + subpath).
- Todo deploy somente é considerado concluído após: health OK, teste de aceite (`tela a51` nas 3 sessões, saudação, campanha, rodapé) e logs limpos (sem `HUMAN_LOCK` generalizado, `ImportError`, `TypeError`, `IsADirectoryError`).
- Em dúvida sobre o risco: **NÃO alterar; perguntar ao proprietário antes.**

Documento detalhado: `REGRA_PROIBICAO_ALTERACOES_RISCO.md`.
