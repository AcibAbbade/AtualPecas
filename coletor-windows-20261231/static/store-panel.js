// Atual Peças: operação de loja focada em catálogo e cadastro de clientes.
views.overview = async () => (await renderProducts()).replace('<h2>Produtos</h2>', '<h2>Consulta de produtos</h2>');
views.products = views.overview;
views.customers = async () => renderCustomers();
views.shopping = async () => renderShoppingList();
delete views.contacts;
delete views.cases;
delete views.interactions;

render = async function ({ preserveContent = false } = {}) {
  const requestId = ++renderRequestId;
  document.querySelectorAll('#tabs button').forEach(button => button.classList.toggle('active', button.dataset.view === state.view));
  const app = $('#app');
  if (!preserveContent) showPanelLoading(app);
  try {
    const markup = await views[state.view]();
    if (requestId !== renderRequestId) return;
    app.innerHTML = markup;
  } catch (error) {
    if (requestId !== renderRequestId) return;
    app.innerHTML = `<div class="shell"><div class="card empty">${esc(error.message)}</div></div>`;
  }
  refreshLastSync();
};

function refreshLastSync() {
  const button = $('#last-sync');
  if (!button) return;
  if (window.panelAuth && !window.panelAuth.can('inventory:sync.manage')) return;
  api('/api/sync/status').then(status => {
    const latest = (status.latest_runs || []).find(run => ['success', 'partial'].includes(run.status) && run.finished_at);
    button.disabled = !latest;
    if (window.readonlyPreview) {
      button.disabled = true;
      button.innerHTML = latest
        ? `<span>Última sincronização · ${esc(new Date(latest.finished_at).toLocaleString('pt-BR'))}</span><b>${Number(latest.rows_written).toLocaleString('pt-BR')} produtos · histórico após publicação</b>`
        : '<span>Última sincronização</span><b>Sem execução concluída</b>';
      return;
    }
    button.innerHTML = latest
      ? `<span>Última sincronização · ${esc(new Date(latest.finished_at).toLocaleString('pt-BR'))}</span><b>${Number(latest.rows_written).toLocaleString('pt-BR')} produtos · ver itens</b>`
      : '<span>Última sincronização</span><b>Sem execução concluída</b>';
    button.onclick = latest ? () => showSyncProducts(latest.id, 0) : null;
  }).catch(() => {
    button.disabled = true;
    button.innerHTML = '<span>Última sincronização</span><b>Não foi possível consultar</b>';
  });
}

async function showSyncProducts(runId, offset = 0) {
  try {
    const result = await api(`/api/sync/runs/${encodeURIComponent(runId)}/products?limit=100&offset=${offset}`);
    const rows = result.items.map(item => `<tr><td><button class="text-button product-name-link" type="button" onclick="openProductFicha('${esc(item.id)}')">${esc(item.name)}</button></td><td>${esc(item.category_name || '—')}</td><td>${esc(item.source_name)}</td><td>${availabilityMarkup(item.availability_label)}</td><td>${item.price == null ? '—' : Number(item.price).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' })}</td></tr>`).join('');
    const content = `<p class="sub">Concluída em ${new Date(result.run.finished_at).toLocaleString('pt-BR')} · ${Number(result.total).toLocaleString('pt-BR')} itens nesta execução.</p>${table(['Produto', 'Categoria', 'Origem', 'Disponibilidade', 'Valor Venda'], rows)}${pageSelect(result.total, result.limit, offset, `showSyncProducts(${JSON.stringify(result.run.id)},Number(this.value) * ${Number(result.limit)})`)}`;
    document.querySelector('.modal-back')?.remove();
    modal('Produtos da última sincronização', content);
  } catch (error) {
    showToast(error.message);
  }
}

function customerDirectoryRows(customers) {
  return customers.map(customer => `<tr><td>${esc(customer.customer_code ?? '—')}</td><td>${esc(customer.name)}</td><td>${esc(customer.commercial_name || '—')}</td><td>${esc(customer.phone)}</td><td>${esc(customer.email || '—')}</td><td>${esc(({active:'Ativo',blocked:'Bloqueado',archived:'Arquivado',merged:'Mesclado'})[customer.lifecycle_status] || (customer.active ? 'Ativo' : 'Arquivado'))}</td><td><div class="customer-row-actions">${customer.active && window.panelAuth?.can('customers:update') ? `<button class="secondary small-button customer-block-button" type="button" title="Bloquear cliente" aria-label="Bloquear cliente" onclick="customerLifecycleForm('${esc(customer.id)}','block')">⛔</button><button class="secondary small-button" type="button" onclick="customerForm('${customer.id}')">Editar</button><button class="secondary small-button" type="button" onclick="mergeCustomerDialog('${customer.id}',this)">Mesclar</button>` : ''}<button class="primary small-button" type="button" onclick="openCustomerOperations('${customer.id}')">Detalhes</button></div></td></tr>`).join('');
}

async function openCustomerOperations(customerId) {
  try {
    const customer = await customerById(customerId, true);
    if (!customer) throw new Error('Cliente não encontrado');
    const name = esc(customer.name);
    const status = ({active:'Ativo',blocked:'Bloqueado',archived:'Arquivado',merged:'Mesclado'})[customer.lifecycle_status] || (customer.active ? 'Ativo' : 'Arquivado');
    const id = esc(customer.id);
    const aliases = Array.isArray(customer.aliases) ? customer.aliases : [];
    const aliasText = aliases.length ? aliases.map(a => `${a.kind === 'telefone' ? 'Telefone' : a.kind === 'comercial' ? 'Comercial' : 'Nome'}: ${esc(a.value)}`).join(' · ') : '—';
    const action = (permission, label, handler, primary = false) => window.panelAuth?.can(permission)
      ? `<button class="${primary ? 'primary' : 'secondary'}" type="button" onclick="${handler}">${label}</button>` : '';
    const actions = [
      action('orders:view','Consultar pedidos',`consultCustomerOrders('${id}',this)`),
      customer.active && action('orders:create','Iniciar novo pedido',`startCustomerOrder('${id}',this)`,true),
      customer.active && action('returns:create','Devolução ou troca',`startCustomerReturn('${id}',this)`),
      customer.active && action('customers:update','Alterar cadastro',`editCustomerFromOperations('${id}',this)`),
      customer.active && action('customers:update','Mesclar cliente',`mergeCustomerDialog('${id}',this)`),
      customer.active && action('customers:update','Bloquear',`customerLifecycleForm('${id}','block')`),
      customer.active && action('customers:update','Arquivar',`customerLifecycleForm('${id}','archive')`),
      customer.lifecycle_status === 'merged' && customer.merged_into && action('customers:update','Desfazer mesclagem',`rollbackCustomerMerge('${esc(customer.merged_into)}','${id}',this)`),
      !customer.active && customer.lifecycle_status !== 'merged' && action('customers:update','Reativar',`customerLifecycleForm('${id}','reactivate')`,true)
    ].filter(Boolean).join('');
    modal(`Cliente: ${name}`, `<p class="sub">Código ${esc(customer.customer_code)} · ${esc(status)} · WhatsApp ${esc(customer.phone || '—')}</p><p class="sub">Loja: ${esc(customer.commercial_name || '—')} · E-mail: ${esc(customer.email || '—')}</p><p class="sub">Endereço: ${esc(customer.address || '—')}</p><p class="sub">Informações adicionais: ${esc(customer.notes || '—')}</p><p class="sub">Aliases de reconhecimento: ${aliasText}</p>${customer.lifecycle_reason ? `<p class="sub">Motivo da situação: ${esc(customer.lifecycle_reason)}</p>` : ''}<p class="sub">As alterações do cadastro valem para os próximos pedidos e para o reconhecimento das mensagens do WhatsApp 4; os pedidos já registrados mantêm o histórico da época.</p><div class="customer-operations-actions">${actions}</div>`);
  } catch (error) { showToast(error.message); }
}

async function consultCustomerOrders(customerId, button) {
  const origin = button?.closest('.modal-back');
  try {
    const customer = await customerById(customerId, true);
    if (origin && !origin.isConnected) return;
    if (!customer) { showToast('Cliente n\u00e3o encontrado. Atualize a lista.'); return; }
    orderFilters = { customer_id: customerId };
    orderOffset = 0;
    orderCustomerSelection = customer;
    origin?.remove();
    setView('orders');
  } catch (error) { if (!origin || origin.isConnected) showToast(error.message); }
}

async function startCustomerOrder(customerId, button) {
  const origin = button?.closest('.modal-back');
  try {
    const customer = await customerById(customerId);
    if (origin && !origin.isConnected) return;
    if (!customer) { showToast('Cliente n\u00e3o encontrado. Atualize a lista.'); return; }
    const existing = new Set(document.querySelectorAll('.modal-back'));
    await orderForm(customer);
    const opened = [...document.querySelectorAll('.modal-back')]
      .find(modal => !existing.has(modal) && modal.querySelector('form[onsubmit^="saveOrder("]'));
    if (origin && !origin.isConnected) { opened?.remove(); return; }
    if (opened) origin?.remove();
  } catch (error) { if (!origin || origin.isConnected) showToast(error.message); }
}

async function startCustomerReturn(customerId, button) {
  const origin = button?.closest('.modal-back');
  try {
    const customer = await customerById(customerId);
    if (origin && !origin.isConnected) return;
    if (!customer) { showToast('Cliente n\u00e3o encontrado. Atualize a lista.'); return; }
    origin?.remove();
    state.view = 'returns';
    document.querySelector('#tabs [data-view="returns"]')?.click();
    startReturnSearch(customer);
  } catch (error) { if (!origin || origin.isConnected) showToast(error.message); }
}

