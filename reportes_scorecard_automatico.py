"""Scorecard calculado desde la base comercial privada. No sustituye cierres oficiales."""
from calendar import monthrange
from datetime import date,timedelta
from pathlib import Path
from contextlib import closing
from urllib.parse import urlencode
import sqlite3,json,re,math,unicodedata
from fastapi import Request,HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from reportes_privados_recortes import table,html as matrix_html,pdf,png,fmt
import reportes_scorecard_manual as manual
import reportes_scorecard_fotos as fotos

STORES=[("IZTAPALAPA","IZT"),("PUEBLA","PUE"),("VALLEJO","VAL"),("TOLUCA","TOL"),("ECATEPEC","ECA"),("ARCO NORTE","ARC"),("IXTAPALUCA","IXT"),("CENTRO HISTORICO","CEN","CENTRO","C.H"),("QUERETARO","QUE"),("NAUCALPAN","NAU"),("OLIVAR DEL CONDE","OLI","OLIVAR"),("LEON","LEO"),("GUADALAJARA","GUA","GUADALAJARA ATEMAJAC","ATEMAJAC"),("GUADALAJARA MIRAVALLE","MIR","MIRAVALLE"),("AGUASCALIENTES","AGU","AGS"),("VERACRUZ","VER"),("PUEBLA SUR","PUE SUR")]
ALIASES={x:r[0] for r in STORES for x in r}
FAMILIES={"ropa":"ROPA","ol":"OTROS"}
VIEWS={"gerente":("ropa","Gerente","Gerentes de Ropa"),"supervisor":("ropa","Supervisor","Supervisores de Ropa"),"ol":("ol","Supervisor","Otras Líneas")}
def selected_view(tipo,puesto=""):
    if tipo not in FAMILIES:raise HTTPException(422,"Línea inválida")
    key=puesto or ("ol" if tipo=="ol" else "supervisor")
    if key not in VIEWS or VIEWS[key][0]!=tipo:raise HTTPException(422,"Puesto no válido para la línea")
    return key

def role_fields(key):
    return {"gerente":[("ROTACIÓN DEL PERSONAL A 30 DÍAS (10%)","rotacion","%"),("COBERTURA DEL PERSONAL (10%)","cobertura","%"),("RESULTADO DE SUPERVISOR (15%)","supervisor","%"),("RESULTADO DE NEGADOS (15%)","negados","%")],"supervisor":[("ENTREGAS SEMANALES (10%)","entregas","n"),("PRODUCTIVIDAD (25%)","productividad","n"),("RESULTADO DE NEGADOS (15%)","negados","%")],"ol":[("ES · CUMPLIMIENTO (10%)","es","%")]}[key]
def canonical(s):
    raw=str(s).strip().upper()
    normalized="".join(ch for ch in unicodedata.normalize("NFD",raw) if unicodedata.category(ch)!="Mn")
    return ALIASES.get(normalized,normalized)
def period_ok(p):
    return isinstance(p,str) and re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])",p)
def date_ok(s):
    try:return isinstance(s,str) and date.fromisoformat(s).isoformat()==s
    except ValueError:return False
def validate_metadata(meta):
    if "scorecard" not in meta:return
    d=meta["scorecard"]
    if not isinstance(d,dict) or d.get("version")!=1:raise ValueError("Metadatos Scorecard inválidos")
    ms=d.get("metas");ids=d.get("modelos")
    if not isinstance(ms,list) or not isinstance(ids,list) or len(ms)>1000 or len(ids)>500:raise ValueError("Fuentes Scorecard fuera de límite")
    seen=set()
    for row in ms:
        if not isinstance(row,list) or len(row)!=5:raise ValueError("Meta inválida")
        p,f,s,v,source=row
        if not period_ok(p) or f not in FAMILIES.values() or not isinstance(s,str) or len(s)>100 or canonical(s) not in {r[0] for r in STORES}|{"CIA"} or type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<1e13 or not isinstance(source,str) or len(source)>240:raise ValueError("Meta inválida")
        key=(p,f,canonical(s))
        if key in seen:raise ValueError("Meta repetida")
        seen.add(key)
    seen=set()
    for row in ids:
        if not isinstance(row,list) or len(row)!=9:raise ValueError("Control ID inválido")
        cut,a,b,f,s,n,pos,zero,neg=row
        if not all(date_ok(x) for x in (cut,a,b)) or (date.fromisoformat(b)-date.fromisoformat(a)).days!=29 or (date.fromisoformat(cut)-date.fromisoformat(b)).days!=1 or f not in FAMILIES.values() or not isinstance(s,str) or len(s)>100 or any(type(x) is not int or not 0<=x<=10**7 for x in (n,pos,zero,neg)) or n!=pos+zero+neg:raise ValueError("Control ID inválido")
        key=(cut,f,s)
        if key in seen:raise ValueError("Control ID repetido")
        seen.add(key)
