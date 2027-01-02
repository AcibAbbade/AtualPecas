# Relatório de Release — Atual Peças v1.1.0 (01/01/2027)

**Versão:** `1.1.0` (ver `VERSION`)  
**Tag Git:** `v1.1.0` (anotada; baseline `v1.0.0` no commit `de74121`)  
**Commit de código base:** `bd5749b` (`style(canais): espaco de uma linha entre resumo e explicacao e textos centralizados`)  
**Branch:** `master` — GitHub `git@github.com:AcibAbbade/AtualPecas.git`  
**Escopo alterado:** somente a stack `atual-pecas-basic` (`panel-primary` e `atual_pecas_bd`) e fontes em `coletor-windows-20261231/` deste repositório. Nenhuma alteração em `ponto7`, `servmil`, `abbade`, `logcol`, `portainer` ou `bot-api`.

---

## 1. Visão executiva

Nesta release foram consolidados:

1. **Evolução do assistente de coleta WA4 (Fase 1)** e da numeração aleatória de pedidos (5 dígitos).
2. **Otimização do coletor WA4** com coleta paralela de páginas do WAHA.
3. **Reorganização visual das Configurações** e aplicação reversível do **Fiori Launchpad** no Atendimento Automático.
4. **Reformulação completa da tela Canais WhatsApp:** 4 iPhones realistas integrados, dados reais por sessão, status real WAHA/GOWS, custos oficiais da Meta, seletor de período e cabeçalho enxuto com todos os comandos em uma linha.
5. **Conferência das tarifas oficiais da Meta** para validar o cálculo exibido de custos.
6. **Versionamento e documentação:** `VERSION`, `CHANGELOG.md`, este relatório, índice, manifesto SHA-256 e tags Git.

Tudo foi validado em navegador autenticado e por chamadas diretas ao backend; o painel permaneceu saudável (`health 200 {"status":"ok","sessions":4}`).

---

## 2. Todas as alterações — por área

### 2.1 Impressão / Coletor Windows / Agente (base 31/12–01/01)
- Agente Windows nativo com auto-atualização e fallback COM ↔ fila do Windows.
- Layout oficial de cupom 80mm em 2 vias, título `ATUAL PECAS` centralizado por espaços e acentuação CP860 (`ESC t 04` em cada via).
- Tela “Agente de impressão” reformulada em 3 abas lógicas, filtros de fila e remoção do legado.
- Impressoras de rede/IP: varredura TCP 9100 pelo agente e cadastro manual no painel.
- Melhorias preventivas: teste de impressão pelo painel, alerta de coletor offline, polling adaptativo e diagnóstico de pré-requisitos (agente v20261231.15).
- Cancelamento de pedido com a senha do Financeiro, bloqueio de tentativas e auditoria.
- Correção do aviso de fechamento de Ano Novo do bot e restauração da entrega automática de campanhas.
- Documentação operacional: `INDICE_DOCUMENTOS.md`, `coletor-windows-20261231/DEPLOY_ROLLBACK.md`, `coletor-windows-20261231/LICOES_E_PREVENCAO.md`, runbook de recuperação de desastres e manifesto SHA-256.

### 2.2 WA4 / Assistente de coleta Fase 1 (`cc696bd`)
- Novas tabelas: `contact_aliases`, `wa4_assistant_sessions`, `wa4_assistant_messages`, `wa4_assistant_outbox`, `customer_order_number_ledger`.
- Verificação de cliente por nome/comercial/telefone/aliases; confirmação de telefone uma única vez; opção 1.
- Cliente técnico oculto `WA4 — Cadastro em verificação` (`metadata.wa4_technical_customer=true`) recebe pedidos sem cliente real e é religado quando o cliente é reconhecido/responde.
- Mesclagem manual de clientes com auditoria/rollback; 163 grupos de homônimos mantidos separados (telefone é chave; nenhuma mesclagem automática).
- Outbox persistente e respeito ao toggle de coleta.
- Documentação: `WA4_ASSISTENTE_FASE1_20270101.md`; SQL/patch em `coletor-windows-20261231/wa4_assistente_fase1.*`.

### 2.3 Numeração de pedidos (`2d8e48b`)
- Novos pedidos com **5 dígitos aleatórios únicos (10000–99999)**, nunca sequenciais.
- Função `public.next_customer_order_number_5digits()` e default no banco; reservas antigas regeneradas; pedidos históricos 1–249 preservados.
- Documentação: `NUMERO_PEDIDO_5_DIGITOS_20270101.md`.