async function rollbackCustomerMerge(primaryId, secondaryId, button) {
  if (!confirm('Desfazer a mesclagem deste cliente? Os pedidos, créditos, sessões e aliases copiados voltarão para o cadastro secundário.')) return;
  try {
    await api(`/api/customers/${encodeURIComponent(primaryId)}/merge/${encodeURIComponent(secondaryId)}/rollback`, { method: 'PUT', body: JSON.stringify({}) });
    const origin = button?.closest('.modal-back');
    if (origin) origin.remove();
    showToast('Mesclagem desfeita; vínculos restaurados.');
    refreshCustomerDirectory();
    await openCustomerOperations(secondaryId);
  } catch (error) { showToast(error.message); }
}

async function mergeCustomerDialog(primaryId, button) {
  const origin = button?.closest('.modal-back') || null;
  try {
    const primary = await customerById(primaryId, true);
    if (!primary) { showToast('Cliente não encontrado. Atualize a lista.'); return; }
    modal(`Mesclar cliente em ${esc(primary.name)}`, `<div data-merge-dialog="1">
      <p class="sub"><b>Cliente principal:</b> ${esc(primary.name)} · ${esc(primary.phone || '—')} · código ${esc(primary.customer_code ?? '—')}</p>
      <p class="sub">Selecione o cliente que será incorporado a este. Pedidos, créditos, garantias, devoluções e aliases serão transferidos para o principal; o secundário fica inativo/mesclado e o histórico é preservado.</p>
      <form onsubmit="mergeCustomerSearch(event,'${esc(primaryId)}')"><label class="field-label">Buscar por telefone, nome, loja ou código<input class="input" name="search" required minlength="2" maxlength="120" autocomplete="off" placeholder="Ex.: 12988887777 ou nome da loja"></label><div class="toolbar"><button class="secondary" type="submit">Buscar cliente</button></div></form>
      <div data-merge-results></div>
      <div data-merge-preview></div>
      <p role="status" data-merge-feedback></p>
    </div>`);
    const dialog = document.querySelector('.modal-back:last-child');
    if (dialog) dialog._mergeOrigin = origin;
  } catch (error) { showToast(error.message); }
}

function showMergePreview(dialog, primaryId, candidate) {
  const box = dialog.querySelector('[data-merge-preview]');
  const feedback = dialog.querySelector('[data-merge-feedback]');
  if (!box || !feedback) return;
  const aliases = (Array.isArray(candidate.aliases) ? candidate.aliases : [])
    .map(a => `${a.kind === 'telefone' ? 'Telefone' : a.kind === 'comercial' ? 'Comercial' : 'Nome'}: ${a.value}`).join(' · ') || '—';
  box.innerHTML = `<div style="margin-top:10px;padding:10px;border:1px solid #b7c4cf;border-radius:5px;background:#f8fafc">
    <h4 style="margin:0 0 6px">Confirmar mesclagem</h4>
    <p class="sub"><b>Secundário:</b> ${esc(candidate.name)} · ${esc(candidate.phone || '—')}${candidate.commercial_name ? ` · ${esc(candidate.commercial_name)}` : ''} · código ${esc(candidate.customer_code ?? '—')}</p>
    <p class="sub"><b>Aliases incorporados:</b> ${esc(aliases)}</p>
    <p class="sub"><b>Vínculos:</b> ${Number(candidate.orders_count || 0)} pedido(s) · ${Number(candidate.credits_count || 0)} lançamento(s) de crédito</p>
    <p class="sub">Depois o cliente secundário fica inativo e passa a ser reconhecido pelo cliente principal.</p>
    <div class="toolbar"><button type="button" class="primary" data-merge-confirm>Confirmar mesclagem</button><button type="button" class="secondary" data-merge-cancel>Cancelar</button></div>
  </div>`;
  box.querySelector('[data-merge-cancel]').onclick = () => { box.innerHTML = ''; };
  const confirmButton = box.querySelector('[data-merge-confirm]');
  confirmButton.onclick = async () => {
    if (!confirm(`Confirmar a mesclagem de ${candidate.name} no cliente principal? O histórico será preservado e o secundário ficará inativo.`)) return;
    confirmButton.disabled = true;
    feedback.textContent = 'Mesclando…';
    try {
      await api(`/api/customers/${encodeURIComponent(primaryId)}/merge`, { method: 'PUT', body: JSON.stringify({ secondary_id: candidate.id }) });
      const origin = dialog._mergeOrigin;
      dialog.remove();
      if (origin?.isConnected) origin.remove();
      showToast('Clientes mesclados com sucesso.');
      refreshCustomerDirectory();
      await openCustomerOperations(primaryId);
    } catch (error) {
      feedback.textContent = error.message;
      confirmButton.disabled = false;
    }
  };
}

async function mergeCustomerSearch(event, primaryId) {
  event.preventDefault();
  const form = event.target;
  const dialog = form.closest('.modal-back');
  const box = dialog?.querySelector('[data-merge-results]');
  const feedback = dialog?.querySelector('[data-merge-feedback]');
  const term = String(new FormData(form).get('search') || '').trim();
  if (!dialog || !box || !feedback) return;
  if (term.length < 2) { feedback.textContent = 'Informe pelo menos 2 caracteres.'; return; }
  box.innerHTML = '<p class="sub">Buscando…</p>';
  feedback.textContent = '';
  dialog.querySelector('[data-merge-preview]').innerHTML = '';
  try {
    const results = await api('/api/customers/merge-candidates?' + new URLSearchParams({ search: term, exclude_id: primaryId }));
    if (!results.length) { box.innerHTML = '<p class="sub">Nenhum cliente encontrado.</p>'; return; }
    box.innerHTML = results.map((c, index) => `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin:6px 0;padding:7px;border:1px solid #d4dce1;border-radius:4px;background:#fff"><div><b>${esc(c.name)}</b> · ${esc(c.phone || '—')}${c.commercial_name ? ` · ${esc(c.commercial_name)}` : ''}<br><small class="sub">Código ${esc(c.customer_code ?? '—')} · ${Number(c.orders_count || 0)} pedido(s) · ${Number(c.credits_count || 0)} crédito(s)</small></div><button type="button" class="secondary" data-merge-pick="${index}">Selecionar</button></div>`).join('');
    box.querySelectorAll('[data-merge-pick]').forEach(button => {
      button.onclick = () => showMergePreview(dialog, primaryId, results[Number(button.dataset.mergePick)]);
    });
  } catch (error) { box.innerHTML = ''; feedback.textContent = error.message; }
}

function renderCustomers() {
  const create = window.panelAuth?.can('customers:create') ? '<button class="primary" type="button" onclick="customerForm()">Novo cliente</button>' : '';
  return `<div class="shell"><section class="card"><div class="toolbar products-heading"><h2>Clientes</h2></div><form id="customer-directory-search" class="toolbar customer-directory-search" onsubmit="event.preventDefault();loadCustomerDirectory(this,false)"><label class="field-label">Buscar cliente<input class="input" type="search" name="search" id="customer-search" maxlength="180" autocomplete="off" placeholder="Código, nome, WhatsApp, e-mail ou loja" oninput="clearCustomerDirectory(this.form)"></label><button class="secondary" type="submit">Buscar</button>${create}<button class="secondary" type="button" onclick="loadCustomerDirectory(this.form,true)">Ver todos</button></form><p class="sub product-count" id="customer-directory-count" role="status"></p><div id="customer-directory-results"></div></section></div>`;
}

function clearCustomerDirectory(form) {
  form._customerRequest = null;
  delete form.dataset.directoryMode;
  $('#customer-directory-count').textContent = '';
  $('#customer-directory-results').replaceChildren();
}

async function loadCustomerDirectory(form, all) {
  clearCustomerDirectory(form);
  const input = form.elements.search;
  if (all) input.value = '';
  const search = input.value.trim();
  const status = $('#customer-directory-count');
  if (!search && !all) { status.textContent = 'Digite um termo ou selecione Ver todos.'; input.focus(); return; }
  const request = {};
  form._customerRequest = request;
  form.dataset.directoryMode = all ? 'all' : 'search';
  const query = new URLSearchParams({search});
  if (window.panelAuth?.can('customers:update')) query.set('include_inactive','true');
  status.textContent = 'Buscando clientes…';
  try {
    const customers = await api(`/api/customers?${query}`);
    if (!form.isConnected || form._customerRequest !== request) return;
    status.textContent = `${customers.length.toLocaleString('pt-BR')} cliente(s) encontrado(s)`;
    if (customers.length) $('#customer-directory-results').innerHTML = table(['Código','Nome do cliente','Nome comercial / loja','WhatsApp','E-mail','Situação','Ações'],customerDirectoryRows(customers)).replace('<table class="table">','<table class="table" id="customer-directory-table">');
  } catch (error) { if (form.isConnected && form._customerRequest === request) status.textContent = error.message; }
}

function refreshCustomerDirectory() {
  const form = $('#customer-directory-search');
  if (!form) return render();
  if (form.dataset.directoryMode) return loadCustomerDirectory(form, form.dataset.directoryMode === 'all');
}

