// Pedido: finalizar emite comprovante; o retorno com pagamento permite uma única ação de entrega.
views.orders = async () => renderOrders();
views.warranties = async () => renderWarranties();

const ORDER_LABELS = { rascunho: 'Rascunho', solicitado: 'Solicitado', confirmado: 'Confirmado', separando: 'Separando', pronto: 'Pronto', entregue: 'Entregue', cancelado: 'Cancelado' };
const ITEM_LABELS = { solicitado: 'Solicitado', reservado: 'Reservado', separando: 'Separando', pronto: 'Pronto', entregue: 'Entregue', indisponivel: 'Indisponível', cancelado: 'Cancelado' };
const WARRANTY_LABELS = { ativa: 'Ativa', acionada: 'Acionada', encerrada: 'Encerrada', expirada: 'Expirada', cancelada: 'Cancelada' };
const ORDER_NEXT = { rascunho: ['solicitado', 'cancelado'], solicitado: ['confirmado', 'cancelado'], confirmado: ['separando', 'cancelado'], separando: ['pronto', 'cancelado'], pronto: ['entregue', 'cancelado'] };
const ITEM_NEXT = { solicitado: ['separando', 'indisponivel', 'cancelado'], reservado: ['separando', 'pronto', 'indisponivel', 'cancelado'], separando: ['pronto', 'indisponivel', 'cancelado'], pronto: ['entregue', 'cancelado'] };
let orderFilterTimer;
let orderFilters = {};
let orderOffset = 0;
let warrantyFilters = {};
let warrantyOffset = 0;
let orderCustomerSelection = null;
let warrantyCustomerSelection = null;
let checkoutPreviewOrder = null;
const LIST_PAGE_SIZE = 50;

