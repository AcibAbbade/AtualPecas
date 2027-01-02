(() => {
  const sections = [
    ['records', 'Cadastros'],
    ['inventory', 'Produtos e estoque'],
    ['finance', 'Financeiro'],
    ['settings', 'Configurações']
  ];
  const visualThemes = new Set(['lime', 'rose', 'violet', 'neutral', 'basic']);
  const themeBar = document.body?.querySelector?.('#ap-theme-picker');
  const applyVisualTheme = (theme, persist = false) => {
    if (!visualThemes.has(theme) || !document.body) return;
    document.body.dataset.apTheme = theme;
    themeBar?.querySelectorAll('[data-theme]').forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.theme === theme)));
    if (persist) {
      try { localStorage.setItem('atualpecas:visual-theme', theme); } catch (_) { /* preferência opcional */ }
    }
  };
  if (themeBar) {
    let savedTheme = 'rose';
    try { savedTheme = localStorage.getItem('atualpecas:visual-theme') || 'rose'; } catch (_) { /* armazenamento indisponível */ }
    applyVisualTheme(visualThemes.has(savedTheme) ? savedTheme : 'rose');
    themeBar.addEventListener('click', event => {
      const button = event.target.closest?.('button[data-theme]');
      if (button) {
        applyVisualTheme(button.dataset.theme, true);
        const frame = document.querySelector?.('.management-channel-card iframe');
        if (frame?.tagName === 'IFRAME') frame.src = `/painel-operacional/whatsapp-canais?theme=${button.dataset.theme}&rev=20270102-iphones-860`;
      }
    });
  }
  window.addEventListener?.('message', event => {
    if (event.origin !== location.origin || event.data?.type !== 'atual-pecas:embedded-height') return;
    const frame = document.querySelector?.('.management-channel-card iframe');
    const height = Number(event.data.height);
    if (frame?.contentWindow !== event.source || !Number.isFinite(height)) return;
    frame.style.height = `${Math.max(420, Math.min(1400, Math.ceil(height) + 2))}px`;
  });
  let savedSection = (typeof history !== 'undefined' && history.state?.atualEntry?.section) || '';
  try { if (!savedSection && typeof sessionStorage !== 'undefined') savedSection = JSON.parse(sessionStorage.getItem('atual.panel.entry') || '{}').section || ''; }
  catch (_) { /* Ignore unavailable browser storage. */ }
  const initialSection = new URLSearchParams(location.search).get('section') || savedSection;
  const automaticRoutes = new Map([
    ['bot', 'bot'], ['promos', 'promos'], ['fallback-settings', 'fallback-settings'], ['relationships', 'relationships'], ['visibility', 'visibility'],
    ['channels', 'channels'], ['bot-console', 'console']
  ]);
  const serviceForEntry = key => automaticRoutes.get(key) || (['categories', 'console'].includes(key) ? key : undefined);
  const recordTabs = [['customers', 'Clientes'], ['collaborators', 'Colaboradores'], ['suppliers', 'Fornecedores'], ['catalog', 'Catálogo']];
  const recordPurposes = {
    customers: 'Consultar e cadastrar clientes',
    collaborators: 'Gerenciar colaboradores e acessos',
    suppliers: 'Consultar e cadastrar fornecedores',
    catalog: 'Organizar o catálogo de peças'
  };
  const inventoryPurposes = {
    products: 'Consultar e editar produtos',
    shopping: 'Planejar compras para reposição',
    'supplier-exchanges': 'Acompanhar trocas com fornecedores',
    audit: 'Conferir o estoque físico',
    updates: 'Consultar o histórico de estoque'
  };
  const recordKey = key => recordTabs.some(([id]) => id === key);
  let recordTab = recordKey(initialSection) ? initialSection : '';
  const initialService = serviceForEntry(initialSection);
  let selected = initialService || initialSection === 'automatic' ? 'settings' : recordKey(initialSection) || initialSection === 'records' ? 'records' : 'inventory';
  let settingsTab = selected === 'settings' ? 'automatic' : 'general';
  let service = initialService || 'bot';
  const canManageBot = () => window.panelAuth?.can('inventory:bot.manage') === true;
  const automaticPages = () => {
    const bot = canManageBot();
    const admin = window.panelAuth?.user?.login_mode === 'admin';
    return [
      ['bot', 'Painel e respostas', bot],
      ['promos', 'Mensagens programadas', bot],
      ['fallback-settings', 'Fallbacks e atendimento', bot],
      ['categories', 'Categorias atendidas', bot || window.panelAuth?.can('inventory:catalog.manage')],
      ['relationships', 'Relacionamentos', admin],
      ['visibility', 'Produtos exibidos', bot],
      ['console', 'Testar conversa', bot],
      ['channels', 'Canais WhatsApp', allowed('channels')]
    ].filter(([key, , visible]) => visible && (!mobileStockModeActive() || key === 'console' || (key === 'categories' && window.panelAuth?.can('inventory:catalog.manage'))));
  };
  window.canOpenAutomaticEntry = key => automaticPages().some(([id]) => key === 'automatic' || serviceForEntry(key) === id);
  const settingsTabs = () => [
    ['general', 'Geral', allowed('settings')],
    ['orders', 'Pedidos e devoluções', allowed('settings')],
    ['catalog', 'Catálogo e estoque', allowed('settings') && (panelAccessCanManageAdmin() || window.panelAuth?.can('inventory:stock.manage') || window.panelAuth?.can('inventory:products.manage'))],
    ['automatic', 'Atendimento Automático', automaticPages().length > 0],
    ['backup', 'Backup', window.panelAuth?.user?.login_mode === 'admin']
  ].filter(([key, , visible]) => visible && (!mobileStockModeActive() || key === 'automatic'));
  let financeAllowed = false;
  let financeStatisticsOpen = false;
  const allowed = key => key === 'finance'
    ? financeAllowed || window.panelAuth?.user?.login_mode === 'admin'
    : key === 'channels' || key === 'statistics'
      ? window.panelAuth?.user?.login_mode === 'admin'
      : !window.panelAuth || window.panelAuth.canView(key);
  const inventoryAllowed = key => !window.panelAuth || window.panelAuth.canWorkflowSection('inventory', key);
  const currentRecordTabs = () => recordTabs.filter(([key]) =>
    ['suppliers', 'catalog'].includes(key) ? inventoryAllowed(key) : allowed(key));
  const operationTabs = () => workflowSections.inventory.filter(([key]) => !recordKey(key) && inventoryAllowed(key));
  const sectionAllowed = key => {
    if (key === 'settings') return settingsTabs().length > 0;
    if (key === 'records') return currentRecordTabs().length > 0;
    if (key === 'inventory') return allowed(key) && operationTabs().length > 0;
    return allowed(key);
  };
  window.isStatisticsSectionActive = () => state.view === 'management' && selected === 'finance'
    && (financeStatisticsOpen || !financeAllowed) && allowed('statistics');

  async function financeWorkspace() {
    if (!financeAllowed) return allowed('statistics') ? await views.statistics() : '';
    const finance = await views.finance();
    if (!allowed('statistics')) return finance;
    const expanded = financeStatisticsOpen;
    const statistics = expanded ? await embeddedStatisticsMarkup() : '';
    return finance + `<section class="finance-embedded ${expanded?'finance-embedded-open':''}">
      <h2><button class="secondary" type="button" aria-controls="finance-detailed-statistics"
        aria-expanded="${expanded}" onclick="toggleFinanceStatistics()">Estatísticas detalhadas</button></h2>
      <div id="finance-detailed-statistics" ${expanded?'':'hidden'}>${statistics}</div>
    </section>`;
  }

  window.toggleFinanceStatistics = async () => {
    if (!allowed('statistics') || selected !== 'finance') return;
    financeStatisticsOpen = !financeStatisticsOpen;
    if (financeStatisticsOpen) syncFinanceStatistics(financeDates, financeStatus.unlocked ? financeData : null);
    await render({preserveContent:true});
    const section = document.querySelector('.finance-embedded');
    if (financeStatisticsOpen) section?.scrollIntoView({block:'start'});
    section?.querySelector('button')?.focus({preventScroll:true});
  };

  views.management = async () => {
    financeAllowed = false;
    if (!mobileStockModeActive() && window.panelAuth?.user?.login_mode === 'admin') {
      try { financeAllowed = Boolean((await api('/api/admin/finance/status')).allowed); } catch (_) { /* fail closed */ }
    }
    const visible = sections.filter(([key]) => sectionAllowed(key) && (!mobileStockModeActive() || key === 'settings'));
    if (!visible.length) return '<div class="shell"><section class="card empty">Nenhuma seção de Gestão liberada.</section></div>';
    if (!visible.some(([key]) => key === selected)) selected = visible[0][0];
    const navigation = '<nav class="workflow-subnav management-section-nav" aria-label="Seções de Gestão">' + visible.map(([key, label]) =>
      '<button type="button" class="' + (selected === key ? 'active' : '') + '" aria-current="' + (selected === key ? 'page' : 'false') + '" onclick="openManagementSection(\'' + key + '\')">' + label + '</button>'
    ).join('') + '</nav>';
    let content;
    if (selected === 'records') {
      const tabs = currentRecordTabs();
      if (!tabs.some(([key]) => key === recordTab)) recordTab = '';
      const index = '<nav class="records-section-nav records-index" aria-label="Tipos de cadastro">' +
        tabs.map(([key, label]) =>
          `<button type="button" aria-current="${key === recordTab ? 'page' : 'false'}" onclick="openManagementSection('${key}')"><strong>${label}</strong>${recordTab ? '' : `<span>${recordPurposes[key]}</span>`}</button>`
        ).join('') + '</nav>';
      let detail = '';
      if (recordTab) {
        const page = recordTab === 'suppliers' ? await renderSuppliers()
          : recordTab === 'catalog' ? await renderCatalog() : await views[recordTab]();
        detail = '<div class="records-workspace" data-record-tab="' + recordTab + '">' + page + '</div>';
      }
      content = '<div class="records-layout">' + index + detail + '</div>';
    } else if (selected === 'settings') {
      const tabs = settingsTabs();
      if (!tabs.some(([key]) => key === settingsTab)) settingsTab = tabs[0][0];
      const nav = tabs.map(([key, label]) =>
        `<button type="button" class="${key === settingsTab ? 'active' : ''}" aria-current="${key === settingsTab ? 'page' : 'false'}" onclick="openSettingsTab('${key}')">${label}</button>`
      ).join('');
      let page;
      if (settingsTab === 'automatic') {
        const pages = automaticPages();
        if (!pages.some(([key]) => key === service)) service = pages[0][0];
        const serviceLabel = pages.find(([key]) => key === service)?.[1] || 'Atendimento automático';
        const options = pages.map(([key, label]) => `<option value="${key}" ${service === key ? 'selected' : ''}>${label}</option>`).join('');
        const picker = `<div class="fiori-service-picker"><label class="fiori-field-label">Selecione<select class="fiori-select" data-automatic-service aria-label="Selecione a função do atendimento" onchange="openAutomaticService(this.value)">${options}</select></label></div>`;
        let body;
        if (service === 'channels') body = '<div class="shell"><section class="card management-channel-card"><iframe title="Gerenciadores WhatsApp" onload="syncChannelPeriod()" src="/painel-operacional/whatsapp-canais?theme=' + (document.body?.dataset.apTheme || 'rose') + '&rev=20270102-iphones-860"></iframe></section></div>';
        else if (service === 'categories') body = await window.renderBotCategories();
        else if (service === 'console') body = window.renderBotConsole();
        else body = await views[service]();
        if (service === 'channels') {
          const periodPicker = '<label class="fiori-period-picker" for="fiori-periodo-dias">Período'
            + '<select id="fiori-periodo-dias" aria-label="Período de cálculo" onchange="setChannelPeriod(this.value)">'
            + '<option value="7">7 dias</option>'
            + '<option value="30" selected>30 dias</option>'
            + '<option value="90">90 dias</option>'
            + '<option value="180">6 meses</option>'
            + '<option value="365">1 ano</option>'
            + '</select></label>';
          const channelTabs = '<div class="fiori-channel-tabs" role="tablist" aria-label="Função do atendimento dos canais">'
            + '<button type="button" data-channel-tab="channels" aria-pressed="true" class="active" onclick="switchChannelPanel(\'channels\',this)">Canais</button>'
            + '<button type="button" data-channel-tab="fallbacks" aria-pressed="false" onclick="switchChannelPanel(\'fallbacks\',this)">Fallback</button>'
            + '</div>';
          page = '<div class="fiori-shellbar"><span class="fiori-logo">ATUAL PEÇAS</span><span class="fiori-title">Atendimento Automático</span></div>'
            + '<div class="fiori-content fiori-content-channels">'
            + '<div class="fiori-channels-head">' + picker + periodPicker + channelTabs + '</div>'
            + body
            + '</div>';
        } else {
          page = '<div class="fiori-shellbar"><span class="fiori-logo">ATUAL PEÇAS</span><span class="fiori-title">Atendimento Automático</span></div>'
            + '<div class="fiori-content">'
            + '<h1 class="fiori-page-title">' + serviceLabel + '</h1>'
            + '<p class="fiori-page-subtitle">Atendimento automático do WhatsApp.</p>'
            + picker + body
            + '</div>';
        }
      } else {
        page = await views.settings(settingsTab);
      }
      content = '<nav class="workflow-subnav settings-section-nav" aria-label="Seções de Configurações">' + nav + '</nav><div class="settings-workspace' + (settingsTab === 'automatic' ? ' automatic-fiori-launchpad' : '') + '" data-settings-tab="' + settingsTab + '">' + page + '</div>';
    } else {
      if (selected === 'inventory' && !operationTabs().some(([key]) => key === workflowState.inventorySection)) {
        workflowState.inventorySection = operationTabs()[0][0];
      }
      content = selected === 'finance' ? await financeWorkspace() : await views[selected]();
    }
    const back = mobileStockModeActive() ? `<button type="button" onclick="openMobileStockSection('mobile-home')">Voltar ao estoque</button>` : '';
    return '<div class="management-screen" data-management-section="' + selected + '" data-inventory-section="' + (selected === 'inventory' ? workflowState.inventorySection : '') + '"><div class="management-nav-wrap">' + back + navigation + '</div>' + content + '</div>';
  };

  window.isAutomaticServiceActive = key => state.view === 'management' && selected === 'settings' && settingsTab === 'automatic' && service === key;
  window.openAutomaticService = key => {
    if (!automaticPages().some(([id]) => id === key)) return;
    service = key;
    return window.openSettingsTab('automatic');
  };
  window.setChannelPeriod = value => {
    const days = Number(value);
    if (![7, 30, 90, 180, 365].includes(days)) return;
    const iframe = document.querySelector('.management-channel-card iframe');
    if (iframe && iframe.contentWindow && typeof iframe.contentWindow.mudarPeriodo === 'function') {
      iframe.contentWindow.mudarPeriodo(days);
    }
  };
  window.syncChannelPeriod = () => {
    const select = document.getElementById('fiori-periodo-dias');
    if (select) window.setChannelPeriod(select.value);
  };
  window.switchChannelPanel = (key, button) => {
    if (!['channels', 'fallbacks'].includes(key)) return;
    document.querySelectorAll('.fiori-channel-tabs button[data-channel-tab]').forEach(tab => {
      const active = tab.dataset.channelTab === key;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-pressed', String(active));
    });
    const iframe = document.querySelector('.management-channel-card iframe');
    if (iframe && iframe.contentWindow && typeof iframe.contentWindow.switchChannelPanel === 'function') {
      iframe.contentWindow.switchChannelPanel(key);
    }
  };
  window.openSettingsTab = key => {
    if (automaticRoutes.has(key)) return window.openAutomaticService(automaticRoutes.get(key));
    if (!settingsTabs().some(([tab]) => tab === key)) return;
    settingsTab = key;
    return window.openManagementSection('settings');
  };

  window.openManagementSection = key => {
    if (automaticRoutes.has(key)) return window.openAutomaticService(automaticRoutes.get(key));
    if (key === 'records') recordTab = '';
    if (recordKey(key)) {
      if (mobileStockModeActive() || !currentRecordTabs().some(([id]) => id === key)) return;
      recordTab = key;
      key = 'records';
    }
    if (key === 'statistics') {
      if (!allowed('statistics')) return;
      financeStatisticsOpen = true;
      key = 'finance';
    }
    if (!sections.some(([candidate]) => candidate === key) || !sectionAllowed(key)) return;
    if (key === 'finance' && (selected !== 'finance' || state.view !== 'management')) financeRanking = 'products';
    if (key !== 'finance') financeStatisticsOpen = false;
    selected = key;
    if (state.view === 'management') return render();
    return setView('management');
  };
  const priorSetView = setView;
  setView = function (view) {
    if (automaticRoutes.has(view)) return window.openAutomaticService(automaticRoutes.get(view));
    if (!mobileStockModeActive() && recordKey(view)) return window.openManagementSection(view);
    if (!mobileStockModeActive() && sections.some(([key]) => key === view)) {
      if (!sectionAllowed(view)) return priorSetView(view);
      selected = view;
      return priorSetView('management');
    }
    return priorSetView(view);
  };

  const priorRender = render;
  render = async function (options = {}) {
    const focusedTab = document.activeElement?.closest?.('.management-section-nav button, .records-section-nav button, .settings-section-nav button, [data-automatic-service]');
    const focusSelector = focusedTab?.matches('[data-automatic-service]') ? '[data-automatic-service]'
      : focusedTab?.closest('.records-section-nav') ? '.records-section-nav [aria-current="page"]'
      : focusedTab?.closest('.settings-section-nav') ? '.settings-section-nav [aria-current="page"]'
      : '.management-section-nav [aria-current="page"]';
    const sectionAtStart = selected;
    await priorRender(options);
    if (state.view !== 'management') return;
    if (focusedTab && !focusedTab.isConnected && selected === sectionAtStart && document.activeElement === document.body) {
      document.querySelector(focusSelector)?.focus({preventScroll: true});
    }
    const title = document.querySelector('.topbar h1');
    const catalogLabel = document.querySelector('.records-workspace .catalog-menu [aria-pressed="true"]')?.textContent.trim();
    if (title) title.textContent = selected === 'inventory'
      ? `Produtos e estoque · ${inventoryPurposes[workflowState.inventorySection] || workflowSections.inventory.find(([key]) => key === workflowState.inventorySection)?.[1] || 'Estoque'}`
      : selected === 'records' ? (recordTab ? recordPurposes[recordTab] + (recordTab === 'catalog' && catalogLabel ? ' · ' + catalogLabel : '') : 'Cadastros de pessoas, empresas e produtos')
      : selected === 'settings'
        ? (settingsTab === 'automatic' ? 'Configurações' : 'Configurações · ' + (settingsTabs().find(([key]) => key === settingsTab)?.[1] || 'Geral'))
        : selected === 'finance'
          ? 'Financeiro e estatísticas'
          : sections.find(([key]) => key === selected)?.[1] || 'Gestão';
    const currentTitle = selected === 'settings' && settingsTab === 'automatic'
      ? (automaticPages().find(([key]) => key === service)?.[1] || '')
      : title?.textContent?.split(' · ').at(-1)?.trim();
    document.querySelectorAll?.('.management-screen .shell h2, .records-workspace .supplier-page h2, .automatic-fiori-launchpad .fiori-content h2').forEach(heading => {
      heading.classList.toggle('management-repeated-heading', heading.textContent.trim() === currentTitle);
    });
  };
})();

