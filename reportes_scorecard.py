"""Scorecard privado por línea, periodo y puesto, con valores originales de Excel."""
import io,json,math,os,re,zipfile,posixpath,tempfile,shutil,hashlib,threading,unicodedata
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from fastapi import Request,HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from reportes_comprador import read_xml,NS,RID
from reportes_proyecciones_lineas import cells
from reportes_privados_recortes import table,html as matrix_html,pdf,png,fmt
import reportes_scorecard_manual as manual
import reportes_scorecard_fotos as fotos
KINDS={"ropa":"Ropa","ol":"OL"}
MONTHS="ENERO FEBRERO MARZO ABRIL MAYO JUNIO JULIO AGOSTO SEPTIEMBRE OCTUBRE NOVIEMBRE DICIEMBRE".split()
MAX=8*1024*1024
LOCK=threading.Lock()
def norm(v):
    return " ".join(unicodedata.normalize("NFKD",str(v or "")).encode("ascii","ignore").decode().upper().split())
def period(title,header):
    t=norm(title);h=norm(header)
    month=next((i+1 for i,x in enumerate(MONTHS) if re.search(r"\b"+x+r"\b",t)),None)
    year=re.search(r"\b(20\d{2})\b",h)
    if isinstance(header,(int,float)) and 30000<header<70000:
        dt=datetime(1899,12,30)+timedelta(days=header)
        if month!=dt.month:raise ValueError("Mes del título y fecha no coinciden")
        return f"{dt.year:04d}-{month:02d}"
    if not month or not year or MONTHS[month-1] not in h:raise ValueError("No se reconoce mes/año del cierre")
    return f"{int(year.group(1)):04d}-{month:02d}"
def row_format(label,group):
    n=norm(label)
    if n in ("CLUSTER","PUESTO","RANKING","RANKIN"):return "t"
    if n.startswith(("PONDERACION","PORCENTAJE","VARIACION","%","CUMPLIMIENTO")) or n in ("ROTACION DEL PERSONAL A 30 DIAS","COBERTURA DEL PERSONAL","RESULTADO DE SUPERVISOR","RESULTADO DE NEGADOS","RESULTADO FINDE") or n.startswith("RESULTADO FINDE SEM"):return "%"
    if n.startswith(("VENTA 20","PRESUPUESTO","DIFERENCIA")):return "$"
    if n.startswith(("SUG 7","DDI")):return "d"
    return "n"
