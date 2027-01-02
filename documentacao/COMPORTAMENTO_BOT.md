# Comportamento do Bot e do Coletor WhatsApp 4

**Versão do repositório:** 1.5.5  
**Data de referência:** 02/01/2027  
**Escopo:** `atual-pecas-basic-bot-api-1`, módulos montados em produção, WAHA/GOWS (sessões `atual`, `atual-02`, `atual-03`, `atual-04`), painel operacional (`print_agent.py` para o WhatsApp 4).

## 1. Canais, sessões e roteamento

| Sessão WAHA | Canal | Uso | Webhook / entrada |
|---|---|---|---|
| `atual` | WhatsApp 1 | Atendimento automático (consulta de catálogo) | `http://atual-basic-api:8000/webhooks/waha` (evento `message`) → HAProxy `bot-router` → bot-api |
| `atual-02` | WhatsApp 2 | Atendimento automático | idem `atual` |
| `atual-03` | WhatsApp 3 | Atendimento automático | `http://atual-filtro-eventos-03:8095/webhooks/waha` → filtro de eventos → bot-api |
| `atual-04` | WhatsApp 4 (Coletor) | Pedidos das vendedoras, assistente de coleta e opções clicáveis | Sem webhook; o painel consulta periodicamente via `print_agent.py` |

- `atual-basic-api` é o alias Docker do `bot-router` (HAProxy) que encaminha ao `bot-api:8000`.
- O bot-api expõe: `GET /`, `GET /health`, `GET /readyz` (Postgres + Redis), `POST /atender`, `POST /webhooks/waha`, `POST /internal/bot-console/preview`, `/api/notificacoes` (GET/PUT) e rotas de `micro_auth` quando habilitadas.
- Engine WAHA em produção: GOWS (`WHATSAPP_DEFAULT_ENGINE=GOWS`), eventos `message`, sem download de mídia. `/api/sendList` é suportado; `/api/sendButtons` é legado e não é usado.
- O atendimento automático das sessões 1–3 responde somente mensagens textuais recebidas (`fromMe=false`), em conversa privada (`@c.us`, `@s.whatsapp.net` ou `@lid`). Mensagens de grupo (`@g.us`), `status@broadcast`, newsletter, mídia sem texto, mensagens próprias e mensagens sem chat_id são ignoradas.
- Deduplicação de eventos WAHA por `session:message_id` por 180 segundos (Redis com fallback em memória) e descarte de eventos antigos/expirados evitam resposta duplicada e resposta atrasada.
- O fluxo de **carrinho/fechamento de pedido pelo chatbot está desativado** (`PEDIDOS_DESATIVADOS`); o bot permanece para consulta de catálogo, horários, saudações, separação/reserva quando aplicável e atendimento básico. Pedidos de vendedoras entram pelo WhatsApp 4 (coletor), não pelo chatbot.

## 2. Pipeline de uma mensagem (sessões 1–3)

1. **Webhook/transporte:** evento `message` chega ao bot-api (direto ou via filtro da linha 3). Evento inválido/antigo é descartado.
2. **Filtros de entrada:** ignora `fromMe`, grupos, status/broadcast/newsletters, mídia não textual e mensagem sem texto. Extrai apenas `body`/`text` novo (não interpreta texto citado/`replyTo` como intenção; mensagem inteiramente entre aspas é ignorada).
3. **Controle humano/continuidade (`HUMAN GATE`):** antes de responder, verifica pausa humana por sessão+chat (`ops.bot_human_pauses`), atendimento em modo `HUMAN` (`ops.chat_controls`) e pendências em andamento. Em pausa/modo humano ou falha de consulta, o bot **não responde** (fail closed). O retorno ao bot ocorre por ação humana (resolver pendência ou devolver conversa ao bot).
4. **Saudação:** reconhece `bom dia`, `boa tarde`, `boa noite`, `oi`, `olá`, `opa` etc. Saudações puras recebem uma saudação por período do dia (manhã 05–12, tarde 12–18, noite 18–05) com cache por sessão/chat/período para não repetir a cada mensagem; durante pausa humana pode ser enviado aviso de continuidade sem transportar conteúdo do cliente.
5. **Pergunta de horário:** perguntas sobre horário/abertura/fechamento/almoço recebem o texto oficial de horários:
   > De segunda a sexta, atendemos das 8h30 às 18h30, com almoço das 12h às 13h.  
   > Aos sábados, das 8h30 às 15h, com almoço das 12h às 12h30. Domingo não abrimos.