function money(value) { return value == null ? '—' : Number(value).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' }); }
function localDate(value) { return value ? new Date(value).toLocaleString('pt-BR') : '—'; }
function orderStatusOptions(statuses, selected) { return statuses.map(value => `<option value="${value}" ${value === selected ? 'selected' : ''}>${esc(ORDER_LABELS[value] || ITEM_LABELS[value] || value)}</option>`).join(''); }

function wa4Notice(order) {
  const meta = order.metadata || {};
  const wa4 = order.wa4_linked === true || meta.capture_channel === 'wa4' || Boolean(order.print_message_id);
  const paid = Boolean(order.checkout) || order.payment_confirmed === true;
  const applied = wa4 && (order.wa4_stock_applied === true || meta.paid_print_stock_applied === true);
  return {wa4, paid, applied, review: wa4 && (!paid || !applied)};
}

function isCounterSaleOrder(order) {
  return Boolean(order) && (order.source === 'balcao' || order.sale_origin === 'presencial');
}

function orderOriginLabel(order) {
  const capture = wa4Notice(order).wa4
    ? 'WhatsApp 4 · Agente de impressão'
    : ({painel:'Operador · Painel', balcao:'Operador · Painel', whatsapp:'WhatsApp', bot:'Bot', outro:'Operador · outra origem'}[order.source] || 'Origem de captura não informada');
  const saleOrigin = order.print_message_sale_origin || order.sale_origin || (wa4Notice(order).wa4 ? null : ['whatsapp', 'bot'].includes(order.source) ? 'whatsapp' : order.source === 'balcao' ? 'presencial' : null);
  return `${capture} · ${saleOrigin ? `Venda ${saleOrigin === 'presencial' ? 'de balcão' : 'pelo WhatsApp'}` : 'tipo de venda não informado'}`;
}

// Training entries are reviews in the WA4 inbox, never commercial orders.
const wa4TrainingPath = '/api/print-agent/queue';
function wa4TestState(row) {
  const history = row.history || [];
  const changes = history.filter(e => e.action === 'alterar');
  const last = history.filter(e => e.action && e.action !== 'reimprimir').at(-1);
  const status = ({cancelar:'Cancelado', trocar:'Troca registrada', devolver:'Devolução registrada', alterar:'Alterado'})[last?.action] || 'Recebido';
  return {text:changes.at(-1)?.text || row.message_text, status, version:history.at(-1)?.id, cancelled:last?.action === 'cancelar'};
}
// A linha de teste abre somente o histórico de simulação. Nunca recebe um ID de venda.
let wa4Before = '';
async function wa4TestRows(filters, before) {
  if (filters.customer_id || filters.product_id || filters.status ||
      (filters.lifecycle && filters.lifecycle !== 'testes')) return {html:'', count:0, controls:''};
  const rows = await api(wa4TrainingPath + '?training=true' + (before ? '&before='+encodeURIComponent(before) : ''));
  const day = new Intl.DateTimeFormat('sv-SE', {timeZone:'America/Sao_Paulo'});
  const term = (filters.search || '').trim().toLocaleLowerCase('pt-BR');
  const visible = rows.filter(row => {
    const date = day.format(new Date(row.message_occurred_at));
    if (filters.from_date && date < filters.from_date || filters.to_date && date > filters.to_date) return false;
    return ('teste ' + wa4TestState(row).text).toLocaleLowerCase('pt-BR').includes(term);
  });
  const html = visible.map(row => {
    const state = wa4TestState(row);
    const printStatus = ({queued:'Na fila térmica',claimed:'Em processamento',spooled:'Aceito pelo Windows',
      needs_review:'Conferir impressão',cancelled:'Impressão cancelada'})[row.training_state] || 'Sem emissão automática';
    const summary = row.units ? esc(row.units)+' un. · '+money(row.amount) : 'Conferir formato';
    return `<tr class="wa4-simulation">
      <td><strong>TESTE</strong></td><td>${esc(localDate(row.message_occurred_at))}</td>
      <td>${esc(state.text.split('\n')[0])}<br><small>WhatsApp 4 · ${summary}</small></td>
      <td>—</td><td>${summary}</td>
      <td>${esc(state.status)}<br><small>Sem efeito comercial · ${printStatus}</small></td>
      <td><button type="button" class="secondary small-button" onclick="wa4TestOpen(this)"
        data-entry="${esc(JSON.stringify(row))}">Detalhes</button></td></tr>`;
  }).join('');
  const back = before ? '<button type="button" onclick="wa4TestRefresh()">Mais recentes</button>' : '';
  const older = rows.length === 20 ? `<button type="button" onclick="wa4TestRefresh(${Number(rows.at(-1).id)})">Testes anteriores</button>` : '';
  return {html, count:visible.length, controls:back+older};
}
function wa4TestRefresh(before = '') {
  wa4Before = before;
  renderOrdersContent(orderFilters, orderOffset);
}
function wa4TestOpen(button) {
  const row = JSON.parse(button.dataset.entry);
  const state = wa4TestState(row);
  const history = (row.history || []).map(e => `<li>${esc(localDate(e.at))} · ${esc(e.actor)} · ${esc(e.action || 'recebido')} <span style="white-space:pre-wrap">${esc(e.text)}</span></li>`).join('');
  const can = permission => window.panelAuth?.can?.(permission);
  const actions = state.cancelled ? [] : [['alterar','Alterar'],['cancelar','Cancelar teste']];
  if (!state.cancelled && can('returns:create')) actions.push(['trocar','Troca'],['devolver','Devolução']);
  actions.push(['reimprimir','Reimprimir teste']);
  const enabled = can('orders:create') || can('settings:manage');
  modal('Pedido de teste · WhatsApp 4', `<p><b>${esc(state.status)}</b> · Sem valor comercial ou fiscal</p>
    <pre style="white-space:pre-wrap">${esc(state.text)}</pre>
    <details><summary>Original e histórico</summary><pre style="white-space:pre-wrap">${esc(row.message_text)}</pre><ol>${history}</ol></details>
    ${enabled && !state.cancelled ? '<label>Texto atualizado para alterar ou motivo e itens da operação<textarea rows="5" style="width:100%" maxlength="2000"></textarea></label>':''}
    <div role="alert"></div><div style="display:flex;flex-wrap:wrap;gap:6px">${enabled ? actions.map(([k,v])=>`<button class="secondary" type="button" data-action="${k}">${v}</button>`).join(''):''}</div>`);
  const box = document.querySelector('.modal-back:last-child');
  const input = box.querySelector('textarea');
  if (input) input.value = state.text;
  const buttons = box.querySelectorAll('[data-action]');
  buttons.forEach(el => el.onclick = async () => {
    const action = el.dataset.action;
    const text = action==='reimprimir' ? '' : input.value.trim();
    const error = box.querySelector('[role=alert]');
    if (action!=='reimprimir' && (!text || text===state.text)) {
      error.textContent = 'Edite o texto ou substitua pelo motivo e itens da operação.'; return;
    }
    const printTab = action==='reimprimir' ? window.open('', '_blank') : null;
    if (action==='reimprimir' && !printTab) {error.textContent='Permita a janela de impressão.';return;}
    buttons.forEach(b => b.disabled=true);
    try {
      await api(wa4TrainingPath+'/'+row.id+'/training',{method:'POST',body:JSON.stringify({version:state.version,action,text})});
    } catch (err) {
      printTab?.close(); error.textContent=err.message+' Feche e atualize antes de repetir.';return;
    }
    if (printTab) {
      printTab.document.title='TESTE WA4';
      const pre=printTab.document.createElement('pre');
      pre.style.whiteSpace='pre-wrap';
      pre.textContent='TESTE · SEM VALOR COMERCIAL\n'+localDate(row.message_occurred_at)+' · '+state.status+'\n'+state.text+'\nTESTE · SEM VALOR COMERCIAL';
      printTab.document.body.append(pre); printTab.print();
    }
    box.remove();
    wa4TestRefresh(wa4Before);
  });
}

async function renderOrders(filters = orderFilters, offset = orderOffset) {
  orderFilters = { ...filters }; orderOffset = offset;
  customerAutocompleteRegister('order-list-customer-search', {
    onSelect: customer => { orderCustomerSelection = customer; },
    onClear: () => { orderCustomerSelection = null; }
  });
  const params = new URLSearchParams({ ...Object.fromEntries(Object.entries(filters).filter(([, value]) => value)), limit: String(LIST_PAGE_SIZE), offset: String(offset), summary: 'true' });
  const [result, training] = await Promise.all([
    filters.lifecycle === 'testes' ? {total:0, items:[]} : api(`/api/orders?${params}`),
    offset ? {html:'',count:0,controls:''} : wa4TestRows(filters, wa4Before).catch(() => ({
      html:'', count:0, controls:'<span role="alert">Testes indisponíveis</span>'
    }))
  ]);
  const rows = training.html + result.items.map(order => {
    const names = (order.items || []).map(item => `${item.quantity} × ${item.name}`).join(' · ');
    const notice = wa4Notice(order);
    const reservation = notice.wa4 ? (notice.applied ? 'Baixa registrada na recepção WA4' : 'Conferir baixa na ficha')
      : order.reservation_status === 'active' || order.reservation_status === 'partial'
      ? ` · reservado até ${localDate(order.reservation_expires_at)}`
      : order.reservation_status === 'expired' ? ' · reserva expirada'
      : order.reservation_status === 'released' ? ' · reserva liberada'
      : '';
    const stage = notice.wa4 && ['cancelado','entregue'].includes(order.status) ? ORDER_LABELS[order.status]
      : notice.review ? 'WA4 em conferência' : notice.paid
      ? (order.status === 'entregue' ? 'Entregue' : 'Pago · aguardando entrega')
      : order.payment_voucher_issued ? 'Aguardando pagamento no caixa'
      : ORDER_LABELS[order.status] || order.status;
    return `<tr><td><button class="text-button" onclick="openOrder('${order.id}')">${esc(order.order_number)}</button></td><td>${localDate(order.requested_at)}</td><td>${esc(order.customer_name_snapshot)}<br><small>${esc(orderOriginLabel(order))}</small></td><td>${esc(order.customer_phone_snapshot)}</td><td>${esc(names || '—')}</td><td>${esc(stage)}<br><small class="sub">${esc(reservation.trim().replace(/^· /, ''))}</small></td><td><button class="secondary small-button" onclick="openOrder('${order.id}')">Detalhes</button></td></tr>`;
  }).join('');
  const count = [result.total ? result.total.toLocaleString('pt-BR') + (result.total === 1 ? ' comercial' : ' comerciais') : '',
    training.count ? training.count + (training.count === 1 ? ' teste' : ' testes') + (training.controls ? ' nesta página' : '') : ''].filter(Boolean).join(' · ')
    || (training.controls ? 'Nenhum pedido comercial' : 'Nenhum pedido encontrado');
  const pageControls = pageSelect(result.total, LIST_PAGE_SIZE, offset, 'changeOrderPage(this.selectedIndex - Number(this.dataset.page))');
  const canOpenWhatsAppQueue = window.panelAuth?.can?.('settings:manage') === true || window.panelAuth?.can?.('orders:view') === true || window.panelAuth?.can?.('orders:create') === true;
  const queueAction = canOpenWhatsAppQueue ? '<button class="secondary" type="button" onclick="openIncomingOrderQueue()">Fila WhatsApp 4</button>' : '';
  return `<div class="shell"><section class="card orders-list-card"><div class="orders-list-heading"><h2 class="orders-card-title">Lista de pedidos</h2><button type="button" class="secondary" onclick="wa4TestRefresh()">Atualizar</button>${queueAction}</div><form class="orders-search-toolbar" onsubmit="applyOrderFilters(event)"><label class="field-label">Busca rápida<input class="input" type="search" name="search" aria-label="Buscar pedido" placeholder="Número, cliente, WhatsApp, produto ou SKU" value="${esc(filters.search || '')}"></label><label class="field-label">Cliente${customerAutocompleteMarkup({ inputId: 'order-list-customer-search', hiddenId: 'order-list-customer-id', hiddenName: 'customer_id', hiddenValue: filters.customer_id || '', value: orderCustomerSelection ? customerAutocompleteLabel(orderCustomerSelection) : '', placeholder: 'Nome ou WhatsApp' })}</label><label class="field-label">De<input class="input" name="from_date" type="date" aria-label="Data inicial" value="${esc(filters.from_date || '')}"></label><label class="field-label">Até<input class="input" name="to_date" type="date" aria-label="Data final" value="${esc(filters.to_date || '')}"></label><label class="field-label">Situação<select class="input" name="status"><option value="">Todas</option>${Object.entries(ORDER_LABELS).map(([key, label]) => `<option value="${key}" ${filters.status === key ? 'selected' : ''}>${label}</option>`).join('')}</select></label><div class="order-filter-actions"><button class="primary" type="submit">Buscar</button><button class="secondary" type="button" onclick="clearOrderFilters()">Limpar</button></div></form><div class="orders-list-navigation"><p class="sub product-count">${count}</p>${training.controls}${pageControls}</div>${table(['Pedido','Data/hora','Cliente','Telefone','Itens','Situação','Ação'], rows)}</section></div>`;
}

let orderContentSequence = 0;
function renderOrdersContent(filters = orderFilters, offset = 0) {
  const sequence = ++orderContentSequence;
  const view = state.view;
  const host = document.querySelector('.workflow-content') || $('#app');
  renderOrders(filters, offset).then(html => {
    if (sequence !== orderContentSequence || state.view !== view || !host?.isConnected) return;
    host.innerHTML = html;
  }).catch(error => {
    if (sequence === orderContentSequence && state.view === view && host?.isConnected) showToast(error.message);
  });
}

function applyOrderFilters(event) {
  wa4Before = '';
  event.preventDefault();
  const filters = Object.fromEntries(new FormData(event.target));
  for (const key of Object.keys(filters)) if (!filters[key]) delete filters[key];
  renderOrdersContent(filters, 0);
}
function clearOrderFilters() { wa4Before = ''; orderCustomerSelection = null; orderFilters = {}; renderOrdersContent({}, 0); }
function changeOrderPage(delta) { renderOrdersContent(orderFilters, Math.max(0, orderOffset + delta * LIST_PAGE_SIZE)); }

async function orderForm(customer = null, printMessage = null) {
  let reservationSettings;
  try { reservationSettings = await api('/api/orders/settings'); }
  catch (error) { showToast(`Não foi possível carregar as configurações do pedido: ${error.message}`); return; }
  const reserve = Boolean(reservationSettings.enabled && reservationSettings.reservation_backend_available);
  const reservationNote = printMessage
    ? 'WhatsApp 4 em conferência. Confira o vínculo e a baixa na ficha antes de prosseguir.'
    : reserve
    ? `Itens do catálogo com estoque contado ficam reservados por ${reservationSettings.expiration_days} dia(s). Cancelar ou expirar libera a reserva; a baixa física ocorre na entrega.`
    : 'Este pedido será salvo sem reserva temporária; o estoque será validado ao confirmar a entrega.';
  customerAutocompleteRegister('order-customer-search');
  modal(printMessage ? 'Registrar pedido · WhatsApp 4' : 'Novo pedido', `<p class="sub">${esc(reservationSettings.block_reason || reservationNote)}</p><form onsubmit="saveOrder(event)"><input type="hidden" name="request_idempotency_key" value="${newSalesRequestKey()}"><input type="hidden" name="reserve_stock" value="${reserve}"><label class="field-label">Cliente${customerAutocompleteMarkup({ inputId: 'order-customer-search', hiddenId: 'order-customer-id', hiddenName: 'customer_id', placeholder: 'Digite nome, WhatsApp ou loja' })}</label><div class="form-grid"><select class="input" name="source"><option value="painel">Origem: painel</option><option value="whatsapp">WhatsApp</option><option value="bot">Chatbot</option><option value="balcao">Balcão</option><option value="outro">Outra</option></select><label class="field-label">Prazo desejado<input class="input" name="needed_by" type="datetime-local"></label><input class="input" name="notes" maxlength="4000" placeholder="Observação do pedido (opcional)"></div><h3>Itens solicitados</h3><div id="order-item-rows"></div><button type="button" class="secondary" onclick="addOrderItemRow()">＋ Adicionar item</button><p><button class="primary" type="submit">Salvar pedido</button></p></form>`);
  if (printMessage) {
    const form = document.querySelector('.modal-back:last-child form');
    form.insertAdjacentHTML('afterbegin', `<input type="hidden" name="print_message_id" value="${esc(printMessage.id)}"><details><summary>Mensagem do WhatsApp 4</summary><p>${esc(printMessage.text)}</p></details>`);
    form.elements.source.value = 'whatsapp';
    form.elements.source.disabled = true;
    form.dataset.fromPrintAgent = 'true';
  }
  if (customer) customerAutocompleteSet('order-customer-search', customer);
  addOrderItemRow();
}

function addOrderItemRow() {
  const host = $('#order-item-rows');
  if (!host) return;
  const row = document.createElement('div');
  row.className = 'order-item-row';
  row.innerHTML = `<div class="order-item-top"><input class="input order-product-search" name="product_name" placeholder="Buscar produto ou descrever item" autocomplete="off" oninput="searchOrderProducts(this)" required><select class="input order-product-matches" aria-label="Resultados do catálogo" onchange="chooseOrderProduct(this)"><option value="">Produto do catálogo (opcional)</option></select><button type="button" class="secondary small-button" onclick="this.closest('.order-item-row').remove()">Remover</button></div><div class="order-item-bottom"><label>Quantidade<input class="input" name="quantity" type="number" min="0.001" step="0.001" value="1" required></label><label>Unidade<input class="input" name="unit" maxlength="40" value="unidade"></label><label>Valor Venda informado (opcional)<input class="input" name="unit_price" type="number" min="0" step="0.01" placeholder="R$"></label><label>Fornecedor da compra<select class="input" name="supplier_id" disabled><option value="">Selecione o produto primeiro</option></select></label><input name="product_id" type="hidden"><input name="sku" type="hidden"></div>`;
  host.append(row);
}

async function searchOrderProducts(input) {
  const sequence = String((Number(input.dataset.orderSearchSequence) || 0) + 1);
  input.dataset.orderSearchSequence = sequence;
  const row = input.closest('.order-item-row');
  row.querySelector('[name="product_id"]').value = '';
  row.querySelector('[name="sku"]').value = '';
  const supplierSelect = row.querySelector('[name="supplier_id"]');
  supplierSelect.disabled = true;
  supplierSelect.innerHTML = '<option value="">Selecione o produto primeiro</option>';
  const select = row.querySelector('.order-product-matches');
  const search = input.value.trim();
  if (search.length < 2) { select.innerHTML = '<option value="">Produto do catálogo (opcional)</option>'; return; }
  try {
    const result = await api(`/api/products?${new URLSearchParams({ search, active: 'true', limit: '12' })}`);
    if (!input.isConnected || input.dataset.orderSearchSequence !== sequence || input.value.trim() !== search) return;
    select.innerHTML = '<option value="">Não selecionar do catálogo</option>' + result.items.map(product => `<option value="${product.id}" data-name="${esc(product.name)}" data-sku="${esc(product.sku || '')}" data-unit="${esc(product.unit || 'unidade')}" data-price="${product.price ?? ''}" data-suppliers="${esc(JSON.stringify(product.suppliers || []))}">${esc(product.name)}${product.sku ? ` · ${esc(product.sku)}` : ''}${product.price == null ? '' : ` · ${money(product.price)}`}</option>`).join('');
  } catch (error) {
    if (input.isConnected && input.dataset.orderSearchSequence === sequence && input.value.trim() === search) showToast(error.message);
  }
}

function chooseOrderProduct(select) {
  const row = select.closest('.order-item-row');
  const option = select.selectedOptions[0];
  row.querySelector('[name="product_id"]').value = select.value;
  const supplierSelect = row.querySelector('[name="supplier_id"]');
  supplierSelect.disabled = true;
  supplierSelect.innerHTML = '<option value="">Selecione o produto primeiro</option>';
  if (!select.value) return;
  row.querySelector('[name="product_name"]').value = option.dataset.name || '';
  row.querySelector('[name="sku"]').value = option.dataset.sku || '';
  row.querySelector('[name="unit"]').value = option.dataset.unit || 'unidade';
  row.querySelector('[name="unit_price"]').value = option.dataset.price || '';
  let suppliers = [];
  try { suppliers = JSON.parse(option.dataset.suppliers || '[]'); } catch { suppliers = []; }
  supplierSelect.disabled = false;
  supplierSelect.innerHTML = `<option value="">Fornecedor não informado</option>${suppliers.map(supplier => `<option value="${esc(supplier.id)}" ${supplier.is_primary ? 'selected' : ''}>${esc(supplier.name)}${supplier.is_primary ? ' · principal' : ''}</option>`).join('')}`;
}

async function saveOrder(event) {
  event.preventDefault();
  const form = event.target;
  const data = Object.fromEntries(new FormData(form));
  if (!data.customer_id) return showToast('Escolha um cliente cadastrado na lista de sugestões antes de salvar.');
  data.reserve_stock = data.reserve_stock === 'true';
  if (form.dataset.fromPrintAgent) data.source = 'whatsapp';
  const submitButton = form.querySelector('button[type="submit"]');
  if (submitButton) submitButton.disabled = true;
  data.needed_by = data.needed_by ? new Date(data.needed_by).toISOString() : null;
  data.items = [...form.querySelectorAll('.order-item-row')].map(row => {
    const productId = row.querySelector('[name="product_id"]').value || null;
    return {
      product_id: productId,
      supplier_id: row.querySelector('[name="supplier_id"]').value || null,
      product_name: row.querySelector('[name="product_name"]').value.trim(),
      sku: row.querySelector('[name="sku"]').value || null,
      quantity: Number(row.querySelector('[name="quantity"]').value),
      unit: row.querySelector('[name="unit"]').value || 'unidade',
      unit_price: row.querySelector('[name="unit_price"]').value === '' ? null : Number(row.querySelector('[name="unit_price"]').value)
    };
  });
  try {
    const order = await api('/api/orders', { method: 'POST', body: JSON.stringify(data) });
    form.closest('.modal-back')?.remove();
    showToast(wa4Notice(order).wa4 || form.dataset.fromPrintAgent
      ? 'Pedido registrado. Confira pagamento e estoque na ficha WA4.'
      : order.reservation_status === 'active'
      ? `Pedido ${order.order_number} registrado; reserva até ${localDate(order.reservation_expires_at)}`
      : `Pedido ${order.order_number} registrado sem reserva temporária`);
    if (form.dataset.fromPrintAgent) return;
    state.view = 'orders';
    render();
  } catch (error) { showToast(error.message); if (submitButton) submitButton.disabled = false; }
}

function latestOrderPaymentVoucher(order) {
  const event = (order.events || []).find(item => item.event_type === 'comprovante_pagamento_emitido');
  if (!event) return null;
  let metadata = event.metadata || {};
  if (typeof metadata === 'string') { try { metadata = JSON.parse(metadata); } catch { metadata = {}; } }
  return { event, metadata };
}

function activeOrderItems(order) {
  return (order.items || []).filter(item => !['entregue', 'cancelado', 'indisponivel'].includes(item.status));
}

function orderStageLabel(order, voucher = latestOrderPaymentVoucher(order)) {
  if (order.status === 'cancelado') return 'Cancelado';
  if (order.status === 'entregue') return 'Entregue';
  if (wa4Notice(order).review) return 'WA4 em conferência';
  if (wa4Notice(order).paid) return 'Pago · aguardando entrega';
  if (voucher) return 'Aguardando pagamento no caixa';
  return ORDER_LABELS[order.status] || order.status;
}

function paymentVoucherMarkup(order, metadata) {
  const byId = new Map((order.items || []).map(item => [String(item.id), item]));
  const items = (metadata.items || []).map(line => {
    const source = byId.get(String(line.item_id));
    return source ? { ...source, quantity: line.quantity, unit_price_snapshot: line.unit_price } : null;
  }).filter(Boolean);
  const creditNotice = order.source === 'whatsapp'
    ? 'Em pedidos entregues por motoboy, se uma troca ou devolução aprovada resultar em reembolso em espécie, você pode optar por crédito.'
    : '';
  return salesReceiptMarkup({ ...order, items, checkout: null, seller_name:metadata.seller_name,
    notes: [order.notes,creditNotice].filter(Boolean).join(' '), receipt_action:'Comprovante para pagamento' });
}

function showPaymentVoucher(order, metadata) {
  if (wa4Notice(order).wa4 || wa4Notice(order).paid) return showToast('Confira o pedido na ficha. Não solicite novo pagamento.');
  modal(`Comprovante para pagamento · Pedido ${esc(order.order_number)}`, `
    <section class="payment-voucher-notice">
      <b>Confira os itens e o total. Clique em Imprimir para emitir as duas vias.</b>
      <span>Guarde a via da loja. Entregue a outra ao cliente e peça que ele retorne do caixa com o comprovante carimbado.</span>
      <span>Pagamento pendente · estoque ainda não baixado · ${metadata.reservation_expires_at ? 'reserva válida até ' + esc(localDate(metadata.reservation_expires_at)) : 'sem reserva física'}.</span>
    </section>
    <div class="order-voucher-preview"><iframe id="order-checkout-receipt" title="Prévia do comprovante para pagamento"></iframe></div>
    <div class="order-checkout-actions"><button class="primary" type="button" disabled>Imprimir</button></div>`);
  const frame = document.getElementById('order-checkout-receipt');
  const button = frame.closest('.modal').querySelector('.order-checkout-actions button');
  frame.onload = () => {
    button.disabled = frame.contentDocument.querySelectorAll('[data-coupon-copy]').length !== 2;
  };
  button.onclick = printOrderCheckoutPreview;
  frame.srcdoc = paymentVoucherMarkup(order, metadata);
}

function salesStaffPickerContext(form) {
  try { return JSON.parse(form?.dataset?.voucherContext || '{}'); } catch (_) { return {}; }
}

async function showSalesStaffPicker(mode, orderId = '', selectedId = '', context = {}) {
  try {
    const people = await api('/api/sales-staff');
    const options = people.map(person => `<option value="${esc(person.id)}" ${String(person.id)===String(selectedId)?'selected':''}>${esc(person.display_name)} · ${person.collaborator_id ? 'Colaborador' : 'Cadastro rápido'}</option>`).join('');
    document.querySelector('.modal-back')?.remove();
    modal('Selecionar vendedor', `<form class="toolbar" data-voucher-context="${esc(JSON.stringify(context))}" onsubmit="submitSalesStaffPicker(event,'${esc(mode)}','${esc(orderId)}')"><select class="input" name="seller_id" aria-label="Vendedor" required><option value="">Escolha o vendedor</option>${options}</select><button class="secondary" type="button" onclick="showQuickSalesStaffForm('${esc(mode)}','${esc(orderId)}',this)">＋</button><button class="primary" type="submit">Continuar</button></form>`);
  } catch(error) { showToast(context.justSaved ? `Pedido #${context.orderNumber} salvo. N\u00e3o foi poss\u00edvel selecionar vendedor; consulte o pedido em Pedidos.` : error.message); }
}

function submitSalesStaffPicker(event,mode,orderId) {
  event.preventDefault();
  const select=event.currentTarget.elements.seller_id;
  const sellerId=select.value;
  if (!sellerId) return showToast('Selecione o vendedor.');
  const sellerName=select.selectedOptions[0].textContent.replace(/ · (Colaborador|Cadastro rápido)$/,'');
  document.querySelector('.modal-back')?.remove();
  if (mode==='voucher') return issueOrderPaymentVoucher(orderId,sellerId,salesStaffPickerContext(event.currentTarget));
  if (mode==='quote') return printSalesDraft(sellerId,sellerName);
}

function showQuickSalesStaffForm(mode,orderId,button) {
  const context = salesStaffPickerContext(button?.form);
  document.querySelector('.modal-back')?.remove();
  modal('Novo vendedor', `<form data-voucher-context="${esc(JSON.stringify(context))}" onsubmit="createQuickSalesStaff(event,'${esc(mode)}','${esc(orderId)}')"><label class="field-label">Nome<input class="input" name="display_name" minlength="2" maxlength="160" required></label><p class="sub">Este cadastro identifica o vendedor e não cria acesso ao sistema.</p><div class="toolbar"><button class="primary" type="submit">Cadastrar</button><button class="secondary" type="button" onclick="showSalesStaffPicker('${esc(mode)}','${esc(orderId)}','',salesStaffPickerContext(this.form))">Voltar</button></div></form>`);
}

async function createQuickSalesStaff(event,mode,orderId) {
  event.preventDefault();
  const form = event.currentTarget;
  const context = salesStaffPickerContext(form);
  try {
    const person=await api('/api/sales-staff',{method:'POST',body:JSON.stringify({display_name:form.elements.display_name.value})});
    showToast('Vendedor cadastrado.'); await showSalesStaffPicker(mode,orderId,person.id,context);
  } catch(error) { showToast(error.message); }
}

async function issueOrderPaymentVoucher(orderId, sellerId = '', context = {}) {
  let voucherSaved = false;
  try {
    const order = await api(`/api/orders/${encodeURIComponent(orderId)}`);
    if (wa4Notice(order).wa4 || wa4Notice(order).paid) return showToast('Confira o pedido na ficha. Não solicite novo pagamento.');
    const active = activeOrderItems(order);
    if (!active.length && context.justSaved) return showToast(`Pedido #${context.orderNumber} salvo, mas n\u00e3o h\u00e1 itens dispon\u00edveis para gerar comprovante.`);
    if (!active.length) return showToast('O pedido não tem itens disponíveis para gerar comprovante.');
    if (!sellerId) return showSalesStaffPicker('voucher',orderId,order.metadata?.seller_id || '',context);
    const items = active.map(item => ({ item_id: item.id, unit_price: Number(item.unit_price_snapshot) }));
    const result = await api(`/api/orders/${encodeURIComponent(orderId)}/payment-voucher`, { method: 'POST', body: JSON.stringify({ items, seller_id:sellerId }) });
    voucherSaved = true;
    const updated = await api(`/api/orders/${encodeURIComponent(orderId)}`);
    const voucher = latestOrderPaymentVoucher(updated);
    if (!voucher) throw new Error('O comprovante foi salvo, mas não apareceu no histórico do pedido.');
    checkoutPreviewOrder = updated;
    document.querySelector('.modal-back')?.remove();
    showPaymentVoucher(updated, voucher.metadata);
    showToast(`Pedido ${result.order_number} aguardando pagamento no caixa; nenhuma baixa de estoque foi feita.`);
  } catch (error) { showToast(voucherSaved ? 'Comprovante salvo. N\u00e3o foi poss\u00edvel atualizar a visualiza\u00e7\u00e3o; consulte o pedido em Pedidos.' : context.justSaved ? `Pedido #${context.orderNumber} salvo. N\u00e3o foi poss\u00edvel abrir o comprovante; consulte o pedido em Pedidos.` : error.message); }
}

async function openOrder(orderId) {
  try {
    const order = await api(`/api/orders/${orderId}`);
    const voucher = latestOrderPaymentVoucher(order);
    const activeItems = activeOrderItems(order);
    const {paid, review, applied, wa4} = wa4Notice(order);
    const itemRows = order.items.map(item => {
      const options = paid || review ? [] : (ITEM_NEXT[item.status] || []).filter(value => !['entregue', 'pronto'].includes(value));
      const controls = item.status === 'entregue'
        ? `<button class="secondary small-button" onclick="warrantyForm('${order.id}','${item.id}')">Emitir garantia</button>`
        : options.length ? `<select class="input small-select" onchange="setOrderItemStatus('${order.id}','${item.id}',this.value,this)"><option value="">${esc(ITEM_LABELS[item.status] || item.status)}</option>${options.map(value => `<option value="${value}">${esc(ITEM_LABELS[value])}</option>`).join('')}</select>` : esc(ITEM_LABELS[item.status] || item.status);
      const paidText = item.unit_price_paid_snapshot == null ? paid ? 'Valor individual não informado' : review ? 'Em conferência' : (voucher ? 'No comprovante' : 'A confirmar no caixa') : `${money(item.unit_price_paid_snapshot)} pago`;
      return `<tr><td>${item.product_id ? `<button class="text-button product-name-link" type="button" onclick="openProductFicha('${esc(item.product_id)}')">${esc(item.product_name_snapshot)}</button>` : esc(item.product_name_snapshot)}</td><td>${esc(item.sku_snapshot || '—')}</td><td>${esc(item.quantity)} ${esc(item.unit_snapshot)}</td><td>${money(item.unit_price_snapshot)}<br><small class="sub">${paidText}</small></td><td>${controls}</td></tr>`;
    }).join('');
    const eventRows = order.events.map(item => `<li><b>${localDate(item.created_at)}</b> · ${esc(item.event_type)}${item.old_status ? ` · ${esc(ORDER_LABELS[item.old_status] || item.old_status)} → ${esc(ORDER_LABELS[item.new_status] || item.new_status)}` : ''}${item.description ? ` · ${esc(item.description)}` : ''}</li>`).join('');
    const next = (ORDER_NEXT[order.status] || []).filter(value => !['entregue', 'pronto', 'cancelado'].includes(value));
    const transitionForm = '';
    const warrantyCards = order.items.flatMap(item => (item.warranties || []).map(warranty => `<li>Garantia #${warranty.warranty_number} · ${esc(WARRANTY_LABELS[warranty.status] || warranty.status)} · até ${localDate(warranty.expires_at)}</li>`)).join('');
    const reservationText = applied ? 'Baixa registrada na recepção WA4'
      : wa4 ? 'Baixa em conferência'
      : paid && order.status !== 'entregue' ? 'Reserva mantida até a saída física'
      : order.reservation_status === 'active' || order.reservation_status === 'partial' ? `Reservado até ${localDate(order.reservation_expires_at)}`
      : order.reservation_status === 'expired' ? 'Reserva expirada; estoque liberado'
      : order.reservation_status === 'released' ? 'Reserva liberada'
      : order.reservation_status === 'consumed' ? 'Reserva convertida em saída de estoque'
      : 'Sem reserva temporária';
    const canIssueVoucher = !review && !paid && !['entregue', 'cancelado'].includes(order.status) && activeItems.length > 0;
    const canFinalize = canIssueVoucher && window.panelAuth?.can?.('orders:create');
    const canDeliver = window.panelAuth?.can?.('orders:deliver');
    const issueAction = canFinalize ? `<button class="${voucher ? 'secondary' : 'primary'}" type="button" onclick="issueOrderPaymentVoucher('${order.id}')">${voucher ? '2ª via do cupom' : 'Finalizar pedido'}</button>` : '';
    const paymentAction = !paid && voucher && canDeliver && canIssueVoucher ? counterDeliveryForm(order, voucher) : '';
    const dispatchAction = (!wa4 || applied) && paid && order.status === 'pronto' && canDeliver ? `<button class="primary" type="button" onclick="confirmOrderDispatch('${order.id}')">Entregar pedido</button>` : '';
    const cancelAction = !review && !paid && !['entregue', 'cancelado'].includes(order.status) ? `<button class="secondary" type="button" onclick="openCancelOrder('${order.id}',${Number(order.order_number)})">Cancelar pedido</button>` : '';
    const paymentInfo = order.checkout ? `<section class="payment-confirmed-summary"><b>Pagamento conferido:</b> ${esc(({pix:'Pix',dinheiro:'Dinheiro',credito:'Crédito',nao_informado:'Pago · meio não informado'})[order.checkout.payment_method] || order.checkout.payment_method)} · ${money(order.checkout.total_paid)}${order.checkout.cash_change == null ? '' : ` · troco ${money(order.checkout.cash_change)}`}<br><b>Recebedor informado:</b> ${esc(order.checkout.recipient_name)} · <b>Retirada:</b> ${esc(order.checkout.pickup_method)}<br><small>${['entregue','cancelado'].includes(order.status) ? '' : applied ? 'Entrega pendente. Estoque já baixado.' : wa4 ? 'Verifique a baixa antes da entrega.' : 'Entrega pendente. A baixa ocorre ao clicar em Entregar pedido.'}</small></section>` : '';
    const stage = orderStageLabel(order, voucher);
    const customerLink = order.customer_id
      ? `<button class="text-button" type="button" title="Abrir ficha do cliente e editar cadastro" onclick="openCustomerOperations('${esc(order.customer_id)}')">${esc(order.customer_name_snapshot)}</button> <button class="secondary small-button" type="button" title="Abrir ficha do cliente e editar cadastro" onclick="openCustomerOperations('${esc(order.customer_id)}')">Ficha do cliente</button>`
      : esc(order.customer_name_snapshot);
    const body = `<div class="order-summary"><p><b>Cliente:</b> ${customerLink}${order.customer_commercial_name_snapshot ? ` · ${esc(order.customer_commercial_name_snapshot)}` : ''}${Number(order.credit_balance)>0?` <button type="button" class="credit-positive" aria-label="Banco de Créditos do cliente" onclick="openFinanceCredits('${esc(order.customer_id)}')">$</button>`:''} · ${esc(order.customer_phone_snapshot)}</p><p><b>Solicitado:</b> ${localDate(order.requested_at)} · <b>Entregue:</b> ${localDate(order.delivered_at)} · <b>Origem:</b> ${esc(orderOriginLabel(order))}</p><p><b>Prazo:</b> ${localDate(order.needed_by)} · <b>Etapa:</b> ${esc(stage)} · <b>Estoque:</b> ${esc(reservationText)}</p>${order.notes ? `<p><b>Observação:</b> ${esc(order.notes)}</p>` : ''}${paymentInfo}</div><h3>Itens</h3>${table(['Produto solicitado','SKU','Quantidade','Valor de venda / pago','Situação / ação'], itemRows)}${paymentAction}<div class="order-controls"><div class="order-lifecycle-actions">${issueAction}${dispatchAction}${cancelAction}</div>${transitionForm}</div><h3>Garantias</h3><ul>${warrantyCards || '<li>Nenhuma garantia emitida.</li>'}</ul><h3>Histórico do pedido</h3><ol class="event-list">${eventRows || '<li>Sem eventos.</li>'}</ol>`;
    modal(`Pedido ${order.order_number}`, body);
  } catch (error) { showToast(error.message); }
}

function orderPreferredCredit(order, voucher) {
  if (!order.metadata?.credit_requested) return 0;
  return Math.min(Number(order.credit_balance || 0), Number(voucher.metadata.total || 0));
}

function creditCheckoutFields(order, voucher) {
  const balance = Number(order.credit_balance || 0);
  if (balance <= 0 || Number(voucher.metadata.total) <= 0) return '';
  return `<label class="field-label">Crédito disponível · ${money(balance)}
    <select class="input" name="credit_decision" required onchange="setCheckoutCredit(this,${Math.min(balance, Number(voucher.metadata.total))})">
      <option value="">Ofereça o crédito ao cliente</option>
      <option value="usar" ${orderPreferredCredit(order,voucher)?'selected':''}>Usar crédito na compra</option>
      <option value="recusado">Cliente preferiu não usar</option>
    </select></label><label class="field-label">Valor do crédito
    <input class="input" name="credit_used" type="number" min="0.01" max="${Math.min(balance, Number(voucher.metadata.total))}" step="0.01" value="${orderPreferredCredit(order,voucher)||''}" ${orderPreferredCredit(order,voucher)?'required':'disabled'} oninput="updateOrderCheckout()"></label>`;
}

function setCheckoutCredit(select, suggested) {
  const form = select.form;
  const amount = form.elements.credit_used;
  const payment = form.elements.payment_method;
  amount.disabled = select.value !== 'usar';
  amount.required = !amount.disabled;
  amount.value = amount.disabled ? '' : suggested.toFixed(2);
  const total = [...form.querySelectorAll('.checkout-unit-price')].reduce((sum, item) =>
    sum + Number(item.value) * Number(item.dataset.quantity), 0);
  if (!amount.disabled && Math.round(total * 100) === Math.round(suggested * 100)) payment.value = 'credito';
  else if (payment.value === 'credito') payment.value = 'pix';
  payment.dispatchEvent(new Event('change'));
}

function counterDeliveryForm(order, voucher) {
  const fields = voucher.metadata.items.map(line => `<input type="hidden" class="checkout-unit-price" data-item-id="${esc(line.item_id)}" data-quantity="${esc(line.quantity)}" value="${esc(line.unit_price)}">`).join('');
  return `<form class="counter-delivery" onsubmit="submitOrderCheckout(event,'${esc(order.id)}')">
    ${fields}<input type="hidden" name="pickup_method" value="cliente">
    <input type="hidden" name="recipient_name" value="${esc(order.customer_name_snapshot || '')}">
    <header><strong>Entrega no balcão</strong><span>Confira o pagamento e entregue ao cliente.</span></header>
    <label>Pagamento no caixa <select name="payment_method" required onchange="this.form.elements.cash_received.parentElement.hidden=this.value!=='dinheiro';this.form.elements.cash_received.required=this.value==='dinheiro'">
      <option value="">Selecione</option><option value="pix">Pix</option><option value="dinheiro">Dinheiro</option> ${Number(order.credit_balance)>0?`<option value="credito" ${orderPreferredCredit(order,voucher)>0&&orderPreferredCredit(order,voucher)===Number(voucher.metadata.total)?'selected':''}>Crédito</option>`:''}</select></label>
    ${creditCheckoutFields(order,voucher)}
    <label hidden>Valor recebido <input type="number" name="cash_received" min="0" step="0.01"></label>
    <button class="primary" type="submit">Entregar pedido</button>
    <button class="secondary" type="button" onclick="openOrderCheckout('${esc(order.id)}')">Outra retirada</button>
  </form>`;
}

async function openOrderCheckout(orderId) {
  try {
    const order = await api(`/api/orders/${encodeURIComponent(orderId)}`);
    const voucher = latestOrderPaymentVoucher(order);
    if (wa4Notice(order).wa4 || wa4Notice(order).paid) return showToast('Confira o pedido na ficha. Não solicite novo pagamento.');
    if (!voucher) return showToast('Este pedido ainda não tem comprovante. Emita o comprovante antes de confirmar o caixa.');
    if (order.checkout || ['cancelado', 'entregue'].includes(order.status)) return showToast('O pagamento já foi confirmado ou o pedido está encerrado.');
    const active = activeOrderItems(order);
    const voucherById = new Map((voucher.metadata.items || []).map(item => [String(item.item_id), item]));
    if (active.length !== voucherById.size || active.some(item => !voucherById.has(String(item.id)))) {
      return showToast('Os itens mudaram após a emissão. Reemita o comprovante para atualizar os valores.');
    }
    checkoutPreviewOrder = order;
    const counterOrder = isCounterSaleOrder(order);
    const rows = active.map(item => {
      const line = voucherById.get(String(item.id));
      return `<tr><td>${esc(item.product_name_snapshot)}</td><td>${esc(item.quantity)}</td><td>${money(line.unit_price)}</td><td><input type="hidden" class="checkout-unit-price" data-item-id="${esc(item.id)}" data-quantity="${esc(item.quantity)}" value="${esc(line.unit_price)}">${money(line.line_total)}</td></tr>`;
    }).join('');
    const notice = counterOrder
      ? '<div class="cashier-return-notice"><b>Entrega no balcão.</b><span>Confira o pagamento e entregue ao cliente. A confirmação registra a saída do estoque.</span></div>'
      : '<div class="cashier-return-notice"><b>O cliente voltou com o comprovante carimbado.</b><span>Confira o valor e o carimbo antes de autorizar a expedição. A confirmação registra a saída do estoque.</span></div>';
    const preview = counterOrder ? '' : `<aside class="order-checkout-preview"><h3>Comprovante apresentado · 80 mm</h3><iframe id="order-checkout-receipt" title="Comprovante carimbado de 80 milímetros"></iframe><div class="order-checkout-actions"><button class="secondary" type="button" onclick="printOrderCheckoutPreview()">Imprimir</button></div></aside>`;
    document.querySelector('.modal-back')?.remove();
    modal(`Entregar pedido · Pedido ${order.order_number}`, `${notice}<div class="order-checkout-layout"${counterOrder ? ' style="grid-template-columns:minmax(0,1fr)"' : ''}><form id="order-checkout-form" class="order-checkout-form" onsubmit="submitOrderCheckout(event,'${order.id}')"><p><b>Cliente:</b> ${esc(order.customer_name_snapshot)} · Pedido <b>${esc(order.order_number)}</b></p><table class="order-checkout-items"><thead><tr><th>Peça</th><th>Qtd.</th><th>Valor unitário</th><th>Total</th></tr></thead><tbody>${rows}</tbody></table><div class="form-grid"><label class="field-label">Forma de pagamento<select class="input" name="payment_method" onchange="updateOrderCheckout()"><option value="pix">Pix</option><option value="dinheiro">Dinheiro</option> ${Number(order.credit_balance)>0?`<option value="credito" ${orderPreferredCredit(order,voucher)>0&&orderPreferredCredit(order,voucher)===Number(voucher.metadata.total)?'selected':''}>Crédito</option>`:''}</select></label>${creditCheckoutFields(order,voucher)}<label class="field-label checkout-cash-field" hidden>Valor recebido em dinheiro<input class="input" name="cash_received" type="number" min="0" step="0.01" oninput="updateOrderCheckout()"></label><label class="field-label">Retirada / entrega<select class="input" name="pickup_method" required onchange="updateOrderCheckout()"><option value="cliente">Cliente retira na loja</option><option value="terceiro">Outra pessoa retira</option><option value="uber">Entrega por Uber</option><option value="motoboy">Entrega por motoboy</option><option value="taxi">Entrega por táxi</option><option value="outro">Outro</option></select></label><label class="field-label">Quem receberá / retirará<input class="input" name="recipient_name" maxlength="180" value="${esc(order.customer_name_snapshot)}" required></label><label class="field-label">Referência do carimbo (opcional)<input class="input" name="cashier_reference" maxlength="120" placeholder="Identificação ou observação"></label><label class="field-label">Observação de entrega (opcional)<input class="input" name="pickup_notes" maxlength="1000"></label></div>${order.source==='whatsapp'?`<label class="field-label" data-credit-notice hidden><input type="checkbox" name="credit_notice_acknowledged"> Avisei o cliente que, em caso de troca ou devolução com valor a receber em espécie, ele pode escolher crédito.</label>`:''}<p class="order-checkout-summary"><b>Total do comprovante:</b> <span id="checkout-total">${money(voucher.metadata.total)}</span> · <b>Complemento:</b> <span id="checkout-due">—</span> · <b>Troco:</b> <span id="checkout-change">—</span></p><p class="sub">Confira o pagamento antes de entregar. Esta ação registra o recebimento e a saída do estoque.</p><p class="sub">O sistema não consulta o banco ou o Pix automaticamente; registre somente após a conferência presencial.</p><div class="order-checkout-actions"><button class="primary" type="submit">Entregar pedido</button><button class="secondary" type="button" onclick="this.closest('.modal-back').remove()">Voltar ao pedido</button></div></form>${preview}</div>`);
    const iframe = document.querySelector('#order-checkout-receipt');
    if (iframe) iframe.srcdoc = paymentVoucherMarkup(order, voucher.metadata);
    updateOrderCheckout();
  } catch (error) { showToast(error.message); }
}

function updateOrderCheckout() {
  const form = document.querySelector('#order-checkout-form');
  if (!form) return;
  const total = [...form.querySelectorAll('.checkout-unit-price')].reduce((sum, input) => sum + Number(input.value || 0) * Number(input.dataset.quantity), 0);
  const due = Math.max(0, total - Number(form.elements.credit_used?.value || 0));
  const notice = form.querySelector('[data-credit-notice]');
  if (notice) {
    notice.hidden = form.elements.pickup_method.value !== 'motoboy';
    notice.querySelector('input').required = !notice.hidden;
  }
  const cash = form.elements.payment_method.value === 'dinheiro';
  const cashField = form.querySelector('.checkout-cash-field');
  cashField.hidden = !cash;
  cashField.style.display = cash ? '' : 'none';
  form.elements.cash_received.required = cash;
  if (!cash) form.elements.cash_received.value = '';
  form.querySelector('#checkout-total').textContent = money(total);
  form.querySelector('#checkout-due').textContent = money(due);
  form.querySelector('#checkout-change').textContent = cash && form.elements.cash_received.value !== '' ? money(Math.max(0, Number(form.elements.cash_received.value) - due)) : '—';
}

function printOrderCheckoutPreview() {
  const receipt = document.getElementById('order-checkout-receipt');
  if (receipt?.contentDocument?.querySelectorAll('[data-coupon-copy]').length !== 2) {
    return showToast('Aguarde o carregamento do comprovante.');
  }
  receipt.contentWindow.focus();
  receipt.contentWindow.print();
}

async function showCompletedOrderReceipt(orderId, order = null) {
  if (!order) order = await api(`/api/orders/${encodeURIComponent(orderId)}`);
  checkoutPreviewOrder = null;
  if (isCounterSaleOrder(order)) return;
  modal(`Pedido ${order.order_number} entregue`, `<div class="order-checkout-layout order-checkout-complete"><section class="order-checkout-form"><p>Retirada/entrega registrada e saída física concluída. Confira a cópia do pedido antes de imprimir.</p><div class="order-checkout-actions"><button class="primary" type="button" onclick="printOrderCheckoutPreview()">Imprimir</button><button class="secondary" type="button" onclick="this.closest('.modal-back').remove()">Fechar</button></div></section><aside class="order-checkout-preview"><h3>Comprovante final · 80 mm</h3><iframe id="order-checkout-receipt" title="Comprovante final de 80 milímetros"></iframe></aside></div>`);
  document.querySelector('#order-checkout-receipt').srcdoc = salesReceiptMarkup(order);
}

async function submitOrderCheckout(event, orderId) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type="submit"]');
  const data = Object.fromEntries(new FormData(form));
  if (button.disabled) return;
  if (!data.recipient_name?.trim()) return showToast('Use Outra retirada para informar o nome de quem recebe.');
  data.payment_confirmed = true;
  data.credit_notice_acknowledged = form.elements.credit_notice_acknowledged?.checked === true;
  data.credit_used = Number(data.credit_used || 0);
  data.credit_decision = data.credit_decision || null;
  data.cash_received = data.payment_method === 'dinheiro' ? Number(data.cash_received) : null;
  data.cashier_reference = String(data.cashier_reference || '').trim() || null;
  data.items = [...form.querySelectorAll('.checkout-unit-price')].map(input => ({ item_id: input.dataset.itemId, unit_price_paid: Number(input.value) }));
  const total = data.items.reduce((sum, item, index) => sum + item.unit_price_paid * Number(form.querySelectorAll('.checkout-unit-price')[index].dataset.quantity), 0);
  const due = Math.round((total - data.credit_used) * 100) / 100;
  if (due < 0) return showToast('O crédito informado é maior que o valor do pedido.');
  if (data.payment_method === 'dinheiro' && data.cash_received < due) return showToast('O valor recebido não cobre o complemento.');
  if (data.payment_method === 'credito' && (due !== 0 || data.credit_used <= 0)) return showToast('Para pagar somente com crédito, informe o valor integral do pedido.');
  button.disabled = true;
  let paymentRecorded = false;
  let deliveryRecorded = false;
  try {
    await api(`/api/orders/${encodeURIComponent(orderId)}/checkout`, { method: 'POST', body: JSON.stringify(data) });
    paymentRecorded = true;
    const result = await api(`/api/orders/${encodeURIComponent(orderId)}/dispatch`, { method: 'POST', body: JSON.stringify({ confirmed: true, notes: data.pickup_notes || null }) });
    deliveryRecorded = true;
    document.querySelector('.modal-back')?.remove();
    showToast(`Pedido ${result.order_number} entregue; saída de estoque registrada.`);
    const completedOrder = await api(`/api/orders/${encodeURIComponent(orderId)}`);
    await render({ preserveContent: true });
    if (!isCounterSaleOrder(completedOrder)) await showCompletedOrderReceipt(orderId, completedOrder);
  } catch (error) {
    if (deliveryRecorded) {
      showToast(`Entrega registrada. Não foi possível atualizar a tela: ${error.message}`);
      return;
    }
    if (paymentRecorded) {
      document.querySelector('.modal-back')?.remove();
      showToast(`Pagamento registrado; entrega pendente: ${error.message}`);
      await render();
      await openOrder(orderId);
    } else {
      showToast(error.message);
      button.disabled = false;
    }
  }
}

