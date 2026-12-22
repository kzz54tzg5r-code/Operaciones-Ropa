/* V503 — keep the original report table (no compact cards, no copied data). */
(() => {
 'use strict';
 const doc=document, media=matchMedia('(max-width:900px)'), states=new WeakMap();
 const root=()=>doc.getElementById('page-operativo');
 const wrappers='.or448-scroll,.cm-range-table-wrap,.tablewrap,.or356-scroll,.or448-annual-wrap';
 const make=(tag,cls,text)=>{const e=doc.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;};
 const originalWidth=(columns,ranked)=>Math.max(760,columns*86+(ranked?30:0));
 const clean=s=>String(s||'').trim().toLowerCase();
 function dimensions(state){
   if(!media.matches||!state.wrap.isConnected)return;
   const {table,wrap}=state;
   const width=table.offsetWidth, height=table.offsetHeight, available=wrap.clientWidth;
   if(!width||!height||!available)return;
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
   if(!wrap?.matches(wrappers)||table.querySelector('input,select,textarea,button,[contenteditable="true"]'))return;
   const headers=Array.from(table.tHead?.rows[table.tHead.rows.length-1]?.cells||[]);
   if(headers.length<7)return;
   const ranked=/tienda|sucursal/.test(clean(headers[1]?.textContent));
   let state=states.get(table);
   if(state){dimensions(state);return;}
   if(wrap.querySelectorAll(':scope > table').length!==1)return;
   wrap.classList.add('or503-sheet');table.classList.toggle('or503-ranked',ranked);
   wrap.style.setProperty('--or503-table-width',originalWidth(headers.length,ranked)+'px');
   const tools=make('div','or503-sheet-tools');
   tools.setAttribute('role','group');tools.setAttribute('aria-label','Tamaño de visualización de la tabla');
   const fit=make('button','','Ajustar al ancho'),actual=make('button','','Tamaño original');
   fit.type=actual.type='button';
   const hint=make('p','or503-hint');
   tools.append(fit,actual,hint);wrap.before(tools);
   state={table,wrap,tools,scale:null,fitHeight:null,mode:'fit'};states.set(table,state);
   function mode(value){
     state.mode=value;
     wrap.dataset.or503Mode=value;
     fit.setAttribute('aria-pressed',String(value==='fit'));actual.setAttribute('aria-pressed',String(value==='original'));
     hint.textContent=value==='fit'?'Tabla completa. Pulsa Tamaño original para leer cada columna.':'Desliza hacia los lados para consultar todas las columnas.';
     if(value==='fit')wrap.scrollLeft=0;
     dimensions(state);
   }
   fit.onclick=()=>mode('fit');actual.onclick=()=>mode('original');
   if(typeof ResizeObserver==='function'){
     const ro=new ResizeObserver(()=>{if(!wrap.isConnected){ro.disconnect();return;}dimensions(state);});
     ro.observe(table);ro.observe(wrap);state.observer=ro;
   }
   mode('fit');
 }
 let frame=0;
 function scan(){
   if(frame||!media.matches)return;
   frame=requestAnimationFrame(()=>{frame=0;const r=root();if(r)r.querySelectorAll('table').forEach(register);});
 }
 function init(){
   const r=root();if(!r)return;
   new MutationObserver(records=>{
     if(media.matches&&records.some(record=>!(record.target.nodeType===1?record.target:record.target.parentElement)?.closest('.or503-sheet-tools')))scan();
   }).observe(r,{childList:true,subtree:true,characterData:true});
   if(media.addEventListener)media.addEventListener('change',scan);else media.addListener(scan);
   window.addEventListener('resize',scan,{passive:true});window.addEventListener('pageshow',scan);scan();
 }
 if(doc.readyState==='loading')doc.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();