6. **Intenção/escopo:** mensagens sem pista comercial não entram na consulta de catálogo e seguem ao fallback seguro. Pistas incluem tipos de peça conhecidos (tela, bateria, placa, conector, câmera, capa, película, fone, carregador etc.), marca detectada, modelo presente no índice e aliases ativos do painel (`alias-match`).
7. **Consulta de catálogo:** roteia família/categoria (banco do painel), extrai modelo/marca/qualidade/cor/aro quando presentes, consulta produtos elegíveis e monta a resposta.
8. **Fallback:** quando não há resposta segura (sem produto, ambíguo, fora do escopo ou falha), responde `Vou Verificar` (texto canônico), registra fallback e cria/atualiza pendência para atendimento humano; a conversa entra em pausa até ação humana.
9. **Envelope final:** a resposta enviada é montada com saudação do período + aviso de horário/almoço/fechamento programado (quando ativo) + eventual aviso de pedido/restrição + corpo da resposta + campanha programada ativa (antes do rodapé, sem duplicar) + rodapé permanente obrigatório.

## 3. Horário comercial, almoço e fechamentos programados

- Fuso: `America/Sao_Paulo` (Brasília).
- Horário comercial: segunda a sexta **08:00–18:30**; sábado **08:30–15:00**; domingo fechado. (O texto de resposta ao cliente informa atendimento a partir das 8h30.)
- Almoço: segunda a sexta **12h–13h**; sábado **12h–12h30**. Avisos: “Estamos fechados para almoço desde as 12h. Voltamos hoje às 13h!” (ou 12h30 no sábado).
- Fora do horário normal: aviso “A loja está fechada agora. Voltamos hoje/amanhã/na segunda-feira às 8h30!” conforme o dia.
- **Importante (estado atual do código):** o bloqueio global de atendimento fora do horário está desativado de propósito (`_ATUAL_HORARIO_BLOQUEIO_ATIVO = False`) para manter o serviço disponível; ainda assim, os avisos de horário/almoço/fechamento são inseridos nas respostas conforme a regra. Existem números internos de exceção de horário no código; não alterar essa lista sem necessidade.
- **Fechamentos programados** (`app_settings.bot_fechamentos_programados_v1`): lista de períodos `{inicio, fim, programa_id, aviso}`. Enquanto `inicio <= agora < fim`, `aviso_fechamento` retorna a mensagem original do programa promocional configurado (`programa_id`) ou o texto de segurança `aviso`; ao expirar, o comportamento normal volta automaticamente sem reiniciar.
- No fallback durante fechamento programado vigente, o bot envia **somente** a mensagem configurada de fechamento (não envia `Vou Verificar` junto), mantendo o registro interno de fallback/pendência; ao expirar, volta ao fallback único `Vou Verificar`.
- Exemplo configurado no Ano Novo 2027: fechamento de 01/01 00:00 a 04/01 00:00 BRT usando o programa #1 (“Fechamento Ano Novo”), com a mensagem original (fechado 1º e 2 de janeiro, retorno 4 de janeiro em horário normal).

## 4. Consulta de catálogo e resposta comercial

