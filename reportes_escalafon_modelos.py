"""Conteo mensual por ID padre con existencia física y venta neta real de 30 días."""
import json,re
from pathlib import Path
from datetime import date
from fastapi import Request,HTTPException
from fastapi.responses import Response

KEY="escalafon_modelos_v1"
API="/api/reportes-comerciales/escalafon/modelos"
def season(cut,labels):
    y,m=map(int,cut[:7].split("-"))
    old=("OTO-INV",y if m>=7 else y-1)
    new=("PRI-VER",y) if m<7 else ("OTO-INV",y)
    return new if any(matches(s,*new) for s in labels) else old if m<7 else new
def matches(s,kind,year):
    s=re.sub(r"[^A-Z0-9]+"," ",str(s).upper())
    return bool(re.search(r"\b"+kind.replace("-"," ")+r"\b.*\b(?:"+str(year)+"|"+str(year%100)+r")\b",s))
def load(root,p):
    d=root/"modelos"
    paths=sorted(d.glob(p+"-??.json"),reverse=True)
    out={};notes=[]
    for path in paths:
        obj=json.loads(path.read_text(encoding="utf-8"))
        for family,group in obj.items():
            if any(k[1]==family for k in out):continue
            for store,v in group["rows"].items():out[(store,family)]=v
            notes.append(f'{family}: modelos al {path.stem} · {group["season"]} · venta neta 30 días.')
    return out,notes