def getmeta(db):
    row=db.execute("SELECT json FROM meta").fetchone()
    return json.loads(row[0]) if row else {}
def divide(a,b):return a/b if a is not None and b else None
def add(values):
    return sum(values) if values and all(x is not None for x in values) else None
def collect(db,tipo,periodo,corte=""):
    if tipo not in FAMILIES:raise ValueError("Línea inválida")
    family=FAMILIES[tipo];meta=getmeta(db);sc=meta.get("scorecard",{});validate_metadata(meta)
    periods=sorted({r[0] for r in db.execute("SELECT DISTINCT substr(fecha,1,7) FROM v WHERE familia=?",(family,))}|{r[0] for r in sc.get("metas",[]) if r[1]==family},reverse=True)
    latest=db.execute("SELECT max(fecha) FROM v WHERE familia=?",(family,)).fetchone()[0]
    from reportes_periodo_vigente import month
    periodo=periodo or month()
    if not period_ok(periodo):raise ValueError("Periodo inválido")
    y,m=map(int,periodo.split("-"));a=date(y,m,1);b=date(y,m,monthrange(y,m)[1])
    ds=[r[0] for r in db.execute("SELECT DISTINCT fecha FROM v WHERE familia=? AND fecha BETWEEN ? AND ? ORDER BY fecha",(family,a.isoformat(),b.isoformat()))]
    end=date.fromisoformat(ds[-1]) if ds else None
    coverage=bool(end and len(ds)==(end-a).days+1)
    complete=coverage and end==b
    prior_a=date(y-1,m,1);prior_b=date(y-1,m,min(end.day,monthrange(y-1,m)[1])) if end else None
    prior_full_b=date(y-1,m,monthrange(y-1,m)[1])
    prior_full_days=db.execute("SELECT COUNT(DISTINCT fecha) FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(family,prior_a.isoformat(),prior_full_b.isoformat())).fetchone()[0]
    prior_full_complete=prior_full_days==monthrange(y-1,m)[1]
    daily_participation={}
    if prior_full_complete:
        daily={}
        for day,store,value in db.execute("SELECT fecha,tienda,SUM(pesos) FROM v WHERE familia=? AND fecha BETWEEN ? AND ? GROUP BY fecha,tienda",(family,prior_a.isoformat(),prior_full_b.isoformat())):
            store=canonical(store)
            if store in {r[0] for r in STORES}:
                daily.setdefault(store,{})[date.fromisoformat(day).day]=value
        for store,values in daily.items():
            month_total=sum(values.values())
            if month_total>0:
                through_day=min(end.day,prior_full_b.day) if end else 0
                daily_participation[store]=sum(v for day,v in values.items() if day<=through_day)/month_total
    oldcomplete=False
    if prior_b:
        n=db.execute("SELECT COUNT(DISTINCT fecha) FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(family,prior_a.isoformat(),prior_b.isoformat())).fetchone()[0]
        oldcomplete=n==(prior_b-prior_a).days+1
    def sales(x,z):
        if not z:return {}
        return {canonical(t):v for t,v in db.execute("SELECT tienda,SUM(pesos) FROM v WHERE familia=? AND fecha BETWEEN ? AND ? GROUP BY tienda",(family,x.isoformat(),z.isoformat())) if canonical(t) in {r[0] for r in STORES}}
    current=sales(a,end);old=sales(prior_a,prior_b) if oldcomplete else {}
    cuts=[r[0] for r in db.execute("SELECT DISTINCT fecha FROM i WHERE familia=? AND fecha BETWEEN ? AND ? ORDER BY fecha DESC",(family,a.isoformat(),b.isoformat()))]
    if corte and corte not in cuts:raise ValueError("El corte no pertenece al mes seleccionado")
    cut=corte or (cuts[0] if cuts else "")
    stock={canonical(t):(ex,sug,bad) for t,ex,sug,bad in db.execute("SELECT tienda,SUM(existencia),SUM(sug7),SUM(invalidas) FROM i WHERE familia=? AND fecha=? GROUP BY tienda",(family,cut))}
    targets={canonical(s):v for p,f,s,v,source in sc.get("metas",[]) if p==periodo and f==family}
    # La meta mensual de Ropa 2026 ya está integrada en el archivo maestro versionado.
    # Se usa como respaldo sin sobrescribir metas específicas cargadas en la base privada.
    if family=="ROPA" and y==2026:
        target_file=Path(__file__).resolve().parent/"data"/"metas_ropa_2026.json"
        if target_file.is_file():
            with target_file.open(encoding="utf-8") as fh:target_book=json.load(fh)
            month_key=f"{m:02d}"
            for store_name,months in target_book.get("stores",{}).items():
                if month_key in months:targets.setdefault(canonical(store_name),months[month_key])
    models={canonical(r[4]):r[5:] for r in sc.get("modelos",[]) if r[0]==cut and r[3]==family}
    records=[]
    for s,*_ in STORES:
        v=current.get(s);o=old.get(s);goal=targets.get(s);ex,sug,bad=stock.get(s,(None,None,None));ddi=divide(ex,sug)
        n,pos,zero,neg=models.get(s,(None,None,None,None));var=divide(v,o) if coverage and oldcomplete else None
        share=daily_participation.get(s)
        goal_to_date=goal*share if goal is not None and share is not None else None
        records.append(dict(tienda=s,venta=v,anterior=o,meta=goal,meta_hasta=goal_to_date,participacion_anterior=share,crecimiento=var-1 if var is not None else None,cumplimiento=divide(v,goal_to_date) if coverage else None,existencia=ex,sug7=sug,ddi=ddi,ids=n,positivos=pos,cero=zero,negativos=neg,pct_cero=divide(zero,n)))
    warnings=[]
    if not end:warnings.append("Sin venta cargada en el mes: no se reutilizan ventas de otro cierre.")
    elif not complete:warnings.append("Periodo parcial o con faltantes: "+str(len(ds))+" días cargados. Comparativo sólo si coincide el rango; no es cierre.")
    if not cut:warnings.append("Sin inventario del mes: no se usa otro corte.")
    elif meta.get("corte_provisional"):warnings.append("Corte de inventario provisional; DDI informativo.")
    if not prior_full_complete:warnings.append("No se calcula presupuesto al día: faltan días de venta del mismo mes del año pasado para obtener la participación diaria.")
    elif any(r["meta"] is not None and r["meta_hasta"] is None for r in records):warnings.append("Hay tiendas sin participación diaria comparable del año pasado; su presupuesto al día queda pendiente.")
    if targets.get("CIA") is not None:warnings.append("Meta compañía: "+fmt(targets["CIA"],"$")+". Incluye un ámbito distinto al de las 17 tiendas; no se reparte ni se compara con su subtotal.")
    if not all(r["meta"] is not None for r in records):warnings.append("Faltan metas por tienda para este mes. No se infieren a partir de compañía.")
    if not models:warnings.append("Sin conteo detallado de IDs para este corte.")
    else:warnings.append("IDs con existencia física positiva, venta neta de los 30 días previos al corte. Cero y negativo separados; no excluye nuevas llegadas. Criterio de evaluación pendiente.")
    warnings.append("Los indicadores manuales requieren captura para calcular el score completo. Si falta un resultado necesario, el cumplimiento total queda pendiente y no se sustituye por cero.")
    warnings.append("Venta y meta según las fuentes; pendiente validar base de IVA y alcance antes de puntuar.")
    if family=="OTROS":warnings.append("El Excel original de OL sólo contiene ponderaciones identificadas por 70% (Venta 30%, DDI 10%, modelos sin venta 10%, ES 10% y 3x2 10%). No se inventa el 30% restante.")
    return dict(periodo=periodo,periodos=periods,cuts=cuts,cut=cut,desde=a.isoformat(),hasta=end.isoformat() if end else "",records=records,warnings=warnings,complete=complete,coverage=coverage,participation_ready=prior_full_complete,meta_cia=targets.get("CIA"))
def manual_context(tipo,periodo):
    metric="FINDE" if tipo=="ropa" else "3x2"
    v=dict(rol="Supervisor")
    d=dict(tipo=tipo,periodo=periodo,sha256="automatico:"+tipo+":"+periodo,vistas=[v])
    ctx=dict(metric=metric,index=0,stores=[r[0] for r in STORES],original=[None]*len(STORES),sha=d["sha256"])
    return d,v,ctx
def score_components(puesto,record,extra,rs):
    """Aportaciones al score: cada indicador aporta puntos sobre 100 según su regla y peso oficial."""
    def captured(key,store):
        v=extra.get(key,{}).get("valores",{}).get(store)
        return None if v is None else v/(100 if key not in ("entregas","productividad") else 1)
    def promo(store):
        v=record.get("valores",{}).get(store)
        return None if v is None else v/100
    out={}
    for r in rs:
        store=r["tienda"];c={}
        ratio=r.get("cumplimiento")
        delta=ratio-1 if ratio is not None else None
        c["venta"]=None if delta is None else (30 if delta>=0 else 15 if delta>-.15 else 0)
        ddi=r.get("ddi")
        if puesto=="gerente":
            c["ddi"]=None if ddi is None else (0 if ddi>=120 else 5 if ddi>=90 else 20)
            rot=captured("rotacion",store);cov=captured("cobertura",store)
            sup=captured("supervisor",store);neg=captured("negados",store)
            c["rotacion"]=None if rot is None else (10 if rot<.10 else 0)
            c["cobertura"]=None if cov is None else (10 if cov>=1 else 5 if cov>.90 else 0)
            c["supervisor"]=None if sup is None else (15 if sup>=.60 else 10 if sup>=.40 else 0)
            c["negados"]=None if neg is None else (15 if neg<=.009 else 10 if neg>=.40 else 0)
        elif puesto=="supervisor":
            c["finde"]=None if promo(store) is None else (30 if promo(store)>.39 else 10 if promo(store)>.19 else 0)
            pz=r.get("pct_cero")
            c["modelos"]=None if pz is None else (0 if pz>=.40 else 20 if pz<.30 else 5)
            ent=captured("entregas",store);prod=captured("productividad",store);neg=captured("negados",store)
            c["entregas"]=None if ent is None else (10 if ent>=8 else 0)
            c["productividad"]=None if prod is None else (25 if prod>=8 else 0)
            c["negados"]=None if neg is None else (15 if neg<=.009 else 10 if neg>=.40 else 0)
        else:
            c["ddi"]=None if ddi is None else (0 if ddi>=120 else 5 if ddi>=90 else 10)
            pz=r.get("pct_cero")
            c["modelos"]=None if pz is None else (0 if pz>=.40 else 5 if pz>.30 else 10)
            es=captured("es",store)
            c["es"]=None if es is None else (0 if es<.80 else 2 if es<.90 else 5 if es<1 else 10)
            p=promo(store)
            c["tresx2"]=None if p is None else (10 if p>.39 else 5 if p>.19 else 0)
        out[store]=c
    return out
def average(values):
    return sum(values)/len(values) if values and all(x is not None for x in values) else None
def matrix(tipo,data,record,puesto="",extra=None):
    puesto=selected_view(tipo,puesto);extra=extra or {};rs=data["records"];stores=[r["tienda"] for r in rs];scores=score_components(puesto,record,extra,rs)
    total={k:add([r[k] for r in rs]) for k in ("anterior","venta","meta","meta_hasta","existencia","sug7","ids","positivos","cero","negativos")}
    g=divide(total["venta"],total["anterior"]);total["crecimiento"]=g-1 if g is not None and all(r["crecimiento"] is not None for r in rs) else None
    total["cumplimiento"]=divide(total["venta"],total["meta_hasta"]) if all(r["cumplimiento"] is not None for r in rs) else None
    total["ddi"]=divide(total["existencia"],total["sug7"]) if all(r["ddi"] is not None for r in rs) else None
    total["pct_cero"]=divide(total["cero"],total["ids"]);total["score"]=average([sum(scores[r["tienda"]].values())/100 if all(v is not None for v in scores[r["tienda"]].values()) else None for r in rs])
    rows=[];n=len(stores);pending=[None]*n
    def row(group,label,values,kind="",f="t",subtotal=None):
        rows.append(([group,label,*[fmt(x,f) for x in values],fmt(subtotal,f)],kind))
    def source(group,label,key,f,kind="",transform=lambda x:x,eligible=True):
        row(group,label,[transform(r[key]) if eligible and r[key] is not None else None for r in rs],kind,f,transform(total[key]) if eligible and total[key] is not None else None)
    def gap(kind="gap"):rows.append(([""]*(n+3),kind))
    def weight(label,key):
        vals=[scores[s].get(key)/100 if scores[s].get(key) is not None else None for s in stores]
        row("",label,vals,"weight","%",average(vals))
        gap()
    def captured(group,label,key,f,kind):
        values=extra.get(key,{}).get("valores",{})
        row(group,label,[values[s]/100 if f=="%" and values.get(s) is not None else values.get(s) for s in stores],kind,f)
    def promo(group,metric,percent,key):
        row(group,"RESULTADO "+metric,[record["valores"][s]/100 if record["valores"].get(s) is not None else None for s in stores],"promo","%")
        weight("PONDERACIÓN ("+percent+"%)",key)
    y=int(data["periodo"][:4]);month=int(data["periodo"][5:]);day=monthrange(y,month)[1]
    row("","CLUSTER",pending,"cluster")
    row("","NÓMINA",pending,"nomina")
    row("","NOMBRE:",pending,"nombre")
    row("","PUESTO",[VIEWS[puesto][1]]*n,"puesto")
    row("","RANKING",pending,"rank")
    row("","PORCENTAJE CUMPLIMIENTO:",[sum(scores[r["tienda"]].values())/100 if all(v is not None for v in scores[r["tienda"]].values()) else None for r in rs],"score","%",total["score"])
    gap()
    if puesto in ("gerente","ol"):
        source("PRESUPUESTO VS META","VENTA "+str(y-1),"anterior","$")
        source("","VENTA "+str(y),"venta","$")
        source("","% VARIACIÓN","crecimiento","%","growth")
        gap("innergap")
        source("","PRESUPUESTO AL "+str(data["hasta"][-2:]) if data["hasta"] else "PRESUPUESTO AL —","meta_hasta","$",eligible=data["coverage"])
        source("","PRESUPUESTO TOTAL MES","meta","$")
        row("","DIFERENCIA",[r["venta"]-r["meta_hasta"] if data["coverage"] and r["venta"] is not None and r["meta_hasta"] is not None else None for r in rs],"difference","$",total["venta"]-total["meta_hasta"] if data["coverage"] and total["venta"] is not None and total["meta_hasta"] is not None else None)
        source("","CUMPLIMIENTO (Meta 100%)","cumplimiento","%","budget",lambda x:x-1,eligible=data["coverage"])
        weight("PONDERACIÓN (30%)","venta")
        source("DDI","EXISTENCIA","existencia","n")
        source("","SUG 7","sug7","d")
        source("","DDI (MENOR 90 DDI)","ddi","d","ddi_score")
        weight("PONDERACIÓN ("+("20" if puesto=="gerente" else "10")+"%)","ddi")
    if puesto=="gerente":
        for group,label,key,pct,kind in (("ROTACIÓN","ROTACIÓN DEL PERSONAL A 30 DÍAS","rotacion",10,"rotation"),("COBERTURA","COBERTURA DEL PERSONAL","cobertura",10,"coverage"),("SUPERVISOR","RESULTADO DE SUPERVISOR","supervisor",15,"supervisor"),("NEGADOS","RESULTADO DE NEGADOS","negados",15,"negados")):
            if key=="supervisor":
                # Toma el resultado final del Scorecard de Supervisor de la misma tienda,
                # periodo y corte: corresponde a su porcentaje final de cumplimiento.
                values=extra.get("supervisor",{}).get("valores",{})
                row(group,label,[values[s]/100 if values.get(s) is not None else None for s in stores],kind,"%")
            else:
                captured(group,label,key,"%",kind)
            weight("PONDERACIÓN ("+str(pct)+"%)",key)
    else:
        if puesto=="supervisor":promo("FINDE","FINDE","30","finde")
        source("% MOD SIN VTA","# DE IDs","ids","n")
        source("","# IDs CON VENTA NETA POSITIVA EN 30 DÍAS","positivos","n")
        source("","# IDs CON VENTA NETA 0 EN 30 DÍAS","cero","n")
        source("","# IDs CON VENTA NETA NEGATIVA EN 30 DÍAS","negativos","n")
        source("","% SIN VENTA NETA 0 EN 30 DÍAS","pct_cero","%","zero")
        weight("PONDERACIÓN ("+("20" if puesto=="supervisor" else "10")+"%)","modelos")
        if puesto=="supervisor":
            captured("ENTREGABLES","ENTREGAS SEMANALES","entregas","n","deliveries")
            weight("PONDERACIÓN (10%)","entregas")
            captured("PRODUCTIVIDAD","PERSONAL DEBAJO DEL 20% DE PRODUCTIVIDAD ESTÁNDAR","productividad","n","productivity")
            weight("PONDERACIÓN (25%)","productividad")
            captured("NEGADOS","RESULTADO DE NEGADOS","negados","%","negados")
            weight("PONDERACIÓN (15%)","negados")
        else:
            captured("ES","CUMPLIMIENTO","es","%","es")
            weight("PONDERACIÓN (10%)","es")
            promo("3X2","3X2","10","tresx2")
    months="ENERO FEBRERO MARZO ABRIL MAYO JUNIO JULIO AGOSTO SEPTIEMBRE OCTUBRE NOVIEMBRE DICIEMBRE".split()
    if rows and rows[-1][1]=="gap":rows.pop()
    t=table("SCORECARD TIENDAS "+VIEWS[puesto][2].upper()+" · "+months[month-1],["",months[month-1]+" "+str(y),*stores,"TOTAL 17 TIENDAS"],["t"]*(n+3),rows)
    t["scorecard_excel"]=True
    t["scorecard_role"]=puesto
    t["note"]="Las filas PONDERACIÓN muestran la aportación real de cada indicador al total. El cumplimiento es la suma de esas aportaciones. En OL, el Excel de referencia documenta sólo 70% de ponderaciones; el 30% restante queda sin asignar hasta contar con el criterio oficial."
    return t
def extra_context(tipo,periodo,puesto,key):
    d=dict(tipo=tipo,periodo=periodo)
    ctx=dict(metric="puesto:"+puesto+":"+key,stores=[r[0] for r in STORES],sha="automatico:"+tipo+":"+periodo)
    return d,ctx
def extras(root,tipo,periodo,puesto):
    return {key:manual.latest(root,*extra_context(tipo,periodo,puesto,key)) for _,key,_ in role_fields(puesto)}
def extra_panel(tipo,periodo,puesto,records,editable):
    from html import escape
    if not editable:return ""
    out=['<section class=panel><details><summary><b>Captura manual · indicadores sin fuente automática</b></summary><p>Porcentajes: escribe 95 para 95%. Productividad: captura el número de colaboradores debajo del estándar. Al guardar, se recalcula la aportación ponderada y el cumplimiento total.</p>']
    for label,key,kind in role_fields(puesto):
        rec=records[key];config=json.dumps(dict(url="/api/reportes-comerciales/scorecard/manual-indicador?"+urlencode(dict(tipo=tipo,periodo=periodo,puesto=puesto,indicador=key)),revision=rec["revision"],fuente="automatico:"+tipo+":"+periodo)).replace("<","\\u003c")
        out.append('<details><summary>'+escape(label)+'</summary><form class=score-extra data-config="'+escape(config,quote=True)+'"><div class=scroll><table><thead><tr><th>Tienda</th><th>Resultado'+(" (%)" if kind=="%" else " (cantidad)")+'</th></tr></thead><tbody>')
        for shop,*_ in STORES:
            val=rec["valores"].get(shop,"")
            out.append('<tr><td>'+escape(shop)+'</td><td><input data-store="'+escape(shop,quote=True)+'" aria-label="'+escape(shop,quote=True)+'" type=number min=0 step="'+("0.0001" if kind=="%" else "1")+'" value="'+escape(str(val),quote=True)+'" placeholder="Pendiente"></td></tr>')
        out.append('</tbody></table></div><button type=submit>Guardar indicador</button><p role=status></p></form></details>')
    out.append('</details></section><script>(function(){document.querySelectorAll(".score-extra").forEach(f=>{const cfg=JSON.parse(f.dataset.config);f.onsubmit=async e=>{e.preventDefault();const b=f.querySelector("button"),s=f.querySelector("[role=status]");b.disabled=true;try{const valores=Object.create(null);f.querySelectorAll("[data-store]").forEach(x=>{valores[x.dataset.store]=x.value===""?null:Number(x.value)});const r=await fetch(cfg.url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision:cfg.revision,fuente:cfg.fuente,valores})});const j=await r.json();if(!r.ok){s.textContent=j.detail||"No se guardó";return}location.reload()}catch(e){s.textContent="No se pudo guardar"}finally{b.disabled=false}}})})();</script>')
    return "".join(out)
def install(m,auth,layout,e):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente";dest=root/"agregado.sqlite";score=root/"scorecard"
    def data(tipo,p,c):
        if not dest.is_file():return None
        try:
            with closing(sqlite3.connect(dest.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:return collect(db,tipo,p,c)
        except ValueError as ex:raise HTTPException(422,str(ex))
    @m.app.get("/reportes-comerciales/scorecard/automatico")
    def page(request:Request,tipo:str="ropa",periodo:str="",corte:str="",puesto:str=""):
        u=auth(m,request)
        puesto=selected_view(tipo,puesto);role=VIEWS[puesto][1];title=VIEWS[puesto][2]
        d=data(tipo,periodo,corte)
        p=d["periodo"] if d else periodo
        nav='<nav><a class=btn href="/reportes-comerciales">Reportes</a><a class=btn href="/reportes-comerciales/administracion">Administración</a><a class=btn href="/reportes-comerciales/scorecard?'+urlencode(dict(tipo=tipo,vista=0 if puesto!="supervisor" else 1))+'">Cierres originales Excel</a></nav>'
        nav+='<nav style="display:flex;flex-wrap:wrap;gap:6px;margin:8px 0" aria-label="Tipo de Scorecard">'+''.join('<a class="btn '+("primary" if key==puesto else "")+'" href="?'+urlencode(dict(tipo=spec[0],puesto=key,periodo=p))+'"'+(' aria-current="page"' if key==puesto else '')+'>'+e(spec[2])+'</a>' for key,spec in VIEWS.items())+'</nav>'
        if not d:return layout("Scorecard",nav+'<h1>Scorecard automático</h1><p class=notice>Sin base comercial publicada. Carga ventas, metas y existencias en Administración.</p>')
        p=d["periodo"];md,v,ctx=manual_context(tipo,p);rec=manual.latest(score,md,ctx)
        # Historico de capturas manuales del modo automático permanece independiente de cierres Excel.
        editable=u["role"] in ("admin","superadmin") and not u.get("view_role") and u.get("real_role",u["role"])==u["role"]
        form='<form class="filters panel"><input type=hidden name=tipo value="'+tipo+'"><input type=hidden name=puesto value="'+puesto+'"><label>Cierre mensual<select name=periodo onchange="this.form.elements.corte.value=\'\'">'+''.join(f'<option {"selected" if x==p else ""}>{e(x)}</option>' for x in sorted(set(d["periodos"]+[p]),reverse=True))+'</select></label><label>Corte del mes<select name=corte><option value="">Último del mes</option>'+''.join(f'<option {"selected" if x==d["cut"] else ""}>{e(x)}</option>' for x in d["cuts"])+'</select></label><button>Consultar</button></form>'
        warnings='<details class=panel><summary><b>Validación de datos · '+str(len(d["warnings"]))+' avisos</b></summary>'+''.join('<p class=notice>'+e(x)+'</p>' for x in d["warnings"])+'</details>'
        panel=manual.panel(md,v,ctx,rec,editable).replace("/api/reportes-comerciales/scorecard/manual","/api/reportes-comerciales/scorecard/manual-auto").replace("El resultado original se conserva. Los puntos son informativos; el cumplimiento y ranking del Excel no se recalculan.","Captura por tienda y mes para esta vista automática. Puntos informativos.").replace("Original Excel","Referencia")
        if puesto=="gerente":panel=""
        extra=extras(score,tipo,p,puesto)
        panel+=extra_panel(tipo,p,puesto,extra,editable)
        params=dict(tipo=tipo,periodo=p,corte=d["cut"],puesto=puesto);links=''.join(f'<a class=btn href="/reportes-comerciales/scorecard/automatico/archivo?{urlencode(dict(params,formato=k))}">Descargar {n}</a>' for k,n in (("pdf","PDF · 1 hoja"),("png","recorte PNG")))
        tag="Mes "+p+" | Ventas "+d["desde"]+" al "+(d["hasta"] or "sin datos")+" | Corte "+(d["cut"] or "sin datos")
        photo_panel=fotos.panel(score,tipo,p,[role],editable)
        return layout("Scorecard automático",nav+'<h1>Scorecard · '+e(title)+'</h1>'+form+matrix_html(fotos.attach(matrix(tipo,d,rec,puesto,extra),score,tipo,p,[role]),tag,links,"")+photo_panel+panel+warnings)
    @m.app.get("/reportes-comerciales/scorecard/automatico/archivo")
    def archivo(request:Request,tipo:str="ropa",periodo:str="",corte:str="",formato:str="pdf",puesto:str=""):
        auth(m,request);puesto=selected_view(tipo,puesto);d=data(tipo,periodo,corte)
        if not d:raise HTTPException(409,"Sin base comercial publicada")
        if formato not in ("pdf","png"):raise HTTPException(422,"Formato inválido")
        md,v,ctx=manual_context(tipo,d["periodo"]);rec=manual.latest(score,md,ctx)
        tag="Mes "+d["periodo"]+" | Ventas hasta "+(d["hasta"] or "sin datos")+" | Corte "+(d["cut"] or "sin datos")
        try:b=(pdf if formato=="pdf" else png)(fotos.attach(matrix(tipo,d,rec,puesto,extras(score,tipo,d["periodo"],puesto)),score,tipo,d["periodo"],[VIEWS[puesto][1]]),tag)
        except ValueError as ex:raise HTTPException(422,str(ex))
        return Response(b,media_type="application/pdf" if formato=="pdf" else "image/png",headers={"Cache-Control":"no-store","Content-Disposition":f'attachment; filename="SCORECARD_{puesto}_{d["periodo"]}.{formato}"'})
    @m.app.post("/api/reportes-comerciales/scorecard/manual-indicador")
    async def capture_indicator(request:Request,tipo:str,periodo:str,puesto:str,indicador:str):
        u=auth(m,request,True)
        if u.get("role") not in ("admin","superadmin") or u.get("view_role") or u.get("real_role",u.get("role"))!=u.get("role"):raise HTTPException(403,"Sin permiso de edición")
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        puesto=selected_view(tipo,puesto)
        allowed={key:kind for _,key,kind in role_fields(puesto)}
        if not period_ok(periodo) or indicador not in allowed or not dest.is_file():raise HTTPException(422,"Indicador o periodo inválido")
        blob=bytearray()
        async for chunk in request.stream():
            blob.extend(chunk)
            if len(blob)>32768:raise HTTPException(413,"Captura demasiado grande")
        try:
            payload=json.loads(blob);values=payload.get("valores",{}) if isinstance(payload,dict) else {}
            if not isinstance(payload,dict) or not isinstance(values,dict) or any(x is not None and (type(x) not in (int,float) or not math.isfinite(x) or x<0 or (allowed[indicador]=="n" and x!=int(x))) for x in values.values()):raise ValueError("Resultado inválido")
            md,ctx=extra_context(tipo,periodo,puesto,indicador)
            score.mkdir(mode=0o700,parents=True,exist_ok=True)
            rev=await run_in_threadpool(manual.save,score,md,ctx,payload,u["username"])
        except (ValueError,UnicodeError) as ex:raise HTTPException(422,str(ex))
        return {"estado":"GUARDADO","revision":rev}
    @m.app.post("/api/reportes-comerciales/scorecard/manual-auto")
    async def capture(request:Request,tipo:str,periodo:str,vista:int=0):
        u=auth(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        if tipo not in FAMILIES or not period_ok(periodo) or vista!=0 or not dest.is_file():raise HTTPException(422,"Periodo o línea inválida")
        blob=bytearray()
        async for chunk in request.stream():
            blob.extend(chunk)
            if len(blob)>32768:raise HTTPException(413,"Captura demasiado grande")
        try:
            payload=json.loads(blob);md,v,ctx=manual_context(tipo,periodo)
            score.mkdir(mode=0o700,parents=True,exist_ok=True)
            rev=await run_in_threadpool(manual.save,score,md,ctx,payload,u["username"])
        except (ValueError,UnicodeError) as ex:raise HTTPException(422,str(ex))
        return {"estado":"GUARDADO","revision":rev}