### 4.1 Fonte e atualização
- O catálogo do bot vem **exclusivamente do banco do painel** (`panel_catalog_source = database`, `BOT_CATALOG_LIVE_CUTOVER=1`). Não há lista paralela fixa de produtos/categorias no bot.
- Categorias, termos de normalização, produtos, preço, disponibilidade, modelos compatíveis, apelidos de busca do produto (`metadata.search_tags`) e apelidos cadastrados (`bot_product_aliases`) são lidos nas telas do painel.
- Alterações cadastradas no painel (categoria, termo, apelido, produto, disponibilidade) valem na próxima mensagem, **sem reiniciar o bot-api**; o cache de padrões é invalidado quando a assinatura do índice muda.
- A primeira consulta após reinício pode demorar mais (aquecimento de índices do catálogo/legado); consultas aquecidas ficam em poucos segundos.

### 4.2 Elegibilidade
O bot só cota produto:
- ativo (`active=true`);
- com preço preenchido > 0;
- com `availability_label` normalizada `DISPONÍVEL`/`DISPONIVEL`;
- em categoria atendida (ativa, `bot_enabled` efetivo e visível no catálogo de Pedidos);
- não excluído por regra de visibilidade do bot.

Produto fora desses critérios não é oferecido; pode gerar pergunta de marca/modelo ou fallback, conforme o caso.

### 4.3 Roteamento de famílias e modelos
- **Termos de normalização da categoria** (`normalization_tags`) e nome da categoria roteiam a família; o alias mais longo vence e, em empate de tamanho, a categoria mais profunda.
- Famílias novas criadas/habilitadas nas telas passam a ser atendidas pelo painel dinamicamente, sem editar lista fixa de código.
- Categorias com vínculo de aparelho exigem identidade/modelo compatível; regras de qualidade, cor, aro/borda e variantes são aplicadas sobre o produto.
- Modelos: nome do aparelho, códigos de fábrica/aliases (`device_model_aliases`) e faixas de modelo são usados para desambiguar; modelos compartilhados podem gerar pergunta de marca ou lista de opções.
- Telas e baterias usam o mesmo banco do painel, preservando os fluxos/formatos conhecidos de cotação dessas famílias.
- Se a mensagem não indica marca e há mais de uma marca compatível, o bot pergunta a marca; se não há modelo suficiente, pergunta o modelo; em ambiguidade não resolvida, usa fallback seguro.

### 4.4 Apelidos de produtos (operador)
- O painel mantém `bot_product_aliases` (aba **Apelidos de produtos**): lista de apelidos ativos por produto, normalizados removendo acentos/pontuação.
- Também valem como apelido os `search_tags` do produto e o próprio nome do produto no índice.
- Endpoint leve `GET /api/bot/panel-catalog/alias-match?q=...` confere apelidos ativos e `normalization_tags`/nomes de categorias ativas para a guarda de escopo.
- Precedência prática: termo de categoria/nome de categoria roteia família; nome de produto e apelido roteiam e filtram o SKU; alias mais longo vence; busca no painel consulta nome, descrição, código, SKU, código de fabricante, nome comercial, `search_tags` e `bot_product_aliases`.
- Em categoria de acessórios/texto, a busca exige todos os tokens com fronteira de palavra; em categorias com modelo, combina identidade do produto + apelidos; se a busca principal retornar zero em categorias de fallback textual, tenta busca textual por tokens.
- Apelidos de operador em telas/baterias apontam o SKU específico; sem apelido, o fluxo normal de tela/bateria continua.

### 4.5 Formato de resposta
- Resposta encontrada típica:
  ```
  Tem Sim

  NOME DO PRODUTO

  * QUALIDADE/FORNECEDOR/VARIANTE - R$ 00,00
  * QUALIDADE/FORNECEDOR/VARIANTE - R$ 00,00
  ```
  (quando aplicável, complemento de disponibilidade/observação; sempre com o rodapé permanente no envelope final).