def install(m,auth,root,snapshot):
    from reportes_convertidor_web import WORKER
    from reportes_scorecard_automatico import canonical
    base=WORKER.split("self.onmessage=async")[0]
    @m.app.get(API+"/worker",include_in_schema=False)
    def worker(request:Request):
        auth(m,request)
        return Response(base+JS,media_type="application/javascript",headers={"Cache-Control":"no-store"})
    @m.app.post(API)
    async def save(request:Request):
        auth(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        raw=await request.body()
        if len(raw)>200000:raise HTTPException(413,"Paquete demasiado grande")
        try:
            data=json.loads(raw);cut=date.fromisoformat(data["cut"]).isoformat();groups=data["groups"]
            if not groups or set(groups)-{"ROPA","OTROS"}:raise ValueError()
            validated={}
            for f,g in groups.items():
                if not re.fullmatch(r"(OTO-INV|PRI-VER) 20\d{2}",g["season"]):raise ValueError()
                if not 1<=len(g["rows"])<=150:raise ValueError()
                rows={}
                for s,v in g["rows"].items():
                    if not isinstance(s,str) or len(s)>100 or len(v)!=4 or any(type(x)!=int or not 0<=x<=10000000 for x in v) or v[1]>v[0] or v[3]>v[2]:raise ValueError()
                    k=canonical(s)
                    if k in rows:raise ValueError()
                    rows[k]=v
                validated[f]={"season":g["season"],"rows":rows}
            path=root/"modelos"/(cut+".json")
            from reportes_escalafon import LOCK
            with LOCK:
                current=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
                current.update(validated);snapshot(path,current)
        except (ValueError,KeyError,TypeError,IndexError):raise HTTPException(422,"Conteos inválidos")
        return {"ok":True,"familias":list(validated),"corte":cut}
PANEL=r"""<details class=panel><summary>Actualizar modelos desde existencias y ventas</summary><p>Selecciona el corte real de existencias y los Excel originales de ventas que cubran sus últimos 30 días. Se guardan únicamente los cuatro conteos por tienda y línea, sin modificar las demás fuentes.</p><form id=esc-models class=filters><label>Corte<input type=date id=esc-cut required></label><label>Existencias Ropa / OL<input type=file id=esc-inv accept=".xlsx" multiple required></label><label>Ventas (30 días)<input type=file id=esc-sales accept=".xlsx" multiple required></label><button>Calcular e incorporar</button></form><p id=esc-model-status role=status></p></details><script>
(()=>{const f=document.getElementById('esc-models');if(!f)return;f.onsubmit=e=>{e.preventDefault();const b=f.querySelector('button'),s=document.getElementById('esc-model-status');b.disabled=true;const w=new Worker('/api/reportes-comerciales/escalafon/modelos/worker');w.onerror=()=>{s.textContent='Error al iniciar el cálculo';w.terminate();b.disabled=false};w.onmessage=async({data:d})=>{if(d.type==='progress'){s.textContent=d.message;return}try{if(d.type==='error')throw Error(d.message);const r=await fetch('/api/reportes-comerciales/escalafon/modelos',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d.result)});const j=await r.json();if(!r.ok)throw Error(j.detail||'No se guardó');location.href='/reportes-comerciales/escalafon?periodo='+j.corte.slice(0,7)}catch(e){s.textContent=e.message}finally{w.terminate();b.disabled=false}};w.postMessage({cut:document.getElementById('esc-cut').value,inv:[...document.getElementById('esc-inv').files],sales:[...document.getElementById('esc-sales').files]})}})();
</script>"""
JS=r"""
const store=x=>({"ATEMAJAC":"GUADALAJARA","MIRAVALLE":"GUADALAJARA MIRAVALLE","CENTRO":"CENTRO HISTORICO","OLIVAR":"OLIVAR DEL CONDE"}[norm(x)]||norm(x));
const key=(...a)=>JSON.stringify(a);
function matchSeason(s,t,y){let q=norm(s).replace(/[^A-Z0-9]+/g," ");return new RegExp("\\b"+t.replace("-"," ")+"\\b.*\\b(?:"+y+"|"+(y%100)+")\\b").test(q)}
self.onmessage=async({data})=>{try{
 const {cut,inv,sales}=data;if(!dateOk(cut)||!inv.length||!sales.length)fail("Selecciona ambos tipos de archivo");
 const [y,m]=cut.split("-").map(Number),end=Date.parse(cut),start=new Date(end-29*86400000).toISOString().slice(0,10);
 let models=new Map(),arts=new Map(),labels=new Map(),scope=new Set(),salesSeen=new Set(),groups={};
 for(const file of inv){const b=await book(file);let found=false;for(const name of b.sheets.keys()){
  const it=b.rows(name),first=await it.next();if(first.done)continue;const h=first.value[1];
  if(!Object.values(h).some(x=>norm(x)==="EXISTENCIA TIENDA")){await it.return();continue}
  found=true;let c=["Tienda","Familia","ID_Art Padre","ID_Art","Existencia Tienda","Catalogo"].map(x=>col(h,x));let fams=new Set();
  for await(const [nr,r] of it){if(!Object.keys(r).length)continue;let [s,f,p,a,ex,cat]=c.map(k=>r[k]);s=store(s);f=norm(f);p=id(p);a=id(a);ex=num(ex);cat=norm(cat);
   if(!["ROPA","OTROS"].includes(f)||!s||s==="-"||!p||!a){if(ex)fail("Dimensión de existencia inválida en "+name+" fila "+nr);continue}
   fams.add(f);if(!labels.has(f))labels.set(f,new Set());labels.get(f).add(cat);
   let k=key(s,f,p),ak=key(s,f,a),old=arts.get(ak);if(old&&old!==k)fail("ID relacionado con dos padres");arts.set(ak,k);
   let rec=models.get(k);if(!rec){rec={s,f,ex:0,sales:0,cats:new Set()};models.set(k,rec)}rec.ex+=ex;rec.cats.add(cat)
  }
  for(let f of fams){if(scope.has(f))fail("Familia de inventario duplicada");scope.add(f)}
 }if(!found)fail("No se reconoce existencia: "+file.name)}
 for(const file of sales){const b=await book(file);for(const name of b.sheets.keys()){
  const it=b.rows(name),a=await it.next(),h=await it.next();if(a.done||h.done)continue;const dates=a.value[1],hdr=h.value[1];
  if(!Object.values(hdr).some(x=>norm(x)==="FAMILIA RLN")){await it.return();continue}
  const cols=[];for(const [c,v] of Object.entries(dates)){let day=dateSerial(v);if(!day||day<start||day>cut)continue;let match=Object.keys(hdr).filter(k=>norm(hdr[k])==="VENTAS NETA PZS");let keys=Object.keys(dates),idx=keys.indexOf(c);
   // Daily date header is written once at the beginning of its measure group.
   let dc=keys[idx];if(norm(hdr[dc])==="VENTAS NETA PZS")cols.push([day,dc]);else{let next=match.find(k=>k===dc);if(next)cols.push([day,next])}
  }
  if(!cols.length){await it.return();continue}
  for(const [d] of cols){if(salesSeen.has(d))fail("Fecha de venta repetida "+d);salesSeen.add(d)}
  const sc=["Tienda","Familia RLN","Id Art"].map(x=>col(hdr,x));
  for await(const [,r] of it){let [s,f,a]=sc.map(k=>r[k]);let k=arts.get(key(store(s),norm(f),id(a)));if(k){let rec=models.get(k);for(const [,c] of cols)rec.sales+=num(r[c])}}
 }}
 for(let i=0;i<30;i++){let d=new Date(end-i*86400000).toISOString().slice(0,10);if(!salesSeen.has(d))fail("Falta venta del "+d+"; no se pueden identificar modelos sin venta.")}
 for(const f of scope){let t=m>=7?"OTO-INV":"PRI-VER",yr=y;if(m<7&&![...labels.get(f)].some(s=>matchSeason(s,t,yr))){t="OTO-INV";yr=y-1}groups[f]={season:t+" "+yr,rows:{}}}
 for(const rec of models.values()){const g=groups[rec.f],v=g.rows[rec.s]??(g.rows[rec.s]=[0,0,0,0]);if(rec.ex<=0)continue;let [t,yr]=g.season.split(" "),vig=[...rec.cats].some(s=>matchSeason(s,t,Number(yr))),j=vig?0:2;v[j]++;if(rec.ex>10&&rec.sales===0)v[j+1]++}
 postMessage({type:"done",result:{cut,groups}})
}catch(e){postMessage({type:"error",message:String(e.message||e)})}};
"""
