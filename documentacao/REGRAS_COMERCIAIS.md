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
