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
  const feedback=find('collector-feedback'), pauseBtn=find('collector-pause'), scanBtn=find('collector-scan'), sender=find('training-sender'), alertEl=find('collector-alert');
  const manualList=find('manual-list'), manualFeedback=find('manual-feedback'), manualIp=find('manual-ip'), manualName=find('manual-name'), manualForm=find('manual-ip-form');
  const intakeStatus=find('intake-status'), intakeToggle=find('intake-toggle'), intakeFeedback=find('intake-feedback');
  let data=null, intake=null;
  const ADMIN_TEST_SENDER='5512988974666';
  const virtual=p=>/pdf|xps|onenote|fax|portprompt|file:|nul:/i.test(p.name+' '+p.port);
  const safe=value=>String(value??'').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const kindLabel=p=>p.kind==='serial'?'USB / Serial':p.kind==='network'?'Rede / IP (TCP 9100)':'Windows';
  function render(){
    if(!data)return;
    const selection=data.selection||{};
    const active=Boolean(selection.mode&&selection.mode!=='paused');
    const stations=Array.isArray(data.stations)?data.stations:[];
    const selectedStation=selection.station?stations.find(s=>String(s.station)===String(selection.station)):null;
    if(selection.station){
      const stationName=selectedStation?.label||selection.station;
      const online=selectedStation?Boolean(selectedStation.online):false;
      statusEl.textContent=active
        ?`Coletor ativo: ${stationName} (${online?'online':'sem comunicação'}) · ${selection.name||'impressora'} · ${selection.port||''}${selection.mode==='default'?' · padrão do Windows':''} · ${selection.width||42} colunas`
        :'Impressão pausada — nenhum computador está retirando cupons. Escolha uma impressora abaixo para retomar.';
    } else {
      statusEl.textContent=stations.length
        ?`${stations.filter(s=>s.online).length} computador(es) online. Escolha uma impressora abaixo para ativar o coletor.`
        :'Nenhum computador com o agente conectado. Baixe o agente no computador que tem a impressora USB.';
    }
    const selectedOnline=Boolean(selectedStation?.online);
    if(active && selection.station && !selectedOnline){
      alertEl.hidden=false;
      alertEl.textContent=`Coletor sem comunicação${selectedStation?` — ${selectedStation.label||selectedStation.station}`:''}: os cupons ficam aguardando a reconexão. Pedidos e baixas continuam sendo registrados.`;
    } else if(active && !selection.station){
      alertEl.hidden=false;
      alertEl.textContent='Nenhum coletor ativo configurado. Escolha uma impressora abaixo para ativar a impressão automática.';
    } else {
      alertEl.hidden=true;
      alertEl.textContent='';
    }
    pauseBtn.disabled=!selection.station||selection.mode==='paused';
    if(!stations.length){
      listBox.innerHTML='<p class="pa-note">Nenhum computador conectado. Use <b>Baixar agente Windows</b>, extraia o ZIP e execute <b>INSTALAR.cmd</b> no computador da impressora.</p>';
      return;
    }
    listBox.innerHTML=stations.map(station=>{
      const printers=(station.printers||[]).filter(p=>!virtual(p));
      const defaultPrinter=printers.find(p=>p.kind==='spooler'&&p.default);
      const stationName=safe(station.label||String(station.station).slice(0,8));
      const online=Boolean(station.online);
      const stationSelected=Boolean(selection.station&&String(selection.station)===String(station.station));
      const badges=`<span class="collector-pill ${online?'online':'offline'}">${online?'online':'sem comunicação'}</span>${stationSelected?`<span class="collector-pill active">${active?'coletor ativo':'coletor pausado'}</span>`:''}`;
      const testInfo=data?.test_print&&String(data.test_print.station)===String(station.station)?data.test_print:null;
      const testLabels={pending:'Teste solicitado; aguardando o computador retirar…',claimed:'Teste enviado ao computador; aguardando confirmação…',done:'Teste de impressão concluído',failed:'Falha no teste de impressão',expired:'Teste expirou sem resposta do computador'};
      const testBusy=Boolean(testInfo&&['pending','claimed'].includes(testInfo.status));
      const testStatus=testInfo?`<p class="pa-note collector-test test-${safe(testInfo.status)}"><b>Teste de impressão:</b> ${safe(testLabels[testInfo.status]||testInfo.status)}${testInfo.result?` · ${safe(testInfo.result)}`:''}</p>`:'';
      const rows=printers.length?printers.map((p,index)=>{
        const isCurrent=active&&stationSelected&&selection.name===p.name&&selection.port===p.port;
        const isDefault=p.kind==='spooler'&&p.default;
        const disabled=!online||p.offline||isCurrent;
        const testDisabled=!online||p.offline||testBusy;
        const text=isCurrent?'Em uso':isDefault?'Usar padrão do Windows':'Usar esta impressora';
        return `<div class="collector-printer${isCurrent?' active':''}"><div><b>${safe(p.name)}</b> · ${safe(p.port)} <small class="pa-note">(${kindLabel(p)}${isDefault?' · Padrão do Windows':''}${p.offline?' · offline':''})</small></div><div class="collector-actions"><button type="button" data-use-printer="${index}" data-station="${safe(station.station)}" ${disabled?'disabled':''}>${text}</button><button type="button" data-test-printer="${index}" data-station="${safe(station.station)}" ${testDisabled?'disabled':''}>Testar impressão</button></div></div>`;
      }).join(''):'<p class="pa-note">Nenhuma impressora física detectada neste computador.</p>';
      const diag=station.diagnostics?`<p class="pa-note">Último status: ${safe(station.diagnostics)}</p>`:'';
      const checks=Array.isArray(station.checks)?station.checks:[];
      const okCount=checks.filter(c=>c.status==='ok').length;
      const checksMarkup=`<details class="collector-diag"><summary>Diagnóstico de pré-requisitos (${okCount}/${checks.length} ok)</summary>${checks.length?`<ul>${checks.map(c=>`<li class="chk-${safe(c.status)}"><b>${safe(c.label)}:</b> ${safe(c.detail)}</li>`).join('')}</ul>`:'<p class="pa-note">O computador ainda não enviou o diagnóstico.</p>'}${station.environment?`<details><summary>Ambiente técnico</summary><pre>${safe(station.environment)}</pre></details>`:''}</details>`;
      return `<article class="collector-card${stationSelected?' active':''}"><b>${stationName}</b>${badges}<p class="pa-note">Padrão do Windows: ${defaultPrinter?safe(defaultPrinter.name+' · '+defaultPrinter.port):'não detectado'}</p>${testStatus}${diag}${checksMarkup}${rows}</article>`;
    }).join('');
    listBox.querySelectorAll('[data-use-printer]').forEach(button=>{
      button.onclick=async()=>{
        const station=stations.find(s=>String(s.station)===String(button.dataset.station));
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
    listBox.querySelectorAll('[data-test-printer]').forEach(button=>{
      button.onclick=async()=>{
        const station=stations.find(s=>String(s.station)===String(button.dataset.station));
        const printers=(station?.printers||[]).filter(p=>!virtual(p));
        const p=printers[Number(button.dataset.testPrinter)];
        if(!station||!p)return;
        if(!confirm(`Enviar um cupom TESTE em 2 vias para ${p.name} · ${p.port} em ${station.label||station.station}? Nenhum pedido ou estoque será alterado.`))return;
        button.disabled=true;
        feedback.textContent='Solicitando teste de impressão ao computador…';
        try{
          await printAgentApi('printer/windows/test-print','POST',{station:station.station,name:p.name,port:p.port,kind:p.kind});
          feedback.textContent='Teste solicitado. Aguardando o computador confirmar a impressão…';
          await load();
          setTimeout(()=>{load().catch(()=>{});},2500);
          setTimeout(()=>{load().catch(()=>{});},6000);
          setTimeout(()=>{load().catch(()=>{});},12000);
        }catch(error){feedback.textContent=error.message;button.disabled=false;}
      };
    });
  }
  function renderIntake(){
    if(!intake)return;
    const enabled=Boolean(intake.enabled);
    intakeStatus.textContent=enabled
      ? 'Assistente de coleta ativo — novas mensagens do WhatsApp 4 são interpretadas automaticamente e podem gerar pedido pago, baixa de estoque e cupom.'
      : 'Assistente de coleta desativado — somente impressão. Novas mensagens do WhatsApp 4 ficam registradas como recepção manual, sem tentativa de identificar cliente, sem criar pedido/baixar estoque automaticamente.';
    intakeToggle.textContent=enabled?'Desativar assistente (manter somente impressão)':'Reativar assistente de coleta';
    intakeToggle.disabled=false;
  }
  function renderManual(){
    const items=Array.isArray(data?.manual_network_printers)?data.manual_network_printers:[];
    if(!items.length){
      manualList.innerHTML='<p class="pa-note">Nenhuma impressora IP cadastrada manualmente.</p>';
      return;
    }
    manualList.innerHTML=items.map((m,index)=>`<div class="collector-printer"><div><b>${safe(m.name)}</b> · ${safe(m.host+':'+m.port)}</div><button type="button" data-remove-manual="${index}">Remover</button></div>`).join('');
    manualList.querySelectorAll('[data-remove-manual]').forEach(button=>{
      button.onclick=async()=>{
        const item=items[Number(button.dataset.removeManual)];
        if(!item||!confirm(`Remover ${item.host}:${item.port} das impressoras IP cadastradas?`))return;
        button.disabled=true;
        try{
          await printAgentApi('printer/windows/network-printers?host='+encodeURIComponent(item.host)+'&port='+encodeURIComponent(item.port),'DELETE');
          manualFeedback.textContent='Impressora IP removida.';
          await load();
        }catch(error){manualFeedback.textContent=error.message;button.disabled=false;}
      };
    });
  }
  async function load(){
    try{
      data=await printAgentApi('printer/windows');
      try { intake=await printAgentApi('collection-assistant'); } catch (intakeError) { intake=null; intakeFeedback.textContent=intakeError.message; }
      find('training-label').textContent='Linhas de teste · '+(data.tests.map(n=>'final '+n.slice(-4)).join(', ')||'Nenhuma');
      sender.replaceChildren(new Option('Escolha uma linha autorizada',''));
      for(const n of data.senders.filter(n=>!data.tests.includes(n)&&n!==ADMIN_TEST_SENDER)){
        const repeated=data.senders.some(m=>m!==n&&m.slice(-4)===n.slice(-4));
        sender.add(new Option(repeated?n:'Final '+n.slice(-4),n));
      }
      render();
      renderIntake();
      renderManual();
    }catch(error){
      data=null;statusEl.textContent='Falha ao consultar os computadores.';
      feedback.textContent=error.message;listBox.innerHTML='';
    }
  }
  find('collector-reload').onclick=load;
  find('collector-download').onclick=()=>{const link=document.createElement('a');link.href='/api/print-agent/native/agent-installer';link.download='Agente_AtualPecas_Windows.zip';document.body.append(link);link.click();link.remove();};
  scanBtn.onclick=async()=>{
    scanBtn.disabled=true;
    feedback.textContent='Solicitando busca de impressoras de rede (TCP 9100) ao computador coletor…';
    try{
      await printAgentApi('printer/windows/scan-network','POST',{});
      feedback.textContent='Busca solicitada. Aguardando o computador coletor responder…';
      setTimeout(()=>{load().catch(()=>{});},6000);
      setTimeout(()=>{load().catch(()=>{});},12000);
    }catch(error){feedback.textContent=error.message;}
    finally{scanBtn.disabled=false;}
  };
  manualForm.onsubmit=async event=>{
    event.preventDefault();
    const raw=String(manualIp.value||'').trim();
    const match=/^(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?$/.exec(raw);
    if(!match){manualFeedback.textContent='Informe IP:porta (ex.: 192.168.0.31:9100).';manualIp.focus();return;}
    const host=match[1], port=Number(match[2]||9100);
    const label=String(manualName.value||'').trim();
    const addButton=find('manual-add');
    addButton.disabled=true;
    try{
      await printAgentApi('printer/windows/network-printers','POST',{host,port,label});
      manualIp.value=''; manualName.value='';
      manualFeedback.textContent='IP cadastrado. Ele aparecerá na lista do computador coletor assim que o agente atualizar.';
      await load();
    }catch(error){manualFeedback.textContent=error.message;}
    finally{addButton.disabled=false;}
  };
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
  intakeToggle.onclick=async()=>{
    if(!intake)return;
    const next=!Boolean(intake.enabled);
    const message=next
      ? 'Reativar o assistente de coleta do WhatsApp 4? As próximas mensagens voltarão a ser interpretadas e poderão identificar clientes automaticamente. As mensagens recebidas enquanto estava desativado permanecem em recepção manual.'
      : 'Desativar o assistente de coleta do WhatsApp 4?\n\nA impressão continua funcionando para os pedidos e cupons existentes/manuais, mas novas mensagens do WhatsApp 4 não serão interpretadas, não tentarão identificar o cliente e não gerarão pedido/baixa/estoque automaticamente; ficarão registradas como recepção manual. Você pode reativar quando quiser.';
    if(!confirm(message))return;
    intakeToggle.disabled=true;
    intakeFeedback.textContent='Salvando…';
    try{
      intake=await printAgentApi('collection-assistant','PUT',{enabled:next});
      intakeFeedback.textContent=next?'Assistente de coleta reativado.':'Assistente de coleta desativado — somente impressão.';
      renderIntake();
    }catch(error){intakeFeedback.textContent=error.message;intakeToggle.disabled=false;}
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
    dialog.print-agent .pa-filters{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
    dialog.print-agent .pa-filters button{min-height:32px;padding:4px 10px}
    dialog.print-agent .pa-filters button[aria-pressed="true"]{background:linear-gradient(#47728c,#31556c);border-color:#28495c;color:#fff;box-shadow:none}
    dialog.print-agent .collector-card.active{border-color:#31556c;box-shadow:0 0 0 2px #31556c22}
    dialog.print-agent .collector-printer.active{background:#eef6ee;border-color:#6aa57a}
    dialog.print-agent .collector-pill.active{background:#31556c;color:#fff}
    dialog.print-agent .log-table-wrap{max-height:340px;overflow:auto;border:1px solid #b7bfc3;border-radius:4px;background:#fff}
    dialog.print-agent table.log-table{width:100%;border-collapse:collapse;font-size:11px}
    dialog.print-agent table.log-table th,dialog.print-agent table.log-table td{padding:4px 6px;border-bottom:1px solid #dfe4e7;text-align:left;vertical-align:top;white-space:nowrap}
    dialog.print-agent table.log-table th{position:sticky;top:0;background:#31556c;color:#fff;z-index:1}
    dialog.print-agent table.log-table td.wrap{white-space:normal;min-width:180px;max-width:340px;overflow-wrap:anywhere}
    dialog.print-agent .log-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:6px;margin:8px 0}
    dialog.print-agent .log-card{padding:7px 9px;border:1px solid #b7c4cf;border-radius:5px;background:#fff}
    dialog.print-agent .log-card small{display:block;font-size:10px;color:#46545b;text-transform:uppercase;letter-spacing:.03em}
    dialog.print-agent .log-card strong{display:block;font-size:17px;color:#213c50}
    dialog.print-agent .log-ok{color:#1d5f31;font-weight:700}
    dialog.print-agent .log-fail{color:#8a1f1f;font-weight:700}
    @media(max-width:650px){dialog.print-agent{width:calc(100vw - 10px);max-height:calc(100dvh - 10px);padding:7px}dialog.print-agent .pa-tabs{grid-template-columns:repeat(2,minmax(0,1fr))}dialog.print-agent .pa-pane{padding:8px}}
  </style>
  <header class="pa-header"><h2>${queueOnly?'Fila de pedidos · WhatsApp 4':'Agente de impressão'}</h2><button type="button" aria-label="Fechar" data-close>×</button></header>
  <nav class="pa-tabs" role="tablist" aria-label="Funções do agente">
    <button type="button" role="tab" data-pane-target="printer" aria-selected="true">Computador coletor</button>
    <button type="button" role="tab" data-pane-target="queue" aria-selected="false">Fila e cupons</button>
    <button type="button" role="tab" data-pane-target="storage" aria-selected="false">Armazenamento</button>
    <button type="button" role="tab" data-pane-target="logs" aria-selected="false">Logs de impressão</button>
  </nav>
  <div class="pa-content">
    <section class="pa-pane" role="tabpanel" data-pane="printer"><section data-win-config hidden>
        <style>
          .print-agent [data-win-config]{background:#fff;border:1px solid #b7c4cf;border-radius:6px;padding:12px;margin-bottom:14px}
          .print-agent [data-win-config] h3{margin:0 0 6px;color:#213c50}
          .print-agent [data-win-config] p{margin:6px 0;line-height:1.4;overflow-wrap:anywhere}
          .print-agent [data-win-config] button:disabled{opacity:.55;cursor:default}
          .print-agent [data-win-config] details{margin-top:10px;padding:8px;background:#f1f5f8;border-radius:4px}
          .print-agent [data-win-config] summary{cursor:pointer;font-weight:600}
          .print-agent [data-win-config] .collector-card{margin:8px 0;padding:10px;border:1px solid #b7c4cf;border-radius:5px;background:#f8fafb}
          .print-agent [data-win-config] .collector-card.active{background:#f3f8fb}
          .print-agent [data-win-config] .collector-printer{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin:6px 0;padding:7px;border:1px solid #d4dce1;border-radius:4px;background:#fff}
          .print-agent [data-win-config] .collector-pill{display:inline-block;padding:2px 7px;border-radius:9px;font-size:11px;font-weight:700;margin-left:4px}
          .print-agent [data-win-config] .collector-pill.online{background:#d8f3df;color:#1d5f31}
          .print-agent [data-win-config] .collector-pill.offline{background:#f5dddd;color:#7a2525}
          .print-agent [data-win-config] .collector-pill.active{background:#31556c;color:#fff}
          .print-agent [data-win-config] .pa-alert{padding:9px 11px;border:1px solid #b84a4a;border-radius:4px;background:#fde8e8;color:#7a1f1f;font-weight:700}
          .print-agent [data-win-config] .collector-actions{display:flex;flex-wrap:wrap;gap:6px}
          .print-agent [data-win-config] .collector-diag{margin:8px 0;padding:7px;border:1px solid #cfd8dd;border-radius:4px;background:#f7fafc}
          .print-agent [data-win-config] .collector-diag ul{margin:6px 0 0;padding-left:20px;line-height:1.45}
          .print-agent [data-win-config] .collector-diag pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:11px;margin:6px 0 0}
          .print-agent [data-win-config] .chk-ok{color:#1d5f31}
          .print-agent [data-win-config] .chk-warn{color:#7a5a13}
          .print-agent [data-win-config] .chk-fail{color:#8a1f1f;font-weight:700}
          .print-agent [data-win-config] .chk-info{color:#31556c}
          .print-agent [data-win-config] .collector-test{border-left:3px solid #9ba4a9;padding-left:8px}
          .print-agent [data-win-config] .collector-test.test-done{border-color:#6aa57a;color:#1d5f31}
          .print-agent [data-win-config] .collector-test.test-failed,.print-agent [data-win-config] .collector-test.test-expired{border-color:#b84a4a;color:#7a1f1f}
          .print-agent [data-win-config] .collector-intake{margin:10px 0;padding:10px;border:1px solid #b7c4cf;border-radius:5px;background:#f8fafc}
          .print-agent [data-win-config] .collector-intake h3{margin:0 0 6px}
        </style>
        <h3>Computador coletor</h3>
        <p data-collector-status class="pa-status" role="status">Consultando computadores…</p>
        <p class="pa-alert" data-collector-alert role="alert" hidden></p>
        <p class="pa-note">Escolha o computador e a impressora que vão imprimir automaticamente os cupons. Só o coletor ativo imprime; os demais ficam em espera e podem assumir com um clique.</p>
        <div class="pa-actions"><button type="button" data-collector-download>Baixar agente Windows</button><button type="button" data-collector-reload>Atualizar computadores</button><button type="button" data-collector-pause>Pausar impressão</button></div>
        <p role="status" data-collector-feedback></p>
        <section class="collector-intake">
          <h3>Assistente de coleta do WhatsApp 4</h3>
          <p class="pa-status" data-intake-status role="status">Consultando…</p>
          <p class="pa-note">Quando ativo, o sistema interpreta as mensagens das vendedoras, identifica o cliente, registra pedido pago, baixa estoque e prepara o cupom. Quando desativado, mantém somente a impressão dos pedidos/cupons existentes e manuais: novas mensagens do WhatsApp 4 ficam registradas como recepção manual, sem tentativa de identificar cliente. A opção é reversível.</p>
          <div class="pa-actions"><button type="button" data-intake-toggle>Consultando…</button></div>
          <p role="status" data-intake-feedback></p>
        </section>
        <div data-collector-list></div>
        <details><summary>Impressoras de rede (IP / cabo)</summary>
          <p class="pa-note">A busca testa a porta TCP 9100 na sub-rede privada local do computador coletor, sem enviar dados de impressão. Se a impressora estiver em outra sub-rede, cadastre o IP:porta abaixo; o computador coletor precisa conseguir alcançá-la.</p>
          <div class="pa-actions"><button type="button" data-collector-scan>Buscar impressoras de rede</button></div>
          <form data-manual-ip-form>
            <div class="pa-grid">
              <label>IP:porta<input data-manual-ip placeholder="192.168.0.31:9100" maxlength="80" autocomplete="off"></label>
              <label>Nome (opcional)<input data-manual-name placeholder="Ex.: Elgin i9" maxlength="120" autocomplete="off"></label>
            </div>
            <div class="pa-actions"><button type="submit" data-manual-add>Adicionar IP</button></div>
          </form>
          <p role="status" data-manual-feedback></p>
          <div data-manual-list></div>
        </details>
        <details><summary>Como adicionar outro computador</summary>
          <ol>
            <li>Conecte a impressora USB e ligue o computador.</li>
            <li>Clique em <b>Baixar agente Windows</b>, extraia o ZIP e execute <b>INSTALAR.cmd</b> (uma vez).</li>
            <li>Clique em <b>Atualizar computadores</b>; o computador aparecerá na lista com as impressoras detectadas.</li>
            <li>Clique em <b>Usar esta impressora</b> (ou <b>Usar padrão do Windows</b>). O coletor anterior para automaticamente.</li>
          </ol>
        </details>
        <details><summary>Testes de impressão (WhatsApp)</summary>
          <p data-training-label></p>
          <p>Mensagens válidas das linhas de teste geram cupom TESTE sem venda/estoque. O número admin <b>666</b> segue o fluxo real (pedido pago, estoque e cupom) e pode ser cancelado com estorno de estoque na aba Fila e cupons.</p>
          <select aria-label="Remetente autorizado" data-training-sender></select>
          <button type="button" data-training-save>Reservar linha para testes</button>
          <p data-training-feedback role="status"></p>
        </details>
      </section>
    </section>
    <section class="pa-pane" role="tabpanel" data-pane="queue" hidden><h3>Fila e cupons</h3>
      <p class="pa-note" data-queue-note>Pedidos com cupom e status da impressão automática pelo coletor.</p>
      <div class="pa-filters" role="group" aria-label="Filtrar fila">
        <button type="button" data-queue-filter="orders" aria-pressed="false">Pedidos e cupons</button>
        <button type="button" data-queue-filter="pending" aria-pressed="false">Em conferência</button>
        <button type="button" data-queue-filter="all" aria-pressed="false">Tudo</button>
      </div>
      <form class="pa-actions" data-search><label>Pedido, cliente ou celular <input name="search" required maxlength="120"></label><button type="submit">Buscar pedido</button></form>
      <form class="pa-actions" data-search-customer hidden><label>Nome ou celular do cliente <input name="search" required minlength="3" maxlength="120"></label><button type="submit">Buscar cliente</button><button type="button" data-cancel-customer>Cancelar</button></form>
      <div data-customer-results></div>
      <div data-matches></div><div data-queue></div>
      <div class="pa-actions" data-pages hidden><button type="button" data-first>Mais recentes</button><button type="button" data-older>Mais antigas</button></div>
    </section>
    <section class="pa-pane" role="tabpanel" data-pane="logs" hidden><h3>Logs de impressão</h3>
      <p class="pa-note">Gere, visualize e baixe os registros de impressão com pedido, cliente encontrado (S/N), operador e se atualizou (S/N), data/hora, impressão concluída (S/N), vias, impressora, porta, tipo, estação, agente, job e diagnóstico.</p>
      <form data-log-filters>
        <div class="pa-grid">
          <label>Período<select name="days"><option value="7">7 dias</option><option value="30" selected>30 dias</option><option value="90">90 dias</option><option value="180">180 dias</option><option value="365">365 dias</option><option value="">Tudo</option></select></label>
          <label>Situação<select name="status"><option value="">Todas</option><option value="concluida">Concluída</option><option value="falha">Falha</option><option value="autorizado">Autorizada</option><option value="preparado">Preparado</option><option value="vinculado">Vinculado</option><option value="reimpressao">Reimpressão</option><option value="dialogo_fechado">Diálogo fechado</option><option value="cliente_atualizado">Cliente atualizado</option><option value="teste">Teste</option><option value="teste_pendente">Teste pendente</option><option value="configuracao">Configuração</option><option value="conexao">Conexão</option><option value="revisao">Revisão</option></select></label>
          <label>Tipo de evento<select name="event_type"><option value="">Todos</option><option value="native_print_spooled">Impressão concluída</option><option value="native_print_needs_review">Falha na impressão</option><option value="coupon_prepared">Cupom preparado</option><option value="order_linked">Pedido/cliente vinculado</option><option value="coupon_print_authorized">Impressão autorizada</option><option value="coupon_reprinted">Reimpressão</option><option value="print_dialog_closed">Janela de impressão fechada</option><option value="customer_updated">Cliente atualizado</option><option value="teste_impressao_solicitado">Teste solicitado</option><option value="teste_impressao_resultado">Resultado de teste</option><option value="printer_designated">Impressora designada</option><option value="printer_reassigned">Impressora reatribuída</option><option value="printer_claimed">Coletor assumiu</option><option value="printer_released">Coletor liberou</option></select></label>
          <label>Pedido<input name="order_number" inputmode="numeric" placeholder="Ex.: 89965" maxlength="20"></label>
        </div>
      </form>
      <div class="pa-actions"><button type="button" data-log-generate>Gerar logs</button><button type="button" data-log-download="csv">Baixar CSV</button><button type="button" data-log-download="txt">Baixar TXT</button><button type="button" data-log-download="json">Baixar JSON</button></div>
      <p class="pa-status" data-log-summary role="status">Clique em “Gerar logs” para consultar.</p>
      <div class="log-cards" data-log-cards></div>
      <div data-log-table></div>
      <section class="collector-intake" data-log-config>
        <h3>Limpeza dos logs de impressão</h3>
        <p class="pa-note">A limpeza automática apaga logs com mais tempo que o prazo escolhido e é executada pelo serviço do painel. A limpeza manual é imediata e não pode ser desfeita.</p>
        <form data-log-retention>
          <div class="pa-grid"><label>Limpeza automática<select name="retention_days"><option value="7">Apagar após 7 dias</option><option value="15">Apagar após 15 dias</option><option value="30">Apagar após 30 dias</option><option value="60">Apagar após 60 dias</option><option value="90">Apagar após 90 dias</option><option value="180">Apagar após 180 dias</option><option value="365">Apagar após 365 dias</option><option value="">Não limpar automaticamente</option></select></label></div>
          <div class="pa-actions"><button type="submit">Salvar limpeza automática</button></div>
        </form>
        <div class="pa-grid"><label>Limpar logs<select data-log-clear-scope><option value="all">Todos os logs de impressão</option><option value="7">Logs com mais de 7 dias</option><option value="30">Logs com mais de 30 dias</option><option value="90">Logs com mais de 90 dias</option><option value="180">Logs com mais de 180 dias</option><option value="365">Logs com mais de 365 dias</option></select></label></div>
        <div class="pa-actions"><button type="button" data-log-clear>Limpar logs de impressão</button></div>
        <p role="status" data-log-feedback></p>
      </section>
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
    dialog.querySelector('[data-pane="queue"] h3').textContent='Fila do WhatsApp 4';
  }
  document.body.append(dialog);
  dialog.showModal();
  const status = dialog.querySelector('[data-status]');
  const inform = message => { status.textContent = message; };
  const retentionForm = dialog.querySelector('[data-retention-settings]');
  const search = dialog.querySelector('[data-search]');
  const customerSearch = dialog.querySelector('[data-search-customer]');
  const customerResults = dialog.querySelector('[data-customer-results]');
  let editingCustomerFor = null;
  const matches = dialog.querySelector('[data-matches]');
  let selectedMessage = null;
  let queueRows = [];
  let settingsState = {copies:2,senders:[],include_bot_numbers:true,retention_days:180};
  function selectPane(key){
    dialog.querySelectorAll('[data-pane-target]').forEach(button=>button.setAttribute('aria-selected',String(button.dataset.paneTarget===key)));
    dialog.querySelectorAll('[data-pane]').forEach(pane=>pane.hidden=pane.dataset.pane!==key);
  }
  if(!queueOnly)selectPane(initialPane==='whatsapp'?'printer':initialPane);
  dialog.querySelector('.pa-tabs').addEventListener('click',event=>{
    const tab=event.target.closest('[data-pane-target]');
    if(tab){
      selectPane(tab.dataset.paneTarget);
      if(tab.dataset.paneTarget==='logs' && !queueOnly) loadPrintLogs().catch(error=>{ logSummary.textContent=error.message; });
    }
  });
  const fmtBytes = value => { let n=Number(value||0),unit='B'; for(const next of ['KB','MB','GB','TB']){if(n<1024)break;n/=1024;unit=next;} return `${n.toLocaleString('pt-BR',{maximumFractionDigits:1})} ${unit}`; };
  async function canManagePrinter() {
    try { const current=await printAgentApi('printer/status'); return Boolean(current?.can_manage_printer); }
    catch (_) { return false; }
  }
  async function loadStorage() {
    try {
      const data=await printAgentApi('storage');
      const trend=data.estimated_daily_growth_bytes==null?'Ainda são necessárias medições em dias diferentes.':`${data.estimated_daily_growth_bytes>=0?'+':''}${fmtBytes(data.estimated_daily_growth_bytes)} por dia, com base em ${data.projection_days} dia(s).`;
      dialog.querySelector('[data-storage]').textContent=`Banco: ${fmtBytes(data.database_bytes)} · Fila de impressão: ${fmtBytes(data.print_queue_bytes)} · ${data.queue_rows} registro(s) · ${data.message_bodies} mensagens guardadas · ${trend}`;
    } catch(error) { dialog.querySelector('[data-storage]').textContent=error.message; }
  }
  if(!queueOnly)loadStorage();

  const logFiltersForm = dialog.querySelector('[data-log-filters]');
  const logRetentionForm = dialog.querySelector('[data-log-retention]');
  const logSummary = dialog.querySelector('[data-log-summary]');
  const logCards = dialog.querySelector('[data-log-cards]');
  const logTable = dialog.querySelector('[data-log-table]');
  const logFeedback = dialog.querySelector('[data-log-feedback]');
  function logSafe(value){
    return String(value??'').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  }
  function logQueryParams(){
    const params = new URLSearchParams();
    const days = logFiltersForm.elements.days.value;
    if (days) params.set('days', days);
    if (logFiltersForm.elements.status.value) params.set('status', logFiltersForm.elements.status.value);
    if (logFiltersForm.elements.event_type.value) params.set('event_type', logFiltersForm.elements.event_type.value);
    const order = String(logFiltersForm.elements.order_number.value || '').trim().replace(/\D/g,'');
    if (order) params.set('order_number', order);
    return params;
  }
  function renderLogSummary(data){
    const s = data.summary || {};
    logSummary.textContent = `Gerado em ${data.generated_at} · ${s.total ?? 0} registro(s) · ${s.impressoes_concluidas ?? 0} impressão(ões) concluída(s) · ${s.falhas ?? 0} falha(s) · ${s.reimpressoes ?? 0} reimpressão(ões) · ${s.total_vias ?? 0} via(s)`;
    logCards.innerHTML = `
      <div class="log-card"><small>Registros</small><strong>${logSafe(s.total ?? 0)}</strong></div>
      <div class="log-card"><small>Impressões concluídas</small><strong class="log-ok">${logSafe(s.impressoes_concluidas ?? 0)}</strong></div>
      <div class="log-card"><small>Falhas</small><strong class="${(s.falhas||0)?'log-fail':''}">${logSafe(s.falhas ?? 0)}</strong></div>
      <div class="log-card"><small>Reimpressões</small><strong>${logSafe(s.reimpressoes ?? 0)}</strong></div>
      <div class="log-card"><small>Clientes encontrados</small><strong>${logSafe(s.clientes_encontrados ?? 0)}</strong></div>
      <div class="log-card"><small>Operadores atualizaram</small><strong>${logSafe(s.operadores_atualizaram ?? 0)}</strong></div>
      <div class="log-card"><small>Total de vias</small><strong>${logSafe(s.total_vias ?? 0)}</strong></div>`;
  }
  function renderLogTable(entries){
    if (!entries.length) {
      logTable.innerHTML = '<p class="pa-note">Nenhum log encontrado para os filtros selecionados.</p>';
      return;
    }
    logTable.innerHTML = '<div class="log-table-wrap"><table class="log-table"><thead><tr>'
      + '<th>Data</th><th>Hora</th><th>Evento</th><th>Situação</th><th>Pedido</th><th>Cliente</th><th>Cliente encontrado (S/N)</th><th>Operador</th><th>Operador atualizou (S/N)</th><th>Impressão concluída (S/N)</th><th>Vias</th><th>Impressora</th><th>Porta</th><th>Tipo</th><th>Estação</th><th>Job</th><th>Detalhes</th>'
      + '</tr></thead><tbody>' + entries.map(e => {
        const details = JSON.stringify(e.detalhes || {});
        const shortDetails = details.length > 500 ? details.slice(0,500) + '…' : details;
        return `<tr><td>${logSafe(e.data || '')}</td><td>${logSafe(e.hora || '')}</td><td>${logSafe(e.evento || '')}</td><td>${logSafe(e.status || '')}</td><td>${logSafe(e.pedido ?? '')}</td><td>${logSafe(e.cliente || '')}</td><td>${logSafe(e.cliente_encontrado_sn || '')}</td><td>${logSafe(e.operador || '')}</td><td>${logSafe(e.operador_atualizou_sn || '')}</td><td class="${e.impressao_concluida?'log-ok':'log-fail'}">${logSafe(e.impressao_concluida_sn || '')}</td><td>${logSafe(e.vias ?? '')}</td><td>${logSafe(e.impressora || '')}</td><td>${logSafe(e.porta || '')}</td><td>${logSafe(e.tipo_impressora || '')}</td><td>${logSafe(e.estacao || '')}</td><td>${logSafe(e.job_id ?? '')}</td><td class="wrap">${logSafe(shortDetails)}</td></tr>`;
      }).join('') + '</tbody></table></div>';
  }
  async function loadPrintLogs(showFeedback = false){
    if (showFeedback) logSummary.textContent = 'Gerando logs…';
    const q = logQueryParams();
    q.set('limit', '300');
    const data = await printAgentApi('print-logs?' + q.toString());
    renderLogSummary(data);
    renderLogTable(data.entries || []);
    return data;
  }
  async function downloadPrintLogs(format){
    const q = logQueryParams();
    q.set('limit', '5000');
    q.set('format', format);
    const csrf = document.cookie.split(';').map(item=>item.trim()).find(item=>item.startsWith('atual_panel_csrf='));
    const headers = {'X-Printer-Device':printAgentDeviceId()};
    if (csrf) headers['X-CSRF-Token'] = decodeURIComponent(csrf.split('=').slice(1).join('='));
    const response = await fetch('/api/print-agent/print-logs?' + q.toString(), {headers});
    if (!response.ok) {
      let detail = 'Falha ao gerar o arquivo de logs';
      try { detail = (await response.json()).detail || detail; } catch (_) {}
      throw new Error(detail);
    }
    const blob = await response.blob();
    const stamp = new Date().toISOString().slice(0,19).replace(/[-:T]/g,'');
    const ext = format === 'csv' ? 'csv' : format === 'txt' ? 'txt' : 'json';
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'logs_impressao_' + stamp + '.' + ext;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    logSummary.textContent = 'Arquivo ' + a.download + ' gerado com ' + format.toUpperCase() + '.';
  }
  async function loadLogSettings(){
    try {
      const data = await printAgentApi('print-logs/settings');
      const value = data.retention_days == null ? '' : String(data.retention_days);
      logRetentionForm.elements.retention_days.value = value;
    } catch (error) { logFeedback.textContent = error.message; }
  }
  if (!queueOnly) {
    dialog.querySelector('[data-log-generate]').onclick = () => loadPrintLogs(true).catch(error => { logSummary.textContent = error.message; });
    dialog.querySelectorAll('[data-log-download]').forEach(button => {
      button.onclick = () => downloadPrintLogs(button.dataset.logDownload).catch(error => { logSummary.textContent = error.message; });
    });
    logRetentionForm.onsubmit = async event => {
      event.preventDefault();
      try {
        const raw = logRetentionForm.elements.retention_days.value;
        const saved = await printAgentApi('print-logs/settings','PUT',{retention_days: raw ? Number(raw) : null});
        logRetentionForm.elements.retention_days.value = saved.retention_days == null ? '' : String(saved.retention_days);
        logFeedback.textContent = saved.retention_days == null
          ? 'Limpeza automática desativada.'
          : 'Limpeza automática salva: apagar logs com mais de ' + saved.retention_days + ' dias.';
      } catch (error) { logFeedback.textContent = error.message; }
    };
    dialog.querySelector('[data-log-clear]').onclick = async () => {
      const scope = dialog.querySelector('[data-log-clear-scope]').value;
      const text = scope === 'all' ? 'todos os logs de impressão' : 'os logs de impressão com mais de ' + scope + ' dias';
      if (!confirm('Limpar ' + text + '? Esta ação não pode ser desfeita.')) return;
      try {
        const body = scope === 'all' ? {clear_all:true} : {older_than_days:Number(scope)};
        const result = await printAgentApi('print-logs/clear','POST',body);
        logFeedback.textContent = 'Limpeza concluída: ' + result.deleted + ' log(s) removido(s).';
        await loadPrintLogs();
      } catch (error) { logFeedback.textContent = error.message; }
    };
    const origSelectPane = selectPane;
    window.__printAgentSelectPane = origSelectPane;
  }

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
  let queueFilter = pending ? 'pending' : (queueOnly ? 'all' : 'orders');
  function clearLink(){
    selectedMessage = null;
    searchGeneration++;
    matches.replaceChildren();
  }
  function syncQueueFilterUi(){
    dialog.querySelectorAll('[data-queue-filter]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.queueFilter===queueFilter)));
    const note=dialog.querySelector('[data-queue-note]');
    if(note) note.textContent=queueFilter==='orders'
      ? 'Pedidos com cupom e status da impressão automática pelo coletor.'
      : queueFilter==='pending'
      ? 'Mensagens aguardando conferência (vinculação a pedido, testes etc.).'
      : 'Todos os itens da fila do WhatsApp 4.';
  }
  dialog.querySelectorAll('[data-queue-filter]').forEach(button=>{
    button.onclick=()=>{
      queueFilter=button.dataset.queueFilter;
      before=null;
      clearLink();
      syncQueueFilterUi();
      listQueue(null).catch(error=>inform(error.message));
    };
  });
  async function listQueue(cursor = before) {
    const token = ++generation;
    let path;
    if(queueFilter==='orders') path='queue?linked=true';
    else if(queueFilter==='pending') path='queue?wa4=true&pending=true';
    else path=queueOnly ? 'queue?wa4=true' : 'queue';
    if(cursor) path += (path.includes('?')?'&':'?') + 'before='+cursor;
    const rows = await printAgentApi(path);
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
        ${row.admin_test_order?'<small>Admin de testes (666)</small>':''}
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
        ${(row.history||[]).length?`<details><summary>Histórico do recebedor</summary><ol>${row.history.map(item=>`<li>${esc(({order_linked:'Pedido vinculado',coupon_prepared:'Cupom preparado',coupon_reprinted:'Cupom reimpresso',print_dialog_closed:'Janela de impressão fechada',customer_updated:'Cliente atualizado pelo operador',message_content_redacted:'Texto da mensagem removido por retenção'}[item.event_type]||item.event_type))}${item.details?.sale_origin?` · ${item.details.sale_origin==='whatsapp'?'Venda WhatsApp':'Venda presencial'}`:''} · ${esc(item.actor)} · ${esc(new Date(item.created_at).toLocaleString('pt-BR'))}${item.copies?` · ${esc(item.copies)} via(s)`:''}</li>`).join('')}</ol></details>`:''}</article>`
    }).join('') : `<p>${queueFilter==='orders'?'Nenhum pedido ou cupom na fila.':queueFilter==='pending'?'Nenhuma mensagem em conferência.':'Nenhum item na fila.'}</p>`;
  }
  try {
    const canManage = await canManagePrinter();
    retentionForm.hidden = !canManage || queueOnly;
    if(canManage && !queueOnly) {
      void configureWindowsPrinter(dialog);
      try {
        const settings = await senderSettings();
        retentionForm.elements.retention_days.value = settings.retention_days == null ? '' : String(settings.retention_days);
        settingsState = {revision:settings.revision,copies:settings.copies,senders:settings.senders,include_bot_numbers:settings.include_bot_numbers,retention_days:settings.retention_days};
      } catch (_) {}
      loadLogSettings().catch(()=>{});
    } else if(!queueOnly) {
      dialog.querySelector('[data-log-config]').hidden = true;
    }
    syncQueueFilterUi();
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
    const {link, suggest, order, origin, register, textOrder, editCustomer, cancelAdminTest} = button.dataset;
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
  });
}

async function openIncomingOrderQueue() {
  return openPrintAgent({queueOnly:true});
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