function openCancelOrder(orderId, orderNumber) {
  modal(`Cancelar pedido ${orderNumber}`, `<p>O pedido será marcado como cancelado, o histórico será preservado e as reservas ativas serão liberadas. Pedido com pagamento confirmado deve seguir pelo fluxo de devolução.</p><form onsubmit="submitOrderCancellation(event,'${orderId}')"><label class="field-label">Motivo / observação (opcional)<textarea class="input" name="description" maxlength="1000" rows="2" placeholder="Informe o motivo, se necessário"></textarea></label><label class="field-label">Senha do Financeiro<input class="input" type="password" name="finance_password" minlength="1" maxlength="256" autocomplete="off" required></label><p class="sub">Use a mesma senha do Financeiro. Após 5 tentativas incorretas em 15 minutos o cancelamento fica bloqueado temporariamente.</p><p class="sub" data-cancel-error role="alert" hidden></p><div class="order-checkout-actions"><button class="primary" type="submit">Confirmar cancelamento</button><button class="secondary" type="button" onclick="this.closest('.modal-back').remove()">Manter pedido</button></div></form>`);
}

async function submitOrderCancellation(event, orderId) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = new FormData(form);
  const description = String(data.get('description') || '').trim() || null;
  const financePassword = String(data.get('finance_password') || '');
  const errorBox = form.querySelector('[data-cancel-error]');
  const submitButton = form.querySelector('button[type="submit"]');
  if (errorBox) { errorBox.hidden = true; errorBox.textContent = ''; }
  if (!financePassword) {
    if (errorBox) { errorBox.hidden = false; errorBox.textContent = 'Informe a senha do financeiro.'; }
    return;
  }
  if (submitButton) submitButton.disabled = true;
  try {
    await api(`/api/orders/${encodeURIComponent(orderId)}/status`, { method: 'PATCH', body: JSON.stringify({ status: 'cancelado', description, finance_password: financePassword }) });
    document.querySelector('.modal-back')?.remove();
    showToast('Pedido cancelado; o histórico foi mantido e as reservas foram liberadas.');
    await render();
    await openOrder(orderId);
  } catch (error) {
    if (errorBox) { errorBox.hidden = false; errorBox.textContent = error.message; }
    else showToast(error.message);
    const passwordField = form.querySelector('input[name="finance_password"]');
    if (passwordField) { passwordField.value = ''; passwordField.focus(); }
    if (submitButton) submitButton.disabled = false;
  }
}