async function customerById(customerId, includeInactive = false) {
  const query = new URLSearchParams({customer_id: customerId, limit:'1'});
  if (includeInactive && window.panelAuth?.can('customers:update')) query.set('include_inactive','true');
  const customers = await api(`/api/customers?${query}`);
  return customers.find(item => String(item.id) === String(customerId));
}

async function editCustomerFromOperations(customerId, button) {
  const origin = button?.closest('.modal-back') || null;
  await customerForm(customerId, { sourceModal: origin });
}

async function customerForm(customerId = '', options = {}) {
  let customer = null;
  if (customerId) {
    customer = await customerById(customerId, true);
    if (!customer) { showToast('Cliente n\u00e3o encontrado. Atualize a lista e tente novamente.'); return; }
  }
  const value = key => esc(customer?.[key] || '');
  const body = `<p class="sub">O código numérico é gerado ao salvar. Nome e WhatsApp iniciam o pré-cadastro; os outros dados podem ser preenchidos agora ou depois.</p><form class="registry-form" onsubmit="saveCustomer(event,'${customerId}')">${customerId ? `<label class="field-label">Código do cliente<input class="input" value="${value('customer_code')}" readonly></label>` : ''}<label class="field-label">Nome do cliente<input class="input" name="name" maxlength="180" autocomplete="name" value="${value('name')}" placeholder="Nome informado pelo cliente" required></label><label class="field-label">WhatsApp com DDD<input class="input" name="phone" type="tel" inputmode="tel" autocomplete="tel" maxlength="30" placeholder="(11) 99999-9999" value="${value('phone')}" required></label><label class="field-label">Nome comercial / loja (opcional)<input class="input" name="commercial_name" maxlength="180" autocomplete="organization" value="${value('commercial_name')}" placeholder="Nome pelo qual a loja é conhecida"></label><label class="field-label">E-mail (opcional)<input class="input" name="email" type="email" maxlength="254" autocomplete="email" value="${value('email')}" placeholder="cliente@exemplo.com"></label><label class="field-label">Endereço (opcional)<textarea class="input" name="address" maxlength="500" autocomplete="street-address" placeholder="Rua, número, bairro, cidade e CEP">${value('address')}</textarea></label><label class="field-label">Informações adicionais (opcional)<textarea class="input" name="notes" maxlength="1000" placeholder="Preferências ou observações úteis ao atendimento">${value('notes')}</textarea></label><p id="customer-save-error" role="alert" hidden></p><p><button class="primary">${customerId ? 'Salvar alterações' : 'Cadastrar cliente'}</button></p></form>`;
  modal(customerId ? 'Editar cliente' : 'Cadastrar cliente', body);
  if (options && options.sourceModal) {
    const form = document.querySelector('.modal-back:last-child form.registry-form');
    if (form) form._customerSourceModal = options.sourceModal;
  }
}

async function saveCustomer(event, customerId = '') {
  event.preventDefault();
  const target = event.target;
  if (target._customerSaving) return;
  const sourceModal = target._customerSourceModal || null;
  const form = new FormData(target);
  const data = { name: form.get('name'), phone: form.get('phone'), commercial_name: form.get('commercial_name'), email: form.get('email'), address: form.get('address'), notes: form.get('notes') };
  target._customerSaving = true;
  const button = target.querySelector('button[type="submit"],button:not([type])');
  if (button) button.disabled = true;
  try {
    await api(customerId ? `/api/customers/${customerId}` : '/api/customers', {
      method: customerId ? 'PUT' : 'POST',
      body: JSON.stringify(data)
    });
    target.closest('.modal-back')?.remove();
    if (customerId && sourceModal?.isConnected) {
      sourceModal.remove();
      await openCustomerOperations(customerId);
    }
    showToast(customerId ? 'Cadastro atualizado; os próximos pedidos usarão estes dados.' : 'Cliente cadastrado');
    refreshCustomerDirectory();
  } catch (error) {
    target._customerSaving = false;
    if (button && target.isConnected) button.disabled = false;
    const detail = customerId ? error.message : `N\u00e3o foi poss\u00edvel confirmar o cadastro. Confira a lista antes de tentar novamente. ${error.message || ''}`;
    const message = target.querySelector('#customer-save-error');
    if (message) { message.textContent = detail; message.hidden = false; }
    showToast(detail);
  }
}

function customerLifecycleForm(customerId, action) {
  const labels = { block: 'Bloquear cliente', archive: 'Arquivar cliente', reactivate: 'Reativar cliente' };
  if (!labels[action]) return;
  const explanation = action === 'archive'
    ? 'O cadastro deixa de aparecer no atendimento, mas pedidos, trocas e histórico são preservados. É possível reativar depois.'
    : action === 'block'
      ? 'O cliente não poderá iniciar novos pedidos enquanto estiver bloqueado. O histórico será preservado.'
      : 'O mesmo código e histórico voltarão a ficar disponíveis no atendimento.';
  modal(labels[action], `<p class="sub">${explanation}</p><form onsubmit="submitCustomerLifecycle(event,'${esc(customerId)}','${action}')"><label class="field-label">Motivo (opcional)<textarea class="input" name="reason" maxlength="500" placeholder="Registre um motivo, se necessário"></textarea></label><p><button class="primary">Confirmar ${esc(labels[action].toLowerCase())}</button></p></form>`);
}

async function submitCustomerLifecycle(event, customerId, action) {
  event.preventDefault();
  const target = event.target;
  if (target._customerLifecycleSaving) return;
  const reason = new FormData(target).get('reason');
  const button = target.querySelector('button[type="submit"],button:not([type])');
  target._customerLifecycleSaving = true;
  if (button) button.disabled = true;
  try {
    await api(`/api/customers/${encodeURIComponent(customerId)}/lifecycle`, {
      method: 'PATCH', body: JSON.stringify({ action, reason })
    });
    event.target.closest('.modal-back')?.remove();
    showToast('Situação do cliente atualizada; histórico preservado');
    refreshCustomerDirectory();
  } catch (error) { target._customerLifecycleSaving = false; if (button && target.isConnected) button.disabled = false; showToast(error.message); }
}

let shoppingFilters = { search: '', category_id: '', supplier_id: '', sort_by: 'category', below_minimum: true };
let shoppingOffset = 0;
let shoppingGenerationCategoryIds = null;
const SHOPPING_PAGE_SIZE = 100;

function renderShoppingCategoryNode(category, parentById, mode) {
  const depth = Math.min(8, Math.max(0, Number(category.depth) || 0));
  const parent = parentById.get(String(category.parent_id || ''));
  const parentText = parent ? parent.name : '';
  const branch = depth === 0
    ? '<span class="shopping-tree-root" aria-hidden="true"></span>'
    : '<span class="shopping-tree-branch" aria-hidden="true">↳</span>';
  const identity = `<span class="shopping-tree-identity">${branch}<span class="shopping-tree-copy"><b>${esc(category.name)}</b>${parentText ? `<small>${esc(parentText)}</small>` : ''}</span></span>`;

  if (mode === 'generation') {
    return `<label class="shopping-generation-row" style="--tree-depth:${depth}"><input type="checkbox" data-generation-category value="${esc(category.id)}" checked>${identity}</label>`;
  }

  const inherited = category.monitor_stock_effective && !category.monitor_stock;
  const status = category.monitor_stock
    ? 'Monitoramento próprio · inclui subcategorias'
    : inherited
      ? 'Incluída pela categoria superior'
      : 'Fora do monitoramento';
  const minimum = category.minimum_stock_default == null ? '' : esc(Math.round(Number(category.minimum_stock_default)));
  return `<div class="shopping-config-row" data-shopping-category data-category-id="${esc(category.id)}" data-original-monitor="${Boolean(category.monitor_stock)}" data-original-minimum="${minimum}" data-search="${esc(`${category.name} ${category.path || ''}`)}" style="--tree-depth:${depth}"><div class="shopping-config-node"><label class="shopping-config-choice"><input type="checkbox" data-category-monitor aria-label="Monitorar ${esc(category.name)}" ${category.monitor_stock ? 'checked' : ''}></label>${identity}<span class="shopping-monitor-state ${category.monitor_stock_effective ? 'is-monitored' : ''}">${status}</span></div><label class="field-label shopping-category-minimum" style="margin:0">Mínimo da categoria<input class="input" data-category-minimum type="number" data-compact-number min="0" step="1" inputmode="numeric" value="${minimum}" placeholder="—" title="Vazio herda o mínimo da categoria superior, quando houver" aria-label="Estoque mínimo padrão para ${esc(category.name)}"></label></div>`;
}

function renderShoppingGenerationNode(category, childrenById, depth = 0, inherited = false, parentName = '') {
  const id = String(category.id);
  const children = childrenById.get(id) || [];
  const title = esc(category.name);
  const inclusion = inherited
    ? 'Incluída pela categoria superior'
    : depth === 0 ? 'Categoria principal' : `Subcategoria de ${esc(parentName)}`;
  const checkbox = `<input type="checkbox" data-generation-category value="${esc(id)}" ${inherited ? 'checked disabled' : 'checked'} aria-label="Incluir ${title}" onchange="updateShoppingGenerationSelection(this)">`;
  const toggle = children.length
    ? `<div class="shopping-generation-row-tools"><span class="shopping-generation-kind" data-generation-kind>${inclusion}</span><button class="shopping-generation-toggle" type="button" aria-expanded="false" aria-label="Mostrar subcategorias de ${title}" onclick="toggleShoppingGenerationGroup(this)"><span aria-hidden="true">›</span> ${children.length} subcategoria(s)</button></div>`
    : `<span class="shopping-generation-kind" data-generation-kind>${inclusion}</span>`;
  const childRows = children.map(child => renderShoppingGenerationNode(child, childrenById, depth + 1, inherited || Boolean(category._generationSelected), category.name)).join('');
  return `<div class="shopping-generation-node" data-generation-node data-generation-id="${esc(id)}" data-generation-search="${esc(`${category.name} ${category.path || ''}`)}" style="--generation-depth:${depth}"><div class="shopping-generation-row${depth === 0 ? ' is-root' : ''}"><label class="shopping-generation-choice">${checkbox}<span class="shopping-generation-name">${title}</span></label>${toggle}</div>${childRows ? `<div class="shopping-generation-children" hidden>${childRows}</div>` : ''}</div>`;
}