def parse(blob,tipo):
    if tipo not in KINDS:raise ValueError("Selecciona Ropa u OL")
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        if len(z.infolist())>500 or sum(x.file_size for x in z.infolist())>40*1024*1024:raise ValueError("Excel fuera de límite")
        wb=read_xml(z,"xl/workbook.xml")
        links={r.attrib["Id"]:r.attrib["Target"] for r in read_xml(z,"xl/_rels/workbook.xml.rels") if r.attrib.get("TargetMode")!="External"}
        ss=["".join(t.text or "" for t in item.findall(".//x:t",NS)) for item in read_xml(z,"xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in z.namelist() else []
        selected=[("SCORECARD GERENTE","Gerente"),("SCORECARD SUPERVISOR","Supervisor")] if tipo=="ropa" else [(s.attrib["name"],"Supervisor") for s in wb.findall("x:sheets/x:sheet",NS) if s.attrib.get("state","visible")=="visible" and norm(s.attrib["name"]).startswith("SEM ")]
        if len(selected)!=(2 if tipo=="ropa" else 1):raise ValueError("Hojas de Scorecard no reconocidas")
        tables=[];periods=set();alerts=[]
        for name,role in selected:
            d=cells(z,wb,links,ss,name.upper())
            title=str(d.get((1,3),""))
            if not norm(title).startswith("SCORECARD TIENDAS "+("ROPA" if tipo=="ropa" else "OTRAS LINEAS")):raise ValueError("La hoja no corresponde a la línea")
            sh=next(s for s in wb.findall("x:sheets/x:sheet",NS) if s.attrib["name"].strip().upper()==name.upper())
            target=links[sh.attrib[RID]];path=posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/"+target)
            root=read_xml(z,path);hidden={int(row.attrib["r"]) for row in root.findall("x:sheetData/x:row",NS) if row.attrib.get("hidden")=="1"}
            header=3 if name=="SCORECARD SUPERVISOR" else 2
            periods.add(period(title,d.get((header,3))))
            last=22 if tipo=="ropa" else 21
            cols=[j for j in range(4,21) if isinstance(d.get((header,j)),str) and d[header,j].strip()]+[last]
            if len(cols)<2 or norm(d.get((header,last)))!=("TOTAL ROPA" if tipo=="ropa" else "TOTAL OL"):raise ValueError("No se reconoce total de la línea")
            heads=["INDICADOR"]+[str(d[header,j]).strip() for j in cols]
            if len(set(map(norm,heads)))!=len(heads):raise ValueError("Tiendas repetidas")
            rows=[];group="";errors=0;score=None;weights=[]
            for i in range(header+1,max(k[0] for k in d)+1):
                if d.get((i,1)):group=str(d[i,1]).strip()
                label=d.get((i,3))
                if i in hidden or not isinstance(label,str) or not label.strip():continue
                label=label.strip();n=norm(label)
                if n in ("NOMINA","NOMBRE:","NOMBRE","SUPERVISOR","ANTIGUEDAD:","ANTIGUEDAD"):continue
                if not any(d.get((i,j)) is not None for j in cols) and not (role=="Supervisor" and n.startswith("RESULTADO FINDE")):continue
                k=row_format(label,group);vals=[]
                for j in cols:
                    v=d.get((i,j))
                    if isinstance(v,str) and v.startswith(("#DIV/0!","#N/A","#VALUE!","#REF!","#NAME?","#NUM!","#NULL!")):errors+=1
                    vals.append(fmt(v,k) if v is not None else None)
                if n.startswith("PORCENTAJE CUMPLIMIENTO"):
                    score=d.get((i,last));rowkind="grand"
                elif n.startswith("PONDERACION"):
                    weights.append(label);rowkind="total"
                else:rowkind=""
                prefix=group+" · " if group and (i>header+8) and not n.startswith(("RANKING","PORCENTAJE CUMPLIMIENTO")) else ""
                rows.append(([prefix+label,*vals],rowkind))
            if score is None or not weights:raise ValueError("Falta cumplimiento o ponderación")
            t=table(title+" · "+role,heads,["t"]*len(heads),rows)
            t["note"]="SCORECARD ORIGINAL · Resultados guardados por Excel. Sin recálculo ni datos personales de nómina."
            tables.append(dict(rol=role,tabla=t,score=score,ponderaciones=weights,errores=errors,tiendas=len(cols)-1))
            if errors:alerts.append(role+": "+str(errors)+" celdas con errores de fórmula visibles; conservadas como origen.")
        if len(periods)!=1:raise ValueError("Los puestos no corresponden al mismo cierre")
    alerts+=["Resultados y ponderaciones originales, sin homologar ni recalcular. Los archivos tienen fórmulas de total y reglas que requieren conciliación.", "No se publican nómina, nombre ni antigüedad; se conservan tienda, puesto y cluster."]
    return dict(schema=1,tipo=tipo,periodo=periods.pop(),vistas=tables,advertencias=alerts)
def save(root,tipo,blob,name,actor,replace):
    d=parse(blob,tipo);folder=root/tipo;folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    path=folder/(d["periodo"]+".json")
    if path.exists() and not replace:raise ValueError("Este cierre ya existe. Autoriza sustituir sólo ese periodo y línea.")
    if shutil.disk_usage(folder).free<200*1024*1024+len(blob)*2:raise ValueError("Espacio insuficiente")
    d.update(archivo=Path(name).name[:180],sha256=hashlib.sha256(blob).hexdigest(),cargado=datetime.now(timezone.utc).isoformat(),actor=actor)
    fd,tmp=tempfile.mkstemp(dir=folder,prefix="score-",suffix=".tmp")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:json.dump(d,f,ensure_ascii=False,allow_nan=False);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:Path(tmp).unlink(missing_ok=True)
    return d
def install(m,auth,layout,e,allow_import=True):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente"/"scorecard"
    fotos.install(m,auth,root)
    def get(tipo,periodo):
        if tipo not in KINDS:raise HTTPException(422,"Línea inválida")
        if periodo and not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])",periodo):raise HTTPException(422,"Periodo inválido")
        folder=root/tipo
        periods=sorted((p.stem for p in folder.glob("20??-??.json")),reverse=True)
        from reportes_periodo_vigente import month
        periodo=periodo or month()
        return (json.loads((folder/(periodo+".json")).read_text(encoding="utf-8")) if periodo in periods else None),periods
    @m.app.get("/reportes-comerciales/scorecard")
    def page(request:Request,tipo:str="ropa",periodo:str="",vista:int=0):
        from reportes_periodo_vigente import month
        periodo=periodo or month()
        u=auth(m,request);d,periods=get(tipo,periodo)
        periods=sorted(set(periods+[periodo,month()]),reverse=True)
        nav='<nav><a class=btn href="/reportes-comerciales">Reportes</a><a class=btn href="/reportes-comerciales/administracion">Administración</a>'+''.join(f'<a class="btn {"primary" if k==tipo else ""}" href="/reportes-comerciales/scorecard?tipo={k}">{e(v)}</a>' for k,v in KINDS.items())+'</nav>'
        out=nav+'<h1>Scorecard · '+e(KINDS[tipo])+'</h1>'+'<p><a class="btn primary" href="/reportes-comerciales/scorecard/automatico?tipo='+tipo+'">Scorecard automático · Ventas, metas y existencias</a></p>'
        if not d:
            out+='<form class="filters panel"><input type=hidden name=tipo value="'+e(tipo)+'"><label>Cierre mensual<select name=periodo>'+''.join(f'<option {"selected" if p==periodo else ""}>{e(p)}</option>' for p in periods)+'</select></label><button>Consultar</button></form>'
            return layout("Scorecard",out+'<section class=panel>Sin cierre publicado para esta línea y periodo. <a class="btn primary" href="/reportes-comerciales/administracion">Cargar Excel original</a></section>')
        if not 0<=vista<len(d["vistas"]):raise HTTPException(422,"Vista inválida")
        v=d["vistas"][vista];periodo=d["periodo"]
        ctx=manual.context(d,v,norm);record=manual.latest(root,d,ctx)
        can_write=u["role"] in ("admin","superadmin") and not u.get("view_role") and u.get("real_role",u["role"])==u["role"]
        out+='<form class="filters panel"><input type=hidden name=tipo value="'+e(tipo)+'"><label>Cierre mensual<select name=periodo>'+''.join(f'<option {"selected" if p==periodo else ""}>{e(p)}</option>' for p in periods)+'</select></label><button>Consultar</button></form>'
        out+='<div class=cards><div class=card>Cumplimiento total publicado<b>'+e(fmt(v["score"],"%"))+'</b></div><div class=card>Tiendas<b>'+str(v["tiendas"])+'</b></div><div class=card>Cierre<b>'+e(periodo)+'</b></div></div><p class=muted>Fuente: '+e(d["archivo"])+'</p>'
        out+=''.join('<p class=notice>'+e(a)+'</p>' for a in d["advertencias"])
        tabs=''.join(f'<a class="btn {"primary" if i==vista else ""}" href="/reportes-comerciales/scorecard?{urlencode(dict(tipo=tipo,periodo=periodo,vista=i))}">{e(t["rol"])}</a>' for i,t in enumerate(d["vistas"]))
        links=''.join(f'<a class=btn href="/reportes-comerciales/scorecard/archivo?{urlencode(dict(tipo=tipo,periodo=periodo,vista=vista,formato=k))}">Descargar {name}</a>' for k,name in (("pdf","PDF · 1 hoja"),("png","recorte PNG")))
        out+=fotos.panel(root,tipo,periodo,[v["rol"]],can_write)+manual.panel(d,v,ctx,record,can_write)
        return layout("Scorecard",out+matrix_html(fotos.attach(manual.matrix(v,ctx,record),root,tipo,periodo,[v["rol"]]),"Cierre "+periodo+" | "+v["rol"]+" | "+d["archivo"],links,tabs))
    @m.app.get("/reportes-comerciales/scorecard/archivo")
    def archivo(request:Request,tipo:str="ropa",periodo:str="",vista:int=0,formato:str="pdf"):
        auth(m,request);d,_=get(tipo,periodo)
        if not d:raise HTTPException(409,"Sin cierre publicado")
        if formato not in ("pdf","png") or not 0<=vista<len(d["vistas"]):raise HTTPException(422,"Vista o formato inválido")
        v=d["vistas"][vista]
        ctx=manual.context(d,v,norm);record=manual.latest(root,d,ctx)
        try:b=(pdf if formato=="pdf" else png)(fotos.attach(manual.matrix(v,ctx,record),root,tipo,d["periodo"],[v["rol"]]),"Cierre "+d["periodo"]+" | "+v["rol"])
        except ValueError as ex:raise HTTPException(422,str(ex))
        return Response(b,media_type="application/pdf" if formato=="pdf" else "image/png",headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Content-Disposition":f'attachment; filename="SCORECARD_{tipo}_{d["periodo"]}_{vista+1}.{formato}"'})
    @m.app.post("/api/reportes-comerciales/scorecard/manual")
    async def capture(request:Request,tipo:str,periodo:str,vista:int):
        u=auth(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        if not periodo:raise HTTPException(422,"Periodo requerido")
        blob=bytearray()
        async for chunk in request.stream():
            blob.extend(chunk)
            if len(blob)>32768:raise HTTPException(413,"Captura demasiado grande")
        try:payload=json.loads(blob)
        except (ValueError,UnicodeError):raise HTTPException(422,"Captura inválida")
        if not LOCK.acquire(False):raise HTTPException(409,"Otra carga o captura en curso")
        try:
            d,_=get(tipo,periodo)
            if not d or not 0<=vista<len(d["vistas"]):raise HTTPException(422,"Cierre o vista inválida")
            ctx=manual.context(d,d["vistas"][vista],norm)
            if not ctx:raise HTTPException(422,"Indicador no habilitado en esta vista")
            try:revision=await run_in_threadpool(manual.save,root,d,ctx,payload,u["username"])
            except ValueError as ex:raise HTTPException(422,str(ex))
            return {"estado":"GUARDADO","revision":revision}
        finally:LOCK.release()
    @m.app.post("/api/reportes-comerciales/scorecard/cargar")
    async def upload(request:Request,tipo:str,nombre:str,reemplazar:bool=False):
        u=auth(m,request,True)
        if not allow_import:raise HTTPException(410,"Fuente histórica de referencia; actualiza ventas, metas y existencias en el centro de carga central.")
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        if tipo not in KINDS or not nombre.lower().endswith(".xlsx"):raise HTTPException(422,"Selecciona línea y Excel")
        try:n=int(request.headers.get("content-length","0"))
        except ValueError:raise HTTPException(422,"Tamaño inválido")
        if not 0<n<=MAX:raise HTTPException(413,"Excel máximo 8 MB")
        if not LOCK.acquire(False):raise HTTPException(409,"Otra carga en curso")
        try:
            blob=bytearray()
            async for chunk in request.stream():
                blob.extend(chunk)
                if len(blob)>n:raise HTTPException(413,"Tamaño fuera de límite")
            if len(blob)!=n:raise HTTPException(422,"Archivo incompleto")
            try:d=await run_in_threadpool(save,root,tipo,bytes(blob),nombre,u["username"],reemplazar)
            except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,zipfile.BadZipFile,ET.ParseError) as ex:raise HTTPException(422,"Carga rechazada: "+str(ex)[:180])
            return {"estado":"INCORPORADO_REVISION","periodo":d["periodo"],"vistas":len(d["vistas"])}
        finally:LOCK.release()
