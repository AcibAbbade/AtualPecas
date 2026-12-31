/* Runs in the Canais WhatsApp frame. */
async function printAgentApi(path, method = 'GET', data) {
  const csrf = document.cookie.split(';').map(item=>item.trim()).find(item=>item.startsWith('atual_panel_csrf='));
  const headers = {'Content-Type':'application/json','X-Printer-Device':printAgentDeviceId()};
  try { const token=localStorage.getItem('atualpecas:printer-lease'); if(token)headers['X-Printer-Lease']=token; } catch (_) {}
  if (csrf) headers['X-CSRF-Token'] = decodeURIComponent(csrf.split('=').slice(1).join('='));
  const response = await fetch('/api/print-agent/' + path, {method, headers, body:data ? JSON.stringify(data) : undefined});
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.detail || 'Falha no agente de impressão');
  return payload;
}

function printAgentDeviceId() {
  const key='atualpecas:print-device-id';
  try {
    let id=localStorage.getItem(key);
    if(!id){id=(globalThis.crypto?.randomUUID?.()||('device-'+Date.now()+'-'+Math.random().toString(36).slice(2)));localStorage.setItem(key,id);}
    return id;
  } catch (_) { return 'tab-'+(globalThis.crypto?.randomUUID?.()||Math.random().toString(36).slice(2)); }
}

function printAgentCanCreateOrders() {
  try {
    const auth = window.panelAuth || window.parent?.panelAuth;
    return !auth || auth.can?.('orders:create') === true;
  } catch (_) {
    return false;
  }
}

async function configureWindowsPrinter(dialog) {
  const root=dialog.querySelector('[data-win-config]');
  const find=name=>root.querySelector('[data-'+name+']');
  const listBox=find('collector-list'), statusEl=find('collector-status');
  const feedback=find('collector-feedback'), pauseBtn=find('collector-pause'), sender=find('training-sender');
  let data=null;
  const virtual=p=>/pdf|xps|onenote|fax|portprompt|file:|nul:/i.test(p.name+' '+p.port);
  const safe=value=>String(value??'').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const kindLabel=p=>p.kind==='serial'?'USB / Serial':'Windows';
  function render(){
    if(!data)return;
    const selection=data.selection||{};
    const active=Boolean(selection.mode&&selection.mode!=='paused');
    const stations=Array.isArray(data.stations)?data.stations:[];
    if(selection.station){
      const station=stations.find(s=>String(s.station)===String(selection.station));
      const stationName=station?.label||selection.station;
      statusEl.textContent=active
        ?`Coletor em uso: ${stationName} · ${selection.name||'impressora'} · ${selection.port||''}${selection.mode==='default'?' (padrão do Windows)':''} · ${selection.width||42} colunas.`
        :'Impressão pausada. Nenhum computador está retirando cupons.';
    } else {
      statusEl.textContent=stations.length
        ?`${stations.filter(s=>s.online).length} computador(es) online. Escolha uma impressora e clique no botão.`
        :'Nenhum computador com o agente conectado. Baixe e instale o agente no computador da impressora.';
    }
    pauseBtn.disabled=!selection.station||selection.mode==='paused';
    if(!stations.length){
      listBox.innerHTML='<p class="pa-note">Nenhum computador conectado. Use o botão "Baixar agente Windows", extraia o ZIP e execute INSTALAR.cmd no computador que tem a impressora USB.</p>';
      return;
    }
    listBox.innerHTML=stations.map(station=>{
      const printers=(station.printers||[]).filter(p=>!virtual(p));
      const defaultPrinter=printers.find(p=>p.kind==='spooler'&&p.default);
      const stationName=safe(station.label||String(station.station).slice(0,8));
      const online=Boolean(station.online);
      const rows=printers.length?printers.map((p,index)=>{
        const isCurrent=active&&String(selection.station)===String(station.station)&&selection.name===p.name&&selection.port===p.port;
        const isDefault=p.kind==='spooler'&&p.default;
        const disabled=!online||p.offline||isCurrent;
        const text=isCurrent?'Em uso':isDefault?'Usar padrão do Windows':'Usar como coletor';
        return `<div class="collector-printer"><div><b>${safe(p.name)}</b> · ${safe(p.port)} <small class="pa-note">(${kindLabel(p)}${isDefault?' · Padrão do Windows':''}${p.offline?' · offline':''})</small></div><button type="button" data-use-printer="${index}" data-station="${safe(station.station)}" ${disabled?'disabled':''}>${text}</button></div>`;
      }).join(''):'<p class="pa-note">Nenhuma impressora física detectada neste computador.</p>';
      const diag=station.diagnostics?`<p class="pa-note">Último status: ${safe(station.diagnostics)}</p>`:'';
      return `<article class="collector-card"><b>${stationName}</b> <span class="collector-pill ${online?'online':'offline'}">${online?'online':'sem comunicação'}</span><p class="pa-note">Padrão do Windows: ${defaultPrinter?safe(defaultPrinter.name+' · '+defaultPrinter.port):'não detectado'}</p>${diag}${rows}</article>`;
    }).join('');
    listBox.querySelectorAll('[data-use-printer]').forEach(button=>{
      button.onclick=async()=>{
        const station=stations.find(s=>String(s.station)===button.dataset.station);
        const printers=(station?.printers||[]).filter(p=>!virtual(p));
        const p=printers[Number(button.dataset.usePrinter)];
        if(!station||!p)return;
        const useDefault=p.kind==='spooler'&&p.default;
        const mode=useDefault?'default':'manual';
        const label=useDefault?'usar a impressora padrão do Windows como coletor':'usar como computador coletor';
        if(!confirm(`Confirmar ${label}: ${p.name} · ${p.port} em ${station.label||station.station}? Cupons na fila poderão ser impressos.`))return;
        button.disabled=true;
        feedback.textContent='Salvando…';
        try{
          await printAgentApi('printer/windows','PUT',{mode,station:station.station,name:p.name,port:p.port,width:42,kind:p.kind});
          feedback.textContent='Computador coletor atualizado. Somente este computador imprimirá.';
          await load();
        }catch(error){feedback.textContent=error.message;button.disabled=false;}
      };
    });
  }
  async function load(){
    try{
      data=await printAgentApi('printer/windows');
      find('training-label').textContent='Linhas de teste · '+(data.tests.map(n=>'final '+n.slice(-4)).join(', ')||'Nenhuma');
      sender.replaceChildren(new Option('Escolha uma linha autorizada',''));
      for(const n of data.senders.filter(n=>!data.tests.includes(n))){
        const repeated=data.senders.some(m=>m!==n&&m.slice(-4)===n.slice(-4));
        sender.add(new Option(repeated?n:'Final '+n.slice(-4),n));
      }
      render();
    }catch(error){
      data=null;statusEl.textContent='Falha ao consultar os computadores.';
      feedback.textContent=error.message;listBox.innerHTML='';
    }
  }
  find('collector-reload').onclick=load;
  find('collector-download').onclick=()=>{const link=document.createElement('a');link.href='/api/print-agent/native/agent-installer';link.download='Agente_AtualPecas_Windows.zip';document.body.append(link);link.click();link.remove();};
  pauseBtn.onclick=async()=>{
    if(!data?.selection?.station||data.selection.mode==='paused')return;
    if(!confirm('Pausar a impressão de cupons? Nenhum computador imprimirá até você escolher novamente.'))return;
    pauseBtn.disabled=true;
    try{
      await printAgentApi('printer/windows','PUT',{mode:'paused',station:data.selection.station,name:data.selection.name||'',port:data.selection.port||'',width:data.selection.width||42,kind:data.selection.kind||'spooler'});
      await load();
      feedback.textContent='Impressão pausada.';
    }catch(error){feedback.textContent=error.message;pauseBtn.disabled=false;}
  };
  find('training-save').onclick=async()=>{
    if(!data||!sender.value||!confirm('Reservar o final '+sender.value.slice(-4)+' exclusivamente para testes futuros? Essa linha deixará de gerar vendas.'))return;
    const notice=find('training-feedback');
    try{
      await printAgentApi('printer/training-sender','POST',{sender:sender.value});
      await load();notice.textContent='Linha reservada para novos testes.';
    }catch(error){notice.textContent=error.message;}
  };
  root.hidden=false;
  await load();
}

