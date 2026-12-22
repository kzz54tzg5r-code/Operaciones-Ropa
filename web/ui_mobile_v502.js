/* V502 - Mobile presentation only. Reads the real rendered report cells; never changes data, filters, calculations or PDF. */
(() => {
 'use strict';
 const doc=document, media=matchMedia('(max-width:900px)'), phone=matchMedia('(max-width:700px)');
 const make=(tag,cls,text)=>{const n=doc.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
 const clean=s=>String(s||'').replace(/\s+/g,' ').trim();
 const norm=s=>clean(s).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
 const text=el=>clean(el?.textContent);
 const color=(cell,score=false)=>{
   const n=cell?.querySelector('.good,.medium,.low,.unknown')||cell;
   for(const c of ['good','medium','low','unknown'])if(n?.classList.contains(c))return c;
   if(score){const val=text(cell).match(/^(-?\d+(?:[.,]\d+)?)\s*%$/);if(val){const p=Number(val[1].replace(',','.'));return p>=80?'good':p>=60?'medium':'low';}}
   return '';
 };
 const states=new WeakMap(), navStates=new WeakMap();
 const selectors='table.or448-table,table.cm-range-full-table,table.or-detail-daily-v439,table.or-detail-groups-v434,table.ops-zero-table';
 function getModel(table){
   const headers=Array.from(table.tHead?.rows[table.tHead.rows.length-1]?.cells||[]).map(text);
   if(headers.length<5||!norm(headers[1]).includes('tienda'))return null;
   const score=headers.findIndex(h=>norm(h).includes('score'));
   if(score<2)return null;
   const rows=Array.from(table.tBodies).flatMap(b=>Array.from(b.rows)).filter(r=>r.cells.length===headers.length);
   if(!rows.length)return null;
   const totals=Array.from(table.tFoot?.rows||[]).filter(r=>r.cells.length===headers.length);
   const body=[],foot=[...totals];
   rows.forEach(r=>{if(/^total\b/i.test(text(r.cells[0]))||/^total\b/i.test(text(r.cells[1])))foot.push(r);else body.push(r);});
   if(!body.length)return null;
   const metric=headers.findIndex((h,i)=>i>1&&i!==score&&/total.*ingres|ingresos nuevos/i.test(norm(h)));
   const fallback=headers.findIndex((h,i)=>i>1&&i!==score&&/^total\b/.test(norm(h)));
   return {headers,score,body,foot,metric:metric>=0?metric:fallback>=0?fallback:headers.findIndex((_,i)=>i>1&&i!==score)};
 }
 function createRow(row,model,metric,total=false){
   const {headers,score}=model,cells=Array.from(row.cells);
   const details=make('details','or502-store-row'+(total?' or502-total':''));
   const summary=make('summary','or502-store-summary');
   const name=make('span','or502-store-id');
   if(!total)name.append(make('span','or502-rank',text(cells[0])));
   name.append(make('span','or502-name',text(cells[1])||text(cells[0])||'Total'));
   const mv=make('span','or502-value '+color(cells[metric]),text(cells[metric])||'—');
   const sv=make('span','or502-score '+color(cells[score],true),text(cells[score])||'—');
   const arrow=make('span','or502-chevron','›');arrow.setAttribute('aria-hidden','true');
   summary.append(name,mv,sv,arrow);details.append(summary);
   const grid=make('dl','or502-metric-grid');
   headers.forEach((label,i)=>{
     if(i<2)return;
     const field=make('div','or502-metric');
     field.append(make('dt','',label),make('dd',color(cells[i],i===score),text(cells[i])||'—'));
     if(cells[i]?.title)field.append(make('small','or502-metric-note',cells[i].title));
     grid.append(field);
   });
   details.append(grid);
   return details;
 }
 function addNote(table){
   const summary=table.closest('.or448-summary');
   const p=summary?.querySelector('.or448-heading p');
   if(!p)return;
   let item=summary.querySelector('.or502-note');
   if(!item){item=make('details','or502-note');item.append(make('summary','','Cómo se calcula'),make('p'));p.after(item);p.classList.add('or502-note-source');}
   const t=text(p);if(item.lastChild.textContent!==t)item.lastChild.textContent=t;
 }
 function update(table){
   // Only pure, read-only reports whose headings and row cell counts match.
   const wrap=table.parentElement;
   if(!wrap||!wrap.matches('.or448-scroll,.cm-range-table-wrap,.tablewrap,.or356-scroll'))return;
   if(!media.matches)return;
   const model=getModel(table);if(!model)return;
   const signature=JSON.stringify([model.headers,...[...model.body,...model.foot].map(r=>Array.from(r.cells).map(c=>[text(c),c.className,color(c)]))]);
   const old=states.get(table);
   if(old?.signature===signature&&old.ui.isConnected)return;
   const mode=old?.mode||'compact', metric=old?.metric??model.metric;
   const openNames=new Set(old?Array.from(old.ui.querySelectorAll('details[open] .or502-name')).map(text):[]);
   old?.ui.remove();
   const ui=make('section','or502-table-ui');
   ui.setAttribute('aria-label','Consulta móvil por tienda');
   const toolbar=make('div','or502-table-toolbar');
   const modes=make('div','or502-modes');modes.setAttribute('role','group');modes.setAttribute('aria-label','Vista del reporte');
   const compact=make('button','','Por tienda'), complete=make('button','','Tabla completa');
   compact.type=complete.type='button';modes.append(compact,complete);
   const label=make('label','or502-metric-select'),lbl=make('span','','Comparar indicador'), select=make('select');select.setAttribute('aria-label','Indicador para comparar tiendas');
   model.headers.forEach((h,i)=>{if(i<2||i===model.score)return;const op=make('option','',h);op.value=String(i);select.append(op);});
   select.value=String(metric);if(select.selectedIndex<0)select.value=String(model.metric);
   label.append(lbl,select);toolbar.append(modes,label);
   const list=make('div','or502-store-list');const hint=make('p','or502-full-hint','Desliza la tabla hacia los lados para consultar todas las columnas.');
   ui.append(toolbar,list,hint);wrap.before(ui);wrap.classList.add('or502-source');
   const state={signature,ui,mode,metric:Number(select.value)};states.set(table,state);
   function paint(){
     const index=Number(select.value);state.metric=index;
     const head=make('div','or502-store-header');head.append(make('span','','Tienda'),make('span','',model.headers[index]),make('span','','Score'),make('span'));
     const frag=doc.createDocumentFragment();frag.append(head);
     for(const r of model.body){const row=createRow(r,model,index);if(openNames.has(text(row.querySelector('.or502-name'))))row.open=true;frag.append(row);}
     for(const r of model.foot){const row=createRow(r,model,index,true);if(openNames.has(text(row.querySelector('.or502-name'))))row.open=true;frag.append(row);}
     list.replaceChildren(frag);
   }
   function setMode(next){
     state.mode=next;ui.dataset.mode=next;wrap.dataset.or502Mode=next;
     compact.setAttribute('aria-pressed',String(next==='compact'));complete.setAttribute('aria-pressed',String(next==='full'));
     if(next==='full')requestAnimationFrame(()=>window.dispatchEvent(new Event('resize')));
     const summary=table.closest('.or448-summary');if(summary)summary.dataset.or502Mode=next;
   }
   compact.onclick=()=>setMode('compact');complete.onclick=()=>setMode('full');
   select.onchange=()=>{openNames.clear();list.querySelectorAll('details[open] .or502-name').forEach(e=>openNames.add(text(e)));paint();};
   paint();setMode(mode);addNote(table);
 }
 function updateNav(rail){
   if(!phone.matches)return;
   let state=navStates.get(rail);
   if(!state){
     const label=make('label','or502-nav-picker'),caption=make('span','','Pestaña'),select=make('select');
     select.setAttribute('aria-label','Seleccionar pestaña del módulo');label.append(caption,select);rail.before(label);
     state={label,select,signature:'',buttons:[]};navStates.set(rail,state);
     select.onchange=()=>{state.buttons[Number(select.value)]?.click();};
   }
   const buttons=Array.from(rail.children).filter(b=>b.tagName==='BUTTON'&&!b.hidden&&!b.classList.contains('hidden')&&b.getAttribute('aria-hidden')!=='true'&&getComputedStyle(b).display!=='none');
   const active=buttons.findIndex(b=>b.classList.contains('active')||b.getAttribute('aria-selected')==='true');
   const labels=buttons.map(b=>clean(b.querySelector('.rt-tab-label,.v203-tab-label,.or-tab-label')?.textContent||b.title||b.innerText||b.textContent));
   const sig=JSON.stringify([labels,active]);state.buttons=buttons;state.label.hidden=rail.hidden||rail.classList.contains('hidden')||getComputedStyle(rail).display==='none'||!buttons.length;
   if(sig===state.signature)return;state.signature=sig;
   state.select.replaceChildren(...labels.map((label,i)=>{const op=make('option','',label);op.value=String(i);return op;}));
   state.select.selectedIndex=active>=0?active:0;
 }
 let frame=0;
 function scan(){
   if(frame)return;frame=requestAnimationFrame(()=>{
     frame=0;if(!media.matches)return;
     doc.querySelectorAll('#page-operativo '+selectors.split(',').join(',#page-operativo ')+',#cmMonthlyRangeResult table.cm-range-full-table').forEach(update);
     doc.querySelectorAll('#operativoNav,#analysisNav,#v200OperationTabs').forEach(updateNav);
   });
 }
 function init(){
   const root=doc.getElementById('appView');
   if(!root)return;new MutationObserver(records=>{
     if(media.matches&&records.some(r=>!(r.target.nodeType===1?r.target:r.target.parentElement)?.closest('.or502-table-ui,.or502-nav-picker,.or502-note')))scan();
   }).observe(root,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['class','hidden','aria-selected','aria-hidden']});
   if(media.addEventListener){media.addEventListener('change',scan);phone.addEventListener('change',scan);}else{media.addListener(scan);phone.addListener(scan);}
   window.addEventListener('pageshow',scan);doc.addEventListener('report-tabs-visibility-changed',scan);scan();
 }
 if(doc.readyState==='loading')doc.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();