- O bot só informa preço/disponibilidade de produtos elegíveis; não promete estoque sem contagem/confirmação quando a regra impedir.
- Quando há várias opções do mesmo produto (qualidades/fornecedores/cores/variantes), lista as opções e permite escolha por número/preço quando o fluxo suportar.
- Quando não encontra ou não entende, responde `Vou Verificar` e registra a pendência para uma pessoa; não inventa preço, produto ou disponibilidade.

## 5. Saudações, cortesias, reações e palavras-chave

- Saudação pura não dispara consulta; recebe saudação do período e fica registrada para não repetir no mesmo período.
- Agradecimentos/reações podem ser configurados no painel em **Painel e respostas → Respostas** (`bot_keyword_rules`): tipo `reacao` ou `agradecimento`, palavras-chave (uma por linha/vírgula, até 50), modo `exato` ou `contem`, resposta, prioridade de 1 a 999 (menor executa primeiro), ativa/inativa, descrição.
- Regras são lidas a cada mensagem; aplicação da configuração em até 5 segundos. Se uma mensagem contém saudação/agradecimento + consulta real, o agradecimento é removido das bordas e a consulta é processada.
- O painel permite criar reação a partir de um fallback coletado, associar/editar regra e testar prévia; conflitos de regra para o mesmo gatilho são bloqueados.
- **Mensagens programadas** e **rodapé** são aplicados no envelope final (seção 6).

## 6. Promoções programadas, rodapé e coleta de fallback

### 6.1 Mensagens programadas
- Gerenciadas em Configurações → Atendimento Automático → **Mensagens programadas** e em **Painel e respostas → Mensagens programadas**.
- Até 5 programas independentes com texto (até 2.000 caracteres), imagem opcional (JPEG/PNG/WebP/GIF até ~3 MB), início/fim em Brasília, janela `send_after`/`send_before`, regra `first_contact`, `first_morning`, `first_afternoon`, `first_night` ou `all_messages`, repetição em dias (1–365), salvar/programar/pausar e estatísticas.
- Entrega **automática junto às respostas** do bot, nunca em massa: a mensagem entra antes do rodapé, uma vez por cliente/sessão dentro da regra/frequência (`promotional_sent_log`); imagem pendente é enviada via `/api/sendImage` uma vez.
- Programa futuro ativa sozinho na data inicial; data final anterior à inicial é rejeitada.

### 6.2 Rodapé permanente
- Chave `app_settings.mensagem_promocional`; obrigatório, não pode ficar vazio; texto padrão restaurável pela tela.
- Incluído em todas as respostas encontradas (e respostas em geral pelo envelope `_texto_para_cliente`/`_aplicar_campanha_no_texto`), sem duplicar; não é aplicado no cupom térmico.

### 6.3 Coleta de fallbacks
- `bot_fallback_coleta` (padrão ativo) controla a gravação em `bot_fallback_audit` (mensagem, gatilho, telefone, sessão, data/hora).
- Tela **Painel e respostas → Mensagens coletadas / Resumo da coleta** mostra histórico, análise diária, gatilhos frequentes e sugestões; permite exportar CSV e limpar registros (com auditoria/controle de admin).
- Tela **Canais WhatsApp → Fallback** lista os 100 fallbacks mais recentes e permite limpar; o fallback não bloqueia novas mensagens; só pausa humana explícita pausa o bot.
- Coleta e fallback não enviam mensagem adicional ao cliente além do texto canônico `Vou Verificar` (ou mensagem de fechamento temporária, se vigente).

## 7. Pausa humana, pendências e continuidade

