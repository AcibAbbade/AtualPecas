# Documentação Completa — Atual Peças (atual-pecas-basic)

**Versão do repositório:** 1.5.5  
**Data de consolidação:** 02/01/2027  
**Arquivo consolidado:** reúne `documentacao/REGRAS_COMERCIAIS.md`, `documentacao/COMPORTAMENTO_BOT.md`, `documentacao/CONSTRUCAO_SISTEMA.md`, `documentacao/MINI_GIT.md`, `documentacao/ROADMAP.md`, `documentacao/SITE_MAP.md` e o índice `documentacao/README.md` em um único documento.

## Sumário

1. [Regras Comerciais](#regras-comerciais)
2. [Comportamento do Bot e do Coletor WhatsApp 4](#comportamento-do-bot-e-do-coletor-whatsapp-4)
3. [Construção do Sistema](#construção-do-sistema)
4. [Mini Git do Projeto](#mini-git-do-projeto)
5. [Roadmap](#roadmap)
6. [Site Map](#site-map)
7. [Portal da documentação (README)](#portal-da-documentação-readme)

---


---

<a id="regras-comerciais"></a>

# Regras Comerciais — Atual Peças

**Versão do repositório:** 1.5.5  
**Data de referência:** 02/01/2027  
**Escopo:** stack `atual-pecas-basic` (painel operacional, banco `atual_pecas_bd`, bot-api/WAHA e coletor WhatsApp 4).

> Este documento é a referência funcional das regras comerciais do sistema. Onde houver detalhe técnico de implementação, prevalecem o banco e o código em produção, versionados em `coletor-windows-20261231/` e no snapshot `reconstrucao/20270102/`.

## 1. Princípios gerais

1. **O banco do painel é a fonte única do catálogo comercial.** Não existe lista paralela fixa de produtos/categorias para o bot; categorias, termos de normalização, produtos, disponibilidade, preços e apelidos são mantidos nas telas do painel.
2. **Histórico comercial é preservado.** Pedidos, devoluções, trocas, garantias e cupons usam snapshots de cliente, produto, fornecedor e valores da época. Preço atual do catálogo nunca substitui valor pago histórico.
3. **Estoque físico é separado de preço e disponibilidade comercial.** Preço, disponibilidade e vínculo de fornecedor não são alterados por movimentação de estoque; estoque só muda por fluxo auditado.
4. **Pagamento, reserva e saída física são etapas distintas.** Confirmar pagamento não entrega; entregar é o evento que gera a saída física do estoque (com as exceções explícitas do WhatsApp 4 e da venda direta de balcão).
5. **Operações críticas são transacionais e auditadas.** Criação/entrega de pedido, baixa/estorno, devolução/troca, crédito, cupom, contagem, compra, cancelamento e alterações administrativas gravam eventos em `audit_events` e/ou histórico próprio.
6. **Nada é apagado silenciosamente.** Produtos e clientes são arquivados/desativados; categorias sem produtos podem ser arquivadas; exclusões quando existem são recuperáveis ou mantêm auditoria.
7. **Permissões são aplicadas no servidor.** A interface apenas oculta o que o nível de acesso não permite; rotas desconhecidas negam acesso por padrão (`panel_auth.py`).
8. **Valores monetários** são tratados em reais com duas casas decimais; quantidades aceitam até três casas decimais quando aplicável.

## 2. Catálogo e produtos

### 2.1 Categorias e política de exibição
- Categorias são uma árvore (`product_categories`: raiz → subcategorias) e podem estar **ativas** ou arquivadas.
- Cada categoria possui:
  - `bot_enabled`: libera a família para o atendimento automático; a habilitação efetiva depende também da categoria superior e de a categoria estar ativa;
  - `normalization_tags`: sinônimos/termos usados pelo bot para reconhecer a família;
  - `minimum_stock_default` e `monitor_stock`: mínimo padrão e monitoramento na lista de compras (herdados pela árvore quando aplicável).
- Categorias só podem ser arquivadas quando não possuem produtos e quando não são categoria legada/protegida; categorias arquivadas podem ser reativadas.
- A visibilidade do catálogo em **Pedidos** (`order_catalog_category_visibility_overrides` e políticas de marca) pode ocultar categorias/marcas apenas do catálogo de vendas, sem alterar produtos, estoque ou histórico.
- Regras de visibilidade do bot (`bot_catalog_visibility_rules`) podem incluir ou excluir produtos por fornecedor, categoria, marca, qualidade ou fabricante.

### 2.2 Cadastro de produto
- O produto é identificado por: nome, categoria principal, categoria(s) secundária(s) da mesma família, fabricante/aparelho compatível, marca, qualidade, versão/classe, código do fornecedor, código do fabricante (MPN), código de bateria (somente categoria Baterias), tipo de aro/borda/cor (somente telas), modelos de aparelho compatíveis e fornecedores vinculados.
- **Duplicidade bloqueada:** é rejeitado cadastro/clonagem com a mesma identidade comercial (nome normalizado + categoria + marca/fabricante + qualidade + versão + códigos + aro/borda/cor + modelos + fornecedores). Clonar um produto exige alterar pelo menos um atributo de identidade e informar estoque inicial e estoque mínimo da cópia.
- **Código do produto** é gerado pelo sistema conforme categoria/fabricante (sequência por família); código de barras, SKU e códigos de fabricante não podem colidir com outro produto.
- **Preço e disponibilidade:** produto novo sem preço recebe disponibilidade `Indisponível`; alternar preço para zero/ausente também força indisponibilidade. Venda e bot consideram produto ativo, preço válido e disponibilidade compatível.
- **Estoque inicial e mínimo** são obrigatórios no cadastro. O estoque inicial marca a contagem inicial; sem contagem registrada o produto é considerado “não contado”.
- **Contagem e saldo** mudam somente por endpoints de movimentação, contagem física/conferência ou efeitos transacionais de pedido/devolução/troca/reposição.
- **Custo de aquisição** só é visível e editável por administradores/delegados; é omitido para vendedores pelo `cost_guard`. O financeiro controla custo por tela própria com senha e auditoria.
- **Garantia padrão** do produto fica em `metadata.default_warranty_days`; quando ausente, o pedido usa sugestão de 90 dias. A garantia emitida aceita cobertura de 1 a 3650 dias.
- **Fotos**: JPEG válido de até 96 KB, armazenado como foto gerencial do produto.
- **Apelidos de busca**: o produto pode ter `metadata.search_tags` (até 30 tags, 100 caracteres cada) usadas na busca do painel e pelo bot.
- **Apelidos de produtos do bot** (`bot_product_aliases`): cadastro manual por produto com apelido ativo, único por produto/apelido normalizado; usado pelo bot sem reiniciar (lido a cada mensagem).
- Produtos gerenciados por fonte externa/sincronizada não podem ser editados manualmente; produtos são arquivados/reativados em vez de excluídos.
- Produto inativo não pode ser vendido, reservado, cotado pelo bot nem usado como substituto em troca.

### 2.3 Catálogo exibido e fonte
- A produção opera com **catálogo comercial no banco do painel** (`panel_catalog_source_settings`: fonte banco, cutover ativo). A importação de planilhas está pausada; o bot exige autoridade de banco (`BOT_CATALOG_LIVE_CUTOVER=1`, preflight aprovado).
- O catálogo operacional legado (Sheets) permanece apenas como referência histórica/compatibilidade; recursos de reserva, mínimo, contagem e catálogo do bot usam o banco do painel.

### 2.4 Elegibilidade para o bot
Um produto só é cotado pelo bot quando **todos** os critérios são atendidos:
1. `active = true`;
2. `price` preenchido e maior que zero;
3. `availability_label` normalizada em `DISPONÍVEL`/`DISPONIVEL`;
4. categoria atribuída (principal ou secundária) ativa, visível em Pedidos e com caminho habilitado para o bot (`bot_enabled` efetivo);
5. produto não excluído por regra de visibilidade do bot.

### 2.5 Fornecedores e relacionamentos
- Fornecedores são cadastrados/ativos e vinculados ao produto com indicação de fornecedor principal, código do fornecedor (ex.: WEFIX) e custo de compra quando aplicável.
- O fornecedor da compra é gravado no item do pedido e usado em devoluções/trocas, fila de fornecedor e garantias.
- Relacionamentos **qualidade × fornecedor** permitem indicar fornecedores compatíveis por qualidade, com um padrão por qualidade; um fornecedor pode atender várias qualidades.
- O bot/relatórios podem se beneficiar dos vínculos, mas não criam cadastros paralelos.

## 3. Clientes, aliases e créditos

### 3.1 Cadastro e identificação
- Cliente exige nome, WhatsApp válido com DDD e código numérico gerado ao salvar; nome comercial/loja, e-mail, endereço e observações são opcionais.
- Telefone normalizado é único entre clientes ativos e também não pode colidir com aliases de telefone de outro cliente.
- Situações do cliente: **ativo**, **bloqueado**, **arquivado** e **mesclado**. Clientes bloqueados/arquivados/mesclados não entram na busca automática do WhatsApp 4 nem em reservas/vínculos normais; mesclado só pode ser alterado no cadastro principal.
- Alterações cadastrais valem para novos pedidos e para reconhecimento futuro; pedidos já registrados mantêm os snapshots da época.
- A edição de nome/nome comercial/telefone preserva os valores antigos como aliases (`contact_aliases`: nome, comercial, telefone, normalizados) para reconhecimento futuro.
- **Mesclagem manual de clientes** (permissão `customers:update`):
  - exige dois clientes ativos diferentes e recusa o cliente técnico do WA4;
  - recusa telefone que pertença a terceiro;
  - transfere pedidos, devoluções, créditos, reservas de numeração, casos, interações, orçamentos, fila de trocas, garantias, sessões WA4 e cria aliases do secundário no principal;
  - reordena lançamentos de crédito recalculando `balance_after`; qualquer saldo negativo interrompe a operação;
  - marca o secundário como inativo/mesclado com auditoria `customer_merged` e IDs movidos;
  - **Desfazer mesclagem** devolve somente os IDs transferidos, restaura o secundário, remove aliases copiados, recalcula créditos e audita `customer_merge_rolled_back`.
- O **cliente técnico oculto do WA4** (`WA4 — Cadastro em verificação`, telefone técnico, `metadata.wa4_technical_customer=true`) é único, não aparece em listas/buscas/duplicatas/créditos/mesclagem e só é acessível pelo vínculo direto do pedido.
- A ficha do cliente pode ser aberta/editada a partir do pedido; a edição não reescreve o snapshot histórico do pedido.

### 3.2 Créditos do cliente
- Extrato em `customer_credit_entries` com tipos `credito` (entrada), `compra` (uso em pedido) e `retirada` (devolução em dinheiro), sempre com `balance_after`.
- O saldo nunca pode ficar negativo; todo lançamento exige valor positivo em reais/centavos.
- `retirada` é idempotente por `request_id`: repetir a mesma solicitação devolve o mesmo lançamento; mesma chave com valor diferente retorna conflito.
- Uso de crédito no pedido:
  - só para cliente cadastrado ativo;
  - o saldo deve ser oferecido ao cliente e a decisão registrada (`usar` ou `recusado`);
  - `payment_method='credito'` exige que o crédito cubra todo o valor devido;
  - se o crédito for usado e cobrir todo o pedido, a forma de pagamento deve ser `credito`;
  - o uso gera lançamento `compra` vinculado ao pedido.
- **Crédito em devolução/troca** (em vez de cupom em dinheiro):
  - só para pedido elegível: pedido de origem WhatsApp entregue por **motoboy** com aviso de crédito registrado no checkout (`credit_notice_at`); a opção precisa ter sido oferecida e reconhecida no caixa;
  - somente quando há valor positivo a devolver (diferença financeira negativa para o cliente);
  - exige consentimento expresso do cliente (texto mínimo de 5 caracteres) e `credit_request_id`;
  - se `refund_requires_manager_approval` estiver ativo, o crédito exige permissão `returns:refund.authorize` (gerente);
  - o crédito encerra a devolução/troca como `concluida` e impede emissão de cupom de reembolso em dinheiro para o mesmo processo.

## 4. Pedidos, reservas, pagamentos e entrega

### 4.1 Número e identidade do pedido
- Novos pedidos recebem número aleatório único de **5 dígitos (10000–99999)** via `customer_order_number_ledger` e função `next_customer_order_number_5digits()`, nunca sequencial.
- Pedidos históricos (números antigos, ex.: 1–249) são preservados e não são renumerados.
- Reserva de número (`POST /api/orders/next-number`) é idempotente por `request_idempotency_key`; reservas antigas com menos de 5 dígitos são regeneradas ao serem reutilizadas.
- Inserções diretas (ex.: entrada de pedidos do bot) também herdam o número de 5 dígitos pelo default do banco.
- Pedido exige cliente ativo com telefone, itens (produto do catálogo ou item manual descrito), origem (`painel`, `whatsapp`, `bot`, `balcao`, `outro`) e não permite prazo desejado no passado.
- Itens guardam snapshot de nome, SKU, quantidade, unidade, preço de venda, fornecedor, atributos e observações; o valor efetivamente pago é gravado no checkout/entrega.
- Pedido criado com `request_idempotency_key` repetido devolve o pedido existente do mesmo cliente; mesma chave para outro cliente retorna conflito.

### 4.2 Situações e transições
- Status do pedido: `rascunho`, `solicitado`, `confirmado`, `separando`, `pronto`, `entregue`, `cancelado`.
- Transições permitidas: `rascunho→solicitado/cancelado`, `solicitado→confirmado/cancelado`, `confirmado→separando/cancelado`, `separando→pronto/cancelado`, `pronto→entregue/cancelado`; `entregue` e `cancelado` são finais.
- Status de item: `solicitado`, `reservado`, `separando`, `pronto`, `entregue`, `indisponivel`, `cancelado` com transições próprias; item `entregue`/`cancelado`/`indisponivel` são finais.
- O status `pronto` só é liberado pela confirmação de pagamento (checkout) — não por alteração manual de status; o status `entregue` só é registrado pelo dispatch (saída física).
- Depois do checkout, itens não podem mais ser alterados pelo fluxo comum; correções seguem devolução/troca ou cancelamento permitido.
- Pedidos vinculados ao WhatsApp 4 (`_wa4_linked`) têm proteção especial: não aceitam alteração manual de status/itens/checkout comum; exceção de expedição quando já pagos com baixa aplicada, e cancelamento próprio do admin de testes 666.

### 4.3 Reservas de estoque
- Configuração em `order_reservation_settings` (singleton): ativa/inativa, prazo em dias (1 a 30; padrão 5).
- Quando ativa, ao salvar pedido (ou emitir comprovante com reserva) os itens de produtos **com contagem registrada** têm a quantidade reservada por `expiration_days`.
- Produto sem contagem não gera reserva; itens manuais ou sem produto também não.
- O saldo disponível para venda é `estoque_contado - reservas_ativas - quantidades em pedidos abertos não reservados`, limitado a zero.
- Cancelamento do pedido ou do item libera reservas; expiração automática (loop de manutenção e verificação a cada consulta) libera reservas vencidas e registra evento/auditoria.
- Reserva vencida/liberada impede emissão/checkout/entrega do pedido reservado até refazer a reserva.
- O estoque não pode ser ajustado/contado para valor abaixo da quantidade reservada ativa.

### 4.4 Comprovante para pagamento (voucher) e checkout
- **Emitir comprovante de pagamento** (`POST /api/orders/{id}/payment-voucher`):
  - exige vendedor ativo;
  - exige itens ativos com preço de venda informado e confere os preços enviados com os do pedido;
  - pedido cancelado/entregue ou já pago não gera novo comprovante;
  - calcula o total (preços × quantidades) e exige total exato em centavos;
  - reserva estoque dos itens de produtos contados pelo prazo configurado (quando aplicável);
  - grava evento `comprovante_pagamento_emitido` e auditoria; **não confirma pagamento nem baixa estoque**.
- **Confirmar pagamento no caixa** (`POST /api/orders/{id}/checkout`):
  - exige `payment_confirmed=true`, destinatário (`recipient_name`), método `pix|dinheiro|credito`, itens ativos exatamente iguais aos do último comprovante e mesmos preços/quantidades;
  - exige comprovante válido e não permite checkout duplicado;
  - em dinheiro, exige `cash_received` suficiente para o valor devido e calcula troco; em outros meios, `cash_received` deve ser nulo;
  - aplica crédito do cliente conforme regras da seção 3.2;
  - pedido de origem WhatsApp com retirada por **motoboy** exige confirmação expressa do aviso de crédito (`credit_notice_acknowledged`);
  - reservas ativas devem estar válidas; grava checkout, marca itens como `pronto`, pedido como `pronto`, evento `pagamento_confirmado` e auditoria;
  - **não entrega e não baixa estoque**.
- **Registrar retirada/entrega** (`POST /api/orders/{id}/dispatch`):
  - exige `confirmed=true`, checkout existente, pedido `pronto` e todos os itens ativos `pronto`;
  - baixa o estoque uma única vez por item de produto rastreado (`inventory_tracking_version=1`) e marca itens e pedido como `entregue`;
  - produto **contado**: exige saldo disponível suficiente ou aprovação explícita de estoque negativo (apenas itens de balcão);
  - produto **sem contagem**: em pedido de balcão (`source='balcao'` ou `sale_origin='presencial'`) a própria entrega inicia a contagem a partir do saldo atual e baixa a quantidade (`0 → -1`, etc.), marcando `stock_counted_at` e auditoria `uncounted_counter_outflow`; em pedidos de outras origens sem contagem não há baixa de estoque;
  - segunda tentativa de dispatch retorna 409 e não duplica baixa;
  - grava `unit_cost_reference_snapshot` do custo atual no item para relatórios posteriores.

### 4.5 Venda direta de balcão
- `POST /api/orders/counter-sale` exige permissões `orders:create` e `orders:deliver`, origem `balcao`, chave de idempotência, todos os itens vinculados a produto do catálogo, pagamento confirmado e coletor térmico pronto (`direct-print-status`).
- Em uma transação: cria o pedido (`source=balcao`, `sale_origin=presencial`, sem reserva), emite comprovante interno, confirma checkout, registra dispatch/entrega com baixa de estoque (incluindo produto sem contagem: inicia saldo e baixa) e enfileira **um** cupom de balcão para impressão.
- Se o coletor não estiver disponível, a finalização normal pelo painel cria pedido/comprovante para pagamento e exibe comprovante 80 mm para o operador; a entrega posterior ocorre pelo botão **Entregar Pedido**.
- Pedido de balcão já impresso: clicar **Entregar Pedido** registra pagamento + saída, movimenta o estoque, encerra o atendimento e **não reabre comprovante final nem cria nova fila de impressão**. A opção **Outra retirada** em pedido de balcão também não mostra prévia/Imprimir.
- Reimpressão continua disponível apenas por ação explícita de 2ª via.

### 4.6 Estoque negativo e vendas sem saldo
- Produto contado com estoque zero/negativo só pode ser vendido em item de balcão com **aprovação explícita** da quantidade excedente (`allow_negative_stock`); sem aprovação retorna 409.
- Cada venda aprovada baixa o saldo (`0 → -1 → -2 → ...`); o disponível para venda continua limitado a zero (não permite nova reserva comum).
- A devolução de uma unidade devolve ao estoque normalmente (ex.: `-3 → -2`).
- A lista de compras usa o saldo físico sinalizado (`estoque - reservado`, inclusive negativo) para calcular a necessidade de reposição.

### 4.7 Cancelamento de pedido e admin de testes
- **Cancelamento comum** (`PATCH /api/orders/{id}/status` com `status='cancelado'`):
  - exige a **senha do Financeiro** validada no servidor (mesmo hash e bloqueio de 5 tentativas/15 min do Financeiro; sem senha 422, senha inválida 403, bloqueado 429);
  - só permitido para pedido sem pagamento confirmado, não entregue, não cancelado e fora de conferência WA4;
  - marca pedido e itens ativos como `cancelado`, libera reservas ativas, preserva histórico e registra evento `status_alterado` + auditoria `order_cancelled_with_finance_password`;
  - pedido já pago deve seguir o fluxo de devolução/troca; entregue/cancelado não pode ser cancelado novamente.
- **Admin de testes WA4 (final 666):** o número configurado como admin de testes (`5512988974666`) segue o fluxo real de pedido pago + baixa + cupom, mas recebe `metadata.admin_test=true`; o botão **Cancelar teste (estornar estoque)** (`POST /api/print-agent/queue/{queue_id}/cancel-admin-test`, somente admin):
  - devolve ao estoque exatamente as quantidades baixadas (`order_stock_outflow`), inclusive produto que ficou negativo;
  - marca pedido/itens como `cancelado`, `metadata.stock_reversed=true`, `cancelled_admin_test=true`, snapshot `native_state='cancelled'`;
  - grava auditoria `order_stock_reversal` e `admin_test_order_cancelled`; é idempotente e não altera o checkout;
  - para o admin 666 a proteção de “lista repetida” é ignorada (cada nova mensagem gera novo pedido/cupom, cancelável individualmente); vendedoras normais mantêm a proteção de duplicidade.

## 5. Estoque, contagem, inventário, lista de compras e fornecedores

### 5.1 Saldo, contagem e movimentos
- `stock_quantity` é o saldo físico; `stock_counted_at` indica se existe contagem/conferência válida; `minimum_stock` é o mínimo individual.
- Produto sem `stock_counted_at` é tratado como **não contado**: não reserva, não é baixado em pedido comum, não gera compra pelo saldo inferido e não pode ser usado como substituto em troca até ser contado.
- Contagem individual (`PATCH /api/shopping-list/products/{id}/inventory`): grava saldo, mínimo opcional e `stock_counted_at`; valida versão esperada (`expected_updated_at`) e recusa saldo abaixo das reservas ativas; quando `wefix_code_review_status='confirmed'`, exige que o código WEFIX revisado seja o único código WEFIX atual.
- Movimentos manuais (`POST /api/products/{id}/stock-movements`):
  - `entry`: soma quantidade positiva;
  - `set_balance` (ajuste): substitui o saldo;
  - ambos recusam alvo abaixo das reservas ativas, não alteram preço/disponibilidade e gravam `stock_entry_recorded`/`stock_balance_adjusted` em auditoria;
  - contagem por administrador reautenticado (`admin-confirmed`) exige usuário/senha admin e grava auditoria específica.
- Toda saída de pedido, entrada de devolução, saída de troca, estorno e entrada de reposição é auditada com quantidade anterior/nova.

### 5.2 Conferência física (inventário)
- Sessão de conferência (`physical_inventory_sessions`) congela escopo e snapshot dos produtos ativos do escopo (todos, categoria/subárvore, fabricante, modelo exato ou faixa de modelos, qualidade, fornecedor, tipo de aro, lista de produtos ou recontagem de sessão encerrada).
- Não pode haver dois produtos do mesmo escopo em sessões abertas/aguardando revisão simultaneamente.
- Escopo pode ser criado por usuário responsável/supervisor ativo; criação aceita chave de idempotência.
- Contagem registra quantidade por item (inclusive zero para itens ausentes fisicamente); conclusão exige **todos** os itens contados.
- Ao concluir: recusa se o cadastro/estoque do produto mudou após a contagem ou se a contagem ficaria abaixo das reservas ativas; aplica o saldo contado, marca `stock_counted_at`, registra auditoria por produto e conclui a sessão **sem aprovação adicional** (`mobile_requires_approval` não é permitido na configuração atual).
- Sessões abertas com `require_completion=true` não podem ser canceladas antes de concluir todas as contagens.
- Recontagem pode ser criada a partir de sessão encerrada nos modos: todos os itens da origem, por categoria, por fabricante ou por faixa de modelo.
- Resumo do inventário agrupa por categoria, fornecedor principal, fabricante, qualidade ou modelo; itens contados e sem contagem são totalizados separadamente e contagem em andamento não altera saldo até a conclusão.

### 5.3 Mínimos, regras e lista de compras
- Mínimo efetivo do produto: mínimo individual (`minimum_stock`), se > 0; caso contrário, mínimo herdado da categoria (`minimum_stock_default`).
- Categorias podem ser monitoradas (`monitor_stock`) e o produto pode ser incluído individualmente (`shopping_monitored`); o monitoramento efetivo combina categoria/ancestral e inclusão individual.
- **Regras de mínimo automático** (`minimum_stock_rules`): categoria + filtros opcionais de fornecedor, fabricante do aparelho, fabricante da peça e qualidade; regra mais específica vence. Aplicam-se apenas a produtos incluídos no momento da criação; alterações posteriores de atributos podem desvincular a regra. Regras não alteram estoque físico.
- Ajuste em lote de mínimo (`preview` → `apply`) confirma a contagem de produtos antes de aplicar, grava auditoria por produto, desvincula regra automática desses produtos e, quando sem filtros extras, atualiza o mínimo padrão da categoria.
- **Cálculo da lista de compras**:
  - `livre = estoque_físico - reservado` (estoque pode ser negativo);
  - `mínimo = mínimo individual (se > 0) senão mínimo da categoria`;
  - `comprar = máximo(mínimo - livre, 0)`;
  - item sem contagem: comprar 0, situação “sem contagem”;
  - item abaixo do mínimo quando `mínimo > 0` e `livre < mínimo`.
- Exemplo: estoque `-3`, reservado `0`, mínimo `3` → livre `-3`, comprar `6`, situação “Abaixo do mínimo”.
- A lista de compras é visão de consulta; pode incluir itens manuais, sobrescrever quantidades e gerar documento persistido de reposição (`replenishment_documents`, tipo `shopping`), com filtros/escopo congelados e código próprio.
- **Lista de trocas** é separada da lista de compras: congela trocas de fornecedor abertas (`aguardando_envio`/`enviada_fornecedor`) e gera documento tipo `exchange`.
- **Abatimento de trocas previstas**: na geração da lista de compras, o operador pode selecionar quantidades de uma lista de trocas aberta para o **mesmo produto**; a necessidade de compra diminui, registra-se o abatimento e não se soma automaticamente troca à compra. Abatimento nunca excede a troca nem a necessidade.
- **Recebimento/reposição** (`POST /api/stock-replenishment/confirm`):
  - confere todos os itens das listas informadas (não pode repetir lista);
  - quantidade recebida deve ser ≤ planejada; quantidade menor exige motivo; item faltante não é lançado;
  - para cada quantidade recebida, soma ao estoque somente se o produto já tiver contagem registrada (produto não contado deve ser contado antes);
  - grava entrada/auditoria; em lista de trocas, marca a troca como `resolvida`; conclui o documento uma única vez (repetição é bloqueada).
- **Lista de ressarcimento de telas** (`/api/stock-replenishment/supplier-screen-refunds`, somente admin/delegado):
  - elegível apenas troca de tela defeituosa com troca em fila aberta (`aguardando_envio`/`enviada_fornecedor`), ainda não incluída em lista de ressarcimento nem em lista de trocas aberta;
  - exige todas as 7 verificações físicas da tela (riscos, trincas, oxidação, cristal, flex/FPC, bordas, cores) = verdadeiras;
  - custo por unidade é opcional no lançamento, mas se informado exige referência/evidência; custo pode ser confirmado depois enquanto a lista estiver aberta e antes de qualquer pagamento;
  - pagamentos só podem ser registrados após **todos** os custos confirmados e não podem exceder o saldo esperado (`quantidade × custo`);
  - encerramento (`settle`) exige todos os custos confirmados; diferença não ressarcida exige motivo; encerra a lista e resolve os processos de troca vinculados;
  - ressarcimento em dinheiro **não adiciona peças ao estoque**.

### 5.4 Fila de trocas com fornecedor
- Toda troca registrada gera/entra em `supplier_exchange_queue` vinculada ao fornecedor responsável (ativo e ligado ao produto ou à compra original).
- Situações e transições: `aguardando_envio → enviada_fornecedor` ou `cancelada`; `enviada_fornecedor → resolvida`. Outras transições são bloqueadas.
- Cada mudança grava descrição, usuário, auditoria e evento no histórico da devolução/troca.
- A fila é listada com filtros por fornecedor, categoria, marca, fabricante, qualidade, situação, período, busca e ordenação; pode ser impressa em A4.

## 6. Devoluções, trocas, película e garantias

### 6.1 Elegibilidade e valores
- Só é possível devolver/trocar item e pedido com status **entregue**.
- A quantidade do processo não pode exceder a quantidade do item menos processos anteriores não recusados/cancelados.
- Motivo é obrigatório; vendedor ativo é obrigatório.
- **Valor pago histórico** (`unit_price_paid_snapshot`) é a base. Se o item legado não tiver valor pago, o operador deve informar uma única vez e o valor fica confirmado no item; não é permitido alterar valor já confirmado. O preço atual do catálogo nunca é usado como valor pago.
- Processos podem ser `devolucao` (reembolso em dinheiro) ou `troca` (resolução: `same_product`, `different_product_credit` ou `cash_refund`).
- Datas/valores esperados (`expected_refund`, `expected_charge`) podem ser enviados para conferência; se o valor calculado mudou, retorna 409.

### 6.2 Cálculos
- `film_total = film_charge × quantidade`.
- `financial_difference = (preço_substituta - preço_pago) × quantidade + film_total`.
  - Positivo: valor a **cobrar do cliente** (troca por peça mais cara e/ou película não devolvida).
  - Negativo: valor a **devolver ao cliente**.
  - Zero: sem movimento financeiro.
- Para `different_product_credit` com valor a favor, `base_amount = -financial_difference`; para devolução simples, `base_amount = (preço_pago × quantidade) - film_total`.
- Ajustes manuais no cupom de reembolso (`adjustment_amount`) exigem motivo quando diferentes de zero; valor final deve ser > 0.

### 6.3 Película de tela
- A pergunta de película se aplica a telas/frontais/display/LCD (não se aplica a câmeras, lentes/vidros de câmera nem a produtos de película/protetor).
- Para tela é obrigatório responder **“O cliente devolveu a película?”** (Sim/Não).
- Se **não devolveu**, o valor da película por unidade é obrigatório e positivo; pode vir de produto de película do catálogo (ativo, preço > 0, reconhecido como película) ou de valor manual confirmado.
- O valor confirmado é salvo em `panel_return_settings.screen_film_charge_default` na mesma transação e passa a preencher as próximas operações; também pode ser editado em Configurações → Pedidos e devoluções.
- Na **devolução**, o valor da película é abatido do reembolso e não pode ultrapassar o valor pago (senão 422). Na **troca**, a película não devolvida entra no valor cobrado do cliente; mesmo na troca pela mesma peça, película não devolvida gera cobrança.
- Se a película foi devolvida, não há cobrança.

### 6.4 Efeitos de estoque e fornecedor
- **Devolução (`devolucao`)**: a peça aprovada retorna ao estoque disponível (`+quantidade`) no produto original; exige produto vinculado ao catálogo.
- **Troca pela mesma peça (`same_product`)**: a substituta é o produto original; exige produto ativo, contado e saldo livre ≥ quantidade; baixa a substituta do estoque e envia a peça defeituosa à fila do fornecedor. Preço da substituta é igual ao pago (sem diferença de preço; só película pode gerar cobrança).
- **Troca por outra peça (`different_product_credit`)**: exige peça substituta distinta, ativa, com preço positivo, contagem registrada e disponível para troca; baixa a substituta do estoque e envia a defeituosa à fila do fornecedor. Se mais cara, cliente paga a diferença; se mais barata, gera valor a favor (cupom em dinheiro ou crédito se elegível).
- **Troca com reembolso integral (`cash_refund`)**: não há peça substituta; a peça defeituosa vai para a fila do fornecedor e o valor pago (menos película, se aplicável) é reembolsado conforme regra financeira.
- Toda troca exige fornecedor ativo vinculado ao produto ou à compra original; fornecedor ausente bloqueia a troca.
- Se a peça substituta não tiver saldo livre/contagem, o sistema orienta o operador a registrar devolução em dinheiro se o cliente aceitar; nenhum estoque é alterado em caso de erro.

### 6.5 Pagamento da diferença (troca mais cara)
- Quando a troca gera valor positivo ao cliente, exige confirmação do recebimento (`difference_payment_confirmed=true`) e forma válida: **Pix**, **Dinheiro** ou **Cartão**.
- O servidor valida `expected_charge`; grava forma, data/hora e responsável em `customer_returns` (`difference_payment_method`, `difference_payment_confirmed_at`, `difference_payment_confirmed_by`).
- Não gera cupom de reembolso quando não há valor em dinheiro a devolver; a troca pode ser concluída sem cupom.

### 6.6 Crédito x cupom em dinheiro
- Devolução simples sempre gera reembolso em dinheiro (nunca crédito direto).
- Troca com valor a favor: cliente elegível (WhatsApp + motoboy + aviso) pode escolher **crédito do cliente** (com consentimento expresso e sujeito à autorização gerencial se configurada) ou cupom em dinheiro; os demais recebem cupom em dinheiro.
- O crédito encerra o processo como `concluida` e bloqueia cupom posterior; o cupom em dinheiro mantém o processo em `aprovada` até o pagamento no balcão.

### 6.7 Cupom de reembolso em dinheiro
- Emitido apenas para processo `devolucao` ou troca `cash_refund`/`different_product_credit` com valor a favor, em status `aprovada`, sem crédito já gerado, e base > 0.
- Só existe **um** cupom ativo por processo (pendente de autorização ou emitido); cupom cancelado/expirado libera novo cupom, se ainda aplicável.
- Se `refund_requires_manager_approval=true`, o cupom nasce `pendente_autorizacao` e só pode ser autorizado/impresso/pago por quem tem `returns:refund.authorize` (ou permissão equivalente); caso contrário nasce `emitido`.
- O cupom é válido **somente no dia da emissão**; ao detectar vencimento em qualquer operação, é marcado `expirado` com motivo “Prazo de retirada no caixa encerrado”.
- Estados: `pendente_autorizacao → emitido → pago`; `pendente_autorizacao/emitido → cancelado/expirado`. Cupom pago não pode ser cancelado.
- Impressão registra `printed_at/by` (não paga); **validar pagamento no balcão** (`redeem`) é ação única que marca `pago`, grava responsável/data/observação, conclui o processo e audita; não existe pagamento parcial com sobra aberta no mesmo cupom.
- Cancelamento exige motivo, é bloqueado após pagamento e audita; processo não pode ser encerrado como recusado/cancelado enquanto houver cupom não pago.
- Para concluir processo com valor em dinheiro devido, exige cupom em estado `pago`; processos com diferença paga pelo cliente ou sem valor em dinheiro podem ser concluídos sem cupom.

### 6.8 Garantias
- Emitida somente para item de pedido **entregue**; um item não pode ter duas garantias ativas/acionadas não expiradas.
- Cobertura de 1 a 3650 dias, início configurável (padrão no ato), validade calculada; guarda número, termos, série/IMEI e histórico.
- Situações: `ativa`, `acionada`, `encerrada`, `expirada`, `cancelada`; garantia ativa com validade vencida é tratada como expirada.
- Eventos registram ocorrência (`acionada`, `em_analise`, `aprovada`, `recusada`, `substituida`, `reparada`, `encerrada`, `nota`); garantia expirada/encerrada não aceita nova ocorrência/acionamento.
- **Solicitação ao fornecedor** (`warranty_claims`): exige garantia ativa/acionada não expirada, defeito descrito e fornecedor ativo vinculado ao produto ou à compra; situações `registrada`, `em_analise`, `enviada_fornecedor`, `aprovada`, `recusada`, `trocada`, `reparada`, `encerrada`, `cancelada`; após situação final não pode mudar; cada mudança grava histórico e auditoria.

## 7. Financeiro, custos, estatísticas, promoções e requisitos

### 7.1 Acesso e proteção
- **Financeiro** acessível apenas ao administrador mestre do portal (sessão proxy confiável) ou usuários explicitamente cadastrados em `panel_finance_users` (por `user_id`).
- Senha do Financeiro: hash PBKDF2-SHA256; mínimo 8 caracteres; desbloqueio por 30 minutos em cookie HttpOnly/SameSite Strict; bloqueio de 5 tentativas incorretas em 15 minutos; ações sensíveis (cancelamento de pedido) reutilizam a mesma senha, tentativas e auditoria.
- **Custo de produto** oculto para quem não é `admin`/`delegated_admin`; edição de custo pelo Financeiro exige desbloqueio, controle de versão (`expected_updated_at`) e grava auditoria `product_cost_changed`.
- **Estatísticas** possuem senha própria opcional (`panel_statistics_security`), proteção ativável/desativável, desbloqueio por cookie, mesmo bloqueio de tentativas e auditoria; acesso administrativo continua obrigatório.

### 7.2 Relatórios e rankings
- Relatório financeiro por período (máx. 366 dias): vendas brutas, custo conhecido, itens sem custo/sem preço, devoluções, créditos, faturamento por produto/vendedor/cliente, rankings de mais/menos vendidos, clientes/vendedores por vendas, produtos mais devolvidos/trocados, produtos mais consultados no bot, clientes que mais devolvem/trocam; filtros por categoria, fornecedor, marca, fabricante, qualidade e vendedor.
- Custo usado no relatório é `unit_cost_reference_snapshot` do item entregue (custo da época, não o atual); vendas consideram itens `entregue` no período.
- Estatísticas detalhadas têm filtros por período, produto/código, categoria, fornecedor e vendedor, resumo, gráficos e impressão/PDF.
- Créditos têm extratos, relatório, busca, retiradas com recibo e idempotência.

### 7.3 Mensagens programadas (promoções) e rodapé
- Até **5 programas independentes** (`promotional_programs`): título interno, texto de mensagem (até 2.000 caracteres), imagem opcional (JPEG/PNG/WebP/GIF, até ~3 MB), datas/horas em horário de Brasília, janela de envio (`send_after_time`/`send_before_time`), regra de momento (`primeiro contato do dia`, `primeira manhã/tarde/noite`, `todas as mensagens`), repetição a cada 1–365 dias.
- Datas: `AAAA-MM-DD` vira início 00:00:00 e fim 23:59:59 em `America/Sao_Paulo`; data final anterior à inicial é rejeitada (422).
- Ações: **Salvar** (guarda sem ativar), **Salvar e programar** (ativa; data futura inicia sozinha), **Pausar** (desativa).
- Entrega automática **somente anexada às respostas** do bot dentro do período/horário e respeitando frequência por cliente e por sessão/canal (`promotional_sent_log`), nunca em massa; imagem pendente é enviada via `/api/sendImage`.
- **Rodapé permanente** das respostas encontradas (`app_settings.mensagem_promocional`) é obrigatório, não pode ser removido (vazio retorna 422) e tem texto padrão restaurável; limite 2.000 caracteres; aplicado em até 1 minuto.
- **Mensagens programadas** também podem ser gerenciadas em Configurações → Atendimento Automático → Mensagens programadas e no Painel e respostas.

### 7.4 Requisitos do sistema
- Tela **Requisitos** (admin-only) mantém lista viva de necessidades de melhoria (`system_requirements`), com texto, status (`registrado`), autor e data; cada inclusão audita.
- Requisitos iniciais registrados:
  1. Pedidos devem preservar cliente, telefone, data, itens, fornecedor e valor pago para garantia, troca e devolução;
  2. Toda peça de catálogo precisa ter fornecedor, mínimo, saldo real e histórico;
  3. Devolução normal aprovada devolve a peça ao estoque e emite cupom pelo valor histórico pago;
  4. Troca por defeito de fábrica baixa a substituta do estoque e inclui a defeituosa na lista de envio ao fornecedor.

## 8. WhatsApp 4 — coletor, assistente e regras de pagamento

### 8.1 Vendedora autorizada = pagamento recebido
- Mensagem válida de pedido enviada por **vendedora autorizada** (lista `app_settings.print_agent_settings.senders`) na sessão `atual-04` é tratada como **pagamento já realizado**.
- Em uma transação: cria/localiza pedido `source='whatsapp'`, registra checkout pago (`nao_informado` por padrão ou Pix/Dinheiro se a mensagem indicar), baixa o estoque físico uma única vez (`_stage_whatsapp_stock`, `paid_print_stock_applied=true`), confirma o pedido (`pronto`), prepara cupom `native_eligible=true` e enfileira para impressão automática em 2 vias.
- Formato aceito: cabeçalho `Pedido NOME DO CLIENTE:` (também `Pedido do NOME recebido e organizado:` e variantes com linha `Pedido`), linhas `quantidade; descrição; valor` ou lista `- 1 Descrição — R$ valor`, linhas opcionais `Origem:`, `Telefone:`, `Pagamento confirmado`, `Pagamento confirmado: pix|dinheiro`; palavras de pagamento (`pix`, `din`, `dinheiro`, `espécie`, etc.) em qualquer linha, sufixo do item ou cabeçalho. Indicação conflitante (pix e dinheiro) não rejeita: segue `nao_informado`.
- Cliente deve existir de forma única (ou usar o assistente/cliente técnico); produto deve ser resolvido de forma única no catálogo ativo com preço correspondente; caso contrário nada é baixado e a mensagem fica em conferência.
- Conversa sem formato, mídia e mensagens de números de teste não geram pedido/baixa; ficam em conferência/teste.
- Proteções: deduplicação por `message_id`, bloqueio de lista repetida (mesmo cliente + mesmos itens/valores) para vendedoras normais, validação de estoque/preço/cliente, idempotência da baixa e rollback integral em erro.
- Mensagens antigas na fila em conferência não são reprocessadas retroativamente; apenas novas mensagens após a publicação.

### 8.2 Números de teste e admin 666
- O número técnico de testes configurado em `WA4_TEST_SENDERS` gera apenas treino/conferência sem efeito comercial.
- O admin de testes final 666 (`5512988974666`) segue o fluxo real pago/estoque/cupom e tem cancelamento com estorno (seção 4.7); não pode ser marcado como “linha de testes”.

### 8.3 Assistente de coleta e reconhecimento de cliente
- O pedido é criado/pago/baixado/impresso **sem bloqueio**, enquanto o assistente tenta reconhecer o cliente:
  1. telefone informado/cadastrado/alias tem prioridade;
  2. depois nome/nome comercial e aliases de clientes ativos;
  3. clientes inativos/bloqueados/arquivados/mesclados e cliente técnico não entram na busca.
- Telefone único: vincula e marca cliente verificado (`metadata.wa4_verified=true`), salvando aliases; próximas vendas saem direto.
- Nome único ainda não verificado: pedido já segue normal e é enviada **uma vez** a confirmação “Pedido impresso para {nome} · final {4 dígitos}... Responda 1-Sim, 2-Corrigir nome ou 3-Informar telefone.”; opção 1 confirma; 2 corrige nome; 3 informa telefone. Sem confirmação, cada novo pedido repete a confirmação.
- Não localizado ou homônimo ambíguo: pedido vai para o **cliente técnico oculto**, imprime normalmente e envia a mensagem aprovada pedindo telefone com DDD ou `1` para prosseguir sem telefone; nenhuma união automática de homônimos é feita.
- Respostas do assistente usam sessões de 20 minutos (`wa4_assistant_sessions`), deduplicadas por `message_id` (`wa4_assistant_messages`) e outbox persistente (`wa4_assistant_outbox`, até 5 tentativas).
- Telefone que identifica único cliente religa pedidos técnicos pendentes do mesmo remetente/nome e salva aliases; clicar/responder opção `1` tardia não devolve a mensagem à fila manual.
- **Chave “Assistente de coleta / somente impressão”** (`app_settings.wa4_collection_assistant_v1`, padrão ativo): desligada força `receive_only` — novas mensagens vão para conferência “Somente recepção”, sem identificar cliente, sem criar pedido, sem baixar estoque e sem enviar mensagens do assistente; impressão de pedidos/cupons existentes não muda.

### 8.4 Perguntas clicáveis de entrega e pagamento
- Após pedido novo (não numerado), o assistente envia pergunta de entrega via listas WAHA (`/api/sendList`): **Retirada** ou **Uber**. Se a mensagem não declarou Pix/Dinheiro, após a resposta de entrega envia pergunta de forma de pagamento: **Pix** ou **Dinheiro** (pagamento já confirmado).
- Respostas podem ser clique na lista ou texto digitado (Retirada/Uber/Pix/Dinheiro/din etc.); normalizadas e tratadas antes das sessões de verificação de cliente, sem descartar a sessão de verificação existente.
- Retirada atualiza checkout `pickup_method='cliente'` e observação; Uber atualiza `pickup_method='uber'`. Pix atualiza `payment_method='pix'` (sem dinheiro/troco); Dinheiro atualiza `payment_method='dinheiro'`, `cash_received=total_paid`, `cash_change=0`; snapshot do cupom é atualizado para refletir no painel/imprimir.
- Cada alteração grava auditoria (`wa4_order_pickup_updated` / `wa4_order_payment_updated`); o pedido permanece `pronto`/pago e nada é bloqueado enquanto a vendedora não responde.
- Imutabilidade WA4: trigger `wa4_guard_payment` proíbe alterar `order_id`, `wa4_queue_id`, `total_paid` e `payment_method` em checkout WA4; única exceção estreita é `nao_informado → pix|dinheiro` com prova no metadata do pedido (`wa4_payment_pending='false'`, `wa4_payment_question_answered='true'`, `wa4_payment_choice` igual ao novo meio). Demais mudanças geram `immutable WA4 payment`.
- Se `/api/sendList` falhar, o outbox faz fallback para `/api/sendText` com texto equivalente legível, mantendo retry/status.

## 9. Impressão e cupom

### 9.1 Fila, coletor e agente
- Fila em `print_agent_queue`; cupons de pedidos WA4 pagos, venda direta de balcão e reimpressões/testes entram como itens elegíveis. Coletor ativo é escolhido no painel (estação/computador + impressora) com lease/revisão; somente o computador designado retira cupons (`/native/next` retorna 409 para os demais).
- Agente Windows nativo (PowerShell) roda em `%LOCALAPPDATA%\AtualPecas\Agente`, com auto-atualização, heartbeat, inventário de impressoras (USB/Serial, fila Windows, rede/IP TCP 9100), diagnóstico, teste de impressão e fallback COM ↔ fila Windows.
- API nativa (`/api/print-agent/native/{windows,next,result}`) exige Bearer do token nativo; proxy do admin só encaminha Authorization para esses três POSTs.
- Impressão em processo filho isolado com timeout; falha vai para diagnóstico/`needs_review` sem travar o agente.
- Vias fixas: **2 vias** (VIA CLIENTE e VIA LOJA), impressão 80 mm.
- Cupom oficial: título `ATUAL PECAS` 2x2 negrito centralizado, endereço, via, número do pedido, data, cliente, itens sem numeração com valor na mesma linha, total, vendedora, pagamento (Pix/Dinheiro/Crédito/Pago - meio nao informado/A confirmar), tipo de pedido (Online/Balcao/Origem nao informada), 3 linhas antes do corte, corte parcial entre vias (`GS V 1`) e total no fim (`GS V 0`), CP860/ESC-POS, 42 colunas, sem propaganda/rodapé do bot.
- Fluxo balcão direto: um cupom por venda; entrega posterior de pedido de balcão já impresso **não gera nova fila/impressão** (seção 4.5); reimpressão é opcional via “2ª via do cupom”.
- Impressão física no papel é confirmação visual; o sistema confirma apenas aceite/escrita do coletor (`accepted=true`).
- **Logs de impressão** (`print_agent_print_logs`): registram data/hora, evento, situação, pedido, cliente, cliente encontrado S/N, operador, operador atuou/atualizou S/N, impressão concluída S/N, vias, impressora/porta/tipo/estação, job, canal, detalhes; exportação CSV/TXT/JSON; retenção automática configurável (7/15/30/60/90/180/365 dias ou desativada, padrão 90); limpeza manual (todos ou por idade) apenas admin e auditada.
- **Armazenamento/retenção**: amostras diárias de banco/fila; retenção configurável de corpos de mensagens (30/90/180/365 dias, padrão 180); pedidos vinculados e histórico comercial preservados.
- **Teste de impressão** pelo painel gera cupom de teste (2 vias) sem pedido/estoque; remetente 666 não pode ser reservado como teste.

### 9.2 Custos de API Oficial (tela Canais WhatsApp)
- A tela calcula apenas **mensagens de serviço** (respostas da empresa em até 24h após mensagem do cliente), por mês, com franquia de 1.000 mensagens grátis por número/mês e tarifa de **R$ 0,035** por mensagem excedente; mensagens do cliente são gratuitas.
- Períodos disponíveis: 7, 30, 90, 180 ou 365 dias. WhatsApp 4 considera mensagens do outbox do assistente.
- Valores exibidos são estimativa; fatura real pode variar por entrega/impostos/categoria/BSP.

## 10. Acesso, permissões e auditoria

### 10.1 Modos de acesso
- **Administrativo (`admin`)**: conta mestre do portal, acesso completo e protegido de edição por atalhos; painel via proxy HMAC assinado.
- **Administrador delegado (`delegated_admin`)**: permissões escolhidas por área/ação; pode ser equiparado ao titular (`owner_equivalence`) com restrições; não recebe automaticamente acesso administrativo.
- **Atendimento/Vendedor (`seller`)**: apenas permissões de pedidos (`orders:*`) e `returns:view`/`returns:create`; estoque e ações financeiras restritos.
- **Mobile (`mobile_stock`)**: apenas tarefas de estoque liberadas (`inventory:*`), entra pelo módulo Mobile.
- **Multifunção (`combined`)**: acumula vendas, clientes, devoluções (update/autorização) e estoque; não recebe administração/integrações.
- Sessão do painel: cookie HttpOnly de 12h, CSRF em mutações, senhas PBKDF2-SHA256 600.000 iterações; login público bloqueado (`bootstrap` retorna 410). Portal admin usa Argon2id e sessão assinada.
- Criação/edição de usuário, níveis e permissões restrita a quem tem `collaborators:manage`/`settings:manage`; ninguém concede permissão acima da própria; conta mestre protegida; último administrador ativo não pode ser removido/rebaixado; permissões temporárias têm validade futura de até 366 dias e revogação.

### 10.2 Auditoria
- Eventos relevantes em `audit_events` e históricos próprios de pedidos/devoluções/garantias/impressão/cupons/estoque.
- Auditoria registra ator, data/hora, entidade, valores anteriores/novos quando aplicável e nunca grava senha do Financeiro, tokens ou segredos.
- Ações administrativas críticas (cancelamento, custo, contagens, listas, mesclagem, permissões, cupons, impressão) têm evento específico.

## 11. Resumo de regras de cálculo e status

| Regra | Fórmula/condição |
|---|---|
| Disponível para venda | `max(estoque - reservas ativas - pedidos abertos não reservados, 0)` quando contado; `null` se não contado |
| Livre na lista de compras | `estoque - reservado` (pode ser negativo) |
| Comprar na lista | `max(mínimo efetivo - livre, 0)` |
| Mínimo efetivo | mínimo individual se > 0; senão mínimo herdado da categoria |
| Película na devolução/troca | `valor_unitário da película × quantidade` |
| Diferença financeira (troca) | `(preço_substituta - preço_pago) × quantidade + película` |
| Reembolso base (devolução) | `(preço_pago × quantidade) - película` |
| Reembolso final | `base + ajuste` (ajuste exige motivo se ≠ 0) |
| Crédito de devolução | positivo apenas se elegível (WhatsApp + motoboy + aviso) e com consentimento expresso |
| Custo mensal API Oficial | `max(serviço_mês - 1000, 0) × R$ 0,035` por número |
| Pedido | status `rascunho → solicitado → confirmado → separando → pronto → entregue` ou `cancelado` |
| Troca no fornecedor | `aguardando_envio → enviada_fornecedor → resolvida` (ou `cancelada` a partir de aguardando) |
| Cupom de reembolso | `pendente_autorizacao → emitido → pago`; `emitido/pendente → cancelado/expirado` |


---

<a id="comportamento-do-bot-e-do-coletor-whatsapp-4"></a>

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


---

<a id="construção-do-sistema"></a>

# Construção do Sistema — Atual Peças (`atual-pecas-basic`)

**Versão do repositório:** 1.5.5  
**Data de referência:** 02/01/2027  
**Escopo:** stack de produção `atual-pecas-basic` no servidor `wyse1` (`192.168.0.152`). Demais stacks do servidor não fazem parte desta documentação e não devem ser alteradas.

> Para o detalhamento operacional completo (mounts, envs, 303 rotas, tabelas, timers), ver `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md`, `RAIO_X_INVENTARIO_TECNICO_20270102.md` e `reconstrucao/20270102/`.

## 1. Visão geral

O Atual Peças é um sistema de gestão para loja de peças de celular composto por:

1. **Painel operacional** (`panel-primary`): FastAPI + SPA estática sem build, com catálogo, vendas de balcão/atendimento, pedidos, devoluções/trocas/garantias, estoque/contagem/lista de compras, fornecedores, financeiro, promoções, mensagens, Canais WhatsApp, console do bot e administração de colaboradores/permissões.
2. **Portal administrativo** (`admin-primary`): login mestre (Argon2id), proxy assinado por HMAC para `/painel-operacional/*`, rotas administrativas/legadas, pareamento QR e cards dos canais WhatsApp.
3. **Bot-api** (`bot-api`): atendimento automático das sessões WhatsApp 1–3 via WAHA/GOWS, consulta de catálogo do painel, saudações, horários, fallback, promoções, rodapé, pausa humana e preview do console.
4. **WAHA/GOWS** (`atual-waha-webjs-canais`): engine WhatsApp HTTP API com 4 sessões (`atual`, `atual-02`, `atual-03`, `atual-04`).
5. **Coletor WhatsApp 4 + agente Windows**: painel (`print_agent.py`, `windows_collector.py`) consulta a sessão `atual-04`, cria pedidos pagos das vendedoras, executa assistente de coleta, controla fila/lease e imprime cupom 80 mm em 2 vias via agente PowerShell.
6. **Infraestrutura Docker**: PostgreSQL 16.15, Redis 7.4.11, ingress Nginx, HAProxy (`bot-router`), filtro de eventos da linha 3, filtro de corte, Cloudflare Tunnel e exportador de logs.
7. **Rotinas do host**: systemd/cron para sincronização de contatos WhatsApp, backup de contatos, métricas de armazenamento e backup (com pendências conhecidas documentadas no roadmap).

### 1.1 Diagrama lógico

```
Internet / operadores
        │ HTTPS https://atual.cloudhoster.app
        ▼
Cloudflare Tunnel (cloudflared, host network)
        │
        ▼
ingress-primary (Nginx :8080 interno; host 127.0.0.1:8089 / 18089 / 192.168.0.152:8089)
        ▼
admin-primary (FastAPI login/admin/proxy HMAC)
   ├── /, /login, /api/cards, /avancado, /dashboard-3, /admin-novo ...
   └── /painel-operacional/* ──► panel-primary (FastAPI :8080)
                                         ├── PostgreSQL 16.15 (atual_pecas_bd)
                                         ├── Redis 7.4.11
                                         ├── WAHA/GOWS (status/coleta/console)
                                         ├── bot-api (preview/catálogo interno)
                                         └── estáticos SPA + agente nativo

WhatsApp ──WAHA/GOWS──► webhooks:
   atual / atual-02 ──► bot-router (HAProxy, DNS atual-basic-api) ──► bot-api:8000/webhooks/waha
   atual-03 ──────────► filtro-eventos-03:8095/webhooks/waha ──────► bot-api:8000
   atual-04 ──────────► sem webhook; panel-primary consulta periodicamente (print_agent.py)

PC da loja (agente Windows PowerShell)
   └── HTTPS + Bearer nativo ──► /painel-operacional/api/print-agent/native/{windows,next,result}
```

## 2. Containers, imagens e redes

| Container | Papel | Imagem/base | Persistência / pontos críticos | Estado em 02/01/2027 |
|---|---|---|---|---|
| `atual-pecas-basic-panel-primary-1` | Painel operacional | `atualpecas-painel:wa4-fila-2cae790` (local) | código em `/app/app`; binds de segredos, `contact-collection` e `system-storage` read-only | Up; health `/health` |
| `atual-pecas-basic-bd-1` | PostgreSQL 16.15 | `postgres:16.15` (local) | volume `atual-pecas-basic_bd_data`; segredo `bd_postgres_password` | Up healthy |
| `atual-pecas-basic-bot-api-1` | Bot/WhatsApp | `atual-bot-api-simple-query-rollback:20261117` | binds de módulos/releases históricas; volume `atual_basic_api` (`.ops_identity_config.json`, `.atual_waha_api_key`, `data`); segredos | Up healthy (`/readyz`) |
| `atual-pecas-basic-admin-primary-1` | Portal admin + proxy | `atualpecas-admin:wa4-869d864-1612-p1` | `/data` (cards); segredo HMAC; `admin.env` legado | Up healthy |
| `atual-pecas-basic-ingress-primary-1` | Nginx reverse proxy | `nginx:1.31.8` (local) | bind `ingress-primary.conf` | Up |
| `atual-waha-webjs-canais` | WAHA/GOWS 4 sessões | `devlikeapro/waha` (digest fixado) | volume `atual-waha-webjs-canais-gows` → `/app/.sessions` | Up; 4 sessões `WORKING` |
| `atual-pecas-basic-bot-router-1` | HAProxy webhooks/API | `haproxy:3.2.26` | bind `bot-router.final.cfg`; alias `atual-basic-api` | Up |
| `atual-filtro-eventos-03` | Filtro webhook linha 3 | `atual-linha3-filter:production` | código no container; porta 8095 publicada | Up |
| `atual-pecas-basic-filtro-eventos-corte-1` | Corte de eventos antigos | `atualpecas/filtro-eventos:20261105` | código no container | Up |
| `atual-pecas-basic-redis-1` | Cache/fila | `redis:7.4.11` | volume `atual_basic_redis` | Up |
| `atual-pecas-basic-cloudflared-1` | Túnel Cloudflare | `cloudflare/cloudflared` | bind `tunnel-runtime` (token) em host network | Up |
| `atual-pecas-basic-log-exporter-1` | Exportador de logs | `atual-bot-api-simple-query-rollback:20261117` | `/export/export_logs.py` ro; `/logs` rw | Up |

### 2.1 Redes
- `atual-pecas-basic_recovery` (`172.18.0.0/16`): rede principal; contém painel, bd, bot-api, admin, ingress, WAHA, Redis, bot-router, filtros e log-exporter. Aliases importantes: `panel-primary`, `bd`, `bot-api`, `admin-primary`, `ingress-primary`, `waha-canais`, `waha-contingencia-03`, `atual-waha-contingencia-03`, `bot-router`, `atual-basic-api`, `atual-filtro-eventos-03`, `redis`.
- `atual-pecas-basic_default` (`172.19.0.0/16`): usada por WAHA, ingress e bot-router para aliases compatíveis com WAHA. `atual-basic-api` resolve para o `bot-router`.
- `cloudflared` roda em `network_mode: host`.

### 2.2 Portas
| Serviço | Porta interna | Exposição host |
|---|---|---|
| ingress-primary | 8080 | `127.0.0.1:8089`, `127.0.0.1:18089`, `192.168.0.152:8089` |
| admin-primary / panel-primary | 8080 | apenas rede Docker |
| bot-api | 8000 | apenas rede Docker |
| bot-router | 8000 | `127.0.0.1:8201` |
| filtro-eventos-03 | 8095 | host `8095` |
| bd / redis / WAHA | 5432 / 6379 / 3000 | apenas rede Docker |
| cloudflared métricas | 20246 | `127.0.0.1:20246` |

## 3. Banco de dados (`atual_pecas_bd`)

- PostgreSQL 16.15, banco `atual_pecas_bd`, usuário `painel`; volume `atual-pecas-basic_bd_data`; ~385 MB em 02/01/2027.
- Extensões: `pgcrypto`, `pg_trgm`, `plpgsql`.
- Schemas: `public` (núcleo comercial/painel, 136 tabelas incluindo legado/backup `bak_*`, `*_before_*`), `ops` (51 tabelas + 3 views — atendimentos, identidades, mensagens WhatsApp, bot, permissões), `catalog` (38 tabelas + 6 views — espelho legado/Sheets), `device_registry` (5), `purchasing` (5), `sales` (16 legado PDV), `staging` (1).
- Domínios principais:
  - **Catálogo:** `products`, `product_categories`, `product_category_links`, `brands`, `manufacturers`, `quality_levels`, `suppliers`, `product_suppliers`, `product_sources`, `product_identifiers`, `product_attributes`, `product_device_models`, `device_models`, `device_model_aliases`, `product_photos`, `product_relations`, `product_management_profiles`, `bot_product_aliases`, `bot_catalog_visibility_rules`, `bot_keyword_rules`, `bot_model_code_brands`.
  - **Clientes/pedidos:** `contacts`, `contact_aliases`, `customer_orders`, `customer_order_items`, `customer_order_checkouts`, `customer_order_events`, `customer_order_sellers`, `customer_order_stock_reservations`, `customer_order_number_ledger`, `customer_order_number_reservations`, `sales_staff`, `sales_quotes`.
  - **Estoque/compras:** `products.stock_quantity/stock_counted_at/minimum_stock`, `minimum_stock_rules`, `minimum_stock_rule_assignments`, `shopping_manual_items`, `physical_inventory_sessions/items/scans`, `replenishment_documents/items/offsets/receipt_items`, `supplier_exchange_queue`, `supplier_screen_refund_lists/items/payments`.
  - **Pós-venda/financeiro:** `customer_returns`, `customer_return_events`, `customer_return_refund_vouchers`, `customer_return_sellers`, `customer_credit_entries`, `warranties`, `warranty_events`, `warranty_claims`, `warranty_claim_events`, `audit_events`, `panel_finance_*`, `panel_statistics_*`.
  - **Impressão/WA4/bot:** `print_agent_queue`, `print_agent_queue_events`, `print_agent_print_logs`, `print_agent_printer_lease`, `print_agent_storage_samples`, `print_agent_receiver_sync_state`, `print_agent_expired_keys`, `wa4_assistant_sessions/messages/outbox`, `wa4_intake_conversations`, `bot_fallback_audit`, `bot_order_message_events`.
  - **Configurações:** `app_settings`, `panel_return_settings`, `order_reservation_settings`, `panel_auto_refresh_settings`, `panel_catalog_source_settings`, `panel_physical_inventory_settings`, `panel_access_*`, `panel_users`, `panel_sessions`.
- Funções/triggers relevantes: `next_customer_order_number_5digits()` (numeração aleatória de pedidos), `wa4_guard_payment` (imutabilidade de checkout WA4 com exceção estreita para resposta pix/dinheiro), `wa4_capture`/`wa4_keep_key` (fila WA4), guards de códigos de barras/identificadores, notificação de mudança de catálogo e refresh de compatibilidade do bot.
- Schema sem dados: `reconstrucao/20270102/schema_atual_pecas_bd.sql`; tamanhos/linhas: `inventario_tabelas_banco.tsv`.
- Acesso em produção: via container `bd`/painel/bot; senha em arquivo secreto (`/run/secrets/...`), nunca no Git. O nome real do banco é `atual_pecas_bd` (o `POSTGRES_DB` inicial do container pode diferir; usar `atual_pecas_bd` em reconstruções).

## 4. Painel operacional (`panel-primary`)

**Código:** `/app/app` no container; cópia versionada em `coletor-windows-20261231/` (arquivos alterados) e snapshot integral `reconstrucao/20270102/panel-app.tar.gz`.  
**Stack:** Python 3.12, FastAPI 0.115.6, Uvicorn 0.34, Psycopg 3, SPA HTML/JS/CSS sem etapa de build.

### 4.1 Módulos Python principais
| Módulo | Responsabilidade |
|---|---|
| `main.py` | Núcleo da API: autenticação/sessão/CSRF, catálogo/produtos, pedidos/vendas, estoque, inventário, compras, devoluções/trocas, garantias, financeiro, clientes/créditos, promoções, configurações, rotas estáticas |
| `panel_auth.py` | Hashes PBKDF2, política de rotas/permissões fail-closed, CSRF, assinatura do proxy HMAC, sessão 12 h |
| `cost_guard.py` | Oculta custos para não administradores e valida fornecimento de custo |
| `print_agent.py` | Fila/lease de impressão, coletor WA4, parser de pedidos, assistente de coleta, opções clicáveis, outbox, agente nativo, logs e cupom |
| `windows_collector.py` | Inventário/seleção de computadores e impressoras Windows, heartbeat e validação |
| `whatsapp_canais_ui.py` | Tela Canais WhatsApp (iframe/4 iPhones), métricas por sessão, custos API Oficial, fallbacks, foto |
| `shopping_list.py` | Cálculo da lista de compras (mínimos, reservas, saldo negativo) |
| `replenishment_api/store/rules.py` | Documentos de reposição, abatimento de trocas, recebimento e regras |
| `supplier_screen_refund_api/store/rules.py` | Lista de ressarcimento de telas: inspeção, custo, pagamentos, encerramento |
| `customer_credits.py` | Ledger de crédito/compra/retirada com saldo não negativo |
| `panel_bot_catalog_api.py` | Projeção do catálogo do painel para o bot (`/api/bot/panel-catalog/*`) |
| `atual_catalogo_painel.py` / `atual_consulta_catalogo_final.py` | Índice/roteamento de categorias, produtos, apelidos e normalização (cópias no bot-api) |
| `customer_directory.py/api.py`, `customer_full_backup.py`, `whatsapp_customer_sync.py` | Diretório de clientes, backup comercial, sincronização de contatos WhatsApp |
| `commercial_backup.py` | Geração de backup lógico recuperável do banco comercial |
| `orders_lifecycle.py` | Condições de ciclo de vida dos pedidos |
| `catalog_settings_atomic.py`, `operational_catalog.py`, `catalog_service_auth.py`, `catalog_global_sql.py` | Configuração atômica de catálogo, catálogo legado/Sheets, autenticação do contrato interno |
| `product_codes.py`, `product_dimensions.py`, `product_merge_rules.py`, `attributes_api.py` | Código de produto, dimensões, mesclagem de duplicados, atributos |
| `bot_console_api.py`, `bot_console_preview.py`, `error_audit.py`, `about_storage.py` | Proxy/preview do console, auditoria de erros, armazenamento |
| `migrations/*.sql` e `migrations/rollback/` | Migrações históricas e de release (o schema dump é a autoridade do estado atual) |

### 4.2 Frontend SPA
- `static/index.html` carrega 105 assets com `?rev=` (cache-busting); `index.html` é servido com `Cache-Control: no-store`. Lista completa de 131 arquivos do snapshot em `static_files_painel.tsv`.
- Principais módulos JS: `app.js` (shell SPA, helpers, produtos/catálogo), `auth.js` (login/sessão/permissões visuais), `access-admin.js` (colaboradores/segurança/configurações), `management-panel.js` (Gestão, Financeiro, Configurações, Atendimento Automático), `bot-panel.js` / `bot-console.js` (respostas, apelidos, fallbacks, categorias, relacionamentos, visibilidade, promoções, console), `sales-workbench.js` (venda rápida/balcão, barra de pagamento/popup dinheiro), `orders-panel.js` (pedidos, checkout, entrega, cancelamento, garantias, impressão), `returns-panel.js` (devoluções/trocas/película/cupons), `replenishment-panel.js`, `supplier-screen-refunds.js`, `inventory-panel.js`, `workflow-panels.js` (navegação por áreas e Mobile), `store-panel.js` (clientes/loja), `customer-credits.js`, `print-agent.js` (agente de impressão), `whatsapp-customer-badge.js`, `panel-auto-refresh.js`, `sidebar-session.js`, `help-panel.js`, `help-manual-extension.js`.
- Temas visuais: `lime`, `rose`, `violet`, `neutral`, `basic` (preferência local do navegador; `management-panel.js` propaga o tema ao iframe de Canais).
- Proxy do admin reescreve caminhos `/api/` e `/static/` para `/painel-operacional/api/` e `/painel-operacional/static/` no HTML/CSS/JS servido; chamadas diretas a `/static/` na porta do ingress retornam 404 por design (usar `/painel-operacional/static/`).

### 4.3 Cache e estáticos
- Após qualquer alteração de JS/CSS, atualizar `?rev=` em `static/index.html` e copiar o arquivo para o container.
- Rotas de página servida pelo painel usam `no-store` (ex.: SPA catch-all e `/whatsapp-canais`).
- O iframe de Canais WhatsApp usa `/painel-operacional/whatsapp-canais?theme=...&rev=...`, com `max-width: 860px` no painel embutido e `Cache-Control: no-store`; não alterar o modo standalone nem outras telas ao mexer nele.

## 5. Portal administrativo (`admin-primary`)

- Código `/app` snapshot `reconstrucao/20270102/admin-app.tar.gz`; entrypoint `app:app` (FastAPI + Uvicorn :8080).
- Funções: login mestre (`ADMIN_USERNAME`, hash Argon2id `ADMIN_PASSWORD_HASH`, `SESSION_SECRET`), dashboard/cards dos canais WhatsApp, proxy `/painel-operacional/*` assinado por HMAC, telas administrativas/legadas (`/avancado`, `/dashboard-3`, `/admin-novo`, `/admin/fontes-dados`, `/admin/apis`), pareamento QR (`pair3.py`), rotas `phase*` de atendimento/equipe/PDV legado e dashboard de aprendizado do bot.
- Proxy do painel:
  - encaminha métodos GET/HEAD/POST/PUT/PATCH/DELETE/OPTIONS para `ATUAL_OPERATIONAL_PANEL_UPSTREAM` (`http://panel-primary:8080`);
  - para o usuário mestre autenticado adiciona cabeçalhos HMAC (`x-atual-panel-proxy-ts`, `nonce`, `signature`) usando `/run/secrets/panel-proxy-hmac`; painel valida assinatura/skew/nonce;
  - encaminha cookies do painel e CSRF; não expõe `/api/bot/*` a usuários comuns (somente mestre/delegado);
  - encaminha `Authorization: Bearer` do agente somente nos 3 endpoints nativos de impressão;
  - bloqueia login do painel como mestre? O login mestre ocorre no portal/admin; conta mestre do painel não é cadastrada via bootstrap (retorna 410).
- Rotas principais do admin: ver `reconstrucao/20270102/endpoints_admin.tsv`; dashboard Raiz `/` redireciona para `/painel-operacional/`.
- Login mestre: sessão assinada; senha do portal não fica no banco do painel.

## 6. Bot-api e WAHA

- Container `atual-pecas-basic-bot-api-1`; Python 3.12.13; imagem `atual-bot-api-simple-query-rollback:20261117`; Uvicorn `main:app :8000`; código efetivo no snapshot `reconstrucao/20270102/bot-api-app.tar.gz`.
- Muitos módulos vêm de bind mounts de releases históricas no host; o snapshot já contém o conteúdo efetivo de `/app`. Não montar volume nomeado como bind de diretório (risco de `IsADirectoryError`).
- Rotas: `/`, `/health`, `/readyz`, `POST /atender`, `POST /webhooks/waha`, `POST /internal/bot-console/preview`, `/api/notificacoes` (GET/PUT), `micro_auth` opcional.
- Módulos: `modules/chatbot/runtime.py|transport.py`, `modules/waha.py`, `modules/atual_consulta_catalogo_final.py`, `modules/atual_catalogo_painel.py`, `modules/panel_db_catalog.py`, `modules/saudacao_p0.py`, `modules/atual_saudacoes.py`, `modules/fallback_sjc.py`, `modules/pending_human_runtime.py`, `modules/ops_*` (identidade/atendimento/grupos/controle humano), `modules/atual_resiliencia.py`, `modules/bot_console_preview*.py`, `modules/notificacoes_api.py`, `modules/readiness.py`, `modules/runtime_guard.py`, `modules/session_scope.py`.
- Dependências: PostgreSQL (`DATABASE_URL`, banco `atual_pecas_bd`), Redis (`REDIS_HOST=redis`), WAHA (`WAHA_URL=http://waha-contingencia-03:3000`), painel (`ATUAL_PANEL_DATABASE_API_URL=http://panel-primary:8080`), tokens de catálogo/preview.
- Segredos/arquivos privados do bot: `/app/.atual_waha_api_key`, `/app/.ops_identity_config.json`, `/app/data/mensagens.json`, `/app/data/sinonimos.json`, `/run/secrets/atual_catalog_token`, `/run/secrets/bot_console_preview_token`, `/run/secrets/db-password`. Não estão no tar; restaurar do backup seguro.
- WAHA: engine GOWS, API key em env/arquivo, sessões no volume `atual-waha-webjs-canais-gows`; `atual-04` sem webhook; `atual-03` via filtro `atual-filtro-eventos-03` (`UPSTREAM` aponta para o bot-api na rede recovery); `atual`/`atual-02` via `atual-basic-api` (HAProxy).
- Filtro linha 3: FastAPI `filtrar_linha3:app` na porta 8095, recebe webhook WAHA e encaminha ao bot-api; filtro de corte (`atual-pecas-basic-filtro-eventos-corte-1`) descarta eventos antigos.
- Log-exporter: roda `python3 /export/export_logs.py`, consulta `bot_fallback_audit`, `bot_order_message_events`, `customer_orders` e `ops.attendance_messages`, grava CSV/JSON em `/logs` (host `stack/logs-export`), intervalo 300 s.

## 7. Impressão, agente Windows e coletor WA4

- **No painel:** `print_agent.py` (router `/api/print-agent/*`), `windows_collector.py`, tabelas `print_agent_*`; agente nativo PowerShell em `static/print-agent-windows.ps1` (mesma versão `AGENT_VERSION` do backend).
- **Fluxo nativo:** agente instalado em `%LOCALAPPDATA%\AtualPecas\Agente\` (auto-start), envia inventário/heartbeat a `/native/windows`, retira cupom em `/native/next` (somente estação/revisão designada), imprime em processo filho (serial COM, fila Windows ou TCP 9100), confirma em `/native/result` (`accepted=true/false`). Servidor devolve atualização de script no `/native/windows` quando versão difere.
- **Seleção:** painel → Agente de impressão → Computador coletor; seleção `station` + impressora + modo (`manual`, `default`, `paused`), lease/revisão; somente um coletor ativo. Lista impressoras USB/Serial, Windows e rede/IP; teste de impressão isolado sem pedido/estoque; diagnóstico de pré-requisitos.
- **Token nativo:** `/run/secrets/native-printer-token` no painel (cópia host em `stack/secrets/native-printer-token`); reinstalar/recriar se o container for recriado sem volume. O proxy encaminha Bearer apenas para os três POSTs nativos.
- **Cupom oficial:** 80 mm, 2 vias (cliente/loja), ESC/POS com CP860, corte parcial/total; fonte de verdade `PADRAO_CUPOM_OFICIAL.md`. Não incluir propaganda/rodapé do bot.
- **Coleta WA4:** loops do painel (`orders_only_loop`/`receive_only_loop`) consultam WAHA a cada ~0,5–30 s conforme modo; parser de mensagens das vendedoras, assistente, outbox, fila de impressão e logs. `wa4_collection_assistant_v1` desliga para “somente recepção”. `WA4_RECEIVE_ONLY`, `WA4_ORDERS_ONLY`, `WA4_TEST_SENDERS`, `WA4_FUTURE_STARTS` controlam o modo.
- **Sem impressão automática:** painel também gera comprovantes/cupons via navegador (iframe 80 mm) para comprovante de pagamento, cupom de devolução/troca e orçamento.

## 8. Autenticação, segurança e permissões

- **Portal admin:** login `POST /login`; hash Argon2id; sessão `itsdangerous` assinada com `SESSION_SECRET`; cookie `HttpOnly`/SameSite (configurável `COOKIE_SECURE`); proteção de tentativas e confirmação administrativa.
- **Proxy do painel:** HMAC SHA-256 sobre timestamp + nonce + método + path + query + sha256(body), segredo compartilhado `panel-proxy-hmac` (≥32 bytes), skew 60 s e nonce de uso único; somente usuário mestre/delegado autorizado recebe asserção.
- **Painel:** login próprio em `/api/auth/login`; senha PBKDF2-SHA256 600.000 iterações; sessão cookie HttpOnly `atual_panel_session` 12 h; CSRF `atual_panel_csrf` em mutações; bootstrap público desabilitado (410). A sessão do mestre pode vir do proxy assinado.
- **Política de rotas:** `panel_auth.py` define `route_policy` por prefixo/método; rota desconhecida sob `/api/` nega (fail closed). Permissões por ação (`orders:*`, `returns:*`, `customers:*`, `inventory:*`, `collaborators:*`, `settings:*`); `admin` total; `delegated_admin`/`combined` por permissão; `seller` limitado a pedidos + devolução básica; `mobile_stock` limitado a estoque.
- **Senhas especiais:** Financeiro e Estatísticas têm hash PBKDF2 próprio em `panel_finance_security`/`panel_statistics_security`, bloqueio 5 tentativas/15 min, cookie de desbloqueio (30 min para Financeiro), auditoria; cancelamento de pedido reutiliza a senha do Financeiro.
- **Segredos (somente localização):**
  - `bd/secrets/postgres_password` → `/run/secrets/bd_postgres_password` (bd) e `/run/secrets/db-password` (painel);
  - `bot-catalog-api-token`, `bot-console-preview-token`, `panel-proxy-hmac`, `native-printer-token`, `waha-photo-access.json` em `/run/secrets/` / `stack/secrets/`;
  - `WAHA_API_KEY` em WAHA, bot-api, admin, `.atual_waha_api_key` e `waha-photo-access.json`;
  - `DATABASE_URL`/`OPS_DB_PASSWORD` (não logar);
  - `atual-cloudhoster.token` (cloudflared);
  - `.ops_identity_config.json` (volume `atual_basic_api`);
  - `admin.env` legado (lab-private).
- **Regra:** nunca copiar valores de segredos, senhas, tokens, hashes ou dumps de dados para documentos, logs, issues ou Git. Este repositório contém apenas caminhos, nomes e exemplos (`env/*.env.example`).
- **Dados pessoais:** nomes/telefones de clientes, mensagens e sessões WAHA ficam apenas em banco/volume/backup criptografado; logs de impressão seguem retenção configurável.

## 9. Deploy, operação e rollback

### 9.1 Como o código é publicado
- O painel em produção pode ter arquivos alterados por `docker cp` na camada gravável do container (além da imagem). **Recriar o container sem copiar os arquivos versionados perde essas alterações.** Sempre manter cópias em `coletor-windows-20261231/` (raiz do painel) e/ou no snapshot.
- Alterações de bot-api podem estar em bind mounts no host (`/home/master/runtime-releases/...`, `/home/master/overlays/...`, `/home/master/projetos/AtualPecas/stack/runtime-releases/...`); o caminho exato está em `ESTADO_FUNCIONAL_BOT_20261231.md` e `container_inventory.json`.
- Procedimento padrão de publicação (somente stack `atual-pecas-basic`):
  1. backup dos arquivos/tabelas em `/home/backups/atualpecas/<slug>-<data>/`;
  2. editar cópia local versionada; validar sintaxe (`ast.parse`/`py_compile`, `node --check`) e teste transacional com rollback;
  3. copiar ao host remoto via `scp` e ao container via `docker cp`;
  4. `docker exec <container> chown 1000:1000 <arquivos>`;
  5. reiniciar somente o container afetado (`docker restart ...`); nunca reiniciar/tocar outras stacks;
  6. conferir health/readyz e logs;
  7. gerar patch, atualizar docs/VERSION/CHANGELOG/manifest/snapshot e commitar/tag/push no Git;
  8. validar em navegador autenticado quando houver UI (Ctrl+F5 se cache).
- Health checks:
  - painel: `GET /health` → `{"status":"ok",...}`; via ingress/admin `/painel-operacional/health`;
  - bot: `GET /health` → `{"status":"healthy"}`; `GET /readyz` → `{"status":"ready","checks":{"postgres":"ok","redis":"ok"}}`;
  - admin: `GET /health` (valida WAHA/sessões);
  - banco: `docker ps` healthy + consultas de contagem/constraints.
- Cache-busting: qualquer mudança em estáticos exige novo `?rev=` em `static/index.html` (e nos pontos que montam URL, ex.: iframe de canais).

### 9.2 Backup e recuperação de desastre
- **Runbook mestre:** `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md` (seção 13) + `reconstrucao/20270102/README.md`.
- Artefatos que precisam existir fora do GitHub (off-site, cifrados):
  1. dump de dados do banco `atual_pecas_bd` (preferencialmente `pg_dump -Fc`; `scripts/backup_completo.sh` gera);
  2. segredos/arquivos privados (tar de `stack/secrets`, `bd/secrets`, `tunnel-runtime`, `lab-private/admin.env`, `bot-catalog-api-token`, `.ops_identity_config.json`, `.atual_waha_api_key`) ou capacidade de regenerá-los de forma consistente;
  3. volume WAHA (`/app/.sessions`) ou os 4 celulares para reemparelhar QR;
  4. token do túnel Cloudflare ou acesso à conta/DNS `atual.cloudhoster.app`;
  5. agente Windows/instalador, token nativo, config de impressoras/drivers/rede e acesso ao PC da loja;
  6. imagens customizadas (`docker save`) ou build a partir dos snapshots/Dockerfiles;
  7. credencial Google Sheets somente se voltar a usar importação (hoje pausada).
- **Reconstrução resumida (9 fases do RAIO X):** preparar host limpo → preencher envs/segredos → buildar imagens a partir do snapshot → subir banco e restaurar schema+dump → subir Redis/WAHA/painel/bot/admin/ingress e validar health → subir auxiliares/túnel → restaurar rotinas host → instalar/validar agente Windows e impressão → checklist de validação (health, WAHA 4 sessões, login, catálogo/bot, venda/estoque/cupom, devolução/troca/película, lista de compras, impressão física, backup/restauração).
- **Atenção operacional atual (02/01/2027):**
  - cron `/etc/cron.d/atual-pecas-backup` aponta para containers antigos inexistentes (`atual-postgres`/`atual-redis`) — **não há backup diário automático válido do banco atual**;
  - timers `atualpecas-contatos-backup` e `atualpecas-storage-metrics` estão falhando;
  - volume WAHA e segredos não têm backup automático; manter cópia off-site e testar restauração periodicamente.
- **Rollback de código:** restaurar `.before` do backup no container/host afetado, `chown 1000:1000`, reiniciar somente o container, conferir health/readyz; para banco, aplicar SQL de rollback da release ou restaurar dump/tabelas do backup. Sempre registrar o rollback em `audit_events`/documento quando aplicável.

## 10. Matriz de componentes e responsabilidades

| Necessidade | Onde fica |
|---|---|
| Regra comercial / dados | Banco `atual_pecas_bd` + `main.py` + módulos de domínio |
| Tela e navegação | `static/index.html` + JS/CSS em `static/` + proxy do admin |
| Autenticação do painel | `main.py` + `panel_auth.py` + `auth.js` |
| Autenticação do portal/proxy | `admin` (`app.py`, `pair3.py`) + HMAC `panel-proxy-hmac` |
| Atendimento WhatsApp 1–3 | `bot-api` + módulos bind-mounted + WAHA + filtro linha 3/router |
| Coletor/assistente WhatsApp 4 | `panel-primary` (`print_agent.py`) + WAHA `atual-04` |
| Impressão | `print_agent.py` + `print-agent-windows.ps1` + agente no PC + fila/tabelas |
| Catálogo do bot | Banco do painel + endpoints internos `/api/bot/panel-catalog/*` |
| Métricas/custos de canais | `whatsapp_canais_ui.py` + `ops.attendance_messages` + `print_agent_queue` + outbox |
| Backup/reconstrução | `reconstrucao/20270102/` + `RAIO_X_*` + `/home/backups/atualpecas/` |

## 11. Limites e cuidados de evolução

- **Isolamento absoluto:** alterar somente `atual-pecas-basic` (painel, banco, bot-api quando necessário); nunca tocar `ponto7`, `servmil`, `abbade`, `logcol`, `portainer` ou outras stacks.
- **R-40:** proibido alterar com risco de falha sem backup, rollback e teste; em dúvida, parar e perguntar ao proprietário.
- **Código histórico em bind mounts:** o bot-api depende de caminhos de releases no host; o snapshot `bot-api-app.tar.gz` é a referência portátil. Não montar diretório de volume como bind de arquivo.
- **Mudanças de schema:** aditivas/idempotentes, com migração versionada em `coletor-windows-20261231/` e rollback correspondente; o dump de schema é a autoridade para reconstrução.
- **Recriar container do painel:** recopiar todos os arquivos versionados alterados (principalmente `main.py`, `print_agent.py`, `whatsapp_canais_ui.py`, `static/*`) e recriar `/run/secrets/native-printer-token`, `db-password`, `panel-proxy-hmac`, tokens de bot etc.
- **Segredos e PII nunca no Git:** manter o bundle de reconstrução sanitizado.


---

<a id="mini-git-do-projeto"></a>

# Mini Git do Projeto — Atual Peças

**Versão do repositório:** 1.5.5  
**Data:** 02/01/2027  
**Repositório oficial:** `git@github.com:AcibAbbade/AtualPecas.git` (branch `master`)  
**Workspace local:** `/home/master/Documentos/Projeto Padrão`  
**Cópia no servidor:** `/home/master/Documentos/Projeto Padrão` (host `wyse1`, usuário `master`)

Este é o guia rápido e obrigatório de Git, versionamento, deploy e rollback da stack `atual-pecas-basic`. Ele existe para que qualquer pessoa consiga entender o histórico, publicar uma correção com segurança e restaurar uma versão anterior.

## 1. Ideia em 1 minuto

- **Git** guarda fotografias (commits) do projeto ao longo do tempo. Cada commit tem um identificador (hash), autor, data e mensagem.
- **Working tree** = arquivos que você está editando.
- **Stage/index** = arquivos selecionados para o próximo commit (`git add`).
- **Commit** = registro local da mudança (`git commit`).
- **Branch** = linha de desenvolvimento; aqui usamos a principal `master`.
- **Remote/origin** = GitHub (`origin`); `git push` envia commits e tags.
- **Tag** = marca de uma versão/release; usamos tags anotadas `vX.Y.Z`.
- **Patch** = arquivo `.patch` com a diferença de código de uma entrega, guardado em `coletor-windows-20261231/` para consulta/rollback.
- **Manifesto** = `coletor-windows-20261231/MANIFEST_SHA256.txt` com hashes SHA-256 dos arquivos versionados importantes.
- **VERSION** e **CHANGELOG.md** = versão atual e histórico legível de cada release.

## 2. Regras de ouro do projeto

1. **Escopo isolado:** só alterar a stack `atual-pecas-basic` (painel, banco, bot-api quando necessário). Nunca tocar em `ponto7`, `servmil`, `abbade`, `logcol`, `portainer` ou outras stacks.
2. **Backup antes de mudar produção:** arquivos e tabelas envolvidas em `/home/backups/atualpecas/<slug>-<data>/` (`.before` + eventuais dumps/JSON).
3. **Teste antes de publicar:** `ast.parse`/`py_compile` em Python, `node --check` em JS, testes de banco em transação com **ROLLBACK**, validação no navegador quando houver UI, sempre sem deixar dados de teste.
4. **R-40:** se houver risco de falha (trocar módulos/versões, recriar container, mexer em human gate/pausa, montar volume como bind de arquivo), parar e confirmar com o proprietário.
5. **Nada de segredos/PII no Git:** nunca commitar senhas, tokens, chaves, hashes de senha, `.env` reais, dumps de dados, contatos, mensagens ou sessões WAHA. Só caminhos e exemplos sanitizados.
6. **Não commitar arquivos não rastreados de outros projetos:** `ponto7/`, `Organizacional/`, `README_organizacional.md` etc. podem aparecer como `??` no `git status`; usar `git add` sempre com caminhos explícitos.
7. **Versionamento agressivo e documentado:** toda alteração relevante atualiza `VERSION`, `CHANGELOG.md`, `INDICE_DOCUMENTOS.md`, documentação específica (`documentacao/` e docs de release), patch, `MANIFEST_SHA256.txt` e, quando muda código de produção, o snapshot de reconstrução.
8. **Produção reconciliada com Git:** o estado publicado no container deve ter cópia/hash conferido no repositório e o deploy deve ser registrado em commit/tag/push.
9. **Nunca reescrever histórico compartilhado:** não usar `push --force` na `master` nem `reset --hard` em branch publicada; para desfazer algo já publicado, usar `git revert` ou novo commit.
10. **Cada release tem tag anotada** `vX.Y.Z` e push da branch + tag; conferir com `git ls-remote`.

## 3. Fluxo padrão de uma alteração (passo a passo)

### 3.1 Antes de editar
```bash
cd "/home/master/Documentos/Projeto Padrão"
git status --short
git log --oneline -5
git pull --ff-only origin master
```
- Conferir se `master` está limpa em relação aos arquivos rastreados; arquivos `??` de outros projetos ficam intocados.
- Criar backup no host de produção (quando houver):
```bash
SSH="ssh -i ~/.ssh/ssh-key-wyse-152 -o ConnectTimeout=8 -o BatchMode=yes master@192.168.0.152"
$SSH "mkdir -p /home/backups/atualpecas/<slug>-<data>"
$SSH "docker cp atual-pecas-basic-panel-primary-1:/app/app/<arquivo> /home/backups/atualpecas/<slug>-<data>/<arquivo>.before"
# Se envolver banco: gerar dump/JSON das tabelas envolvidas no backup.
```

### 3.2 Editar e testar localmente
- Manter os fontes versionados em `coletor-windows-20261231/` (cópias integrais dos arquivos do painel relevantes) e os estáticos em `coletor-windows-20261231/static/`.
- Exemplos de validação:
```bash
python3 - <<'PY'
import ast
ast.parse(open('coletor-windows-20261231/main.py', encoding='utf-8').read())
print('py ok')
PY
node --check coletor-windows-20261231/static/orders-panel.js
```
- Banco: rodar o script de teste dentro do container do painel em transação com `ROLLBACK` (ou backup/restauração quando inevitável), sem criar dados reais/permanentes.
- UI: validar em navegador autenticado (recarga com `ignoreCache`/Ctrl+F5) e conferir ausência de rolagem/corte/erros de console relevantes.

### 3.3 Publicar somente na stack correta
```bash
# Enviar cópias para o host remoto (backup + staging)
scp -i ~/.ssh/ssh-key-wyse-152 \
  coletor-windows-20261231/whatsapp_canais_ui.py \
  coletor-windows-20261231/static/orders-panel.js \
  coletor-windows-20261231/static/index.html \
  master@192.168.0.152:/home/backups/atualpecas/<slug>-<data>/

# Copiar ao container e ajustar dono
$SSH "docker cp /home/backups/atualpecas/<slug>-<data>/whatsapp_canais_ui.py atual-pecas-basic-panel-primary-1:/app/app/whatsapp_canais_ui.py"
$SSH "docker cp /home/backups/atualpecas/<slug>-<data>/orders-panel.js atual-pecas-basic-panel-primary-1:/app/app/static/orders-panel.js"
$SSH "docker cp /home/backups/atualpecas/<slug>-<data>/index.html atual-pecas-basic-panel-primary-1:/app/app/static/index.html"
$SSH "docker exec atual-pecas-basic-panel-primary-1 chown 1000:1000 /app/app/whatsapp_canais_ui.py /app/app/static/orders-panel.js /app/app/static/index.html"
$SSH "docker restart atual-pecas-basic-panel-primary-1"
```
- Bot-api: quando necessário, alterar o arquivo no caminho de bind correto no host e reiniciar somente `atual-pecas-basic-bot-api-1`; conferir `/health` e `/readyz`.
- **Nunca** reiniciar outras stacks/containers.
- Conferir health:
```bash
$SSH "docker exec atual-pecas-basic-panel-primary-1 python -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5).read().decode())\""
$SSH "docker exec atual-pecas-basic-bot-api-1 python -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=10).read().decode())\""
```
- Se alterou JS/CSS, atualizar o `?rev=` em `static/index.html` e copiar o `index.html`.

### 3.4 Gerar patch e atualizar documentação/versão
```bash
# Exemplo de patch contra o HEAD atual (antes de commitar)
git show HEAD:coletor-windows-20261231/static/orders-panel.js > /tmp/orders_head.js
diff -u --label a/static/orders-panel.js --label b/static/orders-panel.js \
  /tmp/orders_head.js coletor-windows-20261231/static/orders-panel.js \
  > coletor-windows-20261231/orders_panel_<assunto>_<data>.patch || true
```
Atualizar:
- `VERSION` (SemVer: `patch` para correção, `minor` para recurso compatível, `major` para quebra);
- `CHANGELOG.md` com seção `## [X.Y.Z] - AAAA-MM-DD` (Added/Changed/Fixed/Removed, testes, backup, patch);
- `INDICE_DOCUMENTOS.md` (versão atual + novo documento);
- documentação do assunto em `documentacao/` e/ou doc de release;
- `coletor-windows-20261231/MANIFEST_SHA256.txt` (recalcular SHA-256 dos arquivos alterados/novos);
- snapshot `reconstrucao/20270102/` quando houver mudança de código/config:
  - `docker exec atual-pecas-basic-panel-primary-1 tar --exclude='__pycache__' --exclude='*.pyc' --exclude='*.bak' --exclude='*.pre-*' -C /app -czf - app > reconstrucao/20270102/panel-app.tar.gz`
  - atualizar `static_files_painel.tsv` e `reconstrucao/20270102/MANIFEST_SHA256.txt`.
- Sincronizar docs/arquivos versionados no host remoto (ex.: `/home/master/Documentos/Projeto Padrão/`) com `scp`.

### 3.5 Commit, tag e push
```bash
git status --short
# Adicionar somente os caminhos desta entrega:
git add VERSION CHANGELOG.md INDICE_DOCUMENTOS.md documentacao/ \
  coletor-windows-20261231/<arquivos alterados> \
  coletor-windows-20261231/<patch>.patch \
  coletor-windows-20261231/MANIFEST_SHA256.txt \
  reconstrucao/20270102
git commit -m "fix(canais): limita os 4 iPhones a 860px em monitores largos - 20270102" \
  -m "- descreve a causa e a correção
- lista validação, backup, patch e docs"
git tag -a v1.5.3 -m "Release v1.5.3 - 20270102 - limite de tamanho dos iPhones"
git push origin master
git push origin v1.5.3
git ls-remote origin master refs/tags/v1.5.3
git rev-parse HEAD
```
- Conferir que o hash do `HEAD` local é igual ao `refs/heads/master` do `origin` e que a tag aponta para o commit (tag anotada tem objeto próprio; `git ls-remote` mostra o objeto da tag).
- Prefixos de commit usados no projeto: `feat(scope):`, `fix(scope):`, `style(scope):`, `docs(scope):`, `chore(scope):`, com descrição curta em português e data quando o padrão recente pedir.

## 4. Comandos essenciais

| Objetivo | Comando |
|---|---|
| Ver situação | `git status --short` |
| Ver diferenças não staged / staged | `git diff` / `git diff --staged` |
| Ver histórico resumido | `git log --oneline --decorate -10` |
| Ver um commit/arquivo | `git show <hash>` / `git show <hash>:caminho` |
| Baixar atualizações sem merge | `git pull --ff-only origin master` |
| Selecionar arquivos específicos | `git add caminho1 caminho2` |
| Descartar alteração local de um arquivo rastreado | `git restore caminho` (cuidado: perde edição não salva) |
| Tirar arquivo do stage | `git restore --staged caminho` |
| Commitar | `git commit -m "tipo(escopo): resumo"` |
| Criar tag anotada | `git tag -a v1.5.5 -m "Release v1.5.5 - 20270102 - ..."` |
| Enviar branch/tag | `git push origin master` / `git push origin v1.5.5` |
| Conferir remoto | `git ls-remote origin master refs/tags/v1.5.5` |
| Listar tags locais | `git tag -n --sort=-v:refname` |
| Desfazer commit já publicado (seguro) | `git revert <hash>` → commit → push |
| Voltar arquivo para versão do commit | `git show <hash>:caminho > caminho` |
| Gerar patch simples | `git format-patch -1 <hash>` ou `diff -u` (como acima) |
| Verificar hash de arquivo | `sha256sum arquivo` |

## 5. Versionamento e tags

- **SemVer:** `MAJOR.MINOR.PATCH`. Exemplos reais: `1.5.0` (regras de película/trocas/créditos/lista negativa), `1.5.1` (entrega de balcão sem reimpressão), `1.5.2` (raio X + bundle de reconstrução), `1.5.3` (limite dos 4 iPhones), `1.5.4` (rótulo “Entregar Pedido”), `1.5.5` (documentação completa).
- **Arquivo `VERSION`** contém apenas a versão atual (ex.: `1.5.5`).
- **`CHANGELOG.md`** é a fonte legível das releases; a entrada mais recente fica no topo.
- **Tags** são anotadas (`git tag -a vX.Y.Z -m "..."`), nunca movidas/reescritas depois de publicadas.
- **Patch** de cada entrega fica versionado em `coletor-windows-20261231/` com nome descritivo (`<assunto>_<data>.patch`), e SQL/migrações relacionados também (`*.sql`).
- **Manifesto** deve ser regenerado após mudanças: o script usado nas entregas recalcula hashes dos arquivos alterados/novos e mantém a ordem existente.

## 6. Rollback

### 6.1 Rollback de código no container (rápido, sem Git)
```bash
BK=/home/backups/atualpecas/<slug>-<data>
C=atual-pecas-basic-panel-primary-1
$SSH "docker cp $BK/<arquivo>.before $C:/app/app/<caminho>"
$SSH "docker exec $C chown 1000:1000 /app/app/<caminho>"
$SSH "docker restart $C"
# Conferir /health (e /readyz do bot quando aplicável)
```
### 6.2 Rollback de dados
- Preferir o SQL de rollback versionado da release (ex.: `returns_film_default_payment_rollback_20270102.sql`).
- Se não houver SQL de rollback, restaurar as tabelas/estado do backup (`tables.sql`, dump/JSON), em transação, conferindo contagens e constraints.
- Nunca apagar/restaurar dados de produção sem backup prévio e validação.

### 6.3 Rollback via Git
```bash
# Reverter uma release inteira preservando histórico
git revert --no-edit <hash>
git push origin master
# Criar nova tag de correção (ex.: v1.5.6) após validar
```
- Não usar `git reset --hard` para “voltar” a `master` publicada; isso reescreve histórico e pode perder trabalho. Use `git revert`.
- Em caso de desastre total do host, seguir a reconstrução em `documentacao/CONSTRUCAO_SISTEMA.md` e `RAIO_X_SISTEMA_ATUAL_PECAS_20270102.md`.

## 7. Checklist rápido antes de qualquer push

- [ ] `git status --short` revisado; nenhum segredo/PII/arquivo não rastreado de outro projeto no stage.
- [ ] Backup prévio existe em `/home/backups/atualpecas/<slug>-<data>/`.
- [ ] Testes de sintaxe/transacionais/navegador passaram (sem dados de teste remanescentes).
- [ ] Deploy feito apenas na stack `atual-pecas-basic` e health/readyz conferidos.
- [ ] `VERSION` e `CHANGELOG.md` atualizados; `INDICE_DOCUMENTOS.md` e `documentacao/` atualizados.
- [ ] Patch e SQL (se houver) salvos em `coletor-windows-20261231/`.
- [ ] `MANIFEST_SHA256.txt` e snapshot de reconstrução atualizados quando aplicável.
- [ ] Docs/arquivos sincronizados no host remoto, se aplicável.
- [ ] Commit com mensagem clara, tag anotada `vX.Y.Z`, push de `master` + tag e `git ls-remote` conferido.


---

<a id="roadmap"></a>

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


---

<a id="site-map"></a>

# Site Map — Atual Peças

**Versão do repositório:** 1.5.5  
**Data de referência:** 02/01/2027

Este mapa descreve as telas, menus, submenus, modais e rotas da stack `atual-pecas-basic`. O painel operacional é uma **SPA** (Single Page Application): a maior parte das telas é controlada por estado interno (`state.view`, `workflowState.*`, `settingsTab`, `service`) e não possui URL própria por tela. O acesso direto ao sistema usa `/painel-operacional/` (via admin/ingress) e parâmetros de entrada (`?access=admin&section=...`, `?module=estoque-movel`, `?section=...`).

## 1. Endereços de acesso

| Endereço | Destino |
|---|---|
| `https://atual.cloudhoster.app/` | Redireciona para `/painel-operacional/` (entrada oficial do painel; login/Proxy) |
| `https://atual.cloudhoster.app/painel-operacional/` | Painel operacional (SPA) |
| `https://atual.cloudhoster.app/painel-operacional/whatsapp-canais` | Tela embutida Canais WhatsApp (iframe dos 4 iPhones; `?theme=rosa&rev=...`); `Cache-Control: no-store` |
| LAN: `http://192.168.0.152:8089/painel-operacional/` | Mesmo painel pela rede local |
| `https://atual.cloudhoster.app/login` | Login do portal administrativo (mestre) / parceiro de pareamento |
| `/dashboard-3`, `/avancado`, `/admin-novo`, `/admin/fontes-dados`, `/admin/apis` | Telas administrativas/legadas do portal admin (autenticadas) |
| `/api/*` (painel), `/painel-operacional/api/*` (via proxy) | API do painel |
| `/webhooks/waha` (bot-api :8000) | Webhook WAHA das linhas 1 e 2 (via `atual-basic-api`/bot-router) |
| `http://atual-filtro-eventos-03:8095/webhooks/waha` | Webhook WAHA da linha 3 (filtro → bot-api) |
| `/api/print-agent/native/{windows,next,result}` | API nativa do agente Windows (Bearer próprio) |

## 2. Mapa do painel operacional (SPA)

### 2.1 Navegação principal (barra lateral)
A barra lateral exibe conforme permissão do usuário:

1. **Atendimento** (`overview`) — venda rápida/atendimento e consulta de produtos.
2. **Pedidos** (`orders`) — gestão de pedidos, pagamentos, entregas, cancelamentos e garantias.
3. **Devoluções e trocas** (`returns`) — devoluções, trocas, cupons, fornecedor e garantias (`warranties`).
4. **Mobile** (`inventory`, quando modo Mobile/estoque) — tarefas de estoque em interface própria.
5. **Gestão** (`management`) — Cadastros, Produtos e estoque, Financeiro e Configurações.
6. **BOT** (`bot-chat`, quando permitido) — chat de consulta/prévia do bot.
7. **Ajuda** (`help`, view disponível a qualquer autenticado) — guia operacional.
8. **Sair** — encerra sessão; **Barra de temas** (verde/rosa/roxo/cinza/básico); rodapé com usuário e função.

### 2.2 Atendimento (Venda rápida / balcão)
- **Cliente:** busca/cadastro por nome, WhatsApp, loja; sugestões de duplicidade; ficha rápida; créditos disponíveis (modal “Crédito disponível”).
- **Catálogo:** busca por nome/modelo/código, filtros de categoria/tipo/marca/fornecedor/qualidade/aro; preferência local de categorias exibidas; indicação de disponibilidade/estoque.
- **Montagem do pedido:** carrinho com quantidade, item manual, remoção; visualização de prévia do comprovante 80 mm (orçamento e cupom).
- **Barra “Pagamento do balcão”:** Vendedor, Pagamento (Pix/Dinheiro/Crédito), Crédito usado, Cancelar, Salvar, Finalizar/Finalizar e imprimir.
- **Popup “Digite o Valor recebido”** (Dinheiro): Continuar, Alterar Forma de Pgt, × Fechar; validação/retomada de finalização.
- **Diálogo de estoque sem contagem/sem saldo:** ajustar estoque/contar, continuar com aprovação de estoque negativo, cancelar.
- **Ações:** salvar rascunho/pedido, emitir comprovante, finalizar venda direta (`/api/orders/counter-sale`) quando coletor pronto.
- **Botão “Pedidos salvos”** e acesso aos pedidos.

### 2.3 Pedidos
- **Lista de pedidos:** busca (número, cliente, WhatsApp, produto, SKU), filtro cliente, período, situação, paginação; selo/observação WA4 e status de teste; ações de ficha/impressão; botão “Fila WhatsApp 4” (quando permitido).
- **Novo pedido:** cliente, origem, prazo, observação, itens do catálogo ou manuais, fornecedor, salvar; emissão de comprovante e seleção de vendedor.
- **Detalhe do pedido (modal):** dados do cliente/snapshots, origem, prazo, etapa, reserva/estoque, observação; itens com preço venda/pago e ações; histórico; garantias.
- **Ações do pedido:** emitir/emitir novamente comprovante de pagamento; **Registrar retirada/entrega**; **Outra retirada**; **Entregar Pedido** (balcão já impresso, sem reimpressão); **Cancelar pedido** (senha do Financeiro); transições de status/itens; **2ª via do cupom**; **Ficha do cliente**; **Alterar cadastro**.
- **Checkout:** modal de confirmação de pagamento/carimbo, destinatário, retirada/entrega, Pix/Dinheiro/Crédito, crédito, aviso de crédito para WhatsApp/motoboy, comprovante final 80 mm.
- **Modal “Pedido entregue”** (para pedidos de outras origens): confirmação + comprovante final/Imprimir; balcão não abre essa tela.
- **Modais relacionados:** seleção/cadastro rápido de vendedor; emitir garantia; ocorrência/solicitação de garantia; cancelamento com senha do Financeiro.
- **Garantias (view `warranties`):** lista com filtros (cliente, número, produto/SKU, período, situação), ficha da garantia, solicitações ao fornecedor, eventos/histórico.

### 2.4 Devoluções / Trocas
- **Consulta de devoluções:** filtros por cliente/pedido/produto, período, tipo, situação, fornecedor, categoria, marca, qualidade; lista paginada; abrir processo.
- **Localizar cliente e pedidos:** busca por nome/WhatsApp; lista de pedidos entregues do cliente; “Conferir itens” mostra itens, fornecedor, valor pago, estoque para troca, garantia; ações **Devolver** e **Trocar**.
- **Formulário de devolução/troca:** vendedor, quantidade, motivo, tipo/resolução; pergunta de película para telas (Sim/Não + valor/busca no catálogo); peça substituta (troca); fornecedor; diferença esperada; confirmação de pagamento da diferença (Pix/Dinheiro/Cartão); crédito do cliente (consentimento) quando elegível; gera cupom 80 mm / comprovante.
- **Ficha do processo:** dados do cliente/pedido/item, valores históricos vs. atuais, película, diferença/pagamento, cupom de reembolso (autorizar/imprimir/validar pagamento/cancelar), status e histórico, solicitações ao fornecedor.
- **Cupom de reembolso 80 mm** e **cupom de troca 80 mm** (impressão/visualização pelo navegador).
- **Lista de trocas com fornecedor** (também acessível em Produtos e estoque → Trocas com fornecedor): filtros, resumo por fornecedor, atualização de situação, impressão A4.
- **Garantias:** ver seção 2.3 (view acessível pelo fluxo de devoluções/pedidos conforme permissão `returns:view`).

### 2.5 Mobile (modo estoque móvel)
Exibido para usuários com `login_mode=mobile_stock` ou entrada `?module=estoque-movel`:
- **Início Mobile:** tiles conforme permissão — Conferência física, Estoque, Cadastrar, Lista de compras, Configurações (Atendimento Automático), Fornecedores/Trocas.
- **Conferência física:** criar sessão por escopo, iniciar contagem, scanner/código, contagem por item, pendências, concluir; consultar sessões/histórico.
- **Estoque:** produtos com busca/filtros, ficha, contagem/ajuste de saldo, mínimos em lote.
- **Cadastrar:** categorias/cadastros, modelos, fornecedores e produtos.
- **Lista de compras:** consulta, filtros, geração, edição de quantidades/mínimos, reposição.
- **Fornecedores/Trocas:** cadastro de fornecedores e lista de trocas.
- Navegação própria com Voltar/Início/Sair.

### 2.6 Gestão
Aba **Gestão** (`management`) agrupa abas superiores:

#### 2.6.1 Cadastros (`records`)
- **Clientes:** busca por código/nome/WhatsApp/e-mail/loja, lista, criar/editar, bloquear/arquivar/reativar, **Mesclar** e **Desfazer mesclagem**, detalhes (pedidos, devoluções, créditos, aliases, ficha).
- **Colaboradores:** lista/busca/filtro por situação, novo colaborador, edição, ativar/desativar, arquivar/excluir/restaurar, perfil com permissões, permissões temporárias, funções rápidas (Estoque/Vendas), “Tornar administrador”, níveis e permissões de acesso, vendedores de cadastro rápido.
- **Fornecedores:** consulta/cadastro/edição de fornecedores e vínculos/cobertura.
- **Catálogo:** subseções **Categorias** (árvore, termos de normalização, mínimo/monitoramento, arquivar/reativar), **Fabricantes de aparelhos**, **Qualidade**, **Modelos de aparelhos** (com aliases/códigos).

#### 2.6.2 Produtos e estoque (`inventory`)
- **Produtos:** busca global, filtros (categoria/tipo, aparelho, fornecedor, qualidade, aro, disponibilidade, status ativo/arquivado), actions do catálogo (cadastrar, editar, arquivar/reativar, clonar, incluir na lista de compras, abrir ficha), ficha completa do produto (dados comerciais, código, barcode, preço/custo, estoque/mínimo, garantia, atributos, modelos compatíveis, fornecedores, fotos, apelidos de busca, relações).
- **Lista de compras:** filtros por busca/categoria/fornecedor/ordenação/estoque abaixo de; indicadores de estoque real/reservado/livre/mínimo/reposição/situação; edição de quantidades/mínimos; incluir item manual; configurar monitoramento; **Gerar lista** (com abatimento de trocas); imprimir A4/80 mm; **Reposição do estoque** (receber compras/trocas, conferir quantidades/faltas, confirmar entrada).
- **Trocas com fornecedor:** lista/filtros por fornecedor, categoria, marca, fabricante, qualidade, situação, período, ordenação; resumo; atualização de situação; imprimir A4; **Ressarcimento de telas** (somente admin/delegado): candidatos, inspeção física, custo/evidência, listas, pagamentos, encerramento, impressão.
- **Inventário:** **Resumo do inventário** (agrupado por categoria/fornecedor/fabricante/qualidade/modelo; produtos/unidades contadas/sem contagem) e **Conferências** (sessões, criação por escopo/recontagem, contagem, conclusão, cancelamento quando permitido, itens/relatórios, código WEFIX).
- **Histórico:** movimentos/auditoria de estoque com filtros (produto/código, fornecedor, categoria, período), quantidades anterior/nova, ator e tipo.
- Fornecedores/Catálogo também acessíveis em Cadastros; no Mobile aparecem conforme permissão.

#### 2.6.3 Financeiro (`finance`) e Estatísticas
- **Acesso ao Financeiro:** tela de desbloqueio por senha (ou criação da senha), botão trocar senha, bloquear; somente usuários autorizados (`panel_finance_users`/mestre).
- **Relatório financeiro:** filtros de período e filtros avançados (categoria, fornecedor, marca, fabricante, qualidade, vendedor); resumo (vendas brutas, devoluções, banco de créditos); rankings configuráveis (produtos mais/menos vendidos, clientes, vendedores, devoluções/trocas, bot); gráfico (produto/vendedor/cliente em barras/colunas/linha); cadastro de custo de produto com busca e salvamento versionado; tabela/detalhes.
- **Banco de Créditos:** busca de clientes com saldo, extrato, relatório, pedidos, retirada com recibo.
- **Estatísticas detalhadas:** botão expansível dentro do Financeiro (ou acesso administrativo): senha própria opcional, filtros por período/produto/categoria/fornecedor/vendedor, resumo, gráficos/ranking, impressão/PDF; bloquear/desbloquear.

#### 2.6.4 Configurações (`settings`)
Abas:
1. **Geral:** Ações do painel (sincronizar planilha quando aplicável/atualizar painel); **WhatsApp 4** (status/ativação do assistente de coleta, botão Configurar impressão); **Atualização das telas** (intervalo 0/15/30/60/120/300 s); **Sobre** (informações/armazenamento).
2. **Pedidos e devoluções:** reservas de estoque (ativa/prazo 1–30 dias) e catálogo exibido em Pedidos; devoluções e reembolsos (autorização de gerente, valor padrão da película, salvar); aviso do catálogo comercial (banco).
3. **Catálogo e estoque:** ações do catálogo, aviso de autoridade do banco, **Pedidos · catálogo exibido** (categorias e fabricantes visíveis, marcar/desmarcar, aplicar), ações rápidas, eventual mínimo em lote.
4. **Atendimento Automático** (frame Fiori Launchpad): seletor “Selecione” (Função do atendimento) com:
   - **Painel e respostas:** abas internas **Mensagens coletadas**, **Respostas** (regras de palavras-chave/reações/agradecimentos), **Apelidos de produtos**, **Resumo da coleta**, **Mensagens programadas**, **Rodapé**.
   - **Mensagens programadas:** 5 programas em tiles (texto, imagem, datas/janela, quando enviar, repetir, salvar/programar/pausar, estatísticas).
   - **Fallbacks e atendimento:** coleta de fallbacks (ligar/pausar), revisão, histórico, exportar CSV, limpar, abrir Painel de respostas.
   - **Categorias atendidas:** árvore de categorias com ativação do bot, ativar categoria/subcategorias, ativar demais, termos de normalização.
   - **Relacionamentos** (admin): qualidades × fornecedores, adicionar qualidade, vincular fornecedor/padrão.
   - **Produtos exibidos:** regras de visibilidade do catálogo/bot por fornecedor/categoria/marca/qualidade/fabricante/produto (`include`/`exclude`), total de produtos visíveis.
   - **Testar conversa:** console de prévia do bot com histórico, “Testar produto” (busca catálogo), nova conversa, sem envio real.
   - **Canais WhatsApp:** cabeçalho com seleção, seletor **Período** (7/30/90/180/365 dias), pills **Canais** e **Fallback**; iframe com os 4 iPhones (WhatsApp 1–3 + Coletor), status real, números, balões “Recebidas/Mensagens hoje”, total do período, custos API Oficial, ações Desligar/Conectar, foto/avatar, resumo total/valor estimado e explicação do cálculo; aba Fallback lista/limpa auditoria.
5. **Backup** (somente admin): cartões **Banco comercial completo** (baixar backup recuperável), **Vendas e clientes**, **Produtos**, e **Pacote de vendas e clientes**; restauração por procedimento técnico.
- **Tela Requisitos** (`requirements`, admin-only, acesso por permissão/view): mapa dos fluxos de negócio + lista viva + formulário de novo requisito.
- **Tela Ajuda** (`help`): guia operacional com fluxos e tópicos pesquisáveis.

### 2.7 Tela BOT / Console (`bot-chat`)
- Chat de consulta/prévia ao bot (permissão `inventory:bot.manage`), botão **Testar produto**, nova conversa, histórico de mensagens capturadas sem envio real.

### 2.8 Agente de impressão (modal/dialog)
Acessado por **Configurações → Geral → WhatsApp 4 → Configurar impressão** ou pelo cartão do Coletor em Canais WhatsApp / tela de pedidos (fila):
- **Computador coletor:** lista de PCs/impressoras, status online/sem comunicação, escolha de impressoras, **Testar impressão**, diagnóstico de pré-requisitos/ambiente, baixar agente Windows, atualizar, **Pausar impressão**, câmera de coleta (assistente de coleta), busca de impressoras de rede, cadastro manual de IP:porta, linha de testes.
- **Fila e cupons:** filtros **Pedidos e cupons / Em conferência / Tudo**, busca de pedido/cliente, paginação, ações de vínculo/registro/edição de cliente, **Cancelar teste (estornar estoque)** para admin 666, detalhes/checkout.
- **Armazenamento:** amostras de banco/fila, retenção de mensagens, salvar retenção.
- **Logs de impressão:** filtros/data/situação/tipo/pedido, gerar logs, baixar CSV/TXT/JSON, resumo, tabela detalhada, limpeza automática (retenção) e manual (todos/por idade).

## 3. Portal administrativo (`admin-primary`)

### 3.1 Páginas/rotas
| Rota | Descrição |
|---|---|
| `/login` | Login administrativo (mestre) |
| `/` | Dashboard administrativo/redireciona para `/painel-operacional/` |
| `/painel-operacional/` | Proxy autenticado para o painel operacional |
| `/dashboard-3?embed=1` | Dashboard administrativo embutido (canais) |
| `/admin-novo` | Dashboard administrativo novo |
| `/avancado` | Área técnica/funções avançadas |
| `/avancado/{module_key}` | Módulos avançados (clientes, atendimentos, números internos, grupos, ajuda, etc.) |
| `/admin/fontes-dados`, `/admin/apis` | Documentação de fontes de dados e APIs |
| `/atendimento`, `/gestao/...`, `/catalogo/...`, `/pdv`, `/bot/ensinamento...`, `/bot/analise-ollama`, `/configuracoes/marca` | Páginas/legados administrativos registrados no portal (frontends auxiliares; alguns herdados de fases anteriores) |

### 3.2 Menu lateral administrativo (dashboard)
- **Principal:** Início (QR Codes e status dos canais)
- **Operação:** Atendimentos ao vivo/ajuda/histórico; Precisam de ajuda; Histórico
- **Comercial:** Catálogo; Base de produtos; Estoque
- **Bot:** Aprendizado do bot; Operação do bot; Análise assistida
- **Administração:** Clientes; Equipe e acessos; Marca da loja
- **Técnico:** Área técnica

### 3.3 API administrativa principal
- `GET /health`, `GET /login`, `POST /login`, `POST /logout`
- `GET /api/cards`, `GET /api/message-counts`, `GET /health/advanced`, `GET /api/advanced/*`
- `POST /api/session/{session}/alias|test|{action}`, `GET /api/session/{session}/qr|profile-picture`
- `/painel-operacional/*` (proxy assinado)
- Rotas registradas por módulos `phase*`/`pair3`/`users_module` (equipe, PDV, pareamento, dashboard conversacional, aprendizado do bot).

## 4. Rotas do bot-api, WAHA e impressão

### 4.1 Bot-api (`bot-api:8000`)
- `GET /` — status/serviço
- `GET /health` — liveness (`{"status":"healthy"}`)
- `GET /readyz` — readiness (Postgres + Redis, sanitizado)
- `POST /atender` — atende mensagem internamente (`mensagem`, `chat_id`, `session`), usado em testes/console
- `POST /webhooks/waha` — webhook WAHA (sessões 1–3)
- `POST /internal/bot-console/preview` — preview do console do painel (protegido por token)
- `/api/notificacoes` (GET/PUT) — notificações
- `micro_auth` (`/health`, `/login`, `/session`, `/logout`) quando habilitado

### 4.2 WAHA/GOWS
- API padrão: `/api/sessions`, `/api/sessions/{name}`, `/api/sendText`, `/api/sendList`, `/api/sendImage`, `/api/{session}/chats/.../messages`, `/api/{session}/profile`, ações de sessão (start/logout), webhooks.
- Sessões: `atual` (WhatsApp 1), `atual-02` (WhatsApp 2), `atual-03` (WhatsApp 3), `atual-04` (Coletor/WhatsApp 4). Webhooks: atual/atual-02 → `atual-basic-api`; atual-03 → filtro linha 3; atual-04 sem webhook.

### 4.3 Coletor/impressão no painel (`/api/print-agent/*`)
- Configuração/coleta: `/settings`, `/collection-assistant` (GET/PUT), `/pair`, `/disconnect`, `/sync`
- Fila/WA4: `/wa4-review`, `/queue` (GET/POST), `/queue/{id}/register-text`, `/queue/{id}/training`, `/queue/{id}/cancel-admin-test`, `/orders`, `/queue/{id}/customers`, `/queue/{id}/customer`, `/queue/{id}/issue`, `/queue/{id}/printed`
- Impressoras/agente: `/printer/status`, `/printer/designate|reassign|claim|heartbeat|release`, `/printer/windows` (GET/PUT), `/printer/windows/scan-network`, `/printer/windows/test-print`, `/printer/windows/network-printers` (POST/DELETE), `/native/windows`, `/native/next`, `/native/result`, `/native/agent-installer`, `/queue-revision`
- Logs/armazenamento: `/print-logs` (JSON/CSV/TXT), `/print-logs/settings`, `/print-logs/clear`, `/storage`

## 5. Grupos de API do painel (303 rotas em 02/01/2027)

| Grupo/prefixo | Rotas | Exemplos de responsabilidade |
|---|---:|---|
| `print-agent` | 43 | fila WA4, agente nativo, impressoras, logs, armazenamento |
| `admin` | 42 | usuários/níveis, financeiro, estatísticas, backup comercial, armazenamento |
| `bot` | 38 | catálogo do painel para o bot, apelidos, categorias, visibilidade, regras, fallbacks, footer, console |
| `inventory` | 30 | sessões/contagens, itens, overrides, mínimo, WEFIX, configurações |
| `orders` | 15 | pedidos, numeração, voucher, checkout, dispatch, counter-sale, itens/status, garantias |
| `returns` | 13 | compras devolvíveis, processos, cupons de reembolso, configurações |
| `products` | 13 | busca, ficha, criação/edição, foto, associações, movimentos de estoque |
| `stock-replenishment` | 11 | documentos de compras/trocas, abatimentos, recebimento, ressarcimento de telas |
| `shopping-list` | 11 | lista de compras, configuração, itens manuais, contagem/atualização |
| `promotional-programs` | 9 | 5 programas, imagens, aplicar/parar, estatísticas/log |
| `customers` | 9 | CRUD, duplicidades, mesclagem/rollback, ciclo de vida, bot-atendimento |
| `catalog` | 6 | categorias, marcas, fabricantes, qualidades, modelos |
| `auth` | 6 | login/status/sessão/logout/CSRF |
| `whatsapp-canais` | 5 (+página) | métricas, fallbacks, ações de sessão, foto, página `/whatsapp-canais` |
| `atributos` | 5 | definições/valores de atributos |
| `warranties` / `warranty-claims` | 4 / 2 | garantias, solicitações ao fornecedor, eventos |
| `suppliers`, `supplier-exchange-queue`, `quality-suppliers` | 4 / 3 / 3 | fornecedores, fila de trocas, relação qualidade×fornecedor |
| `sync`, `settings`, `sales-staff`, `requirements`, `qualities`, `interactions`, `docs` | 2–3 cada | sincronização legada, atualização automática, vendedores, requisitos, qualidades, interações, docs |
| `sales-quotes`, `runtime`, `product-filter-options`, `product-relation-options`, `device-models`, `product-audit`, `dashboard`, `contacts`, `cases` | 1 cada | orçamentos, runtime, opções de filtro/relação, modelos, auditoria de produto, dashboard, contatos, casos |
| `/{path:path}` | 1 | catch-all SPA servindo `index.html` com `no-store` |

> Lista completa de método + caminho + handler: `reconstrucao/20270102/endpoints_painel.tsv`.

## 6. Permissões por área (resumo visual)

| Tela/área | Permissão necessária (ou admin) |
|---|---|
| Atendimento / Pedidos | `orders:view`; criação `orders:create`; entrega `orders:deliver`; alteração `orders:update`; configuração de reserva/catálogo `orders:settings.manage` |
| Devoluções/Trocas/Garantias | `returns:view`; registrar `returns:create`; atualizar `returns:update`; autorizar cupom/crédito `returns:refund:authorize` |
| Clientes | `customers:view/create/update` (ou permissões `orders:customers.*` para busca/cadastro no pedido) |
| Produtos/estoque | `inventory:products.view/manage`, `inventory:stock.manage`, `inventory:catalog.view/manage`, `inventory:shopping.view/manage`, `inventory:inventory.manage/review`, `inventory:suppliers.manage`, `inventory:bot.manage`, `inventory:sync.manage` |
| Colaboradores/Níveis | `collaborators:manage`, `settings:manage` (rotas `/api/admin/*` são admin-only) |
| Configurações gerais/backup | `settings:manage` (backup somente admin) |
| Financeiro | usuário listado em `panel_finance_users` ou mestre; senha do Financeiro; custos somente admin/delegado |
| Estatísticas | permissão administrativa + senha de estatísticas quando ativa |
| Canais WhatsApp | admin (tela e ações de sessão); Categorias atendidas também `inventory:catalog.manage` |
| Requisitos | admin-only |
| Impressão | leitura de fila `orders:view/create`/`settings:manage`; configuração `settings:manage`/admin; endpoints nativos por Bearer próprio |

## 7. Onde cada tela vive no código (referência rápida)

| Tela/recurso | Arquivo principal |
|---|---|
| Shell/login/permissões visuais | `static/index.html`, `static/auth.js`, `static/app.js` |
| Navegação/workflow/Mobile | `static/workflow-panels.js` |
| Gestão/Configurações/Financeiro/Estatísticas | `static/management-panel.js` |
| Venda rápida/balcão | `static/sales-workbench.js` (+ `sales-*.js/css`) |
| Pedidos/checkout/garantias | `static/orders-panel.js` (+ `orders-*.js/css`) |
| Devoluções/trocas/fornecedor | `static/returns-panel.js`, `static/supplier-screen-refunds.js` (+ `return-*.css`) |
| Produtos/catálogo/clientes/fornecedores | `static/app.js`, `static/store-panel.js`, `static/product-*.js` |
| Estoque/inventário | `static/inventory-panel.js`, `static/inventory-actions-move.js` |
| Lista de compras/reposição | `static/store-panel.js`, `static/replenishment-panel.js` |
| Bot/painel de respostas | `static/bot-panel.js`, `static/bot-console.js`, `static/bot-panel.css` |
| Atendimento Automático Fiori | `static/management-panel.js`, `static/fiori-launchpad-automatico.css` |
| Canais WhatsApp (iframe) | `whatsapp_canais_ui.py` + `static/management-panel.js` |
| Agente de impressão | `static/print-agent.js`, `static/print-agent-windows.ps1`, `print_agent.py` |
| Ajuda | `static/help-panel.js`, `static/help-manual-extension.js` |
| Backend | `main.py`, `panel_auth.py`, `print_agent.py`, `whatsapp_canais_ui.py`, `windows_collector.py`, `shopping_list.py`, `replenishment_*.py`, `supplier_screen_refund_*.py`, `customer_credits.py`, `panel_bot_catalog_api.py`, demais módulos |
| Portal admin/proxy | `admin` (`app.py`, `pair3.py`, `phase*`, `dashboard_*`) |
| Bot/WAHA | `bot-api` (`main.py`, `modules/*`, `core_bot/*`) |


---

<a id="portal-da-documentação-(readme)"></a>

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