async function openPrintAgent({queueOnly = false, pending = false, initialPane = 'printer', connectionAction = ''} = {}) {
  const dialog = document.createElement('dialog');
  dialog.className = 'print-agent';
  dialog.setAttribute('aria-label',queueOnly?'Fila de pedidos recebidos pelo WhatsApp 4':'Configurações do agente de impressão');
  dialog.innerHTML = `<style>
    dialog.print-agent{box-sizing:border-box;width:min(1160px,calc(100vw - 20px));max-width:none;max-height:calc(100dvh - 20px);margin:auto;padding:12px;border:1px solid #89949a;border-radius:8px;background:linear-gradient(145deg,#e5e6e6,#c8cbcd);color:#18232a;box-shadow:0 8px 24px #0006;overflow:auto}
    dialog.print-agent::backdrop{background:#0008}
    dialog.print-agent [hidden]{display:none!important}
    dialog.print-agent .pa-header{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:0 0 8px;padding:9px 12px;background:#222426;color:#fff;border-radius:4px}
    dialog.print-agent .pa-header h2{margin:0;font-size:18px}
    dialog.print-agent .pa-tabs{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:5px;margin-bottom:8px;padding:4px;border:1px solid #9ca5aa;border-radius:5px;background:linear-gradient(#f8f9f9,#d0d3d4);box-shadow:inset 0 1px 2px #fff,0 2px 3px #0002}
    dialog.print-agent .pa-tabs button,dialog.print-agent button{min-height:36px;padding:6px 10px;border:1px solid #9ba4a9;border-radius:4px;background:linear-gradient(#fff,#d6d9da);color:#202326;font-weight:650;box-shadow:inset 0 1px 0 #fff,0 2px 3px #0003;cursor:pointer}
    dialog.print-agent .pa-tabs button[aria-selected="true"]{background:linear-gradient(#47728c,#31556c);border-color:#28495c;color:#fff;box-shadow:inset 0 1px 0 #ffffff80,inset 0 -2px 0 #172d3a45,0 2px 3px #0004}
    dialog.print-agent :is(button,input,select,textarea):focus-visible{outline:2px solid #31556c;outline-offset:2px}
    dialog.print-agent .pa-pane{min-width:0;padding:12px;border:1px solid #b5bdc1;border-radius:5px;background:linear-gradient(145deg,#f4f5f5,#e0e2e3);box-shadow:inset 0 1px 2px #fff,0 2px 4px #0002}
    dialog.print-agent .pa-pane h3{margin:0 0 8px}
    dialog.print-agent .pa-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:8px 12px;align-items:end}
    dialog.print-agent .pa-grid label{display:grid;gap:4px;min-width:0}
    dialog.print-agent :is(input,select,textarea){box-sizing:border-box;min-height:36px;width:100%;max-width:100%;padding:6px 8px;border:1px solid #aab2b7;border-radius:4px;background:linear-gradient(#fff,#f8f9f9);box-shadow:inset 0 2px 3px #0002,inset 0 -1px 0 #fff;color:#202326;text-align:left}
    dialog.print-agent textarea{min-height:88px;resize:vertical}
    dialog.print-agent select{text-align:left;text-align-last:left}
    dialog.print-agent input[type=checkbox]{width:auto;min-height:20px;padding:0;box-shadow:none;accent-color:#31556c}
    dialog.print-agent .pa-actions{display:flex;flex-wrap:wrap;gap:6px;margin-top:9px}
    dialog.print-agent .pa-status{padding:8px 10px;border:1px solid #bdc5c9;border-radius:4px;background:#fff}
    dialog.print-agent .pa-content{display:grid;gap:8px}
    dialog.print-agent [data-queue] article,dialog.print-agent [data-matches] article{margin:6px 0;padding:9px;border:1px solid #b7bfc3;border-radius:4px;background:#fff;box-shadow:inset 0 1px 0 #fff,0 2px 3px #0002}
    dialog.print-agent .pa-note{font-size:12px;color:#46545b}
    @media(max-width:650px){dialog.print-agent{width:calc(100vw - 10px);max-height:calc(100dvh - 10px);padding:7px}dialog.print-agent .pa-tabs{grid-template-columns:repeat(2,minmax(0,1fr))}dialog.print-agent .pa-pane{padding:8px}}
  </style>
  <header class="pa-header"><h2>${queueOnly?'Fila de pedidos · WhatsApp 4':'Agente de impressão'}</h2><button type="button" aria-label="Fechar" data-close>×</button></header>
  <nav class="pa-tabs" role="tablist" aria-label="Funções do agente">
    <button type="button" role="tab" data-pane-target="printer" aria-selected="true">Computador coletor</button>
    <button type="button" role="tab" data-pane-target="whatsapp" aria-selected="false">WhatsApp 4</button>
    <button type="button" role="tab" data-pane-target="queue" aria-selected="false">Pedidos e cupons</button>
    <button type="button" role="tab" data-pane-target="storage" aria-selected="false">Armazenamento</button>
  </nav>
  <div class="pa-content">
    <section class="pa-pane" role="tabpanel" data-pane="printer"><section data-win-config hidden>
        <style>
          .print-agent [data-win-config]{background:#fff;border:1px solid #b7c4cf;border-radius:6px;padding:12px;margin-bottom:14px}
          .print-agent [data-win-config] h3{margin:0 0 6px;color:#213c50}
          .print-agent [data-win-config] p{margin:6px 0;line-height:1.4;overflow-wrap:anywhere}
          .print-agent [data-win-config] button:disabled{opacity:.55;cursor:default}
          .print-agent [data-win-config] details{margin-top:10px;padding:8px;background:#f1f5f8}
          .print-agent [data-win-config] summary{cursor:pointer;font-weight:600}
          .print-agent [data-win-config] .collector-card{margin:8px 0;padding:10px;border:1px solid #b7c4cf;border-radius:5px;background:#f8fafb}
          .print-agent [data-win-config] .collector-printer{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin:6px 0;padding:7px;border:1px solid #d4dce1;border-radius:4px;background:#fff}
          .print-agent [data-win-config] .collector-pill{display:inline-block;padding:2px 7px;border-radius:9px;font-size:11px;font-weight:700}
          .print-agent [data-win-config] .collector-pill.online{background:#d8f3df;color:#1d5f31}
          .print-agent [data-win-config] .collector-pill.offline{background:#f5dddd;color:#7a2525}
        </style>
        <h3>Computador coletor</h3>
        <p data-collector-status role="status">Consultando computadores…</p>
        <p class="pa-note">O agente instalado em cada computador aparece aqui. Escolha a impressora e clique no botão: somente o computador escolhido imprime. A lista reconhece tanto a Bematech USB/Serial quanto as impressoras instaladas no Windows, incluindo a padrão do Windows.</p>
        <div class="pa-actions"><button type="button" data-collector-download>Baixar agente Windows</button><button type="button" data-collector-reload>Atualizar computadores</button><button type="button" data-collector-pause>Pausar impressão</button></div>
        <p role="status" data-collector-feedback></p>
        <div data-collector-list></div>
        <details><summary>Remetentes de teste</summary>
          <p data-training-label></p>
          <p>Novos pedidos válidos dessas linhas geram duas vias de TESTE, sem venda, baixa ou cobrança. Pedidos anteriores ficam como estão.</p>
          <select aria-label="Remetente autorizado" data-training-sender></select>
          <button type="button" data-training-save>Usar somente para testes</button>
          <p data-training-feedback role="status"></p>
        </details>
      </section>
      <div data-legacy-print hidden>
        <h3>Impressão manual pelo navegador</h3>
        <p class="pa-status" data-printer-status role="status">Consultando posse da impressora…</p>
        <div class="pa-grid"><label>Nome deste computador<input class="input" data-device-label maxlength="80" placeholder="Ex.: Caixa principal"></label></div>
        <div class="pa-actions"><button type="button" data-designate>Fixar como coletor</button><button type="button" data-reassign hidden>Transferir coletor para este computador</button><button type="button" data-claim>Ativar impressão</button><button type="button" data-release>Liberar posse</button></div>
        <p class="pa-note">Somente o computador coletor designado pode emitir cupons pelo painel.</p>
      </div>
    </section>
    <section class="pa-pane" role="tabpanel" data-pane="whatsapp" hidden><h3>Recebedor de pedidos · WhatsApp 4</h3>
      <p class="pa-status" data-receiver></p><div data-pair-qr></div>
      <div data-settings hidden></div>
      <div class="pa-actions" data-session-controls><button type="button" data-pair>Gerar / atualizar QR</button><button type="button" data-disconnect>Desconectar WhatsApp 4</button><button type="button" data-sync>Sincronizar mensagens agora</button></div>
      <p class="pa-status" data-connect role="status">A coleta é executada em segundo plano no servidor enquanto o serviço estiver ativo.</p>
    </section>
    <section class="pa-pane" role="tabpanel" data-pane="queue" hidden><h3>Mensagens autorizadas, pedidos e cupons</h3>
      <p class="pa-note">Mensagens em conferência ainda não estão vinculadas a um pedido. Confira o motivo antes de agir. Testes ficam em Pedidos, sem efeito comercial.</p>
      <form class="pa-actions" data-search><label>Pedido, cliente ou celular <input name="search" required maxlength="120"></label><button type="submit">Buscar pedido</button></form>
      <form class="pa-actions" data-search-customer hidden><label>Nome ou celular do cliente <input name="search" required minlength="3" maxlength="120"></label><button type="submit">Buscar cliente</button><button type="button" data-cancel-customer>Cancelar</button></form>
      <div data-customer-results></div>
      <div data-matches></div><div data-queue></div>
      <div class="pa-actions" data-pages hidden><button type="button" data-first>Mais recentes</button><button type="button" data-older>Mais antigas</button></div>
    </section>
    <section class="pa-pane" role="tabpanel" data-pane="storage" hidden><h3>Armazenamento e retenção automática</h3>
      <div class="pa-status" data-storage role="status">Carregando medidas do banco…</div>
      <form data-retention-settings><div class="pa-grid"><label>Apagar dados da fila após<select name="retention_days"><option value="30">30 dias</option><option value="90">90 dias</option><option value="180">180 dias</option><option value="365">365 dias</option><option value="">Manter sem limpeza automática</option></select></label></div>
        <div class="pa-actions"><button type="submit">Salvar retenção</button></div></form>
      <p class="pa-note">A projeção usa amostras diárias do banco. O painel não mede o espaço livre do computador, WAL, backups ou a impressão física. Pedidos vinculados e seu histórico comercial são preservados; mensagens antigas e itens de fila não vinculados seguem o prazo configurado.</p>
    </section>
  </div>
  <p class="pa-status" data-status role="status"></p>`;
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  dialog.addEventListener('close', () => dialog.remove(), {once:true});
  if(queueOnly){
    dialog.querySelector('.pa-tabs').hidden=true;
    dialog.querySelectorAll('[data-pane]').forEach(pane=>pane.hidden=pane.dataset.pane!=='queue');
    dialog.querySelector('[data-pane="queue"] h3').textContent='Pedidos recebidos pelo WhatsApp 4';
  }
  document.body.append(dialog);
  dialog.showModal();
  const status = dialog.querySelector('[data-status]');
  const inform = message => { status.textContent = message; };
  async function issueTicket(issue,button){
    if(!ownsPrinter)throw Error('Ative a impressão no computador coletor.');
    const popup=window.open('', '_blank', 'popup,width=420,height=720');
    if(!popup)throw Error('Envio não iniciado. Permita janelas de impressão.');
    button.disabled=true;
    try{
      const data=await printAgentApi('queue/'+issue+'/issue','POST',{});
      popup.addEventListener('afterprint',async()=>{
        try{
          await printAgentApi('queue/'+issue+'/printed','POST',{});
          inform('Janela fechada. Confira o papel antes de repetir.');
          await listQueue();if(!queueOnly)await loadStorage();
        }catch(error){inform(error.message)}
      },{once:true});
      popup.document.write(printAgentReceipt(data));popup.document.close();
      void listQueue().catch(error=>inform(error.message));
      return 'Impressão solicitada. Confira a saída das duas vias.';
    }catch(error){popup.close();throw error}
    finally{button.disabled=false}
  }
  const senderPane = dialog.querySelector('[data-settings]');
  const retentionForm = dialog.querySelector('[data-retention-settings]');
  const search = dialog.querySelector('[data-search]');
  const customerSearch = dialog.querySelector('[data-search-customer]');
  const customerResults = dialog.querySelector('[data-customer-results]');
  let editingCustomerFor = null;
  const matches = dialog.querySelector('[data-matches]');
  let selectedMessage = null;
  let queueRows = [];
  let ownsPrinter = false;
  let pairTimer = null;
  let settingsState = {copies:2,senders:[],include_bot_numbers:true,retention_days:180};
  function selectPane(key){
    dialog.querySelectorAll('[data-pane-target]').forEach(button=>button.setAttribute('aria-selected',String(button.dataset.paneTarget===key)));
    dialog.querySelectorAll('[data-pane]').forEach(pane=>pane.hidden=pane.dataset.pane!==key);
  }
  if(!queueOnly)selectPane(connectionAction?'whatsapp':initialPane);
  dialog.querySelector('.pa-tabs').addEventListener('click',event=>{
    const tab=event.target.closest('[data-pane-target]');
    if(tab)selectPane(tab.dataset.paneTarget);
  });
  const deviceId = printAgentDeviceId();
  const printerStatus = dialog.querySelector('[data-printer-status]');
  const claimButton = dialog.querySelector('[data-claim]');
  const releaseButton = dialog.querySelector('[data-release]');
  const designateButton = dialog.querySelector('[data-designate]');
  const reassignButton = dialog.querySelector('[data-reassign]');
  const deviceLabelField = dialog.querySelector('[data-device-label]');
  const sessionControls = dialog.querySelector('[data-session-controls]');
  try { deviceLabelField.value=localStorage.getItem('atualpecas:print-device-label')||''; } catch (_) {}
  const deviceLabel = () => {
    const value=String(deviceLabelField.value||'').trim().slice(0,80)||'Computador coletor';
    try { localStorage.setItem('atualpecas:print-device-label',value); } catch (_) {}
    return value;
  };
  const leaseToken = () => { try { return localStorage.getItem('atualpecas:printer-lease') || ''; } catch (_) { return ''; } };
  const setLeaseToken = value => { try { if(value)localStorage.setItem('atualpecas:printer-lease',value);else localStorage.removeItem('atualpecas:printer-lease'); } catch (_) {} };
  const fmtBytes = value => { let n=Number(value||0),unit='B'; for(const next of ['KB','MB','GB','TB']){if(n<1024)break;n/=1024;unit=next;} return `${n.toLocaleString('pt-BR',{maximumFractionDigits:1})} ${unit}`; };
  async function refreshPrinterStatus() {
    try {
      const current=await printAgentApi('printer/status');
      ownsPrinter=Boolean(current.active && current.is_active_here && leaseToken());
      const expiry=current.lease_until?new Date(current.lease_until).toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit',second:'2-digit'}):'';
      printerStatus.textContent=ownsPrinter?`Coletor fixo. Impressão ativa neste computador até ${expiry}.`:
        current.active?`Coletor fixo em ${current.designated_owner_label || 'outro computador'}; posse em uso por ${current.owner_label || 'outro usuário'} até ${expiry}.`:
        current.is_designated_here?'Coletor fixo neste computador. Ative a posse de impressão para emitir cupons.':
        current.has_designated_device?`Coletor fixo em ${current.designated_owner_label || 'outro computador'}. Este computador só consulta a fila.`:
        'Nenhum coletor foi fixado. Um administrador deve abrir esta janela no computador ligado à impressora e fixá-lo.';
      designateButton.hidden=!current.can_manage_printer||current.has_designated_device;
      reassignButton.hidden=!current.can_manage_printer||!current.has_designated_device||current.is_designated_here;
      claimButton.hidden=!current.is_designated_here;
      claimButton.disabled=ownsPrinter||Boolean(current.active&&!current.is_active_here);
      releaseButton.hidden=!ownsPrinter;
      releaseButton.disabled=!ownsPrinter;
      senderPane.hidden = !current.can_manage_printer || queueOnly;
      if (senderPane.hidden) senderPane.replaceChildren();
      retentionForm.hidden=!current.can_manage_printer;
      sessionControls.hidden=!current.can_manage_printer;
      deviceLabelField.disabled=!current.can_manage_printer||Boolean(current.is_designated_here);
      if(current.designated_owner_label&&!deviceLabelField.value)deviceLabelField.value=current.designated_owner_label;
      if(!current.can_manage_printer)dialog.querySelector('[data-receiver]').textContent='A configuração do número e das permissões é reservada ao administrador.';
      return current;
    } catch(error) { printerStatus.textContent=error.message; ownsPrinter=false; return null; }
  }
  async function claimPrinter() {
    claimButton.disabled=true;
    try {
      const result=await printAgentApi('printer/claim','POST',{device_id:deviceId,device_label:deviceLabel()});
      if(!result.claimed){setLeaseToken('');ownsPrinter=false;printerStatus.textContent=`Impressora em uso por ${result.owner_label||'outro computador'} até ${new Date(result.lease_until).toLocaleTimeString('pt-BR')}.`;}
      else {setLeaseToken(result.token);ownsPrinter=true;await refreshPrinterStatus();}
    } catch(error) { printerStatus.textContent=error.message; }
    finally { await refreshPrinterStatus();if(ownsPrinter)await listQueue(); }
  }
  claimButton.onclick=claimPrinter;
  async function assignPrinter(endpoint, confirmText) {
    if(confirmText&&!confirm(confirmText))return;
    designateButton.disabled=true;reassignButton.disabled=true;
    try {
      await printAgentApi('printer/'+endpoint,'POST',{device_id:deviceId,device_label:deviceLabel()});
      setLeaseToken('');ownsPrinter=false;
      inform(endpoint==='reassign'?'Computador coletor transferido. Ative a impressão para continuar.':'Este computador foi fixado como coletor.');
      await refreshPrinterStatus();await listQueue();
    } catch(error) { printerStatus.textContent=error.message; }
    finally { designateButton.disabled=false;reassignButton.disabled=false;await refreshPrinterStatus(); }
  }
  designateButton.onclick=()=>assignPrinter('designate');
  reassignButton.onclick=()=>assignPrinter('reassign','Transferir o coletor e interromper a impressão no computador atual? Faça isso somente quando a impressora estiver disponível.');
  releaseButton.onclick=async()=>{
    releaseButton.disabled=true;
    try { await printAgentApi('printer/release','POST',{device_id:deviceId});setLeaseToken('');ownsPrinter=false;await refreshPrinterStatus();await listQueue(); }
    catch(error) { printerStatus.textContent=error.message;await refreshPrinterStatus(); }
  };
  async function loadStorage() {
    try {
      const data=await printAgentApi('storage');
      const trend=data.estimated_daily_growth_bytes==null?'Ainda são necessárias medições em dias diferentes.':`${data.estimated_daily_growth_bytes>=0?'+':''}${fmtBytes(data.estimated_daily_growth_bytes)} por dia, com base em ${data.projection_days} dia(s).`;
      dialog.querySelector('[data-storage]').textContent=`Banco: ${fmtBytes(data.database_bytes)} · Fila de impressão: ${fmtBytes(data.print_queue_bytes)} · ${data.queue_rows} registro(s) · ${data.message_bodies} mensagens guardadas · ${trend}`;
    } catch(error) { dialog.querySelector('[data-storage]').textContent=error.message; }
  }
  refreshPrinterStatus();
  const leaseTimer=setInterval(async()=>{
    if(!dialog.open||!leaseToken())return;
    try { const renewed=await printAgentApi('printer/heartbeat','POST',{device_id:deviceId});ownsPrinter=renewed.active;await refreshPrinterStatus(); }
    catch(_){setLeaseToken('');ownsPrinter=false;await refreshPrinterStatus();}
  },30000);
  dialog.addEventListener('close',()=>clearInterval(leaseTimer),{once:true});
  if(!queueOnly)loadStorage();

  function showOrders(orders) {
    const canCreateOrders = printAgentCanCreateOrders();
    matches.innerHTML = orders.length ? (canCreateOrders ? '<h3>Qual é o pedido e a origem da venda?</h3>' : '<h3>Pedidos encontrados · somente consulta</h3>') + orders.map(order => {
      return `<article><b>Pedido #${esc(order.order_number)} · ${esc(order.customer_name)}</b>
        ${canCreateOrders ? `
        <div class="acoes"><button type="button" data-order="${esc(order.id)}" data-origin="presencial">Venda presencial</button>
        <button type="button" data-order="${esc(order.id)}" data-origin="whatsapp">Venda WhatsApp</button></div>` : '<small>Seu acesso permite localizar pedidos, mas não vinculá-los à fila.</small>'}</article>`;
    }).join('') : '<p>Nenhum pedido encontrado. Cadastre o pedido e o cliente no painel antes de vincular a mensagem.</p>';
  }

  let before = null, generation = 0, searchGeneration = 0;
  function clearLink(){
    selectedMessage = null;
    searchGeneration++;
    matches.replaceChildren();
  }
  async function listQueue(cursor = before) {
    const token = ++generation;
    const path = queueOnly ? 'queue?wa4=true' + (pending ? '&pending=true' : '') + (cursor ? '&before='+cursor : '') : 'queue';
    const rows = await printAgentApi(path);
    await refreshPrinterStatus();
    if(token !== generation || !dialog.open) return;
    if(cursor !== before || (selectedMessage && !rows.some(r=>r.id===selectedMessage && !r.order_id))) clearLink();
    before = cursor;
    queueRows = rows;
    dialog.querySelector('[data-pages]').hidden = !queueOnly;
    dialog.querySelector('[data-first]').disabled = !before;
    dialog.querySelector('[data-older]').disabled = rows.length < 60;
    dialog.querySelector('[data-queue]').innerHTML = rows.length ? rows.map(row => {
      const textOrder = /^\s*Pedido\s+[^:;\r\n]+:/i.test(row.message_text || '');
      const actionMarkup = row.order_id
        ? `<button type="button" data-issue="${row.id}" ${ownsPrinter&&row.payment_confirmed?'':'disabled'}>${row.issued_at?'Reimprimir':'Imprimir pedido'}</button>
           ${row.admin_test_order && row.order_status!=='cancelado' ? `<button type="button" data-cancel-admin-test="${row.id}">Cancelar teste (estornar estoque)</button>` : ''}
           ${row.admin_test_order && row.order_status==='cancelado' ? '<small>Teste administrativo cancelado (estoque estornado)</small>' : ''}
           ${!row.payment_confirmed?'<small>Aguardando pagamento confirmado.</small>':''}
           ${row.message_id&&!row.issued_at&&printAgentCanCreateOrders()?`<button type="button" data-edit-customer="${row.id}">Editar cliente</button>`:''}`
        : printAgentCanCreateOrders()
          ? `<button type="button" data-link="${row.id}" data-suggest="${esc(row.suggested_order_number||'')}">Vincular a um pedido pago</button>`
          : '<small>Somente consulta: solicite acesso de registro de pedidos para vincular ou cadastrar.</small>';
      return `<article><b>${row.order_id?`Pedido #${esc(row.order_number)} · ${esc(row.customer_name)}`:`Mensagem #${row.id} · ${esc(row.sender || '')}`}</b>
        ${row.order_id?`<small class="print-agent-sale-origin">Origem comercial: ${row.sale_origin==='whatsapp'?'Venda WhatsApp':row.sale_origin==='presencial'?'Venda presencial':'Não informada'}</small>`:''}
        ${row.message_id ? `<small>Entrada na fila: ${esc(new Date(row.created_at).toLocaleString('pt-BR'))} · ${row.order_id?'Vinculada':'Pendente em Pedidos'}</small>` : ''}
        ${row.order_id && row.payment_confirmed && row.payload_snapshot?.order?.payment_method === 'nao_informado' ? '<small>Pago · meio não informado</small>' : ''}
        ${row.message_text?`<p>${esc(row.message_text)}</p>`:''}
        ${!row.order_id && row.wa4_review ? `<small>${esc(row.wa4_review)}</small>` : ""}<div class="acoes">${actionMarkup}
          ${textOrder && !row.order_id && printAgentCanCreateOrders() ? `
            <label>Pagamento confirmado
              <select data-payment-for="${row.id}"><option value="">Meio não informado</option><option value="pix">Pix</option><option value="dinheiro">Dinheiro</option></select>
            </label>
            <button type="button" data-text-order="${row.id}" data-origin="presencial">Registrar pago · Balcão</button><button type="button" data-text-order="${row.id}" data-origin="">Registrar sem preencher origem</button>
            <button type="button" data-text-order="${row.id}" data-origin="whatsapp">Registrar pago · Online</button>` : ''}
        </div>
        ${row.payload_snapshot && !row.issued_at ? '<small>Cupom pronto para impressão.</small>' : ''}
        ${row.issued_at?`<small>Cupom preparado · ${row.copies} via(s). A impressão física depende da janela do navegador.</small>`:''}
        ${(row.history||[]).length?`<details><summary>Histórico do recebedor</summary><ol>${row.history.map(item=>`<li>${esc(({order_linked:'Pedido vinculado',coupon_prepared:'Cupom preparado',coupon_reprinted:'Cupom reimpresso',print_dialog_closed:'Janela de impressão fechada',message_content_redacted:'Texto da mensagem removido por retenção'}[item.event_type]||item.event_type))}${item.details?.sale_origin?` · ${item.details.sale_origin==='whatsapp'?'Venda WhatsApp':'Venda presencial'}`:''} · ${esc(item.actor)} · ${esc(new Date(item.created_at).toLocaleString('pt-BR'))}${item.copies?` · ${esc(item.copies)} via(s)`:''}</li>`).join('')}</ol></details>`:''}</article>`
    }).join('') : '<p>Nenhum pedido na fila.</p>';
  }
  try {
    const current = await refreshPrinterStatus();
      if(current?.can_manage_printer&&!queueOnly) {
      void configureWindowsPrinter(dialog);
      const settings = await senderSettings();
      dialog.querySelector('[data-receiver]').textContent = settings.receiver ? 'Número receptor: +' + settings.receiver : 'Número receptor pendente de configuração.';
      const manager = document.createElement('wa4-senders');
      manager.printerSettings = settings;
      manager.canIssue = () => ownsPrinter;
      manager.issueTicket = issueTicket;
      manager.addEventListener('wa4-settings', event => {
        settingsState = {...settingsState, ...event.detail};
      });
      senderPane.replaceChildren(manager);
      retentionForm.elements.retention_days.value = settings.retention_days == null ? '' : String(settings.retention_days);
      settingsState = {revision:settings.revision,copies:settings.copies,senders:settings.senders,include_bot_numbers:settings.include_bot_numbers,retention_days:settings.retention_days};
    }
    await listQueue();
    if(!queueOnly)await loadStorage();
  } catch (error) { inform(error.message); }
  retentionForm.onsubmit = async event => {
    event.preventDefault();
    try {
      const raw = retentionForm.elements.retention_days.value;
      const next = {...settingsState,retention_days:raw ? Number(raw) : null};
      const saved = await senderSettings(next);
      settingsState = {...settingsState,...saved};
      senderPane.querySelector('wa4-senders')?.updateRetention(saved, next.revision);
      inform('Prazo de retenção salvo. A limpeza é executada automaticamente pelo serviço.');
      await loadStorage();
    } catch (error) { inform(error.message); }
  };
  const pairButton = dialog.querySelector('[data-pair]');
  const disconnectButton = dialog.querySelector('[data-disconnect]');
  const qrHost = dialog.querySelector('[data-pair-qr]');
  const connectionChanged = () => window.dispatchEvent(new Event('print-agent-connection-change'));
  async function requestPairQr(automatic = false) {
    if(!dialog.open||pairButton.disabled||disconnectButton.disabled)return;
    pairButton.disabled = true;
    try {
      const data = await printAgentApi('pair','POST',{retry_failed: !automatic});
      if(!dialog.open)return;
      if (data.connected) {
        if(pairTimer){clearInterval(pairTimer);pairTimer=null;}
        qrHost.textContent = 'Número conferido e conectado.';
        dialog.querySelector('[data-connect]').textContent = 'Sessão conectada ao número receptor.';
        connectionChanged();
      } else if (data.failed) {
        if(pairTimer){clearInterval(pairTimer);pairTimer=null;}
        qrHost.textContent = 'Falha ao conectar. Clique em Gerar QR para tentar novamente.';
      } else if (data.qr) {
        const qr = document.createElement('img');
        qr.src = 'data:image/png;base64,' + data.qr;
        qr.alt = 'QR para conectar o número receptor';
        qr.width = 200;
        qr.height = 200;
        qrHost.replaceChildren(document.createTextNode('No telefone receptor, abra WhatsApp → Aparelhos conectados → Conectar um aparelho e escaneie o QR.'), qr);
        if(pairTimer)clearInterval(pairTimer);
        pairTimer=setInterval(() => requestPairQr(true),20000);
      } else {
        if(!qrHost.querySelector('img'))qrHost.textContent = 'Preparando o WhatsApp. O estado será verificado novamente em alguns segundos.';
        if(!pairTimer) pairTimer=setInterval(() => requestPairQr(true),4000);
      }
    } catch (error) {
      if(pairTimer){clearInterval(pairTimer);pairTimer=null;}
      inform(error.message);
    }
    finally { pairButton.disabled = false; }
  }
  pairButton.onclick = () => requestPairQr();
  async function disconnectReceiver(){
    if(!dialog.open||pairButton.disabled||disconnectButton.disabled)return;
    if(!confirm('Desconectar o WhatsApp 4 deste número? Será necessário parear novamente pelo QR.'))return;
    if(pairTimer){clearInterval(pairTimer);pairTimer=null;}
    disconnectButton.disabled=true;
    try {
      await printAgentApi('disconnect','POST',{});
      qrHost.textContent='WhatsApp 4 desconectado. Gere um QR para parear novamente.';
      dialog.querySelector('[data-connect]').textContent='Sessão desconectada.';
      connectionChanged();
    }
    catch(error){inform(error.message);}
    finally{disconnectButton.disabled=false;}
  }
  disconnectButton.onclick = disconnectReceiver;
  if(!queueOnly && connectionAction==='pair')void requestPairQr();
  if(!queueOnly && connectionAction==='disconnect')void disconnectReceiver();
  const syncButton = dialog.querySelector('[data-sync]');
  async function syncMessages() {
    if (!dialog.open || syncButton.disabled) return;
    syncButton.disabled = true;
    try {
      const data = await printAgentApi('sync','POST',{});
      dialog.querySelector('[data-connect]').textContent = data.ready === false
        ? 'A coleta aguarda a migration do agente de impressão.'
        : data.busy ? 'Outro processo já está sincronizando as mensagens.'
        : data.connected
        ? `Sessão conectada · ${data.inserted} mensagem(ns) nova(s)${data.failed?' · '+data.failed+' consulta(s) indisponível(is)':''}.`
        : data.mismatch ? 'Conta pareada diferente do número receptor. Coleta bloqueada.' : 'Sessão atual-04 aguardando conexão no WhatsApp.';
      if (data.truncated_senders?.length) dialog.querySelector('[data-connect]').textContent += ` Limite de páginas atingido para ${data.truncated_senders.length} remetente(s); a revisão precisa continuar.`;
      if (data.connected) qrHost.replaceChildren();
      await listQueue();
    } catch (error) { inform(error.message); }
    finally { syncButton.disabled = false; }
  }
  syncButton.onclick = syncMessages;
  const queueTimer = setInterval(async()=>{if(dialog.open){try{await listQueue();}catch(_){}}},30000);
  dialog.addEventListener('close', () => {clearInterval(queueTimer);if(pairTimer)clearInterval(pairTimer);}, {once:true});
  dialog.querySelector('[data-first]').onclick=()=>listQueue(null).catch(error=>inform(error.message));
  dialog.querySelector('[data-older]').onclick=()=>listQueue(queueRows.at(-1)?.id).catch(error=>inform(error.message));
  search.onsubmit = async event => {
    event.preventDefault();
    if(queueOnly && !selectedMessage) return inform('Selecione primeiro a mensagem a vincular.');
    const token = ++searchGeneration;
    try {
      const orders = await printAgentApi('orders?' + new URLSearchParams({search:search.elements.search.value}));
      if(token===searchGeneration) showOrders(orders);
    }
    catch (error) { inform(error.message); }
  };
  function finishCustomerEdit(){
    editingCustomerFor=null;
    customerSearch.hidden=true;
    customerResults.replaceChildren();
  }
  dialog.querySelector('[data-cancel-customer]').onclick=finishCustomerEdit;
  customerSearch.onsubmit=async event=>{
    event.preventDefault();
    const queueId=editingCustomerFor;
    try{
      const customers=await printAgentApi('queue/'+queueId+'/customers?'+new URLSearchParams({search:customerSearch.elements.search.value}));
      if(editingCustomerFor!==queueId)return;
      customerResults.replaceChildren();
      if(!customers.length)customerResults.textContent='Nenhum cliente encontrado.';
      for(const customer of customers){
        const select=document.createElement('button');
        select.type='button';
        select.textContent=[customer.name,customer.phone].filter(Boolean).join(' · ');
        select.onclick=async()=>{
          if(editingCustomerFor!==queueId||!confirm('Vincular este pedido ao cliente selecionado?'))return;
          select.disabled=true;
          try{
            await printAgentApi('queue/'+queueId+'/customer','POST',{customer_id:customer.id});
            finishCustomerEdit();
            inform('Cliente do pedido atualizado.');
            await listQueue();
          }catch(error){inform(error.message);}
          finally{select.disabled=false;}
        };
        customerResults.append(select);
      }
    }catch(error){inform(error.message);}
  };
  dialog.addEventListener('click',async event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.matches('[data-pane-target]')) return;
    const {link, suggest, order, origin, issue, register, textOrder, editCustomer, cancelAdminTest} = button.dataset;
    if(cancelAdminTest){
      if(!confirm('Cancelar este pedido de teste administrativo e devolver a quantidade ao estoque?'))return;
      button.disabled=true;
      try{
        await printAgentApi('queue/'+cancelAdminTest+'/cancel-admin-test','POST',{});
        inform('Pedido de teste cancelado e estoque estornado.');
        await listQueue();
      }catch(error){inform(error.message);button.disabled=false;}
      return;
    }
    if(editCustomer){
      editingCustomerFor=editCustomer;
      customerResults.replaceChildren();
      customerSearch.hidden=false;
      customerSearch.elements.search.value='';
      customerSearch.elements.search.focus();
      return;
    }
    if (textOrder) {
      const payment = dialog.querySelector(`[data-payment-for="${textOrder}"]`)?.value;
      // Meio opcional para listas WA4 já pagas.
      if (!confirm('Conferiu a novidade, os itens e a ausência de duplicidade? Pedido já pago. O pedido será lançado e o estoque livre será baixado.')) return;
      button.disabled = true;
      try {
        await printAgentApi('queue/'+textOrder+'/register-text','POST',{origin:origin||null,payment_method:payment||null});
        inform('Pedido registrado e cupom pronto para impressão.');
        await listQueue();
      } catch (error) { inform(error.message); }
      finally { button.disabled = false; }
      return;
    }
    if (register) {
      const message = queueRows.find(row => row.id === Number(register));
      if (!message || !message.message_id) return;
      const orderWindow = typeof window.parent.orderForm === 'function' ? window.parent : window;
      if (typeof orderWindow.orderForm !== 'function') {
        return inform('Abra Canais WhatsApp pelo painel para cadastrar o pedido.');
      }
      try {
        await orderWindow.orderForm(null, {id:message.id, text:message.message_text});
      } catch (error) { inform(error.message); }
    }
    if (link) {
      clearLink();
      selectedMessage = Number(link);
      search.elements.search.value = suggest || '';
      search.elements.search.focus();
      if (suggest) search.requestSubmit();
    }
    if (order) {
      if(queueOnly && !queueRows.some(r=>r.id===selectedMessage && r.message_id && !r.order_id))
        return inform('Selecione uma mensagem sem vínculo.');
      button.disabled = true;
      try {
        await printAgentApi('queue','POST',{order_id:order,origin,queue_id:selectedMessage});
        clearLink();
        inform('Pedido vinculado ao cliente e registrado na fila.');
        await listQueue();
      } catch (error) { inform(error.message); button.disabled = false; }
    }
    if (issue) {
      try { inform(await issueTicket(issue,button)); }
      catch(error){inform(error.message)}
    }
  });
}

async function openIncomingOrderQueue() {
  return openPrintAgent({queueOnly:true});
}

function printAgentReceipt(data) {
  const value = price => Number(price).toLocaleString('pt-BR',{style:'currency',currency:'BRL'});
  const rows = data.items.map(item=>`<article class="receipt-item"><strong>${esc(item.name)}</strong>
    <small>Qtd.: ${esc(Number(item.quantity))}${item.price==null?'':` · Unitário: ${esc(value(item.price))} / ${esc(item.unit || 'unidade')}`}</small>
    <b>${item.price==null?'—':esc(value(Number(item.quantity)*Number(item.price)))}</b></article>`).join('');
  const total = data.items.every(item=>item.price!=null) ? value(data.items.reduce((sum,item)=>sum+Number(item.quantity)*Number(item.price),0)) : '';
  const payment = {pix:'Pix',dinheiro:'Dinheiro',credito:'Crédito',nao_informado:'Pago · meio não informado'}[data.order.payment_method] || 'A confirmar';
  const date = data.order.requested_at
    ? new Intl.DateTimeFormat('pt-BR',{dateStyle:'short',timeStyle:'short',timeZone:'America/Sao_Paulo'}).format(new Date(data.order.requested_at)) : '';
  const type = data.origin==='whatsapp'?'Online':data.origin==='presencial'?'Balcão':'Origem não informada';
  return window.renderCouponCopies(`<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Pedido #${esc(data.order.order_number)}</title>
    <style>@page{size:80mm auto;margin:3mm}body{margin:auto;width:74mm;max-width:100%;font:12px Arial;color:#111}
    h1,h2,.receipt-address{text-align:center;margin:4px 0}.receipt-item{display:grid;grid-template-columns:minmax(0,1fr) auto;padding:3px 0}.receipt-item small{grid-column:1}.receipt-item b{grid-column:2;grid-row:1/3;align-self:center}
    .receipt-total{border-top:1px solid #999;display:flex;justify-content:space-between;font-weight:bold}.receipt-footer{margin:6px 0}.receipt-meta{margin:5px 0}</style></head>
    <body><main class="receipt"><h1>Atual Peças</h1><div class="receipt-address">Rua Quinze de Novembro, 377 · Centro · São José dos Campos/SP · CEP 12210-070</div>
    <h2>PEDIDO</h2><div class="receipt-meta">${date?`<div><b>Data:</b> ${esc(date)}</div>`:''}
    <div><b>Nº do pedido:</b> ${esc(data.order.order_number)}</div><div><b>Cliente:</b> ${esc(data.order.customer_name)}</div>
    ${data.reprint?'<div>Reimpressão</div>':''}</div><strong>ITENS</strong>${rows}
    <div class="receipt-total"><span>${total?'TOTAL':'TOTAL A CONFIRMAR'}</span><span>${esc(total)}</span></div>
    <footer class="receipt-footer"><div><b>Tipo pedido:</b> ${type}</div><div><b>Vendedora:</b> ${esc(data.order.seller_name || 'Não informada')}</div>
    <div><b>Pagamento:</b> ${payment}</div></footer></main>
    <script>window.addEventListener('load',()=>setTimeout(()=>window.print(),250));</script></body></html>`);
}


// Compatibility for the deployed settings API. Check again immediately before a write.
async function senderSettings(update) {
  const read = async () => {
    const s = await printAgentApi('settings');
    if(!Array.isArray(s.senders)) throw Error('Configuração indisponível');
    return {...s,revision:s.revision||JSON.stringify([s.senders,s.include_bot_numbers,s.retention_days,s.receiver])};
  };
  const current = await read();
  if(!update)return current;
  if(update.revision!==current.revision)throw Error('Lista atualizada em outra janela.');
  const {senders,include_bot_numbers,retention_days}=update;
  await printAgentApi('settings','PUT',{senders,include_bot_numbers,retention_days,copies:2});
  const result=await read();
  if(JSON.stringify([...senders].sort())!==JSON.stringify([...result.senders].sort())||
    result.include_bot_numbers!==include_bot_numbers||result.retention_days!==retention_days)
    throw Error('Lista atualizada em outra janela.');
  return result;
}
async function recentSenderTickets(){
  const queue=await printAgentApi('queue');
  const rows=queue.filter(t=>t.order_id&&t.message_id&&t.sender).map(t=>{
    const native=t.payload_snapshot?.native_state;
    let state='review',reason='Sem confirmação da impressora';
    if(!t.payment_confirmed)reason='Conferir pagamento';
    else if(!t.issued_at){state='pending';reason='Sem emissão registrada'}
    else if(native==='claimed'){state='processing';reason='Coletor sem retorno'}
    else if(native==='needs_review')reason='Falha no coletor · conferir papel';
    else if(native==='spooled'){state='sent';reason='Sem confirmação física'}
    return {id:t.id,sender:t.sender,created_at:t.created_at,message_occurred_at:t.message_occurred_at,
      issued_at:t.issued_at,order_number:t.order_number,payment_confirmed:t.payment_confirmed,history:t.history,state,reason};
  });
  return {rows,limited:true};
}
/* Uses the same admin settings as the WhatsApp 4 print queue. */
(() => {
  const endpoint = '/api/print-agent/settings';
  const digits = value => value.replace(/\D/g, '');
  const format = number => {
    const match = /^55(\d{2})(\d{4,5})(\d{4})$/.exec(number);
    return match ? '+55 (' + match[1] + ') ' + match[2] + '-' + match[3] : '+' + number;
  };

  class SenderManager extends HTMLElement {
    connectedCallback() {
      const embedded = Boolean(this.printerSettings?.revision);
      const isAdmin = () => embedded ? this.isConnected : window.panelAuth?.user?.login_mode === 'admin';
      if (!isAdmin() || this.shadowRoot) return;
      const settingsApi = body => embedded
        ? senderSettings(body)
        : api(endpoint, body ? {method:'PUT', body:JSON.stringify(body)} : {cache:'no-store'});
      const root = this.attachShadow({mode: 'open'});
      root.innerHTML = `<style>
:host{display:block;grid-column:1/-1;min-width:0;max-width:100%;overflow:auto;color:#212b37;font:14px/1.4 "Segoe UI",sans-serif}
*{box-sizing:border-box}section{background:#fff;border:1px solid #aeb6bf;border-radius:6px;box-shadow:0 1px 3px #0001;overflow:hidden}
header,form,.row,.tools,.rule{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
header,.tools,.rule,form,footer{padding:10px 14px}
header,.row,.rule{border-bottom:1px solid #dae0e6}header{background:linear-gradient(#fff,#eff2f5)}
h2{font-size:18px;margin:0;flex:1 1 200px}p{margin:0}label,strong{font-weight:600}
button,input{background:white;border:1px solid #abb5bf;border-radius:4px;color:inherit;font:inherit;min-height:34px;padding:5px 11px}
button{cursor:pointer;font-weight:600;background:linear-gradient(white,#eef1f4)}
button:hover{border-color:#365a71;background:#eaf2fa}button:disabled{opacity:.55;cursor:wait}
input{box-shadow:inset 0 2px 3px #16284012;min-width:0;width:100%}
:focus-visible{outline:3px solid #3477b8;outline-offset:1px}
#action{background:#235777;border-color:#235777;color:#fff}#action:hover{background:#143e58}
#count{color:#254963;background:#e2edf5;border-radius:15px;padding:3px 10px;font-weight:600}
.rule{background:#f7fafc;cursor:pointer}.rule input{width:18px;height:18px;min-height:0;accent-color:#235777}
small{display:block;font-size:13px;font-weight:400;color:#526070}
form{align-items:end;padding-bottom:6px}form label,.tools label{flex:1 1 220px}form input{margin-top:4px}
.tools{justify-content:space-between;background:#f0f3f6;border-block:1px solid #d5dde4;padding-block:6px}
.tools input{width:min(100%,260px)}.row{padding:6px 14px}.row strong{flex:1 1 162px;font-variant-numeric:tabular-nums}
.row:last-child{border:0}.row:hover{background:#f7fafc}.remove{color:#9f2e35}
:host([hidden]){display:none}.rule span{flex:1 1 190px}
#list{max-height:clamp(145px,32vh,360px);overflow:auto}.empty{text-align:center;padding:20px;color:#556578}
#notice{padding:3px 14px 9px;font-size:13px;color:#16614d}#notice.error{color:#a21d29;font-weight:600}
footer{border-top:1px solid #dbe2e8;color:#53606c;font-size:13px}
[hidden]{display:none!important}#orders{color:#164e70;border-color:#85adc2}
.filters,#summary,.ticket{display:grid;gap:10px;align-items:center;padding:10px 14px}
.filters{grid-template-columns:1.2fr 1fr .65fr;background:#f6f8fa}.filters label{min-width:0}
select{display:block;width:100%;font:inherit;padding:7px;border:1px solid #a9b9c6;border-radius:4px;background:white}
#summary{grid-template-columns:repeat(3,1fr);font-weight:600;color:#294861}
#summary span{padding:8px 12px;background:#ebf3f8;border-radius:5px}#summary span:nth-child(2){background:#fff0d8;color:#864600}
#summary span:last-child{background:#e1f5ed;color:#11634c}
#receipts{max-height:34vh;overflow:auto}.ticket{grid-template-columns:1.25fr 1fr auto;border-top:1px solid #dde4e8}
.ticket small{font-variant-numeric:tabular-nums}.ticket button{color:#164865;background:#f4f9fc}
.ticket details{grid-column:1/-1}.ticket summary{cursor:pointer;color:#275575;font-size:13px}
#ledgerNote{padding:0 14px 8px;color:#495b68;font-size:13px}
@media(max-width:620px){.filters,.ticket{grid-template-columns:1fr}#summary{gap:4px;padding:6px}#summary span{padding:6px;font-size:12px}}
</style>
<section aria-label="Gerenciador de remetentes">
<header><h2>Remetentes autorizados</h2><button id="orders" type="button">Pedidos por número</button><button type="button" id="reload">Atualizar</button></header>
<div id="manage"><label class="rule"><input id="include" type="checkbox"><span>Autorizar os canais 1, 2 e 3<small>Inclui as linhas conectadas na recepção de pedidos. A impressão depende do computador coletor.</small></span></label>
<form><label><span id="label">Adicionar telefone</span><input id="phone" type="tel" autocomplete="off" maxlength="28" placeholder="DDD + número ou +código do país" inputmode="tel" aria-describedby="notice" required></label><button id="action" type="submit">Autorizar número</button><button type="button" id="cancel" hidden>Cancelar</button></form>
<p id="notice" role="status" aria-live="polite"></p>
<div class="tools"><label for="search">Lista manual &nbsp; <span id="count"></span></label><input type="search" id="search" aria-label="Buscar por número" placeholder="Buscar por número" autocomplete="off"></div>
<div id="list"></div>
<footer>Brasil: informe DDD e telefone. Para outro país, comece com +. Salvar não ativa o coletor.</footer></div>
<div id="ledger" hidden>
<div class="filters"><label>Remetente<select id="who"></select></label><label>Situação<select id="which"><option value="">Todas</option><option value="pending">Não enviados</option><option value="review">Conferir saída</option><option value="sent">Aceitos pela fila</option><option value="processing">Em envio</option></select></label><label>Pedido<input type="search" id="find" placeholder="Número"></label></div>
<div id="summary"></div><div id="ledgerNote" role="status"></div><div id="receipts"></div>
<footer>O aceite da fila de impressão não comprova saída em papel. Confira o equipamento antes de repetir. A reimpressão não altera o estoque.</footer>
</div>
</section>`;
      const $ = selector => root.querySelector(selector);
      const editor = $('form'), phone = $('#phone'), search = $('#search'), include = $('#include');
      const count = $('#count'), list = $('#list'), notice = $('#notice');
      let saved, editing = null, busy = false;
      const syncSettings = () => this.dispatchEvent(new CustomEvent('wa4-settings', {detail: saved}));
      this.updateRetention = (result, previous) => {
        if (saved?.revision === previous) saved = {...saved, ...result};
      };
      const message = (value, error = false) => {
        notice.textContent = value;
        notice.classList.toggle('error', error);
      };
      function reset() {
        editing = null;
        phone.value = '';
        $('#action').textContent = 'Autorizar número';
        $('#label').textContent = 'Adicionar telefone';
        $('#cancel').hidden = true;
      }
      function paint() {
        const numbers = saved?.senders || [];
        count.textContent = numbers.length + ' de 30';
        include.checked = saved?.include_bot_numbers === true;
        const visible = numbers.filter(n => n.includes(digits(search.value)));
        list.replaceChildren();
        if (!visible.length) {
          const empty = document.createElement('p');
          empty.className = 'empty';
          empty.textContent = !saved ? 'Lista indisponível' : numbers.length ? 'Nenhum número encontrado.' : 'Nenhum remetente adicional cadastrado.';
          list.append(empty);
        }
        for (const n of visible) {
          const row = document.createElement('div');
          row.className = 'row';
          const name = document.createElement('strong');
          name.textContent = format(n);
          row.append(name);
          for (const label of ['Pedidos','Editar','Remover']) {
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = label;
            button.setAttribute('aria-label', label + ' ' + format(n));
            button.className = label === 'Remover' ? 'remove' : '';
            button.onclick = () => {
              if (busy) return;
              if (label === 'Pedidos') return showOrders(n);
              if (label === 'Editar') {
                editing = n;
                phone.value = format(n);
                $('#action').textContent = 'Salvar alteração';
                $('#label').textContent = 'Editar remetente';
                include.disabled = true;
                $('#cancel').hidden = false;
                message('Altere o número e salve.');
                phone.focus();
                phone.select();
              } else if (confirm('Remover ' + format(n) + ' da lista manual? Se for uma linha dos canais 1, 2 ou 3, a autorização dos canais continua valendo.')) {
                save(numbers.filter(x => x !== n), saved.include_bot_numbers, 'Remetente removido.');
              }
            };
            row.append(button);
          }
          list.append(row);
        }
        lock(busy);
      }
      function lock(value) {
        busy = value;
        root.querySelectorAll('#manage input,#manage button,header button').forEach(control => {
          control.disabled = value || (!saved && control.id !== 'reload');
        });
        $('#reload').disabled = value;
        $('#include').disabled = value || !saved || editing !== null || !!phone.value;
      }
      const ledger=$('#ledger'), who=$('#who'), which=$('#which'), find=$('#find');
      let tickets=[], requestId=0;
      const element=(tag,content)=>{const el=document.createElement(tag);el.textContent=content;return el};
      const date=value=>value?new Date(value).toLocaleString('pt-BR',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',timeZone:'America/Sao_Paulo'}):'';
      const states={pending:'Não enviado',review:'Conferir saída',sent:'Aceito pela fila',processing:'Em envio'};
      const labels={coupon_reprinted:'Reimpressão solicitada',coupon_print_authorized:'Envio autorizado',print_dialog_closed:'Janela fechada',coupon_prepared:'Cupom preparado',order_linked:'Pedido vinculado',physical_output_manually_confirmed:'Conferência manual'};
      function renderOrders(){
        const group=tickets.filter(t=>!who.value||t.sender===who.value);
        const total=(n,s)=>n+' '+s+(n===1?'':'s');
        $('#summary').replaceChildren(...[total(group.length,'pedido'),total(group.filter(t=>t.state==='pending').length,'não enviado'),total(group.filter(t=>t.state==='sent').length,'aceito')].map(x=>element('span',x)));
        const rows=group.filter(t=>(!which.value||which.value===t.state)&&String(t.order_number).includes(find.value.trim().replace(/^#/,'')));
        const list=$('#receipts');list.replaceChildren();
        if(!rows.length)list.append(element('div','Nenhum pedido neste filtro.'));
        for(const t of rows){
          const row=element('div','');row.className='ticket';
          const title=element('div','');title.append(element('strong','Pedido #'+t.order_number),element('small',format(t.sender)+' · '+date(t.message_occurred_at||t.created_at)));
          const info=element('div','');info.append(element('strong',states[t.state]),element('small',t.reason));
          const action=element('button',t.issued_at?'Reimprimir':'Imprimir');action.type='button';
          action.disabled=!t.payment_confirmed||t.state==='processing'||!this.canIssue?.();
          if(action.disabled)action.title='Use o coletor ativo com pagamento registrado e sem envio em andamento.';
          action.onclick=async()=>{
            if(!confirm((t.issued_at?'Já conferiu a saída anterior? Reimprimir':'Confira se o cupom já saiu. Enviar')+' duas vias do pedido #'+t.order_number+'?'))return;
            action.disabled=true;
            try{const msg=await this.issueTicket(t.id,action);await showOrders(who.value,true);$('#ledgerNote').textContent=msg}
            catch(error){$('#ledgerNote').textContent=error.message}
            finally{action.disabled=false}
          };
          row.append(title,info,action);
          const events=(t.history||[]).filter(h=>labels[h.event_type]);
          if(events.length){
            const more=element('details','');more.append(element('summary','Histórico recente'));
            for(const h of events)more.append(element('small',date(h.created_at)+' · '+labels[h.event_type]));
            row.append(more);
          }
          list.append(row);
        }
      }
      const draw=renderOrders.bind(this);
      async function showOrders(number='',keep=false){
        const serial=++requestId;
        if(!keep){which.value='';find.value=''}
        $('#manage').hidden=true;ledger.hidden=false;$('#orders').textContent='Voltar aos remetentes';
        $('h2').textContent='Pedidos por número';
        $('#ledgerNote').textContent='Consultando pedidos…';$('#receipts').replaceChildren();$('#summary').replaceChildren();
        try{
          const result=await (embedded?recentSenderTickets():api('/api/print-agent/sender-orders',{cache:'no-store'}));
          if(serial!==requestId)return;
          tickets=result.rows;
          who.replaceChildren(new Option('Todos os números',''));
          const numbers=new Set([...saved.senders,...tickets.map(t=>t.sender)]);
          for(const n of [...numbers].sort())who.add(new Option(format(n),n));
          who.value=numbers.has(number)?number:'';
          $('#ledgerNote').textContent=(result.limited?'Recorte de até 60 registros da fila, com prioridade para pendências. ':'')+(thisManager.canIssue?.()?'Horários de São Paulo.':'Consulta disponível. Para imprimir, use o computador coletor ativo.');
          draw();
        }catch(error){if(serial===requestId)$('#ledgerNote').textContent='Não foi possível consultar os pedidos. Use Atualizar.'}
      }
      const thisManager=this;
      who.onchange=which.onchange=find.oninput=draw;
      $('#orders').onclick=()=>{
        if(!ledger.hidden){
          requestId++;ledger.hidden=true;$('#manage').hidden=false;
          $('h2').textContent='Remetentes autorizados';$('#orders').textContent='Pedidos por número';return;
        }
        showOrders();
      };
      const load = async () => {
        lock(true);
        message('Carregando remetentes…');
        try {
          if (!isAdmin()) throw Error();
          const data = this.printerSettings || await settingsApi();
          this.printerSettings = null;
          if (!isAdmin() || !Array.isArray(data.senders) || !data.revision) throw Error();
          saved = data;
          syncSettings();
          reset();
          search.value = '';
          message('As alterações valem para todos os acessos ao WhatsApp 4.');
        } catch {
          saved = null;
          message('Não foi possível carregar a lista. Confira o acesso de administrador e a versão do painel.', true);
        } finally {
          lock(false);
          paint();
        }
      }
      const save = async (senders, automatic, success) => {
        if (busy || !saved || !isAdmin()) return;
        lock(true);
        message('Salvando…');
        try {
          const body = {senders, include_bot_numbers: automatic, revision: saved.revision,
            retention_days: saved.retention_days, copies: saved.copies};
          const result = await settingsApi(body);
          if (!result.revision || !Array.isArray(result.senders) || !isAdmin()) throw Error();
          saved = {...saved, ...result};
          syncSettings();
          reset();
          search.value = '';
          message(success);
        } catch (error) {
          message(error.message?.includes('atualizada') ? 'Lista atualizada em outra janela. Clique em Atualizar antes de tentar novamente.' : 'Não foi possível confirmar a gravação. Atualize a lista e confira o número.', true);
        } finally {
          lock(false);
          paint();
        }
      }
      editor.onsubmit = event => {
        event.preventDefault();
        if (!saved || busy) return;
        const raw = phone.value.trim(), local = digits(raw);
        const n = !raw.startsWith('+') && [10,11].includes(local.length) ? '55'+local : local;
        const invalid = reason => {message(reason, true); phone.focus();};
        if ((!raw.startsWith('+') && !n.startsWith('55')) || !/^\+?[0-9() .-]+$/.test(raw) || !/^[1-9]\d{9,14}$/.test(n) ||
            (n.startsWith('55') && !/^55[1-9]\d(?:9\d{8}|[2-5]\d{7})$/.test(n))) {
          return invalid('Informe o código do país, DDD e número completo. Exemplo de formato +55 (DD) 9XXXX-XXXX.');
        }
        if (n === saved.receiver) return invalid('Este é o número receptor do WhatsApp 4.');
        if (n === editing) return invalid('O número não mudou.');
        if (saved.senders.includes(n)) return invalid('Este número já está cadastrado.');
        if (editing === null && saved.senders.length >= 30) return invalid('Limite de 30 números. Edite ou remova um remetente.');
        const next = editing === null ? [...saved.senders, n] : saved.senders.map(x => x === editing ? n : x);
        if (!confirm(editing === null ? 'Autorizar ' + format(n) + ' a enviar pedidos ao WhatsApp 4?' :
          'Substituir ' + format(editing) + ' por ' + format(n) + ' na lista manual?')) return;
        save(next, saved.include_bot_numbers, editing === null ? 'Remetente adicionado.' : 'Remetente atualizado.');
      };
      include.onchange = () => {
        const next = include.checked;
        include.checked = saved.include_bot_numbers;
        if (confirm((next ? 'Incluir' : 'Deixar de incluir') + ' os canais 1, 2 e 3 na recepção de pedidos? A lista manual será mantida.')) {
          save(saved.senders, next, 'Regra das linhas automáticas atualizada.');
        }
      };
      phone.oninput = () => {
        lock(busy);
        const raw=phone.value.trim(), value=digits(raw);
        const n=!raw.startsWith('+') && [10,11].includes(value.length)?'55'+value:value;
        const duplicate=saved?.senders.includes(n) && n!==editing;
        message(duplicate?'Número já cadastrado. Use a busca para editar.':raw?'Confira o remetente: '+format(n):'',duplicate);
      };
      search.oninput = paint;
      $('#cancel').onclick = () => {reset(); lock(false); message('Edição cancelada.'); phone.focus();};
      $('#reload').onclick = () => {
        if (!ledger.hidden) return showOrders(who.value,true);
        if (!phone.value || confirm('Descartar o número em edição e atualizar a lista?')) load();
      };
      load();
    }
  }
  if (!customElements.get('wa4-senders')) customElements.define('wa4-senders', SenderManager);
})();
// Keep the collected-order queue reachable from Pedidos / Lista de pedidos.
if (window === window.top) {
  const ensureWhatsAppQueueShortcut = () => {
    const heading = document.querySelector('.orders-list-card .orders-card-title');
    if (!heading || !heading.parentElement) return;
    if (window.panelAuth?.can?.('settings:manage') === true && !heading.parentElement.querySelector('[data-wa4-review]')) {
      const note = document.createElement('button');
      note.type = 'button';
      note.dataset.wa4Review = '1';
      note.textContent = 'Consultar pendências WA4';
      note.addEventListener('click', () => openPrintAgent({queueOnly:true, pending:true}));
      heading.after(note);
      printAgentApi('wa4-review').then(rows => {
        note.textContent = rows.length ? 'Pendências WA4 (' + rows[0].total + ')' : 'WA4 sem pendências';
        note.title = rows.map(row => row.wa4_review).join(' · ');
      }).catch(() => { note.textContent = 'Pendências WA4 indisponíveis'; });
    }
    if (heading.parentElement.querySelector('[data-wa4-shortcut], [onclick*="openIncomingOrderQueue"]')) return;

    const canReadQueue = window.panelAuth?.can?.('orders:view') === true ||
      window.panelAuth?.can?.('orders:create') === true ||
      window.panelAuth?.can?.('settings:manage') === true;
    if (!canReadQueue) return;

    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'secondary';
    button.dataset.wa4Shortcut = '1';
    button.textContent = 'Fila WhatsApp 4';
    button.setAttribute('aria-label', 'Abrir pedidos recebidos pelo WhatsApp 4');
    button.addEventListener('click', () => openIncomingOrderQueue());
    heading.after(button);
  };

  if (document.body) {
    new MutationObserver(ensureWhatsAppQueueShortcut).observe(document.body, {
      subtree: true,
      childList: true
    });
  }
  ensureWhatsAppQueueShortcut();
}
