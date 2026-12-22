async function rangeJSON(url){
 let last;
 for(let attempt=0;attempt<3;attempt++){
  try{
   const r=await fetch(url,{credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(90000)});
   if(r.status===401||r.status===403||r.redirected)throw Object.assign(new Error('Sesión no disponible. Vuelve a iniciar sesión.'),{permanent:true});
   if(!r.headers.get('content-type')?.includes('json'))throw Error('El servidor devolvió una respuesta temporal no válida (HTTP '+r.status+').');
   const data=await r.json();
   if(!r.ok)throw Object.assign(new Error(data.detail||'Error HTTP '+r.status),{permanent:r.status<500});
   return data;
  }catch(e){last=e;if(e.permanent)throw e;if(attempt<2)await new Promise(resolve=>setTimeout(resolve,1500*(attempt+1)));}
 }
 throw last;
}
/* Reportes por rango mensual de Cambios y Muertos. */
(()=>{'use strict';
if(window.__cmMonthlyRangeV1)return;window.__cmMonthlyRangeV1=true;
const q=s=>document.querySelector(s);
const centerMode=()=>{
 if(!q('#page-operativo.active')||!q('#operativoNav [data-opview="Centro Ejecutivo"].active'))return '';
 const mode=q('#operPeriodMode')?.value||q('#operativoPeriodBar .v266-period-btn.active')?.dataset.mode||'';
 return mode==='week'?'weekly':mode==='month'?'monthly':mode==='year'?'annual':'';
};
let loadedMonths=[],metaPending=null,metaTriedAt=0,lastMode='',lastStore='',lastWeek='';
const dayMS=86400000;
const todayMX=()=>new Intl.DateTimeFormat('sv-SE',{timeZone:'America/Mexico_City',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
const dateText=d=>d.toISOString().slice(0,10);
function weekKey(d){
 const t=new Date(d.getTime());t.setUTCDate(t.getUTCDate()+3-(t.getUTCDay()+6)%7);
 const first=Date.UTC(t.getUTCFullYear(),0,1);
 return t.getUTCFullYear()+'-W'+String(Math.ceil(((t-first)/dayMS+1)/7)).padStart(2,'0');
}
function weekStart(key){
 const m=String(key).match(/^(\d{4})-W(\d{2})$/);if(!m)return null;
 const d=new Date(Date.UTC(+m[1],0,4));d.setUTCDate(d.getUTCDate()-((d.getUTCDay()+6)%7)+7*(+m[2]-1));
 return weekKey(d)===key?d:null;
}
function lastFourWeeks(key,today=todayMX()){
 const anchor=weekStart(key),now=new Date(today+'T00:00:00Z');if(!anchor||anchor>now)return [];
 return [0,1,2,3].map(i=>{
  const start=new Date(anchor.getTime()-i*7*dayMS),end=new Date(start.getTime()+6*dayMS);
  const current=start<=now&&now<=end;
  return {key:weekKey(start),start:dateText(start),end:dateText(current?now:end),current};
 });
}
const weekLabel=w=>'Semana '+w.key.slice(-2)+' / '+w.key.slice(0,4)+' · '+w.start.split('-').reverse().join('/')+' al '+w.end.split('-').reverse().join('/')+(w.current?' · SEMANA EN CURSO':'');
const selectedWeek=()=>{const value=String(q('#operPeriodSelect')?.value||'').replace(/-S(?=\d{2}$)/i,'-W');return weekStart(value)?value:weekKey(new Date(todayMX()+'T00:00:00Z'));};
const months=()=>{
 const meta=typeof OPSDATA!=='undefined'?OPSDATA:null;
 const source=q('#operPeriodSelect');
 return [...new Set([...(meta?.available_months||[]),...(window.OPSDATA?.available_months||[]),...(window.OR448_CENTER_DATA?.response?.available_months||[]),...loadedMonths,...[...(source?.options||[])].map(o=>o.value)].map(String).filter(v=>/^\d{4}-\d{2}$/.test(v)))].sort();
};
function closeRange(){
 q('#cmMonthlyRangeResult')?.remove();
 const summary=q('.or448-summary');if(summary)summary.hidden=false;
}
function loadMonths(){
 if(metaPending||Date.now()-metaTriedAt<15000)return;
 metaTriedAt=Date.now();
 metaPending=rangeJSON('/api/operations/meta').then(d=>{loadedMonths=d.available_months||[];}).catch(e=>console.warn('[CM rango] metadata',e)).finally(()=>{metaPending=null;queueInstall();});
}
const pct=n=>n==null||n===''?'—':Number(n).toFixed(1)+'%';
let observedPeriod=null,periodObserver=null,rootObserver=null,scheduled=false;
function queueInstall(){
 if(scheduled)return;scheduled=true;
 requestAnimationFrame(()=>{scheduled=false;install();});
}
function install(){
 const bar=q('#operativoPeriodBar'),host=q('#operativoDynamicContent');
 if(!bar||!host)return;
 const mode=centerMode(),store=q('#operStoreSelect')?.value||'Compañía';
 let controls=q('#cmMonthlyRangeControls');
 const week=mode==='weekly'?selectedWeek():'';
 if(mode!==lastMode||store!==lastStore||week!==lastWeek){closeRange();lastMode=mode;lastStore=store;lastWeek=week;}
 if(!mode){if(controls)controls.hidden=true;return;}
 if(!controls){
  controls=document.createElement('section');controls.id='cmMonthlyRangeControls';
  controls.innerHTML='<div class="cm-range-head"><b>Reportes por periodo mensual</b><span>Selecciona el inicio y el cierre del periodo</span></div><div class="cm-range-controls"><label>Desde <select id="cmRangeStart"></select></label><label>Hasta <select id="cmRangeEnd"></select></label><button type="button" id="cmRangeMonthly">Resumen mensual por tiendas</button><button type="button" id="cmRangeAnnual">Reporte anual por periodo</button><button type="button" id="cmRangeWeekly">Resumen semanal por tiendas</button></div>';
  bar.insertAdjacentElement('afterend',controls);
  controls.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;const mode=b.id==='cmRangeWeekly'?'weekly':b.id==='cmRangeAnnual'?'annual':'monthly';if(centerMode()===mode)run(mode);});
 }
 controls.hidden=false;
 q('#cmRangeMonthly').hidden=mode!=='monthly';
 q('#cmRangeAnnual').hidden=mode!=='annual';
 q('#cmRangeWeekly').hidden=mode!=='weekly';
 controls.querySelectorAll('.cm-range-controls label').forEach(el=>el.hidden=mode==='weekly');
 const label=mode==='weekly'?'Resumen semanal por tiendas':mode==='monthly'?'Resumen mensual por tiendas':'Reporte anual por periodo';
 const instructions=controls.querySelector('.cm-range-head span');
 const weeks=mode==='weekly'?lastFourWeeks(week):[];
 const description=mode==='weekly'?(weeks.length?'Últimas 4 semanas: '+weeks.at(-1).key+' a '+weeks[0].key+' · según la semana seleccionada':'Selecciona una semana ISO válida.'):'Selecciona el inicio y el cierre del periodo';
 if(instructions.textContent!==description)instructions.textContent=description;
 const head=controls.querySelector('.cm-range-head b');if(head.textContent!==label)head.textContent=label;
 const source=q('#operPeriodSelect');
 if(source&&source!==observedPeriod){
  if(periodObserver)periodObserver.disconnect();
  observedPeriod=source;
  periodObserver=new MutationObserver(queueInstall);
  periodObserver.observe(source,{childList:true});
 }
 if(mode==='weekly')return;
 const list=months();if(!list.length){loadMonths();return;}
 for(const id of ['cmRangeStart','cmRangeEnd']){
  const sel=q('#'+id),current=sel.value;
  const existing=[...sel.options].map(o=>o.value);
  if(existing.length!==list.length||existing.some((v,i)=>v!==list[i])){
   const fragment=document.createDocumentFragment();
   list.forEach(m=>{const o=document.createElement('option');o.value=m;o.textContent=m;fragment.append(o);});
   sel.replaceChildren(fragment);
  }
  sel.value=list.includes(current)?current:(id==='cmRangeStart'?list[0]:list[list.length-1]);
 }
}
function panel(){let p=q('#cmMonthlyRangeResult');if(!p){p=document.createElement('section');p.id='cmMonthlyRangeResult';const summary=q('.or448-summary');if(summary){summary.before(p);summary.hidden=true;}else (q('#operativoDynamicContent')||q('#operativoPeriodBar')).prepend(p);}return p;}
async function run(mode){
 if(centerMode()!==mode)return;
 const weekly=mode==='weekly',weeks=weekly?lastFourWeeks(selectedWeek()):[];
 const start=weekly?weeks.at(-1)?.key:q('#cmRangeStart')?.value,end=weekly?weeks[0]?.key:q('#cmRangeEnd')?.value;if(!start||!end)return;
 const p=panel();p.innerHTML='<p class="cm-range-loading">Consultando '+(weekly?'las cuatro semanas':'los meses seleccionados')+'…</p>';
 const store=q('#operStoreSelect')?.value||'Compañía';
 try{
  const params=new URLSearchParams({start_month:start,end_month:end,store});
  const selected=weekly?weeks.map(w=>w.key):months().filter(m=>m>=start&&m<=end);
  if(!selected.length)throw Error('Selecciona un periodo válido.');
  const data=weekly?{months:selected,weeks}:mode==='monthly'?{months:selected}:await rangeJSON('/api/operations/monthly-period?'+params);
  if(!p.isConnected||centerMode()!==mode)return;
  p.replaceChildren();
  const title=document.createElement('div');title.className='cm-range-result-head';
  const h=document.createElement('h3');h.textContent=weekly?'Resumen semanal por tiendas':mode==='annual'?'Reporte anual por periodo':'Resumen mensual por tiendas';
  const note=document.createElement('span');note.textContent=weekly?start+' a '+end:shortMonth(start)+' a '+shortMonth(end);title.append(h,note);
  const close=document.createElement('button');close.type='button';close.textContent='Cerrar';close.addEventListener('click',()=>{p.remove();const summary=q('.or448-summary');if(summary)summary.hidden=false;});title.append(close);p.append(title);
  if(mode==='annual')renderAnnual(p,data);else await renderMonthly(p,data,mode);
 }catch(err){const warning=document.createElement('p');warning.textContent=err.message||'Error al consultar el periodo.';p.append(warning);const summary=q('.or448-summary');if(summary)summary.hidden=false;}
}
function table(headers,rows,cls=''){
 const wrap=document.createElement('div');wrap.className='cm-range-table-wrap '+cls;
 const t=document.createElement('table'),thead=document.createElement('thead'),tr=document.createElement('tr');
 headers.forEach(h=>{const th=document.createElement('th');th.textContent=h;tr.append(th);});thead.append(tr);t.append(thead);
 const body=document.createElement('tbody');
 rows.forEach(row=>{const line=document.createElement('tr');row.forEach(v=>{const td=document.createElement('td');td.textContent=String(v??'—');line.append(td);});body.append(line);});
 t.append(body);wrap.append(t);return wrap;
}
async function renderMonthly(p,data,mode='monthly'){
 const weekly=mode==='weekly';
 const store=q('#operStoreSelect')?.value||'Compañía';
 const items=[];
 const loading=document.createElement('p');loading.textContent=weekly?'Preparando tablas semanales…':'Preparando tablas mensuales…';p.append(loading);
 for(const month of data.months){
  if(!p.isConnected||centerMode()!==mode)return;
  const cached=data.month_data?.find(x=>x.month===month)?.report;
  const week=weekly?data.weeks.find(w=>w.key===month):null;
  const period_type=weekly?'week':'month';
  const params=new URLSearchParams({store,period_type,period_value:month,compact:'true'});
  if(week?.current){params.set('start_date',week.start);params.set('end_date',week.end);}
  loading.textContent='Consultando '+month+'…';
  let payload=cached;if(!payload){try{payload=await rangeJSON('/api/operations?'+params);}catch(e){const warning=document.createElement('p');warning.textContent=month+': '+e.message+' — periodo no incluido en la descarga.';p.append(warning);continue;}}
  const digitalParams=new URLSearchParams({period_type,period_value:month,store});
  if(week?.current){digitalParams.set('start_date',week.start);digitalParams.set('end_date',week.end);}
  let digital=null;
  try{const dr=await fetch('/api/cm-productivity/report?'+digitalParams,{credentials:'same-origin',signal:AbortSignal.timeout(5000)});if(dr.ok)digital=await dr.json();}catch(_){}
  if(!p.isConnected||centerMode()!==mode)return;
  const request={...(window.OR448_CENTER_DATA?.request||{}),store,period_type,period_value:month,start_date:week?.start||'',end_date:week?.end||'',today:todayMX(),weeklyRange:weekly};
  const coverage=week?(payload.available_dates||[]).map(String).filter(d=>d>=week.start&&d<=week.end).sort().at(-1):null;
  const noData=weekly&&!coverage&&payload.filtered_available!==true&&!(digital?.productivity||[]).some(r=>Number(r.pieces)>0);
  const item={month:week?weekLabel(week):month,...(noData?{rows:[],total:null,note:'Sin información publicada para esta semana.'}:window.OR448_BUILD_SUMMARY(payload,digital,request))};
  if(week&&coverage&&coverage<week.end){item.note='Cobertura de datos hasta '+coverage+'. '+item.note;}
  items.push(item);
  loading.textContent='Preparando '+month+'…';
  const section=document.createElement('section');section.className='cm-range-month';
  const heading=document.createElement('h4');heading.textContent=shortMonth(item.month)+(item.total?' · Total ingresado: '+Number(item.total.ingresosPieces??0).toLocaleString('es-MX')+' pzas.':'');section.append(heading);
  const wrap=document.createElement('div');wrap.className='cm-range-table-wrap';
  const t=document.createElement('table');t.className='cm-range-full-table';
  const headers=['#','Tienda','Score %','Colabs.\ncon productividad','Colabs.\nadicionales','Total ingresado\n(pzas.)','Pendiente\npor ubicar','Pzas. prom.\nx colaborador','Productividad\nvs. meta (%)','Acond.','Ubicado','Recorridos','Diagnóstico plantilla'];
  const thead=document.createElement('thead'),hr=document.createElement('tr');
  headers.forEach((x,i)=>{const th=document.createElement('th');th.textContent=x;if(i===5)th.className='cm-monthly-ingresos';hr.append(th);});thead.append(hr);t.append(thead);
  const body=document.createElement('tbody');
  const add=(tr,value,cls='')=>{const td=document.createElement('td');td.textContent=value; if(cls)td.className=cls;tr.append(td);};
  const percent=(v)=>v==null?'—':Number(v).toFixed(1)+'%';
  const count=(v)=>v==null?'—':Math.round(Number(v)).toLocaleString('es-MX');
  const pair=(tr,n,v)=>{const td=document.createElement('td');td.append(document.createTextNode(count(n)+' · '));const span=document.createElement('span');span.className=v==null?'':v>=80?'good':v>=60?'medium':'low';span.textContent=percent(v);td.append(span);tr.append(td);};
  function storeLine(r,rank){
   const tr=document.createElement('tr');
   add(tr,rank);add(tr,r.store);
   add(tr,percent(r.score),r.score==null?'':r.score>=80?'good':r.score>=60?'medium':'low');
   add(tr,count(r.collaborators));add(tr,r.additionalCollaborators>0?'+'+count(r.additionalCollaborators):count(r.additionalCollaborators),r.additionalCollaborators>0?'good':'');add(tr,count(r.ingresosPieces),'cm-monthly-ingresos');add(tr,count(r.pendingUbicar));add(tr,count(r.average));
   add(tr,percent(r.productivityPct),r.productivityPct==null?'':r.productivityPct>=100?'good':r.productivityPct>=80?'medium':'low');
   pair(tr,r.acondPieces,r.acond);
   pair(tr,r.ubicadoPieces,r.ubicado);
   pair(tr,r.recorridosPieces,r.recorridos);add(tr,r.staffingDiagnosis||'—');
   if(r.staffingDetail)tr.cells[4].title=r.staffingDetail;
   return tr;
  }
  item.rows.forEach((r,i)=>body.append(storeLine(r,String(i+1))));
  if(!item.rows.length){const tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=headers.length;td.textContent=weekly?'Sin información disponible para esta semana.':'Sin tiendas disponibles para este mes.';tr.append(td);body.append(tr);}
  t.append(body);
  if(item.total)t.createTFoot().append(storeLine(item.total,''));
  wrap.append(t);section.append(wrap);
  const foot=document.createElement('p');foot.className='cm-range-month-note';foot.textContent=item.note+' El score promedia los tres indicadores con un máximo de 100% por indicador.';section.append(foot);
  p.append(section);
 }
 loading.remove();
 if(!items.length||!p.isConnected||centerMode()!==mode)return;
 const button=document.createElement('button');button.textContent=weekly?'Descargar PDF semanal':'Descargar PDF mensual';button.type='button';button.addEventListener('click',async()=>{try{const res=await fetch('/api/operations/monthly-period.pdf',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({months:items,store,period_type:weekly?'week':'month'})});if(!res.ok)throw Error('No se pudo generar el PDF');const url=URL.createObjectURL(await res.blob());const a=document.createElement('a');a.href=url;a.download='Resumen_'+(weekly?'semanal':'mensual')+'_'+data.months[0]+'_'+data.months.at(-1)+'.pdf';a.click();URL.revokeObjectURL(url);}catch(e){alert(e.message);}});const actions=document.createElement('div');actions.className='cm-range-downloads';actions.append(button);p.prepend(actions);
}
const shortMonth=m=>{const match=String(m).match(/^(\d{4})-(0[1-9]|1[0-2])$/);return match?['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre'][Number(match[2])-1]+' '+match[1].slice(-2):String(m);};
function renderAnnual(p,data){
 const wrap=document.createElement('div');wrap.className='cm-range-table-wrap cm-range-annual';
 const t=document.createElement('table'),thead=document.createElement('thead'),top=document.createElement('tr'),sub=document.createElement('tr');t.className='cm-annual-month-blocks';
 const th=(row,label,span=1,rowspan=1,cls='')=>{const x=document.createElement('th');x.textContent=label;if(span>1)x.colSpan=span;if(rowspan>1)x.rowSpan=rowspan;x.className=cls;row.append(x);};
 const tone=i=>i%2===0?'cm-month-a':'cm-month-b';
 th(top,'#',1,2,'cm-annual-id');th(top,'Tienda',1,2,'cm-annual-id cm-store-end');
 data.months.forEach((m,i)=>th(top,shortMonth(m),4,1,tone(i)+' cm-month-end'));
 th(top,'Totales',4,1,'cm-month-total cm-month-end');th(top,'Score %',1,2,'cm-annual-id');
 data.months.forEach((m,i)=>['Ingresos (pzas.)','Acond. (pzas.)','Ubicado (pzas.)','Recorridos (#)'].forEach((x,j)=>th(sub,x,1,1,tone(i)+(j===3?' cm-month-end':''))));
 ['Ingresos (pzas.)','Acond. (pzas.)','Ubicado (pzas.)','Recorridos (#)'].forEach((x,j)=>th(sub,x,1,1,'cm-month-total'+(j===3?' cm-month-end':'')));
 thead.append(top,sub);t.append(thead);
 const body=document.createElement('tbody');
 const rows=data.stores.map((r,i)=>{
  const line=document.createElement('tr');
  const cell=(v,cls='')=>{const td=document.createElement('td');td.textContent=String(v??'—');td.className=cls;line.append(td);};
  cell(i+1,'cm-rank');cell(r.store,'cm-store cm-store-end');
  const count=v=>v==null||v===''?'—':Number.isFinite(Number(v))?Number(v).toLocaleString('es-MX',{maximumFractionDigits:0}):'—';
  data.months.forEach(m=>{const x=r.months[m]||{};cell(count(x.ingresos_pieces));cell(count(x.acond_pieces));cell(count(x.ubicado_pieces));cell(count(x.recorridos_pieces),'cm-month-end');});
  cell(count(r.ingresos_pieces),'cm-total-value');cell(count(r.acond_pieces),'cm-total-value');cell(count(r.ubicado_pieces),'cm-total-value');cell(count(r.recorridos_pieces),'cm-total-value cm-month-end');cell(pct(r.score),'cm-total-value');
  body.append(line);
 });
 if(!rows.length){const line=document.createElement('tr'),td=document.createElement('td');td.colSpan=2+data.months.length*4+5;td.textContent='Sin tiendas disponibles para el periodo.';line.append(td);body.append(line);}
 t.append(body);wrap.append(t);p.append(wrap);
 const actions=document.createElement('div');actions.className='cm-range-downloads';
 const download=document.createElement('button');download.type='button';download.textContent='Descargar PDF anual';
 download.addEventListener('click',async()=>{download.disabled=true;download.textContent='Generando PDF...';try{const params=new URLSearchParams({start_month:data.months[0],end_month:data.months[data.months.length-1],store:data.store||q('#operStoreSelect')?.value||'Compañía'});const response=await fetch('/api/operations/annual-period.pdf?'+params,{credentials:'same-origin'});if(!response.ok)throw Error('No se pudo generar el PDF anual (HTTP '+response.status+').');const url=URL.createObjectURL(await response.blob());const a=document.createElement('a');a.href=url;a.download='Reporte_anual_'+data.months[0]+'_a_'+data.months.at(-1)+'.pdf';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){alert(e.message);}finally{download.disabled=false;download.textContent='Descargar PDF anual';}});
 actions.append(download);p.append(actions);
}
const css=document.createElement('style');css.textContent=`
#cmMonthlyRangeControls{margin:8px 0;padding:11px;background:#fff;border:1px solid #dce4ee;border-radius:11px}
.cm-range-head{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap;margin-bottom:8px}.cm-range-head b{font-size:13px;color:#123b73}.cm-range-head span{font-size:10px;color:#68788d}
.cm-range-controls{display:flex;gap:8px;align-items:end;flex-wrap:wrap}.cm-range-controls label{display:grid;gap:4px;font-size:10px;font-weight:800;color:#56657a}
.cm-range-controls select{min-height:34px;border:1px solid #cbd6e4;border-radius:7px;padding:5px 8px;background:#fff}
.cm-range-controls button,.cm-range-downloads button{border:0;border-radius:8px;background:#1769e8;color:#fff;padding:9px 12px;font-weight:800;font-size:10px;cursor:pointer}
#cmMonthlyRangeResult{margin:10px 0;padding:12px;background:#fff;border:1px solid #dce4ee;border-radius:11px}
.cm-range-result-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:9px}.cm-range-result-head h3{font-size:14px;margin:0;color:#123b73}.cm-range-result-head span{font-size:10px;color:#68788d}.cm-range-result-head button{margin-left:auto;border:1px solid #d3dce7;background:#fff;border-radius:7px;padding:6px 9px}
.cm-range-table-wrap{max-width:100%;overflow:auto;border:1px solid #dce4ee;border-radius:8px}.cm-range-table-wrap table{border-collapse:collapse;min-width:650px;width:100%;font-size:10px}.cm-range-full-table{min-width:1120px!important}.cm-range-full-table td.good{color:#159447;font-weight:900}.cm-range-full-table td.medium{color:#b77900;font-weight:900}.cm-range-full-table td.low{color:#d72c2c;font-weight:900}.cm-range-month{margin:12px 0}.cm-range-month h4{font-size:13px;color:#123b73;margin:10px 0}.cm-range-month-note{font-size:9px;color:#68788d;margin:6px 0}.cm-range-table-wrap th{position:sticky;top:0;background:#123b73;color:#fff;padding:8px;white-space:nowrap;text-align:left}.cm-range-table-wrap td{padding:7px 8px;border-bottom:1px solid #e8edf3;white-space:nowrap}.cm-range-table-wrap tbody tr:nth-child(even){background:#f6f9fc}.cm-range-annual table{min-width:max-content}.cm-range-annual th{text-align:center}.cm-range-annual td.good{color:#159447;font-weight:900}.cm-range-annual td.medium{color:#b77900;font-weight:900}.cm-range-annual td.low{color:#d72c2c;font-weight:900}.cm-range-downloads{display:flex;justify-content:flex-end;margin-top:9px}.cm-range-loading{font-size:11px;color:#56657a}
`;
css.textContent+='\n.or448-summary[hidden]{display:none!important}.cm-range-full-table{min-width:0!important;table-layout:fixed}.cm-range-full-table th,.cm-range-full-table td{padding:4px 3px!important;white-space:normal!important;font-size:10px}.cm-range-full-table span.good{color:#007348;font-weight:800}.cm-range-full-table span.medium{color:#925700;font-weight:800}.cm-range-full-table span.low{color:#b9192d;font-weight:800}';css.textContent+='\n#cmMonthlyRangeResult{width:100%;box-sizing:border-box;margin:10px auto}.cm-range-month{width:100%;max-width:1280px;margin:12px auto}.cm-range-full-table{width:100%!important;min-width:0!important;table-layout:fixed!important}.cm-range-full-table th,.cm-range-full-table td{text-align:center!important;vertical-align:middle;padding:5px 3px!important}.cm-range-full-table th:nth-child(1){width:3%}.cm-range-full-table th:nth-child(2){width:11%}.cm-range-full-table th:nth-child(3){width:7%}.cm-range-full-table th:nth-child(4),.cm-range-full-table th:nth-child(5),.cm-range-full-table th:nth-child(6),.cm-range-full-table th:nth-child(7),.cm-range-full-table th:nth-child(8){width:9%}.cm-range-full-table th:nth-child(n+9){width:11%}.cm-range-month h4{text-align:center}.cm-range-full-table td:nth-child(2){font-weight:700}.cm-range-full-table td:nth-child(n+9){white-space:nowrap!important}';css.textContent+='\n.cm-range-month{max-width:1180px}.cm-range-full-table th{white-space:pre-line!important;word-break:normal!important;overflow-wrap:normal!important;line-height:1.15!important}.cm-range-full-table th:nth-child(2){width:12%}.cm-range-full-table th:nth-child(3){width:6%}.cm-range-full-table th:nth-child(n+4):nth-child(-n+8){width:8%}.cm-range-full-table th:nth-child(n+9){width:13%}';css.textContent+='\n#cmMonthlyRangeControls[hidden],#cmMonthlyRangeControls button[hidden],#cmMonthlyRangeControls label[hidden]{display:none!important}';document.head.append(css);
function boot(){
 if(rootObserver)rootObserver.disconnect();
 install();
 const watch=new MutationObserver(queueInstall);
 for(const target of [q('#page-operativo'),q('#operativoNav'),q('#operativoPeriodBar')]){
  if(target)watch.observe(target,{attributes:true,attributeFilter:['class','aria-selected'],subtree:target!==q('#page-operativo'),childList:target!==q('#page-operativo')});
 }
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',boot,{once:true});
else boot();
rootObserver=new MutationObserver(()=>{
 if(q('#operativoPeriodBar')&&q('#operativoDynamicContent')){rootObserver.disconnect();queueInstall();}
});
if(!q('#operativoPeriodBar')||!q('#operativoDynamicContent'))
 rootObserver.observe(document.documentElement,{childList:true,subtree:true});
document.addEventListener('change',e=>{if(['operPeriodSelect','operPeriodMode','operStoreSelect'].includes(e.target?.id))queueInstall();});
document.addEventListener('click',e=>{if(e.target.closest?.('#operativoNav,#operativoPeriodBar,[data-main]'))queueInstall();},true);
window.addEventListener('or448:center-data',queueInstall);
})();