function renderShoppingGenerationGroups(categories) {
  const categoryIds = new Set(categories.map(category => String(category.id)));
  const childrenById = new Map();
  for (const category of categories) {
    const parentId = String(category.parent_id || '');
    if (!categoryIds.has(parentId)) continue;
    if (!childrenById.has(parentId)) childrenById.set(parentId, []);
    childrenById.get(parentId).push(category);
  }
  const roots = categories.filter(category => !categoryIds.has(String(category.parent_id || '')));
  return roots.map(category => {
    const branch = renderShoppingGenerationNode({ ...category, _generationSelected: true }, childrenById);
    return `<section class="shopping-generation-group" data-generation-group>${branch}</section>`;
  }).join('');
}

function refreshShoppingGenerationSummary(form) {
  if (!form) return;
  const inputs = Array.from(form.querySelectorAll('[data-generation-category]'));
  const selected = inputs.filter(input => input.checked && !input.disabled);
  const selectedIds = new Set(selected.map(input => String(input.value)));
  const nodes = Array.from(form.querySelectorAll('[data-generation-node]'));
  const included = nodes.filter(node => {
    let current = node;
    while (current) {
      const input = current.querySelector(':scope > .shopping-generation-row [data-generation-category]');
      if (input?.checked && !input.disabled && selectedIds.has(String(input.value))) return true;
      current = current.parentElement?.closest('[data-generation-node]') || null;
    }
    return false;
  }).length;
  const summary = selected.length
    ? `${selected.length} escolha(s) · ${included} categoria(s) incluída(s)`
    : 'Nenhuma categoria selecionada';
  form.querySelectorAll('[data-generation-summary]').forEach(element => { element.textContent = summary; });
}

function updateShoppingGenerationSelection(input) {
  const node = input?.closest('[data-generation-node]');
  const form = input?.closest('.modal');
  if (!node || !form) return;
  node.querySelectorAll('[data-generation-category]').forEach(descendant => {
    if (descendant === input) return;
    descendant.checked = Boolean(input.checked);
    descendant.disabled = Boolean(input.checked);
  });
  form.querySelectorAll('[data-generation-node]').forEach(categoryNode => {
    const categoryInput = categoryNode.querySelector(':scope > .shopping-generation-row [data-generation-category]');
    const kind = categoryNode.querySelector(':scope > .shopping-generation-row [data-generation-kind]');
    if (!categoryInput || !kind) return;
    const depth = Number.parseInt(categoryNode.style.getPropertyValue('--generation-depth') || '0', 10) || 0;
    kind.textContent = categoryInput.disabled
      ? 'Incluída pela categoria superior'
      : depth === 0 ? 'Categoria principal' : 'Subcategoria';
  });
  form.querySelectorAll('[data-generation-node]').forEach(parentNode => {
    const parentInput = parentNode.querySelector(':scope > .shopping-generation-row [data-generation-category]');
    if (!parentInput || parentInput.disabled) return;
    const hasSelectionBelow = Array.from(parentNode.querySelectorAll('[data-generation-category]'))
      .some(descendant => descendant !== parentInput && descendant.checked && !descendant.disabled);
    parentInput.indeterminate = !parentInput.checked && hasSelectionBelow;
  });
  refreshShoppingGenerationSummary(form);
}

function setShoppingGenerationSelection(selectAll, button) {
  const form = button?.closest('.modal');
  if (!form) return;
  const roots = Array.from(form.querySelectorAll('.shopping-generation-group > .shopping-generation-node > .shopping-generation-row [data-generation-category]'));
  roots.forEach(input => {
    input.checked = Boolean(selectAll);
    input.indeterminate = false;
    input.disabled = false;
    updateShoppingGenerationSelection(input);
  });
  refreshShoppingGenerationSummary(form);
}

function toggleShoppingGenerationGroup(button) {
  const node = button?.closest('[data-generation-node]');
  const children = node?.querySelector(':scope > .shopping-generation-children');
  if (!children) return;
  const expanded = button.getAttribute('aria-expanded') === 'true';
  children.hidden = expanded;
  button.setAttribute('aria-expanded', String(!expanded));
  button.setAttribute('aria-label', `${expanded ? 'Mostrar' : 'Recolher'} subcategorias de ${node.querySelector(':scope > .shopping-generation-row [data-generation-category]')?.getAttribute('aria-label')?.replace(/^Incluir /, '') || 'categoria'}`);
}

function filterShoppingGenerationCategories(value, input) {
  const form = input?.closest('.modal');
  if (!form) return;
  const term = String(value || '').trim().toLocaleLowerCase('pt-BR');
  const nodes = Array.from(form.querySelectorAll('[data-generation-node]'));
  const visible = new Set();
  if (!term) {
    nodes.forEach(node => visible.add(String(node.dataset.generationId)));
  } else {
    for (const node of nodes) {
      if (!String(node.dataset.generationSearch || '').toLocaleLowerCase('pt-BR').includes(term)) continue;
      let current = node;
      while (current) {
        visible.add(String(current.dataset.generationId));
        current = current.parentElement?.closest('[data-generation-node]') || null;
      }
    }
  }
  nodes.forEach(node => { node.hidden = !visible.has(String(node.dataset.generationId)); });
  for (const node of nodes) {
    const children = node.querySelector(':scope > .shopping-generation-children');
    const toggle = node.querySelector(':scope > .shopping-generation-row .shopping-generation-toggle');
    if (!children || !toggle) continue;
    const hasVisibleChild = Array.from(children.querySelectorAll('[data-generation-node]'))
      .some(child => !child.hidden);
    if (term && hasVisibleChild) {
      children.hidden = false;
      toggle.setAttribute('aria-expanded', 'true');
      node.dataset.searchExpanded = 'true';
    } else if (!term && node.dataset.searchExpanded === 'true') {
      children.hidden = true;
      toggle.setAttribute('aria-expanded', 'false');
      delete node.dataset.searchExpanded;
    }
  }
  const empty = form.querySelector('[data-generation-empty]');
  if (empty) empty.hidden = Boolean(visible.size);
}

async function configureShoppingList() {
  try {
    const [catalog, runtime] = await Promise.all([
      api('/api/catalog'),
      state.runtime ? Promise.resolve(state.runtime) : api('/api/runtime')
    ]);
    state.catalog = catalog;
    state.runtime = runtime;
    if (runtime.catalog_backend === 'operational') {
      showToast('Configuração de monitoramento ainda não está habilitada no catálogo operacional');
      return;
    }
    const categories = (catalog.categories || []).filter(category => category.active !== false);
    const parentById = new Map((catalog.categories || []).map(category => [String(category.id), category]));
    const rows = categories.map(category => renderShoppingCategoryNode(category, parentById, 'config')).join('');
    const body = `<input class="input" type="search" placeholder="Filtrar categorias..." oninput="filterShoppingConfig(this.value,this)" style="width:100%;margin:0 0 8px"><div class="shopping-config-list" style="max-height:55vh;overflow:auto;border-top:1px solid #e2e7ed">${rows || '<p class="empty">Nenhuma categoria ativa cadastrada</p>'}</div><p><button class="primary" onclick="saveShoppingListConfig(event)">Salvar</button></p>`;
    modal('Configurar lista de compras', body);
  } catch (error) {
    showToast(error.message);
  }
}

function filterShoppingConfig(value, input) {
  const modal = input?.closest('.modal');
  if (!modal) return;
  const term = String(value || '').trim().toLocaleLowerCase('pt-BR');
  modal.querySelectorAll('.shopping-config-row').forEach(row => {
    row.hidden = Boolean(term) && !String(row.dataset.search || '').toLocaleLowerCase('pt-BR').includes(term);
  });
}

