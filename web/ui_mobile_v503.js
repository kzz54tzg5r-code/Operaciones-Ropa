/* V509 — retain the source report and offer a full-width, readable metrics view on phones. */
(() => {
 'use strict';
 const doc=document, media=matchMedia('(max-width:1024px)'), phone=matchMedia('(max-width:600px)'), states=new WeakMap(), byWrap=new WeakMap();
 const root=()=>doc.getElementById('appView')||doc.querySelector('body.or-ui-commercial main');
 const wrappers='.or448-scroll,.cm-range-table-wrap,.tablewrap,.or356-scroll,.or448-annual-wrap,.scroll';
 const make=(tag,cls,text)=>{const e=doc.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;};
 // A native modal gives the report the entire available screen without moving its
 // original DOM (filters, sorting, export, and other report widgets stay intact).
 let activeDialog=null;
 function openFullReport(state){
   if(activeDialog?.open){activeDialog.close();return;}
   const {table,ranked}=state;
   if(!table.isConnected)return;
   const dialog=make('dialog','or510-report-dialog');
   dialog.setAttribute('aria-label','Reporte en pantalla completa');
   dialog.setAttribute('data-html2canvas-ignore','true');
   const head=make('header','or510-report-header'),title=make('div','or510-report-title');
   const columns=[...table.tHead.rows[table.tHead.rows.length-1].cells], rows=sourceRows(table);
   title.append(make('strong','','Reporte completo'),make('small','',rows.length+' registros · '+columns.length+' columnas'));
   const close=make('button','or510-close','×');close.type='button';close.setAttribute('aria-label','Cerrar pantalla completa');
   head.append(title,close);
   const controls=make('div','or510-report-controls');
   const original=make('button','','Leer'),fit=make('button','','Ver todo'),blocks=make('button','or510-dialog-blocks','Por indicadores');
   const status=make('span','or510-status','');
   original.type=fit.type=blocks.type='button';if(state.reader)controls.append(blocks);controls.append(original,fit,status);
   const viewport=make('div','or510-report-viewport'),sheet=make('div','or510-report-sheet');
   const clone=table.cloneNode(true);clone.className='or510-report-table'+(ranked?' or510-ranked':'');
   clone.removeAttribute('id');clone.querySelectorAll('[id]').forEach(e=>e.removeAttribute('id'));
   clone.querySelectorAll('*').forEach(e=>{for(const name of e.getAttributeNames())if(/^on/i.test(name)||name==='tabindex')e.removeAttribute(name);});
   clone.querySelectorAll('a[href]').forEach(e=>e.replaceWith(doc.createTextNode(e.textContent)));
   clone.querySelectorAll('colgroup').forEach(e=>e.remove());
   const colgroup=make('colgroup');
   columns.forEach(c=>{const col=make('col');col.style.width=c.offsetWidth+'px';colgroup.append(col);});
   clone.insertBefore(colgroup,clone.tHead||clone.firstChild);
   const naturalWidth=table.offsetWidth;
   if(ranked)dialog.style.setProperty('--or510-rank-width',columns[0].offsetWidth+'px');
   clone.style.cssText='width:'+naturalWidth+'px!important; min-width:'+naturalWidth+'px!important; table-layout:fixed!important;';
   [...clone.rows].forEach((r,i)=>{const style=getComputedStyle(table.rows[i]);if(style.display==='none')r.style.setProperty('display','none','important');if(style.visibility==='hidden')r.style.visibility='hidden';});
   const cells=[...table.rows].flatMap(r=>[...r.cells]),copy=[...clone.rows].flatMap(r=>[...r.cells]);
   // Preserve semaphores and colored totals, not event handlers or data mutations.
   copy.forEach((c,i)=>{
     const src=cells[i];if(!src)return;
     const computed=getComputedStyle(src);
     if(computed.display==='none')c.style.setProperty('display','none','important');
     if(computed.visibility==='hidden')c.style.visibility='hidden';
     if(computed.backgroundColor!=='rgba(0, 0, 0, 0)'&&computed.backgroundColor!=='transparent')c.style.backgroundColor=computed.backgroundColor;
     c.style.color=computed.color;
     if(c.style.position)c.style.removeProperty('position');
   });
   sheet.append(clone);viewport.append(sheet);
   const reader=state.reader?make('div','or509-reader'):null;
   if(reader)viewport.append(reader);
   const readState=reader?{...state,reader,mode:'blocks',signature:null,group:state.group,modeSwitch:()=>mode('read')}:null;
   dialog.append(head,controls,viewport);
   doc.body.append(dialog);activeDialog=dialog;
   let current='fit';
   const resize=()=>{
     if(current==='blocks'&&!phone.matches){mode('read');return;}
     const scale=current==='fit'?Math.min(1,viewport.clientWidth/naturalWidth,Math.max(1,viewport.clientHeight-2)/Math.max(1,clone.offsetHeight)):1;
     sheet.style.setProperty('--or510-center',Math.max(0,(viewport.clientWidth-naturalWidth*scale)/2)+'px');
     sheet.style.setProperty('--or510-scale',String(scale));
     sheet.style.setProperty('--or510-height',Math.ceil(clone.offsetHeight*scale+2)+'px');
   };
   const mode=value=>{
     current=value;dialog.dataset.or510Mode=current;
     fit.setAttribute('aria-pressed',String(current==='fit'));original.setAttribute('aria-pressed',String(current==='read'));blocks.setAttribute('aria-pressed',String(current==='blocks'));
     if(reader)reader.classList.toggle('or509-visible',current==='blocks');
     status.textContent=current==='fit'?'Todas las columnas':current==='read'?'Desliza para leer':'';
     viewport.scrollLeft=0;viewport.scrollTop=0;resize();
     if(current==='blocks'&&readState)reading(readState,true);
   };
   original.onclick=()=>mode('read');fit.onclick=()=>mode('fit');blocks.onclick=()=>mode('blocks');close.onclick=()=>dialog.close();
   const observer=typeof ResizeObserver==='function'?new ResizeObserver(resize):null;
   dialog.addEventListener('close',()=>{observer?.disconnect();dialog.remove();if(activeDialog===dialog)activeDialog=null;state.focusButton?.focus();},{once:true});
   if(typeof dialog.showModal!=='function'){dialog.remove();activeDialog=null;return;}
   dialog.showModal();observer?.observe(viewport);mode('fit');
 }
 const originalWidth=(columns,ranked)=>Math.max(760,columns*86+(ranked?30:0));
 const clean=s=>String(s||'').trim().toLowerCase();
 const label=c=>(c?.innerText||c?.textContent||'').replace(/\s+/g,' ').trim();
 const sourceRows=t=>[...Array.from(t.tBodies).flatMap(b=>Array.from(b.rows)),...Array.from(t.tFoot?.rows||[])].filter(r=>{const style=getComputedStyle(r);return style.display!=='none'&&style.visibility!=='hidden';});
 const rankedHeader=headers=>/tienda|sucursal/.test(clean(headers[1]?.textContent))&&/rank|posici[oó]n|^#$/i.test(clean(headers[0]?.textContent));
 const logicalCells=r=>Array.from(r.cells).flatMap(c=>Array(c.colSpan||1).fill(c));
 function canRead(table,headers,rows=sourceRows(table)){
   const ranked=rankedHeader(headers);
   return headers.every(c=>c.colSpan===1&&c.rowSpan===1&&getComputedStyle(c).display!=='none'&&getComputedStyle(c).visibility!=='hidden')&&rows.length>0&&
     rows.every(r=>logicalCells(r).length===headers.length&&[...r.cells].every((c,i)=>c.rowSpan===1&&(c.colSpan===1||(ranked&&i===0&&c.colSpan===2))))&&
     !table.querySelector('a[href],[role="button"],[onclick],[tabindex="0"],img,canvas,svg');
 }
 // Render only the selected columns from the original read-only report; never change
 // the original table, its sort order, filters, export DOM or backend data.
 function reading(state,force=false){
   if(state.mode!=='blocks'||!phone.matches||!state.reader||(!force&&!state.dirty))return;
   state.dirty=false;
   const {table,reader,ranked}=state;
   const headers=[...table.tHead.rows[table.tHead.rows.length-1].cells],rows=sourceRows(table);
   if(!canRead(table,headers,rows)){state.modeSwitch('original');return;}
   const first=ranked?2:1, count=2;
   const groups=Math.ceil((headers.length-first)/count);
   state.group=Math.min(state.group||0,groups-1);
   const start=first+state.group*count,end=Math.min(start+count,headers.length);
   const selected=Array.from({length:end-start},(_,i)=>start+i);
   const indexes=[...Array.from({length:first},(_,i)=>i),...selected];
   const signature=state.group+'|'+headers.map(c=>c.textContent).join('|')+'|'+rows.map(row=>{const cells=logicalCells(row);return indexes.map(i=>cells[i].innerHTML).join('|');}).join('~');
   if(!force&&signature===state.signature)return;
   state.signature=signature;
   const controls=make('div','or509-group-controls');
   const prev=make('button','','‹'),next=make('button','','›'), select=make('select');
   prev.type=next.type='button';prev.setAttribute('aria-label','Indicadores anteriores');next.setAttribute('aria-label','Indicadores siguientes');
   prev.disabled=state.group===0;next.disabled=state.group===groups-1;
   select.setAttribute('aria-label','Bloque de indicadores');
   for(let i=0;i<groups;i++){
     const option=make('option','',(i+1)+'/'+groups+' · '+headers.slice(first+i*count,first+(i+1)*count).map(label).join(' / '));
     option.value=String(i);option.selected=i===state.group;select.append(option);
   }
   const go=i=>{state.group=i;reading(state,true);};
   prev.onclick=()=>go(state.group-1);next.onclick=()=>go(state.group+1);select.onchange=()=>go(Number(select.value));
   controls.append(prev,select,next);
   const grid=make('div','or509-reader-grid');grid.setAttribute('role','table');grid.setAttribute('aria-label','Reporte por indicadores, '+rows.length+' filas');
   grid.style.setProperty('--or509-metrics',String(selected.length));
   function row(cells,isHead=false,total=false){
     const line=make('div','or509-reader-row'+(isHead?' or509-reader-head':'')+(total?' or509-reader-total':''));
     line.setAttribute('role','row');
     const key=make('div','or509-reader-key',ranked&&!isHead&&cells[0]!==cells[1]?label(cells[0])+' · '+label(cells[1]):label(cells[ranked?1:0]));
     key.setAttribute('role',isHead?'columnheader':'rowheader');line.append(key);
     selected.forEach(i=>{
       const cell=make('div','or509-reader-value',label(cells[i]));cell.setAttribute('role',isHead?'columnheader':'cell');
       if(!isHead){
         const source=cells[i], content=source.querySelector('b,strong,span')||source;
         const style=getComputedStyle(content), bg=getComputedStyle(source).backgroundColor;
         cell.style.color=style.color;
         if(bg!=='rgba(0, 0, 0, 0)'&&bg!=='transparent')cell.style.backgroundColor=bg;
       }
       line.append(cell);
     });
     return line;
   }
   grid.append(row(headers,true));
   rows.forEach(r=>grid.append(row(logicalCells(r),false,r.parentElement.tagName==='TFOOT')));
   reader.replaceChildren(controls,grid);
 }
 const filterDisplays=new WeakMap();
 function syncFilterCollapse(bar){
   const grid=bar?.querySelector(':scope > .or-report-filter-grid');
   if(!grid)return;
   if(phone.matches&&bar.classList.contains('or509-collapsed')){
     if(!filterDisplays.has(grid))filterDisplays.set(grid,[grid.style.getPropertyValue('display'),grid.style.getPropertyPriority('display')]);
     if(grid.style.getPropertyValue('display')!=='none'||grid.style.getPropertyPriority('display')!=='important')grid.style.setProperty('display','none','important');
   }else if(filterDisplays.has(grid)){
     const [value,priority]=filterDisplays.get(grid);filterDisplays.delete(grid);
     if(value)grid.style.setProperty('display',value,priority);else grid.style.removeProperty('display');
   }
 }
 function installFilters(){
   const bar=doc.getElementById('operativoPeriodBar'), brand=bar?.querySelector('.or-report-filter-brand');
   if(!bar||!brand)return;
   syncFilterCollapse(bar);
   const summaryText=()=>{
     const shop=doc.getElementById('operStoreSelect'),period=doc.getElementById('operPeriodSelect');
     const direct=[period,shop].map(e=>label(e?.selectedOptions?.[0])).filter(Boolean).join(' · ');
     const dates=['operStartDate','operEndDate'].map(id=>doc.getElementById(id)).filter(e=>e?.value&&e.offsetWidth).map(e=>e.value).join(' a ');
     return [direct,dates].filter(Boolean).join(' · ')||'Selecciona el periodo';
   };
   let summary=bar.querySelector('.or510-filter-summary');
   if(summary){const text=summaryText();if(summary.textContent!==text)summary.textContent=text;return;}
   const strip=make('div','or510-filter-strip'),caption=make('div','or510-filter-caption');
   summary=make('small','or510-filter-summary',summaryText());
   caption.append(make('strong','','Filtros del reporte'),summary);
   const toggle=make('button','or509-filter-toggle','Ocultar filtros');
   toggle.type='button';toggle.setAttribute('aria-expanded','true');
   toggle.onclick=()=>{const collapsed=bar.classList.toggle('or509-collapsed');toggle.textContent=collapsed?'Mostrar filtros':'Ocultar filtros';toggle.setAttribute('aria-expanded',String(!collapsed));syncFilterCollapse(bar);};
   strip.append(caption,toggle);bar.prepend(strip);
   const grid=bar.querySelector(':scope > .or-report-filter-grid');
   if(grid)new MutationObserver(()=>syncFilterCollapse(bar)).observe(grid,{attributes:true,attributeFilter:['style']});
 }

 function dimensions(state){
   if(!media.matches||!state.wrap.isConnected)return;
   const {table,wrap}=state;
   const width=table.offsetWidth, height=table.offsetHeight, available=wrap.clientWidth;
   if(!width||!height||!available)return;
   if(table.classList.contains('or503-ranked')){
     const nameRow=table.tHead?.rows[table.tHead.rows.length-1];
     if(nameRow?.cells[0]){const rankWidth=nameRow.cells[0].offsetWidth+'px';if(state.rankWidth!==rankWidth){state.rankWidth=rankWidth;wrap.style.setProperty('--or503-rank-width',rankWidth);}}
   }
   const scale=Math.min(1,available/width);
   const fitHeight=Math.ceil(height*scale+3)+'px';
   if(state.scale!==scale||state.fitHeight!==fitHeight){
     state.scale=scale;state.fitHeight=fitHeight;
     wrap.style.setProperty('--or503-scale',String(scale));
     wrap.style.setProperty('--or503-fit-height',fitHeight);
   }
   if(wrap.dataset.or503Ready!=='1')wrap.dataset.or503Ready='1';
 }
 function register(table){
   const wrap=table.parentElement;
   let state=states.get(table);
   if(state&&state.wrap===wrap){if(state.mode==='blocks'&&!phone.matches)state.modeSwitch('original');dimensions(state);reading(state);return;}
   if(!wrap?.matches(wrappers)||table.querySelector('input,select,textarea,button,[contenteditable="true"]'))return;
   const headers=Array.from(table.tHead?.rows[table.tHead.rows.length-1]?.cells||[]);
   if(headers.length<7)return;
   const ranked=rankedHeader(headers);
   if(wrap.querySelectorAll(':scope > table').length!==1)return;
   const previous=byWrap.get(wrap);
   if(previous&&previous.table!==table){previous.observer?.disconnect();previous.tools.remove();previous.reader?.remove();}
   if(wrap.previousElementSibling?.classList.contains('or503-sheet-tools'))wrap.previousElementSibling.remove();
   if(wrap.nextElementSibling?.classList.contains('or509-reader'))wrap.nextElementSibling.remove();
   wrap.classList.add('or503-sheet');table.classList.toggle('or503-ranked',ranked);
   wrap.style.setProperty('--or503-table-width',originalWidth(headers.length,ranked)+'px');
   const tools=make('div','or503-sheet-tools');tools.setAttribute('data-html2canvas-ignore','true');
   tools.setAttribute('role','group');tools.setAttribute('aria-label','Tamaño de visualización de la tabla');
   const fit=make('button','','Ajustar al ancho'),actual=make('button','','Tamaño original'),blocks=make('button','or509-block-mode','Por indicadores');
   const focusButton=make('button','or510-focus','⛶');focusButton.type='button';focusButton.setAttribute('aria-label','Pantalla completa');focusButton.title='Pantalla completa';
   fit.type=actual.type=blocks.type='button';
   const hint=make('p','or503-hint');
   const readable=canRead(table,headers);
   if(readable)tools.append(blocks);
   tools.append(fit,actual,focusButton,hint);wrap.before(tools);
   const reader=readable?make('div','or509-reader'):null;
   if(reader){reader.setAttribute('data-html2canvas-ignore','true');wrap.after(reader);}
   state={table,wrap,tools,reader,ranked,focusButton,dirty:true,scale:null,fitHeight:null,mode:'original',group:0};states.set(table,state);byWrap.set(wrap,state);
   function mode(value){
     if(value==='blocks'&&!reader)value='original';
     state.mode=value;
     wrap.dataset.or503Mode=value;
     fit.setAttribute('aria-pressed',String(value==='fit'));actual.setAttribute('aria-pressed',String(value==='original'));
     blocks.setAttribute('aria-pressed',String(value==='blocks'));
     if(reader)reader.classList.toggle('or509-visible',value==='blocks');
     hint.textContent=value==='fit'?'Vista completa de todas las columnas.':value==='blocks'?'Todos los registros · cambia de bloque para consultar cada indicador.':'Desliza hacia los lados para consultar todas las columnas.';
     if(value==='fit')wrap.scrollLeft=0;
     dimensions(state);reading(state,true);
   }
   state.modeSwitch=mode;blocks.onclick=()=>mode('blocks');
   fit.onclick=()=>mode('fit');actual.onclick=()=>mode('original');focusButton.onclick=()=>openFullReport(state);
   if(typeof ResizeObserver==='function'){
     const ro=new ResizeObserver(()=>{if(!wrap.isConnected){ro.disconnect();return;}dimensions(state);});
     ro.observe(table);ro.observe(wrap);state.observer=ro;
   }
   mode(phone.matches&&readable?'blocks':'original');
 }
 let frame=0;
 const generated='.or503-sheet-tools,.or509-reader,.or510-report-dialog,.or510-filter-strip';
 function scan(){
   if(frame||!media.matches)return;
   frame=requestAnimationFrame(()=>{frame=0;const r=root();if(r){installFilters();r.querySelectorAll('table').forEach(t=>{if(t.offsetWidth)register(t);});}});
 }
 function init(){
   const r=root();if(!r)return;
   new MutationObserver(records=>{
     if(!media.matches)return;
     let relevant=false;
     for(const rec of records){
       const node=rec.target.nodeType===1?rec.target:rec.target.parentElement;
       if(!node||node.closest(generated))continue;
       const table=node.closest('table');
       if(rec.type==='attributes'){
         // Row visibility changes (e.g. Ver las 17 tiendas) are real data-view changes.
         if(!table||!node.matches('tr,tbody,thead,td,th'))continue;
       }
       if(table){const state=states.get(table);if(state)state.dirty=true;relevant=true;continue;}
       if(rec.type==='childList'&&[...rec.addedNodes,...rec.removedNodes].some(n=>n.nodeType===1&&!n.closest?.(generated)&&(n.matches?.('table')||n.querySelector?.('table'))))relevant=true;
     }
     if(relevant)scan();
   }).observe(r,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['class','hidden','aria-hidden']});
   const changed=()=>{syncFilterCollapse(doc.getElementById('operativoPeriodBar'));scan();};
   if(media.addEventListener)media.addEventListener('change',changed);else media.addListener(changed);
   if(phone.addEventListener)phone.addEventListener('change',changed);else phone.addListener(changed);
   r.addEventListener('click',e=>{
     if(e.target.closest?.('#operativoNav,#analysisNav,#v200OperationTabs,[data-main],summary'))scan();
   },{passive:true});
   r.addEventListener('toggle',scan,true);
   r.addEventListener('change',e=>{if(e.target.closest?.('#operativoPeriodBar'))installFilters();},{passive:true});
   doc.addEventListener('report-tabs-visibility-changed',scan);window.addEventListener('resize',changed,{passive:true});window.addEventListener('pageshow',scan);scan();
 }
 if(doc.readyState==='loading')doc.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();