let financeStatus = {configured:false,unlocked:false};
let financeDates = {};
let financeData = null;
let financeChartMetric = 'products';
let financeChartStyle = 'bars';
let financeRanking = 'products';
const financeRankings = {
  products:'Produtos mais vendidos',
  least_products:'Produtos menos vendidos',
  customers:'Clientes por vendas brutas',
  sellers:'Vendedores por vendas brutas',
  products_devolucao:'Produtos mais devolvidos',
  products_troca:'Produtos mais trocados',
  bot_rankings:'Produtos mais consultados no bot',
  customers_devolucao:'Clientes que mais devolvem',
  customers_troca:'Clientes que mais trocam'
};
views.finance = async () => {
  financeStatus = await api('/api/admin/finance/status');
  if (!financeStatus.allowed) return '<div class="shell finance-shell"><section class="card">Acesso não autorizado.</section></div>';
  const passwordButton = financePasswordButton();
  if (!financeStatus.unlocked) {
    const form = financeStatus.configured ? `<form class="finance-login-form" onsubmit="unlockFinance(event)">
      <label for="finance-password">Senha do Financeiro</label>
      <input id="finance-password" class="input" type="password" name="password" autocomplete="current-password" aria-describedby="finance-login-error" required>
      <p id="finance-login-error" class="finance-login-error" role="alert" hidden></p>
      <button class="primary" type="submit">Entrar</button>
    </form>` : '';
    return `<div class="shell finance-shell finance-login-shell">
      <section class="finance-login" aria-labelledby="finance-login-title">
        <h2 id="finance-login-title">Acesso ao Financeiro</h2>
        <p>${financeStatus.configured ? 'Informe a senha para acessar o Financeiro.' : 'Crie uma senha para proteger o acesso aos dados financeiros.'}</p>
        ${form}
        <div class="finance-login-password-action">${passwordButton}</div>
      </section>
    </div>`;
  }
  const query = new URLSearchParams(Object.entries(financeDates).filter(([,v])=>v));
  const data = await api(`/api/admin/finance/report?${query}`);
  if (financeRanking === 'bot_rankings') await loadFinanceBotRanking(data);
  financeData = data;
  return financeReportMarkup(data);
};