async function confirmOrderDispatch(orderId) {
  const button = document.querySelector('.order-lifecycle-actions button.primary');
  if (button) button.disabled = true;
  let deliveryRecorded = false;
  try {
    const result = await api(`/api/orders/${encodeURIComponent(orderId)}/dispatch`, { method: 'POST', body: JSON.stringify({ confirmed: true, notes: null }) });
    deliveryRecorded = true;
    document.querySelector('.modal-back')?.remove();
    showToast(`Pedido ${result.order_number} entregue; saída de estoque registrada uma única vez.`);
    const completedOrder = await api(`/api/orders/${encodeURIComponent(orderId)}`);
    await render();
    if (!isCounterSaleOrder(completedOrder)) await showCompletedOrderReceipt(orderId, completedOrder);
  } catch (error) { showToast(deliveryRecorded ? `Entrega registrada. Não foi possível atualizar a tela: ${error.message}` : error.message); if (button && !deliveryRecorded) button.disabled = false; }
}

async function setOrderStatus(event, orderId) {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  try { await api(`/api/orders/${orderId}/status`, { method: 'PATCH', body: JSON.stringify(data) }); document.querySelector('.modal-back')?.remove(); showToast('Situação do pedido atualizada'); openOrder(orderId); render(); }
  catch (error) { showToast(error.message); }
}