async function saveShoppingListConfig(event) {
  const form = event.target.closest('.modal');
  if (!form || form._shoppingConfigSaving) return;
  const rows = Array.from(form.querySelectorAll('[data-shopping-category]'));
  const categories = [];
  for (const row of rows) {
    const monitor = row.querySelector('[data-category-monitor]');
    const minimumInput = row.querySelector('[data-category-minimum]');
    const rawMinimum = String(minimumInput?.value ?? '').trim();
    const minimum = rawMinimum === '' ? null : Number(rawMinimum);
    if (minimum !== null && (!Number.isInteger(minimum) || minimum < 0)) {
      showToast('Informe um estoque mínimo inteiro ou deixe o campo em branco');
      minimumInput?.focus();
      return;
    }
    const originalMinimum = row.dataset.originalMinimum === '' ? null : Number(row.dataset.originalMinimum);
    const nextMonitor = Boolean(monitor?.checked);
    if (nextMonitor !== (row.dataset.originalMonitor === 'true') || minimum !== originalMinimum) {
      categories.push({
        category_id: row.dataset.categoryId,
        monitor_stock: nextMonitor,
        minimum_stock_default: minimum
      });
    }
  }
  if (!categories.length) {
    event.target.closest('.modal-back')?.remove();
    showToast('Nenhuma alteração na lista de compras');
    return;
  }
  const button = event.target.closest('button');
  form._shoppingConfigSaving = true;
  if (button) button.disabled = true;
  let result;
  try {
    result = await api('/api/shopping-list/config', {
      method: 'PUT',
      body: JSON.stringify({ categories })
    });
  } catch (error) {
    form._shoppingConfigSaving = false;
    if (button && form.isConnected) button.disabled = false;
    showToast(error.message);
    return;
  }
  event.target.closest('.modal-back')?.remove();
  showToast(`Configura\u00e7\u00e3o salva: ${result.updated_count} categoria(s) atualizada(s)`);
  shoppingOffset = 0;
  try { await render(); }
  catch (error) { showToast('Configura\u00e7\u00e3o salva. N\u00e3o foi poss\u00edvel atualizar a tela.'); }
}

function shoppingScopeCategories(catalog) {
  return (catalog.categories || []).filter(window.shoppingCategoryInScope);
}

async function openShoppingListGeneration() {
  try {
    const [catalog, suppliers] = await Promise.all([
      api('/api/catalog'),
      api('/api/suppliers')
    ]);
    state.catalog = catalog;
    const categories = shoppingScopeCategories(catalog);
    if (!categories.length) {
      showToast('Configure ao menos uma categoria para monitorar antes de gerar a lista');
      return;
    }
    const rows = renderShoppingGenerationGroups(categories);
    const supplierOptions = suppliers.map(supplier => `<option value="${esc(supplier.id)}">${esc(supplier.name)}</option>`).join('');
    const body = `<div class="shopping-generation-intro"><div><strong>Escolha o que deve entrar</strong><span>Marcar uma categoria principal inclui suas subcategorias. O fornecedor filtra os produtos. Esta seleção vale somente para a geração atual.</span></div><strong class="shopping-generation-summary" data-generation-summary></strong></div><div class="shopping-generation-filters"><label class="field-label">Fornecedor<select class="input" name="supplier_id"><option value="">Todos os fornecedores</option>${supplierOptions}</select></label></div><div class="shopping-generation-tools"><label class="shopping-generation-search"><span>Localizar categoria</span><input class="input" type="search" placeholder="Digite uma categoria" oninput="filterShoppingGenerationCategories(this.value,this)"></label><div><button class="secondary" type="button" onclick="setShoppingGenerationSelection(true,this)">Marcar todas</button><button class="secondary" type="button" onclick="setShoppingGenerationSelection(false,this)">Limpar</button></div></div><div class="shopping-config-list shopping-generation-list"><div class="shopping-generation-groups">${rows || '<p class="empty">Nenhuma categoria monitorada ativa</p>'}</div><p class="shopping-generation-empty" data-generation-empty hidden>Nenhuma categoria encontrada. Ajuste a busca.</p></div><div class="shopping-generation-footer"><span data-generation-summary></span><button class="primary" type="button" onclick="generateShoppingList(event)">Gerar lista</button></div>`;
    modal('Categorias desta lista de compras', body);
    refreshShoppingGenerationSummary(document.querySelector('.modal-back:last-child .modal'));
  } catch (error) {
    showToast(error.message);
  }
}

async function generateShoppingList(event) {
  const form = event.target.closest('.modal');
  const selected = Array.from(form?.querySelectorAll('[data-generation-category]') || [])
    .filter(input => input.checked && !input.disabled)
    .map(input => String(input.value || '').trim())
    .filter(Boolean);
  if (!selected.length) {
    showToast('Selecione ao menos uma categoria monitorada');
    return;
  }
  shoppingGenerationCategoryIds = [...new Set(selected)];
  const supplierSelect = typeof form?.querySelector === 'function' ? form.querySelector('[name="supplier_id"]') : null;
  const supplierId = String(supplierSelect?.value || '').trim();
  shoppingFilters = { search: '', category_id: '', below_minimum: true, supplier_id: supplierId, sort_by: 'category' };
  shoppingOffset = 0;
  event.target.closest('.modal-back')?.remove();
  try {
    await render();
  } catch (error) {
    showToast(error.message);
  }
}

async function viewShoppingListCurrent() {
  shoppingGenerationCategoryIds = null;
  const allFilters = { search: '', category_id: '', supplier_id: '', sort_by: 'category', below_minimum: true };
  try {
    $('#app').innerHTML = '<div class="shell"><section class="card compact-loading">Atualizando a lista de compras atual…</section></div>';
    shoppingFilters = allFilters;
    shoppingOffset = 0;
    await render();
  } catch (error) {
    showToast(error.message);
  }
}