function financePasswordButton() {
  return `<button class="secondary" type="button" onclick="financePasswordDialog()">${financeStatus.configured?'Trocar senha':'Criar senha do financeiro'}</button>`;
}

function financeSummaryMarkup(data) {
  const returns = data.returns || {};
  const credits = data.credits || {};
  const currency = value => Number(value || 0).toLocaleString('pt-BR', {style:'currency',currency:'BRL'});
  const count = Number(returns.count || 0);
  const positive = Number(credits.positive_customers || 0);
  return `<section class="finance-summary" aria-label="Resumo financeiro">
    <article class="finance-summary-card">
      <h3>Vendas brutas</h3>
      <strong>${currency(data.gross)}</strong>
      <small>Pagamentos das vendas entregues no período</small>
    </article>
    <article class="finance-summary-card">
      <h3>Devoluções</h3>
      <strong>${count.toLocaleString('pt-BR')} ${count===1?'registro':'registros'}</strong>
      <small>Peças devolvidas ao estoque · Valor original ${currency(returns.value)}</small>
    </article>
    <article class="finance-summary-card finance-summary-credit">
      <h3><button class="secondary" type="button" onclick="openFinanceCredits()">Banco de Créditos</button></h3>
      <strong>${currency(credits.balance)} <span>em saldo atual</span></strong>
      <small>${positive.toLocaleString('pt-BR')} ${positive===1?'cliente':'clientes'} com saldo · ${currency(credits.generated)} gerados no período, em toda a loja</small>
    </article>
  </section>`;
}

