"""Escalafón: modelos por ID padre, tienda y familia; existencia física y ventas netas."""
import json,re,math,sqlite3
from contextlib import closing
from datetime import date,timedelta
from pathlib import Path
from fastapi import Request,HTTPException
from fastapi.responses import Response

API="/api/reportes-comerciales/escalafon/modelos"
VERSION=2

def validate(data, canonical):
    p=data["period"];cut=date.fromisoformat(data["cut"]).isoformat()
    end=date.fromisoformat(data["sales_end"]);start=end-timedelta(days=29)
    if not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])",p) or end.isoformat()[:7]!=p:
        raise ValueError("Periodo inválido")
    groups=data["groups"]
    if not groups or set(groups)-{"ROPA","OTROS"}:raise ValueError("Familias inválidas")
    validated={}
    for f,g in groups.items():
        if not 1<=len(g["rows"])<=150:raise ValueError("Sin tiendas válidas")
        rows={}
        for s,v in g["rows"].items():
            if not isinstance(s,str) or len(s)>100 or len(v)!=4 or any(type(x)!=int or not 0<=x<=10000000 for x in v) or v[1]>v[0] or v[3]>v[2]:
                raise ValueError("Conteos inválidos")
            k=canonical(s)
            if k in rows:raise ValueError("Tienda duplicada")
            rows[k]=v
        controls={}
        for store,totals in g["controls"].items():
            k=canonical(store)
            if k in controls or k not in rows or len(totals)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in totals):
                raise ValueError("Control de ventas inválido")
            controls[k]=totals
        if set(controls)!=set(rows):raise ValueError("Falta control de ventas")
        policy=g.get("policy",["linea"])
        if not isinstance(policy,list) or set(policy)!={"linea"}:raise ValueError("Política de estatus inválida")
        excluded=g.get("excluded",0);mixed=g.get("mixed",0)
        if any(type(n)!=int or n<0 or n>10000000 for n in (excluded,mixed)):raise ValueError("Controles inválidos")
        validated[f]={"rows":rows,"controls":controls,"policy":policy,"excluded":excluded,"mixed":mixed}
    result={"version":VERSION,"period":p,"cut":cut,"sales_start":start.isoformat(),
            "sales_end":end.isoformat(),"groups":validated}
    ref=data.get("budget_reference")
    if ref is not None:
        if not isinstance(ref,dict) or not isinstance(ref.get("source"),str) or not 1<=len(ref["source"])<=200 or not 1<=len(ref["rows"])<=150:
            raise ValueError("Referencia de metas inválida")
        rates={}
        for shop,amount in ref["rows"].items():
            key=canonical(shop)
            if not isinstance(shop,str) or key in rates or len(shop)>100 or type(amount) not in (int,float) or not math.isfinite(amount) or not 0<=amount<1e13:
                raise ValueError("Presupuesto de referencia inválido")
            rates[key]=amount
        result["budget_reference"]={"source":ref["source"],"rows":rates}
    return result

