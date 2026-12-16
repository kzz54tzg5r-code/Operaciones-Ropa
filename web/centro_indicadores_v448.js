/* Centro Operativo: indicadores por tienda y consolidado del periodo. */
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
const scoreOf=(a,u,r)=>[a,u,r].reduce((sum,v)=>sum+Math.min(100,Math.max(0,v)),0)/3;
const ratio=(n,d)=>d>0?100*n/d:0;
const staffingThreshold=90;
function staffing(workload,periodGoal,collaborators,productivityPct){
 const requiredCollaborators=periodGoal>0?Math.ceil(workload/periodGoal):null;
 const gap=requiredCollaborators==null?null:requiredCollaborators-collaborators;
 if(requiredCollaborators==null||productivityPct==null||!collaborators){
  return {requiredCollaborators,additionalCollaborators:gap,staffingDiagnosis:'Validar plantilla',staffingDetail:'Sin productividad medible o días laborables: validar plantilla asignada y capturas.'};
 }
 if(productivityPct<staffingThreshold){
  return {requiredCollaborators,additionalCollaborators:gap,staffingDiagnosis:productivityPct<80?'Baja productividad':'Optimizar productividad',staffingDetail:'La productividad aún no alcanza el '+staffingThreshold+'% de la meta.'};
 }
 return {requiredCollaborators,additionalCollaborators:gap,staffingDiagnosis:gap>0?'Evaluar refuerzo':'Capacidad suficiente',staffingDetail:gap>0?'Se necesitan '+fmt(requiredCollaborators)+' personas en total; '+fmt(collaborators)+' con productividad.':'La capacidad de los colaboradores con productividad cubre la carga del periodo.'};
}
function totalRow(rows){
 if(!rows.length)return null;
 // Consolidar sobre las mismas tiendas del ranking, incluidas las que están
 // después de la décima. Nunca sumar porcentajes ni promedios redondeados.
 const sum=key=>rows.reduce((n,row)=>n+row[key],0);
 const totalPieces=sum('totalPieces'),locationBase=sum('locationBase'),routeGoal=sum('routeGoal');
 const acondPieces=sum('acondPieces'),ubicadoPieces=sum('ubicadoPieces'),recorridosPieces=sum('recorridosPieces');
 const acond=ratio(acondPieces,totalPieces),ubicado=ratio(ubicadoPieces,locationBase),recorridos=ratio(recorridosPieces,routeGoal);
 const collaborators=sum('collaborators'),pieces=sum('productivityPieces'),target=sum('productivityGoal');
 return {
  store:'Total ('+rows.length+(rows.length===1?' tienda)':' tiendas)'),
  score:scoreOf(acond,ubicado,recorridos),collaborators,
  requiredCollaborators:rows.some(r=>r.requiredCollaborators==null)?null:sum('requiredCollaborators'),
  additionalCollaborators:rows.some(r=>r.additionalCollaborators==null)?null:rows.reduce((n,r)=>n+Math.max(0,r.additionalCollaborators),0),
  staffingDiagnosis:rows.filter(r=>r.staffingDiagnosis==='Validar plantilla').length+' por validar',
  pendingUbicar:sum('pendingUbicar'),average:collaborators?pieces/collaborators:null,
  productivityPct:target>0?ratio(pieces,target):null,
  ingresosPieces:sum('ingresosPieces'),acondPieces,acond,ubicadoPieces,ubicado,recorridosPieces,recorridos
 };
}
function buildSummary(data,digital,requestOverride){
 const all=(Array.isArray(data?.stores)?data.stores:[]).filter(r=>r&&r.store);
 const req=requestOverride||window.OR448_CENTER_DATA?.request||{};
 const type=norm(req.period_type),period=String(req.period_value||'');
 const selected=norm(req.store);
 const today=req.today||new Intl.DateTimeFormat('sv-SE',{timeZone:'America/Mexico_City',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
 const currentDay=/dia|day/.test(type)&&period===today;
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
 const storeGoal=goals&&all.length?goals/all.length:0;
 const routes=new Map((data?.score_by_store||[]).filter(r=>r&&r.store).map(r=>[norm(r.store),r]));
 // Una persona se cuenta una vez por tienda. Si hay captura digital en la
 // tienda, se sustituye la lectura Excel de esa tienda: nunca se suman ambas.
 const people=new Map();
 const configuredGoal=numeric(data?.goals?.productividad_diaria);
 const dailyGoal=configuredGoal>0?configuredGoal:784;
 const coverage=(data?.available_dates||[]).map(String).filter(x=>/^\d{4}-\d{2}-\d{2}$/.test(x)).sort().at(-1);
 let days=selectedPeriodDays(req);
 let start=req.start_date||'';
 if(!start&&monthMatch)start=monthMatch[1]+'-'+monthMatch[2].padStart(2,'0')+'-01';
 if(!start&&/ano|año|year|annual/.test(type)&&/^\d{4}$/.test(period))start=period+'-01-01';
 if(!start&&/semana|week/.test(type)){const m=period.match(/^(\d{4})-W(\d{1,2})$/i);if(m){const d=new Date(Date.UTC(+m[1],0,4));d.setUTCDate(d.getUTCDate()-((d.getUTCDay()+6)%7)+7*(+m[2]-1));start=d.toISOString().slice(0,10);}}
 if(start&&coverage){const elapsed=Math.floor((Date.parse(coverage)-Date.parse(start))/86400000)+1;if(Number.isFinite(elapsed))days=Math.max(0,Math.min(days,elapsed));}
 const workdays=days-Math.floor(days/7);
 const periodGoal=dailyGoal*workdays;
 function put(records,origin){
  for(const r of Array.isArray(records)?records:[]){
   // Si la fuente entrega actividad detallada, contar sólo Acondicionado y Ubicado.
   const activity=norm(r.activity||r.actividad||r.activity_name||'');
   if(activity&&!(/acondicion|habilitad|ubicad|^ubicar/.test(activity)))continue;
   if(!activity&&origin==='digital')continue;
   const p=numeric(r.pieces);if(p==null||p<=0)continue;
   const st=norm(r.store),person=norm(r.employee_no||r.name||r.employee_name);
   if(!st||!person)continue;
   const key=st+'|'+person;
   if(!people.has(key))people.set(key,{store:st,pieces:p});
   else if(activity)people.get(key).pieces+=p;
  }
 }
 put(data?.productivity,'Excel');
 if(digital?.use_digital){
  const rows=digital.productivity||[];
  const digitalStores=new Set(rows.filter(r=>numeric(r.pieces)>0&&/acondicion|habilitad|ubicad|^ubicar/.test(norm(r.activity||r.actividad||r.activity_name||''))).map(r=>norm(r.store)));
  for(const [key,r] of people)if(digitalStores.has(r.store))people.delete(key);
  put(rows,'digital');
 }
 const totals=new Map();
 for(const person of people.values()){
  const agg=totals.get(person.store)||{collaborators:0,pieces:0};
  agg.collaborators++;agg.pieces+=person.pieces;
  totals.set(person.store,agg);
 }
 const rows=stores.map(r=>{
  const key=norm(r.store),total=Math.max(0,numeric(r.total_pzs)??numeric(r.ingresos)??0);
  // Una pieza requiere dos operaciones. Usar la base de cada etapa antes
  // de descontar lo realizado y redondear una sola vez por tienda.
  const toLocate=Math.max(0,numeric(r.total_para_ubicar)??total);
  const pendingAcond=Math.max(0,numeric(r.pendiente_acondicionar)??(total-(numeric(r.acondicionado)||0)));
  const pendingLocate=Math.max(0,numeric(r.pendiente_ubicar)??(toLocate-(numeric(r.ubicado)||0)));
  // Los pendientes de hoy ya incluyen los ingresos de hoy: no sumarlos de nuevo.
  const workload=currentDay?pendingAcond+pendingLocate:total+toLocate;
  const acond=numeric(r.pct_acondicionado)??(total?100*(numeric(r.acondicionado)||0)/total:0);
  const ubicado=numeric(r.pct_ubicado)??(toLocate?100*(numeric(r.ubicado)||0)/toLocate:0);
  const route=routes.get(key),routeGoal=numeric(route?.recorridos_goal)??storeGoal;
  const recorridos=numeric(route?.recorridos_pct)??ratio(numeric(r.recorridos)||0,routeGoal);
  const score=scoreOf(acond,ubicado,recorridos);
  const {collaborators=0,pieces=0}=totals.get(key)||{};
  const productivityGoal=collaborators*periodGoal;
  const productivityPct=productivityGoal>0?ratio(pieces,productivityGoal):null;
  const {requiredCollaborators,additionalCollaborators,staffingDiagnosis,staffingDetail}=staffing(workload,periodGoal,collaborators,productivityPct);
  return {store:String(r.store),acond,ubicado,recorridos,score,collaborators,
    ingresosPieces:['dev_pzs','muertos','cajas','probador'].reduce((n,k)=>n+Math.max(0,numeric(r[k])||0),0),
    totalPieces:total,locationBase:toLocate,routeGoal,productivityPieces:pieces,productivityGoal,
    average:collaborators?pieces/collaborators:null,requiredCollaborators,additionalCollaborators,staffingDiagnosis,
    staffingDetail:staffingDetail+(currentDay?' Pendientes de hoy: '+fmt(pendingAcond)+' para habilitar y '+fmt(pendingLocate)+' para ubicar. Capacidad diaria completa de referencia.':' Carga inicial de '+fmt(total)+' para habilitar y '+fmt(toLocate)+' para ubicar.'),
    pendingUbicar:pendingLocate,
    acondPieces:numeric(r.acondicionado)||0,
    ubicadoPieces:numeric(r.ubicado)||0,
    recorridosPieces:numeric(r.recorridos)||0,
    productivityPct};
 }).sort((a,b)=>b.score-a.score||a.store.localeCompare(b.store,'es-MX'));
 const note=periodGoal>0
  ? 'Ingresos nuevos = DEV + Muertos + Cajas + Probador, sin arrastre. '+ 'Plantilla requerida = '+(currentDay?'pendientes de ambas etapas (incluyen ingresos de hoy; capacidad de un día completo)':'carga inicial de ambas etapas')+' ÷ ('+fmt(dailyGoal)+' × '+workdays+' días laborables), redondeada hacia arriba. Adicional: requeridos menos registrados (+ faltantes, - excedentes). Total: solo faltantes, sin descontar excedentes.'
  : 'Sin días laborables registrados: validar plantilla. Adicional total: suma de brechas positivas por tienda.';
 return {rows,total:totalRow(rows),note,staffingThreshold,staffingColumns:2};
}
window.OR448_BUILD_SUMMARY=buildSummary;
window.OR448_BUILD_ROWS=(data,digital,request)=>buildSummary(data,digital,request).rows;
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
function renderTable({rows,total}){
 const card=node('div','or448-table-card'),scroll=node('div','or448-scroll'),table=node('table','or448-table'),thead=node('thead'),head=node('tr');
 // V451: nunca convertir nodos HTML a cadena: el navegador mostraba
 // literalmente "[object HTMLSpanElement]" en las columnas del resumen.
 const textCell=text=>{const td=document.createElement('td');td.textContent=String(text??'');return td;};
 const metricCell=(number,productivity=false)=>{
   const td=document.createElement('td');
   td.appendChild(metric(number,productivity));
   return td;
 };
 ['#','Tienda','Score %','Colabs. con productividad','Colabs. adicionales','Total ingresado (pzas.)','Pendiente por ubicar','Pzas prom. x Colaborador','% Productividad vs Meta','Acond.','Ubicado','Recorridos','Diagnóstico plantilla']
 .forEach(t=>head.append(node('th','',t)));
 thead.append(head);table.append(thead);
 const body=node('tbody'),rendered=[];
 function storeLine(r,rank){
  const tr=node('tr');
  tr.append(textCell(rank),textCell(r.store),metricCell(r.score),
    metricCell(r.collaborators,true),textCell(r.additionalCollaborators==null?'—':r.additionalCollaborators>0?'+'+fmt(r.additionalCollaborators):fmt(r.additionalCollaborators)),metricCell(r.ingresosPieces,true),metricCell(r.pendingUbicar,true),metricCell(r.average,true),
    (()=>{const td=document.createElement('td');td.append(productivityGoalMetric(r.productivityPct));return td;})(),
    (()=>{const td=document.createElement('td');td.append(piecesAndPercent(r.acondPieces,r.acond));return td;})(),
    (()=>{const td=document.createElement('td');td.append(piecesAndPercent(r.ubicadoPieces,r.ubicado));return td;})(),
    (()=>{const td=document.createElement('td');td.append(piecesAndPercent(r.recorridosPieces,r.recorridos));return td;})(),textCell(r.staffingDiagnosis));
  if(r.staffingDetail)tr.cells[4].title=r.staffingDetail;
  tr.cells[5].title='Ingresos nuevos: '+fmt(r.ingresosPieces)+'; carga inicial para acondicionar: '+fmt(r.totalPieces??rows.reduce((n,x)=>n+x.totalPieces,0))+'; para ubicar: '+fmt(r.locationBase??rows.reduce((n,x)=>n+x.locationBase,0));
  if(r.additionalCollaborators>0)tr.cells[4].classList.add('or448-staffing-positive');
  return tr;
 }
 rows.forEach((r,i)=>{
  const tr=storeLine(r,'#'+(i+1));
  if(i>=10)tr.hidden=true;
  rendered.push(tr);body.append(tr);
 });
 if(!rows.length){const tr=node('tr'),td=node('td','', 'Sin tiendas disponibles para el filtro seleccionado');td.colSpan=13;tr.append(td);body.append(tr);}
 table.append(body);
 if(total)table.createTFoot().append(storeLine(total,''));
 scroll.append(table);card.append(scroll);return {card,rendered};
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
const shortMonth=m=>{const match=String(m).match(/^(\d{4})-(0[1-9]|1[0-2])$/);return match?['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre'][Number(match[2])-1]+' '+match[1].slice(-2):String(m);};
function monthLabel(value){return shortMonth(value);}
function addPeriodStyles(){
 if(query('#or448-period-styles'))return;
 const style=node('style');style.id='or448-period-styles';
 style.textContent=`
 #page-operativo .or448-period-tools{margin-top:12px;padding:11px;background:#fff;border:1px solid #d5e4f6;border-radius:10px}
 #page-operativo .or448-period-controls{display:flex;gap:9px;align-items:end;flex-wrap:wrap}
 #page-operativo .or448-period-controls label{display:flex;flex-direction:column;gap:4px;font-size:10px;font-weight:800;color:#23466f}
 #page-operativo .or448-period-controls input{padding:7px 8px;border:1px solid #bdcde0;border-radius:7px;color:#173b70;background:#fff}
 #page-operativo .or448-period-controls button{padding:8px 11px;border:1px solid #b7cdeb;border-radius:7px;background:#eaf2ff;color:#104b83;font-weight:800;cursor:pointer}
 #page-operativo .or448-period-controls button.primary{background:#1769e8;color:white;border-color:#1769e8}
 #page-operativo .or448-period-status{font-size:11px;color:#5b6f88;margin:8px 0}
 #page-operativo .or448-month-block{margin-top:12px}
 #page-operativo .or448-month-block h4{margin:0 0 6px;color:#123b73;font-size:14px;text-transform:capitalize}
 #page-operativo .or448-month-block .or448-table{min-width:1120px}
 #page-operativo .or448-annual-wrap{overflow:auto;border:1px solid #d5e4f6;border-radius:9px;background:#fff}
 #page-operativo .or448-annual-table{border-collapse:separate;border-spacing:0;min-width:max-content;width:100%;font-variant-numeric:tabular-nums}
 #page-operativo .or448-annual-table th{background:#154a7f;color:white;padding:8px 7px;font-size:10px;text-align:center;white-space:nowrap}
 #page-operativo .or448-annual-table td{padding:6px 7px;border-bottom:1px solid #e3ebf5;text-align:center;font-size:10px;white-space:nowrap}
 #page-operativo .or448-annual-table tbody tr:nth-child(even){background:#eaf2fc}
 #page-operativo .or448-annual-table td:nth-child(2){text-align:left;font-weight:800}
 #page-operativo .or448-annual-table .or448-meter{min-width:64px}
 #page-operativo .or448-month-block .or448-table-card{width:100%;min-width:0}
 #page-operativo .or448-month-block .or448-scroll{overflow-x:hidden}
 #page-operativo .or448-month-block .or448-table{width:100%!important;min-width:0!important;table-layout:fixed!important}
 #page-operativo .or448-month-block .or448-table th,#page-operativo .or448-month-block .or448-table td{padding:3px 2px!important;font-size:9px!important;line-height:1.05!important;white-space:normal!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(1){width:3%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(2){width:12%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(3){width:7%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(4){width:8%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(5){width:8%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(6){width:8%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(7){width:9%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(8){width:9%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(9){width:12%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(10){width:12%!important}
 #page-operativo .or448-month-block .or448-table th:nth-child(11){width:12%!important}
 #page-operativo .or448-month-block .or448-table .or448-meter{padding:2px!important;font-size:9px!important}
 #page-operativo .or448-month-block .or448-table .or448-pct.good{color:#007348;font-weight:800}
 #page-operativo .or448-month-block .or448-table .or448-pct.medium{color:#925700;font-weight:800}
 #page-operativo .or448-month-block .or448-table .or448-pct.low{color:#b9192d;font-weight:800}
 `;
 document.head.append(style);
}
function annualPeriodTable(payload){
 const months=payload.months||[],stores=payload.stores||[];
 const wrap=node('div','or448-annual-wrap'),table=node('table','or448-annual-table cm-annual-month-blocks'),thead=node('thead');
 const top=node('tr'),sub=node('tr');
 const addHead=(tr,label,span=1,cls='')=>{const th=node('th',cls,label);if(span>1)th.colSpan=span;tr.append(th);return th;};
 const tone=i=>i%2===0?'cm-month-a':'cm-month-b';
 addHead(top,'#',1,'cm-annual-id');addHead(top,'Tienda',1,'cm-annual-id cm-store-end');
 months.forEach((m,i)=>addHead(top,monthLabel(m),4,tone(i)+' cm-month-end'));
 addHead(top,'Totales',4,'cm-month-total cm-month-end');addHead(top,'Score %',1,'cm-annual-id');
 for(let i=0;i<months.length+1;i++)['Ingresos (pzas.)','Acond. (pzas.)','Ubicado (pzas.)','Recorridos (#)'].forEach((label,j)=>addHead(sub,label,1,(i===months.length?'cm-month-total':tone(i))+(j===3?' cm-month-end':'')));
 top.children[0].rowSpan=2;top.children[1].rowSpan=2;top.lastChild.rowSpan=2;
 thead.append(top,sub);table.append(thead);
 const body=node('tbody');
 const cellNum=(tr,v,cls='')=>tr.append(node('td',cls,v==null?'—':fmt(v)));
 const cellScore=(tr,v)=>{const td=node('td');td.append(metric(v));tr.append(td);};
 stores.forEach((r,i)=>{
  const tr=node('tr');tr.append(node('td','cm-rank',String(i+1)),node('td','cm-store cm-store-end',r.store));
  for(const m of months){
   const v=r.months?.[m];
   cellNum(tr,v?v.ingresos_pieces:null);
   cellNum(tr,v?v.acond_pieces:null);
   cellNum(tr,v?v.ubicado_pieces:null);
   cellNum(tr,v?v.recorridos_pieces:null,'cm-month-end');
  }
  cellNum(tr,r.ingresos_pieces,'cm-total-value');cellNum(tr,r.acond_pieces,'cm-total-value');cellNum(tr,r.ubicado_pieces,'cm-total-value');cellNum(tr,r.recorridos_pieces,'cm-total-value cm-month-end');
  cellScore(tr,r.score);
  body.append(tr);
 });
 if(!stores.length){const tr=node('tr'),td=node('td','','Sin tiendas en el periodo seleccionado');td.colSpan=2+months.length*4+5;tr.append(td);body.append(tr);}
 table.append(body);wrap.append(table);return wrap;
}
async function renderPeriodTools(el,request){
 addPeriodStyles();
 const section=node('section','or448-period-tools');
 const heading=node('h3','','Consulta por periodo mensual');
 heading.style.cssText='margin:0 0 8px;font-size:15px;color:#123b73';
 const controls=node('div','or448-period-controls');
 const current=/^\d{4}-\d{2}$/.test(String(request.period_value||''))?request.period_value:new Date().toISOString().slice(0,7);
 const startLabel=node('label','','Mes inicial'),endLabel=node('label','','Mes final');
 const start=node('input'),end=node('input');start.type=end.type='month';start.value=current;end.value=current;
 startLabel.append(start);endLabel.append(end);
 const consult=node('button','primary','Consultar meses'),download=node('button','','Descargar PDF anual'),downloadPdf=node('button','','Descargar PDF mensual');
 const status=node('div','or448-period-status','Selecciona el rango de meses para ver una tabla por cada mes y el consolidado anual.');
 const results=node('div','or448-period-results');
 controls.append(startLabel,endLabel,consult,download,downloadPdf);
 section.append(heading,controls,status,results);el.append(section);
 let running=false,lastPayload=null,lastPdfPayload=[];
 const getUrl=(path,a,b,store)=>path+'?start_month='+encodeURIComponent(a)+'&end_month='+encodeURIComponent(b)+'&store='+encodeURIComponent(store||'Compañía');
 async function load(){
  if(running)return;
  if(!/^\d{4}-\d{2}$/.test(start.value)||!/^\d{4}-\d{2}$/.test(end.value)||start.value>end.value){status.textContent='Selecciona un rango válido: el mes inicial no puede ser posterior al final.';return;}
  running=true;consult.disabled=true;download.disabled=true;downloadPdf.disabled=true;consult.textContent='Consultando...';lastPdfPayload=[];status.textContent='Consultando los meses seleccionados. Esto puede tardar unos momentos.';results.replaceChildren();
  try{
   const store=request.store||'Compañía';
   const response=await fetch(getUrl('/api/operations/monthly-period',start.value,end.value,store),{credentials:'same-origin'});
   if(!response.ok){let msg='No fue posible consultar el periodo (HTTP '+response.status+').';try{const x=await response.json();msg=x.detail||msg}catch(_){}throw new Error(msg);}
   const payload=await response.json();lastPayload=payload;
   for(const item of payload.month_data||[]){
    const block=node('section','or448-month-block');
    const monthHeading=node('h4','',monthLabel(item.month));block.append(monthHeading);
    let digital=null;
    try{
     const q=new URLSearchParams({period_type:'month',period_value:item.month,store});
     const dr=await fetch('/api/cm-productivity/report?'+q.toString(),{credentials:'same-origin'});
     if(dr.ok)digital=await dr.json();
    }catch(e){console.warn('[V448] Captura digital mensual:',e);}
    const req={period_type:'month',period_value:item.month,store};
    const summary=buildSummary(item.report||{stores:item.rows||[]},digital,req);
    const {rows,note}=summary;
    if(summary.total)monthHeading.textContent=monthLabel(item.month)+' · Total ingresado: '+fmt(summary.total.ingresosPieces)+' pzas.';
    lastPdfPayload.push({month:item.month,...summary});
    const result=renderTable(summary);block.append(result.card,node('p','or448-footer',note));
    if(rows.length>10){
     const more=node('button','or448-more','Ver las '+rows.length+' tiendas');more.type='button';let open=false;
     more.addEventListener('click',()=>{open=!open;result.rendered.forEach((tr,i)=>tr.hidden=!open&&i>=10);more.textContent=open?'Ver primeras 10 tiendas':'Ver las '+rows.length+' tiendas';});
     block.append(more);
    }
    results.append(block);
   }
   const annual=node('section','or448-month-block');
   annual.append(node('h4','','Consolidado anual del periodo'),annualPeriodTable(payload));
   results.append(annual);
   status.textContent='Periodo consultado: '+monthLabel(start.value)+' a '+monthLabel(end.value)+'. Cada mes conserva su propia información; el consolidado calcula los totales sobre los meses seleccionados.';
   download.disabled=false;downloadPdf.disabled=false;
  }catch(e){status.textContent=e.message||'Error al consultar el periodo.';}
  finally{running=false;consult.disabled=false;consult.textContent='Consultar meses';}
 }
 consult.addEventListener('click',load);
 downloadPdf.addEventListener('click',async()=>{
  if(!lastPdfPayload.length)return;
  downloadPdf.disabled=true;downloadPdf.textContent='Generando PDF...';
  try{
   const response=await fetch('/api/operations/monthly-period.pdf',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({months:lastPdfPayload,store:request.store||'Compañía'})});
   if(!response.ok){let msg='No se pudo generar el PDF (HTTP '+response.status+').';try{const x=await response.json();msg=x.detail||msg}catch(_){}throw new Error(msg);}
   const blob=await response.blob(),objectUrl=URL.createObjectURL(blob),a=node('a');
   a.href=objectUrl;a.download='Resumen_tiendas_'+start.value+'_a_'+end.value+'.pdf';document.body.append(a);a.click();a.remove();URL.revokeObjectURL(objectUrl);
  }catch(e){status.textContent=e.message||'No se pudo descargar el PDF.';}
  finally{downloadPdf.disabled=false;downloadPdf.textContent='Descargar PDF mensual';}
 });
 download.addEventListener('click',async()=>{
  if(!lastPayload)return;
  const store=request.store||'Compañía',url=getUrl('/api/operations/annual-period.pdf',lastPayload.months[0],lastPayload.months.at(-1),lastPayload.store||store);
  download.disabled=true;download.textContent='Generando...';
  try{
   const res=await fetch(url,{credentials:'same-origin'});if(!res.ok)throw new Error('No se pudo generar el PDF anual (HTTP '+res.status+').');
   const blob=await res.blob(),objectUrl=URL.createObjectURL(blob),a=node('a');
   a.href=objectUrl;a.download='Reporte_anual_'+lastPayload.months[0]+'_a_'+lastPayload.months.at(-1)+'.pdf';document.body.append(a);a.click();a.remove();URL.revokeObjectURL(objectUrl);
  }catch(e){status.textContent=e.message||'No se pudo descargar el reporte.';}
  finally{download.disabled=false;download.textContent='Descargar PDF anual';}
 });
}
function paint(el,data,digital,message){
 if(!el.isConnected)return;
 const summary=buildSummary(data,digital),{rows,note}=summary;el.replaceChildren();
 const heading=node('div','or448-heading'),copy=node('div'),legend=node('div','or448-legend');
 copy.append(node('h3','', '▥ Resumen por tiendas · indicadores'),
  node('p','',note));
 [['good','≥ 80%'],['medium','60–79.9%'],['low','< 60%']].forEach(([key,label])=>{
  const item=node('span');item.append(node('i','or448-dot '+key),document.createTextNode(label));legend.append(item);
 });
 heading.append(copy,legend);el.append(heading);
 const grid=node('div','or448-grid'),result=renderTable(summary);
 grid.append(result.card,readout(rows));el.append(grid);
 const foot=node('div','or448-footer');
 foot.append(node('span','',message||'El promedio y la productividad se calculan con las piezas registradas por colaborador. El score promedia los tres indicadores de operación con un máximo de 100% por indicador.'));
 if(rows.length>10){
  const more=node('button','or448-more','Ver las '+rows.length+' tiendas');more.type='button';let opened=false;
  more.addEventListener('click',()=>{
   opened=!opened;result.rendered.forEach((r,i)=>r.hidden=!opened&&i>=10);
   more.textContent=opened?'Ver primeras 10 tiendas':'Ver las '+rows.length+' tiendas';
  });foot.append(more);
 }
 el.append(foot);
 // Los reportes por rango se gestionan exclusivamente desde cm_monthly_range_v1.js.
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