async function setOrderItemStatus(orderId, itemId, status, select) {
  if (!status) return;
  const data = { status };
  if (status === 'entregue') {
    const existingPaid = select?.dataset.paidPrice;
    const listedPrice = select?.dataset.orderPrice;
    const initial = existingPaid || listedPrice || '';
    const answer = window.prompt('Confirme o valor realmente pago por unidade (R$). Você pode corrigir o preço sugerido:', initial);
    if (answer === null) { if (select) select.selectedIndex = 0; return; }
    const normalized = answer.trim().replace(/[^0-9,.-]/g, '');
    const amount = Number(normalized.includes(',') ? normalized.replace(/\./g, '').replace(',', '.') : normalized);
    if (!normalized || !Number.isFinite(amount) || amount < 0) { showToast('Informe um valor pago válido'); if (select) select.selectedIndex = 0; return; }
    data.unit_price_paid = amount;
  }
  try { await api(`/api/orders/${orderId}/items/${itemId}/status`, { method: 'PATCH', body: JSON.stringify(data) }); document.querySelector('.modal-back')?.remove(); showToast('Item atualizado; preço pago registrado'); openOrder(orderId); render(); }
  catch (error) { showToast(error.message); if (select) select.selectedIndex = 0; }
}

async function warrantyForm(orderId, itemId) {
  let coverageDays = 90;
  try {
    const order = await api(`/api/orders/${encodeURIComponent(orderId)}`);
    const item = order.items?.find(candidate => String(candidate.id) === String(itemId));
    coverageDays = item?.default_warranty_days == null ? 90 : Number(item.default_warranty_days);
  } catch (error) {
    showToast(`Usando cobertura padrão de 90 dias: ${error.message}`);
  }
  if (coverageDays === 0) {
    modal('Produto sem garantia', '<p>Este produto foi cadastrado como <b>sem garantia</b>. Nenhuma cobertura será emitida para este item.</p>');
    return;
  }
  modal('Emitir garantia', `<p class="sub">A emissão só é permitida para item entregue. A cobertura sugerida vem da ficha do produto e pode ser ajustada antes do registro.</p><form onsubmit="saveWarranty(event,'${orderId}','${itemId}')"><div class="form-grid"><label class="field-label">Cobertura<select class="input" name="coverage_days" required>${warrantyDurationOptionsMarkup(coverageDays)}</select></label><label class="field-label">Início<input class="input" name="starts_at" type="datetime-local"></label><label class="field-label">Número de série/IMEI<input class="input" name="serial_number" maxlength="180"></label></div><label class="field-label">Termos<textarea class="input" name="terms" maxlength="4000" style="width:100%" placeholder="Condições ou observações da garantia"></textarea></label><p><button class="primary">Registrar garantia</button></p></form>`);
}