async function renderShoppingList(filters = shoppingFilters, offset = shoppingOffset) {
  filters = { sort_by: 'category', ...filters, below_minimum: true };
  shoppingFilters = filters;
  shoppingOffset = offset;
  // UUID filters must be omitted when no option is selected. Sending an empty
  // supplier/category value makes FastAPI reject the request before the list
  // can be rendered.
  const requestFilters = { ...filters };
  if (!requestFilters.category_id) delete requestFilters.category_id;
  if (!requestFilters.supplier_id) delete requestFilters.supplier_id;
  if (requestFilters.stock_below == null || requestFilters.stock_below === '') delete requestFilters.stock_below;
  delete requestFilters.manufacturer_id;
  const query = new URLSearchParams({ ...requestFilters, limit: String(SHOPPING_PAGE_SIZE), offset: String(offset) });
  if (Array.isArray(shoppingGenerationCategoryIds)) {
    query.set('category_ids', shoppingGenerationCategoryIds.join(','));
  }
  const canViewExchanges = !window.panelAuth || window.panelAuth.can('returns:view');
  const exchangeQuery = new URLSearchParams({ limit: '1' });
  if (filters.supplier_id) exchangeQuery.set('supplier_id', filters.supplier_id);
  const [catalog, result, suppliers, exchanges, manual, overrides] = await Promise.all([
    api('/api/catalog'),
    api(`/api/shopping-list?${query}`, { cache: 'no-store' }),
    api('/api/suppliers'),
    canViewExchanges ? api(`/api/supplier-exchange-queue?${exchangeQuery}`).catch(() => null) : Promise.resolve(null),
    shoppingApi('/api/shopping-list/manual-items', { cache: 'no-store' }).catch(() => []),
    shoppingApi('/api/shopping-list/quantity-overrides', { cache: 'no-store' }).catch(() => ({}))
  ]);
  const canConfigure = window.panelAuth ? window.panelAuth.can('inventory:shopping.manage') : true;
  const canEditStock = window.panelAuth ? window.panelAuth.can('inventory:stock.manage') : true;
  const canInspectProducts = window.panelAuth ? ['inventory:products.view','inventory:products.manage','inventory:stock.manage','inventory:inventory.manage'].some(permission => window.panelAuth.can(permission)) : true;
  state.catalog = catalog;
  const categories = shoppingScopeCategories(catalog);
  const categoryOptions = categories.map(category => `<option value="${esc(category.id)}" ${String(filters.category_id || '') === String(category.id) ? 'selected' : ''}>${esc(category.path || category.name)}</option>`).join('');
  const generatedCategories = Array.isArray(shoppingGenerationCategoryIds)
    ? categories.filter(category => shoppingGenerationCategoryIds.includes(String(category.id)))
    : categories;
  const generationScope = Array.isArray(shoppingGenerationCategoryIds)
    ? generatedCategories.map(category => category.path || category.name).join(', ')
    : 'Todas as categorias monitoradas';
  const rows = result.items.map(item => {
    const counted = Boolean(item.stock_counted_at);
    const partialCount = item.stock_source === 'physical_inventory_partial';
    const stock = canEditStock
      ? `<input class="input" type="number" data-compact-number min="0" step="1" inputmode="numeric" data-stock-quantity value="${counted ? esc(Math.round(Number(item.stock_quantity))) : ''}" placeholder="—" aria-label="Estoque real de ${esc(item.name)}" title="Informe a quantidade real contada; use zero se não houver peças">`
      : counted ? esc(Math.round(Number(item.stock_quantity))) : 'Não contado';
    const reserved = item.reserved_quantity == null ? '—' : Number(item.reserved_quantity).toLocaleString('pt-BR');
    const available = counted && item.available_quantity != null ? Number(item.available_quantity).toLocaleString('pt-BR') : '—';
    const itemMinimum = Number(item.minimum_stock) > 0 ? Number(item.minimum_stock) : '';
    const effectiveMinimum = Number(item.effective_minimum_stock);
    const inherited = !itemMinimum && effectiveMinimum > 0 && effectiveMinimum === Number(item.category_minimum_stock);
    const minimumHint = effectiveMinimum > 0 && effectiveMinimum !== itemMinimum
      ? `<small class="sub">${inherited ? 'Da categoria' : 'Em uso'}: ${effectiveMinimum.toLocaleString('pt-BR')}</small>`
      : '';
    const minimumInput = canEditStock
      ? `<input class="input" type="number" data-compact-number min="0" step="1" inputmode="numeric" data-item-minimum value="${itemMinimum}" placeholder="—" aria-label="Mínimo individual de ${esc(item.name)}" title="Deixe vazio para usar o mínimo da categoria">`
      : (itemMinimum ? itemMinimum.toLocaleString('pt-BR') : minimumHint ? '' : '—');
    const partialHint = partialCount
      ? `<br><small class="sub">Conferência em andamento${item.physical_inventory_session_code ? ` · ${esc(item.physical_inventory_session_code)}` : ''}</small>`
      : '';
    const status = item.stock_status === 'controlled_by_source'
      ? '<span class="sub">Saldo não contado</span>'
      : item.stock_status === 'not_counted'
        ? `<span class="sub">Não contado${item.source_managed ? ' · planilha não informa saldo' : ''}</span>`
      : item.stock_status === 'below_minimum'
        ? `<span class="availability is-unavailable">Abaixo do mínimo</span>${partialHint}`
        : item.stock_status === 'minimum_not_set'
          ? '<span class="sub">Mínimo não configurado</span>'
          : `<span class="availability is-available">Dentro do mínimo</span>${partialHint}`;
    const ajustado = overrides && Object.prototype.hasOwnProperty.call(overrides, item.id) ? Number(overrides[item.id]) : null;
    const sugerido = item.quantity_to_buy > 0 ? Math.round(Number(item.quantity_to_buy)) : '';
    const comprar = ajustado !== null && ajustado > 0 ? ajustado : sugerido;
    const purchase = canEditStock
      ? `<input class="input shopping-qty" type="number" data-compact-number min="1" max="1000000" step="1" inputmode="numeric" data-shopping-qty data-original-override="${ajustado ?? ''}" value="${comprar || ''}" placeholder="—" aria-label="Quantidade a comprar de ${esc(item.name)}">`
      : (comprar ? Number(comprar).toLocaleString('pt-BR') : '—');
    const supplierNames = (item.suppliers || []).map(supplier => esc(supplier.name)).filter(Boolean);
    const vendorNames = supplierNames.length
      ? `<span class="shopping-supplier-list">${supplierNames.join(' · ')}</span>`
      : '<span class="sub shopping-no-supplier">Sem fornecedor vinculado</span>';
    const productName = canInspectProducts
      ? `<button class="text-button product-name-link shopping-product-name" type="button" onclick="openProductFicha('${esc(item.id)}')">${esc(item.name)}</button>`
      : `<span class="shopping-product-name">${esc(item.name)}</span>`;
    const productCode = item.product_code || item.sku || item.barcode || '';
    const selectedSupplier = (item.suppliers || []).find(supplier => String(supplier.id) === String(filters.supplier_id || ''))
      || (item.suppliers || []).find(supplier => supplier.is_primary) || (item.suppliers || [])[0];
    const supplierCode = selectedSupplier?.supplier_sku && String(selectedSupplier.supplier_sku) !== String(productCode)
      ? `<small class="shopping-supplier-code">Fornecedor: ${esc(selectedSupplier.supplier_sku)}</small>` : '';
    return `<tr data-shopping-product-id="${esc(item.id)}" data-stock-version="${esc(item.updated_at || '')}"><td>${esc(item.category_path)}</td><td>${productName}</td><td class="shopping-product-code">${productCode ? esc(productCode) : '—'}${supplierCode}</td><td>${vendorNames}</td><td class="shopping-number-cell">${stock}</td><td data-shopping-reserved>${reserved}</td><td data-shopping-available>${available}</td><td class="shopping-number-cell">${minimumInput}${minimumInput && minimumHint ? '<br>' : ''}${minimumHint}</td><td class="shopping-number-cell">${purchase}</td><td>${status}</td></tr>`;
  }).join('');
  const pages = pageSelect(result.total, SHOPPING_PAGE_SIZE, offset, 'changeShoppingPage(this.selectedIndex - Number(this.dataset.page))');
  const emptyHint = result.total === 0
    ? '<p class="sync-status">Nenhum item monitorado está abaixo do mínimo nos filtros selecionados. Para conferir itens sem saldo contado ou ajustar mínimos, use “Configurar itens” e “Produtos”.</p>'
    : '';
  const supplierOptions = suppliers.map(item => `<option value="${esc(item.id)}" ${String(filters.supplier_id || '') === String(item.id) ? 'selected' : ''}>${esc(item.name)}</option>`).join('');
  const printScope = [filters.supplier_id ? suppliers.find(item => String(item.id) === String(filters.supplier_id))?.name : ''].filter(Boolean).join(' · ');
  const printTitle = [Array.isArray(shoppingGenerationCategoryIds) ? generationScope : 'Categorias monitoradas', printScope].filter(Boolean).join(' · ');
  const exchangeButton = canViewExchanges && (state.view !== 'management' || filters.supplier_id)
    ? `<button class="secondary" type="button" onclick="openShoppingSupplierExchanges()">${state.view === 'management' ? 'Trocas deste fornecedor' : 'Lista de trocas'}</button>` : '';
  const editorButtons = canEditStock
    ? `<button class="secondary" type="button" onclick="openShoppingAddItem()">Incluir</button><button class="secondary" type="button" onclick="openShoppingBulkMinimum()">Editar mínimos</button>`
    : '';
  const configureButton = `${exchangeButton}${editorButtons}${canConfigure ? '<button class="secondary" type="button" onclick="configureShoppingList()">Configurar</button>' : ''}`;
  const exchangeScope = filters.supplier_id ? ` do fornecedor ${esc(suppliers.find(item => String(item.id) === String(filters.supplier_id))?.name || '')}` : '';
  const totalToOrder = Number(result.total_to_buy || 0).toLocaleString('pt-BR');
  const openExchanges = exchanges ? Number(exchanges.summary?.open_quantity || 0).toLocaleString('pt-BR') + ' un.' : 'Indisponível';
  const exchangeDescription = 'Trocas em aberto' + exchangeScope +
    (filters.category_id ? ' em todas as categorias' : '') + '. Não entram no total a repor.';
  const totals = `<button type="button" class="secondary shopping-totals-toggle" aria-label="Resumo das quantidades" aria-expanded="false" aria-controls="shopping-totals" onclick="toggleShoppingTotals(this)">
    <svg aria-hidden="true" focusable="false" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M2 12s3.7-7 10-7 10 7 10 7-3.7 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>Resumo</button>
    <span id="shopping-totals" hidden><span title="Comprar para repor o mínimo nos filtros atuais">A repor: <b>${totalToOrder} un.</b></span>${canViewExchanges ? `<span title="${exchangeDescription}">Trocas em aberto${filters.category_id ? ' (todas as categorias)' : ''}: <b>${openExchanges}</b></span>` : ''}</span>`;
  const fornecedorAtual = suppliers.find(item => String(item.id) === String(filters.supplier_id || ''));
  const itensManuais = Array.isArray(manual)
    ? manual.filter(item => !filters.supplier_id || String(item.supplier_id) === String(filters.supplier_id))
    : [];
  const saveChanges = canEditStock && (result.items.length || itensManuais.length)
    ? '<button type="button" class="primary" data-save-shopping-changes onclick="saveShoppingChanges(this)" disabled>Salvar alterações</button>' : '';
  const manualSection = itensManuais.length
    ? `<section class="shopping-manual-list"><h3>Itens adicionados${fornecedorAtual ? ' · ' + esc(fornecedorAtual.name) : ''}</h3>${table(['Fornecedor','Produto','Código','Quantidade a comprar','Observação','Ação'], itensManuais.map(item => `<tr data-shopping-manual-id="${esc(item.id)}" data-stock-version="${esc(item.updated_at || '')}"><td>${esc(item.supplier_name)}</td><td>${esc(item.product_name)}</td><td>${esc(item.product_code || '—')}</td><td><input class="input shopping-qty" type="number" data-compact-number min="1" max="1000000" step="1" inputmode="numeric" data-manual-qty ${canEditStock ? '' : 'readonly'} value="${esc(item.quantity_to_buy)}" placeholder="—" aria-label="Quantidade de ${esc(item.product_name)}"></td><td>${esc(item.notes || '—')}</td><td><button class="secondary small-button" type="button" onclick="removeShoppingManualItem('${esc(item.id)}')">Remover</button></td></tr>`).join(''))}</section>`
    : '';
  return `<div class="shell shopping-shell"><section class="card shopping-page" oninput="updateShoppingSaveButton(this)"><div class="shopping-sap-toolbar"><h2>Lista de compras</h2><div class="shopping-actionbar">${saveChanges}${configureButton}<button class="primary" type="button" onclick="openShoppingListGeneration()">Gerar lista</button><button class="secondary" type="button" onclick="openShoppingListPrintOptions()">Imprimir</button>${totals}</div></div><p data-shopping-save-status role="status" hidden></p><div class="shopping-print-heading"><h2>Lista de compra</h2><p>${esc(printTitle)}</p></div><form class="order-filters shopping-filters" onsubmit="applyShoppingFilters(event)"><input class="input" name="search" placeholder="Item ou código" aria-label="Buscar por item, código, SKU ou código de barras" value="${esc(filters.search || '')}"><select class="input" name="category_id"><option value="">Categorias monitoradas</option>${categoryOptions}</select><select class="input" name="supplier_id"><option value="">Todos os fornecedores</option>${supplierOptions}</select><select class="input" name="sort_by" aria-label="Ordenar lista de compras"><option value="category" ${(filters.sort_by || 'category') === 'category' ? 'selected' : ''}>Categoria (A–Z)</option><option value="supplier" ${filters.sort_by === 'supplier' ? 'selected' : ''}>Fornecedor (A–Z)</option></select><label class="shopping-stock-below">Estoque abaixo de<input class="input" name="stock_below" type="number" data-compact-number min="0" max="1000000" step="1" inputmode="numeric" aria-label="Estoque físico abaixo de" placeholder="—" value="${esc(filters.stock_below ?? '')}"></label><div class="shopping-filter-actions"><button class="primary">Filtrar</button><button class="secondary" type="button" onclick="clearShoppingFilters()">Limpar</button></div></form>${result.total ? `<p class="sub product-count">${result.total.toLocaleString('pt-BR')} item(ns) abaixo do mínimo</p>` : ''}${emptyHint}${manualSection}${table(['Categoria','Produto','Código','Fornecedor','Estoque real','Reservado','Livre','Estoque mínimo','Reposição','Situação'], rows)}${pages}</section></div>`;
}