### 2.4 Coletor WA4 paralelo (`cdfa6ee`)
- Extração de `_fetch_one_sender` e `ThreadPoolExecutor` com até 8 workers para buscar páginas do WAHA por remetente.
- O lock do banco não fica retido durante chamadas de rede; gravação agregada após coleta; falhas por remetente são isoladas.
- Arquivo: `coletor-windows-20261231/print_agent.py` (hash atualizado no `MANIFEST_SHA256.txt`, publicado e validado).

### 2.5 Configurações (`ed80702`)
- Aba Geral em 2×2, Pedidos em 2 colunas alinhadas, Catálogo em coluna única sem overflow horizontal e Backup em dois grupos.
- Documentação: `CONFIGURACOES_ORGANIZACAO_20270101.md`.

### 2.6 Fiori Launchpad no Atendimento Automático (`4bd9f36` → `8d9f709`)
- Classe condicional `automatic-fiori-launchpad` aplicada somente na aba completa Atendimento Automático — reversível e sem afetar outras abas/telas.
- Shellbar “ATUAL PEÇAS · Atendimento Automático”, campos/botões Fiori, ocultação de títulos repetidos e cache-busting por `rev` no `index.html`.
- Documentação: `FIORI_LAUNCHPAD_ATENDIMENTO_AUTOMATICO_20270101.md`.

### 2.7 Canais WhatsApp — Revisões 1 a 22

**Interface / layout**
- 4 iPhones reais na mesma tela: proporção `9 / 18.5`, moldura metálica fina, ilha dinâmica com câmera, botões laterais individuais (ação, volume cima/baixo, energia, câmera) quase rentes, avatar maior.
- Iframe transparente integrado ao workspace (sem caixa de segunda janela), grade de 4 colunas com `cqw` e fallback para 2 colunas abaixo de 520px.
- WhatsApp 4 renomeado para **Coletor**; número conectado exibido ao lado do canal; selo “Conectado” ocultado quando a sessão está ativa (alerta apenas se desconectado).
- Cabeçalho sem redundâncias: barra superior “Configurações”, barra Fiori “ATUAL PEÇAS · Atendimento Automático”, título apenas da função; na tela de canais foram removidos H1 e subtítulo.
- Todos os comandos na mesma linha: **Selecione · Período · Canais · Fallback**, com campo “Selecione” reduzido (9,5rem) e padronizado (altura 30px, fonte 0,68rem negrito, azul `#0b5c8f`, borda `#b8cfe0`, raio 4px).
- Balões internos redesenhados (cartões arredondados, azul para Recebidas, verde para Mensagens, números maiores, selo “HOJE”); comandos “Desligar” (vermelho), “Conectar”, “Conectar QR” e “Configurações” ajustados.
- Texto-resumo abaixo dos comandos: total dos 4 canais + valor estimado para usar a API Oficial, com explicação do cálculo centralizada e uma linha de espaço entre os textos.

**Dados / backend**
- Status real das sessões via WAHA/GOWS (`/api/sessions?all=true`; `WORKING` = conectado), com fallback se a consulta falhar.
- Contagens por `ops.attendances.session` (não por telefone do cliente): histórico, dia atual e janela selecionada.
- Totais e custos por período: **7 dias, 30 dias, 90 dias, 6 meses e 1 ano**, com seletor movido para o cabeçalho e sincronizado com o iframe via `setChannelPeriod`.
- Custo **API Oficial**: mensagens de serviço (respostas da empresa em até 24h após mensagem do cliente, agregadas por mês), franquia de **1.000 grátis/mês por número** e **R$ 0,035** por mensagem excedente; mensagens recebidas são gratuitas.
- Endpoint `/api/whatsapp-canais/metrics?dias=N` valida o período e retorna `totais` agregados dos 4 canais (`total_periodo`, `servico_periodo`, `gratuitas_periodo`, `mensagens_cobradas_periodo`, `custo_estimado`).
- Amostra validada em 30 dias: WhatsApp 1 **R$ 719,39**, WhatsApp 2 **R$ 359,73**, WhatsApp 3 **R$ 305,94**, Coletor **R$ 0,00**; total dos 4 canais **116.565 mensagens** e **R$ 1.385,06**. Em 7 dias: **18.583 mensagens** e **R$ 108,40**.

**Documentação e patches**
- `CANAIS_WHATSAPP_IPHONE_20270101.md` (todas as revisões), `CANAIS_WHATSAPP_4_APARELHOS_20270101.md`, patches `coletor-windows-20261231/canais_whatsapp_*.patch` e backups em `/home/backups/atualpecas/` (um diretório por revisão).