async function saveWarranty(event, orderId, itemId) {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  data.coverage_days = Number(data.coverage_days);
  data.starts_at = data.starts_at ? new Date(data.starts_at).toISOString() : null;
  try {
    const warranty = await api(`/api/orders/${orderId}/items/${itemId}/warranties`, { method: 'POST', body: JSON.stringify(data) });
    document.querySelectorAll('.modal-back').forEach(node => node.remove());
    showToast(`Garantia #${warranty.warranty_number} registrada`);
    state.view = 'warranties'; render();
  } catch (error) { showToast(error.message); }
}

async function renderWarranties(filters = {}) {
  warrantyFilters = { ...filters }; warrantyOffset = warrantyOffset || 0;
  customerAutocompleteRegister('warranty-list-customer-search', {
    onSelect: customer => { warrantyCustomerSelection = customer; },
    onClear: () => { warrantyCustomerSelection = null; }
  });
  const params = new URLSearchParams({ ...Object.fromEntries(Object.entries(filters).filter(([, value]) => value)), limit: String(LIST_PAGE_SIZE), offset: String(warrantyOffset) });
  const result = await api(`/api/warranties?${params}`);
  const rows = result.items.map(warranty => {
    const effective = warranty.status === 'ativa' && new Date(warranty.expires_at) < new Date() ? 'expirada' : warranty.status;
    return `<tr><td><button class="text-button" onclick="openWarranty('${warranty.id}')">#${esc(warranty.warranty_number)}</button></td><td>${esc(warranty.customer_name_snapshot)}</td><td>${warranty.product_id ? `<button class="text-button product-name-link" type="button" onclick="openProductFicha('${esc(warranty.product_id)}')">${esc(warranty.product_name_snapshot)}</button>` : esc(warranty.product_name_snapshot)}</td><td>${esc(warranty.order_number)}</td><td>${localDate(warranty.starts_at)}</td><td>${localDate(warranty.expires_at)}</td><td>${esc(WARRANTY_LABELS[effective] || effective)}</td><td><button class="secondary small-button" onclick="openWarranty('${warranty.id}')">Detalhes</button></td></tr>`;
  }).join('');
  const pageControls = pageSelect(result.total, LIST_PAGE_SIZE, warrantyOffset, 'changeWarrantyPage(this.selectedIndex - Number(this.dataset.page))');
  return `<div class="shell"><section class="card"><div class="toolbar products-heading"><div><h2>Garantias</h2><p class="sub">Consulte por período, produto, cliente ou número e registre cada ocorrência no histórico.</p></div></div><form class="order-filters" onsubmit="applyWarrantyFilters(event)"><label class="field-label">Cliente${customerAutocompleteMarkup({ inputId: 'warranty-list-customer-search', hiddenId: 'warranty-list-customer-id', hiddenName: 'customer_id', hiddenValue: filters.customer_id || '', value: warrantyCustomerSelection ? customerAutocompleteLabel(warrantyCustomerSelection) : '', placeholder: 'Digite nome, WhatsApp ou loja' })}</label><input class="input" name="search" placeholder="Nº da garantia, produto ou SKU" value="${esc(filters.search || '')}"><input class="input" name="from_date" type="date" aria-label="Início a partir de" value="${esc(filters.from_date || '')}"><input class="input" name="to_date" type="date" aria-label="Início até" value="${esc(filters.to_date || '')}"><select class="input" name="status"><option value="">Todas as situações</option>${Object.entries(WARRANTY_LABELS).map(([key, label]) => `<option value="${key}" ${filters.status === key ? 'selected' : ''}>${label}</option>`).join('')}</select><button class="primary">Filtrar</button><button class="secondary" type="button" onclick="clearWarrantyFilters()">Limpar</button></form><p class="sub product-count">${result.total.toLocaleString('pt-BR')} garantia(s)</p>${table(['Garantia','Cliente','Produto','Pedido','Início','Validade','Situação',''], rows)}${pageControls}</section></div>`;
}