function financeReportMarkup(data) {
  const passwordButton = financePasswordButton();
  const select=(name,items,label)=>`<select class="input" name="${name}" aria-label="${label}"><option value="">${label}</option>${items.map(i=>`<option value="${esc(i.id)}" ${financeDates[name]===i.id?'selected':''}>${esc(i.name)}</option>`).join('')}</select>`;
  return `<div class="shell finance-shell"><section class="card finance-report">
    <form class="finance-filters" onsubmit="filterFinance(event)">
      <div class="finance-filter-toolbar">
        <div class="finance-period">
          <label>De <input class="input" name="from_date" type="date" value="${esc(data.from_date)}"></label>
          <label>Até <input class="input" name="to_date" type="date" value="${esc(data.to_date)}"></label>
        </div>
        <button class="secondary finance-filter-toggle" type="button" aria-controls="finance-filter-options" aria-expanded="false" onclick="this.setAttribute('aria-expanded', this.getAttribute('aria-expanded') === 'false')">Filtros</button>
        <div class="finance-filter-options" id="finance-filter-options">${select('category_id',data.options.categories,'Categorias')}${select('supplier_id',data.options.suppliers,'Fornecedores')}${select('brand_id',data.options.brands,'Fabricantes')}${select('manufacturer_id',data.options.manufacturers,'Marcas de peça')}${select('quality_level_id',data.options.qualities,'Qualidades')}${select('seller_id',data.options.sellers,'Vendedores')}</div>
        <div class="finance-actions">
          <button class="primary" type="submit">Consultar</button>
          ${passwordButton}
          <button class="secondary" type="button" onclick="lockFinance()">Bloquear</button>
        </div>
      </div>
    <p class="finance-filter-feedback" role="alert" hidden></p></form>
    ${financeSummaryMarkup(data)}
    <div class="finance-statistics">
      <section aria-labelledby="finance-ranking-title" data-finance-ranking>${financeRankingMarkup(data)}</section>
      <section class="finance-analysis" aria-labelledby="finance-chart-title">
    <div class="finance-chart-controls"><h3 id="finance-chart-title">Vendas brutas</h3><select class="input" aria-label="Indicador do gráfico financeiro" onchange="setFinanceChart('metric',this.value)"><option value="products" ${financeChartMetric==='products'?'selected':''}>Produto</option><option value="sellers" ${financeChartMetric==='sellers'?'selected':''}>Vendedor</option><option value="customers" ${financeChartMetric==='customers'?'selected':''}>Cliente</option></select><select class="input" aria-label="Tipo de gráfico financeiro" onchange="setFinanceChart('style',this.value)"><option value="bars" ${financeChartStyle==='bars'?'selected':''}>Barras</option><option value="columns" ${financeChartStyle==='columns'?'selected':''}>Colunas</option><option value="line" ${financeChartStyle==='line'?'selected':''}>Linha</option></select></div><div id="finance-chart">${financeChartMarkup(data)}</div>
    <form class="toolbar finance-cost-search" onsubmit="searchFinanceCosts(event)"><h3>Cadastro de custo</h3><input class="input" name="search" minlength="2" placeholder="Produto ou código" aria-label="Produto ou código" required><button class="secondary">Pesquisar custos</button></form><div id="finance-cost-results"></div>
    <details class="finance-report-note"><summary>Critérios dos valores</summary>
      <p>${esc(data.uncosted_items)} item(ns) sem custo histórico e ${esc(data.unpriced_items)} sem preço pago. Vendas brutas consideram os valores pagos. Devoluções, impostos e despesas ficam fora desse total.</p>
    </details>
      </section>
    </div>
    </section></div>`;
}
function financeRankingMarkup(data) {
  const active = financeRanking;
  const units = value => Number(value).toLocaleString('pt-BR', {maximumFractionDigits:3});
  const money = value => Number(value || 0).toLocaleString('pt-BR',{style:'currency',currency:'BRL'});
  const rows = active === 'products' ? data.products.filter(item => Number(item.units)>0)
    : (data[active] || data.movement_rankings?.[active] || []);
  const leader = active === 'products' ? rows[0] : null;
  const columns = active === 'bot_rankings' ? [['Linha / modelo','name'],['Consultas','operations']]
    : active.endsWith('_troca') || active.endsWith('_devolucao')
      ? (active.startsWith('products') ? [['Código','code'],['Produto','name'],['Unid.','units'],['Registros','operations']]
        : [['Cliente','name'],['Registros','operations'],['Unid.','units']])
      : [...(active.includes('products') ? [['Código','code'],['Produto','name']]
        : [[active==='customers'?'Cliente':'Vendedor','name']]),['Unid.','units'],['Vendas brutas','gross']];
  const results = rows.map(item => `<tr>${columns.map(([,key]) => `<td class="${['units','operations','gross'].includes(key)?'finance-ranking-number':''}">${esc(key==='gross'?money(item[key]):['units','operations'].includes(key)?units(item[key]):item[key]||'—')}</td>`).join('')}</tr>`).join('');
  return `<div class="finance-ranking-header"><h3 id="finance-ranking-title" aria-live="polite">${financeRankings[active]}</h3>
    <button class="secondary" type="button" onclick="openFinanceRankingSettings()" aria-label="Configurar ranking" title="Configurar ranking">⚙</button></div>
    ${leader ? `<div class="finance-leader"><div><span>Campeão de vendas</span><strong>${esc(leader.name)}</strong></div>
    <div class="finance-leader-units"><strong>${units(leader.units)}</strong><span>${Number(leader.units)===1?'unidade vendida':'unidades vendidas'}</span></div></div>` : ''}
    ${active==='bot_rankings'?'<p class="sub">Cotações com linha ou modelo identificado. Este ranking considera apenas o filtro de período.</p>':''}
    ${active==='bot_rankings' && data.botRankingError ? '<p role="alert">A consulta do bot falhou. Clique em Consultar para tentar novamente.</p>'
      : active==='bot_rankings' && !data.bot_rankings ? '<p role="status">Carregando ranking do bot...</p>'
      : table(columns.map(([heading])=>heading),results ||
        `<tr><td colspan="${columns.length}" class="empty">Nenhum registro para este ranking no período.</td></tr>`)}`;
}

function openFinanceRankingSettings() {
  modal('Configurar ranking', `<form class="finance-ranking-picker" onsubmit="applyFinanceRanking(event)">
    <label class="field-label">Ranking exibido <select class="input" name="ranking">
      ${Object.entries(financeRankings).map(([key,label]) => `<option value="${key}" ${financeRanking===key?'selected':''}>${label}</option>`).join('')}
    </select></label><div class="toolbar"><button class="primary" type="submit">Aplicar</button>
    <button class="secondary" type="button" onclick="this.closest('.modal-back').remove()">Cancelar</button></div>
  </form>`);
  document.querySelector('.finance-ranking-picker select')?.focus();
}

async function loadFinanceBotRanking(data) {
  const query = new URLSearchParams({from_date:data.from_date,to_date:data.to_date});
  try {
    data.bot_rankings = await api(`/api/admin/finance/bot-ranking?${query}`);
    data.botRankingError = false;
  } catch {
    data.botRankingError = true;
  }
}

async function applyFinanceRanking(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const target = document.querySelector('[data-finance-ranking]');
  const data = financeData;
  form.closest('.modal-back').remove();
  if (!target || !data || !Object.hasOwn(financeRankings,form.elements.ranking.value)) return;
  financeRanking = form.elements.ranking.value;
  target.innerHTML = financeRankingMarkup(data);
  target.querySelector('button')?.focus();
  if (financeRanking !== 'bot_rankings' || data.bot_rankings) return;
  await loadFinanceBotRanking(data);
  if (financeRanking === 'bot_rankings' && data === financeData && target.isConnected) {
    const hadFocus = target.contains(document.activeElement);
    target.innerHTML = financeRankingMarkup(data);
    if (hadFocus) target.querySelector('button')?.focus();
  }
}

