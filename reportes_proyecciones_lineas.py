"""Proyecciones originales por línea, independientes de la venta real.
Importación de valores cacheados, sin ejecutar fórmulas ni enlaces externos.
"""
import io,json,os,math,re,zipfile,posixpath,tempfile,threading,shutil,hashlib
from datetime import datetime,timezone,timedelta
from pathlib import Path
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from fastapi import Request,HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from reportes_comprador import read_xml,column_index,NS,RID
from reportes_privados_recortes import table,html as matrix_html,pdf,png
KINDS={"ropa":"Ropa","ol":"Otras Líneas"}
MAX=8*1024*1024
EXPANDED=40*1024*1024
LOCK=threading.Lock()

def cells(z,wb,links,ss,name):
    sheet=next((s for s in wb.findall("x:sheets/x:sheet",NS) if s.attrib["name"].strip().upper()==name),None)
    if sheet is None:raise ValueError("Falta la hoja "+name)
    target=links[sheet.attrib[RID]]
    p=posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/"+target)
    if not p.startswith("xl/worksheets/"):raise ValueError("Referencia inválida")
    root=read_xml(z,p);d={}
    for row in root.findall("x:sheetData/x:row",NS):
        i=int(row.attrib["r"])
        if i>2000:raise ValueError("Detalle excede 2000 filas")
        for c in row.findall("x:c",NS):
            j=column_index(c.attrib["r"])
            if j>100:continue
            v=c.find("x:v",NS);raw=v.text if v is not None else None;typ=c.attrib.get("t","n")
            if typ=="s" and raw is not None:val=ss[int(raw)]
            elif typ=="inlineStr":val="".join(t.text or "" for t in c.findall(".//x:t",NS))
            elif typ=="e":val=raw or "#ERROR"
            elif raw is None:val=None
            elif typ in ("str","d"):val=raw
            else:
                val=float(raw)
                if not math.isfinite(val):raise ValueError("Número inválido")
            if isinstance(val,str) and len(val)>200:raise ValueError("Texto fuera de límite")
            if val is not None:d[i,j]=val
    return d