function applyWarrantyFilters(event) {
  event.preventDefault();
  const filters = Object.fromEntries(new FormData(event.target));
  warrantyOffset = 0;
  renderWarranties(filters).then(html => { $('#app').innerHTML = html; }).catch(error => showToast(error.message));
}
function clearWarrantyFilters() { warrantyOffset = 0; warrantyCustomerSelection = null; renderWarranties({}).then(html => { $('#app').innerHTML = html; }).catch(error => showToast(error.message)); }
function changeWarrantyPage(delta) { warrantyOffset = Math.max(0, warrantyOffset + delta * LIST_PAGE_SIZE); renderWarranties(warrantyFilters).then(html => { $('#app').innerHTML = html; }).catch(error => showToast(error.message)); }

async function openWarranty(warrantyId) {
  try {
    const warranty = await api(`/api/warranties/${warrantyId}`);
    const effective = warranty.status === 'ativa' && new Date(warranty.expires_at) < new Date() ? 'expirada' : warranty.status;
    const events = warranty.events.map(item => `<li><b>${localDate(item.created_at)}</b> · ${esc(item.event_type)} · ${esc(item.description)}${item.created_by ? ` · ${esc(item.created_by)}` : ''}</li>`).join('');
    const claims = (warranty.claims || []).map(item => `<li><b>Solicitação #${esc(item.request_number)}</b> · ${esc(WARRANTY_CLAIM_LABELS[item.status] || item.status)} · ${esc(item.supplier_name_snapshot)} · ${localDate(item.created_at)}<br>${esc(item.defect_description)}</li>`).join('');
    const supplierOptions = (warranty.suppliers || []).map(item => `<option value="${esc(item.id)}">${esc(item.name)}${item.is_primary ? ' · principal' : ''}</option>`).join('');
    const canEvent = !['encerrada', 'cancelada', 'expirada'].includes(effective);
    const action = canEvent ? `<form class="warranty-event-form" onsubmit="saveWarrantyEvent(event,'${warranty.id}')"><select class="input" name="event_type" required><option value="">Registrar ocorrência…</option><option value="acionada">Acionada</option><option value="em_analise">Em análise</option><option value="aprovada">Aprovada</option><option value="recusada">Recusada</option><option value="substituida">Substituída</option><option value="reparada">Reparada</option><option value="encerrada">Encerrar garantia</option><option value="nota">Observação</option></select><input class="input" name="description" placeholder="Descreva a ocorrência" maxlength="4000" required><button class="primary">Salvar evento</button></form>` : '<p class="sub">Garantia encerrada ou expirada; histórico somente leitura.</p>';
    const claimAction = ['ativa','acionada'].includes(effective) && supplierOptions
      ? `<button class="secondary" type="button" onclick="warrantyClaimForm('${warranty.id}')">Registrar defeito e encaminhar ao fornecedor</button>`
      : '';
    modal(`Garantia #${warranty.warranty_number}`, `<p><b>Cliente:</b> ${esc(warranty.customer_name_snapshot)} · ${esc(warranty.customer_phone_snapshot)}</p><p><b>Produto:</b> ${warranty.product_id ? `<button class="text-button product-name-link" type="button" onclick="openProductFicha('${esc(warranty.product_id)}')">${esc(warranty.product_name_snapshot)}</button>` : esc(warranty.product_name_snapshot)} · <b>Pedido:</b> #${esc(warranty.order_number)}</p><p><b>Compra:</b> ${localDate(warranty.purchase_date)} · <b>Fornecedor na compra:</b> ${esc(warranty.supplier_name_snapshot || 'Não registrado')}</p><p><b>Situação:</b> ${esc(WARRANTY_LABELS[effective] || effective)} · <b>Cobertura:</b> ${warranty.coverage_days} dias</p><p><b>Vigência:</b> ${localDate(warranty.starts_at)} a ${localDate(warranty.expires_at)}</p><p><b>Série/IMEI:</b> ${esc(warranty.serial_number || '—')}</p>${warranty.terms ? `<p><b>Termos:</b> ${esc(warranty.terms)}</p>` : ''}${claimAction}${action}<h3>Solicitações ao fornecedor</h3><ol class="event-list">${claims || '<li>Nenhuma solicitação registrada.</li>'}</ol><h3>Histórico da garantia</h3><ol class="event-list">${events || '<li>Sem eventos.</li>'}</ol>`);
  } catch (error) { showToast(error.message); }
}