def sales_controls(dest,start,end,canonical):
    results={}
    if not dest.is_file():return results
    with closing(sqlite3.connect(dest.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        for s,f,pzs,pesos in db.execute("SELECT tienda,familia,SUM(piezas),SUM(pesos) FROM v WHERE fecha BETWEEN ? AND ? GROUP BY tienda,familia",(start,end)):
            k=(canonical(s),f);a,b=results.get(k,(0,0));results[k]=(a+(pzs or 0),b+(pesos or 0))
    return results

def matches_control(raw,loaded):
    return loaded is not None and math.isclose(raw[0],loaded[0],rel_tol=0,abs_tol=.01) and math.isclose(raw[1],loaded[1],rel_tol=0,abs_tol=1)

def mismatches(obj,dest,canonical):
    central=sales_controls(dest,obj["sales_start"],obj["sales_end"],canonical)
    return [(s,f) for f,g in obj["groups"].items() for s,control in g["controls"].items() if not matches_control(control,central.get((s,f)))]

def load_budget_reference(root,p):
    """Sólo el mismo mes. Nunca se hereda ni se distribuye la meta de compañía."""
    for path in sorted((root/"modelos"/"v2"/p).glob("*.json"),reverse=True):
        obj=json.loads(path.read_text(encoding="utf-8"))
        if obj.get("version")==VERSION and obj.get("period")==p and obj.get("budget_reference"):
            return obj["budget_reference"]
    return {}

def load(root,p,dest=None):
    # Los cortes antiguos usaban temporada y >10 piezas: no se mezclan con la regla nueva.
    paths=sorted((root/"modelos"/"v2"/p).glob("*.json"),reverse=True)
    out={};notes=[];seen=set()
    if dest is not None:from reportes_scorecard_automatico import canonical
    for path in paths:
        obj=json.loads(path.read_text(encoding="utf-8"))
        if obj.get("version")!=VERSION or obj.get("period")!=p:continue
        try:
            invalid=set(mismatches(obj,dest,canonical)) if dest is not None else set()
        except sqlite3.Error:
            invalid={(s,f) for f,g in obj["groups"].items() for s in g["rows"]}
        for family,group in obj["groups"].items():
            if family in seen:continue
            seen.add(family)
            for store,v in group["rows"].items():
                if (store,family) not in invalid:out[(store,family)]=v
            if any(f==family for _,f in invalid):notes.append(f"{family}: conteos pendientes porque cambiaron o faltan ventas en la base central.")
            label="Ropa" if family=="ROPA" else "Otras Líneas"
            note=f'{label}: existencia al {obj["cut"]} · ventas netas {obj["sales_start"]} a {obj["sales_end"]}'
            if obj["cut"][:7]!=p:note+=" (inventario de otro mes; referencia, no cierre histórico)"
            if "linea" in group.get("policy",[]):note+=" · Línea / Línea por inventario equiparados a vigentes"
            if group["excluded"]:note+=f' · {group["excluded"]} modelos con otro estatus excluidos'
            if group["mixed"]:note+=f' · {group["mixed"]} modelos con estatus mixto asignados a descatalogados'
            notes.append(note+".")
    return out,notes
def install(m,auth,root,snapshot):
    from reportes_convertidor_web import WORKER
    from reportes_scorecard_automatico import canonical,ALIASES
    base=WORKER.split("self.onmessage=async")[0]
    @m.app.get(API+"/worker",include_in_schema=False)
    def worker(request:Request):
        auth(m,request)
        return Response(base+"\nconst storeAliases="+json.dumps(ALIASES,ensure_ascii=False)+";\n"+JS,media_type="application/javascript",headers={"Cache-Control":"no-store"})
    @m.app.post(API)
    async def save(request:Request):
        auth(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        raw=await request.body()
        if len(raw)>200000:raise HTTPException(413,"Paquete demasiado grande")
        try:
            data=validate(json.loads(raw),canonical)
            bad=mismatches(data,root.parent/"agregado.sqlite",canonical)
            if bad:
                sample=", ".join(s+" / "+f for s,f in bad[:6])
                raise HTTPException(422,"Las ventas detalladas no coinciden con la base cargada para "+sample+f" ({len(bad)} combinaciones). No se incorporaron conteos.")
            path=root/"modelos"/"v2"/data["period"]/(data["sales_end"]+"_"+data["cut"]+".json")
            from reportes_escalafon import LOCK
            with LOCK:
                current=json.loads(path.read_text(encoding="utf-8")) if path.exists() else data
                current["groups"].update(data["groups"])
                if "budget_reference" in data:current["budget_reference"]=data["budget_reference"]
                snapshot(path,current)
        except (ValueError,KeyError,TypeError,IndexError,AttributeError):raise HTTPException(422,"Conteos inválidos")
        except sqlite3.Error:raise HTTPException(422,"No se pudo validar contra la base de ventas cargada")
        return {"ok":True,"familias":list(data["groups"]),"corte":data["cut"],"periodo":data["period"]}
PANEL=r"""<details class=panel><summary>Actualizar modelos desde existencias y ventas</summary><p>Selecciona el mes consultado, el corte real de existencias y el último día de ventas del periodo. Se necesitan los 30 días completos de venta por ID (Excel .xlsx). Si usas un inventario posterior, quedará identificado como referencia. Se validan las piezas y pesos del detalle contra la base de ventas cargada. Se guardan solamente los conteos y sus controles por tienda y línea, sin modificar las demás fuentes.</p><form id=esc-models class=filters><label>Mes del reporte<input type=month id=esc-period required></label><label>Último día de ventas<input type=date id=esc-sales-end required></label><label>Corte de existencias<span class="rc-calendar"><input type=date id=esc-cut required></span></label><label>Existencias Ropa / OL<input type=file id=esc-inv accept=".xlsx" multiple required></label><label>Ventas por ID (30 días)<input type=file id=esc-sales accept=".xlsx" multiple required></label><button>Calcular e incorporar</button></form><p id=esc-model-status role=status></p><label>O incorporar conteos ya calculados (.json)<input type=file id=esc-prepared accept=".json"></label><label>O pegar paquete JSON<textarea id=esc-paste rows=3 placeholder="Paquete de conteos validado"></textarea></label><button type=button id=esc-upload-prepared>Incorporar conteos</button></details><script>
(()=>{const f=document.getElementById('esc-models');if(!f)return;const period=document.getElementById('esc-period'),salesEnd=document.getElementById('esc-sales-end'),cut=document.getElementById('esc-cut');period.value=document.querySelector('input[name=periodo]').value;function defaults(){const [y,m]=period.value.split('-').map(Number);if(!y||!m)return;const end=new Date(Date.UTC(y,m,0)).toISOString().slice(0,10);salesEnd.value=end;cut.value=end}defaults();period.onchange=defaults;const up=document.getElementById('esc-upload-prepared');up.onclick=async()=>{const status=document.getElementById('esc-model-status'),file=document.getElementById('esc-prepared').files[0],paste=document.getElementById('esc-paste').value.trim();if(!file&&!paste){status.textContent='Selecciona o pega el JSON de conteos';return}up.disabled=true;try{const r=await fetch('/api/reportes-comerciales/escalafon/modelos',{method:'POST',headers:{'Content-Type':'application/json'},body:paste||await file.text()});const j=await r.json();if(!r.ok)throw Error(j.detail||'No se guardó');location.href='/reportes-comerciales/escalafon?periodo='+j.periodo}catch(e){status.textContent=e.message}finally{up.disabled=false}};f.onsubmit=e=>{e.preventDefault();const b=f.querySelector('button'),s=document.getElementById('esc-model-status');b.disabled=true;const w=new Worker('/api/reportes-comerciales/escalafon/modelos/worker');w.onerror=()=>{s.textContent='Error al iniciar el cálculo';w.terminate();b.disabled=false};w.onmessage=async({data:d})=>{if(d.type==='progress'){s.textContent=d.message;return}try{if(d.type==='error')throw Error(d.message);const r=await fetch('/api/reportes-comerciales/escalafon/modelos',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d.result)});const j=await r.json();if(!r.ok)throw Error(j.detail||'No se guardó');location.href='/reportes-comerciales/escalafon?periodo='+j.periodo}catch(e){s.textContent=e.message}finally{w.terminate();b.disabled=false}};w.postMessage({period:period.value,sales_end:salesEnd.value,cut:cut.value,policy:['linea'],inv:[...document.getElementById('esc-inv').files],sales:[...document.getElementById('esc-sales').files]})}})();
</script>"""
JS=r"""
const store=x=>storeAliases[norm(x)]||norm(x);
const key=(...a)=>JSON.stringify(a);
function statusGroup(s){
 let q=norm(s).replace(/[^A-Z0-9]+/g," ").trim();
 if(/\b(OFERTA|OUTLET)\b/.test(q))return 2;
 if(q==="VIGENTE"||q==="PROXIMO A SALIR"||["LINEA","LINEA POR INVENTARIO"].includes(q))return 0;
 return null;
}
function saleDay(v){
 let s=String(v??"").trim(),m=s.match(/^(\d{1,2})\/(\d{1,2})\/(20\d{2})$/);
 if(m)s=m[3]+"-"+m[2].padStart(2,"0")+"-"+m[1].padStart(2,"0");
 return dateOk(s)?s:dateSerial(v);
}
self.onmessage=async({data})=>{try{
 const {period,sales_end,cut,inv,sales}=data;const policy=["linea"];
 const validStores=new Set(Object.values(storeAliases));
 if(!dateOk(cut)||!dateOk(sales_end)||sales_end.slice(0,7)!==period||!inv.length||!sales.length)fail("Selecciona el mes, las fechas y ambos tipos de archivo");
 const end=Date.parse(sales_end),start=new Date(end-29*86400000).toISOString().slice(0,10);
 let models=new Map(),arts=new Map(),scope=new Set(),salesSeen=new Set(),salesStores=new Map(),controls=new Map(),groups={};
 for(const file of inv){const b=await book(file);let found=false;for(const name of b.sheets.keys()){
  const it=b.rows(name),first=await it.next();if(first.done)continue;const h=first.value[1];
  if(!Object.values(h).some(x=>norm(x)==="EXISTENCIA TIENDA")){await it.return();continue}
  found=true;let c=["Tienda","Familia","ID_Art Padre","ID_Art","Existencia Tienda","Estatus"].map(x=>col(h,x));let fams=new Set();
  for await(const [nr,r] of it){if(!Object.keys(r).length)continue;let [s,f,p,a,ex,cat]=c.map(k=>r[k]);s=store(s);f=norm(f);p=id(p);a=id(a);ex=num(ex);
   if(outsideInventory.has(f)||!validStores.has(s))continue;
   if(!["ROPA","OTROS"].includes(f)||!p){if(ex)fail("Dimensión de existencia inválida en "+name+" fila "+nr);continue}
   fams.add(f);
   let k=key(s,f,p);if(a){let ak=key(s,f,a),old=arts.get(ak);if(old&&old!==k)fail("ID relacionado con dos padres");arts.set(ak,k)}
   let rec=models.get(k);if(!rec){rec={s,f,p,ex:0,sales:0,cats:new Set()};models.set(k,rec)}rec.ex+=ex;if(ex>0)rec.cats.add(statusGroup(cat))
  }
  for(let f of fams){if(scope.has(f))fail("Familia de inventario duplicada");scope.add(f)}
 }if(!found)fail("No se reconoce existencia: "+file.name)}
 for(const file of sales){const b=await book(file);for(const name of b.sheets.keys()){
  const it=b.rows(name),a=await it.next(),h=await it.next();if(a.done||h.done)continue;const dates=a.value[1],hdr=h.value[1];
  if(!Object.values(hdr).some(x=>norm(x)==="FAMILIA RLN")){await it.return();continue}
  const daily=new Map();
  for(const [c,v] of Object.entries(dates)){let day=saleDay(v);if(!day||day<start||day>sales_end)continue;if(!daily.has(day))daily.set(day,[]);daily.get(day).push(c)}
  const cols=[];
  for(const [day,keys] of daily){let match=keys.filter(k=>norm(hdr[k])==="VENTAS NETA PZS"),money=keys.filter(k=>norm(hdr[k])==="VENTA NETA EN $");if(match.length!==1||money.length!==1)fail("No se identifica venta neta en piezas y pesos del "+day);cols.push([day,match[0],money[0]])}
  if(!cols.length){await it.return();continue}
  const sc=["Tienda","Familia RLN","Id Art"].map(x=>col(hdr,x));const parent=Object.keys(hdr).find(k=>["ART PADRE","ID_ART PADRE","ID ART PADRE"].includes(norm(hdr[k])));sc.push(parent);let seen=new Set(),storeSeen=new Set();
  for await(const [,r] of it){let [s,f,a,p]=sc.map(k=>r[k]);s=store(s);f=norm(f);a=id(a);p=id(p);if(!scope.has(f)||!validStores.has(s)||(!a&&!p))continue;
   seen.add(f);let sf=key(s,f);storeSeen.add(sf);
   let k=(a&&arts.get(key(s,f,a)))||key(s,f,p),rec=models.get(k),tot=controls.get(sf)||[0,0];
   for(const [,c,money] of cols){let n=num(r[c]);tot[0]+=n;tot[1]+=num(r[money]);if(rec)rec.sales+=n}
   controls.set(sf,tot);
  }
  for(const f of seen)for(const [d] of cols){let k=key(f,d);if(salesSeen.has(k))fail("Fecha de venta repetida "+d+" en "+f);salesSeen.add(k)}
  for(const sf of storeSeen){let days=salesStores.get(sf)||new Set();for(const [d] of cols)days.add(d);salesStores.set(sf,days)}
 }}
 for(const f of scope){for(let i=0;i<30;i++){let d=new Date(end-i*86400000).toISOString().slice(0,10);if(!salesSeen.has(key(f,d)))fail("Falta venta de "+f+" del "+d+"; no se pueden identificar modelos sin venta.")}groups[f]={rows:{},controls:{},policy,excluded:0,mixed:0}}
 for(const rec of models.values()){
  const sf=key(rec.s,rec.f);if(salesStores.get(sf)?.size!==30)continue;
  const g=groups[rec.f],v=g.rows[rec.s]??(g.rows[rec.s]=[0,0,0,0]);g.controls[rec.s]=controls.get(sf);if(rec.ex<=0)continue;
  let desc=rec.cats.has(2),vig=rec.cats.has(0);
  if(desc&&vig)g.mixed++;
  if(!desc&&!vig){g.excluded++;continue}
  let j=desc?2:0;v[j]++;if(rec.ex>5&&rec.sales===0)v[j+1]++;
 }
 for(const f of Object.keys(groups))if(!Object.keys(groups[f].rows).length)delete groups[f];
 if(!Object.keys(groups).length)fail("No hay tiendas con venta detallada de los 30 días completos.");
 postMessage({type:"done",result:{period,cut,sales_end,groups}})
}catch(e){postMessage({type:"error",message:String(e.message||e)})}};
"""