- Resposta `Vou Verificar` cria/atualiza pendência de ajuda para atendimento humano (`ops.help_pendings`), grava observador de fallback e entra em pausa da conversa naquela sessão/canal (`ops.bot_human_pauses`).
- A pausa só é liberada por ação humana no mesmo canal (resolver pendência, iniciar/intervir no grupo ou devolver ao bot); mensagens novas e o relógio não liberam automaticamente.
- Modo `HUMAN` em `ops.chat_controls` pausa o bot na conversa; se atribuído a colaborador ativo, permanece; sem operador, expira pelo timeout configurável (`HUMAN_MODE_TIMEOUT_MINUTES`, padrão 60 min) e o bot retoma.
- Enquanto pausado, mensagens do cliente continuam registradas para o atendimento humano; pode ser enviado aviso de continuidade (sem copiar conteúdo do cliente) quando aplicável.
- Se a consulta de pausa/continuidade falhar, o bot **não responde** (fail closed), para não atropelar atendimento humano.
- Follow-up do cliente sobre pendência (“tem retorno?”, “conseguiu ver?”) recebe aviso de que a equipe está verificando, sem nova consulta de catálogo.

## 8. Regras de visibilidade e organização do catálogo do bot

- **Categorias atendidas** (Configurações → Atendimento Automático → Categorias atendidas): ativar/desativar categoria e subcategorias; status “fluxo atual do banco do painel”; produto count considera produtos ativos com preço > 0 e disponibilidade válida.
- **Produtos exibidos** (`bot_catalog_visibility_rules`): regras `include` ou `exclude` por fornecedor, categoria, marca, qualidade, fabricante ou produto; regras ativas podem restringir o que o bot exibe, além dos critérios de elegibilidade.
- **Relacionamentos:** qualidades de peça × fornecedores (N:N, com padrão por qualidade) usados no cadastro/catálogo.
- **Fallbacks e atendimento:** liga/desliga coleta de fallbacks, revisão de atendimento, exportação/limpeza; consulta resumo diário.
- **Testar conversa / BOT (Chat de consultas):** console de prévia usa o mesmo runtime do bot em modo captura, sem enviar mensagens reais e sem gravar atendimento comercial; útil para validar `tela a51`, apelidos, categorias novas, horários e fallback.
- **Canais WhatsApp:** status real das sessões no WAHA (`WORKING` = conectado), números, métricas por período, custos estimados de API Oficial, ações Desligar/Conectar, foto de perfil real e auditoria de fallbacks. O iframe embutido dos 4 iPhones tem largura máxima de 860 px centralizada (revisão 29) para não crescer em monitores largos.

## 9. WhatsApp 4 — coletor de pedidos e assistente

O WhatsApp 4 (`atual-04`) não é atendido pelo bot de catálogo; é operado pelo painel (`print_agent.py`), que consulta periodicamente as mensagens da sessão no WAHA.

### 9.1 Entrada e triagem
- Remetentes autorizados (`print_agent_settings.senders`) são vendedoras: mensagem com formato de pedido é tratada como **pedido pago** (seção 8 das Regras Comerciais).
- Mensagens de outros números/testes, conversas sem formato de pedido, mídia e mensagens antigas ficam em conferência sem efeito comercial; duplicatas por `message_id` e listas repetidas (vendedora normal) são bloqueadas.
- Mensagens válidas de pedido geram pedido, checkout, baixa única de estoque, evento, snapshot de cupom e fila de impressão em uma transação; qualquer erro reverte tudo.

### 9.2 Assistente de coleta
- Antes de imprimir (ou em paralelo, sem bloquear a venda), tenta identificar cliente por telefone (inclusive aliases), depois por nome/nome comercial/aliases de clientes ativos.
- Resultados:
  - **telefone único:** vincula, marca verificado, salva aliases;
  - **nome único não verificado:** imprime e envia confirmação única (1-Sim / 2-Corrigir nome / 3-Informar telefone);
  - **não encontrado ou ambíguo:** pedido vai para o cliente técnico oculto `WA4 — Cadastro em verificação`, imprime normalmente e envia mensagem pedindo telefone com DDD ou `1` para seguir sem telefone.