async function warrantyClaimForm(warrantyId) {
  try {
    const warranty = await api(`/api/warranties/${warrantyId}`);
    const suppliers = warranty.suppliers || [];
    if (!suppliers.length) { showToast('Vincule um fornecedor à peça antes de registrar a solicitação'); return; }
    modal(`Solicitação ao fornecedor · Garantia #${warranty.warranty_number}`, `<p class="sub">O sistema gera o número da solicitação e registra cliente, peça, data da compra e fornecedor.</p><form class="warranty-claim-form" onsubmit="saveWarrantyClaim(event,'${warranty.id}')"><label class="field-label">Fornecedor<select class="input" name="supplier_id" required><option value="">Selecione</option>${suppliers.map(item => `<option value="${esc(item.id)}" ${item.is_primary ? 'selected' : ''}>${esc(item.name)}${item.is_primary ? ' · principal' : ''}</option>`).join('')}</select></label><label class="field-label">Defeito relatado pelo cliente<textarea class="input" name="defect_description" maxlength="4000" required placeholder="Descreva o defeito observado ou informado"></textarea></label><label class="field-label">Protocolo do fornecedor (opcional)<input class="input" name="supplier_protocol" maxlength="180"></label><label class="field-label">Registrado por<input class="input" name="created_by" maxlength="180"></label><p><button class="primary">Gerar solicitação de garantia</button></p></form>`);
  } catch (error) { showToast(error.message); }
}

async function saveWarrantyClaim(event, warrantyId) {
  event.preventDefault();
  const form = event.target;
  const data = Object.fromEntries(new FormData(form));
  data.supplier_protocol = data.supplier_protocol || null;
  data.created_by = data.created_by || null;
  try {
    const claim = await api(`/api/warranties/${warrantyId}/claims`, { method: 'POST', body: JSON.stringify(data) });
    document.querySelectorAll('.modal-back').forEach(node => node.remove());
    showToast(`Solicitação #${claim.request_number} registrada`);
    openWarranty(warrantyId);
  } catch (error) { showToast(error.message); }
}

async function saveWarrantyEvent(event, warrantyId) {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  try { await api(`/api/warranties/${warrantyId}/events`, { method: 'POST', body: JSON.stringify(data) }); document.querySelector('.modal-back')?.remove(); showToast('Ocorrência de garantia registrada'); openWarranty(warrantyId); render(); }
  catch (error) { showToast(error.message); }
}

// Observe a revisão da fila sem atualizar a ficha em edição nem disparar coleta.
if (typeof document !== 'undefined') {
  let lastRevision, busy=false;
  setInterval(async () => {
    const active=()=>!document.hidden && document.querySelector('.orders-list-card') &&
      !document.querySelector('dialog[open], .modal-back, .orders-selected-card:not([hidden]), .orders-search-toolbar:focus-within');
    if (busy || !active()) return;
    busy=true;
    try {
      const {revision}=await api('/api/print-agent/queue-revision',{cache:'no-store'});
      if (!active()) return;
      if (lastRevision!==revision && !orderOffset && !wa4Before) {
        renderOrdersContent(orderFilters,0);
      }
      lastRevision=revision;
    } catch { /* A consulta manual permanece disponível. */ }
    finally {busy=false;}
  },2000);
}
