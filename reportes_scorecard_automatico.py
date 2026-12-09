"""Scorecard calculado desde la base comercial privada. No sustituye cierres oficiales."""
from calendar import monthrange
from datetime import date,timedelta
from pathlib import Path
from contextlib import closing
from urllib.parse import urlencode
import sqlite3,json,re,math
from fastapi import Request,HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from reportes_privados_recortes import table,html as matrix_html,pdf,png,fmt
import reportes_scorecard_manual as manual
import reportes_scorecard_fotos as fotos

STORES=[("IZTAPALAPA","IZT"),("PUEBLA","PUE"),("VALLEJO","VAL"),("TOLUCA","TOL"),("ECATEPEC","ECA"),("ARCO NORTE","ARC"),("IXTAPALUCA","IXT"),("CENTRO HISTORICO","CEN","CENTRO","C.H"),("QUERETARO","QUE"),("NAUCALPAN","NAU"),("OLIVAR DEL CONDE","OLI","OLIVAR"),("LEON","LEO"),("GUADALAJARA","GUA","GUADALAJARA ATEMAJAC","ATEMAJAC"),("GUADALAJARA MIRAVALLE","MIR","MIRAVALLE"),("AGUASCALIENTES","AGU","AGS"),("VERACRUZ","VER"),("PUEBLA SUR","PUE SUR")]
ALIASES={x:r[0] for r in STORES for x in r}
FAMILIES={"ropa":"ROPA","ol":"OTROS"}
def canonical(s):return ALIASES.get(str(s).strip().upper(),str(s).strip().upper())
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
    periodo=periodo or (latest[:7] if latest else periods[0] if periods else "")
    if not period_ok(periodo):raise ValueError("Periodo inválido")
    y,m=map(int,periodo.split("-"));a=date(y,m,1);b=date(y,m,monthrange(y,m)[1])
    ds=[r[0] for r in db.execute("SELECT DISTINCT fecha FROM v WHERE familia=? AND fecha BETWEEN ? AND ? ORDER BY fecha",(family,a.isoformat(),b.isoformat()))]
    end=date.fromisoformat(ds[-1]) if ds else None
    coverage=bool(end and len(ds)==(end-a).days+1)
    complete=coverage and end==b
    prior_a=date(y-1,m,1);prior_b=date(y-1,m,min(end.day,monthrange(y-1,m)[1])) if end else None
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
    models={canonical(r[4]):r[5:] for r in sc.get("modelos",[]) if r[0]==cut and r[3]==family}
    records=[]
    for s,*_ in STORES:
        v=current.get(s);o=old.get(s);goal=targets.get(s);ex,sug,bad=stock.get(s,(None,None,None));ddi=divide(ex,sug) if not bad else None
        n,pos,zero,neg=models.get(s,(None,None,None,None));var=divide(v,o) if coverage and oldcomplete else None
        records.append(dict(tienda=s,venta=v,anterior=o,meta=goal,crecimiento=var-1 if var is not None else None,cumplimiento=divide(v,goal) if coverage else None,existencia=ex,sug7=sug,ddi=ddi,ids=n,positivos=pos,cero=zero,negativos=neg,pct_cero=divide(zero,n)))
    warnings=[]
    if not end:warnings.append("Sin venta cargada en el mes: no se reutilizan ventas de otro cierre.")
    elif not complete:warnings.append("Periodo parcial o con faltantes: "+str(len(ds))+" días cargados. Comparativo sólo si coincide el rango; no es cierre.")
    if not cut:warnings.append("Sin inventario del mes: no se usa otro corte.")
    elif meta.get("corte_provisional"):warnings.append("Corte de inventario provisional; DDI informativo.")
    if targets.get("CIA") is not None:warnings.append("Meta compañía: "+fmt(targets["CIA"],"$")+". Incluye un ámbito distinto al de las 17 tiendas; no se reparte ni se compara con su subtotal.")
    if not all(r["meta"] is not None for r in records):warnings.append("Faltan metas por tienda para este mes. No se infieren a partir de compañía.")
    if not models:warnings.append("Sin conteo detallado de IDs para este corte.")
    else:warnings.append("IDs con existencia física positiva, venta neta de los 30 días previos al corte. Cero y negativo separados; no excluye nuevas llegadas. Criterio de evaluación pendiente.")
    warnings.append("Sin score integral automático: asistencia, rotación, cobertura, ES, entregables, productividad y negados requieren fuentes correspondientes; las ponderaciones originales tienen inconsistencias.")
    warnings.append("Venta y meta según las fuentes; pendiente validar base de IVA y alcance antes de puntuar.")
    return dict(periodo=periodo,periodos=periods,cuts=cuts,cut=cut,desde=a.isoformat(),hasta=end.isoformat() if end else "",records=records,warnings=warnings,complete=complete,meta_cia=targets.get("CIA"))