function financePasswordDialog() {
  const current=financeStatus.configured?'<label class="field-label">Senha atual<input class="input" type="password" name="current_password" required></label>':'';
  modal('Senha do financeiro',`<form onsubmit="saveFinancePassword(event)">${current}<label class="field-label">Nova senha (mínimo 8 caracteres)<input class="input" type="password" name="password" minlength="8" maxlength="256" required></label><label class="field-label">Confirme a senha<input class="input" type="password" name="confirm_password" minlength="8" maxlength="256" required></label><button class="primary">Salvar senha</button></form>`);
}
async function saveFinancePassword(event) {
  event.preventDefault(); const form=event.currentTarget; const data=Object.fromEntries(new FormData(form));
  if(data.password!==data.confirm_password) return showToast('As senhas não coincidem.');
  delete data.confirm_password; if(!data.current_password)delete data.current_password;
  try { await api('/api/admin/finance/password',{method:'POST',body:JSON.stringify(data)}); form.reset(); document.querySelector('.modal-back')?.remove(); await render(); } catch(e) { showToast(e.message); }
}
async function unlockFinance(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const field = form.elements.password;
  const button = form.querySelector('[type="submit"]');
  const error = form.querySelector('.finance-login-error');
  if (button.disabled) return;
  button.disabled = true;
  error.hidden = true;
  field.removeAttribute('aria-invalid');
  try {
    await api('/api/admin/finance/unlock', {method:'POST',body:JSON.stringify({password:field.value})});
  } catch (failure) {
    error.hidden = false;
    error.textContent = failure.message;
    field.setAttribute('aria-invalid', 'true');
    field.focus();
    field.select();
    button.disabled = false;
    return;
  }
  form.reset();
  try { await render(); }
  finally { button.disabled = false; }
}
async function lockFinance(){ try { await api('/api/admin/finance/lock',{method:'POST',body:'{}'}); financeData=null; financeRanking='products'; await render(); } catch(e) { showToast(e.message); } }
async function filterFinance(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('[type="submit"]');
  const feedback = form.querySelector('.finance-filter-feedback');
  if (button.disabled) return;
  const filters = Object.fromEntries(new FormData(form));
  const dayCount = (Date.parse(filters.to_date) - Date.parse(filters.from_date)) / 86400000 + 1;
  if (Number.isFinite(dayCount) && (dayCount < 1 || dayCount > 366)) {
    feedback.hidden = false;
    feedback.textContent = 'Escolha um período em ordem cronológica de até 366 dias.';
    return;
  }
  button.disabled = true;
  feedback.hidden = true;
  try {
    const query = new URLSearchParams(Object.entries(filters).filter(([,value])=>value));
    const data = await api(`/api/admin/finance/report?${query}`);
    if (financeRanking === 'bot_rankings') await loadFinanceBotRanking(data);
    if (!form.isConnected) return;
    const expanded = form.querySelector('.finance-filter-toggle').getAttribute('aria-expanded');
    const shell = form.closest('.finance-shell');
    financeDates = filters;
    financeData = data;
    shell.outerHTML = financeReportMarkup(data);
    const replacement = document.querySelector('.finance-report');
    replacement.querySelector('.finance-filter-toggle').setAttribute('aria-expanded', expanded);
    replacement.querySelector('.finance-filters [type="submit"]').focus({preventScroll:true});
    const statistics = document.querySelector('.finance-embedded-open #finance-detailed-statistics');
    if (statistics) {
      syncFinanceStatistics(filters, data);
      const markup = await embeddedStatisticsMarkup();
      if (statistics.isConnected && markup) statistics.innerHTML = markup;
    }
  } catch (error) {
    if (form.isConnected) {
      feedback.hidden = false;
      feedback.textContent = error.message;
    }
  } finally {
    button.disabled = false;
  }
}
function financeChartMarkup(data){
  const series = financeChartMetric === 'products' ? data?.gross_products || data?.products : data?.[financeChartMetric];
  const points=(Array.isArray(series)?series:[]).map(x=>({label:String(x.name||'Não registrado'),value:Number(x.gross)})).filter(x=>Number.isFinite(x.value)&&x.value>0).slice(0,10);
  if(!points.length)return '<p class="sub">Nenhuma venda registrada para este gráfico no período.</p>';
  const money=v=>v.toLocaleString('pt-BR',{style:'currency',currency:'BRL'});
  return financialSeriesChart(points, financeChartStyle, money);
}

function financialSeriesChart(points, style, format) {
  const max = Math.max(1, ...points.map(point => point.value));
  if(style==='bars'){
    return `<ul class="finance-bars" aria-label="Gráfico de barras">${points.map(point => `<li>
      <span>${esc(point.label)}</span><span class="finance-bar-track" aria-hidden="true"><i style="width:${(point.value / max * 100).toFixed(2)}%"></i></span>
      <strong>${esc(format(point.value))}</strong></li>`).join('')}</ul>`;
  }
  const columns = style === 'columns';
  const x = index => 24 + (index + .5) * (492 / points.length);
  const y = point => 138 - point.value / max * 112;
  const barWidth = Math.min(54, 255 / points.length);
  const marks = points.map((point,index) => columns
    ? `<rect x="${x(index)-barWidth/2}" y="${y(point)}" width="${barWidth}" height="${138-y(point)}" rx="2"/>`
    : `<circle cx="${x(index)}" cy="${y(point)}" r="4"/>`).join('');
  const line = !columns && points.length > 1
    ? `<polyline fill="none" stroke="currentColor" stroke-width="2" points="${points.map((point,index)=>`${x(index)},${y(point)}`).join(' ')}"/>` : '';
  return `<svg class="finance-plot" aria-hidden="true" viewBox="0 0 540 160">
    <path d="M24 138H516" fill="none" stroke="#92979a"/>
    ${line}<g fill="currentColor">${marks}</g>
    ${points.map((_,index) => `<text x="${x(index)}" y="154" text-anchor="middle">${index+1}</text>`).join('')}
  </svg><ol class="finance-chart-data" aria-label="Valores do gráfico">
    ${points.map(point => `<li><span>${esc(point.label)}</span><strong>${esc(format(point.value))}</strong></li>`).join('')}
  </ol>`;
}
function setFinanceChart(kind,value){
  if(kind==='metric'&&['products','sellers','customers'].includes(value))financeChartMetric=value;
  if(kind==='style'&&['bars','columns','line'].includes(value))financeChartStyle=value;
  const target=document.querySelector('#finance-chart');if(target&&financeData)target.innerHTML=financeChartMarkup(financeData);
}
async function searchFinanceCosts(event){
  event.preventDefault(); const search=event.currentTarget.elements.search.value.trim();
  const target=document.querySelector('#finance-cost-results');
  if(!target)return;
  const requestId=(target._financeCostRequestId||0)+1; target._financeCostRequestId=requestId;
  try { const data=await api(`/api/admin/finance/products?${new URLSearchParams({search})}`);
    if(!target.isConnected||document.querySelector('#finance-cost-results')!==target||target._financeCostRequestId!==requestId)return;
    target.innerHTML=table(['Código','Produto','Venda','Custo','Ação'],data.products.map(p=>`<tr><td>${esc(p.product_code||'—')}</td><td>${esc(p.name)}</td><td>${esc(p.price??'—')}</td><td><input class="input" type="number" min="0" step="0.01" aria-label="Custo de ${esc(p.name)}" value="${esc(p.cost??'')}"></td><td><button class="secondary" type="button" data-id="${esc(p.id)}" data-version="${esc(p.updated_at)}" onclick="saveFinanceCost(this)">Salvar custo</button></td></tr>`).join(''));
  } catch(e){if(target.isConnected&&document.querySelector('#finance-cost-results')===target&&target._financeCostRequestId===requestId)showToast(e.message);}
}
async function saveFinanceCost(button){
  if(button._financeCostSaving||button.disabled)return;
  const input=button.closest('tr').querySelector('input'); const value=input.value.trim();
  const wasDisabled=input.disabled; button._financeCostSaving=true;button.disabled=true;input.disabled=true;
  let canSaveAgain=false;
  try {
    const result=await api(`/api/admin/finance/products/${encodeURIComponent(button.dataset.id)}/cost`,{method:'PATCH',body:JSON.stringify({cost:value===''?null:value,expected_updated_at:button.dataset.version})});
    if(!result?.updated_at){showToast('Custo salvo. Atualize a busca antes de fazer outra altera\u00e7\u00e3o.');return;}
    button.dataset.version=result.updated_at;canSaveAgain=true;showToast('Custo atualizado.');
  } catch(e){showToast(`${e.message || 'Falha ao salvar custo.'} Confira o valor atualizado antes de repetir.`);}
  finally {button._financeCostSaving=false;button.disabled=!canSaveAgain;input.disabled=wasDisabled;}
}

// Dados financeiros e de clientes estão disponíveis apenas para administração.
let statisticsRequestId = 0;
let statisticsFilters = {};
let statisticsData = null;
let statisticsDataFilterSignature = null;
let statisticsMetric = 'best';
let statisticsChart = 'bars';
let statisticsOffset = 0;
let statisticsProtection = {configured:false,enabled:false,unlocked:true};

