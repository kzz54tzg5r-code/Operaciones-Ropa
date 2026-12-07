"""Preferencias de presentación local para el laboratorio.
No es control de acceso. No oculta datos de exportaciones ni cambia cálculos.
"""
import json
from html import escape
from fastapi.responses import HTMLResponse

SCRIPT=r"""<script>
(function(){
"use strict";
const KEY="ps-comercial-demo-vistas-v1";
function read(){try{let x=JSON.parse(localStorage.getItem(KEY)||"{}");return x&&typeof x==="object"&&!Array.isArray(x)?x:{};}catch(e){return {};}}
function save(x){localStorage.setItem(KEY,JSON.stringify(x));}
function normalize(x){return x.trim().replace(/\b20\d{2}\b/g,"AAAA").replace(/\b\d{2}\s*VS\s*\d{2}\b/gi,"AA VS AA").replace(/\b(VTA|REAL)\s+\d{2}\b/gi,"$1 AA");}
function clean(x){return x.textContent.trim().replace(/\s+/g," ");}
function grid(table){
 const occ=[],cells=[];
 for(let i=0;i<table.rows.length;i++){
   const row=table.rows[i];occ[i]??=[];let j=0;
   for(const cell of row.cells){
     while(occ[i][j])j++;
     const span=cell.colSpan||1,rs=cell.rowSpan||1;
     cells.push({cell,start:j,end:j+span,span,row});
     for(let r=i;r<i+rs;r++){occ[r]??=[];for(let c=j;c<j+span;c++)occ[r][c]=true;}
     j+=span;
   }
 }
 return cells;
}
function headers(t){const h=t.tHead;return h&&h.rows.length?[...h.rows[h.rows.length-1].cells]:[];}
function canHide(h){
 const s=clean(h).toUpperCase();
 return !/^(#|TOP|RANK|POS|TIENDA|TDA|DÍA|DIA|SUB|SUBCAT2|SUBCATEGOR[IÍ]A|SECCI[ÓO]N|GRUPO RLN|CLASIFICACI[ÓO]N|ESCENARIO|INVENTARIO FINAL|VENTA|MES|MODELO|ID)$/.test(s);
}
function metrics(doc){
 const out=[];
 for(const c of doc.querySelectorAll(".ej-card,.sheet small")){
   if(c.classList.contains("ej-card")){const s=c.querySelector("small");if(s)out.push([normalize(clean(s)),c]);}
   else if(!c.closest(".ej-card")&&c.parentElement.children.length===2&&c.nextElementSibling?.tagName==="DIV")out.push([normalize(clean(c)),c.parentElement]);
 }
 return out;
}
function summaries(doc){return [...doc.querySelectorAll("main .sheet")].filter(x=>/RESUMEN|ALCANCE POR SUBCATEGOR|ALCANCE POR TIENDA/i.test(x.querySelector("h2")?.textContent||"")||x.querySelector("details"));}
function scan(doc){
 const cols=new Set(),ms=new Set(metrics(doc).map(x=>x[0]));
 for(const t of doc.querySelectorAll("main table"))for(const h of headers(t))if(canHide(h))cols.add(normalize(clean(h)));
 return {cols:[...cols].sort(),metrics:[...ms].sort(),hasSummary:summaries(doc).length>0};
}
function apply(doc,p){
 const hiddenCols=new Set(Array.isArray(p.cols)?p.cols:[]),hiddenMetrics=new Set(Array.isArray(p.metrics)?p.metrics:[]);
 for(const [n,c] of metrics(doc))if(hiddenMetrics.has(n))c.hidden=true;
 if(p.hideSummary)for(const x of summaries(doc))x.hidden=true;
 if(p.hideCharts)for(const x of doc.querySelectorAll("main .sheet details,main .sheet svg,main .sheet canvas"))x.hidden=true;
 for(const t of doc.querySelectorAll("main table")){
   const hs=headers(t);if(!hs.length)continue;
   const cells=grid(t);const hidden=new Set();
   for(const h of hs)if(canHide(h)&&hiddenCols.has(normalize(clean(h)))){const c=cells.find(x=>x.cell===h);if(c)for(let j=c.start;j<c.end;j++)hidden.add(j);}
   for(const c of cells){let keep=0;for(let j=c.start;j<c.end;j++)if(!hidden.has(j))keep++;if(!keep)c.cell.hidden=true;else if(keep!==c.span)c.cell.colSpan=keep;}
 }
}
const marker=document.getElementById("presentation-profile");
if(marker){const key=marker.dataset.report+"|"+marker.dataset.view;apply(document,read()[key]||{});}
const admin=document.getElementById("design-admin");
if(!admin)return;
const reports=JSON.parse(document.getElementById("design-catalog").textContent),r=document.getElementById("design-report"),v=document.getElementById("design-view"),fields=document.getElementById("design-fields"),status=document.getElementById("design-status");
let current=null,seq=0;
function opts(el,items){el.replaceChildren(...items.map(([value,label])=>{const o=document.createElement("option");o.value=value;o.textContent=label;return o;}));}
function views(){opts(v,reports[r.value].views.map(x=>[x,x]));load();}
function addGroup(title,items,kind,hidden){
 const box=document.createElement("fieldset"),l=document.createElement("legend");l.textContent=title;box.append(l);
 if(!items.length){const p=document.createElement("p");p.textContent="Sin opciones de este tipo en la vista.";box.append(p);}
 for(const item of items){const label=document.createElement("label"),input=document.createElement("input");input.type="checkbox";input.checked=!hidden.includes(item);input.dataset.kind=kind;input.value=item;label.append(input,document.createTextNode(item));box.append(label);}
 fields.append(box);
}
async function load(){
 const n=++seq;current=null;fields.replaceChildren();status.textContent="Leyendo la estructura del reporte…";
 const key=r.value+"|"+v.value,href=r.value==="ejecutivo"?"/":"/vista/"+r.value+"?vista="+encodeURIComponent(v.value);
 try{
  const res=await fetch(href,{cache:"no-store"});if(!res.ok)throw Error("No se pudo consultar la vista.");
  const doc=new DOMParser().parseFromString(await res.text(),"text/html");if(n!==seq)return;
  const schema=scan(doc),p=read()[key]||{};current={key,href,schema};
  addGroup("Indicadores visibles",schema.metrics,"metrics",Array.isArray(p.metrics)?p.metrics:[]);
  addGroup("Columnas visibles (identificadores protegidos)",schema.cols,"cols",Array.isArray(p.cols)?p.cols:[]);
  const flags=[];if(schema.hasSummary)flags.push("Mostrar resumen");flags.push("Mostrar gráficas y rankings desplegables");
  addGroup("Bloques",flags,"flags",[...(p.hideSummary?["Mostrar resumen"]:[]),...(p.hideCharts?["Mostrar gráficas y rankings desplegables"]:[])]);
  status.textContent="Configura esta vista. Los archivos descargados conservan todas las columnas.";
  document.getElementById("design-preview").href=href;
 }catch(e){if(n===seq)status.textContent=e.message;}
}
r.onchange=views;v.onchange=load;
document.getElementById("design-save").onclick=()=>{
 if(!current)return;
 const p={cols:[],metrics:[],hideSummary:false,hideCharts:false};
 for(const c of fields.querySelectorAll("input[type=checkbox]"))if(!c.checked){if(c.dataset.kind==="flags"){if(c.value==="Mostrar resumen")p.hideSummary=true;else p.hideCharts=true;}else p[c.dataset.kind].push(c.value);}
 try{const x=read();x[current.key]=p;save(x);status.textContent="Preferencias guardadas en este navegador. Abre la vista para revisarlas.";}catch(e){status.textContent="El navegador no permitió guardar la configuración.";}
};
document.getElementById("design-reset").onclick=()=>{if(!current)return;try{const x=read();delete x[current.key];save(x);load();}catch(e){status.textContent=e.message;}};
opts(r,Object.entries(reports).map(([k,x])=>[k,x.name]));views();
})();
</script>"""