function toggleShoppingTotals(button) {
  const totals = document.getElementById(button.getAttribute('aria-controls'));
  totals.hidden = !totals.hidden;
  button.setAttribute('aria-expanded', String(!totals.hidden));
}

function openShoppingSupplierExchanges() {
  if (typeof workflowState !== 'undefined') {
    workflowState.supplierExchangeFilters = {
      supplier_id: shoppingFilters.supplier_id || '',
      category_id: shoppingFilters.category_id || '',
      sort_by: shoppingFilters.sort_by === 'supplier' ? 'supplier' : 'category'
    };
    workflowState.supplierExchangeOffset = 0;
  }
  setView('supplier-exchanges');
}

function openShoppingListPrintOptions() {
  modal('Imprimir lista de compras', `<p class="sub">A impressão respeita os filtros atuais, incluindo fornecedor e categorias escolhidas.</p><div class="print-choice-grid"><button class="primary" type="button" onclick="printShoppingList('a4')"><b>Folha A4</b><small>Lista detalhada para compra e conferência</small></button><button class="secondary" type="button" onclick="printShoppingList('receipt')"><b>Cupom 80 mm</b><small>Resumo compacto para balcão</small></button></div>`);
}

function printShoppingList(format = 'a4') {
  const mode = format === 'receipt' ? 'receipt' : 'a4';
  document.body.dataset.shoppingPrint = mode;
  document.querySelectorAll('.modal-back').forEach(item => item.remove());
  const clear = () => { delete document.body.dataset.shoppingPrint; };
  window.addEventListener('afterprint', clear, { once: true });
  window.setTimeout(() => window.print(), 0);
  window.setTimeout(clear, 5000);
}

const shoppingEditableFields = '[data-stock-quantity], [data-item-minimum], [data-shopping-qty], [data-manual-qty]';

function shoppingFieldChanged(input) {
  return input && !input.readOnly && (input.value !== input.defaultValue || input.validity.badInput);
}

function updateShoppingSaveButton(page) {
  const button = page.querySelector('[data-save-shopping-changes]');
  if (button) button.disabled = !!page.dataset.saving || !Array.from(page.querySelectorAll(shoppingEditableFields)).some(shoppingFieldChanged);
}

function shoppingSaveOperations(page) {
  const operations = [];
  for (const row of page.querySelectorAll('[data-shopping-product-id], [data-shopping-manual-id]')) {
    const changed = Array.from(row.querySelectorAll(shoppingEditableFields)).filter(shoppingFieldChanged);
    if (!changed.length) continue;
    const id = encodeURIComponent(row.dataset.shoppingProductId || row.dataset.shoppingManualId);
    const inventory = {};
    const inventoryFields = [];
    const version = row.dataset.stockVersion ? {expected_updated_at:row.dataset.stockVersion} : {};
    for (const field of changed) {
      const raw = field.value.trim();
      const number = raw ? Number(raw) : null;
      const required = field.matches('[data-stock-quantity], [data-manual-qty]');
      if (!field.validity.valid || (required && number === null) || (number !== null && !Number.isSafeInteger(number))) {
        field.focus();
        throw new Error('Confira o campo ' + field.getAttribute('aria-label') + '.');
      }
      if (field.hasAttribute('data-stock-quantity')) {
        inventory.stock_quantity = number;
        inventoryFields.push(field);
      } else if (field.hasAttribute('data-item-minimum')) {
        inventory.minimum_stock = number ?? 0;
        inventoryFields.push(field);
      } else if (field.hasAttribute('data-manual-qty')) {
        operations.push({row, fields:[field], url:'/api/shopping-list/manual-items/' + id, body:{quantity_to_buy:number, ...version}});
      } else {
        const original = field.dataset.originalOverride;
        operations.push({row, fields:[field], url:'/api/shopping-list/quantity-overrides/' + id,
          body:{quantity_to_buy:number, expected_quantity_to_buy:original ? Number(original) : null}});
      }
    }
    if (inventoryFields.length) {
      const url = 'stock_quantity' in inventory ? '/api/shopping-list/products/' + id + '/inventory' : '/api/inventory/products/' + id + '/minimum-stock';
      operations.push({row, fields:inventoryFields, url, body:{...inventory, ...version}});
    }
  }
  return operations;
}

async function saveShoppingChanges(button) {
  const page = button.closest('.shopping-page');
  if (!page || page.dataset.saving || (window.panelAuth && !window.panelAuth.can('inventory:stock.manage'))) return;
  const status = page.querySelector('[data-shopping-save-status]');
  const report = message => { status.hidden = !message; status.textContent = message; };
  let operations;
  try { operations = shoppingSaveOperations(page); } catch (error) { report(error.message); return; }
  if (!operations.length) return;
  for (const operation of operations) operation.values = operation.fields.map(field => field.value);
  page.dataset.saving = '1';
  updateShoppingSaveButton(page);
  report('Salvando alterações…');
  const failures = [];
  try {
    for (const operation of operations) {
      try {
        const result = await api(operation.url, {method:'PATCH', body:JSON.stringify(operation.body)});
        operation.fields.forEach((field, index) => {
          field.defaultValue = operation.values[index];
          if (field.hasAttribute('data-shopping-qty')) field.dataset.originalOverride = operation.body.quantity_to_buy ?? '';
        });
        if (result?.updated_at) operation.row.dataset.stockVersion = result.updated_at;
      } catch (error) {
        failures.push(operation.fields[0].getAttribute('aria-label') + ': ' + error.message);
      }
    }
    if (!page.isConnected) return;
    if (failures.length) {
      report('Pendências: ' + failures.join(' · '));
    } else if (Array.from(page.querySelectorAll(shoppingEditableFields)).some(shoppingFieldChanged)) {
      report('Alterações salvas. Há novas edições para salvar.');
    } else {
      page.inert = true;
      await render({preserveContent:true});
      showToast('Alterações salvas.');
    }
  } finally {
    delete page.dataset.saving;
    page.inert = false;
    updateShoppingSaveButton(page);
  }
}

function applyShoppingFilters(event) {
  event.preventDefault();
  const form = event.target;
  const data = Object.fromEntries(new FormData(form));
  data.below_minimum = true;
  shoppingFilters = data;
  shoppingOffset = 0;
  render().catch(error => showToast(error.message));
}

function clearShoppingFilters() {
  shoppingFilters = { search: '', category_id: '', supplier_id: '', sort_by: 'category', below_minimum: true };
  shoppingOffset = 0;
  render().catch(error => showToast(error.message));
}

function changeShoppingPage(delta) {
  const page = document.querySelector('.shopping-page');
  if (page && (page.dataset.saving || Array.from(page.querySelectorAll(shoppingEditableFields)).some(shoppingFieldChanged))) {
    page.querySelector('.list-page-select select').value = String(Math.floor(shoppingOffset / SHOPPING_PAGE_SIZE));
    showToast('Salve as alterações antes de mudar de página.');
    return;
  }
  shoppingOffset = Math.max(0, shoppingOffset + delta * SHOPPING_PAGE_SIZE);
  render().catch(error => showToast(error.message));
}

render();


const shoppingApi = (path, options = {}) => api(path, options);

// ---------------------------------------------------------------------------
// Editor da lista de compras: itens manuais e minimos em lote.
// ---------------------------------------------------------------------------
async function openShoppingAddItem() {
  const supplierId = String(shoppingFilters.supplier_id || '');
  try {
    const suppliers = await shoppingApi('/api/suppliers');
    if (!suppliers.length) { showToast("Cadastre um fornecedor antes de incluir um produto."); return; }
    const options = suppliers.map(item => `<option value="${esc(item.id)}" ${String(item.id) === supplierId ? 'selected' : ''}>${esc(item.name)}</option>`).join('');
    const body = `<div class="shopping-editor-form"><form class="order-filters" onsubmit="searchShoppingProducts(event)"><input class="input" name="search" oninput="shoppingSearchFilterChanged(this)" placeholder="Nome, código ou SKU do produto" required><select class="input" required aria-label="Fornecedor da compra" name="supplier_id" onchange="shoppingSearchFilterChanged(this)"><option value="">Selecione o fornecedor</option>${options}</select><button class="primary" type="submit">Buscar</button></form><div id="shoppingProductResults" class="shopping-product-results"><p class="sub">Escolha o fornecedor e busque um produto que ainda não consta na lista de compras.</p></div><form class="shopping-editor-save" onsubmit="saveShoppingManualItem(event)" hidden id="shoppingManualSave"><input type="hidden" name="supplier_id"><input type="hidden" name="product_id"><input type="hidden" name="product_name"><label class="field-label">Quantidade a comprar<input class="input" type="number" data-compact-number name="quantity_to_buy" min="1" max="1000000" step="1" inputmode="numeric" value="1" required></label><label class="field-label">Observação (opcional)<input class="input" name="notes" maxlength="500"></label><p class="sub" id="shoppingSelectedProduct"></p><p><button class="primary" type="submit">Incluir</button></p></form></div>`;
    modal('Incluir produto na lista de compras', body);
  } catch (error) { showToast(error.message); }
}

