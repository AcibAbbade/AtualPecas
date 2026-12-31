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
    dialog.print-agent .pa-tabs{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:5px;margin-bottom:8px;padding:4px;border:1px solid #9ca5aa;border-radius:5px;background:linear-gradient(#f8f9f9,#d0d3d4);box-shadow:inset 0 1px 2px #fff,0 2px 3px #0002}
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
  const retentionForm = dialog.querySelector('[data-retention-settings]');
  const search = dialog.querySelector('[data-search]');
  const customerSearch = dialog.querySelector('[data-search-customer]');
  const customerResults = dialog.querySelector('[data-customer-results]');
  let editingCustomerFor = null;
  const matches = dialog.querySelector('[data-matches]');
  let selectedMessage = null;
  let queueRows = [];
  let ownsPrinter = false;
  let settingsState = {copies:2,senders:[],include_bot_numbers:true,retention_days:180};
  function selectPane(key){
    dialog.querySelectorAll('[data-pane-target]').forEach(button=>button.setAttribute('aria-selected',String(button.dataset.paneTarget===key)));
    dialog.querySelectorAll('[data-pane]').forEach(pane=>pane.hidden=pane.dataset.pane!==key);
  }
  if(!queueOnly)selectPane(initialPane==='whatsapp'?'printer':initialPane);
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
      retentionForm.hidden=!current.can_manage_printer;
      deviceLabelField.disabled=!current.can_manage_printer||Boolean(current.is_designated_here);
      if(current.designated_owner_label&&!deviceLabelField.value)deviceLabelField.value=current.designated_owner_label;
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
      const nativeState = row.payload_snapshot?.native_state || '';
      let couponStatus = '';
      if (row.order_status === 'cancelado') couponStatus = '<small>Pedido cancelado.</small>';
      else if (!row.payment_confirmed) couponStatus = '<small>Aguardando pagamento confirmado.</small>';
      else if (!row.payload_snapshot) couponStatus = '<small>Cupom ainda não preparado para o coletor.</small>';
      else if (!row.issued_at) couponStatus = '<small>Cupom aguardando retirada pelo coletor.</small>';
      else if (nativeState === 'spooled') couponStatus = '<small>Cupom impresso pelo coletor (2 vias).</small>';
      else if (nativeState === 'claimed') couponStatus = '<small>Cupom em impressão pelo coletor.</small>';
      else if (nativeState === 'needs_review') couponStatus = '<small>Falha na impressão — verifique o coletor.</small>';
      else couponStatus = '<small>Cupom emitido.</small>';
      const actionMarkup = row.order_id
        ? `${couponStatus}
           ${row.admin_test_order && row.order_status!=='cancelado' ? `<button type="button" data-cancel-admin-test="${row.id}">Cancelar teste (estornar estoque)</button>` : ''}
           ${row.admin_test_order && row.order_status==='cancelado' ? '<small>Teste administrativo cancelado (estoque estornado)</small>' : ''}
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
        ${row.payload_snapshot && !row.issued_at ? '<small>Cupom pronto para o coletor.</small>' : ''}
        ${(row.history||[]).length?`<details><summary>Histórico do recebedor</summary><ol>${row.history.map(item=>`<li>${esc(({order_linked:'Pedido vinculado',coupon_prepared:'Cupom preparado',coupon_reprinted:'Cupom reimpresso',print_dialog_closed:'Janela de impressão fechada',message_content_redacted:'Texto da mensagem removido por retenção'}[item.event_type]||item.event_type))}${item.details?.sale_origin?` · ${item.details.sale_origin==='whatsapp'?'Venda WhatsApp':'Venda presencial'}`:''} · ${esc(item.actor)} · ${esc(new Date(item.created_at).toLocaleString('pt-BR'))}${item.copies?` · ${esc(item.copies)} via(s)`:''}</li>`).join('')}</ol></details>`:''}</article>`
    }).join('') : '<p>Nenhum pedido na fila.</p>';
  }
  try {
    const current = await refreshPrinterStatus();
    if(current?.can_manage_printer&&!queueOnly) {
      void configureWindowsPrinter(dialog);
      const settings = await senderSettings();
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
      inform('Prazo de retenção salvo. A limpeza é executada automaticamente pelo serviço.');
      await loadStorage();
    } catch (error) { inform(error.message); }
  };
  const queueTimer = setInterval(async()=>{if(dialog.open){try{await listQueue();}catch(_){}}},30000);
  dialog.addEventListener('close', () => {clearInterval(queueTimer);}, {once:true});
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