const statisticsMetricNames = {
  best:'Produtos mais vendidos', least:'Produtos menos vendidos', returns:'Devoluções e trocas',
  sellers:'Vendas por vendedor', clients:'Clientes frequentes', declining:'Clientes com queda de compras',
  daily:'Vendas por dia', weekly:'Vendas por semana', monthly:'Vendas por mês', weekday:'Vendas por dia da semana'
};
const statisticsNum = value => Number(value || 0).toLocaleString('pt-BR', {maximumFractionDigits: 2});
const statisticsMoney = value => Number(value || 0).toLocaleString('pt-BR', {style:'currency',currency:'BRL'});
const statisticsOptions = (items, selected, placeholder) => `<option value="">${esc(placeholder)}</option>${items.map(item => `<option value="${esc(item.id)}" ${String(selected||'')===String(item.id)?'selected':''}>${esc(item.name)}</option>`).join('')}`;

function syncFinanceStatistics(filters, data) {
  statisticsFilters = {...statisticsFilters,
    from_date:data?.from_date || filters.from_date || '',
    to_date:data?.to_date || filters.to_date || '',
    category_id:filters.category_id || '', supplier_id:filters.supplier_id || '',
    seller:filters.seller_id ? 'id:' + filters.seller_id : ''
  };
  statisticsOffset = 0;
}

async function embeddedStatisticsMarkup() {
  try { return await views.statistics(); }
  catch (error) { return `<p class="finance-embedded-message" role="alert">${esc(error.message)}</p>`; }
}

views.statistics = async () => {
  const requestId = ++statisticsRequestId;
  const filters = { ...statisticsFilters };
  const offset = statisticsOffset;
  const isCurrent = () => requestId === statisticsRequestId && offset === statisticsOffset && JSON.stringify(filters) === JSON.stringify(statisticsFilters) && (typeof window.isStatisticsSectionActive !== 'function' || window.isStatisticsSectionActive());
  const protection = await api('/api/admin/statistics/password');
  if (!isCurrent()) return '';
  statisticsProtection = protection;
  if (!statisticsProtection.unlocked) {
    const message = statisticsProtection.configured ? 'Digite a senha para visualizar as estatísticas.' : 'Defina uma senha para proteger e liberar as estatísticas.';
    const unlock = statisticsProtection.configured ? `<form class="toolbar" onsubmit="unlockStatistics(event)"><input class="input" type="password" name="password" aria-label="Senha das estatísticas" autocomplete="current-password" required><button class="primary" type="submit">Entrar</button></form>` : '';
    return `<div class="shell statistics-shell"><section class="card"><div class="toolbar"><h2>Estatísticas</h2><button class="secondary" type="button" onclick="showStatisticsPasswordDialog()">Senha</button></div><p>${message}</p>${unlock}</section></div>`;
  }
  const query = new URLSearchParams(Object.entries(filters).filter(([,value]) => String(value||'').trim()));
  query.set('offset',String(offset));
  const data = await api(`/api/admin/commercial-statistics?${query}`);
  if (!isCurrent()) return '';
  statisticsData = data;
  statisticsFilters.from_date = data.from_date;
  statisticsFilters.to_date = data.to_date;
  statisticsDataFilterSignature = JSON.stringify(statisticsFilters);
  const sellerOptions = [{id:'none',name:'Não registrado'},...data.seller_options];
const selectedReportLabel = (items, value) => (items || []).find(item => String(item.id) === String(value))?.name || value;
  const reportFilters = [
    statisticsFilters.search ? 'Produto/código: ' + statisticsFilters.search : '',
    statisticsFilters.category_id ? 'Categoria: ' + selectedReportLabel(data.categories, statisticsFilters.category_id) : '',
    statisticsFilters.supplier_id ? 'Fornecedor: ' + selectedReportLabel(data.suppliers, statisticsFilters.supplier_id) : '',
    statisticsFilters.seller ? 'Vendedor: ' + selectedReportLabel(sellerOptions, statisticsFilters.seller) : ''
  ].filter(Boolean);
  const statisticsReportMetadata = '<div class="statistics-print-meta"><p><b>Período:</b> ' + esc(data.from_date) + ' a ' + esc(data.to_date) + '</p><p><b>Filtros:</b> ' + (reportFilters.length ? reportFilters.map(esc).join(' · ') : 'Nenhum filtro adicional') + '</p></div>';
  return `<div class="shell statistics-shell"><style>
@media screen {.statistics-print-meta {display:none}}
@media print {
  @page { size: A4 landscape; margin: 12mm; }
  body * { visibility: hidden !important; }
  .statistics-shell, .statistics-shell * { visibility: visible !important; }
  .statistics-shell { position: absolute !important; inset: 0 !important; width: 100% !important; max-width: none !important; margin: 0 !important; }
  .statistics-shell .card { border: 0 !important; box-shadow: none !important; }
  .statistics-shell .statistics-filters, .statistics-shell .statistics-controls,
  .statistics-shell .statistics-print-trigger, .statistics-shell .toolbar button,
  .statistics-shell #statistics-results .toolbar { display: none !important; }
  .statistics-print-meta { display: block !important; }
  .statistics-chart { break-inside: avoid; }
  .statistics-shell table { width: 100%; font-size: 9pt; }
  .statistics-shell tr { break-inside: avoid; }
}</style><section class="card statistics-report"><div class="toolbar statistics-heading"><h2>Estatísticas</h2><button class="secondary statistics-print-trigger" type="button" onclick="printStatisticsReport()">Imprimir / salvar PDF</button><button class="secondary" type="button" onclick="showStatisticsPasswordDialog()">Senha</button>${statisticsProtection.enabled ? '<button class="secondary" type="button" onclick="lockStatistics()">Bloquear</button>' : ''}</div><form class="statistics-filters" onsubmit="applyStatisticsFilters(event)">
      <input class="input" type="date" name="from_date" aria-label="Data inicial" value="${esc(data.from_date)}" required>
      <input class="input" type="date" name="to_date" aria-label="Data final" value="${esc(data.to_date)}" required>
      <input class="input stats-search" name="search" aria-label="Produto ou código" placeholder="Produto ou código" value="${esc(statisticsFilters.search||'')}">
      <select class="input" name="category_id" aria-label="Categoria">${statisticsOptions(data.categories,statisticsFilters.category_id,'Todas as categorias')}</select>
      <select class="input" name="supplier_id" aria-label="Fornecedor atual">${statisticsOptions(data.suppliers,statisticsFilters.supplier_id,'Todos os fornecedores')}</select>
      <select class="input" name="seller" aria-label="Vendedor">${statisticsOptions(sellerOptions,statisticsFilters.seller,'Todos os vendedores')}</select>
      <button class="primary" type="submit">Filtrar</button><button class="secondary" type="button" onclick="clearStatisticsFilters()">Limpar</button>
    </form>${statisticsReportMetadata}
      <section class="statistics-summary" aria-label="Resumo das estatísticas">
        <article class="finance-summary-card"><h3>Vendas brutas</h3><strong>${statisticsMoney(data.summary.gross)}</strong>
          <small>${statisticsNum(data.summary.orders)} pedido(s) entregue(s) · ${statisticsNum(data.summary.units)} unidade(s) vendida(s)</small></article>
        <article class="finance-summary-card"><h3>Devoluções e trocas</h3><strong>${statisticsNum(data.summary.returns)} devolvida(s)</strong>
          <small>${statisticsNum(data.summary.exchanges)} unidade(s) trocada(s)</small></article>
      </section>
      <div class="statistics-controls"><select class="input" aria-label="Indicador" onchange="changeStatisticsMetric(this.value)">${Object.entries(statisticsMetricNames).map(([key,label])=>`<option value="${key}" ${statisticsMetric===key?'selected':''}>${esc(label)}</option>`).join('')}</select>
      <select class="input" aria-label="Tipo de gráfico" onchange="changeStatisticsChart(this.value)"><option value="bars" ${statisticsChart==='bars'?'selected':''}>Barras horizontais</option><option value="columns" ${statisticsChart==='columns'?'selected':''}>Colunas</option><option value="line" ${statisticsChart==='line'?'selected':''}>Linha</option></select></div>
      <div id="statistics-results">${statisticsResultsMarkup()}</div>
      <details class="statistics-criteria"><summary>Critérios dos indicadores</summary>
        <p>Vendas usam o valor pago dos itens entregues. Devoluções e trocas usam os movimentos concluídos no período. Categoria e fornecedor são os vínculos atuais. O total pode incluir pedidos de teste. ${data.summary.unpriced_items ? `${esc(data.summary.unpriced_items)} item(ns) sem preço pago ficaram fora do total. ` : ''}</p>
        <p>A frequência dos clientes considera compras entregues no período atual e no anterior. Vendedor ausente aparece como “Não registrado”.</p>
      </details>
    </section></div>`;
};