def parse(blob,kind):
    if kind not in KINDS:raise ValueError("Línea inválida")
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        if len(z.infolist())>400 or sum(x.file_size for x in z.infolist())>EXPANDED:raise ValueError("Excel fuera de límite")
        wb=read_xml(z,"xl/workbook.xml")
        links={r.attrib["Id"]:r.attrib["Target"] for r in read_xml(z,"xl/_rels/workbook.xml.rels") if r.attrib.get("TargetMode")!="External"}
        ss=["".join(t.text or "" for t in item.findall(".//x:t",NS)) for item in read_xml(z,"xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in z.namelist() else []
        s=cells(z,wb,links,ss,"RESUMEN")
        daily=cells(z,wb,links,ss,"DIC" if kind=="ropa" else "DICIEMBRE 26")
    valid={"ROPA DAMA","ROPA CABALLERO","ROPA INFANTIL","LENCERIA"} if kind=="ropa" else {"OTRAS LINEAS"}
    upper=lambda v:str(v or "").strip().upper()
    labels={upper(v) for (i,j),v in s.items() if j==2}
    if not valid.issubset(labels) or (kind=="ol" and "ROPA DAMA" in labels) or (kind=="ropa" and "OTRAS LINEAS" in labels):raise ValueError("El resumen no corresponde a la línea seleccionada")
    tables=[];warnings=[]
    starts=sorted(i for (i,j),v in s.items() if j==3 and "ACUM DIC TOTAL MES" in upper(v))
    if not starts:raise ValueError("No se encontraron bloques de proyección")
    for n,start in enumerate(starts):
        cols=[2]+[j for j in range(3,21) if s.get((start,j)) is not None]
        heads=["GRUPO RLN"]+[str(s[start,j]).replace("\n"," ") for j in cols[1:]]
        ks=["t"]+["%" if "%" in h or "ALCANCE" in upper(h) or "MG COM" in upper(h) else "n" if upper(h)=="EX" else "d" if upper(h) in ("SUG 7","DDI") else "$" for h in heads[1:]]
        rows=[]
        for i in range(start+1,starts[n+1]-3 if n+1<len(starts) else max(k[0] for k in s)+1):
            name=s.get((i,2))
            if "NAVIDAD" in upper(name):
                # Los originales actuales tienen Navidad vacía; no incluir ni errores ni estimaciones.
                if any(isinstance(s.get((i,j)),(int,float)) and abs(s[i,j])>.000001 for j in (3,4,5,6,7,8,13,17,18,19,20)):
                    raise ValueError("Navidad contiene cifras: concilia los totales sin Navidad antes de publicar")
                continue
            if not isinstance(name,str) or not (upper(name) in valid or upper(name).startswith(("SUBTOTAL","TOTAL CC"))):continue
            vals=[s.get((i,j)) for j in cols]
            rows.append((vals,"grand" if upper(name).startswith("TOTAL CC") else "total" if upper(name).startswith("SUBTOTAL") else ""))
        if not rows:raise ValueError("Resumen sin datos")
        title=s.get((start-2,2)) or ("RESUMEN" if n==0 else "ESCENARIO "+str(n+1))
        t=table(str(title)+" · "+KINDS[kind],heads,ks,rows,sem=tuple(j for j,h in enumerate(heads) if "VAR %" in upper(h)),yellow=tuple(j for j,h in enumerate(heads) if upper(h)=="PROY"))
        t["note"]="PROYECCIÓN ORIGINAL · Valores guardados en Excel, no venta real actualizada. Revisar errores y fechas de origen."
        tables.append(t)
    blocks=sorted(i for (i,j),v in daily.items() if j==3 and isinstance(v,(int,float)) and v==2024 and daily.get((i,10))==2025 and daily.get((i,18))==2026)
    def date_text(v):
        if isinstance(v,(int,float)) and 30000<v<70000:return (datetime(1899,12,30)+timedelta(days=v)).strftime("%d/%m/%Y")
        return str(v) if v is not None else None
    if not blocks:raise ValueError("No se encontraron años 2024/2025/2026 en el detalle")
    for n,start in enumerate(blocks):
        end=blocks[n+1]-2 if n+1<len(blocks) else max(k[0] for k in daily)+1
        # El bloque TOONS / NAVIDAD nunca pertenece al detalle mostrado.
        end=min([end]+[i for (i,j),v in daily.items() if j==1 and i>start and "NAVIDAD" in upper(v)])
        group=next((daily[i,1] for i in range(start-1,max(0,start-5),-1) if isinstance(daily.get((i,1)),str)),"DETALLE "+str(n+1))
        if "NAVIDAD" in upper(group):continue
        heads=["DÍA","Total Pzas","Total $","DÍA","Total Pzas","Total $","DÍA","Total Pzas","Total $"]
        rows=[]
        for i in range(start+2,end):
            d24=daily.get((i,3));d25=daily.get((i,10));d26=daily.get((i,18))
            if not d24 and not d25 and upper(d26)=="VTA ACUM":d24=d25=d26="VENTA ACUMULADA"
            elif not d24 and not d25 and not d26 and i==start+34 and isinstance(daily.get((i,5)),(int,float)) and isinstance(daily.get((i,20)),(int,float)):d24=d25=d26="TOTAL"
            if not d24 or not (isinstance(d24,str) and re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}",d24) or upper(d24) in ("TOTAL","VENTA ACUMULADA") or isinstance(d24,(int,float)) and 30000<d24<70000):continue
            vals=[date_text(d24),daily.get((i,4)),daily.get((i,5)),date_text(d25),daily.get((i,11)),daily.get((i,12)),date_text(d26),daily.get((i,19)),daily.get((i,20))]
            if isinstance(vals[6],str) and vals[6].endswith("/2025") and upper(d24)!="TOTAL":
                if "Fechas 2026" not in warnings:warnings.append("Fechas 2026")
            rows.append((vals,"grand" if upper(d24)=="TOTAL" else ""))
        if rows:
            t=table("DETALLE DIARIO · "+str(group),heads,["t","n","$"]*3,rows,[("2024",3),("2025",3),("2026 · FUENTE / PROYECCIÓN",3)])
            t["note"]="PROYECCIÓN ORIGINAL · Fechas y cifras tal como constan en el Excel; 2026 incluye estimaciones."
            tables.append(t)
    if "Fechas 2026" in warnings:warnings=["El bloque encabezado 2026 contiene fechas 2025. Se muestran las fechas originales; no se consideran ventas reales."]
    if any(isinstance(v,str) and v.startswith(("#DIV/0!","#REF!","#VALUE!","#N/A")) for t in tables for row,_ in t["rows"] for v in row):warnings.append("El archivo contiene errores de fórmula en las filas incluidas; se conservan como alertas de origen.")
    warnings.append("Navidad / Toons Navidad excluidos del resumen y del detalle diario.")
    warnings.append("Proyecciones de diciembre de 2026 según el Excel original. Sin recálculo automático con las ventas actuales.")
    return dict(schema=1,tipo=kind,tablas=tables,advertencias=warnings)

def save(root,kind,blob,name,actor,replace):
    data=parse(blob,kind);root.mkdir(mode=0o700,parents=True,exist_ok=True)
    path=root/(kind+".json")
    if path.exists() and not replace:raise ValueError("Autoriza sustituir esta línea")
    if shutil.disk_usage(root).free<200*1024*1024+len(blob)*2:raise ValueError("Espacio insuficiente")
    data.update(archivo=Path(name).name[:180],sha256=hashlib.sha256(blob).hexdigest(),cargado=datetime.now(timezone.utc).isoformat(),actor=actor)
    fd,tmp=tempfile.mkstemp(dir=root,prefix="proy-",suffix=".tmp")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:json.dump(data,f,ensure_ascii=False,allow_nan=False);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:Path(tmp).unlink(missing_ok=True)
    return data

def install(m,auth,layout,e,allow_import=True):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente"/"proyecciones"
    def get(tipo):
        if tipo not in KINDS:raise HTTPException(422,"Línea inválida")
        path=root/(tipo+".json")
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    @m.app.get("/reportes-comerciales/proyecciones")
    def page(request:Request,tipo:str="ropa",vista:int=0):
        auth(m,request);data=get(tipo)
        nav='<nav><a class=btn href="/reportes-comerciales">Reportes</a><a class=btn href="/reportes-comerciales/administracion">Administración</a>'+''.join(f'<a class="btn {"primary" if k==tipo else ""}" href="/reportes-comerciales/proyecciones?tipo={k}">{e(v)}</a>' for k,v in KINDS.items())+'</nav>'
        out=nav+'<h1>Proyecciones · '+e(KINDS[tipo])+'</h1>'
        if not allow_import:out+='<p class=notice>Referencia histórica, no fuente activa. Consulta Proyecciones desde la base central.</p>'
        if not data:return layout("Proyecciones",out+'<section class=panel>Sin archivo publicado para esta línea. <a class="btn primary" href="/reportes-comerciales/administracion">Cargar Excel original</a></section>')
        ts=data["tablas"]
        if not 0<=vista<len(ts):raise HTTPException(422,"Vista inválida")
        out+='<p class=muted>Fuente: '+e(data["archivo"])+'</p>'+''.join('<p class=notice>'+e(v)+'</p>' for v in data["advertencias"])
        tabs=''.join(f'<a class="btn {"primary" if i==vista else ""}" href="/reportes-comerciales/proyecciones?{urlencode(dict(tipo=tipo,vista=i))}">{e(t["title"])}</a>' for i,t in enumerate(ts))
        links=''.join(f'<a class=btn href="/reportes-comerciales/proyecciones/archivo?{urlencode(dict(tipo=tipo,vista=vista,formato=k))}">Descargar {v}</a>' for k,v in (("pdf","PDF · 1 hoja"),("png","PNG")))
        return layout("Proyecciones",out+matrix_html(ts[vista],"Diciembre 2026 · "+KINDS[tipo]+" | "+data["archivo"],links,tabs))
    @m.app.get("/reportes-comerciales/proyecciones/archivo")
    def archivo(request:Request,tipo:str="ropa",vista:int=0,formato:str="pdf"):
        auth(m,request);data=get(tipo)
        if not data:raise HTTPException(409,"Sin archivo publicado")
        if formato not in ("pdf","png") or not 0<=vista<len(data["tablas"]):raise HTTPException(422,"Vista o formato inválido")
        try:b=(pdf if formato=="pdf" else png)(data["tablas"][vista],"Diciembre 2026 · "+KINDS[tipo])
        except ValueError as ex:raise HTTPException(422,str(ex))
        return Response(b,media_type="application/pdf" if formato=="pdf" else "image/png",headers={"Cache-Control":"no-store","Content-Disposition":f'attachment; filename="PROYECCION_{tipo}_{vista+1}.{formato}"'})
    @m.app.post("/api/reportes-comerciales/proyecciones/cargar")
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
            return {"estado":"INCORPORADO_REVISION","vistas":len(d["tablas"])}
        finally:LOCK.release()
