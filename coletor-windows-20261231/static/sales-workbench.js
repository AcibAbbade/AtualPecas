const SALES_WORKBENCH_PAGE_SIZE = 18;
const SALES_RECEIPT_ADDRESS = 'Avenida Quinze de Novembro, 377 · Centro · São José dos Campos/SP · CEP 12210-070';
const SALES_HEADER_ACTION_LABELS = Object.freeze({ saved: 'Pedidos' });

let salesSearchLoadingRequest = 0;

function salesShowSearchLoading() {
  const requestId = ++salesSearchLoadingRequest;
  let popup = document.getElementById('sales-search-loading');
  if (!popup) {
    popup = document.createElement('div');
    popup.id = 'sales-search-loading';
    popup.className = 'sales-search-loading';
    popup.setAttribute('role', 'status');
    popup.setAttribute('aria-live', 'polite');
    popup.setAttribute('aria-atomic', 'true');
    popup.innerHTML = '<div class="sales-search-loading-card"><span class="sales-search-loading-spinner" aria-hidden="true"></span><strong>Pesquisando, aguarde...</strong></div>';
    document.body.append(popup);
  }
  popup.hidden = false;
  popup.dataset.requestId = String(requestId);
  document.querySelector('.sales-catalog-card')?.setAttribute('aria-busy', 'true');
  return requestId;
}

function salesHideSearchLoading(requestId) {
  if (requestId !== salesSearchLoadingRequest) return;
  const popup = document.getElementById('sales-search-loading');
  if (popup) popup.hidden = true;
  document.querySelector('.sales-catalog-card')?.removeAttribute('aria-busy');
}

async function salesRenderSearchResults() {
  const requestId = salesShowSearchLoading();
  try {
    await new Promise(resolve => {
      if (typeof requestAnimationFrame === 'function') requestAnimationFrame(resolve);
      else setTimeout(resolve, 0);
    });
    await render({ preserveContent: true });
  } finally {
    salesHideSearchLoading(requestId);
  }
}