function showStatisticsPasswordDialog() {
  const current = statisticsProtection.configured ? '<label class="field-label">Senha atual<input class="input" type="password" name="current_password" autocomplete="current-password" required></label>' : '';
  const enabled=Boolean(statisticsProtection.enabled);
  const toggle=statisticsProtection.configured ? `<button class="secondary" type="button" onclick="showStatisticsProtectionDialog(${!enabled})">${enabled?'Desativar proteção':'Ativar proteção'}</button>` : '';
  modal('Senha das estatísticas', `<p>Proteção ${enabled?'ativada':'desativada'}. O acesso administrativo continua obrigatório.</p>${toggle}<form onsubmit="saveStatisticsPassword(event)">${current}<label class="field-label">Nova senha (mínimo 8 caracteres)<input class="input" type="password" name="password" minlength="8" maxlength="256" autocomplete="new-password" required></label><label class="field-label">Confirmar nova senha<input class="input" type="password" name="confirm_password" minlength="8" maxlength="256" autocomplete="new-password" required></label><div class="toolbar"><button class="primary" type="submit">${statisticsProtection.configured?'Trocar senha':'Salvar e ativar'}</button><button class="secondary" type="button" onclick="this.closest('.modal-back').remove()">Cancelar</button></div></form>`);
}

async function saveStatisticsPassword(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form));
  if (data.password !== data.confirm_password) return showToast('As senhas não coincidem.');
  delete data.confirm_password;
  if (!data.current_password) delete data.current_password;
  data.activate = !statisticsProtection.configured;
  try {
    await api('/api/admin/statistics/password',{method:'POST',body:JSON.stringify(data)});
    form.reset(); document.querySelector('.modal-back')?.remove();
    showToast('Senha das estatísticas salva.'); await render();
  } catch(error) { showToast(error.message); }
}

function showStatisticsProtectionDialog(enabled) {
  document.querySelector('.modal-back:last-child')?.remove();
  modal(enabled?'Ativar proteção':'Desativar proteção', `<form onsubmit="saveStatisticsProtection(event,${enabled})"><label class="field-label">Senha das estatísticas<input class="input" type="password" name="password" autocomplete="current-password" required></label><div class="toolbar"><button class="primary" type="submit">${enabled?'Ativar':'Desativar'}</button><button class="secondary" type="button" onclick="this.closest('.modal-back').remove()">Cancelar</button></div></form>`);
}

async function saveStatisticsProtection(event,enabled) {
  event.preventDefault(); const form=event.currentTarget;
  try {
    await api('/api/admin/statistics/protection',{method:'POST',body:JSON.stringify({enabled,password:form.elements.password.value})});
    form.reset(); form.closest('.modal-back')?.remove(); statisticsData=null;
    showToast(enabled?'Proteção ativada.':'Proteção desativada.'); await render();
  } catch(error) { showToast(error.message); }
}

async function unlockStatistics(event) {
  event.preventDefault(); const form=event.currentTarget;
  try {
    await api('/api/admin/statistics/unlock',{method:'POST',body:JSON.stringify({password:form.elements.password.value})});
    form.reset(); await render();
  } catch(error) { showToast(error.message); }
}

async function lockStatistics() {
  try { await api('/api/admin/statistics/lock',{method:'POST',body:'{}'}); statisticsData=null; await render(); }
  catch(error) { showToast(error.message); }
}

function applyStatisticsFilters(event) {
  event.preventDefault();
  const filters = Object.fromEntries([...new FormData(event.currentTarget)].filter(([,value])=>String(value).trim()));
  const days = (Date.parse(filters.to_date) - Date.parse(filters.from_date)) / 86400000 + 1;
  if (days < 1 || days > 366) return showToast('Escolha um período em ordem cronológica de até 366 dias.');
  return updateStatisticsFilters(filters);
}