function shoppingSearchFilterChanged(input) {
  const root = input?.closest('.shopping-editor-form');
  if (!root) return;
  root._shoppingSearchSequence = (root._shoppingSearchSequence || 0) + 1;
  const form = root.querySelector('.shopping-editor-save');
  if (form) { form.hidden = true; form.elements.product_id.value = ''; form.elements.supplier_id.value = ''; }
  const results = root.querySelector('.shopping-product-results');
  if (results) results.textContent = '';
}

async function searchShoppingProducts(event) {
  event.preventDefault();
  const searchForm = event.target;
  const root = searchForm.closest('.shopping-editor-form');
  const dados = Object.fromEntries(new FormData(searchForm));
  const formulario = root?.querySelector('.shopping-editor-save');
  const resultados = root?.querySelector('.shopping-product-results');
  if (!root || !formulario || !resultados) return;
  const sequence = root._shoppingSearchSequence = (root._shoppingSearchSequence || 0) + 1;
  const isCurrent = () => root.isConnected && root._shoppingSearchSequence === sequence && searchForm.elements.search.value === dados.search && searchForm.elements.supplier_id.value === dados.supplier_id;
  formulario.hidden = true;
  formulario.elements.product_id.value = '';
  formulario.elements.supplier_id.value = '';
  resultados.innerHTML = '<p class="sub">Buscando...</p>';
  try {
    const query = new URLSearchParams({ search: dados.search.trim() });
    const resposta = await shoppingApi(`/api/shopping-list/inclusion-candidates?${query}`, { cache: 'no-store' });
    if (!isCurrent()) return;
    const itens = resposta.items || [];
    if (!itens.length) { resultados.innerHTML = '<p class="empty">Nenhum produto fora da lista corresponde à busca.</p>'; return; }
    formulario.elements.supplier_id.value = dados.supplier_id || '';
    resultados.innerHTML = `<div class="shopping-pick-list">${itens.map(item => `<button type="button" class="shopping-pick" onclick="pickShoppingProduct('${esc(item.id)}',this)"><b>${esc(item.name)}</b><small>${esc(item.product_code || item.sku || '')}${item.category_name ? ' - ' + esc(item.category_name) : ''}</small></button>`).join('')}</div>${resposta.more ? '<p class="sub">Mostrando 30 resultados. Refine a busca para localizar outro produto.</p>' : ''}`;
  } catch (error) { if (isCurrent()) resultados.innerHTML = `<p class="empty">${esc(error.message)}</p>`; }
}

function pickShoppingProduct(productId, button) {
  const root = button?.closest('.shopping-editor-form');
  const formulario = root?.querySelector('.shopping-editor-save');
  if (!formulario || !formulario.elements.supplier_id.value) return;
  formulario.querySelector('[name="product_id"]').value = productId;
  formulario.querySelector('[name="product_name"]').value = button.querySelector('b')?.textContent || '';
  const titulo = root.querySelector('#shoppingSelectedProduct');
  if (titulo) titulo.textContent = `Produto selecionado: ${button.querySelector('b')?.textContent || ''}`;
  formulario.hidden = false;
}

async function saveShoppingManualItem(event) {
  event.preventDefault();
  const form = event.target;
  if (form._savingShoppingManual) return;
  const dados = Object.fromEntries(new FormData(form));
  const quantidade = Number(dados.quantity_to_buy);
  if (!dados.product_id || !dados.supplier_id || !Number.isInteger(quantidade) || quantidade < 1) { showToast('Informe um produto e uma quantidade válidos'); return; }
  const botao = event.target.querySelector('button[type="submit"]');
  if (botao) botao.disabled = true;
  form._savingShoppingManual = true;
  try {
    await shoppingApi('/api/shopping-list/manual-items', {
      method: 'POST',
      body: JSON.stringify({ supplier_id: dados.supplier_id, product_id: dados.product_id, quantity_to_buy: quantidade, notes: dados.notes || null })
    });
  } catch (error) { form._savingShoppingManual = false; if (botao) botao.disabled = false; showToast(`N\u00e3o foi poss\u00edvel confirmar a inclus\u00e3o. Confira a lista antes de tentar novamente. ${error.message || ''}`); return; }
  event.target.closest('.modal-back')?.remove();
  showToast('Item adicionado \u00e0 lista de compras');
  try { await render(); }
  catch (error) { showToast('Item salvo. N\u00e3o foi poss\u00edvel atualizar a lista; recarregue a tela.'); }
}
async function removeShoppingManualItem(itemId) {
  try {
    await api(`/api/shopping-list/manual-items/${encodeURIComponent(itemId)}`, { method: 'DELETE' });
    showToast('Item removido da lista');
    await render();
  } catch (error) { showToast(error.message); }
}

async function openShoppingBulkMinimum() {
  try {
    const [catalog, suppliers] = await Promise.all([shoppingApi('/api/catalog'), shoppingApi('/api/suppliers')]);
    const categorias = (catalog.categories || []).filter(item => item.active !== false);
    const porId = new Map(categorias.map(item => [String(item.id), item]));
    const raizes = categorias.filter(item => !porId.has(String(item.parent_id || '')));
    function no(categoria, profundidade) {
      const filhos = categorias.filter(item => String(item.parent_id || '') === String(categoria.id));
      const filhoHtml = filhos.map(filho => no(filho, profundidade + 1)).join('');
      return `<div class="shopping-bulk-node" style="--depth:${profundidade}"><label class="shopping-bulk-row"><input type="checkbox" name="category_ids" value="${esc(categoria.id)}"><span>${esc(categoria.name)}</span>${filhos.length ? `<small>${filhos.length} sub</small>` : ''}</label>${filhoHtml ? `<div class="shopping-bulk-children">${filhoHtml}</div>` : ''}</div>`;
    }
    const arvore = raizes.map(item => no(item, 0)).join('');
    const marcas = (catalog.brands || []).filter(item => item.active !== false).map(item => `<label class="shopping-bulk-brand"><input type="checkbox" name="brand_ids" value="${esc(item.id)}">${esc(item.name)}</label>`).join('');
    const fornecedores = suppliers.map(item => `<option value="${esc(item.id)}" ${String(shoppingFilters.supplier_id || '') === String(item.id) ? 'selected' : ''}>${esc(item.name)}</option>`).join('');
    const corpo = `<form class="shopping-bulk-form" onsubmit="applyShoppingBulkMinimum(event)"><p class="sub">Selecione os filtros e informe o estoque mínimo. A categoria inclui automaticamente suas subcategorias. Marque um fornecedor para limitar a ele.</p><div class="shopping-bulk-grid"><label class="field-label">Fornecedor<select class="input" name="supplier_id"><option value="">Todos os fornecedores</option>${fornecedores}</select></label><label class="field-label">Buscar produto<input class="input" name="search" placeholder="Nome, código ou SKU" maxlength="180"></label><label class="field-label">Estoque mínimo<input class="input" type="number" data-compact-number placeholder="—" name="minimum_stock" min="0" max="1000000" step="1" inputmode="numeric" required></label></div><div class="shopping-bulk-columns"><details><summary>Categorias e subcategorias</summary><div class="shopping-bulk-tree">${arvore || '<p class="empty">Sem categorias</p>'}</div></details><details><summary>Marcas</summary><div class="shopping-bulk-brands">${marcas || '<p class="empty">Sem marcas</p>'}</div></details></div><p><button class="primary" type="submit">Aplicar mínimo em lote</button></p></form>`;
    modal('Editar estoques mínimos em lote', corpo);
  } catch (error) { showToast(error.message); }
}

async function applyShoppingBulkMinimum(event) {
  event.preventDefault();
  const dados = new FormData(event.target);
  const categorias = dados.getAll('category_ids').filter(Boolean);
  const marcas = dados.getAll('brand_ids').filter(Boolean);
  const minimo = Number(dados.get('minimum_stock'));
  if (!Number.isInteger(minimo) || minimo < 0) { showToast('Informe um estoque mínimo inteiro'); return; }
  if (!categorias.length && !marcas.length && !dados.get('search') && !dados.get('supplier_id')) {
    showToast('Selecione ao menos um filtro para não alterar o catálogo inteiro');
    return;
  }
  if (!window.confirm(`Aplicar estoque mínimo ${minimo} aos produtos que atendem aos filtros selecionados?`)) return;
  const botao = event.target.querySelector('button[type="submit"]');
  if (botao) botao.disabled = true;
  try {
    const resultado = await shoppingApi('/api/shopping-list/bulk-minimum', {
      method: 'POST',
      body: JSON.stringify({ supplier_id: dados.get('supplier_id') || null, category_ids: categorias, brand_ids: marcas, search: dados.get('search') || '', minimum_stock: minimo })
    });
    document.querySelectorAll('.modal-back').forEach(item => item.remove());
    showToast(`Mínimo aplicado a ${resultado.updated_count} produto(s)`);
    await render();
  } catch (error) { if (botao) botao.disabled = false; showToast(error.message); }
}