### 2.8 Conferência das tarifas Meta (pesquisa de 01/01/2027)
- Tabela oficial Meta (rate card BRL, vigente em 01/10/2026): Brasil — Marketing **R$ 0,3217**; Utility **R$ 0,035**; Authentication **R$ 0,035**; Service **R$ 0,035**; Meta Business Agent por tokens.
- 1.000 mensagens de serviço **entregues** grátis por número comercial/mês, sem acúmulo; cobrança da 1.001ª em diante. Apenas mensagens **entregues** são cobradas; mensagens do cliente são gratuitas; mensagens de serviço voltaram a ser cobradas em 01/10/2026.
- Conclusão: o cálculo do painel está aderente à tabela oficial. A fatura real pode ser **ligeiramente menor** (mensagens não entregues não são cobradas; janelas gratuitas de anúncios CTWA) ou **maior** apenas se houver impostos/BSP, marketing (R$ 0,3217) ou Meta Business Agent.
- Fontes: `https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing?locale=pt_BR` e `.../pricing/non-template-messages`.

---

## 3. Qual foi a melhor forma de fazer (método adotado)

1. **Isolamento absoluto antes de editar:** confirmar a stack/container-alvo (`atual-pecas-basic-panel-primary-1`) e não tocar em outras stacks, bancos ou projetos. Toda alteração de arquivo foi feita em cópia local revisada e só depois publicada no container.
2. **Backup before/after por revisão:** antes de cada deploy, salvar os arquivos atuais em `/home/backups/atualpecas/<revisao>/arquivo.before` e, após aplicar, salvar o `.after`; isso permite rollback exato e geração de patch.
3. **Uma alteração lógica = um commit + um patch + uma seção de documentação:** commits pequenos com Conventional Commits, patch em `coletor-windows-20261231/` e revisão descrita no documento da funcionalidade, com hashes SHA-256 no manifesto.
4. **Deploy atômico e cache-busting:** copiar arquivos para o container, ajustar `chown 1000:1000`, validar sintaxe (`py_compile`/`node --check`), reiniciar **somente** o container do painel, aguardar e conferir `/health`. Alterações em CSS/JS atualizam o parâmetro `?rev=` no `index.html` para evitar cache antigo.
5. **CSS escopado e específico:** o estilo Fiori foi limitado à classe `automatic-fiori-launchpad`; para o campo de função (que herdava regra global de `select.fiori-select`), a sobreposição foi declarada com seletor mais específico (`#app#app#app#app ... select.fiori-select`) em vez de espalhar `!important` ou estilos globais.
6. **Integração por iframe sem duplicar regra:** a tela Canais permanece em `whatsapp_canais_ui.py`; o cabeçalho da página-pai conversa com o iframe por funções explícitas (`setChannelPeriod` ↔ `mudarPeriodo`, `switchChannelPanel`). O iframe é transparente e autonomamente responsivo em `cqw`.
7. **Dados reais em vez de heurísticas:** status real no WAHA/GOWS, contagens no banco por sessão e janela de 24h, franquia mensal calculada por mês do calendário em `America/Sao_Paulo`, e validação do endpoint direto no container antes de conferir a UI.
8. **Validação objetiva no navegador:** além do screenshot, verificar via `evaluate` propriedades mensuráveis — posições `x/y`, alturas, `flex-direction`, `gap`, `scrollHeight == clientHeight`, clipping dos cartões, ausência de títulos, presença de textos e troca de período recalculando valores.
9. **Fonte oficial para tarifas:** consultar a página de preços da Meta, baixar o rate card oficial em BRL (planilha) e conferir a linha do Brasil, não depender de blogs ou estimativas.

---

## 4. Como evitar falhas em alterações e correções futuras

### Antes de alterar
- [ ] Ler `REGRA_VERSIONAMENTO_CRITICO.md`, `REGRA_PROIBICAO_ALTERACOES_RISCO.md` e o documento da área (`CANAIS_WHATSAPP_IPHONE_20270101.md`, `FIORI_LAUNCHPAD_ATENDIMENTO_AUTOMATICO_20270101.md`, `coletor-windows-20261231/LICOES_E_PREVENCAO.md`, `coletor-windows-20261231/DEPLOY_ROLLBACK.md`).
- [ ] `git fetch origin && git status && git diff` — confirmar branch, commits pendentes e não misturar arquivos não rastreados de outros projetos.
- [ ] Identificar exatamente a stack/container/arquivo-alvo e confirmar que outros projetos (`ponto7`, `servmil`, `abbade`, `logcol`, `portainer`, `bot-api`) não serão afetados.
- [ ] Criar backup `.before` do arquivo no container em `/home/backups/atualpecas/<nome-da-revisao>/`.
- [ ] Para mudanças de banco: preferir transação, testar em bloco com rollback, preservar dados históricos e nunca executar DDL destrutivo sem backup lógico.