function updateStatisticsFilters(filters) {
  statisticsFilters = filters;
  statisticsOffset = 0;
  if (document.querySelector('.finance-embedded-open') && financeStatus.unlocked) {
    financeDates = {...financeDates, from_date:filters.from_date, to_date:filters.to_date,
      category_id:filters.category_id || '', supplier_id:filters.supplier_id || '',
      seller_id:filters.seller?.startsWith('id:') ? filters.seller.slice(3) : ''};
  }
  return render({preserveContent:true});
}
async function printStatisticsReport() {
  const reportWindow = window.open('', '_blank');
  if (!reportWindow) return showToast('Permita abrir a nova janela para imprimir ou salvar o PDF.');
  try {
    if (!statisticsData) throw new Error('Consulte as estatísticas antes de gerar o relatório.');
    const printData = statisticsData;
    const printFilters = { ...statisticsFilters };
    if (statisticsDataFilterSignature !== JSON.stringify(printFilters)) throw new Error('Aguarde a consulta atual antes de imprimir.');
    const printMetric = statisticsMetric;
    const isPrintCurrent = () => statisticsData === printData && statisticsMetric === printMetric && JSON.stringify(statisticsFilters) === JSON.stringify(printFilters) && (typeof window.isStatisticsSectionActive !== 'function' || window.isStatisticsSectionActive());
    if (!isPrintCurrent()) throw new Error('A tela mudou. Consulte as estat\u00edsticas novamente antes de imprimir.');
    const pages = {
      best: ['best_products', 'best_products'],
      least: ['least_products', 'products'],
      returns: ['return_products', 'return_products'],
      sellers: ['sellers', 'sellers'],
      clients: ['frequent_clients', 'clients'],
      declining: ['declining_clients', 'declining_clients']
    };
    let reportData = { ...statisticsData };
    const page = pages[printMetric];
    if (page) {
      const total = Number(statisticsData.totals?.[page[1]] || 0);
      const rows = [];
      const query = new URLSearchParams(Object.entries(printFilters).filter(([, value]) => String(value || '').trim()));
      for (let offset = 0; offset < total; offset += 30) {
        query.set('offset', String(offset));
        const result = await api('/api/admin/commercial-statistics?' + query.toString());
        if (!isPrintCurrent()) throw new Error('Os filtros ou a tela mudaram. Consulte novamente antes de imprimir.');
        rows.push(...(result[page[0]] || []));
      }
      reportData = { ...statisticsData, [page[0]]: rows };
    }
    const originalData = statisticsData;
    const originalOffset = statisticsOffset;
    let resultsMarkup;
    try {
      statisticsData = reportData;
      statisticsOffset = 0;
      resultsMarkup = statisticsResultsMarkup();
    } finally {
      statisticsData = originalData;
      statisticsOffset = originalOffset;
    }
    const sourceCard = document.querySelector('.statistics-shell .card');
    if (!sourceCard) throw new Error('A área de estatísticas não está aberta.');
    const reportCard = sourceCard.cloneNode(true);
    const results = reportCard.querySelector('#statistics-results');
    if (!results) throw new Error('Os dados do relatório não estão disponíveis.');
    results.innerHTML = resultsMarkup;
    reportCard.querySelector('.statistics-filters')?.remove();
    reportCard.querySelector('.statistics-controls')?.remove();
    reportCard.querySelectorAll('.statistics-print-meta').forEach(node => node.remove());
    reportCard.querySelectorAll('.toolbar button').forEach(button => button.remove());
    reportCard.querySelectorAll('#statistics-results .toolbar').forEach(toolbar => toolbar.remove());
    const findLabel = (items, value) => (items || []).find(item => String(item.id) === String(value))?.name || value;
    const filters = [
      statisticsFilters.search ? 'Produto/código: ' + statisticsFilters.search : '',
      statisticsFilters.category_id ? 'Categoria: ' + findLabel(statisticsData.categories, statisticsFilters.category_id) : '',
      statisticsFilters.supplier_id ? 'Fornecedor: ' + findLabel(statisticsData.suppliers, statisticsFilters.supplier_id) : '',
      statisticsFilters.seller ? 'Vendedor: ' + findLabel([{id:'none',name:'Não registrado'}, ...statisticsData.seller_options], statisticsFilters.seller) : ''
    ].filter(Boolean);
    const metadata = document.createElement('div');
    metadata.className = 'statistics-print-meta';
    metadata.innerHTML = '<p><b>Período:</b> ' + esc(statisticsData.from_date) + ' a ' + esc(statisticsData.to_date) + '</p><p><b>Filtros:</b> ' + (filters.length ? filters.map(esc).join(' · ') : 'Nenhum filtro adicional') + '</p>';
    const summary = reportCard.querySelector('.statistics-summary');
    if (summary) reportCard.insertBefore(metadata, summary);
    else reportCard.prepend(metadata);
    const container = document.createElement('div');
    container.className = 'statistics-shell';
    container.appendChild(reportCard);
    const style = reportWindow.document.createElement('style');
    style.textContent = '@page{size:A4 landscape;margin:12mm}body{font-family:Arial,sans-serif;color:#111;margin:0}.statistics-shell{max-width:none;width:100%}.statistics-shell .card{border:0;box-shadow:none}.statistics-print-meta{display:block;margin:8px 0}.statistics-chart{break-inside:avoid}.statistics-chart svg{width:100%;max-height:48mm}.statistics-summary{display:flex;gap:10mm}.statistics-summary strong,.statistics-summary small{display:block}table{border-collapse:collapse;width:100%;font-size:9pt}th,td{border:1px solid #999;padding:4px;text-align:left}tr{break-inside:avoid}';
    reportWindow.document.head.appendChild(style);
    reportWindow.document.title = 'Relatório de estatísticas — Atual Peças';
    reportWindow.document.body.replaceChildren(container);
    reportWindow.focus();
    reportWindow.addEventListener('afterprint', () => reportWindow.close(), { once: true });
    reportWindow.print();
  } catch (error) {
    reportWindow.close();
    showToast(error.message);
  }
}
async function openCollaboratorStatistics(staffId) {
  financeDates = {...financeDates, seller_id:String(staffId)};
  syncFinanceStatistics(financeDates, financeStatus.unlocked ? financeData : null);
  document.querySelector('.modal-back')?.remove();
  await window.openManagementSection('statistics');
  document.querySelector('.finance-embedded-open')?.scrollIntoView({block:'start'});
}
function clearStatisticsFilters() { return updateStatisticsFilters({}); }
function changeStatisticsMetric(value) { if (statisticsMetricNames[value]) { statisticsMetric=value; statisticsOffset=0; render(); } }
function changeStatisticsChart(value) { if (['bars','columns','line'].includes(value)) { statisticsChart=value; updateStatisticsResults(); } }
function updateStatisticsResults() { const target=document.querySelector('#statistics-results'); if(target)target.innerHTML=statisticsResultsMarkup(); }
function changeStatisticsPage(direction) { statisticsOffset=Math.max(0,statisticsOffset+direction*30); render(); }

function statisticsSeries(metric, data) {
  if (metric==='best' || metric==='least' || metric==='returns') {
    const rows=metric==='best'?data.best_products:metric==='least'?data.least_products:data.return_products;
    return rows.map(x=>({label:x.name,value:Number(metric==='returns'?Number(x.returns)+Number(x.exchanges):x.units)}));
  }
  if (metric==='sellers') return data.sellers.map(x=>({label:x.name,value:Number(x.units)}));
  if (metric==='clients' || metric==='declining') return (metric==='clients'?data.frequent_clients:data.declining_clients).map(x=>({label:x.name,value:Math.abs(Number(metric==='clients'?x.current:x.difference))}));
  const buckets={};
  for(const item of data.daily) {
    const d=new Date(`${item.date}T12:00:00Z`); let key=item.date;
    if(metric==='monthly') key=item.date.slice(0,7);
    if(metric==='weekly') { const delta=(d.getUTCDay()+6)%7;d.setUTCDate(d.getUTCDate()-delta);key=d.toISOString().slice(0,10); }
    if(metric==='weekday') key=String((d.getUTCDay()+6)%7);
    buckets[key]=(buckets[key]||0)+Number(item.units);
  }
  const days=['Segunda','Terça','Quarta','Quinta','Sexta','Sábado','Domingo'];
  return Object.keys(buckets).sort().map(key=>({label:metric==='weekday'?days[Number(key)]:key,value:buckets[key]}));
}

function statisticsChartMarkup(series) {
  const points = series.slice(0,10);
  return points.length ? financialSeriesChart(points, statisticsChart, statisticsNum)
    : '<p class="sub">Sem dados para o gráfico neste período.</p>';
}

function statisticsResultsMarkup() {
  const data=statisticsData;if(!data)return '';
  const series=statisticsSeries(statisticsMetric,data);
  let headers=[],rows='';
  if(['best','least','returns'].includes(statisticsMetric)) {
    const products=statisticsMetric==='best'?data.best_products:statisticsMetric==='least'?data.least_products:data.return_products;
    headers=['Código','Produto','Categoria','Vendidos','Valor bruto','Devolvidos','Trocados'];
    rows=products.map(p=>`<tr><td>${esc(p.code)}</td><td><b>${esc(p.name)}</b></td><td>${esc(p.category)}</td><td>${esc(statisticsNum(p.units))}</td><td>${esc(statisticsMoney(p.gross))}${p.unpriced?' · incompleto':''}</td><td>${esc(statisticsNum(p.returns))}</td><td>${esc(statisticsNum(p.exchanges))}</td></tr>`).join('');
  } else if(statisticsMetric==='sellers') {
    headers=['Vendedor','Pedidos','Unidades','Vendas brutas','Devolvidas','Trocadas'];rows=data.sellers.map(p=>`<tr><td>${esc(p.name)}</td><td>${esc(statisticsNum(p.orders))}</td><td>${esc(statisticsNum(p.units))}</td><td>${esc(statisticsMoney(p.gross))}</td><td>${esc(statisticsNum(p.returns))}</td><td>${esc(statisticsNum(p.exchanges))}</td></tr>`).join('');
  } else if(['clients','declining'].includes(statisticsMetric)) {
    headers=['Cliente','Compras no período','Período anterior','Diferença'];const clients=statisticsMetric==='clients'?data.frequent_clients:data.declining_clients;rows=clients.map(p=>`<tr><td>${esc(p.name)}</td><td>${esc(statisticsNum(p.current))}</td><td>${esc(statisticsNum(p.previous))}</td><td>${esc(statisticsNum(p.difference))}</td></tr>`).join('');
  } else { headers=['Período','Unidades vendidas'];rows=series.map(p=>`<tr><td>${esc(p.label)}</td><td>${esc(statisticsNum(p.value))}</td></tr>`).join(''); }
  const totalKey=({best:'best_products',least:'products',returns:'return_products',sellers:'sellers',clients:'clients',declining:'declining_clients'})[statisticsMetric];
  const total=totalKey?Number(data.totals[totalKey]||0):0;
  const pages=totalKey?pageSelect(total, 30, statisticsOffset, 'changeStatisticsPage(this.selectedIndex - Number(this.dataset.page))'):'';
  return `<section class="statistics-ranking"><h3>${esc(statisticsMetricNames[statisticsMetric])}</h3>${table(headers,rows)}${pages}</section>
    <section class="statistics-chart" aria-label="Gráfico do indicador"><h3>Gráfico · até 10 resultados da página</h3>${statisticsChartMarkup(series)}</section>`;
}