function newSalesRequestKey() {
  const browserCrypto = globalThis.crypto || globalThis.window?.crypto;
  if (browserCrypto?.randomUUID) return browserCrypto.randomUUID();
  const bytes = new Uint8Array(16);
  browserCrypto?.getRandomValues?.(bytes);
  if (!bytes.some(Boolean)) bytes.forEach((_value, index) => { bytes[index] = Math.floor(Math.random() * 256); });
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map(value => value.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function salesQuickSaleMode() {
  if (typeof window === 'undefined') return false;
  return Boolean(window.__salesWorkbenchRendering || document.querySelector('.sales-workbench-grid'))
    || ['seller','combined'].includes(window.panelAuth?.user?.login_mode);
}

function salesProductResultsReady(filters = {}, quickSale = false) {
  if (!quickSale) return true;
  const hasSearch = Boolean(String(filters.search || '').trim());
  const hasCategory = Boolean(String(filters.category_root_id || '').trim() || String(filters.subcategory_id || '').trim());
  const hasManufacturer = Boolean(String(filters.brand_id || '').trim());
  const hasModel = Boolean(String(filters.model_id || '').trim() || String(filters.model_search || '').trim());
  return hasSearch || hasModel || (hasCategory && hasManufacturer);
}

function salesCategoryPriority(label) {
  const normalized = String(label || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  if (/\b(telas?|displays?|frontais)\b/.test(normalized)) return 0;
  if (/\b(baterias?)\b/.test(normalized)) return 1;
  if (/sub[\s-]?placa|dock|conector|placa de carga|plaquinha/.test(normalized)) return 2;
  return 3;
}

function salesUsesSupplierBrand(filters = {}, facets = {}) {
  // "Marca" é a identificação comercial do fornecedor/qualidade.
  // A faceta recebida da API já respeita categoria, fabricante e modelo
  // selecionados, portanto ela pode permanecer disponível em todo o catálogo.
  return true;
}

function salesSortCategoryOptions(select) {
  if (!select?.options?.length) return;
  const options = [...select.options];
  const placeholder = options.find(option => option.value === '');
  const values = options.filter(option => option.value !== '').sort((a, b) =>
    salesCategoryPriority(a.textContent) - salesCategoryPriority(b.textContent)
    || a.textContent.localeCompare(b.textContent, 'pt-BR')
  );
  select.replaceChildren(...(placeholder ? [placeholder, ...values] : values));
}

function salesCompactCategoryName(value) {
  return String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
}

function salesCategoryShortcuts() {
  const categories = state.catalog?.categories || [];
  const mobileParts = categories.find(item => !item.parent_id && salesCompactCategoryName(item.name) === 'pecas de celular');
  if (!mobileParts) return [];
  const matches = [
    ['Telas', /^(telas?|telas?\/frontais)$/],
    ['Baterias', /^baterias?$/]
  ];
  return matches.flatMap(([label, pattern]) => {
    const category = categories.find(item => String(item.parent_id) === String(mobileParts.id) && pattern.test(salesCompactCategoryName(item.name)));
    return category ? [{ label, rootId: String(mobileParts.id), categoryId: String(category.id) }] : [];
  });
}

function salesChangeCategoryShortcut(select) {
  const match = String(select?.value || '').match(/^shortcut:([^:]+):([^:]+)$/);
  if (!match) return changeProductFilter('category_root_id');
  const [, rootId, categoryId] = match;
  state.productFilters = {
    ...state.productFilters,
    category_root_id: rootId,
    subcategory_id: categoryId,
    brand_id: '', supplier_id: '', model_id: '', model_search: '', quality_level_id: '', frame_type: ''
  };
  state.productPage = 0;
  render({ preserveContent: true });
}

function salesInstallCategoryShortcuts(select) {
  if (!select) return;
  const shortcuts = salesCategoryShortcuts();
  if (!shortcuts.length) return;
  const options = [...select.options].map(option => ({ value: option.value, label: option.textContent, disabled: option.disabled }));
  const placeholder = options.find(option => option.value === '');
  const regular = options.filter(option => option.value !== '');
  const selectedRoot = String(state.productFilters?.category_root_id || '');
  const selectedSubcategory = String(state.productFilters?.subcategory_id || '');
  select.replaceChildren(...[
    ...(placeholder ? [new Option(placeholder.label, '', false, !selectedRoot)] : []),
    ...shortcuts.map(shortcut => new Option(shortcut.label, `shortcut:${shortcut.rootId}:${shortcut.categoryId}`, false, selectedRoot === shortcut.rootId && selectedSubcategory === shortcut.categoryId)),
    ...regular.map(option => new Option(option.label, option.value, false, selectedRoot === option.value && !selectedSubcategory))
  ]);
  select.setAttribute('onchange', 'salesChangeCategoryShortcut(this)');
}

function salesDirectCategoryOptions() {
  const categories = state.catalog?.categories || [];
  const roots = categories.filter(item => !item.parent_id);
  const entries = [];
  for (const root of roots) {
    const rootName = salesCompactCategoryName(root.name);
    if (rootName !== 'pecas de celular') {
      entries.push({ label: root.name, rootId: String(root.id), categoryId: '' });
    }
    for (const category of categories.filter(item => String(item.parent_id) === String(root.id))) {
      const compact = salesCompactCategoryName(category.name);
      entries.push({
        label: /^(telas?|telas?\/frontais)$/.test(compact) ? 'Telas' : category.name,
        rootId: String(root.id), categoryId: String(category.id)
      });
    }
  }
  const unique = new Map();
  for (const entry of entries) {
    const key = `${salesCompactCategoryName(entry.label)}|${entry.rootId}|${entry.categoryId}`;
    if (!unique.has(key)) unique.set(key, entry);
  }
  return [...unique.values()].sort((left, right) => salesCategoryPriority(left.label) - salesCategoryPriority(right.label) || left.label.localeCompare(right.label, 'pt-BR'));
}

function salesChangeDirectCategory(select) {
  const match = String(select?.value || '').match(/^category:([^:]+):(.*)$/);
  const next = {
    ...state.productFilters,
    category_root_id: '', subcategory_id: '', brand_id: '', supplier_id: '',
    model_id: '', model_search: '', quality_level_id: '', frame_type: '', search: ''
  };
  if (match) {
    const [, rootId, categoryId] = match;
    next.category_root_id = rootId;
    next.subcategory_id = categoryId;
  }
  state.salesSelectedBrandLabel = '';
  state.salesSelectedSupplierLabel = '';
  state.productFilters = next;
  state.productPage = 0;
  render({ preserveContent: true });
}

function salesInstallDirectCategoryPicker(select) {
  if (!select) return;
  const options = salesDirectCategoryOptions();
  if (!options.length) return;
  const selectedRoot = String(state.productFilters?.category_root_id || '');
  const selectedSubcategory = String(state.productFilters?.subcategory_id || '');
  select.replaceChildren(
    new Option('Todas as categorias', '', !selectedRoot, !selectedRoot),
    ...options.map(option => {
      const selected = selectedRoot === option.rootId && selectedSubcategory === option.categoryId;
      return new Option(option.label, `category:${option.rootId}:${option.categoryId}`, selected, selected);
    })
  );
  select.disabled = false;
  select.setAttribute('onchange', 'salesChangeDirectCategory(this)');
  select.setAttribute('aria-label', 'Categoria');
}

function salesEditableFilterKey(value) {
  return salesCompactCategoryName(value).replace(/\s+/g, ' ');
}

function salesInstallEditableFilter(select, { listId, placeholder, kind }) {
  if (!select) return null;
  const options = [...select.options].filter(option => option.value && !option.disabled && !option.hidden);
  const counts = new Map();
  options.forEach(option => {
    const key = salesEditableFilterKey(option.textContent);
    counts.set(key, (counts.get(key) || 0) + 1);
  });
  const list = document.createElement('datalist');
  list.id = listId;
  const displayByValue = new Map();
  for (const option of options) {
    let label = option.textContent.trim();
    if (kind === 'category' && counts.get(salesEditableFilterKey(label)) > 1) {
      const match = option.value.match(/^category:([^:]+):(.*)$/);
      const root = match && (state.catalog?.categories || []).find(item => String(item.id) === match[1]);
      const category = match?.[2] && (state.catalog?.categories || []).find(item => String(item.id) === match[2]);
      const context = category?.path || root?.name || '';
      if (context && salesEditableFilterKey(context) !== salesEditableFilterKey(label)) label = `${label} — ${context}`;
    }
    const suggestion = document.createElement('option');
    suggestion.value = label;
    suggestion.dataset.filterValue = option.value;
    list.append(suggestion);
    displayByValue.set(option.value, label);
  }
  const input = document.createElement('input');
  input.className = 'input sales-editable-catalog-filter';
  input.type = 'text';
  input.setAttribute('list', listId);
  input.setAttribute('autocomplete', 'off');
  input.setAttribute('aria-label', kind === 'category' ? 'Categoria' : 'Fabricante');
  input.placeholder = placeholder;
  input.value = displayByValue.get(String(select.value || ''))
    || (kind === 'brand' ? String(state.salesSelectedBrandLabel || '') : '');
  input.dataset.filterKind = kind;
  input.dataset.filterList = listId;
  select.hidden = true;
  select.setAttribute('aria-hidden', 'true');
  select.tabIndex = -1;
  return { input, list };
}

function salesFindEditableFilterOption(input) {
  const list = input?.list;
  const value = salesEditableFilterKey(input?.value);
  if (!list || !value) return null;
  const options = [...list.options];
  const exact = options.find(option => salesEditableFilterKey(option.value) === value);
  if (exact) return exact;
  const partial = options.filter(option => salesEditableFilterKey(option.value).startsWith(value));
  return partial.length === 1 ? partial[0] : null;
}

async function salesSubmitEditableQuickSale(event, form) {
  event.preventDefault();
  const categoryInput = form.querySelector('.sales-filter-subcategory_id input');
  const categorySelect = form.querySelector('select[name="subcategory_id"]');
  const brandInput = form.querySelector('.sales-filter-brand_id input');
  const brandSelect = form.querySelector('select[name="brand_id"]');
  const supplierInput = form.querySelector('.sales-filter-supplier_id input');
  const supplierSelect = form.querySelector('select[name="supplier_id"]');
  const modelInput = form.querySelector('.sales-filter-model_search input, input[name="model_search"], input[name="search"]');
  const modelValue = String(modelInput?.value || '').trim();
  const freeTerms = [];
  const next = { ...state.productFilters };
  const categoryValue = String(categoryInput?.value || '').trim();
  const categoryOption = salesFindEditableFilterOption(categoryInput);
  if (categorySelect) categorySelect.value = categoryOption?.dataset.filterValue || '';
  if (categoryValue && categoryOption) {
    const match = String(categoryOption.dataset.filterValue || '').match(/^category:([^:]+):(.*)$/);
    next.category_root_id = match?.[1] || '';
    next.subcategory_id = match?.[2] || '';
    if (String(state.productFilters?.category_root_id || '') !== next.category_root_id
      || String(state.productFilters?.subcategory_id || '') !== next.subcategory_id) {
      next.brand_id = ''; next.model_id = ''; next.model_search = ''; next.supplier_id = '';
      next.quality_level_id = ''; next.frame_type = '';
      state.salesSelectedBrandLabel = '';
      state.salesSelectedSupplierLabel = '';
    }
  } else if (!categoryValue) {
    next.category_root_id = ''; next.subcategory_id = '';
    if (!modelValue) { next.model_id = ''; next.model_search = ''; }
    next.quality_level_id = ''; next.frame_type = '';
  } else {
    freeTerms.push(categoryValue);
    next.category_root_id = ''; next.subcategory_id = ''; next.brand_id = '';
    next.model_id = ''; next.model_search = ''; next.supplier_id = '';
    next.quality_level_id = ''; next.frame_type = '';
    state.salesSelectedBrandLabel = '';
    state.salesSelectedSupplierLabel = '';
  }

  const brandValue = String(brandInput?.value || '').trim();
  const brandOption = salesFindEditableFilterOption(brandInput);
  if (brandSelect) brandSelect.value = brandOption?.dataset.filterValue || '';
  const rememberedBrandMatches = brandValue
    && salesEditableFilterKey(brandValue) === salesEditableFilterKey(state.salesSelectedBrandLabel)
    && String(state.productFilters?.brand_id || '').trim();
  if (brandValue && (brandOption || rememberedBrandMatches)) {
    next.brand_id = brandOption?.dataset.filterValue || String(state.productFilters.brand_id);
    state.salesSelectedBrandLabel = brandOption?.value || brandValue;
    if (String(state.productFilters?.brand_id || '') !== next.brand_id) {
      next.model_id = ''; next.model_search = ''; next.supplier_id = '';
      next.quality_level_id = ''; next.frame_type = '';
      state.salesSelectedSupplierLabel = '';
    }
  } else if (brandValue && !categoryValue) {
    freeTerms.push(brandValue);
    next.brand_id = ''; next.model_id = ''; next.model_search = ''; next.supplier_id = '';
    state.salesSelectedBrandLabel = '';
    state.salesSelectedSupplierLabel = '';
  } else if (brandValue && !brandOption) {
    freeTerms.push(brandValue);
    next.brand_id = ''; next.model_id = ''; next.model_search = ''; next.supplier_id = '';
    state.salesSelectedBrandLabel = '';
    state.salesSelectedSupplierLabel = '';
  } else if (!brandValue) {
    next.brand_id = '';
    if (!modelValue) { next.model_id = ''; next.model_search = ''; }
    next.supplier_id = '';
    state.salesSelectedBrandLabel = '';
    state.salesSelectedSupplierLabel = '';
  }

  if (supplierInput && supplierSelect) {
    const supplierValue = String(supplierInput.value || '').trim();
    const supplier = (state.productFacets?.suppliers || []).find(item =>
      salesQualitySupplierKey(item.name) === salesQualitySupplierKey(supplierValue)
    );
    const rememberedSupplierMatches = supplierValue
      && salesQualitySupplierKey(supplierValue) === salesQualitySupplierKey(state.salesSelectedSupplierLabel)
      && String(state.productFilters?.supplier_id || '').trim();
    if (supplierValue && !supplier && !rememberedSupplierMatches) {
      supplierInput.setCustomValidity('Escolha um fornecedor da lista.');
      supplierInput.reportValidity();
      return;
    }
    supplierInput.setCustomValidity('');
    const supplierId = supplier
      ? String(supplier.id)
      : rememberedSupplierMatches ? String(state.productFilters?.supplier_id || '') : '';
    supplierSelect.value = supplierId;
    next.supplier_id = supplierId;
    if (supplier) state.salesSelectedSupplierLabel = supplier.name;
    else if (!supplierValue) state.salesSelectedSupplierLabel = '';
  }

  let baseSearch = String(next.search || '').trim();
  const previousFreeSearch = state.salesQuickFreeSearch;
  if (previousFreeSearch && previousFreeSearch.combined === baseSearch) baseSearch = previousFreeSearch.base;
  next.search = [...new Set([...freeTerms, ...(baseSearch ? [baseSearch] : [])])].join(' ');
  state.salesQuickFreeSearch = freeTerms.length ? { base: baseSearch, combined: next.search } : null;
  if (!isScreenFilterContext(next)) next.frame_type = '';
  state.productFilters = next;
  state.productPage = 0;
  await salesRenderSearchResults();
}

function salesApplyConfiguredDisplayOptions(filterRow) {
  const settings = state.orderCatalogDisplaySettings || {};
  const categoryIds = new Set((settings.catalog_category_ids || []).map(String));
  const categorySelectionEnabled = Boolean(settings.catalog_category_selection_enabled);
  const brandIds = new Set((settings.catalog_brand_ids || []).map(String));
  const category = filterRow?.querySelector('[name="subcategory_id"]');
  const brand = filterRow?.querySelector('[name="brand_id"]');
  const visibleCategory = id => {
    if (!categorySelectionEnabled) return true;
    let current = String(id || '');
    const byId = new Map((state.catalog?.categories || []).map(item => [String(item.id), item]));
    while (current) {
      if (categoryIds.has(current)) return true;
      current = String(byId.get(current)?.parent_id || '');
    }
    return false;
  };
  if (category && categorySelectionEnabled) {
    [...category.options].forEach(option => {
      if (!option.value) return;
      const ids = option.value.replace(/^category:/, '').split(':').filter(Boolean);
      option.hidden = !ids.some(visibleCategory);
      option.disabled = option.hidden;
    });
  }
  if (brand && brandIds.size) {
    [...brand.options].forEach(option => {
      if (!option.value) return;
      option.hidden = !brandIds.has(String(option.value));
      option.disabled = option.hidden;
    });
  }
}

function salesQueueModelFilter(input) {
  const value = String(input?.value || '').trim();
  state.salesQuickFreeSearch = null;
  const modelRows = [
    ...(state.catalog?.device_models || []),
    ...(state.productFacets?.models || []),
    ...(state.lastProductResults || []).flatMap(product => Array.isArray(product.device_models) ? product.device_models : [])
  ];
  const allGroups = groupDeviceModels(modelRows);
  const selectedBrand = String(state.productFilters?.brand_id || '').trim();
  const groups = selectedBrand ? allGroups.filter(group => String(group.brand_id) === selectedBrand) : allGroups;
  const matches = value ? groups.filter(group => modelMatchesSearch(group, value, true)) : [];
  if (matches.length === 1) {
    input.name = 'model_search';
    state.productFilters = { ...state.productFilters, search: '', model_search: value, model_id: matches.flatMap(group => group.ids).join(',') };
  } else {
    input.name = 'search';
    state.productFilters = { ...state.productFilters, search: value, model_search: '', model_id: '' };
  }
  state.productPage = 0;
}

function salesQualitySupplierKey(value) {
  return String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim().toLocaleLowerCase('pt-BR');
}

function salesQualitySupplierInput(input, apply = false) {
  const field = input?.closest('.sales-filter-supplier_id');
  const select = field?.querySelector('select[name="supplier_id"]');
  if (!select) return false;
  const value = String(input.value || '').trim();
  if (!value) {
    select.value = '';
    state.salesSelectedSupplierLabel = '';
    input.setCustomValidity('');
    if (apply) changeProductFilter('supplier_id');
    return true;
  }
  const match = (state.productFacets?.suppliers || []).find(item => salesQualitySupplierKey(item.name) === salesQualitySupplierKey(value));
  if (!match) {
    select.value = '';
    state.salesSelectedSupplierLabel = '';
    input.setCustomValidity('Escolha uma qualidade vinculada a um fornecedor da lista.');
    if (apply) input.reportValidity();
    return false;
  }
  select.value = String(match.id);
  state.salesSelectedSupplierLabel = match.name;
  input.setCustomValidity('');
  if (apply) changeProductFilter('supplier_id');
  return true;
}

function salesQuickStartCard() {
  return `<section class="card sales-catalog-card sales-quick-start"><h2>Produtos</h2><div class="sales-quick-prompt">Selecione um cliente para consultar o catálogo.</div></section>`;
}

function salesProductIsUnavailable(value) {
  const normalized = String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase();
  return /indisponivel|nao disponivel|unavailable/.test(normalized);
}

function salesDraftSummary(items = []) {
  const quantity = items.reduce((sum, item) => sum + Number(item.quantity || 0), 0);
  const unpriced = items.filter(item => item.unit_price == null || item.unit_price === '').length;
  const total = items.reduce((sum, item) => {
    const price = item.unit_price == null || item.unit_price === '' ? 0 : Number(item.unit_price);
    return sum + (Number(item.quantity || 0) * (Number.isFinite(price) ? price : 0));
  }, 0);
  return { quantity, unpriced, total };
}

function salesWefixCode(product) {
  const suppliers = Array.isArray(product?.suppliers) ? product.suppliers : [];
  const wefix = suppliers.find(supplier => String(supplier.name || '').trim().toLowerCase() === 'wefix' && String(supplier.supplier_sku || '').trim());
  return String(product?.wefix_supplier_code || wefix?.supplier_sku || '').trim();
}

function salesCompatibilityText(value) {
  return String(value || '').replace(/,\s+/g, ' / ');
}

function salesVisibleProductColumns(table) {
  const headings = [...table.querySelectorAll('thead th')].map(cell => cell.textContent.trim());
  const candidates = ['Código produto', 'Produto', 'Categoria', 'Aparelho compatível', 'Fabricante / modelo', 'Estoque', 'Reservados', 'Aro', 'Disponibilidade', 'Valor Venda'];
  const seen = new Set();
  return candidates.flatMap(label => {
    const index = headings.indexOf(label);
    if (index < 0) return [];
    const canonical = ['Qualidade', 'Classificação da peça', 'Qualidade/Marca'].includes(label) ? 'piece-classification'
      : ['Aparelho compatível', 'Fabricante / modelo'].includes(label) ? 'compatible-device' : label;
    if (seen.has(canonical)) return [];
    seen.add(canonical);
    return [{ label: canonical === 'piece-classification' ? 'Qualidade' : canonical === 'compatible-device' ? 'Aparelho compatível' : label, index }];
  });
}

function salesBuildCatalogCard(markup, quickSaleOverride = salesQuickSaleMode()) {
  const quickSale = Boolean(quickSaleOverride);
  const sandbox = document.createElement('div');
  sandbox.innerHTML = markup;
  const card = sandbox.querySelector('.shell > section.card') || sandbox.querySelector('section.card');
  if (!card) throw new Error('Não foi possível montar a lista de produtos.');

  card.classList.add('sales-catalog-card');
  const title = card.querySelector('.products-heading h2');
  const description = card.querySelector('.products-heading .sub');
  title?.remove();
  description?.remove();

  const searchRow = card.querySelector('.product-search-row');
  const searchInput = searchRow?.querySelector('.search-name');
  if (searchRow && searchInput) {
    const productFilterForm = card.querySelector('.product-filters');
    const productsHeading = card.querySelector('.products-heading');
    if (productFilterForm) {
      productFilterForm.id = 'sales-product-filters';
      searchInput.setAttribute('form', productFilterForm.id);
    }
    searchRow.querySelectorAll('button').forEach(button => button.remove());
    const label = document.createElement('label');
    label.className = 'sales-search-field';
    const caption = document.createElement('span');
    caption.textContent = quickSale ? 'Buscar item no catálogo' : 'Busca por nome, modelo, marca ou código';
    searchInput.placeholder = quickSale
      ? 'Tela A30, bateria A51, subplaca A01, código...'
      : 'Nome, modelo, marca, código de barras...';
    label.append(caption, searchInput);
    const filterActions = card.querySelector('.product-filter-actions');
    if (filterActions && productFilterForm) {
      filterActions.classList.add('sales-catalog-filter-actions');
      filterActions.querySelectorAll('button').forEach(button => button.setAttribute('form', productFilterForm.id));
    }
      if (productsHeading) {
      productsHeading.classList.add('sales-products-heading');
      productsHeading.append(label);
      searchRow.remove();
    } else searchRow.replaceChildren(label);
  }

  const filterRow = card.querySelector('.product-filter-row');
  if (filterRow) {
    filterRow.classList.add('sales-filter-grid');
    const filterActions = card.querySelector('.sales-catalog-filter-actions');
    const productFilterForm = card.querySelector('.product-filters');
    if (productFilterForm && !productFilterForm.id) productFilterForm.id = 'sales-product-filters';
    let quickSearchButton = filterActions?.querySelector('button[type="submit"]') || null;
    if (quickSale && !quickSearchButton) {
      quickSearchButton = document.createElement('button');
      quickSearchButton.type = 'submit';
    }
    const captions = {
      brand_id: 'Fabricante',
      supplier_id: 'Fornecedor',
      category_root_id: 'Categoria',
      subcategory_id: 'Categoria',
      manufacturer_id: 'Qualidade',
      quality_level_id: 'Qualidade',
      model_search: 'Modelo',
      frame_type: 'Acabamento da tela'
    };
    const existingUnavailableControl = quickSale
      ? [...filterRow.children].find(control => salesEditableFilterKey(control.textContent).includes('indisponiveis'))
      : null;
    let controls = [...filterRow.children].filter(control =>
      control !== existingUnavailableControl
      && control.tagName !== 'DATALIST'
      && !control.classList.contains('product-filter-actions')
    );
    const modelSuggestions = quickSale ? [] : [...filterRow.children].filter(control => control.tagName === 'DATALIST');
    let rootSelect = controls.find(control => control.name === 'category_root_id');
    const categorySelect = controls.find(control => control.name === 'subcategory_id');
    const modelInput = controls.find(control => control.name === 'model_search');
    if (quickSale) {
      controls = controls.filter(control => ['category_root_id', 'subcategory_id', 'brand_id', 'supplier_id', 'model_search', 'quality_level_id', 'frame_type'].includes(control.name));
      controls.forEach(salesSortCategoryOptions);
      rootSelect = controls.find(control => control.name === 'category_root_id');
      const subcategorySelect = controls.find(control => control.name === 'subcategory_id');
      if (rootSelect) rootSelect.setAttribute('aria-label', 'Escolha a categoria');
      if (subcategorySelect) subcategorySelect.setAttribute('aria-label', 'Escolha o tipo de peça');

    }
    salesInstallDirectCategoryPicker(categorySelect);
    const categorySelected = Boolean(state.productFilters?.category_root_id || state.productFilters?.subcategory_id);
    const manufacturerSelect = controls.find(control => control.name === 'brand_id');
    if (quickSale && categorySelect?.options[0]?.value === '') {
      categorySelect.options[0].textContent = categorySelected ? 'Todas as categorias' : 'Escolha uma categoria';
    }
    salesApplyConfiguredDisplayOptions(filterRow);
    if (quickSale && manufacturerSelect) {
      const hasManufacturerOptions = [...manufacturerSelect.options].some(option => option.value && !option.disabled && !option.hidden);
      manufacturerSelect.disabled = !hasManufacturerOptions;
      const placeholder = manufacturerSelect.options[0];
      if (placeholder?.value === '') {
        placeholder.textContent = hasManufacturerOptions ? 'Escolha um fabricante' : 'Nenhum fabricante disponível';
      }
    }
    if (modelInput) {
      if (quickSale) modelInput.removeAttribute('list');
      modelInput.disabled = false;
      modelInput.removeAttribute('disabled');
      modelInput.setAttribute('aria-label', 'Modelo, peça ou código');
      modelInput.placeholder = !categorySelected
        ? 'Escolha a categoria e o fabricante primeiro'
        : !state.productFilters?.brand_id ? 'Escolha um fabricante primeiro' : 'Digite ou escolha o modelo, peça ou código';
      modelInput.setAttribute('oninput', 'salesQueueModelFilter(this)');
      modelInput.setAttribute('onchange', 'salesQueueModelFilter(this)');
      modelInput.placeholder = 'Digite ou escolha o modelo, peça ou código';
      const suggestionList = modelSuggestions.find(list => list.id === modelInput.getAttribute('list')) || modelSuggestions[0];
      if (suggestionList) {
        const knownSuggestions = new Set([...suggestionList.options].map(option => salesEditableFilterKey(option.value)));
        const modelRows = [
          ...(state.catalog?.device_models || []),
          ...(state.productFacets?.models || []),
          ...(state.lastProductResults || []).flatMap(product => Array.isArray(product.device_models) ? product.device_models : [])
        ];
        for (const group of groupDeviceModels(modelRows)) {
          for (const value of [group.name, ...group.aliases]) {
            const key = salesEditableFilterKey(value);
            if (!key || knownSuggestions.has(key)) continue;
            const option = document.createElement('option');
            option.value = value;
            option.label = `${group.brand_name ? `${group.brand_name} ` : ''}${group.name}`;
            suggestionList.append(option);
            knownSuggestions.add(key);
          }
        }
        for (const product of state.lastProductResults || []) {
          for (const value of [product.name, product.product_code, product.barcode, product.sku, product.metadata?.battery_model_code]) {
            const key = salesEditableFilterKey(value);
            if (!key || knownSuggestions.has(key)) continue;
            const option = document.createElement('option');
            option.value = String(value).trim();
            option.label = String(product.name || value).trim();
            suggestionList.append(option);
            knownSuggestions.add(key);
          }
        }
      }
    }
    controls = controls.filter(control => (quickSale
      ? ['brand_id', 'subcategory_id', 'model_search', 'supplier_id']
      : ['brand_id', 'supplier_id', 'subcategory_id']).includes(control.name));
    const controlOrder = quickSale
      ? ['subcategory_id', 'brand_id', 'model_search', 'supplier_id']
      : ['brand_id', 'supplier_id', 'subcategory_id'];
    controls.sort((left, right) => controlOrder.indexOf(left.name) - controlOrder.indexOf(right.name));
    filterRow.replaceChildren();
    const searchField = card.querySelector('.sales-search-field');
    if (quickSale && quickSearchButton) {
      quickSearchButton.type = 'submit';
      if (productFilterForm?.id) quickSearchButton.setAttribute('form', productFilterForm.id);
      quickSearchButton.className = 'secondary sales-search-submit';
      quickSearchButton.setAttribute('aria-label', 'Buscar produtos');
      quickSearchButton.title = 'Buscar produtos';
      quickSearchButton.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="8.5" cy="8.5" r="5.5"></circle><path d="m13 13 4 4"></path></svg>';
      filterActions?.querySelectorAll('button:not([type="submit"])').forEach(button => button.remove());
    }
    if (searchField && !quickSale) filterRow.append(searchField);
    for (const control of controls) {
      const controlName = control.name;
      const useFreeTextSearch = quickSale && controlName === 'model_search'
        && !String(state.productFilters?.model_search || '').trim()
        && Boolean(String(state.productFilters?.search || '').trim());
      if (useFreeTextSearch) {
        control.name = 'search';
        control.value = state.productFilters.search;
      }
      const field = document.createElement('label');
      field.className = 'sales-filter-field';
      field.classList.add(`sales-filter-${String(controlName || 'other').replace(/[^a-z0-9_-]/gi, '-')}`);
      const caption = document.createElement('span');
      caption.textContent = quickSale
        ? ({ category_root_id: 'Categoria', subcategory_id: 'Categoria', brand_id: 'Fabricante', model_search: 'Modelo, peça ou código', supplier_id: 'Fornecedor', quality_level_id: 'Classificação', frame_type: 'Variação' }[controlName] || 'Filtro')
        : captions[controlName] || control.getAttribute('aria-label') || 'Filtro';
      if (quickSale && controlName === 'subcategory_id') {
        const picker = salesInstallEditableFilter(control, {
          listId: 'sales-category-options',
          placeholder: 'Categoria',
          kind: 'category'
        });
        if (picker) field.append(caption, picker.input, control, picker.list);
        else field.append(caption, control);
      } else if (quickSale && controlName === 'brand_id') {
        const picker = salesInstallEditableFilter(control, {
          listId: 'sales-brand-options',
          placeholder: 'Fabricante',
          kind: 'brand'
        });
        if (picker) {
          picker.input.disabled = control.disabled;
          field.append(caption, picker.input, control, picker.list);
        } else field.append(caption, control);
      } else if (controlName === 'supplier_id') {
        const qualityInput = document.createElement('input');
        qualityInput.className = 'input';
        qualityInput.type = 'text';
        qualityInput.setAttribute('list', 'sales-quality-options');
        qualityInput.setAttribute('aria-label', 'Fornecedor');
        qualityInput.placeholder = 'Digite ou escolha o fornecedor';
        qualityInput.disabled = control.disabled;
        qualityInput.value = (state.productFacets?.suppliers || []).find(item => String(item.id) === String(control.value))?.name
          || String(state.salesSelectedSupplierLabel || '');
        qualityInput.setAttribute('oninput', 'salesQualitySupplierInput(this)');
        qualityInput.setAttribute('onchange', 'salesQualitySupplierInput(this, true)');
        control.hidden = true;
        control.setAttribute('aria-hidden', 'true');
        control.tabIndex = -1;
        const qualityOptions = document.createElement('datalist');
        qualityOptions.id = 'sales-quality-options';
        (state.productFacets?.suppliers || []).forEach(item => {
          const option = document.createElement('option');
          option.value = item.name;
          qualityOptions.append(option);
        });
        field.append(caption, qualityInput, control, qualityOptions);
      } else {
        field.append(caption, control);
      }
      if (controlName === 'model_search') {
        control.setAttribute('aria-label', 'Modelo, peça ou código');
        modelSuggestions.forEach(list => field.append(list));
      }
      filterRow.append(field);
    }
    if (quickSale && existingUnavailableControl) filterRow.append(existingUnavailableControl);
    if (quickSale && productFilterForm) {
      // renderSalesWorkbenchContent returns card.outerHTML. DOM property
      // handlers are discarded by that serialization, so keep this binding
      // in the markup that is inserted into #app.
      productFilterForm.setAttribute('onsubmit', 'salesSubmitEditableQuickSale(event, this)');
    }
    if (quickSale) {
      if (quickSearchButton) {
        const unavailableControl = [...filterRow.children].find(control =>
          salesEditableFilterKey(control.textContent).includes('indisponiveis')
        );
        const modelField = filterRow.querySelector('.sales-filter-model_search');
        if (unavailableControl) unavailableControl.before(quickSearchButton);
        else if (modelField) modelField.after(quickSearchButton);
        else filterRow.append(quickSearchButton);
      }
      searchField?.remove();
    }
    // renderProducts entrega alguns filtros em labels já prontos. O navegador
    // normaliza labels aninhados, então fixa o texto final no contêiner visível.
    const finalCaptions = {
      brand_id: 'Fabricante',
      supplier_id: 'Fornecedor',
      subcategory_id: 'Categoria',
      model_search: 'Modelo, peça ou código'
    };
    for (const [name, caption] of Object.entries(finalCaptions)) {
      const field = filterRow.querySelector(`.sales-filter-${name}`);
      const visibleCaption = field?.querySelector(':scope > span');
      if (visibleCaption) visibleCaption.textContent = caption;
    }
    filterActions?.remove();
    card.querySelector('.products-heading')?.remove();
  }

  if (!card.querySelector('.sales-catalog-title')) {
    const heading = document.createElement('h2');
    heading.className = 'sales-catalog-title';
    heading.textContent = 'Venda Rápida';
    card.prepend(heading);
  }

  const oldTable = card.querySelector('.table-wrap .table');
  if (oldTable) {
    const columns = salesVisibleProductColumns(oldTable);
    const stockById = new Map((state.lastProductResults || []).map(product => [String(product.id), product]));
    const nextTable = document.createElement('table');
    nextTable.className = oldTable.className;
    const head = document.createElement('thead');
    const headRow = document.createElement('tr');
    for (const column of columns) {
      const cell = document.createElement('th');
      cell.textContent = column.label;
      headRow.append(cell);
    }
    const addHeading = document.createElement('th');
    addHeading.textContent = 'Ação';
    headRow.append(addHeading);
    head.append(headRow);
    nextTable.append(head);

    const body = document.createElement('tbody');
    for (const oldRow of [...oldTable.querySelectorAll('tbody tr')]) {
      const newRow = document.createElement('tr');
      for (const attribute of [...oldRow.attributes]) newRow.setAttribute(attribute.name, attribute.value);
      if (oldRow.cells.length <= 1) {
        const empty = oldRow.cells[0]?.cloneNode(true) || document.createElement('td');
        empty.colSpan = columns.length + 1;
        newRow.append(empty);
        body.append(newRow);
        continue;
      }

      for (const column of columns) {
        if (column.label === 'Qualidade') {
          const supplierCell = document.createElement('td');
          supplierCell.textContent = oldRow.dataset.supplierBrand || '—';
          supplierCell.className = 'sales-supplier-brand';
          newRow.append(supplierCell);
        } else if (column.label === 'Código produto') {
          const productId = (oldRow.getAttribute('onclick') || '').match(/openProductFicha\(['"]([^'"]+)['"]\)/)?.[1];
          const product = stockById.get(String(productId || ''));
          const sourceCell = oldRow.cells[column.index];
          const codeCell = sourceCell ? sourceCell.cloneNode(true) : document.createElement('td');
          const wefixCode = salesWefixCode(product);
          if (wefixCode) {
            codeCell.textContent = wefixCode;
            codeCell.title = `Código WEFIX · interno: ${product?.product_code || 'não informado'}`;
          }
          newRow.append(codeCell);
        } else if (column.label === 'Aparelho compatível') {
          const sourceCell = oldRow.cells[column.index];
          if (sourceCell) {
            const compatibleCell = sourceCell.cloneNode(true);
            compatibleCell.textContent = salesCompatibilityText(compatibleCell.textContent);
            newRow.append(compatibleCell);
          }
        } else if (column.label === 'Estoque') {
          const productId = (oldRow.getAttribute('onclick') || '').match(/openProductFicha\(['"]([^'"]+)['"]\)/)?.[1];
          const product = stockById.get(String(productId || ''));
          const stockCell = document.createElement('td');
          stockCell.className = 'sales-product-stock';
          stockCell.textContent = product?.stock_counted_at ? Number(product.stock_quantity || 0).toLocaleString('pt-BR') : 'Não contado';
          newRow.append(stockCell);
        } else {
          const sourceCell = oldRow.cells[column.index];
          if (sourceCell) newRow.append(sourceCell.cloneNode(true));
        }
      }

      const action = document.createElement('td');
      const oldActions = oldRow.cells[oldRow.cells.length - 1];
      const actionText = [...(oldActions?.querySelectorAll('[onclick]') || [])]
        .map(node => node.getAttribute('onclick') || '')
        .join(' ');
      const productId = actionText.match(/openProductFicha\(['"]([^'"]+)['"]\)/)?.[1]
        || (oldRow.getAttribute('onclick') || '').match(/openProductFicha\(['"]([^'"]+)['"]\)/)?.[1]
        || '';
      if (productId) newRow.dataset.productId = productId;
      const availabilityColumn = columns.find(column => column.label === 'Disponibilidade');
      const availabilityText = availabilityColumn ? oldRow.cells[availabilityColumn.index]?.textContent : '';
      const productNameColumn = columns.find(column => column.label === 'Produto');
      const productName = productNameColumn ? oldRow.cells[productNameColumn.index]?.textContent.trim() : 'produto';
      const canManageProducts = !window.panelAuth || window.panelAuth.can('inventory:products.manage');
      if (productId) newRow.title = canManageProducts
        ? `Clique para abrir a ficha e editar ${productName}`
        : `Clique para consultar ${productName}`;
      const actions = document.createElement('div');
      actions.className = 'sales-product-actions';
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'primary small-button sales-add-product';
      button.innerHTML = '<span class="sales-add-label">Incluir →</span><span class="sales-add-symbol" aria-hidden="true">＋</span>';
      button.title = `Incluir ${productName} no pedido`;
      button.setAttribute('aria-label', `Incluir ${productName} no pedido`);
      const canCreateOrder = !window.panelAuth || window.panelAuth.can('orders:create');
      if (!canCreateOrder || !productId) {
        button.disabled = true;
        button.title = !canCreateOrder
          ? 'Seu nível de acesso permite consultar, mas não criar pedidos'
          : 'Ficha do produto não disponível para inclusão';
      } else if (salesProductIsUnavailable(availabilityText)) {
        button.setAttribute('aria-disabled', 'true');
        button.title = 'Produto indisponível';
        button.style.opacity = '0.55';
        button.setAttribute('onclick', 'event.stopPropagation();showToast("Produto indisponível.")');
      } else {
        button.setAttribute('onclick', `event.stopPropagation();addSalesProductFromCatalog('${productId}')`);
      }
      actions.append(button);
      action.append(actions);
      newRow.append(action);
      body.append(newRow);
    }
    nextTable.append(body);
    const categorySelected = Boolean(state.productFilters?.category_root_id || state.productFilters?.subcategory_id);
    const manufacturerSelected = Boolean(String(state.productFilters?.brand_id || '').trim());
    if (!quickSale || salesProductResultsReady(state.productFilters, quickSale)) {
      oldTable.replaceWith(nextTable);
    } else {
      const quickProducts = document.createElement('div');
      quickProducts.className = 'sales-quick-product-list';
      const prompt = document.createElement('div');
      prompt.className = 'sales-quick-prompt';
      if (!categorySelected) {
        prompt.innerHTML = '<b>1 · Escolha uma categoria</b><span>As opções mais usadas aparecem primeiro: telas, baterias e subplacas/conectores.</span>';
      } else if (!manufacturerSelected) {
        const hasManufacturerOptions = (state.productFacets?.brands || []).length > 0;
        prompt.innerHTML = hasManufacturerOptions
          ? '<b>2 · Escolha um fabricante</b><span>Depois, selecione ou digite o modelo para consultar os produtos.</span>'
          : '<b>Nenhum fabricante disponível</b><span>Não há produtos vinculados à categoria escolhida.</span>';
      } else {
        prompt.innerHTML = '<b>3 · Escolha ou digite um modelo</b><span>Use a lista de modelos ou digite o nome/código para consultar os itens compatíveis.</span>';
      }
      quickProducts.append(prompt);
      oldTable.replaceWith(quickProducts);
    }
  }

  return card.outerHTML;
}

function salesEnsureDraft(source = 'painel') {
  if (!state.salesDraft) state.salesDraft = { source: salesQuickSaleMode() ? 'balcao' : source, customer: null, items: [], notes: '', request_idempotency_key: newSalesRequestKey() };
  if (!Array.isArray(state.salesDraft.items)) state.salesDraft.items = [];
  if (!state.salesDraft.request_idempotency_key) state.salesDraft.request_idempotency_key = newSalesRequestKey();
  return state.salesDraft;
}

async function renderSalesWorkbenchContent() {
  // Esta função representa a tela Venda Rápida para qualquer perfil autorizado.
  // O perfil controla permissões, mas não deve remover os filtros do fluxo de venda.
  const quickSale = true;
  const canCreateOrder = !window.panelAuth || window.panelAuth.can('orders:create');
  const canLookupCustomer = !window.panelAuth || window.panelAuth.can('orders:customers.lookup');
  const canCreateCustomer = !window.panelAuth || window.panelAuth.can('orders:customers.create');
  const draft = salesEnsureDraft(quickSale ? 'balcao' : 'painel');
  if (state.productPageSize !== SALES_WORKBENCH_PAGE_SIZE) state.productPage = 0;
  state.productPageSize = SALES_WORKBENCH_PAGE_SIZE;
  state.productManagement = false;
  const [catalogData, orderSettings] = await Promise.all([
    state.catalog ? Promise.resolve(state.catalog) : api('/api/catalog'),
    state.orderCatalogDisplaySettings ? Promise.resolve(state.orderCatalogDisplaySettings) : api('/api/orders/settings')
  ]);
  state.catalog = catalogData;
  state.orderCatalogDisplaySettings = orderSettings;
  if (canCreateOrder && (!window.panelAuth || window.panelAuth.can('orders:deliver'))) {
    state.salesDirectPrintReady = Boolean((await api('/api/orders/direct-print-status').catch(() => ({}))).ready);
    if (state.salesDirectPrintReady && !state.salesDirectPrintStaff) {
      state.salesDirectPrintStaff = await api('/api/sales-staff').catch(() => []);
    }
  } else state.salesDirectPrintReady = false;
  if (typeof state.salesShowUnavailable !== 'boolean') state.salesShowUnavailable = true;
  state.productFilters = { ...state.productFilters, status: 'active' };
  const catalogCategorySettings = state.orderCatalogDisplaySettings || {};
  const hasProductScope=['search','category_root_id','subcategory_id','brand_id','supplier_id','model_id','model_search','quality_level_id','frame_type'].some(key=>String(state.productFilters[key]||'').trim());
  const deferSearch = !state.salesCatalogSearchStarted && !hasProductScope;
  const deferProductResults = !salesProductResultsReady(state.productFilters, quickSale);
  let catalog;
  window.__salesWorkbenchRendering = true;
  try {
    catalog = salesBuildCatalogCard(await renderProducts({
      deferSearch,
      deferProductResults,
      includeSupplierBrand: true,
      scopeBrandsToCategory: quickSale,
      catalogCategoryIds: catalogCategorySettings.catalog_category_ids || [],
      catalogCategorySelectionEnabled: Boolean(catalogCategorySettings.catalog_category_selection_enabled)
    }), quickSale);
  } finally {
    window.__salesWorkbenchRendering = false;
  }
  const customer = draft.customer;
  const pendingCustomer = state.salesPendingCustomer || null;
  customerAutocompleteRegister('sales-customer-search', {
    onQuery: query => {
      state.salesCustomerQuery = query;
      const draft = salesEnsureDraft();
      if (draft.customer || state.salesPendingCustomer) {
        state.salesPendingCustomer = null;
        draft.customer = null;
        draft.order_number = null;
        draft.request_idempotency_key = newSalesRequestKey();
        refreshSalesDraft();
      }
    },
    onClear: () => {
      state.salesPendingCustomer = null;
      state.salesDraft.customer = null;
      state.salesDraft.order_number = null;
      state.salesDraft.request_idempotency_key = newSalesRequestKey();
      state.salesCustomerQuery = '';
      if (quickSale) {
        refreshSalesDraft(true);
        refreshSalesCustomerSelection();
      } else refreshSalesDraft(false);
    },
    onSelect: selected => {
      state.salesPendingCustomer = selected;
      state.salesCustomerQuery = salesCustomerLabel(selected);
      startSalesOrderForSelectedCustomer();
    }
  });
  const customerDetails = customer
    ? `<div class="sales-selected-customer-details"><b>${esc(customer.name)}</b>${customer.commercial_name ? `<span>${esc(customer.commercial_name)}</span>` : ''}<span>${esc(customer.phone)}</span>${customer.customer_code ? `<small>Código ${esc(customer.customer_code)}</small>` : ''}${customerCreditButton(customer)}</div><button class="text-button sales-open-customer" type="button" onclick="openSalesCustomer()">Abrir cliente</button>`
    : pendingCustomer
      ? `<span>Cliente selecionado: <b>${esc(pendingCustomer.name)}</b>. Preparando pedido…</span>`
      : '';
  const counterSale = draft.source === 'balcao';
  const manualCustomer = state.salesCustomerDraft || {};

  const orderWorkspace = canCreateOrder ? `<aside class="card sales-order-card${quickSale ? ' sales-quick-order-card' : ''}" aria-label="Montagem do pedido">
      <div class="sales-customer-row">
        <label class="sales-order-field sales-customer-inline"><span>Cliente</span>${customerAutocompleteMarkup({ inputId: 'sales-customer-search', hiddenId: 'sales-customer-id', value: state.salesCustomerQuery || (customer ? salesCustomerLabel(customer) : ''), placeholder: canLookupCustomer ? quickSale ? 'Digite o nome ou celular do cliente' : 'Nome, WhatsApp ou loja (2 letras ou mais)' : 'Seu nível não pode localizar clientes', disabled: !canLookupCustomer })}</label>
      ${canCreateCustomer ? `<details class="sales-customer-details sales-customer-create" ${state.salesCustomerFormOpen ? 'open' : ''} ontoggle="state.salesCustomerFormOpen=this.open">
        <summary>＋ Novo cliente</summary>
        <form class="sales-customer-form" onsubmit="registerSalesCustomer(event)">
          <label>Nome do cliente<input class="input" name="name" maxlength="180" autocomplete="name" value="${esc(manualCustomer.name || '')}" oninput="updateSalesCustomerDraft(this)" required></label>
          <label>WhatsApp com DDD<input class="input" name="phone" type="tel" inputmode="tel" maxlength="30" autocomplete="tel" placeholder="(11) 99999-9999" value="${esc(manualCustomer.phone || '')}" oninput="updateSalesCustomerDraft(this)" required></label>
          <label>Nome comercial / loja<input class="input" name="commercial_name" maxlength="180" autocomplete="organization" value="${esc(manualCustomer.commercial_name || '')}" oninput="updateSalesCustomerDraft(this)"></label>
          <label>E-mail<input class="input" name="email" type="email" maxlength="254" autocomplete="email" value="${esc(manualCustomer.email || '')}" oninput="updateSalesCustomerDraft(this)"></label>
          <label>Endereço<input class="input" name="address" maxlength="500" autocomplete="street-address" value="${esc(manualCustomer.address || '')}" oninput="updateSalesCustomerDraft(this)"></label>
          <div id="sales-customer-duplicates" class="sales-customer-duplicates" aria-live="polite" hidden></div>
          <button class="secondary small-button" type="submit">Cadastrar e selecionar</button>
        </form>
      </details>` : ''}
      ${quickSale ? '' : '<button class="secondary sales-inline-action sales-add-manual-inline" type="button" onclick="addSalesManualItem()">＋ Item manual</button>'}
      </div>
      <div id="sales-selected-customer" class="sales-selected-customer">${customerDetails}</div>
      <div class="sales-cart-heading"><h4><button type="button" class="sales-draft-heading-button" onclick="showSalesDraftNumber()">Pedido em montagem<span id="sales-draft-number" aria-live="polite">${draft.order_number ? ` · Nº ${esc(draft.order_number)}` : ''}</span></button></h4></div>
      <div id="sales-cart" class="sales-cart" role="status" aria-live="polite">${salesCartMarkup(draft.items, customer)}</div>
      <div class="sales-order-total" id="sales-order-total">${salesTotalsMarkup(draft.items)}</div>
      ${salesDraftActionMarkup(draft)}
    </aside>` : '<aside class="card sales-order-card sales-order-readonly"><h3>Pedidos</h3><p class="sub">Este perfil pode consultar o catálogo, mas não recebeu permissão para montar ou salvar pedidos.</p></aside>';
  return `<div class="sales-workbench-grid${quickSale ? ' sales-quick-mode' : ''}">
    <section class="sales-catalog-column${quickSale ? ' sales-quick-catalog-column' : ''}" aria-label="Catálogo de produtos">${catalog}</section>
    ${orderWorkspace}
  </div>`;
}

function salesCartMarkup(items = [], customer = state.salesDraft?.customer) {
  const rows = items.map((item, index) => {
    const unitPrice = item.unit_price == null || item.unit_price === '' ? '—' : money(item.unit_price);
    const availableStock = item.product_id && item.stock_available_for_sale != null
      ? Number(item.stock_available_for_sale) : null;
    const zeroBalanceAtCounter = state.salesDraft?.source === 'balcao' &&
      Number.isFinite(item.stock_quantity) && item.stock_quantity <= 0;
    const stockLimit = Number.isFinite(availableStock) && !zeroBalanceAtCounter ? `max="${availableStock}"` : '';
    const manualName = item.product_id
      ? `<b>${esc(item.product_name)}</b><small>${esc(item.category_name || item.sku || 'Produto do catálogo')}</small>`
      : `<input class="input sales-manual-name" aria-label="Descrição do item" value="${esc(item.product_name || '')}" placeholder="Descrição do item" oninput="updateSalesManualItem(${index},'product_name',this.value)">`;
    const manualPrice = item.product_id
      ? `<span class="sales-cart-unit-price">${unitPrice}</span>`
      : `<input class="input sales-cart-unit-input" aria-label="Valor unitário de ${esc(item.product_name || 'item')}" type="number" min="0" step="0.01" value="${esc(item.unit_price ?? '')}" placeholder="R$" oninput="updateSalesManualItem(${index},'unit_price',this.value)">`;
    return `<tr><td class="sales-cart-product">${manualName}</td><td class="sales-cart-quantity"><input class="input" type="number" min="1" ${stockLimit} step="1" value="${esc(item.quantity || 1)}" aria-label="Quantidade de ${esc(item.product_name || 'item')}" onchange="updateSalesQuantity(${index},this.value)"></td><td class="sales-cart-price-cell">${manualPrice}</td><td class="sales-cart-row-action"><button class="text-button" type="button" aria-label="Remover ${esc(item.product_name || 'item')}" title="Remover item" onclick="removeSalesItem(${index})">×</button></td></tr>`;
  }).join('');
  const customerLine = customer
    ? `<div class="sales-draft-receipt-customer"><span>${esc(customer.phone)}</span></div>`
    : '';
  const empty = salesQuickSaleMode()
    ? 'Nenhum item. Selecione a categoria e inclua peças do catálogo.'
    : 'Nenhum item. Escolha uma peça no catálogo ou adicione uma descrição manual.';
  const receiptCustomerName = customer?.name || 'Cliente a selecionar';
  const number = state.salesDraft?.order_number;
  return `<section class="sales-draft-receipt" aria-label="Pedido em montagem"><header><b>${esc(receiptCustomerName)}</b>${number ? `<span>Pedido ${esc(number)}</span>` : ''}</header>${customerLine}${items.length ? `<div class="sales-cart-table-wrap"><table class="sales-cart-table"><thead><tr><th>Peça</th><th>Qtd.</th><th>Valor unitário</th><th><span class="sr-only">Ação</span></th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="sales-cart-empty">${empty}</div>`}</section>`;
}

function salesTotalsMarkup(items = []) {
  const summary = salesDraftSummary(items);
  const total = money(summary.total);
  const note = summary.unpriced ? `${summary.unpriced} item(ns) sem preço informado` : 'Total do pedido';
  return `<span>${items.length} item(ns) · ${summary.quantity} unidade(s)</span><b>${total}</b><small>${note}</small>`;
}

function salesDirectPrintFields(draft, actionsMarkup = '') {
  const payment = draft.directPayment || {};
  const staff = state.salesDirectPrintStaff || [];
  const option = (label, value, selected) => `<option value="${esc(value)}" ${selected === value ? 'selected' : ''}>${esc(label)}</option>`;
  return `<fieldset class="toolbar sales-payment-fields">
    <legend>Pagamento do balcão</legend>
    <label><span>Vendedor</span><select class="input" aria-label="Vendedor" onchange="setSalesDirectPayment('seller_id', this.value)">
      ${option('Vendedor', '', payment.seller_id || '')}${staff.map(person => option(person.display_name, String(person.id), payment.seller_id)).join('')}
    </select></label>
    <label><span>Pagamento</span><select class="input" aria-label="Pagamento" onchange="setSalesDirectPayment('payment_method', this.value, true)">
      ${option('Pagamento', '', payment.payment_method || '')}${option('Pix', 'pix', payment.payment_method)}
      ${option('Dinheiro', 'dinheiro', payment.payment_method)}${draft.customer?.has_credit ? option('Crédito', 'credito', payment.payment_method) : ''}
    </select></label>
    ${draft.customer?.has_credit ? `<label><span>Crédito</span><select class="input" aria-label="Crédito" onchange="setSalesDirectPayment('credit_decision', this.value, true)">
      ${option('Crédito', '', payment.credit_decision || '')}${option('Usar', 'usar', payment.credit_decision)}${option('Recusado', 'recusado', payment.credit_decision)}
    </select></label>` : ''}
    ${draft.customer?.has_credit && payment.credit_decision === 'usar' ? `<label><span>Crédito usado</span><input class="input" aria-label="Crédito usado em R$" placeholder="Crédito usado" type="number" min="0.01" step="0.01" value="${esc(payment.credit_used || '')}" oninput="setSalesDirectPayment('credit_used', this.value)"></label>` : ''}
    ${actionsMarkup}
  </fieldset>`;
}

function setSalesDirectPayment(field, value, refresh = false) {
  const draft = salesEnsureDraft();
  draft.directPayment ||= {};
  draft.directPayment[field] = value;
  if (field === 'payment_method' && value !== 'dinheiro') delete draft.directPayment.cash_received;
  if (refresh) refreshSalesDraft(true);
  if (field === 'payment_method' && value === 'dinheiro') openSalesCashModal(false);
}

function closeSalesCashModal() {
  document.querySelectorAll('.modal-back.sales-cash-back').forEach(overlay => overlay.remove());
  state.salesCashResume = false;
}

function openSalesCashModal(resumeFinalize = false) {
  const draft = salesEnsureDraft();
  if (!draft.directPayment || draft.directPayment.payment_method !== 'dinheiro') {
    draft.directPayment ||= {};
    draft.directPayment.payment_method = 'dinheiro';
  }
  document.querySelectorAll('.modal-back.sales-cash-back').forEach(overlay => overlay.remove());
  state.salesCashResume = resumeFinalize === true;
  const overlay = document.createElement('div');
  overlay.className = 'modal-back sales-cash-back';
  overlay.innerHTML = `<section class="modal sales-cash-modal" role="dialog" aria-modal="true" aria-labelledby="sales-cash-title">
    <div class="modal-head"><h2 id="sales-cash-title">Digite o Valor recebido</h2><button type="button" class="modal-close" aria-label="Fechar" title="Fechar" onclick="closeSalesCashModal()">×</button></div>
    <form class="sales-cash-form" onsubmit="continueSalesCash(event)">
      <input class="input sales-cash-input" name="cash_received" type="number" inputmode="decimal" min="0" step="0.01" value="${esc(draft.directPayment.cash_received || '')}" placeholder="R$ 0,00" aria-label="Valor recebido" autocomplete="off">
      <div class="sales-cash-actions">
        <button type="submit" class="primary">Continuar</button>
        <button type="button" class="secondary" onclick="changeSalesPaymentMethod()">Alterar Forma de Pgt</button>
      </div>
    </form>
  </section>`;
  document.body.appendChild(overlay);
  const input = overlay.querySelector('.sales-cash-input');
  input?.focus();
  input?.select?.();
}

function continueSalesCash(event) {
  event.preventDefault();
  const form = event.target;
  const overlay = form.closest('.modal-back');
  const input = form.querySelector('.sales-cash-input');
  const raw = String(input?.value || '').trim().replace(',', '.');
  const value = Number(raw);
  if (!raw || !Number.isFinite(value) || value < 0) {
    showToast('Digite um valor recebido válido.');
    input?.focus();
    return;
  }
  const draft = salesEnsureDraft();
  draft.directPayment ||= {};
  draft.directPayment.payment_method = 'dinheiro';
  draft.directPayment.cash_received = raw;
  const resume = state.salesCashResume === true;
  state.salesCashResume = false;
  overlay?.remove();
  if (resume) return saveSalesDraft('direct');
  refreshSalesDraft(false);
}

function changeSalesPaymentMethod() {
  const draft = salesEnsureDraft();
  if (draft.directPayment) {
    draft.directPayment.payment_method = '';
    delete draft.directPayment.cash_received;
  }
  state.salesCashResume = false;
  closeSalesCashModal();
  refreshSalesDraft(true);
  const select = document.querySelector('.sales-payment-fields select[aria-label="Pagamento"]');
  select?.focus();
}

function salesOrderActionsMarkup(draft = salesEnsureDraft()) {
  const invalid = !draft.customer?.id || !draft.items.length || draft.items.some(item => !item.product_id && !String(item.product_name || '').trim());
  const disabled = invalid ? 'disabled' : '';
  const direct = state.salesDirectPrintReady && draft.source === 'balcao';
  return `<div class="sales-order-actions" aria-label="Ações do pedido">
    <button class="secondary" type="button" onclick="cancelSalesDraft()">Cancelar</button>
    <button class="secondary" id="sales-save-order" type="button" aria-label="Salvar pedido" title="Salvar pedido" onclick="saveSalesDraft('save')" ${disabled}>Salvar</button>
    <button class="primary" id="sales-finalize-order" type="button" aria-label="Finalizar pedido" title="Finalizar pedido" onclick="finalizeSalesDraft()" ${disabled}>${direct ? 'Finalizar e imprimir' : 'Finalizar'}</button>
  </div>`;
}

function salesDraftActionMarkup(draft = salesEnsureDraft()) {
  const direct = state.salesDirectPrintReady && draft.source === 'balcao';
  const actions = salesOrderActionsMarkup(draft);
  return direct ? `<div data-sales-direct-print-fields>${salesDirectPrintFields(draft, actions)}</div>` : actions;
}

function salesReceiptMarkupBase(order, autoPrint = false) {
  const dateValue = order.requested_at || order.created_at || new Date().toISOString();
  const date = new Intl.DateTimeFormat('pt-BR', {
    timeZone: 'America/Sao_Paulo', dateStyle: 'short', timeStyle: 'short'
  }).format(new Date(dateValue));
  const items = Array.isArray(order.items) ? order.items : [];
  const currency = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
  const itemPrice = item => order.checkout?.confirmed_at && item.unit_price_paid_snapshot != null
    ? item.unit_price_paid_snapshot : item.unit_price_snapshot;
  const priced = items.every(item => itemPrice(item) != null && itemPrice(item) !== '');
  const total = items.reduce((sum, item) => {
    const value = itemPrice(item) == null ? 0 : Number(itemPrice(item));
    return sum + (Number.isFinite(value) ? value * Number(item.quantity || 0) : 0);
  }, 0);
  const itemRows = items.map(item => {
    const name = item.product_name_snapshot || item.name || 'Item do pedido';
    const quantity = Number(item.quantity || 0);
    const unitPrice = itemPrice(item) == null || itemPrice(item) === ''
      ? 'Valor Venda a definir'
      : currency.format(Number(itemPrice(item)));
    const lineTotal = itemPrice(item) == null || itemPrice(item) === ''
      ? '—'
      : currency.format(Number(itemPrice(item)) * quantity);
    return `<article class="receipt-item"><div class="receipt-item-name">${esc(name)}</div><div class="receipt-item-detail">Qtd.: ${quantity} · Unitário: ${unitPrice} / ${esc(item.unit_snapshot || item.unit || 'unidade')}</div><b>${lineTotal}</b></article>`;
  }).join('');
  const notes = order.notes ? `<section class="receipt-notes"><b>Observações:</b><br>${esc(order.notes)}</section>` : '';
  const checkout = order.checkout || null;
  const fulfillment = checkout ? `<section class="receipt-fulfillment"><div><b>Entrega / retirada:</b> ${esc(({cliente:'Cliente na loja',terceiro:'Outra pessoa',uber:'Uber',motoboy:'Motoboy',taxi:'Táxi',outro:'Outro'})[checkout.pickup_method] || checkout.pickup_method)}</div><div><b>Responsável:</b> ${esc(checkout.recipient_name)}</div>${checkout.pickup_notes ? `<div><b>Observação:</b> ${esc(checkout.pickup_notes)}</div>` : ''}${Number(checkout.credit_used)>0?`<div><b>Crédito utilizado:</b> ${currency.format(Number(checkout.credit_used))}</div>`:''}${checkout.payment_method === 'dinheiro' ? `<div><b>Recebido:</b> ${currency.format(Number(checkout.cash_received || 0))} · <b>Troco:</b> ${currency.format(Number(checkout.cash_change || 0))}</div>` : ''}</section>` : '';
  const customerName = order.customer_name_snapshot || order.customer_name || '';
  const sellerName = order.seller_name || order.metadata?.seller_name || 'Não informada';
  const saleType = !order.sale_origin && (order.metadata?.capture_channel === 'wa4' || order.print_message_id) ? 'Não informada' : order.sale_origin === 'presencial' || (!order.sale_origin && order.source === 'balcao') ? 'Balcão'
    : order.sale_origin === 'whatsapp' || ['whatsapp','bot'].includes(order.source) ? 'Online' : 'A confirmar';
  const payment = ({pix:'Pix',dinheiro:'Dinheiro',credito:'Crédito',nao_informado:'Pago · meio não informado'})[checkout?.payment_method] || 'A confirmar';
  const staffFooter = `<footer class="receipt-footer"><div><b>Tipo pedido:</b> ${esc(saleType)}</div><div><b>Vendedora:</b> ${esc(sellerName)}</div><div><b>Pagamento:</b> ${esc(payment)}</div></footer>`;
  return `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Cupom do pedido ${esc(order.order_number)}</title><style>
    @page{size:80mm auto;margin:3mm}*{box-sizing:border-box}html,body{width:100%;margin:0;padding:0;background:#fff;color:#111;font:12px Arial,Helvetica,sans-serif}.receipt{width:100%;max-width:74mm;margin:0 auto;padding:0}.receipt h1{margin:0;text-align:center;font-size:19px;letter-spacing:.2px}.receipt-address{text-align:center;font-size:10px;line-height:1.35;margin:3px 0 9px}.receipt-title{text-align:center;font-size:11px;font-weight:700;margin:0 0 7px}.receipt-meta{display:grid;gap:3px;border-block:1px solid #aaa;padding:6px 0;margin:5px 0}.receipt-customer{padding:6px 0;line-height:1.45}.receipt-section-title{font-weight:700;margin:8px 0 4px}.receipt-item{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 5px;padding:5px 0;}.receipt-item-name{font-weight:700;overflow-wrap:anywhere}.receipt-item-detail{font-size:10px}.receipt-item>b{grid-column:2;grid-row:1/3;align-self:center;white-space:nowrap}.receipt-total{display:flex;justify-content:space-between;gap:8px;font-size:14px;font-weight:700;padding:8px 0;border-top:1px solid #aaa}.receipt-pending{font-size:10px;margin:5px 0}.receipt-notes,.receipt-fulfillment{margin-top:7px;font-size:10px;line-height:1.5;overflow-wrap:anywhere}.receipt-fulfillment{padding-top:6px;border-top:1px solid #aaa}.receipt-footer{text-align:left;font-size:10px;margin:12px 0 4px}@media screen{body{padding:5mm}.receipt{border:1px dashed #aaa;padding:4mm}}
    </style></head><body><main class="receipt"><h1>Atual Peças</h1><div class="receipt-address">${esc(SALES_RECEIPT_ADDRESS)}</div><div class="receipt-title">CUPOM DO PEDIDO</div><section class="receipt-meta"><div><b>Data:</b> ${esc(date)}</div><div><b>Nº do pedido:</b> ${esc(order.order_number)}</div></section><section class="receipt-customer"><b>Cliente:</b> ${esc(customerName)}</section><div class="receipt-section-title">ITENS</div>${itemRows || '<p>Nenhum item registrado.</p>'}<div class="receipt-total"><span>${priced ? 'TOTAL' : 'TOTAL PARCIAL'}</span><span>${currency.format(total)}</span></div>${priced ? '' : '<p class="receipt-pending">Há item(ns) sem preço informado; o total é parcial.</p>'}${fulfillment}${notes}${staffFooter}</main>${autoPrint ? '<script>window.addEventListener(\'load\',()=>setTimeout(()=>window.print(),250));</script>' : ''}</body></html>`;
}

function salesReceiptMarkup(order, autoPrint = false) {
  const html = salesReceiptMarkupBase(order, autoPrint)
    .replace('@media screen{body{padding:5mm}.receipt{border:1px dashed #aaa;padding:4mm}}', '@media screen{body{padding:3mm}}');
  return order.checkout && !order.checkout.confirmed_at
    ? html.replace('<div class="receipt-title">CUPOM DO PEDIDO</div>', '<div class="receipt-title">PRÉVIA · NÃO EFETIVADO</div>')
    : html;
}

function showSalesDraftNumber() {
  const draft = salesEnsureDraft();
  if (draft.order_number) {
    document.getElementById('sales-draft-number').textContent = ` · Nº ${draft.order_number}`;
    return;
  }
  document.getElementById('sales-customer-search')?.focus();
  showToast(state.salesPendingCustomer ? 'Preparando o número do pedido…' : 'Selecione o cliente para obter o número do pedido.');
}

function refreshSalesDraft(renderCart = true) {
  const draft = salesEnsureDraft();
  const cart = document.querySelector('#sales-cart');
  if (cart && renderCart) {
    cart.innerHTML = salesCartMarkup(draft.items);
    if (draft.items.length) cart.lastElementChild?.scrollIntoView?.({ block: 'nearest' });
  }
  const number = document.querySelector('#sales-draft-number');
  if (number) number.textContent = draft.order_number ? ` · Nº ${draft.order_number}` : '';
  const total = document.querySelector('#sales-order-total');
  if (total) total.innerHTML = salesTotalsMarkup(draft.items);
  const customer = document.querySelector('#sales-selected-customer');
  if (customer) {
    const selected = draft.customer;
    customer.innerHTML = selected
      ? `<b>${esc(selected.name)}</b>${selected.commercial_name ? ` · ${esc(selected.commercial_name)}` : ''} · ${esc(selected.phone)}${selected.customer_code ? ` · Código ${esc(selected.customer_code)}` : ''}${customerCreditButton(selected)}`
      : '';
  }
  const paymentFields = document.querySelector('[data-sales-direct-print-fields]');
  if (paymentFields) paymentFields.innerHTML = salesDirectPrintFields(draft, salesOrderActionsMarkup(draft));
  const save = document.querySelector('#sales-save-order');
  const invalid = !draft.customer?.id || !draft.items.length || draft.items.some(item => !item.product_id && !String(item.product_name || '').trim());
  if (save) save.disabled = invalid;
  const finalize = document.querySelector('#sales-finalize-order');
  if (finalize) finalize.disabled = invalid;
}

function refreshSalesCustomerSelection() {
  const draft = salesEnsureDraft();
  const pending = state.salesPendingCustomer || null;
  const host = document.querySelector('#sales-selected-customer');
  if (host) {
    host.innerHTML = draft.customer
      ? `<div class="sales-selected-customer-details"><b>${esc(draft.customer.name)}</b>${draft.customer.commercial_name ? `<span>${esc(draft.customer.commercial_name)}</span>` : ''}<span>${esc(draft.customer.phone)}</span>${draft.customer.customer_code ? `<small>Código ${esc(draft.customer.customer_code)}</small>` : ''}${customerCreditButton(draft.customer)}</div><button class="text-button sales-open-customer" type="button" onclick="openSalesCustomer()">Abrir cliente</button>`
      : pending
        ? `<span>Cliente selecionado: <b>${esc(pending.name)}</b>. Preparando pedido…</span>`
        : '';
  }
  const search = document.querySelector('#sales-customer-search');
  if (search && state.salesCustomerQuery && search.value !== state.salesCustomerQuery) {
    search.value = state.salesCustomerQuery;
  }

}

function startSalesDraft(source = 'painel') {
  const quickSale = salesQuickSaleMode();
  state.salesDraft = { source: quickSale ? 'balcao' : source, customer: null, items: [], notes: '', request_idempotency_key: newSalesRequestKey() };
  if (quickSale && state.productFilters) {
    state.productFilters = { ...state.productFilters, search: '', category_root_id: '', subcategory_id: '', manufacturer_id: '', brand_id: '', supplier_id: '', model_id: '', model_search: '', quality_level_id: '', frame_type: '', status: 'active' };
    state.productPage = 0;
  }
  state.salesCustomerQuery = '';
  state.salesPendingCustomer = null;
  state.salesCustomerResults = [];
  state.salesCustomerDraft = {};
  state.salesCustomerFormOpen = false;
  render();
}

function clearSalesDraft() {
  const source = state.salesDraft?.source || 'painel';
  startSalesDraft(source);
}

async function startSalesOrderForSelectedCustomer() {
  const selected = state.salesPendingCustomer;
  const draft = salesEnsureDraft();
  if (!selected?.id) return showToast('Selecione um cliente cadastrado antes de iniciar o pedido.');
  const key = draft.request_idempotency_key;
  let creditBalance = 0;
  try {
    const reservation = await api('/api/orders/next-number', { method: 'POST', body: JSON.stringify({ customer_id: selected.id, request_idempotency_key: key }) });
    if (state.salesDraft !== draft || state.salesPendingCustomer !== selected || draft.request_idempotency_key !== key) return;
    draft.request_idempotency_key = key;
    draft.order_number = reservation.order_number;
    creditBalance = Number(reservation.credit_balance || 0);
  } catch (error) {
    if (state.salesPendingCustomer !== selected || state.salesDraft !== draft) return;
    state.salesPendingCustomer = null;
    refreshSalesCustomerSelection();
    return showToast(`Selecione o cliente novamente. ${error.message}`);
  }
  draft.customer = selected;
  draft.creditRequested = false;
  if (draft.directPayment) {
    delete draft.directPayment.credit_decision;
    delete draft.directPayment.credit_used;
  }
  selected.has_credit = creditBalance > 0;
  state.salesPendingCustomer = null;
  state.salesCustomerQuery = salesCustomerLabel(selected);
  refreshSalesDraft(true);
  refreshSalesCustomerSelection();
  if (creditBalance > 0) openSalesCreditNotice(draft, creditBalance);
}

function openSalesCreditNotice(draft, balance) {
  const customer = draft.customer;
  modal('Crédito disponível', `<p><strong>${esc(customer.name)}</strong> tem <strong>${money(balance)}</strong> em créditos.</p>
    <div class="toolbar sales-credit-notice-actions">
      <button class="primary" type="button">Usar crédito neste pedido</button>
      <button class="secondary" type="button" onclick="this.closest('.modal-back').remove()">Continuar sem crédito</button>
    </div>`);
  const action = document.querySelector('.modal-back:last-child .sales-credit-notice-actions .primary');
  action.onclick = () => {
    if (state.salesDraft === draft && draft.customer === customer) {
      draft.creditRequested = true;
      showToast('Crédito selecionado. Confira o valor ao registrar o pagamento.');
    }
    action.closest('.modal-back').remove();
  };
}

function cancelSalesDraft() {
  const draft = salesEnsureDraft();
  if (draft.items.length || draft.customer || String(draft.notes || '').trim()) {
    if (!window.confirm('Cancelar este rascunho? Os itens ainda não foram salvos como pedido.')) return;
  }
  clearSalesDraft();
  showToast('Rascunho cancelado. Nenhum pedido foi criado.');
}

function openSavedOrders() {
  setView('orders');
}

function salesReviewMissingStock(product) {
  return new Promise(resolve => {
    const dialog = document.createElement('dialog');
    dialog.className = 'lookup-options modal sales-stock-review';
    dialog.setAttribute('aria-labelledby', 'sales-stock-review-title');
    dialog.innerHTML = `
      <header class="modal-head"><h2 id="sales-stock-review-title">Produto sem quantidade em estoque</h2></header>
      <p class="sales-stock-product"></p>
      <p>Este produto não tem uma contagem de estoque registrada. A Lista de compras e o Controle de estoque podem apresentar dados imprecisos.</p>
      <form hidden>
        <div class="sales-stock-review-fields"><label>Quantidade em estoque <input name="quantity" type="number" min="0" step="1" required></label>
        <label>Quantidade mínima <input name="minimum" type="number" min="0" step="1" required></label></div>
        <p role="alert"></p>
        <button class="primary" type="submit">Salvar estoque</button>
      </form>
      <div class="sales-stock-review-actions">
        <button type="button" data-continue>Continuar assim mesmo</button>
        <button type="button" data-adjust>Ajustar estoque</button>
        <button type="button" data-cancel>Cancelar</button>
      </div>`;
    dialog.querySelector('.sales-stock-product').textContent = product.name;
    const form = dialog.querySelector('form');
    const proceed = dialog.querySelector('[data-continue]');
    const adjust = dialog.querySelector('[data-adjust]');
    let result = 'cancel';
    let saving = false;
    proceed.onclick = () => { result = 'continue'; dialog.close(); };
    adjust.onclick = () => { form.hidden = false; form.elements.quantity.focus(); };
    dialog.querySelector('[data-cancel]').onclick = () => dialog.close();
    dialog.addEventListener('cancel', event => { if (saving) event.preventDefault(); });
    dialog.addEventListener('close', () => { dialog.remove(); resolve(result); }, {once: true});
    form.onsubmit = async event => {
      event.preventDefault();
      if (saving) return;
      saving = true;
      const buttons = [...dialog.querySelectorAll('button')];
      buttons.forEach(button => { button.disabled = true; });
      const error = form.querySelector('[role="alert"]');
      error.textContent = '';
      try {
        const path = '/api/products/' + encodeURIComponent(product.id);
        const current = await api(path);
        if (!current.updated_at || (product.updated_at && current.updated_at !== product.updated_at) || current.stock_counted_at) {
          throw new Error('A ficha mudou. Cancele e consulte o produto novamente antes de gravar a contagem.');
        }
        await api('/api/shopping-list/products/' + encodeURIComponent(product.id) + '/inventory', {
          method: 'PATCH',
          body: JSON.stringify({
            stock_quantity: Number(form.elements.quantity.value),
            minimum_stock: Number(form.elements.minimum.value),
            expected_updated_at: current.updated_at
          })
        });
        result = 'adjusted';
        dialog.close();
      } catch (failure) {
        error.textContent = failure.message;
      } finally {
        saving = false;
        buttons.forEach(button => { button.disabled = false; });
      }
    };
    document.body.append(dialog);
    dialog.showModal();
  });
}

function salesConfirmNegativeStock(productName, quantity) {
  return window.confirm(`${productName} está sem saldo físico. Vender ${quantity} unidade(s) mesmo assim? O saldo ficará negativo na entrega.`);
}

async function addSalesProductFromCatalog(productId, reloadProduct = false) {
  try {
    const cachedProduct = (state.lastProductResults || []).find(item => String(item.id) === String(productId));
    const requiredFields = ['name', 'active', 'availability_label', 'stock_available_for_sale', 'stock_counted_at'];
    const hasUsableCatalogRow = cachedProduct && requiredFields.every(key => Object.prototype.hasOwnProperty.call(cachedProduct, key));
    const product = !reloadProduct && hasUsableCatalogRow ? cachedProduct : await api(`/api/products/${encodeURIComponent(productId)}`);
    if (!product || product.active === false) {
      showToast('Este produto não está ativo no catálogo.');
      return;
    }
    if (salesProductIsUnavailable(product.availability_label)) {
      showToast("Produto indisponível.");
      return;
    }
    const available = product.stock_available_for_sale;
    const uncounted = !product.stock_counted_at;
    if (uncounted) {
      const decision = await salesReviewMissingStock(product);
      if (decision === 'cancel') return;
      if (decision === 'adjusted') {
        state.lastProductResults = (state.lastProductResults || []).filter(row => String(row.id) !== String(productId));
        try {
          await salesRenderSearchResults();
        } catch {
          showToast('Estoque salvo. Não foi possível atualizar a lista. Use a lupa para consultar novamente.');
          return;
        }
        showToast('Contagem e estoque mínimo salvos.');
        return addSalesProductFromCatalog(productId, true);
      }
    }
    const availableQuantity = available == null ? null : Number(available);
    if (!uncounted && !Number.isFinite(availableQuantity)) {
      showToast('Não foi possível confirmar o saldo disponível.');
      return;
    }
    const draft = salesEnsureDraft();
    const existing = draft.items.find(item => String(item.product_id) === String(product.id));
    const requestedQuantity = Number(existing?.quantity || 0) + 1;
    const onHand = product.stock_quantity == null ? null : Number(product.stock_quantity);
    let approvedQuantity = 0;
    if (!uncounted && requestedQuantity > availableQuantity) {
      if (draft.source !== 'balcao' || onHand === null || !Number.isFinite(onHand) || onHand > 0) {
        showToast(`Estoque insuficiente para ${product.name}: disponível ${availableQuantity.toLocaleString('pt-BR')}.`);
        return;
      }
      if (!salesConfirmNegativeStock(product.name, requestedQuantity)) return;
      approvedQuantity = requestedQuantity;
    }
    if (existing) {
      existing.quantity = requestedQuantity;
      existing.stock_available_for_sale = availableQuantity;
      existing.stock_counted_at = product.stock_counted_at;
      existing.stock_quantity = onHand;
      existing.negative_stock_approved_quantity = approvedQuantity;
    } else draft.items.push({
      product_id: product.id,
      product_name: product.name,
      sku: product.sku || null,
      unit: product.unit || 'unidade',
      quantity: 1,
      unit_price: product.price ?? null,
      category_name: product.category_name || '',
      stock_available_for_sale: availableQuantity,
      stock_counted_at: product.stock_counted_at,
      stock_quantity: onHand,
      negative_stock_approved_quantity: approvedQuantity
    });
    refreshSalesDraft();
  } catch (error) {
    showToast(error.message);
  }
}

function addSalesManualItem() {
  salesEnsureDraft().items.push({ product_id: null, product_name: '', sku: null, unit: 'unidade', quantity: 1, unit_price: null });
  refreshSalesDraft();
  document.querySelector('#sales-cart .sales-cart-item:last-child .sales-manual-name')?.focus();
}

function updateSalesQuantity(index, value) {
  const quantity = Number(value);
  if (!Number.isInteger(quantity) || quantity < 1) {
    showToast('A quantidade deve ser um número inteiro maior que zero.');
    render();
    return;
  }
  const item = state.salesDraft?.items?.[index];
  if (item?.product_id) {
    const available = item.stock_available_for_sale == null ? null : Number(item.stock_available_for_sale);
    if (item.stock_counted_at && !Number.isFinite(available)) {
      showToast('Estoque físico não conferido. Faça a conferência antes de alterar a quantidade.');
      render();
      return;
    }
    if (item.stock_counted_at && quantity > available) {
      if (state.salesDraft.source !== 'balcao' || !Number.isFinite(item.stock_quantity) || item.stock_quantity > 0) {
        showToast(`Estoque insuficiente para ${item.product_name}: disponível ${available.toLocaleString('pt-BR')}.`);
        render();
        return;
      }
      if (quantity > (item.negative_stock_approved_quantity || 0) && !salesConfirmNegativeStock(item.product_name, quantity)) {
        refreshSalesDraft();
        return;
      }
      item.negative_stock_approved_quantity = quantity;
    } else {
      item.negative_stock_approved_quantity = 0;
    }
  }
  if (item) item.quantity = quantity;
  refreshSalesDraft();
}

function updateSalesManualItem(index, key, value) {
  const item = state.salesDraft?.items?.[index];
  if (!item || item.product_id) return;
  item[key] = key === 'unit_price' && value !== '' ? Number(value) : value;
  refreshSalesDraft(false);
}

function removeSalesItem(index) {
  state.salesDraft.items.splice(index, 1);
  refreshSalesDraft();
}

function salesCustomerLabel(customer) {
  return [customer?.name, customer?.commercial_name, customer?.phone].filter(Boolean).join(' · ');
}

function updateSalesCustomerDraft(input) {
  state.salesCustomerDraft = state.salesCustomerDraft || {};
  state.salesCustomerDraft[input.name] = input.value;
  scheduleSalesCustomerDuplicateCheck();
}

let salesCustomerDuplicateTimer;
let salesCustomerDuplicateRequest = 0;

function salesCustomerDuplicateQuery() {
  const draft = state.salesCustomerDraft || {};
  return {
    name: String(draft.name || '').trim(),
    phone: String(draft.phone || '').trim(),
    commercial_name: String(draft.commercial_name || '').trim()
  };
}

function salesCustomerDuplicateMarkup(items = []) {
  if (!items.length) return '';
  return `<b>Possíveis cadastros já existentes</b><span>Confira antes de salvar; nome ou loja semelhantes não impedem um novo cadastro.</span><div>${items.map((customer, index) => `<button type="button" class="sales-duplicate-option" onclick="selectSalesDuplicateCustomer(${index})"><b>${esc(customer.name)}</b>${customer.commercial_name ? `<small>${esc(customer.commercial_name)}</small>` : ''}<small>${esc(customer.phone)} · coincidência: ${esc((customer.match_fields || []).join(', ') || 'cadastro')}</small></button>`).join('')}</div>`;
}

function scheduleSalesCustomerDuplicateCheck() {
  window.clearTimeout(salesCustomerDuplicateTimer);
  const target = document.querySelector('#sales-customer-duplicates');
  const query = salesCustomerDuplicateQuery();
  const digits = query.phone.replace(/\D/g, '');
  if (digits.length < 10 && query.name.length < 4 && query.commercial_name.length < 4) {
    state.salesCustomerDuplicates = [];
    if (target) { target.hidden = true; target.replaceChildren(); }
    return;
  }
  salesCustomerDuplicateTimer = window.setTimeout(() => checkSalesCustomerDuplicates(), 250);
}

async function checkSalesCustomerDuplicates() {
  const target = document.querySelector('#sales-customer-duplicates');
  const query = salesCustomerDuplicateQuery();
  const request = ++salesCustomerDuplicateRequest;
  if (target) { target.hidden = false; target.textContent = 'Verificando possíveis duplicidades…'; }
  try {
    const items = await api(`/api/customers/possible-duplicates?${new URLSearchParams(query)}`);
    if (request !== salesCustomerDuplicateRequest) return;
    state.salesCustomerDuplicates = Array.isArray(items) ? items : [];
    if (target) {
      target.innerHTML = salesCustomerDuplicateMarkup(state.salesCustomerDuplicates);
      target.hidden = !state.salesCustomerDuplicates.length;
    }
  } catch (error) {
    if (request !== salesCustomerDuplicateRequest) return;
    if (target) { target.hidden = false; target.textContent = `Não foi possível verificar duplicidades: ${error.message}`; }
  }
}

function selectSalesDuplicateCustomer(index) {
  const customer = state.salesCustomerDuplicates?.[index];
  if (!customer) return;
  customerAutocompleteSet('sales-customer-search', customer);
  state.salesCustomerDraft = {};
  state.salesCustomerDuplicates = [];
  state.salesCustomerFormOpen = false;
  const createDetails = document.querySelector('.sales-customer-create');
  if (createDetails) createDetails.open = false;
  refreshSalesCustomerSelection();
}

async function openSalesCustomer() {
  const customer = state.salesDraft?.customer;
  if (!customer?.id) return showToast('Escolha um cliente primeiro.');
  try {
    const response = await api(`/api/orders?${new URLSearchParams({ customer_id: customer.id, limit: '5', offset: '0' })}`);
    const orders = Array.isArray(response?.items) ? response.items : [];
    const history = orders.length
      ? `<ul class="sales-customer-history">${orders.map(order => `<li><b>#${esc(order.order_number)}</b> · ${esc(localDate(order.requested_at))} · ${esc(order.status || 'solicitado')}</li>`).join('')}</ul>`
      : '<p class="sub">Nenhum pedido encontrado para este cliente.</p>';
    modal('Ficha rápida do cliente', `<section class="sales-customer-profile"><p><b>${esc(customer.name)}</b>${customer.commercial_name ? ` · ${esc(customer.commercial_name)}` : ''}</p><p>${esc(customer.phone)}${customer.customer_code ? ` · Código ${esc(customer.customer_code)}` : ''}</p><h3>Últimos pedidos</h3>${history}</section>`);
  } catch (error) {
    showToast(error.message);
  }
}

async function registerSalesCustomer(event) {
  event.preventDefault();
  const form = event.target;
  const values = new FormData(form);
  const payload = Object.fromEntries(['name', 'phone', 'commercial_name', 'email', 'address']
    .map(key => [key, String(values.get(key) || '').trim() || null]));
  try {
    await checkSalesCustomerDuplicates();
    const duplicates = state.salesCustomerDuplicates || [];
    const phoneDuplicate = duplicates.find(item => (item.match_fields || []).includes('telefone'));
    if (phoneDuplicate) {
      selectSalesDuplicateCustomer(duplicates.indexOf(phoneDuplicate));
      showToast('Cliente já cadastrado com este WhatsApp; o cadastro existente foi selecionado.');
      return;
    }
    const customer = await api('/api/customers', { method: 'POST', body: JSON.stringify(payload) });
    customerAutocompleteSet('sales-customer-search', customer);
    state.salesCustomerDraft = {};
    state.salesCustomerFormOpen = false;
    showToast(`Cliente ${customer.customer_code || ''} cadastrado e selecionado`);
    const createDetails = document.querySelector('.sales-customer-create');
    if (createDetails) createDetails.open = false;
    refreshSalesCustomerSelection();
  } catch (error) {
    showToast(error.message);
  }
}

function finalizeSalesDraft() {
  return saveSalesDraft(state.salesDirectPrintReady && salesEnsureDraft().source === 'balcao' ? 'direct' : 'checkout');
}

function printSalesDraft(sellerId = '', sellerName = '') {
  const draft = salesEnsureDraft();
  const invalid = !draft.customer?.id || !draft.items.length || draft.items.some(item => !item.product_id && !String(item.product_name || '').trim());
  if (invalid) return showToast('Selecione um cliente e inclua itens completos antes de imprimir o orçamento.');
  if (!sellerId) return showSalesStaffPicker('quote');
  const printWindow = window.open('', '_blank', 'popup,width=420,height=720');
  if (!printWindow) return showToast('Permita pop-ups para abrir o orçamento de 80 mm.');
  const payload = {
    customer_id:draft.customer.id,seller_id:sellerId,request_idempotency_key:newSalesRequestKey(),
    notes:String(draft.notes || '').trim() || null,
    items: draft.items.map(item => ({
      product_id:item.product_id || null,product_name:item.product_name,sku:item.sku || null,
      quantity: item.quantity,
      unit:item.unit || 'unidade',unit_price:item.unit_price == null || item.unit_price === '' ? null : item.unit_price
    }))
  };
  printWindow.document.write('<p>Preparando orçamento…</p>');
  return api('/api/sales-quotes',{method:'POST',body:JSON.stringify(payload)}).then(saved=>{
    const quote={order_number:`ORC-${saved.quote_number}`,requested_at:saved.created_at,
      customer_name_snapshot:saved.customer_name_snapshot,customer_phone_snapshot:saved.customer_phone_snapshot,
      seller_name:saved.seller_name_snapshot,receipt_action:'Orçamento',notes:saved.notes,items:saved.items};
    printWindow.document.open();
    printWindow.document.write(salesReceiptMarkup(quote,true).replace('<div class="receipt-title">CUPOM DO PEDIDO</div>','<div class="receipt-title">ORÇAMENTO</div>'));
    printWindow.document.close();printWindow.focus();
  }).catch(error=>{printWindow.close();showToast(error.message);});
}

async function saveSalesDraft(mode = 'save') {
  const openCheckout = mode === 'checkout';
  const draft = salesEnsureDraft();
  const direct = mode === 'direct';
  const payment = draft.directPayment || {};
  if (direct && (!payment.seller_id || !payment.payment_method)) {
    return showToast('Selecione o vendedor e informe o pagamento recebido.');
  }
  if (direct && payment.payment_method === 'dinheiro' && !String(payment.cash_received || '').trim()) {
    openSalesCashModal(mode === 'direct');
    return;
  }
  if (direct && draft.customer?.has_credit && !payment.credit_decision) {
    return showToast('Ofereça o crédito disponível e registre a decisão do cliente.');
  }
  if (!draft.customer?.id) return showToast('Selecione ou cadastre um cliente antes de salvar.');
  if (!draft.items.length) return showToast('Inclua pelo menos um produto no pedido.');
  if (salesQuickSaleMode() && draft.items.some(item => !item.product_id)) {
    return showToast('Na venda rápida, escolha os produtos do catálogo por categoria.');
  }
  if (draft.items.some(item => !item.product_id && !String(item.product_name || '').trim())) {
    return showToast('Preencha a descrição de todos os itens manuais.');
  }
  const data = {
    customer_id: draft.customer.id,
    request_idempotency_key: draft.request_idempotency_key,
    credit_requested: draft.creditRequested === true,
    source: salesQuickSaleMode() || draft.source === 'balcao' ? 'balcao' : 'painel',
    needed_by: null,
    notes: String(draft.notes || '').trim() || null,
    items: draft.items.map(item => ({
      product_id: item.product_id || null,
      supplier_id: null,
      product_name: String(item.product_name || '').trim(),
      sku: item.sku || null,
      quantity: Number(item.quantity),
      allow_negative_stock: Boolean(item.negative_stock_approved_quantity &&
        Number(item.quantity) <= item.negative_stock_approved_quantity),
      unit: item.unit || 'unidade',
      unit_price: item.unit_price == null || item.unit_price === '' ? null : Number(item.unit_price)
    }))
  };
  const button = document.querySelector('#sales-save-order');
  if (button) button.disabled = true;
  const finalizeButton = document.querySelector('#sales-finalize-order');
  if (finalizeButton) finalizeButton.disabled = true;
  let order;
  try {
    // Opt in to the server's current policy; other API callers keep their existing default.
    if (direct) {
      order = await api('/api/orders/counter-sale', {method: 'POST', body: JSON.stringify({
        order: data, seller_id: payment.seller_id, payment_confirmed: true,
        payment_method: payment.payment_method,
        cash_received: payment.payment_method === 'dinheiro' ? payment.cash_received : null,
        credit_decision: draft.customer?.has_credit ? payment.credit_decision : null,
        credit_used: draft.customer?.has_credit && payment.credit_decision === 'usar' ? payment.credit_used || '0' : '0'
      })});
    } else {
      data.apply_reservation_policy = true;
      order = await api('/api/orders', { method: 'POST', body: JSON.stringify(data) });
    }
  } catch (error) {
    showToast(error.message);
    refreshSalesDraft();
    return;
  }
  try {
    state.salesDraft = { source: draft.source, customer: null, items: [], notes: '', request_idempotency_key: newSalesRequestKey() };
    state.salesCustomerQuery = '';
    state.salesPendingCustomer = null;
    state.salesCustomerResults = [];
    state.salesCustomerDraft = {};
    state.salesCustomerFormOpen = false;
    if (direct) {
      showToast(`Pedido #${order.order_number} concluído. Estoque atualizado e comprovante na fila de impressão.`);
      return render({preserveContent:true});
    }
    const reservedUntil = order.reservation_expires_at
      ? new Date(order.reservation_expires_at).toLocaleString('pt-BR') : '';
    showToast(order.reservation_status === 'active'
      ? `Pedido #${order.order_number} salvo; itens reservados até ${reservedUntil}`
      : `Pedido #${order.order_number} salvo; disponibilidade verificada e baixa física pendente na expedição`);
    setView('orders');
    if (openCheckout) await issueOrderPaymentVoucher(order.id, '', { justSaved: true, orderNumber: order.order_number });
  } catch (error) {
    showToast(`Pedido #${order.order_number} salvo. Não foi possível abrir a próxima etapa; consulte o pedido em Pedidos.`);
  }
}