### Durante a alteração
- [ ] Fazer uma mudança lógica por vez; salvar `.after` e gerar `diff -u` para patch versionado.
- [ ] Validar sintaxe: `python3 -m py_compile` (usar `PYTHONPYCACHEPREFIX=/tmp/pyc` no container) e `node --check` (arquivo com extensão `.js`).
- [ ] Em CSS: manter escopo (`.automatic-fiori-launchpad`, `.automatic-fiori-launchpad ...`), evitar seletores globais soltos e conferir especificidade contra regras globais existentes; não remover regras sem entender a cascata.
- [ ] Em chamadas de rede/lote (coletor): não segurar lock/transação do banco durante I/O; isolar erro por item; limitar concorrência; manter assinatura pública das funções.
- [ ] Em JS do painel: preservar funções globais usadas pelo HTML inline, usar `esc()` em conteúdo dinâmico e manter compatibilidade com o iframe (`location.search`, `window.self !== window.top`).
- [ ] Nunca imprimir segredos (tokens, senhas, chaves) em logs, docs ou commits.

### Antes de publicar
- [ ] Publicar somente os arquivos alterados no container-alvo; `chown 1000:1000`.
- [ ] Reiniciar somente o container do painel; conferir health `200 {"status":"ok","sessions":4}`.
- [ ] Atualizar `?rev=` de CSS/JS no `index.html` para forçar carga nova no navegador.
- [ ] Validar no navegador autenticado: recarregar com `ignoreCache`, checar console (ignorar apenas `/favicon.ico` 404 global), medir layout (`scrollHeight == clientHeight`, sem clipping, posições coerentes) e testar a interação principal (ex.: troca de período, alternância Canais/Fallback).
- [ ] Testar pelo menos uma função vizinha para garantir que o estilo/JS não vazou (ex.: outra função do Atendimento Automático mantém título/subtítulo e layout).
- [ ] Atualizar `MANIFEST_SHA256.txt` com hashes dos arquivos alterados e sincronizar cópias de documentação no servidor (`/master@192.168.0.152`).

### Git / GitHub / versionamento
- [ ] Commits atômicos em Conventional Commits (`feat(escopo): ...`, `fix(escopo): ...`), com data no final quando seguir o padrão do projeto.
- [ ] Atualizar `CHANGELOG.md` e `VERSION` a cada release; tags SemVer anotadas (`git tag -a v1.1.0 -m ...`).
- [ ] `git push origin master` **e** `git push origin <tag>`; conferir `git ls-remote origin refs/heads/master` e `refs/tags/<tag>` contra `git rev-parse HEAD`.
- [ ] Manter `INDICE_DOCUMENTOS.md`, `MANIFEST_SHA256.txt`, docs e patches no mesmo commit ou em commit imediatamente seguinte.

### Rollback rápido
- Código do painel: copiar o `.before` do backup correspondente para o container, `chown 1000:1000`, reiniciar apenas o painel e conferir health.
- Banco: restaurar dump/transação conforme runbook; para DDLs novas, remover objetos somente após confirmar que nenhum fluxo depende deles.
- Coletor Windows: restaurar `print_agent.py.before`, `windows_collector.py.before`, `static/print-agent*.before`; manter `AGENT_VERSION` e `$script:AgentVersion` iguais.
- Canais WhatsApp: cada revisão tem backup próprio em `/home/backups/atualpecas/` e patch em `coletor-windows-20261231/canais_whatsapp_*.patch`.

---

## 5. Riscos conhecidos e pendências

- **Notebook Windows `DESKTOP-R7R6ECC` offline** — aceite físico de impressão/rede permanece pendente de reconexão do agente; nada bloqueia as edições visuais/publicações atuais.
- **Custo estimado x fatura:** o painel mede mensagens de serviço enviadas dentro da janela de 24h; a Meta cobra apenas **entregues**. Falhas de entrega reduzem a fatura real; impostos/BSP ou mensagens de marketing podem aumentá-la.
- **Fuso da franquia:** a franquia mensal da Meta reinicia pelo fuso da conta de mensagens; o painel usa `America/Sao_Paulo`. Divergência de fuso desloca apenas a virada do mês.
- **Arquivos não rastreados:** `ponto7/`, `Organizacional/`, `START.md`, `ROLLBACK_GUIDE.md` etc. permanecem fora deste release e não foram alterados.

---

## 6. Anexo — Commits da versão 1.1.0 (de `de74121` até o commit desta release)

