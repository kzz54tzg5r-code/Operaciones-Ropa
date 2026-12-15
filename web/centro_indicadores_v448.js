/* V448: tabla de indicadores por tiendas y productividad real.
   El PDF y las tablas originales no se modifican. */
(function(){
'use strict';
if(window.OR448_SUMMARY_INSTALLED)return;
window.OR448_SUMMARY_INSTALLED=true;
const query=(s,r=document)=>r.querySelector(s);
const node=(tag,cls,label)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(label!==undefined){if(label instanceof Node)e.append(label);else e.textContent=String(label);}return e};
const norm=v=>String(v||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/\s+/g,' ').trim().toLowerCase();
const numeric=v=>{if(v===null||v===undefined||v==='')return null;const n=Number(String(v).replace(/[, %]/g,''));return Number.isFinite(n)?n:null};
const fmt=v=>v==null?'—':Math.round(v).toLocaleString('es-MX');
const pct=v=>v==null?'—':v.toFixed(1)+'%';
const cls=v=>v==null?'unknown':v>=80?'good':v>=60?'medium':'low';
const cache=new Map();
let scheduled=false,activeSignature='';
function setup(){
 const box=query('#operativoDynamicContent'),shell=box&&query('.ocl-shell',box),lanes=shell&&query('.ocl-lanes',shell);
 const payload=window.OR448_CENTER_DATA;
 if(!shell||!lanes||!payload||!query('#page-operativo.active')||!query('#operativoNav [data-opview="Centro Ejecutivo"].active'))return;
 const request=payload.request||{},sig=[payload.sequence,request.period_type,request.period_value,request.store].join('|');
 let summary=query('.or448-summary',shell);
 if(summary&&summary.dataset.signature===sig)return;
 if(!summary){summary=node('section','or448-summary');summary.setAttribute('aria-label','Resumen por tiendas, indicadores y colaboradores con productividad');lanes.after(summary);}
 summary.dataset.signature=sig;activeSignature=sig;
 const cacheKey=[request.period_type,request.period_value,request.store].join('|');
 const saved=cache.get(cacheKey);
 paint(summary,payload.response,saved||null,saved?'':'Consultando productividad...');
 if(saved)return;
 const params=new URLSearchParams({period_type:request.period_type,period_value:request.period_value,store:request.store||'Compañía'});
 fetch('/api/cm-productivity/report?'+params.toString(),{credentials:'same-origin'})
 .then(async r=>{if(!r.ok)throw Error('HTTP '+r.status);return r.json()})
 .then(d=>{cache.set(cacheKey,d);if(activeSignature===sig&&summary.isConnected)paint(summary,payload.response,d,'')})
 .catch(e=>{console.warn('[V448] Reporte de productividad:',e);if(activeSignature===sig&&summary.isConnected)paint(summary,payload.response,null,'No se pudo consultar la captura digital; se utiliza el padrón productivo del reporte operativo.')});
}
function selectedPeriodDays(requestOverride){
 const req=requestOverride||window.OR448_CENTER_DATA?.request||{};
 const type=norm(req.period_type),value=String(req.period_value||'');
 if(req.start_date&&req.end_date){const a=new Date(req.start_date+'T00:00:00'),b=new Date(req.end_date+'T00:00:00');if(!isNaN(a)&&!isNaN(b)&&b>=a)return Math.floor((b-a)/86400000)+1;}
 if(/dia|day/.test(type))return 1;
 if(/semana|week/.test(type))return 7;
 if(/mes|month/.test(type)){const m=value.match(/(\d{4})[-/]?(\d{1,2})/);return m?new Date(Number(m[1]),Number(m[2]),0).getDate():30;}
 if(/ano|año|year|annual/.test(type)){const m=value.match(/\d{4}/),year=m?Number(m[0]):new Date().getFullYear();return (year%4===0&&year%100!==0)||year%400===0?366:365;}
 return 1;
}
function dataRows(data,digital,requestOverride){
 const all=(Array.isArray(data?.stores)?data.stores:[]).filter(r=>r&&r.store);
 const req=requestOverride||window.OR448_CENTER_DATA?.request||{};
 const type=norm(req.period_type),period=String(req.period_value||'');
 const selected=norm(req.store);
 const allowed=r=>!selected||selected==='compania'||norm(r.store)===selected;
 const monthMatch=period.match(/^(\d{4})[-/](\d{1,2})$/);
 let names=new Set((data?.project_stores||[]).map(x=>norm(typeof x==='string'?x:x?.store||x?.name)).filter(Boolean));
 if(/mes|month/.test(type)&&monthMatch){
  const monthStart=monthMatch[1]+'-'+String(monthMatch[2]).padStart(2,'0')+'-01';
  const monthEnd=new Date(Number(monthMatch[1]),Number(monthMatch[2]),0).toISOString().slice(0,10);
  const launches=Array.isArray(data?.project_store_launches)?data.project_store_launches:[];
  const cutoff='2026-11-15';
  names=new Set(launches.filter(x=>String(x.launch_date||'')<=monthEnd)
    .map(x=>norm(x.store)).filter(Boolean));
  // Respaldo para respuestas antiguas: cohorte histórica configurada en el sistema.
  if(!launches.length){
   const legacy=new Set(['vallejo','ecatepec','arco norte','miravalle','puebla sur']);
   names=monthEnd>='2026-11-15'?new Set(all.map(r=>norm(r.store))):legacy;
  }
 }
 const byName=all.filter(r=>(!names.size||names.has(norm(r.store)))&&allowed(r));
 const stores=byName;
 const goals=numeric(data?.metrics?.meta_recorridos);
 const storeGoal=goals&&stores.length?goals/stores.length:null;
 const routes=new Map((data?.score_by_store||[]).filter(r=>r&&r.store).map(r=>[norm(r.store),numeric(r.recorridos_pct)]));
 // Una persona se cuenta una vez por tienda. Si hay captura digital en la
 // tienda, se sustituye la lectura Excel de esa tienda: nunca se suman ambas.
 const people=new Map();
 const configuredDailyGoal=numeric(data?.goals?.productividad_diaria);
 const apiDailyGoal=numeric(digital?.target_daily);
 const dailyGoal=(configuredDailyGoal>0?configuredDailyGoal:apiDailyGoal>0?apiDailyGoal:784);
 const periodGoal=dailyGoal*selectedPeriodDays(req);
 function put(records,origin){
  for(const r of Array.isArray(records)?records:[]){
   // Si la fuente entrega actividad detallada, contar sólo Acondicionado y Ubicado.
   const activity=norm(r.activity||r.actividad||r.activity_name||'');
   if(activity&&!(/acondicion|habilitad|ubicad|^ubicar/.test(activity)))continue;
   const p=numeric(r.pieces);if(p==null||p<=0)continue;
   const st=norm(r.store),person=norm(r.employee_no||r.name||r.employee_name);
   if(!st||!person)continue;
   const key=st+'|'+person;
   const days=Math.max(1,numeric(r.days)||1);
   const sourceTarget=numeric(r.target);
   const target=sourceTarget>0?sourceTarget:dailyGoal*days;
   if(!people.has(key))people.set(key,{store:st,pieces:p,days,target,origin});
  }
 }
 put(data?.productivity,'Excel');
 if(digital?.use_digital){
  const rows=digital.productivity||[];
  const digitalStores=new Set(rows.filter(r=>numeric(r.pieces)>0).map(r=>norm(r.store)));
  for(const [key,r] of people)if(digitalStores.has(r.store))people.delete(key);
  put(rows,'digital');
 }
 const totals=new Map();
 for(const person of people.values()){
  const agg=totals.get(person.store)||{collaborators:0,pieces:0,days:0,target:0};
  agg.collaborators++;agg.pieces+=person.pieces;agg.days+=person.days;agg.target+=person.target;
  totals.set(person.store,agg);
 }
 return stores.map(r=>{
  const key=norm(r.store),total=numeric(r.total_pzs)??numeric(r.ingresos)??0;
  const acond=numeric(r.pct_acondicionado)??(total?100*(numeric(r.acondicionado)||0)/total:0);
  const ubicado=numeric(r.pct_ubicado)??(total?100*(numeric(r.ubicado)||0)/total:0);
  const recorridos=routes.get(key)??(storeGoal?100*(numeric(r.recorridos)||0)/storeGoal:0);
  const score=[acond,ubicado,recorridos].reduce((sum,v)=>sum+Math.min(100,Math.max(0,v)),0)/3;
  const prod=totals.get(key);
  return {store:String(r.store),acond,ubicado,recorridos,score,
    collaborators:prod?prod.collaborators:0,
    average:prod?.collaborators?prod.pieces/prod.collaborators:null,
    requiredCollaborators:Math.ceil(Math.max(0,numeric(r.pendiente_ubicar)||0)/periodGoal),
    pendingUbicar:Math.max(0,numeric(r.pendiente_ubicar)||0),
    acondPieces:numeric(r.acondicionado)||0,
    ubicadoPieces:numeric(r.ubicado)||0,
    recorridosPieces:numeric(r.recorridos)||0,
    productivityPct:prod?.target>0?100*prod.pieces/prod.target:null};
 }).sort((a,b)=>b.score-a.score||a.store.localeCompare(b.store,'es-MX'));
}
function metric(value,productivity=false){
 return node('span','or448-meter '+(productivity?'productivity':cls(value)),productivity?fmt(value):pct(value));
}
function productivityGoalMetric(value){
 // % vs Meta no comparte los rangos del semáforo operativo.
 const state=value==null?'unknown':value>=100?'good':value>=80?'medium':'low';
 return node('span','or448-meter '+state,pct(value));
}
function piecesAndPercent(pieces,percentage){
 const state=percentage==null?'unknown':percentage>=80?'good':percentage>=60?'medium':'low';
 const value=node('span','or448-pair');
 value.append(document.createTextNode(fmt(pieces)+' · '));
 value.append(node('span','or448-pct '+state,pct(percentage)));
 return value;
}
function renderTable(rows){
 const card=node('div','or448-table-card'),scroll=node('div','or448-scroll'),table=node('table','or448-table'),thead=node('thead'),head=node('tr');
 // V451: nunca convertir nodos HTML a cadena: el navegador mostraba
 // literalmente "[object HTMLSpanElement]" en las columnas del resumen.
 const textCell=text=>{const td=document.createElement('td');td.textContent=String(text??'');return td;};
 const metricCell=(number,productivity=false)=>{
   const td=document.createElement('td');
   td.appendChild(metric(number,productivity));
   return td;
 };
 ['#','Tienda','Score %','Colabs. con productividad','Colabs. requerido adicional','Pendiente por ubicar','Pzas prom. x Colaborador','% Productividad vs Meta','Acond.','Ubicado','Recorridos']
 .forEach(t=>head.append(node('th','',t)));
 thead.append(head);table.append(thead);
 const body=node('tbody'),rendered=[];
 rows.forEach((r,i)=>{
  const tr=node('tr');
  tr.append(textCell('#'+(i+1)),textCell(r.store),metricCell(r.score),
    metricCell(r.collaborators,true),metricCell(r.requiredCollaborators,true),metricCell(r.pendingUbicar,true),metricCell(r.average,true),
    (()=>{const td=document.createElement('td');td.append(productivityGoalMetric(r.productivityPct));return td;})(),
    (()=>{const td=document.createElement('td');td.append(piecesAndPercent(r.acondPieces,r.acond));return td;})(),
    (()=>{const td=document.createElement('td');td.append(piecesAndPercent(r.ubicadoPieces,r.ubicado));return td;})(),
    (()=>{const td=document.createElement('td');td.append(piecesAndPercent(r.recorridosPieces,r.recorridos));return td;})());
  if(i>=10)tr.hidden=true;
  rendered.push(tr);body.append(tr);
 });
 if(!rows.length){const tr=node('tr'),td=node('td','', 'Sin tiendas disponibles para el filtro seleccionado');td.colSpan=11;tr.append(td);body.append(tr);}
 table.append(body);scroll.append(table);card.append(scroll);return {card,rendered};
}
function readout(rows){
 const panel=node('aside','or448-reading');
 panel.append(node('h4','', '◈ Lectura ejecutiva'));
 // V458: mostrar TODAS las tiendas en atención; antes se cortaba a 3.
 // Se ordenan de menor a mayor Score, sin omitir tiendas con 0%.
 const attention=rows.filter(r=>r.score<60)
   .sort((a,b)=>a.score-b.score||a.store.localeCompare(b.store,'es-MX'));
 const data=[
  ['Mejor desempeño (Score %)',rows.filter(r=>r.score>=80).slice(0,3),'good','No hay tiendas con Score ≥80%.'],
  ['Desempeño medio',rows.filter(r=>r.score>=60&&r.score<80).slice(0,3),'medium','No hay tiendas entre 60 y 79.9%.'],
  ['Atención prioritaria ('+attention.length+' tiendas)',attention,'low','Sin tiendas con Score bajo 60%.']
 ];
 for(const [title,stores,tone,empty] of data){
  const block=node('div','or448-read-item '+tone);
  block.append(node('strong','',title));
  if(tone==='low' && stores.length){
   const list=node('div','or448-risk-list');
   for(const store of stores){
    const row=node('div','or448-risk-row');
    row.append(node('span','or448-risk-store',store.store),
      node('span','or448-risk-score',pct(store.score)));
    list.append(row);
   }
   block.append(list);
  }else{
   block.append(node('span','',stores.length?stores.map(s=>s.store+' ('+pct(s.score)+')').join(' · '):empty));
  }
  panel.append(block);
 }
 return panel;
}
function monthLabel(value){
 const [y,m]=value.split('-').map(Number);
 return new Date(y,m-1,1).toLocaleDateString('es-MX',{month:'long',year:'numeric'});
}
function addPeriodRange(el,data,request){
 const months=(data?.available_months||[]).filter(x=>/^\d{4}-\d{2}$/.test(String(x))).sort();
 if(!months.length)return;
 const wrap=node('section','or448-period-range');
 const bar=node('div','or448-period-controls');
 const start=node('select','or448-period-select'),end=node('select','or448-period-select');
 for(const m of months){start.add(new Option(monthLabel(m),m));end.add(new Option(monthLabel(m),m));}
 const current=String(request.period_value||'');
 const currentIndex=months.indexOf(current);
 const defaultStart=months[Math.max(0,months.length-8)];
 start.value=months.includes(current)?current:defaultStart;
 end.value=months.includes(current)?current:months[months.length-1];
 if(currentIndex>=0&&/month|mes/.test(norm(request.period_type)))start.value=current;
 const monthly=node('button','or448-period-button','Consultar meses');
 const annual=node('button','or448-period-button primary','Ver anual');
 const download=node('button','or448-period-button','Descargar anual');
 const status=node('p','or448-period-status','Selecciona el primer y último mes del periodo.');
 const output=node('div','or448-period-output');
 bar.append(node('label','or448-period-label','Desde'),start,node('label','or448-period-label','Hasta'),end,monthly,annual,download);
 wrap.append(bar,status,output);el.append(wrap);
 let latest=null;
 async function load(){
  const a=start.value,b=end.value;
  if(!a||!b||a>b){status.textContent='El mes inicial debe ser anterior o igual al mes final.';return null;}
  const params=new URLSearchParams({start_month:a,end_month:b,store:request.store||'Compañía'});
  status.textContent='Consultando '+monthLabel(a)+' a '+monthLabel(b)+'…';
  const r=await fetch('/api/operations/monthly-period?'+params,{credentials:'same-origin'});
  if(!r.ok)throw Error('No fue posible consultar el periodo (HTTP '+r.status+').');
  const d=await r.json();latest={data:d,start:a,end:b};status.textContent='Periodo consultado: '+monthLabel(a)+' a '+monthLabel(b)+'.';return latest;
 }
 async function fetchMonth(month){
  const p=new URLSearchParams({store:request.store||'Compañía',period_type:'month',period_value:month,compact:'true'});
  if(request.area)p.set('area',request.area);if(request.activity)p.set('activity',request.activity);
  const r=await fetch('/api/operations?'+p,{credentials:'same-origin'});
  if(!r.ok)throw Error('No se pudo consultar '+monthLabel(month)+' (HTTP '+r.status+').');
  const d=await r.json();
  const dp=new URLSearchParams({period_type:'month',period_value:month,store:request.store||'Compañía'});
  let digital=null;
  try{const dr=await fetch('/api/cm-productivity/report?'+dp,{credentials:'same-origin'});if(dr.ok)digital=await dr.json();}catch(_){}
  return {month,data:d,digital,rows:dataRows(d,digital,{...request,period_type:'month',period_value:month})};
 }
 function renderMonthly(items){
  output.replaceChildren();
  for(const item of items){
   const section=node('section','or448-period-month');
   section.append(node('h3','or448-period-month-title',monthLabel(item.month)));
   const grid=node('div','or448-grid'),table=renderTable(item.rows);
   grid.append(table.card,readout(item.rows));section.append(grid);
   const foot=node('p','or448-period-foot','Score: promedio de % Acondicionado, % Ubicado y % Recorridos, cada indicador topado a 100%.');
   section.append(foot);output.append(section);
  }
 }
 function renderAnnual(d){
  output.replaceChildren();
  const card=node('div','or448-table-card'),scroll=node('div','or448-scroll'),table=node('table','or448-table'),thead=node('thead'),top=node('tr'),sub=node('tr');
  const addHead=(row,label,span=1)=>{const th=node('th','',label);if(span>1)th.colSpan=span;row.append(th);};
  addHead(top,'#',2);top.firstChild.rowSpan=2;top.children[1].rowSpan=2;
  for(const m of d.months)addHead(top,monthLabel(m),3);
  addHead(top,'Totales',3);top.lastChild.rowSpan=1;addHead(top,'Score %');top.lastChild.rowSpan=2;
  for(let i=0;i<d.months.length;i++)for(const h of ['Acond. %','Ubicado %','Recorrido %'])addHead(sub,h);
  for(const h of ['Acond. %','Ubicado %','Recorrido %'])addHead(sub,h);
  thead.append(top,sub);table.append(thead);
  const body=node('tbody');
  for(const row of d.stores||[]){
   const tr=node('tr');tr.append(node('td','',row.rank),node('td','',row.store));
   for(const m of d.months){const x=row.months?.[m]||{};for(const k of ['acondicionado','ubicado','recorrido']){const v=x[k];const td=node('td','',v==null?'—':pct(Number(v)));if(v!=null)td.classList.add(cls(Number(v)));tr.append(td);}}
   for(const k of ['total_acondicionado','total_ubicado','total_recorrido']){const v=row[k];const td=node('td','',v==null?'—':pct(Number(v)));td.classList.add(cls(Number(v)));tr.append(td);}
   tr.append(node('td','',pct(Number(row.score)||0)));body.append(tr);
  }
  if(!body.children.length){const tr=node('tr'),td=node('td','','Sin tiendas para el periodo.');td.colSpan=2+d.months.length*3+4;tr.append(td);body.append(tr);}
  table.append(body);scroll.append(table);card.append(scroll);
  const title=node('h3','or448-period-month-title','Resumen anual del periodo · '+monthLabel(d.months[0])+' a '+monthLabel(d.months[d.months.length-1]));
  output.append(title,card,node('p','or448-period-foot','Totales: Acondicionado = piezas acondicionadas ÷ ingresos; Ubicado = piezas ubicadas ÷ piezas acondicionadas; Recorrido = promedio de los porcentajes mensuales. Score = promedio de los tres totales, topados a 100%.'));
 }
 monthly.addEventListener('click',async()=>{try{const x=await load();if(!x)return;const items=[];for(const m of x.data.months)items.push(await fetchMonth(m));renderMonthly(items);}catch(e){status.textContent=e.message;}});
 annual.addEventListener('click',async()=>{try{const x=await load();if(x)renderAnnual(x.data);}catch(e){status.textContent=e.message;}});
 download.addEventListener('click',()=>{const a=start.value,b=end.value;if(!a||!b||a>b){status.textContent='Revisa el rango de meses.';return;}const p=new URLSearchParams({start_month:a,end_month:b,store:request.store||'Compañía'});window.location.href='/api/operations/monthly-period.csv?'+p;});
}
function paint(el,data,digital,message,requestOverride){
 if(!el.isConnected)return;
 const rows=dataRows(data,digital,requestOverride);el.replaceChildren();
 const heading=node('div','or448-heading'),copy=node('div'),legend=node('div','or448-legend');
 copy.append(node('h3','', '▥ Resumen por tiendas · indicadores'),
  node('p','', 'Por tienda: colaboradores, pendiente por ubicar y piezas con su porcentaje de cumplimiento semaforizado.'));
 [['good','≥ 80%'],['medium','60–79.9%'],['low','< 60%']].forEach(([key,label])=>{
  const item=node('span');item.append(node('i','or448-dot '+key),document.createTextNode(label));legend.append(item);
 });
 heading.append(copy,legend);el.append(heading);
 const grid=node('div','or448-grid'),result=renderTable(rows);
 grid.append(result.card,readout(rows));el.append(grid);
 const foot=node('div','or448-footer');
 foot.append(node('span','',message||'Prod. prom.: piezas ÷ colaboradores con captura. % Productividad vs Meta: piezas ÷ suma de metas por colaborador-día. Score: promedio de % Acond., % Ubicado y % Recorridos (topados a 100%).'));
 if(rows.length>10){
  const more=node('button','or448-more','Ver las '+rows.length+' tiendas');more.type='button';let opened=false;
  more.addEventListener('click',()=>{
   opened=!opened;result.rendered.forEach((r,i)=>r.hidden=!opened&&i>=10);
   more.textContent=opened?'Ver primeras 10 tiendas':'Ver las '+rows.length+' tiendas';
  });foot.append(more);
 }
 el.append(foot);
 addPeriodRange(el,data,requestOverride||window.OR448_CENTER_DATA?.request||{});
}
function queue(){if(scheduled)return;scheduled=true;requestAnimationFrame(()=>{scheduled=false;setup()});}
function init(){
 const host=query('#operativoDynamicContent');
 if(host)new MutationObserver(records=>{
  if(records.some(r=>[...r.addedNodes].some(n=>n.nodeType===1&&(n.matches?.('.ocl-shell,.ocl-lanes')||n.querySelector?.('.ocl-lanes')))))queue();
 }).observe(host,{subtree:true,childList:true});
 addEventListener('or448:center-data',queue);
 addEventListener('pageshow',queue);
 queue();
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();