- Sessões de verificação duram 20 minutos, são substituídas por nova mensagem de pedido do mesmo remetente e respondidas antes de caírem na fila manual; respostas são deduplicadas (`message_id`) e podem religar pedidos técnicos pendentes do mesmo remetente/nome quando o telefone é localizado.
- Mensagens do assistente ficam em `wa4_assistant_outbox` com status/attempts/last_error e são enviadas via WAHA (sessão `atual-04`): texto por `/api/sendText`; listas por `/api/sendList` com fallback automático para texto legível.

### 9.3 Perguntas clicáveis e atualização do checkout
- Após pedido novo, envia lista **Pedido #N · Como o cliente vai receber?** com `Retirada` e `Uber`.
- Se a forma de pagamento já veio na mensagem (`pix`/`dinheiro`), não pergunta pagamento; caso contrário, após a resposta de entrega envia **Pedido #N · Forma de pagamento?** com `Pix` e `Dinheiro`.
- Aceita clique ou texto digitado, normaliza acentos e prioriza essas respostas sem descartar sessão de verificação de cliente em andamento.
- Atualiza checkout (`pickup_method`, `pickup_notes`, `payment_method`, `cash_received`, `cash_change`), snapshot do cupom da fila e grava auditoria; pedido permanece pago/pronto e nunca é bloqueado enquanto a vendedora não responde.
- Trigger de imutabilidade WA4 só permite `nao_informado → pix|dinheiro` com prova no metadata (`wa4_payment_choice`, `wa4_payment_question_answered`); qualquer outra alteração é rejeitada.

### 9.4 Chave de modo somente impressão
- `GET/PUT /api/print-agent/collection-assistant` controla `app_settings.wa4_collection_assistant_v1`.
- Desligada: novas mensagens WA4 vão para conferência “Somente recepção” (sem pedido, sem estoque, sem assistente); pedidos/cupons existentes e impressões continuam funcionando.

### 9.5 Admin de testes e treino
- Número admin de testes final 666 segue fluxo real com marcação `admin_test=true`, cupom e cancelamento com estorno de estoque no painel.
- Números de treino (`WA4_TEST_SENDERS`) geram cupom/aprendizado sem valor comercial; o remetente 666 não pode ser marcado como treino.

## 10. Boas práticas e checklist de alteração do bot

1. **Mudou regra de catálogo?** Ajustar dados nas telas do painel (categoria, termos de normalização, produto, preço, disponibilidade, apelido); preferir isso a listas fixas no código.
2. **Novo termo genérico de peça:** incluir em `_TERMOS_PECA_CONHECIDA` (`waha.py`) e, se for categoria textual, avaliar `NON_DEVICE_SEARCH_CATEGORY_KEYS`/`TEXT_SEARCH_FALLBACK_CATEGORIES` no painel.
3. **Nova categoria/família:** cadastrar categoria com `normalization_tags`, `active=true`, `bot_enabled=true`, produtos elegíveis e visibilidade em Pedidos; testar alias-match/prévia.
4. **Apelido de produto:** cadastrar frases reais do cliente na aba Apelidos de produtos; testar próxima prévia sem reiniciar.
5. **Sempre testar pelo fluxo real de prévia/console** (`_processar_evento_waha_impl`/console do painel), não apenas função isolada; não enviar mensagens reais a clientes durante testes.
6. **Nunca** alterar pausa humana/continuidade sem teste dedicado; manter fail closed.
7. **Backup, versionamento, health/readyz:** seguir `MINI_GIT.md`; após deploy do bot-api conferir `/health`, `/readyz` e logs sem `Traceback`/`ImportError`/`TypeError`/`HUMAN_LOCK` inesperado.
8. **Não usar listas paralelas fixas** para produtos/categorias; a fonte comercial é o banco do painel.
9. **Mensagens programadas/rodapé/fechamentos:** alterações valem em até ~60 s por cache; validar sem envio real.
10. **Dúvida sobre preço/disponibilidade:** o bot deve usar fallback seguro (`Vou Verificar`) e nunca inventar dados.
