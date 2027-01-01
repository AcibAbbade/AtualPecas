/* Painel do BOT — dashboard, normalizacao e gestao de fallbacks. */
(function () {
  'use strict';
  const esc = value => String(value == null ? '' : value)
    .replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const apiBot = (path, options) => api(path, options);
  const fmtData = value => value ? new Intl.DateTimeFormat('pt-BR', {
    timeZone: 'America/Sao_Paulo', dateStyle: 'short', timeStyle: 'short'
  }).format(new Date(value)) : '—';

  function fallbackRecords(page, offset) {
    const items = page.items || [];
    const total = Number(page.total || 0);
    const rows = items.map((item, index) => `<button type="button" class="secondary" aria-pressed="${index === 0}" onclick="botSelectFallback(this)" data-record="${index}"><b>${esc(item.gatilho || 'Sem gatilho')}</b><small>${esc(fmtData(item.occurred_at))}</small></button>`).join('');
    const details = items.map((item, index) => `<article data-detail="${index}" ${index ? 'hidden' : ''}><h4>Detalhes do registro</h4><dl>${[['Mensagem', item.mensagem], ['Gatilho', item.gatilho], ['Telefone', item.telefone], ['Sessão', item.session], ['Data e hora', fmtData(item.occurred_at)]].map(([label, value]) => `<dt>${label}</dt><dd>${esc(value || '—')}</dd>`).join('')}</dl>${item.gatilho || item.mensagem ? `<button type="button" class="secondary" data-trigger="${esc(item.gatilho || item.mensagem)}" data-example="${esc(item.mensagem || item.gatilho)}" data-associations="${esc((item.regras_associadas || []).join(','))}" onclick="botEditReaction(this)">${item.regras_associadas?.length ? 'Editar resposta associada' : 'Associar resposta'}</button>` : ''}</article>`).join('');
    const pager = offset || total > items.length ? pageSelect(total, 20, offset, "botFallbackPage(this,Number(this.value) * 20)") : '';
    const tester = window.canOpenAutomaticEntry?.('console') ? `<button type="button" class="secondary" onclick="openAutomaticService('console')">Testar conversa</button>` : '';
    return `${items.length ? `<div class="bot-fallback-split"><div class="bot-fallback-list" aria-label="Fallbacks coletados">${rows}</div><div class="bot-fallback-details" aria-live="polite">${details}</div></div>` : '<p>Nenhum fallback registrado.</p>'}${pager}${tester}<p role="status"></p>`;
  }

  window.botSelectFallback = button => {
    const panel = button.closest('.bot-fallback-records');
    panel.querySelectorAll('[data-record]').forEach(row => row.setAttribute('aria-pressed', String(row === button)));
    panel.querySelectorAll('[data-detail]').forEach(detail => { detail.hidden = detail.dataset.detail !== button.dataset.record; });
  };

  window.botFallbackPage = async (button, offset) => {
    const panel = button.closest('.bot-fallback-records');
    if (panel.getAttribute('aria-busy') === 'true') return;
    panel.setAttribute('aria-busy', 'true');
    try {
      const page = await apiBot('/api/bot/fallbacks?limit=20&offset=' + offset);
      panel.innerHTML = fallbackRecords(page, offset);
      panel.querySelector('[data-record], button:enabled')?.focus();
    } catch (error) {
      panel.querySelector('[role="status"]').textContent = 'Falha ao carregar registros. ' + error.message;
    } finally {
      panel.removeAttribute('aria-busy');
    }
  };
  window.renderBotDashboard = async function () {
    const [dash, aliases, fallbacks, regras, analise, promos, footer] = await Promise.all([
      apiBot('/api/bot/dashboard'),
      apiBot('/api/bot/product-aliases'),
      apiBot('/api/bot/fallbacks?limit=20&offset=0'),
      apiBot('/api/bot/keyword-rules'),
      apiBot('/api/bot/fallbacks/analysis?days=7'),
      apiBot('/api/promotional-programs').catch(() => []),
      apiBot('/api/bot/footer').catch(() => ({ texto: '', padrao: '' }))
    ]);
    keywordRules = regras.items || [];
    const metricas = [
      ['Produtos ativos', dash.produtos_ativos], ['Telas ativas', dash.telas_ativas],
      ['Baterias ativas', dash.baterias_ativas], ['Apelidos ativos', dash.aliases_ativos],
      ['Fallbacks 24h', dash.fallbacks_24h], ['Fallbacks total', dash.fallbacks_total]
    ].map(([label, valor]) => `<div class="bot-metric"><small>${esc(label)}</small><b>${esc(valor)}</b></div>`).join('');
    const aliasRows = aliases.length ? aliases.map(a => `<tr><td>${esc(a.product_code)}</td><td>${esc(a.product_name)}</td><td>${esc(a.alias)}</td><td><button class="secondary small-button" type="button" onclick="botDeleteAlias(${Number(a.id)},this)">Remover</button></td></tr>`).join('') : '<tr><td colspan="4" class="empty">Nenhum apelido cadastrado.</td></tr>';

    const kwRows = (regras.items || []).length ? regras.items.map(r => `<tr><td>${esc(r.tipo === 'agradecimento' ? 'Agradecimento' : 'Reação')}</td><td><span class="ap-cell-clamp" title="${esc((r.chaves || []).join(', '))}">${esc((r.chaves || []).join(', '))}</span></td><td><span class="ap-cell-clamp" title="${esc(r.resposta)}">${esc(r.resposta)}</span></td><td><button class="secondary small-button" type="button" onclick="botToggleKeywordRule('${esc(r.id)}',${r.enabled ? 'false' : 'true'})">${r.enabled ? 'Desativar' : 'Ativar'}</button></td><td><button class="secondary small-button" type="button" data-rule="${esc(r.id)}" onclick="botEditReaction(this)">Editar</button><button class="secondary small-button" type="button" onclick="botDeleteKeywordRule('${esc(r.id)}')">Remover</button></td></tr>`).join('') : '<tr><td colspan="5" class="empty">Nenhuma regra cadastrada.</td></tr>';
    const diasHtml = (analise.diarios || []).length ? analise.diarios.map(d => `<tr><td>${esc(d.dia)}</td><td>${esc(d.total)}</td><td>${esc(d.clientes)}</td></tr>`).join('') : '<tr><td colspan="3" class="empty">Sem fallbacks no período.</td></tr>';
    const sugHtml = (analise.sugestoes || []).length ? analise.sugestoes.slice(0, 8).map(s => `<tr><td><button class="secondary small-button" type="button" data-trigger="${esc(s.gatilho)}" data-associations="${esc((s.regras_associadas || []).join(','))}" onclick="botEditReaction(this)">${esc(s.gatilho)}</button></td><td>${esc(s.total)}</td><td>${s.coberto ? 'Já coberto' : esc(s.sugestao)}</td></tr>`).join('') : '<tr><td colspan="3" class="empty">Sem sugestões no período.</td></tr>';
    setTimeout(() => { try { botPromoStatsAll(); } catch (e) {} }, 120);
    return `<section class="card bot-dashboard"><div class="toolbar products-heading"><div><h2>Painel e respostas</h2><p class="sub">Revise mensagens sem resposta, ajuste as regras de atendimento e confira os apelidos do catálogo.</p></div></div>
      <div class="bot-metrics">${metricas}</div>
      <nav class="bot-review-pages" aria-label="Seções do painel de respostas">${[['fallbacks','Mensagens coletadas'],['rules','Respostas'],['aliases','Apelidos de produtos'],['reports','Resumo da coleta'],['promos','Mensagens programadas'],['footer','Rodapé']].map(([key,label])=>`<button type="button" data-bot-tab="${key}" aria-pressed="${currentBotPage===key}" onclick="botReviewPage(this.dataset.botTab,this)">${label}</button>`).join('')}</nav>
      <div class="bot-grid">
        <section class="bot-card bot-fallback-panel" data-bot-page="fallbacks" ${currentBotPage==='fallbacks'?'':'hidden'}><h3>Fallbacks coletados</h3><p class="sub">Total registrado: <b>${esc(dash.fallbacks_total)}</b></p>
          <div class="bot-fallback-records">${fallbackRecords(fallbacks, 0)}</div>
          <button type="button" class="secondary" onclick="openAutomaticService('fallback-settings')">Configurar coleta</button>
        </section>
        <section class="bot-card" data-bot-page="aliases" ${currentBotPage==='aliases'?'':'hidden'}><h3>Normalização de produtos</h3><p class="sub">Escolha um produto e informe apelidos que o cliente costuma usar.</p>
          <form class="bot-search" onsubmit="botSearchProducts(event)"><input class="input" name="search" placeholder="Buscar produto por nome ou código" required><button class="primary" type="submit">Buscar</button></form>
          <div id="botProductResults" class="bot-results"></div>
          <form id="botAliasForm" class="bot-alias-form" hidden onsubmit="botSaveAliases(event)"><input type="hidden" name="product_id"><p class="sub" id="botProdutoSelecionado"></p><label class="field-label">Apelidos (um por linha ou separados por vírgula)<textarea class="input" name="aliases" rows="3" required></textarea></label><p><button class="primary" type="submit">Salvar apelidos</button></p></form>
          <div class="table-wrap"><table class="table"><thead><tr><th>Código</th><th>Produto</th><th>Apelido</th><th></th></tr></thead><tbody>${aliasRows}</tbody></table></div>
        </section>

        <section class="bot-card" data-bot-page="rules" ${currentBotPage==='rules'?'':'hidden'}><h3>Palavras-chave · reações e agradecimentos</h3><p class="sub">Cadastre uma palavra ou várias (uma por linha). <b>Igual</b> exige a mensagem exata; <b>Contém</b> reconhece a expressão dentro da frase. A resposta do bot é a que você definir. Aplicação em até 5 segundos.</p>
          <button type="button" class="primary" onclick="botEditReaction(this)">Nova resposta</button>
          <div class="table-wrap"><table class="table"><thead><tr><th>Tipo</th><th>Palavras-chave</th><th>Resposta</th><th>Situação</th><th>Ações</th></tr></thead><tbody>${kwRows}</tbody></table></div>
        </section>
        <section class="bot-card" data-bot-page="reports" ${currentBotPage==='reports'?'':'hidden'}><h3>Análise diária do coletor de fallbacks</h3><p class="sub">Período: <b>${esc(analise.dias)}</b> dia(s) · <b>${esc(analise.total_periodo)}</b> fallback(s). Horários em Brasília. Use os gatilhos frequentes para criar respostas personalizadas.</p>
          <div class="table-wrap"><table class="table"><thead><tr><th>Dia</th><th>Fallbacks</th><th>Clientes</th></tr></thead><tbody>${diasHtml}</tbody></table></div>
          <div class="table-wrap"><table class="table"><thead><tr><th>Gatilho frequente</th><th>Qtd.</th><th>Sugestão</th></tr></thead><tbody>${sugHtml}</tbody></table></div>
        </section>
        <section class="bot-card" data-bot-page="promos" ${currentBotPage==='promos'?'':'hidden'}><h3>Mensagens programadas</h3><p class="sub">Até 5 mensagens independentes, cada uma com texto, imagem, datas, horário e estatísticas próprias. O bot entrega automaticamente junto às respostas dos clientes durante o período/horário configurado (horário de Brasília), respeitando frequência e canal — nunca em massa. <b>Salvar</b> guarda; <b>Salvar e programar</b> ativa (se a data inicial for futura, começa sozinho nela); <b>Pausar</b> interrompe.</p>
          <div id="botPromoArea">${(promos || []).map(p => botPromoCard(p)).join('')}</div>
        </section>
        <section class="bot-card" data-bot-page="footer" ${currentBotPage==='footer'?'':'hidden'}><h3>Rodapé das respostas encontradas</h3>
          <p class="sub">Esta mensagem é <b>permanente e obrigatória</b>: sempre aparece no rodapé das respostas encontradas do catálogo e <b>não pode ser removida nem desativada</b>. Edite o texto abaixo e clique em Salvar. A alteração vale em até 1 minuto.</p>
          <label class="field-label">Texto do rodapé (obrigatório)<textarea class="input" id="botFooterTexto" rows="4" maxlength="2000">${esc((footer && footer.texto) || '')}</textarea></label>
          <p class="sub">Dica: use *asteriscos* para negrito no WhatsApp.</p>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button type="button" class="primary" onclick="botFooterSalvar()">Salvar rodapé</button>
            <button type="button" class="secondary" data-padrao="${esc((footer && footer.padrao) || '')}" onclick="botFooterRestaurar(this)">Restaurar texto padrão</button>
          </div>
        </section>
      </div>
    </section>`;
  };

  window.botSearchProducts = async function (event) {
    event.preventDefault();
    const termo = String(new FormData(event.target).get('search') || '').trim();
    const alvo = document.getElementById('botProductResults');
    if (!alvo || !termo) return;
    alvo.innerHTML = '<p class="sub">Buscando…</p>';
    try {
      const j = await apiBot('/api/products?search=' + encodeURIComponent(termo) + '&limit=30&offset=0&active=true');
      const itens = j.items || [];
      alvo.innerHTML = itens.length ? `<div class="bot-pick-list">${itens.map(p => `<button type="button" class="bot-pick" onclick="botPickProduct('${esc(p.id)}',this)"><b>${esc(p.name)}</b><small>${esc(p.product_code || '')}</small></button>`).join('')}</div>` : '<p class="empty">Nenhum produto encontrado.</p>';
    } catch (error) { alvo.innerHTML = `<p class="empty">${esc(error.message)}</p>`; }
  };

  window.botPickProduct = function (id, button) {
    const form = document.getElementById('botAliasForm');
    if (!form || !button) return;
    form.querySelector('[name="product_id"]').value = id;
    document.getElementById('botProdutoSelecionado').textContent = 'Produto: ' + (button.querySelector('b')?.textContent || '');
    form.hidden = false;
  };

  window.botSaveAliases = async function (event) {
    event.preventDefault();
    const dados = new FormData(event.target);
    const apelidos = String(dados.get('aliases') || '').split(/[\n,]+/).map(x => x.trim()).filter(Boolean);
    if (!apelidos.length) return;
    try {
      const r = await apiBot('/api/bot/product-aliases', { method: 'POST', body: JSON.stringify({ product_id: dados.get('product_id'), aliases: apelidos }) });
      showToast(`${r.gravados} apelido(s) salvo(s)`);
      await refreshService();
    } catch (error) { showToast(error.message); }
  };

  window.botDeleteAlias = async function (id) {
    try { await apiBot('/api/bot/product-aliases/' + id, { method: 'DELETE' }); await refreshService(); }
    catch (error) { showToast(error.message); }
  };

  views['fallback-settings'] = async function () {
    const settings = await apiBot('/api/bot/settings');
    const on = settings.fallback_coleta;
    return `<div class="bot-grid bot-settings-grid">
      <section class="card bot-card"><h3>Coleta de fallbacks</h3>
        <p>Registra mensagens que o bot não reconheceu para revisão pelo operador.</p>
        <p role="status">Coleta <strong>${on ? 'ativada' : 'pausada'}</strong></p>
        <button type="button" class="primary" onclick="botSetColeta(this,${!on})">${on ? 'Pausar coleta' : 'Iniciar coleta'}</button></section>
      <section class="card bot-card"><h3>Revisão do atendimento</h3>
        <p>Abra uma mensagem coletada para preparar uma resposta por palavra-chave.</p>
        <button type="button" class="secondary" onclick="openAutomaticService('bot')">Abrir painel de respostas</button></section>
      <section class="card bot-card"><h3>Histórico da coleta</h3>
        <div class="bot-actions"><button class="secondary" type="button" onclick="botExportFallbacks()">Exportar CSV</button>
        <button class="secondary" type="button" onclick="botClearFallbacks()">Limpar registros</button></div></section></div>`;
  };

  window.botClearFallbacks = async function () {
    if (!window.confirm('Apagar todos os registros de fallback?')) return;
    try { const r = await apiBot('/api/bot/fallbacks', { method: 'DELETE' }); showToast(`${r.removidos} registro(s) removido(s)`); await refreshService(); }
    catch (error) { showToast(error.message); }
  };

  window.botExportFallbacks = function () {
    const token = document.cookie.split(';').map(x => x.trim()).find(x => x.startsWith('atual_panel_csrf='))?.split('=').slice(1).join('=') || '';
    fetch('/api/bot/fallbacks/export', { headers: { 'X-CSRF-Token': decodeURIComponent(token) } })
      .then(r => { if (!r.ok) throw new Error('Falha ao exportar o histórico (' + r.status + ').'); return r.blob(); }).then(b => { const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = 'fallbacks_bot.csv'; a.click(); URL.revokeObjectURL(a.href); })
      .catch(e => showToast(e.message));
  };

  window.botSetColeta = async function (button, enabled) {
    button.disabled = true;
    try {
      await apiBot('/api/bot/settings', { method: 'PATCH', body: JSON.stringify({ fallback_coleta: enabled }) });
      await refreshService();
    } catch (error) {
      showToast(error.message);
    } finally {
      button.disabled = false;
    }
  };

  let keywordRules = [];
  const remembered = new WeakMap();
  function draftStore() {
    const user = window.panelAuth?.user;
    if (!user || typeof user !== 'object') return null;
    if (!remembered.has(user)) remembered.set(user,new Map());
    return remembered.get(user);
  }
  let currentBotPage = 'fallbacks';
  window.botReviewPage = function(key, button) {
    currentBotPage=key;
    const root=button.closest('.bot-dashboard');
    for(const panel of root.querySelectorAll('[data-bot-page]')) panel.hidden=panel.dataset.botPage!==key;
    for(const tab of root.querySelectorAll('[data-bot-tab]')) tab.setAttribute('aria-pressed',String(tab.dataset.botTab===key));
  };
  window.botEditReaction = function(button) {
    const id=button.dataset.rule || '';
    const trigger=button.dataset.trigger || '';
    const example=button.dataset.example || trigger;
    const ids=(button.dataset.associations || '').split(',').filter(Boolean);
    const matching=id ? keywordRules.filter(r=>r.id===id) : keywordRules.filter(r=>ids.includes(r.id));
    let rule=matching[0];
    const dialog=document.createElement('dialog');
    dialog.className='modal bot-rule-dialog';
    dialog.setAttribute('aria-label','Configurar resposta do bot');
    dialog.innerHTML=`<header class="modal-head"><h2></h2><button type="button" data-close aria-label="Fechar">×</button></header>
      <form class="bot-rule-fields">
      ${example?`<section class="bot-rule-example"><strong>Mensagem coletada</strong><p>${esc(example)}</p></section>`:''}
      ${matching.length>1?`<label>Regra associada<select class="input" data-match>${matching.map(r=>`<option value="${esc(r.id)}">${esc(r.chaves.join(', '))} · ${r.enabled?'Ativa':'Pausada'}</option>`).join('')}</select></label>`:''}
      <div class="bot-rule-conditions"><label>Tipo<select class="input" name="tipo"><option value="reacao">Reação</option><option value="agradecimento">Agradecimento</option></select></label>
      <label>Reconhecer por<select class="input" name="match_mode"><option value="exato">Mensagem igual</option><option value="contem">Mensagem contém</option></select></label>
      <label>Prioridade<input class="input" name="prioridade" type="number" min="1" max="999" required></label></div>
      <label>Gatilhos · um por linha<textarea class="input" name="chaves" rows="2" required></textarea></label>
      <label>Resposta do bot<textarea class="input" name="resposta" rows="3" required></textarea></label>
      <p class="sub" data-help></p><div data-preview hidden><strong>Prévia da resposta</strong><p data-preview-text></p></div>
      <p role="status"></p><footer class="bot-actions"><button type="button" class="secondary" data-preview-button>Ver prévia</button>
      <button type="submit" class="primary" disabled></button><button type="button" class="secondary" data-close>Cancelar</button></footer></form>`;
    document.body.append(dialog);
    const form=dialog.querySelector('form');
    const fields=form.elements;
    const preview=form.querySelector('[data-preview]');
    const save=form.querySelector('[type=submit]');
    const status=form.querySelector('[role=status]');
    const key=()=>rule?'rule:'+rule.id+':'+rule.atualizado_em:'new:'+trigger;
    function resetPreview(){preview.hidden=true;save.disabled=true;status.textContent='';}
    function fill(){
      const saved=draftStore()?.get(key());
      fields.tipo.value=rule?.tipo || 'reacao';
      fields.tipo.disabled=Boolean(rule);
      fields.match_mode.value=rule?.match_mode || 'exato';
      fields.prioridade.value=rule?.prioridade ?? 100;
      fields.chaves.value=rule ? rule.chaves.join('\n') : trigger;
      fields.resposta.value=rule?.resposta || '';
      if(saved) for(const [name,value] of Object.entries(saved))fields[name].value=value;
      dialog.querySelector('h2').textContent=rule?'Editar resposta':'Nova resposta';
      form.querySelector('[data-help]').textContent=(rule&&!rule.enabled?'A regra está pausada. ':'')+'Entre regras do mesmo tipo, o menor número de prioridade vem primeiro.';
      save.textContent=rule?'Salvar alterações':'Ativar resposta';
      resetPreview();
    }
    form.oninput=e=>{
      if(e.target.matches('[data-match]'))return;
      const data=Object.fromEntries(new FormData(form));
      draftStore()?.set(key(),data);resetPreview();
    };
    const picker=form.querySelector('[data-match]');
    if(picker)picker.onchange=()=>{rule=matching.find(r=>r.id===picker.value);fill();};
    form.querySelector('[data-preview-button]').onclick=()=>{
      if(!form.reportValidity())return;
      if(!fields.chaves.value.trim()||!fields.resposta.value.trim()){status.textContent='Informe o gatilho e a resposta.';return;}
      preview.querySelector('[data-preview-text]').textContent=fields.resposta.value.trim();
      preview.hidden=false;save.disabled=false;
    };
    form.onsubmit=async e=>{
      e.preventDefault();
      if(save.disabled||preview.hidden||form.dataset.saving)return;
      const data={tipo:fields.tipo.value,chaves:fields.chaves.value.split(/\r?\n/).map(v=>v.trim()).filter(Boolean),resposta:fields.resposta.value.trim(),match_mode:fields.match_mode.value,prioridade:Number(fields.prioridade.value)};
      if(data.chaves.length>50){status.textContent='Use até 50 gatilhos por regra.';return;}
      if(rule)data.if_updated_at=rule.atualizado_em;
      else if(trigger){data.fallback_gatilho=trigger;data.fallback_mensagem=example;}
      form.dataset.saving='1';save.disabled=true;
      try {
        await apiBot('/api/bot/keyword-rules'+(rule?'/'+encodeURIComponent(rule.id):''),{method:rule?'PATCH':'POST',body:JSON.stringify(data)});
        draftStore()?.delete(key());dialog.close();showToast('Resposta salva.');await refreshService();
      } catch(error){status.textContent=error.message;save.disabled=false;}
      finally{delete form.dataset.saving;}
    };
    dialog.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>{if(!form.dataset.saving)dialog.close();});
    dialog.addEventListener('cancel',e=>{if(form.dataset.saving)e.preventDefault();});
    dialog.addEventListener('close',()=>dialog.remove(),{once:true});
    fill();dialog.showModal();fields.resposta.focus();
  };

  window.botDeleteKeywordRule = async function (id) {
    if (!window.confirm('Remover esta regra de resposta do atendimento?')) return;
    try {
      await apiBot('/api/bot/keyword-rules/' + encodeURIComponent(id), { method: 'DELETE' });
      await refreshService();
    } catch (error) { showToast(error.message); }
  };

  window.botToggleKeywordRule = async function (id, enabled) {
    try {
      await apiBot('/api/bot/keyword-rules/' + encodeURIComponent(id), {
        method: 'PATCH', body: JSON.stringify({ enabled: enabled === true || enabled === 'true' })
      });
      await refreshService();
    } catch (error) { showToast(error.message); }
  };

  window.botAddQualitySupplier = async function (event) {
    event.preventDefault();
    const d = new FormData(event.target);
    try {
      await apiBot('/api/quality-suppliers', { method:'POST', body: JSON.stringify({
        quality_id: d.get('quality_id'), supplier_id: d.get('supplier_id'), is_default: !!d.get('is_default')
      })});
      await refreshService();
    } catch (error) { showToast(error.message); }
  };

  window.botDeleteQualitySupplier = async function (qualityId, supplierId) {
    try {
      await apiBot('/api/quality-suppliers/' + encodeURIComponent(qualityId) + '/' + encodeURIComponent(supplierId), { method:'DELETE' });
      await refreshService();
    } catch (error) { showToast(error.message); }
  };

  /* Telas em Configurações: Bot e Relacionamentos (entidades + vínculos). */
  window.views = window.views || {};
  views.bot = renderBotDashboard;

  views.relationships = async function () {
    const [qualidades, fornecedores, pares] = await Promise.all([
      apiBot('/api/qualities'), apiBot('/api/suppliers'), apiBot('/api/quality-suppliers')
    ]);
    const qHtml = qualidades.length ? qualidades.map(q => `<tr><td>${esc(q.name)}</td><td>${esc(q.products)}</td><td>${q.active ? 'Ativo' : 'Inativo'}</td></tr>`).join('') : '<tr><td colspan="3" class="empty">Nenhuma qualidade.</td></tr>';
    const sHtml = fornecedores.length ? fornecedores.map(x => `<tr><td>${esc(x.name)}</td><td>${esc(x.product_count ?? '')}</td><td>${x.active ? 'Ativo' : 'Inativo'}</td></tr>`).join('') : '<tr><td colspan="3" class="empty">Nenhum fornecedor.</td></tr>';
    const pHtml = pares.length ? pares.map(par => `<tr><td>${esc(par.quality)}</td><td>${esc(par.supplier)}</td><td>${par.is_default ? 'Sim' : '—'}</td><td><button class="secondary small-button" type="button" onclick="botDeleteQualitySupplier('${esc(par.quality_id)}','${esc(par.supplier_id)}')">Remover</button></td></tr>`).join('') : '<tr><td colspan="4" class="empty">Nenhum vínculo.</td></tr>';
    const opcoesQ = qualidades.map(q => `<option value="${esc(q.id)}">${esc(q.name)}</option>`).join('');
    const opcoesS = fornecedores.map(x => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('');
    return `<section class="card"><div class="toolbar"><h2>Relacionamentos</h2></div><p class="sub">Entidades (qualidades e fornecedores) e os vínculos entre elas. Uma qualidade pode ter vários fornecedores; um fornecedor pode ter várias qualidades.</p>
      <div class="bot-grid">
        <section class="bot-card"><h3>Qualidades de peças</h3><form class="bot-search" onsubmit="relAddQuality(event)"><input class="input" name="name" placeholder="Nova qualidade" required><button class="primary" type="submit">Adicionar</button></form><div class="table-wrap"><table class="table"><thead><tr><th>Qualidade</th><th>Produtos</th><th>Situação</th></tr></thead><tbody>${qHtml}</tbody></table></div></section>
        <section class="bot-card"><h3>Fornecedores cadastrados</h3><p class="sub">Cadastre e edite em Cadastros → Fornecedores.</p><div class="table-wrap"><table class="table"><thead><tr><th>Fornecedor</th><th>Produtos</th><th>Situação</th></tr></thead><tbody>${sHtml}</tbody></table></div></section>
        <section class="bot-card"><h3>Vincular qualidade a fornecedor</h3><form class="bot-search" onsubmit="botAddQualitySupplier(event)"><select class="input" name="quality_id" required><option value="">Qualidade</option>${opcoesQ}</select><select class="input" name="supplier_id" required><option value="">Fornecedor</option>${opcoesS}</select><label><input type="checkbox" name="is_default"> Padrão</label><button class="primary" type="submit">Vincular</button></form><div class="table-wrap"><table class="table"><thead><tr><th>Qualidade</th><th>Fornecedor</th><th>Padrão</th><th></th></tr></thead><tbody>${pHtml}</tbody></table></div></section>
      </div></section>`;
  };

  window.relAddQuality = async function (event) {
    event.preventDefault();
    const nome = String(new FormData(event.target).get('name') || '').trim();
    if (!nome) return;
    try { await apiBot('/api/qualities', { method:'POST', body: JSON.stringify({name:nome}) }); await refreshService(); }
    catch (error) { showToast(error.message); }
  };

  window.botOpenView = key => window.openAutomaticService(key);

  function refreshService() {
    if (['bot','fallback-settings','relationships','visibility'].some(key => window.isAutomaticServiceActive(key))) {
      return render({preserveContent:true});
    }
  }

  views.visibility = async function () {
    const [dados, entidades] = await Promise.all([
      apiBot('/api/bot/visibility'), apiBot('/api/bot/visibility/entities')
    ]);
    const linhas = (dados.items || []).length ? dados.items.map(r => `<tr><td>${esc(r.dimension)}</td><td>${esc(r.referencia || r.ref_id)}</td><td>${esc(r.mode === 'include' ? 'Incluir' : 'Excluir')}</td><td><button class="secondary small-button" type="button" onclick="botDeleteVisibilityRule('${esc(r.id)}')">Remover</button></td></tr>`).join('') : '<tr><td colspan="4" class="empty">Sem regras — todos os produtos ativos aparecem.</td></tr>';
    const opcoes = dim => (entidades[dim] || []).map(x => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('');
    const selects = ['supplier','category','brand','quality','manufacturer'].map(dim => `<select aria-label="Valor do filtro" class="input vis-entity" data-dim="${dim}" ${dim === 'supplier' ? '' : 'hidden'}><option value="">Selecione</option>${opcoes(dim)}</select>`).join('');
    return `<section class="card"><div class="toolbar"><h2>Produtos exibidos no catálogo e no bot</h2></div>
      <p class="sub">Total de produtos ativos: <b>${esc(dados.total_produtos)}</b> · Visíveis no catálogo do bot: <b>${esc(dados.produtos_visiveis)}</b>. Sem regras, todos os produtos ativos aparecem. Regras de exclusão removem; regras de inclusão limitam ao selecionado.</p>
      <form class="bot-search" onsubmit="botAddVisibilityRule(event)">
        <select aria-label="Tipo de filtro" class="input" name="dimension" onchange="botVisibilityDimension(this)"><option value="supplier">Fornecedor</option><option value="category">Categoria</option><option value="brand">Marca</option><option value="quality">Qualidade</option><option value="manufacturer">Fabricante</option></select>
        ${selects}
        <select aria-label="Regra de exibição" class="input" name="mode"><option value="exclude">Excluir</option><option value="include">Incluir somente</option></select>
        <button class="primary" type="submit">Adicionar regra</button>
      </form>
      <div class="table-wrap"><table class="table"><thead><tr><th>Dimensão</th><th>Selecionado</th><th>Regra</th><th>Ação</th></tr></thead><tbody>${linhas}</tbody></table></div>
      </section>`;
  };

  window.botVisibilityDimension = function (select) {
    document.querySelectorAll('.vis-entity').forEach(x => { x.hidden = x.dataset.dim !== select.value; });
  };

  window.botAddVisibilityRule = async function (event) {
    event.preventDefault();
    const d = new FormData(event.target);
    const dim = String(d.get('dimension') || '');
    const visivel = [...document.querySelectorAll('.vis-entity')].find(x => !x.hidden && x.dataset.dim === dim);
    const ref = visivel ? visivel.value : '';
    if (!ref) { showToast('Selecione um item da dimensão escolhida'); return; }
    try {
      await apiBot('/api/bot/visibility', { method:'POST', body: JSON.stringify({ dimension:dim, ref_id:ref, mode:d.get('mode') }) });
      await refreshService();
    } catch (error) { showToast(error.message); }
  };

  window.botDeleteVisibilityRule = async function (id) {
    try {
      await apiBot('/api/bot/visibility/' + encodeURIComponent(id), { method:'DELETE' });
      await refreshService();
    } catch (error) { showToast(error.message); }
  };

// ---- Mensagens Promocionais (UI) ----
const escPromo = (window.esc || (s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))));
const PROMO_QUANDO = {first_contact:'Primeiro contato do dia', first_morning:'Primeira da manhã', first_afternoon:'Primeira da tarde', first_night:'Primeira da noite', all_messages:'Todas as mensagens'};
const promoHojeBrasilia = () => new Intl.DateTimeFormat('en-CA', {timeZone:'America/Sao_Paulo'}).format(new Date());
window.botPromoStatusTexto = function (ativo, inicio, fim) {
  if (!ativo) return '⚪ Parada';
  const hoje = promoHojeBrasilia();
  const ini = String(inicio || '').slice(0, 10);
  const f = String(fim || '').slice(0, 10);
  if (ini && hoje < ini) return '🟡 Programada para ' + ini.split('-').reverse().join('/');
  if (f && hoje > f) return '🔴 Prazo encerrado';
  return '🟢 Ativa agora';
};

window.botPromoCard = function (p) {
  const n = p.program_number;
  const quando = PROMO_QUANDO[p.send_when] || p.send_when;
  return `<div class="fiori-tile">
    <div class="fiori-tile-header">
      <span class="fiori-tile-number">Programa ${n}</span>
      <span id="botPromo${n}_chip" class="fiori-tile-chip" data-on="${p.active ? 1 : 0}">${escPromo(botPromoStatusTexto(p.active, p.start_date, p.end_date))}</span>
    </div>
    <label class="fiori-field-label">Título (uso interno)<input class="fiori-input" id="botPromo${n}_titulo" value="${escPromo(p.title || '')}" maxlength="200"></label>
    <label class="fiori-field-label">Mensagem (texto que o cliente recebe)<textarea class="fiori-textarea" id="botPromo${n}_mensagem" maxlength="2000">${escPromo(p.message_text || '')}</textarea></label>
    <div class="fiori-field-group">
      <div><label class="fiori-field-label">Quando enviar<select class="fiori-select" id="botPromo${n}_quando">
        <option value="first_contact"${p.send_when === 'first_contact' ? ' selected' : ''}>Primeiro contato do dia</option>
        <option value="first_morning"${p.send_when === 'first_morning' ? ' selected' : ''}>Primeira mensagem da manhã</option>
        <option value="first_afternoon"${p.send_when === 'first_afternoon' ? ' selected' : ''}>Primeira mensagem da tarde</option>
        <option value="first_night"${p.send_when === 'first_night' ? ' selected' : ''}>Primeira mensagem da noite</option>
        <option value="all_messages"${p.send_when === 'all_messages' ? ' selected' : ''}>Todas as mensagens</option>
      </select></label></div>
      <div><label class="fiori-field-label">Repetir a cada (dias)<input class="fiori-input" id="botPromo${n}_dias" type="number" min="1" max="365" value="${Number(p.repeat_every_days) || 1}"></label></div>
      <div><label class="fiori-field-label">Enviar após<input class="fiori-input" id="botPromo${n}_apos" type="time" value="${escPromo(String(p.send_after_time || '08:30').slice(0, 5))}"></label></div>
      <div><label class="fiori-field-label">Enviar antes<input class="fiori-input" id="botPromo${n}_antes" type="time" value="${escPromo(String(p.send_before_time || '').slice(0, 5))}"></label></div>
      <div><label class="fiori-field-label">Início do disparo<input class="fiori-input" id="botPromo${n}_inicio" type="date" value="${escPromo(String(p.start_date || '').slice(0, 10))}"></label></div>
      <div><label class="fiori-field-label">Fim do disparo<input class="fiori-input" id="botPromo${n}_fim" type="date" value="${escPromo(String(p.end_date || '').slice(0, 10))}"></label></div>
    </div>
    <p class="fiori-tile-info">Horários em Brasília · Momento: ${escPromo(quando)}${p.tem_imagem ? ' · 🖼️ com imagem' : ''}. Deixe a data final vazia para não ter prazo final.</p>
    <div class="fiori-preview-wrap">
      <img id="botPromo${n}_preview" alt="" class="fiori-preview-img" ${p.tem_imagem ? `src="/api/promotional-programs/${n}/image?ts=${Date.now()}"` : 'style="display:none"'} alt="Pré-visualização">
      <input type="file" id="botPromo${n}_arquivo" accept="image/jpeg,image/png,image/webp,image/gif" class="fiori-file-input" onchange="botPromoImagem(${n},this)">
      <button type="button" class="fiori-btn" onclick="botPromoImagemRemover(${n})">Remover imagem</button>
    </div>
    <p id="botPromo${n}_stats" class="fiori-stats">Estatísticas carregando…</p>
    <div class="fiori-tile-actions">
      <button type="button" class="fiori-btn fiori-btn-primary" onclick="botPromoSalvar(${n})">Salvar</button>
      <button type="button" class="fiori-btn fiori-btn-primary" onclick="botPromoAplicar(${n})">Salvar e programar</button>
      <button type="button" class="fiori-btn fiori-btn-secondary" onclick="botPromoParar(${n})">Pausar</button>
    </div>
  </div>`;
};

window.botPromoChip = function (n, ativo) {
  const chip = document.getElementById('botPromo' + n + '_chip');
  if (!chip) return;
  const v = id => { const el = document.getElementById('botPromo' + n + '_' + id); return el ? el.value : ''; };
  chip.dataset.on = ativo ? '1' : '0';
  chip.textContent = botPromoStatusTexto(ativo, v('inicio'), v('fim'));
};

window.botPromoDados = function (n) {
  const v = id => { const el = document.getElementById('botPromo' + n + '_' + id); return el ? el.value : ''; };
  const chip = document.getElementById('botPromo' + n + '_chip');
  return {
    title: v('titulo'),
    message_text: v('mensagem'),
    send_when: v('quando') || 'first_contact',
    repeat_every_days: Number(v('dias')) || 1,
    send_after_time: v('apos') || null,
    send_before_time: v('antes') || null,
    start_date: v('inicio') || null,
    end_date: v('fim') || null,
    active: !!(chip && chip.dataset.on === '1')
  };
};

window.botPromoSalvar = async function (n) {
  try {
    const dados = botPromoDados(n);
    if (dados.start_date && dados.end_date && dados.end_date < dados.start_date) throw new Error('A data final não pode ser anterior à data inicial.');
    const salvo = await api('/api/promotional-programs/' + n, { method: 'PUT', body: JSON.stringify(dados) });
    botPromoChip(n, Boolean(salvo && salvo.active));
    if (window.showToast) showToast('Mensagem ' + n + ' salva');
  } catch (e) { alert('Falha ao salvar: ' + (e && e.message || e)); }
};

window.botPromoAplicar = async function (n) {
  try {
    const dados = botPromoDados(n);
    if (!String(dados.message_text || '').trim()) throw new Error('Digite a mensagem antes de programar.');
    if (dados.start_date && dados.end_date && dados.end_date < dados.start_date) throw new Error('A data final não pode ser anterior à data inicial.');
    await api('/api/promotional-programs/' + n, { method: 'PUT', body: JSON.stringify(dados) });
    await api('/api/promotional-programs/' + n + '/apply', { method: 'POST' });
    botPromoChip(n, true);
    botPromoStats(n);
    if (window.showToast) showToast('Mensagem ' + n + ' salva e programada');
  } catch (e) { alert('Falha ao programar: ' + (e && e.message || e)); }
};

window.botPromoParar = async function (n) {
  try {
    await api('/api/promotional-programs/' + n + '/stop', { method: 'POST' });
    botPromoChip(n, false);
    if (window.showToast) showToast('Mensagem ' + n + ' pausada');
  } catch (e) { alert('Falha ao pausar: ' + (e && e.message || e)); }
};

window.botPromoImagem = function (n, input) {
  const arquivo = input.files && input.files[0];
  if (!arquivo) return;
  if (arquivo.size > 3 * 1024 * 1024) { alert('Imagem maior que 3MB.'); input.value = ''; return; }
  const leitor = new FileReader();
  leitor.onload = async () => {
    try {
      await api('/api/promotional-programs/' + n + '/image', { method: 'POST', body: JSON.stringify({ data_base64: leitor.result, content_type: arquivo.type }) });
      const preview = document.getElementById('botPromo' + n + '_preview');
      preview.src = '/api/promotional-programs/' + n + '/image?ts=' + Date.now();
      preview.style.display = '';
    } catch (e) { alert('Falha no upload: ' + (e && e.message || e)); }
  };
  leitor.readAsDataURL(arquivo);
};

window.botPromoImagemRemover = async function (n) {
  try {
    await api('/api/promotional-programs/' + n + '/image', { method: 'DELETE' });
    const preview = document.getElementById('botPromo' + n + '_preview');
    preview.style.display = 'none';
    preview.removeAttribute('src');
  } catch (e) { alert('Falha ao remover imagem: ' + (e && e.message || e)); }
};

window.botPromoStats = async function (n) {
  const alvo = document.getElementById('botPromo' + n + '_stats');
  if (!alvo) return;
  try {
    const s = await api('/api/promotional-programs/' + n + '/stats');
    alvo.innerHTML = 'Envios: <b>' + escPromo(s.total_envios) + '</b> · clientes únicos: <b>' + escPromo(s.clientes_unicos) + '</b> · hoje: <b>' + escPromo(s.envios_hoje) + '</b> · 7 dias: <b>' + escPromo(s.envios_7d) + '</b>' + (s.ultimo_envio ? ' · último: ' + escPromo(String(s.ultimo_envio).slice(0, 16).replace('T', ' ')) : '');
  } catch (e) { alvo.textContent = 'Estatísticas indisponíveis.'; }
};

window.botPromoStatsAll = function () { for (let i = 1; i <= 5; i++) botPromoStats(i); };

views['promos'] = async function () {
  const promos = await apiBot('/api/promotional-programs').catch(() => []);
  setTimeout(() => { try { botPromoStatsAll(); } catch (e) {} }, 120);
  return `<div class="shell"><section class="card bot-dashboard">
    <div class="promos-fiori-launchpad">
      <div class="fiori-shellbar">
        <span class="fiori-logo">ATUAL PEÇAS</span>
        <span class="fiori-title">Atendimento Automático · Mensagens programadas</span>
      </div>
      <div class="fiori-content">
        <h1 class="fiori-page-title">Mensagens programadas</h1>
        <p class="fiori-page-subtitle">Salve até 5 mensagens independentes e defina as datas e horários do disparo automático (horário de Brasília). A mensagem é enviada automaticamente junto às respostas do bot somente enquanto estiver ativa e dentro do período/horário configurado, uma vez por cliente e canal a cada X dias — nunca em massa.</p>
        <p class="fiori-intro"><b>Salvar</b> guarda sem ativar · <b>Salvar e programar</b> ativa o envio automático (se a data inicial for futura, começa sozinho nela) · <b>Pausar</b> interrompe.</p>
        <div class="fiori-tile-grid" id="botPromoArea">${(promos || []).map(p => botPromoCard(p)).join('')}</div>
      </div>
    </div>
  </section></div>`;
};
// ---- Fim Mensagens Promocionais (UI) ----

// ---- Rodapé permanente (UI) ----
window.botFooterSalvar = async function () {
  const area = document.getElementById('botFooterTexto');
  if (!area) return;
  const texto = String(area.value || '').trim();
  if (!texto) { alert('O rodapé é obrigatório e não pode ser removido.'); return; }
  try {
    const r = await api('/api/bot/footer', { method: 'PUT', body: JSON.stringify({ texto }) });
    area.value = r.texto || texto;
    if (window.showToast) showToast('Rodapé salvo — aplicado em até 1 minuto');
  } catch (e) { alert('Falha ao salvar rodapé: ' + (e && e.message || e)); }
};

window.botFooterRestaurar = function (button) {
  const area = document.getElementById('botFooterTexto');
  if (!area || !button) return;
  const padrao = button.dataset.padrao || '';
  if (padrao) {
    area.value = padrao;
    area.focus();
    if (window.showToast) showToast('Texto padrão carregado. Clique em Salvar rodapé para aplicar.');
  }
};
// ---- Fim Rodapé permanente (UI) ----

})();
