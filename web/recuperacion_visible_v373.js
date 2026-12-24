/* V373: Recuperación por tienda siempre visible en Centro Operativo.
   Respeta alcance Proyecto para KPIs y devuelve todas las tiendas permitidas
   sólo a la tabla de recuperación, según /project-scope-v151. */
(() => {
 'use strict';
 if(window.__or373VisibleRecovery)return;
 window.__or373VisibleRecovery=true;
 const q=(s,root=document)=>root.querySelector(s);
 const valid=()=>!!q('#page-operativo.active')&&!q('#appView')?.classList.contains('hidden')&&
   /^(Centro Ejecutivo|Centro Operativo)$/.test(q('#operativoNav [data-opview].active')?.dataset.opview||'');
 const number=v=>{const n=Number(v);return Number.isFinite(n)?n:0};
 const pieces=v=>number(v).toLocaleString('es-MX',{maximumFractionDigits:0});
 const money=v=>'$'+(number(v)/1000).toLocaleString('es-MX',{minimumFractionDigits:1,maximumFractionDigits:1});
 const title=s=>{const e=document.createElement('h3');e.className='or373-title';e.textContent=s;return e};
 const el=(tag,cls,value)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(value!==undefined)e.textContent=String(value);return e};
 let current='',loading='',queued=false;
 function selectedMode(){
  // La barra visible V266/V403 es autoritativa. En ciertas transiciones
  // #operPeriodMode conserva temporalmente el modo de la consulta anterior.
  return q('#operativoPeriodBar .v266-period-btn.active')?.dataset.mode ||
         q('#v403CenterModes button[data-mode].active')?.dataset.mode ||
         q('#operPeriodMode')?.value || 'day';
 }
 function params(){
  return {
   period_type:selectedMode(),
   period_value:q('#operPeriodSelect')?.value||'',
   store:q('#operStoreSelect')?.value||'Compañía',
   area:'', activity:'', compact:'true'
  };
 }
 function table(records){
  const wrap=el('div','or373-scroll'),t=el('table','table or373-table');
  t.setAttribute('aria-label','Recuperación por tienda por periodo');
  t.setAttribute('data-recovery-v505','1');
  const known=v=>v!=null&&Number.isFinite(Number(v));
  const pcs=v=>known(v)?pieces(v):'Sin dato';
  const cash=v=>known(v)?money(v):'Sin dato';
  const percent=v=>known(v)?Number(v).toFixed(1)+'%':'Sin dato';
  const headers=['#','Tienda','Dev Pzs','Pzas recuperadas','Conversión','Valor DEV (miles $)','Recup. (miles $)','Recup. %','Pend. Pzs','Pend. (miles $)'];
  const head=el('thead'),headRow=el('tr');
  headers.forEach(x=>headRow.append(el('th',null,x)));
  head.append(headRow);t.append(head);
  const body=el('tbody');
  const sorted=records.map(r=>({...r,...(r.recovery_v505||{})})).sort((a,b)=>number(b.conversion_pct)-number(a.conversion_pct)||number(b.dev_pzs)-number(a.dev_pzs)||String(a.store).localeCompare(String(b.store),'es'));
  function append(values,cls){
   const row=el('tr',cls||'');
   values.forEach((v,j)=>row.append(el('td',j===1?'or373-store':'',v)));
   body.append(row);return row;
  }
  if(!sorted.length){
   const tr=el('tr'),td=el('td',null,'Sin registros de recuperación para las tiendas permitidas');
   td.colSpan=headers.length;tr.append(td);body.append(tr);
  }
  sorted.forEach((r,i)=>append(['#'+(i+1),r.store,pcs(r.dev_pzs),pcs(r.converted_pieces),percent(r.conversion_pct),cash(r.return_value),cash(r.recovered_value),percent(r.recovery_pct),pcs(r.pending_pieces),cash(r.pending_value)],r.is_project?'or373-project':''));
  if(sorted.length){
    const sum=k=>sorted.every(r=>known(r[k]))?sorted.reduce((a,r)=>a+Number(r[k]),0):null;
    const d=sum('dev_pzs'),c=sum('converted_pieces'),v=sum('return_value'),r=sum('recovered_value');
    const ratio=(a,b)=>known(a)&&known(b)&&b>0?a/b*100:null;
    const total=append(['',sorted.length===1?'TOTAL TIENDA':sorted.length===17?'TOTAL COMPAÑÍA':'TOTAL CONSULTADO',pcs(d),pcs(c),percent(ratio(c,d)),cash(v),cash(r),percent(ratio(r,v)),pcs(sum('pending_pieces')),cash(sum('pending_value'))]);
    total.style.cssText='background:#dbe9f9;font-weight:700;border-top:2px solid #194b7d';
    const incomplete=sorted.filter(x=>x.coverage_status==='pendiente'||x.coverage_status==='sin_fuente').length;
    if(incomplete){
      const last=sorted.map(x=>x.commercial_last_day||'').sort().pop();
      wrap.append(el('p','or373-sub','DEV: base comercial'+(last?' (corte '+last+')':'')+'. Sin dato: recuperación no verificable por ID/color en '+incomplete+' tienda(s). El FIFO histórico se conserva.'));
    }
  }
  t.append(body);wrap.append(t);return wrap;
 }
 function makeBox(container){
  const panel=el('section','or373-recovery-panel');
  panel.dataset.or373='recovery-by-store';
  panel.append(title('Recuperación por tienda'));
  const subtitle=el('p','or373-sub','Comparativo del periodo y tienda seleccionados · unidades y pesos en miles');
  panel.append(subtitle);
  const status=el('div','or373-status','Consultando recuperación del periodo…');
  status.setAttribute('role','status');panel.append(status);
  container.append(panel);
  return panel;
 }
 function relocateExisting(parent,target){
  const kids=[...parent.children];
  const heading=kids.find(node=>node.classList?.contains('title')&&/^Recuperación por tienda$/i.test(node.textContent.trim()));
  if(!heading)return false;
  const next=heading.nextElementSibling;
  if(!next?.querySelector('table'))return false;
  if(!next.querySelector('[data-recovery-v505]')){next.remove();heading.remove();return false;}
  const rows=next.querySelectorAll('tbody tr');
  if(!rows.length)return false;
  const panel=makeBox(target);
  panel.querySelector('.or373-status').remove();
  panel.append(next);
  heading.remove();
  next.classList.add('or373-scroll');
  return true;
 }
 async function fill(panel,filter,key){
  if(loading===key)return;
  loading=key;
  try{
   // Fuente única: no pedir una segunda respuesta para la tabla si
   // Centro Operativo acaba de consultar ese mismo periodo y tienda.
   const current=window.OR375_CENTER_RECOVERY;
   const same=current &&
     current.period_type===filter.period_type &&
     current.period_value===filter.period_value &&
     current.store===filter.store;
   let result;
   if(same){
     result={recovery_by_store:current.recovery_by_store};
   }else if(current){
     // Filtros en transición: no mezclar una tabla vieja con nuevas tarjetas.
     return;
   }else{
     // Compatibilidad con la navegación original que no monta V240.
     const url='/api/operations/project-scope-v151?'+new URLSearchParams(filter);
     const response=await fetch(url,{credentials:'same-origin'});
     result=await response.json();
     if(!response.ok)throw Error(String(result.detail||'No se pudo consultar recuperación'));
   }
   if(!valid()||JSON.stringify(params())!==key||!panel.isConnected)return;
   const status=q('.or373-status',panel);
   if(status)status.remove();
   panel.append(table(Array.isArray(result.recovery_by_store)?result.recovery_by_store:[]));
   panel.dataset.period=key;
  }catch(error){
   const status=q('.or373-status',panel);
   if(status)status.textContent='No fue posible mostrar Recuperación por tienda: '+error.message;
  }finally{if(loading===key)loading=''}
 }
 function render(){
  if(!valid())return;
  const root=q('#operativoDynamicContent'),original=q('.ocl-original',root)||root;
  if(!original)return;
  const filter=params(),key=JSON.stringify(filter);
  if(filter.period_type==='day'){
    // El módulo V373 estaba inyectando SIEMPRE la tabla, incluso cuando
    // V240 y V236 ya habían omitido correctamente la recuperación diaria.
    // Limpiar las copias antiguas al cambiar a Día.
    original.querySelectorAll('.or373-mount,.or373-recovery-panel').forEach(node=>node.remove());
    current='';loading='';
    return;
  }
  if(!original.querySelector('.monthly-cross-table'))return;
  const detail=[...original.querySelectorAll(':scope > .title')].find(x=>/^Detalle operativo/i.test(x.textContent.trim()));
  const target=detail||original.querySelector('.chart-box')||original.lastElementChild;
  if(!target)return;
  let section=q('.or373-recovery-panel',original);
  if(section&&section.dataset.period===key)return;
  // Reutilizar el contenedor en vez de acumular nodos vacíos cada consulta.
  let location=q('.or373-mount',original);
  if(!location){
    location=document.createElement('div');
    location.className='or373-mount';
    if(detail)detail.before(location);
    else target.before(location);
  }
  if(section)section.remove();
  // Si el backend ya incluyó una tabla, se reutiliza sin crear una copia.
  if(relocateExisting(original,location)){q('.or373-recovery-panel',location).dataset.period=key;current=key;return;}
  section=makeBox(location);
  current=key;fill(section,filter,key);
 }
 function schedule(){
  if(queued)return;
  queued=true;
  requestAnimationFrame(()=>{queued=false;render()});
 }
 function install(){
  const root=q('#operativoDynamicContent');
  if(root)new MutationObserver(schedule).observe(root,{childList:true,subtree:false});
  ['operPeriodMode','operPeriodSelect','operStoreSelect'].forEach(id=>q('#'+id)?.addEventListener('change',schedule));
  q('#operativoPeriodBar')?.addEventListener('click',e=>{
    if(e.target.closest('.v266-period-btn,#v403CenterModes button[data-mode]'))schedule();
  },true);
  window.addEventListener('or356:center-data',schedule);
  q('#operativoNav')?.addEventListener('click',schedule);
  schedule();
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',install,{once:true});
 else install();
})();