| Commit | Descrição |
|---|---|
| `ae29914` | feat(rede): busca TCP 9100 no agente + cadastro manual de impressoras IP no painel, impressão direta e documentação (agente v20261231.14) |
| `8a4d0c8` | feat(preventivo,cancelamento): teste de impressão no painel, alerta offline, polling adaptativo, diagnóstico de pré-requisitos e cancelamento de pedido com senha do financeiro (agente v20261231.15) |
| `c85b1b1` | fix(bot): aviso de fechamento do Ano Novo usa a mensagem promocional original (01/01 a 03/01, retorno 04/01) com backup, testes nas 3 sessões e rollback |
| `e816b47` | feat(painel,bot): menu Mensagens programadas em Atendimento Automático, datas em Brasília e entrega automática de campanhas restaurada |
| `855468c` | feat(painel): ficha e edição do cliente direto do pedido + chave reversível Assistente de coleta / somente impressão no WhatsApp 4 |
| `cc696bd` | feat(wa4): assistente de coleta Fase 1 com cliente técnico oculto, aliases, outbox e mesclagem/rollback de clientes |
| `2d8e48b` | fix(pedidos): número de pedido com 5 dígitos aleatórios únicos (10000–99999), nunca sequencial |
| `4bd9f36` | feat(ui): estilo Fiori Launchpad somente na página de Mensagens programadas |
| `abe9245` | fix(ui): revisão Fiori Launchpad cobre toda a aba Atendimento Automático e renomeia CSS |
| `a4e4283` | fix(ui): atualiza revs de management-panel.js e bot-panel.js para cache |
| `8d9f709` | fix(ui): ajusta contraste/largura dos campos e botões Fiori e evita títulos repetidos |
| `7435448` | fix(ui): Canais WhatsApp mostra os 4 aparelhos na mesma tela com grade compacta e contagem de 4 canais |
| `ed80702` | feat(ui): organiza tela de Configurações e valida todas as abas/funções |
| `a38340f` | fix(ui): 4 iPhones em Canais WhatsApp com moldura/proporção reais, usando toda a largura |
| `2268e71` | fix(ui): integra os 4 iPhones diretamente à tela (iframe transparente), amplia espaçamento e refina molduras |
| `0bdd3bc` | fix(ui): afina moldura dos iPhones mantendo ilha dinâmica, botões laterais e proporção real |
| `26fcc47` | fix(ui): botões laterais individuais e realistas nos iPhones (ação, volume, energia e câmera) |
| `6f73fb2` | fix(canais): usa status real das sessões WAHA/GOWS na tela Canais WhatsApp |
| `be13d53` | fix(canais): contagem real de mensagens por sessão/canal |
| `f63ef90` | fix(canais): altera rótulo Respostas do bot para Mensagens |
| `73f67ee` | fix(canais): remove selo Conectado dos cartões mantendo aviso de desconexão |
| `789f8df` | feat(canais): aumenta avatar das vendedoras e renomeia WhatsApp 4 para Coletor |
| `686506f` | feat(canais): exibe número conectado e custo estimado por número nos cartões |
| `f570a78` | feat(canais): totais dos últimos 30 dias no total/custo e somente mensagens do dia nos balões |
| `10cee96` | fix(canais): reduz a fonte do custo estimado nos cartões |
| `57d9acc` | feat(canais): custo estimado real por mensagens de serviço (R$ 0,035 acima de 1.000 grátis/mês) |
| `f06f6c1` | fix(canais): reduz saliência dos botões laterais dos iPhones |
| `2129efb` | fix(canais): remove redundâncias no cabeçalho |
| `af9245b` | fix(canais): remove títulos redundantes e coloca botões de função na mesma linha |
| `cb71c40` | feat(canais): seletor de período (7d/30d/90d/6m/1ano), Custos API Oficial, balões e comandos melhorados |
| `8477ed9` | feat(canais): renomeia botões para Canais/Fallback e coloca todos os comandos na mesma linha |
| `cdfa6ee` | perf(coletor): coleta páginas do WAHA em paralelo por remetente (até 8 workers) |
| `e0e3a4c` | feat(canais): resumo com total dos 4 canais e valor estimado da API Oficial conforme período |
| `25a7e47` | fix(canais): rótulo Selecione, campo reduzido e padronizado com período e botões |
| `bd5749b` | style(canais): espaço de uma linha entre resumo e explicação e textos centralizados |

**Documentação desta release:** `CHANGELOG.md`, `VERSION`, `RELATORIO_RELEASE_20270101.md`, `CANAIS_WHATSAPP_IPHONE_20270101.md`, `INDICE_DOCUMENTOS.md` e `coletor-windows-20261231/MANIFEST_SHA256.txt`.