def manual_context(tipo,periodo):
    metric="FINDE" if tipo=="ropa" else "3x2"
    v=dict(rol="Supervisor")
    d=dict(tipo=tipo,periodo=periodo,sha256="automatico:"+tipo+":"+periodo,vistas=[v])
    ctx=dict(metric=metric,index=0,stores=[r[0] for r in STORES],original=[None]*len(STORES),sha=d["sha256"])
    return d,v,ctx
def matrix(tipo,data,record):
    rs=data["records"];stores=[r["tienda"] for r in rs];metric="FINDE" if tipo=="ropa" else "3x2"
    fields=[("Venta año anterior","anterior","$"),("Venta neta actual","venta","$"),("% crecimiento","crecimiento","%"),("Meta mensual","meta","$"),("% alcance de meta","cumplimiento","%"),("Existencia física","existencia","n"),("SUG 7","sug7","d"),("DDI S7","ddi","d"),("IDs con existencia","ids","n"),("IDs con venta neta positiva 30d","positivos","n"),("IDs con venta neta cero 30d","cero","n"),("IDs con venta neta negativa 30d","negativos","n"),("% IDs sin venta neta (cero)","pct_cero","%")]
    vals={k:add([r[k] for r in rs]) for k in ("anterior","venta","meta","existencia","sug7","ids","positivos","cero","negativos")}
    g=divide(vals["venta"],vals["anterior"]);vals["crecimiento"]=g-1 if g is not None and all(r["crecimiento"] is not None for r in rs) else None
    vals["cumplimiento"]=divide(vals["venta"],vals["meta"]) if all(r["cumplimiento"] is not None for r in rs) else None
    vals["ddi"]=divide(vals["existencia"],vals["sug7"]) if all(r["ddi"] is not None for r in rs) else None
    vals["pct_cero"]=divide(vals["cero"],vals["ids"])
    rows=[([label,*[fmt(r[k],kind) for r in rs],fmt(vals[k],kind)],"total" if k in ("cumplimiento","ddi","pct_cero") else "") for label,k,kind in fields]
    captured=[record["valores"].get(s) for s in stores]
    rows.append(([metric+" · RESULTADO MANUAL",*[f"{x:g}%" if x is not None else "Pendiente" for x in captured],None],"total"))
    rows.append(([metric+" · PUNTOS INFORMATIVOS",*[str(manual.points(metric,x)) if x is not None else None for x in captured],None],""))
    t=table("SCORECARD "+("ROPA" if tipo=="ropa" else "OL")+" · INDICADORES AUTOMÁTICOS",["INDICADOR",*stores,"TOTAL 17 TIENDAS"],["t"]*(len(stores)+2),rows)
    t["note"]="REVISIÓN · Ventas, metas, existencia e IDs según fuentes disponibles. FINDE/3x2 manual. Sin score integral oficial."
    return t