def marker(report,view):
    return f'<span id="presentation-profile" hidden data-report="{escape(report,quote=True)}" data-view="{escape(view,quote=True)}"></span>'

def page():
    from reportes_comerciales_vistas_excel import REPORTS,VIEWS
    catalog={"ejecutivo":{"name":"Centro Ejecutivo","views":["REPORTE"]},**{rid:{"name":name,"views":VIEWS.get(rid,["REPORTE"])} for rid,name in REPORTS.items()}}
    raw=json.dumps(catalog,ensure_ascii=False).replace("<","\\u003c")
    return HTMLResponse("""<!doctype html><html lang=es><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Diseño de reportes</title><style>*{box-sizing:border-box}body{font:14px Arial,sans-serif;margin:0;color:#19365c;background:#e9edf3}header{padding:16px;background:#19365c;color:white}main{max-width:1050px;margin:auto;padding:14px}section,fieldset{background:white;border:1px solid #c5d2e0;padding:12px;margin:10px 0}a,button,select{font:inherit;padding:8px;border:1px solid #b4c6e7;border-radius:4px;background:white;color:#19365c;text-decoration:none}button{cursor:pointer}label{display:flex;align-items:center;gap:6px;padding:5px}fieldset{display:grid;grid-template-columns:repeat(auto-fit,minmax(185px,1fr));gap:5px}legend{font-weight:bold}.actions{display:flex;gap:6px;flex-wrap:wrap}.notice{background:#fff5d4;color:#705212;padding:10px}@media(max-width:600px){fieldset{grid-template-columns:repeat(2,minmax(0,1fr))}label{overflow-wrap:anywhere}}</style><header><b>PRICE SHOES · Administración comercial</b></header><main id=design-admin><h1>Personalizar reportes</h1><p class=notice>Preferencias de demostración guardadas únicamente en este navegador. No son permisos ni modifican fórmulas. Las exportaciones mantienen el reporte completo.</p><div class=actions><a href="/administracion">Administración</a><a href="/">Centro Ejecutivo</a></div><section><label>Reporte<select id=design-report></select></label><label>Vista<select id=design-view></select></label><div id=design-fields></div><div class=actions><button id=design-save>Guardar preferencias</button><button id=design-reset>Restablecer esta vista</button><a id=design-preview href="/" target=_blank rel=noopener>Abrir reporte</a></div><p id=design-status role=status></p></section></main><script id=design-catalog type=application/json>"""+raw+"</script>"+SCRIPT+"</html>",headers={"Cache-Control":"no-store"})

def install(app):
    @app.get("/administracion/diseno",response_class=HTMLResponse)
    def diseno():return page()