def install(m,auth,layout,e):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente";dest=root/"agregado.sqlite";score=root/"scorecard"
    def data(tipo,p,c):
        if not dest.is_file():return None
        try:
            with closing(sqlite3.connect(dest.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:return collect(db,tipo,p,c)
        except ValueError as ex:raise HTTPException(422,str(ex))
    @m.app.get("/reportes-comerciales/scorecard/automatico")
    def page(request:Request,tipo:str="ropa",periodo:str="",corte:str=""):
        u=auth(m,request)
        if tipo not in FAMILIES:raise HTTPException(422,"Línea inválida")
        d=data(tipo,periodo,corte)
        nav='<nav><a class=btn href="/reportes-comerciales">Reportes</a><a class=btn href="/reportes-comerciales/administracion">Administración</a><a class="btn '+("primary" if tipo=="ropa" else "")+'" href="?tipo=ropa">Ropa</a><a class="btn '+("primary" if tipo=="ol" else "")+'" href="?tipo=ol">OL</a><a class=btn href="/reportes-comerciales/scorecard?tipo='+tipo+'">Cierres originales Excel</a></nav>'
        if not d:return layout("Scorecard",nav+'<h1>Scorecard automático</h1><p class=notice>Sin base comercial publicada. Carga ventas, metas y existencias en Administración.</p>')
        p=d["periodo"];md,v,ctx=manual_context(tipo,p);rec=manual.latest(score,md,ctx)
        # Historico de capturas manuales del modo automático permanece independiente de cierres Excel.
        editable=u["role"] in ("admin","superadmin") and not u.get("view_role") and u.get("real_role",u["role"])==u["role"]
        form='<form class="filters panel"><input type=hidden name=tipo value="'+tipo+'"><label>Cierre mensual<select name=periodo onchange="this.form.elements.corte.value=\'\'">'+''.join(f'<option {"selected" if x==p else ""}>{e(x)}</option>' for x in sorted(set(d["periodos"]+[p]),reverse=True))+'</select></label><label>Corte del mes<select name=corte><option value="">Último del mes</option>'+''.join(f'<option {"selected" if x==d["cut"] else ""}>{e(x)}</option>' for x in d["cuts"])+'</select></label><button>Consultar</button></form>'
        warnings=''.join('<p class=notice>'+e(x)+'</p>' for x in d["warnings"])
        panel=manual.panel(md,v,ctx,rec,editable).replace("/api/reportes-comerciales/scorecard/manual","/api/reportes-comerciales/scorecard/manual-auto").replace("El resultado original se conserva. Los puntos son informativos; el cumplimiento y ranking del Excel no se recalculan.","Captura por tienda y mes para esta vista automática. Puntos informativos.").replace("Original Excel","Referencia")
        params=dict(tipo=tipo,periodo=p,corte=d["cut"]);links=''.join(f'<a class=btn href="/reportes-comerciales/scorecard/automatico/archivo?{urlencode(dict(params,formato=k))}">Descargar {n}</a>' for k,n in (("pdf","PDF · 1 hoja"),("png","recorte PNG")))
        tag="Mes "+p+" | Ventas "+d["desde"]+" al "+(d["hasta"] or "sin datos")+" | Corte "+(d["cut"] or "sin datos")
        photo_panel=fotos.panel(score,tipo,p,fotos.ROLES[tipo],editable)
        return layout("Scorecard automático",nav+'<h1>Scorecard automático</h1>'+form+warnings+photo_panel+panel+matrix_html(fotos.attach(matrix(tipo,d,rec),score,tipo,p,fotos.ROLES[tipo]),tag,links,""))
    @m.app.get("/reportes-comerciales/scorecard/automatico/archivo")
    def archivo(request:Request,tipo:str="ropa",periodo:str="",corte:str="",formato:str="pdf"):
        auth(m,request);d=data(tipo,periodo,corte)
        if not d:raise HTTPException(409,"Sin base comercial publicada")
        if formato not in ("pdf","png"):raise HTTPException(422,"Formato inválido")
        md,v,ctx=manual_context(tipo,d["periodo"]);rec=manual.latest(score,md,ctx)
        tag="Mes "+d["periodo"]+" | Ventas hasta "+(d["hasta"] or "sin datos")+" | Corte "+(d["cut"] or "sin datos")
        try:b=(pdf if formato=="pdf" else png)(fotos.attach(matrix(tipo,d,rec),score,tipo,d["periodo"],fotos.ROLES[tipo]),tag)
        except ValueError as ex:raise HTTPException(422,str(ex))
        return Response(b,media_type="application/pdf" if formato=="pdf" else "image/png",headers={"Cache-Control":"no-store","Content-Disposition":f'attachment; filename="SCORECARD_AUTO_{tipo}_{d["periodo"]}.{formato}"'})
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
