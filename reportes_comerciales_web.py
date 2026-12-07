"""Integración de laboratorio con autenticación nativa de Operaciones Ropa.

Deshabilitada por defecto. No publica datos sin sesión y no usa la base operativa.
Antes de activar: configurar directorio privado persistente, alcance y origen HTTPS.
"""
from contextlib import closing
from pathlib import Path
from datetime import date
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import zipfile

from fastapi import Request, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

READ_ROLES=("superadmin","admin","director")
WRITE_ROLES=("superadmin","admin")
LOCK=threading.Lock()
MAX_UPLOAD=85*1024*1024

def actor(web,request,write=False):
    u=web.require_user(request,roles=WRITE_ROLES if write else READ_ROLES)
    if u.get("must_change_password"):raise HTTPException(403,"Actualizar contraseña")
    if write and (u.get("view_role") or u.get("real_role",u["role"])!=u["role"]):
        raise HTTPException(403,"No se permite cargar desde vista previa")
    return u

def origin_guard(request,origin):
    if not origin or request.headers.get("origin","").rstrip("/")!=origin.rstrip("/"):
        raise HTTPException(403,"Origen de carga no autorizado")

def install(web, *, enabled=None):
    if enabled is None:enabled=os.environ.get("REPORTES_COMERCIALES_ENABLED")=="1"
    if not enabled:return
    from reportes_comerciales_cargas import importar,cobertura
    from reportes_comerciales_lote import autorizaciones
    from reportes_comerciales_orquestador import config,generar
    from reportes_comerciales_exportacion import REPORTS,catalogo,exportar_excel,exportar_pdf
    from reportes_comerciales_pdf import disponible,renderizar
    root_str=os.environ.get("REPORTES_COMERCIALES_DATA","")
    scope=os.environ.get("REPORTES_COMERCIALES_ALCANCE","").strip()
    origin=os.environ.get("REPORTES_COMERCIALES_ORIGIN","").rstrip("/")
    if not root_str or not scope or not origin.startswith("https://"):
        raise RuntimeError("Configurar REPORTES_COMERCIALES_DATA, ALCANCE y ORIGIN HTTPS")
    root=Path(root_str).resolve()
    # El directorio se crea como hijo privado de la raíz de datos, nunca se utiliza
    # la SQLite operativa ni se sirve contenido por rutas estáticas.
    if root in (Path("/"),Path("/var"),Path("/var/data"),Path("/app")):
        raise RuntimeError("Directorio comercial independiente requerido")
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    dbpath=root/"comercial_independiente.sqlite"
    cfg=root/"config.xlsx"
    templates=root/"plantillas"
    from reportes_comerciales_privado import guardar_config, guardar_cierre, reabrir, lista, archivo_cierre, periodo
    from reportes_comerciales_paquete import generar_paquete
    import hashlib

    def read_db():
        if not dbpath.is_file():raise HTTPException(409,"Sin cargas comerciales")
        return sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)

    def report_payload(rid,inicio,fin,corte):
        if rid not in REPORTS:raise HTTPException(404,"Reporte desconocido")
        a,b=date.fromisoformat(inicio),date.fromisoformat(fin)
        if a>b or (b-a).days>366:raise HTTPException(422,"Periodo inválido")
        if corte:date.fromisoformat(corte)
        if not cfg.is_file() or not templates.is_dir():raise HTTPException(409,"Configuración y plantillas pendientes")
        with closing(read_db()) as db:
            if rid!="levis" and not cobertura(db,"ventas",inicio,fin):
                return dict(estado="PENDIENTE",periodo=[inicio,fin],motivo="Faltan fechas en el histórico",filas=[])
            auth=autorizaciones(templates,inicio)
            return generar(db,rid,inicio,fin,config(cfg),templates,corte=corte,autorizaciones=auth)

    @web.app.get("/api/reportes-comerciales/estado")
    def estado(request:Request):
        u=actor(web,request)
        rows=[]
        if dbpath.is_file():
            with closing(read_db()) as db:
                rows=[dict(tipo=t,inicio=a,fin=b,actor=who,fecha=f) for t,a,b,who,f in db.execute("SELECT tipo,inicio,fin,actor,creado FROM comercial_cargas WHERE activa=1 ORDER BY inicio DESC")]
        return JSONResponse(dict(estado="LABORATORIO",alcance=scope,puede_cargar=u["role"] in WRITE_ROLES and not u.get("view_role"),
             configuracion=cfg.is_file(),plantillas=catalogo(templates),cargas=rows,pdf=disponible(),
             autorizaciones={n:(templates/n).is_file() for n in ("Basicos_Otono_Conciliacion.xlsx","Levis_Conciliacion.xlsx","Autorizaciones_Comerciales.xlsx")}),headers={"Cache-Control":"no-store"})

    @web.app.post("/api/reportes-comerciales/carga")
    async def carga(request:Request):
        u=actor(web,request,True);origin_guard(request,origin)
        try:size=int(request.headers.get("content-length","0"))
        except ValueError:raise HTTPException(400,"Tamaño inválido")
        if not 0<size<=MAX_UPLOAD:raise HTTPException(413,"Carga excede límite o no declara tamaño")
        if not LOCK.acquire(blocking=False):raise HTTPException(409,"Otra operación comercial en curso")
        try:
            if shutil.disk_usage(root).free<max(400*1024*1024,size*7):
                raise HTTPException(507,"Espacio insuficiente; conservar cargas existentes")
            async with request.form(max_files=1,max_fields=6) as form:
                tipo=str(form.get("tipo",""))
                inicio=str(form.get("inicio",""))
                fin=str(form.get("fin",""))
                reemplazar=str(form.get("reemplazar",""))=="si"
                file=form.get("archivo")
                if tipo not in {"ventas","inventario"} or not hasattr(file,"read"):raise HTTPException(422,"Archivo o tipo inválido")
                ext=Path(file.filename or "").suffix.lower()
                if ext not in ({".xls",".xlsx"} if tipo=="ventas" else {".xlsx"}):
                    raise HTTPException(422,"Formato inválido")
                try:
                    a,b=date.fromisoformat(inicio),date.fromisoformat(fin)
                    if a>b or (b-a).days>366 or (tipo=="inventario" and a!=b):raise ValueError
                except ValueError:raise HTTPException(422,"Periodo inválido")
                with tempfile.TemporaryDirectory(prefix="comercial-",dir=root) as temp:
                    path=Path(temp)/("fuente"+ext)
                    count=0
                    with path.open("wb") as out:
                        while chunk:=await file.read(1024*1024):
                            count+=len(chunk)
                            if count>MAX_UPLOAD:raise HTTPException(413,"Archivo demasiado grande")
                            out.write(chunk)
                    if ext==".xlsx":
                        try:
                            with zipfile.ZipFile(path) as z:
                                if sum(i.file_size for i in z.infolist())>500*1024*1024:raise ValueError
                        except (ValueError,zipfile.BadZipFile):raise HTTPException(422,"XLSX inválido o expandido demasiado grande")
                    try:
                        result=await run_in_threadpool(importar,path,dbpath,tipo,scope,inicio,fin,actor=str(u["username"]),reemplazar=reemplazar)
                    except (ValueError,KeyError,StopIteration):raise HTTPException(422,"Fuente, fechas, totales o solapamiento no válidos; no se modificó el histórico")
                    return JSONResponse(result,headers={"Cache-Control":"no-store"})
        finally:LOCK.release()

    @web.app.get("/api/reportes-comerciales/reporte/{rid}")
    def reporte(rid:str,request:Request,inicio:str,fin:str,corte:str|None=None,formato:str="json"):
        actor(web,request)
        if formato not in ("json","xlsx","pdf"):raise HTTPException(422,"Formato inválido")
        if not LOCK.acquire(blocking=False):raise HTTPException(409,"Otra operación comercial en curso")
        try:
            try:payload=report_payload(rid,inicio,fin,corte)
            except (ValueError,KeyError,TypeError,StopIteration):raise HTTPException(422,"Periodo, configuración o autorizaciones inválidos")
            if formato=="json":return JSONResponse(payload,headers={"Cache-Control":"no-store"})
            if payload.get("estado")=="PENDIENTE":raise HTTPException(409,payload.get("motivo","Datos pendientes"))
            try:
                if formato=="xlsx":data,_=exportar_excel(rid,templates,payload);mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                else:data=exportar_pdf(rid,templates,payload,renderizar);mime="application/pdf"
            except (NotImplementedError,ValueError,RuntimeError,FileNotFoundError):raise HTTPException(409,"Formato pendiente de validar")
            return Response(content=data,media_type=mime,headers={"Content-Disposition":f'attachment; filename="{rid}_{inicio}_{fin}.{formato}"',"Cache-Control":"no-store"})
        finally:LOCK.release()

    @web.app.get("/api/reportes-comerciales/cierres")
    def cierres(request:Request):
        actor(web,request)
        return JSONResponse({"cierres":lista(dbpath)},headers={"Cache-Control":"no-store"})

    @web.app.get("/api/reportes-comerciales/cierres/{id}/archivo")
    def descargar_cierre(id:int,request:Request):
        actor(web,request)
        try:data=archivo_cierre(dbpath,id)
        except ValueError:raise HTTPException(404,"Cierre no encontrado")
        return Response(data,media_type="application/zip",headers={"Content-Disposition":f'attachment; filename="cierre_revision_{id}.zip"',"Cache-Control":"no-store"})

    @web.app.post("/api/reportes-comerciales/configuracion")
    async def publicar_config(request:Request):
        u=actor(web,request,True);origin_guard(request,origin)
        try:n=int(request.headers.get("content-length","0"))
        except ValueError:raise HTTPException(422,"Tamaño inválido")
        if not 0<n<=16*1024*1024:raise HTTPException(413,"Máximo 15 MB de Excel")
        if not LOCK.acquire(False):raise HTTPException(409,"Otra operación comercial en curso")
        try:
            if shutil.disk_usage(root).free<max(100*1024*1024,n*4):raise HTTPException(507,"Espacio insuficiente")
            async with request.form(max_files=1,max_fields=1) as form:
                f=form.get("archivo")
                if not hasattr(f,"read") or not (f.filename or "").lower().endswith(".xlsx"):raise HTTPException(422,"Se requiere configuración XLSX")
                data=await f.read(15*1024*1024+1)
                try:result=await run_in_threadpool(guardar_config,root,data,str(u["username"]))
                except (ValueError,KeyError,TypeError,StopIteration,zipfile.BadZipFile):raise HTTPException(422,"Configuración inválida; no se publicó")
                return JSONResponse(result,headers={"Cache-Control":"no-store"})
        finally:LOCK.release()

    @web.app.post("/api/reportes-comerciales/cierres")
    def cerrar(request:Request,tipo:str,anio:int,numero:int,reportes:list[str]=Query(...),corte:str|None=None):
        u=actor(web,request,True);origin_guard(request,origin)
        ids=list(dict.fromkeys(reportes))
        if not ids or set(ids)-set(REPORTS):raise HTTPException(422,"Selección inválida")
        if not LOCK.acquire(False):raise HTTPException(409,"Otra operación comercial en curso")
        try:
            try:
                a,b=periodo(tipo,anio,numero)
                if corte:date.fromisoformat(corte)
            except (ValueError,OverflowError):raise HTTPException(422,"Periodo inválido")
            if not cfg.is_file() or not dbpath.is_file():raise HTTPException(409,"Configuración o histórico pendiente")
            if shutil.disk_usage(root).free<300*1024*1024:raise HTTPException(507,"Espacio insuficiente para instantánea")
            try:payloads={rid:report_payload(rid,a,b,corte) for rid in ids}
            except (ValueError,KeyError,TypeError,StopIteration):raise HTTPException(409,"Catálogos o autorizaciones inválidos; no se cerró")
            pendientes=[rid for rid,p in payloads.items() if p.get("estado")!="PRUEBA_NO_OFICIAL"]
            if pendientes:raise HTTPException(409,detail={"motivo":"Reportes pendientes; no se cerró","reportes":pendientes})
            data,control=generar_paquete(templates,payloads,[a,b],formato="excel")
            version=hashlib.sha256()
            for path in [cfg]+[templates/n for n in ("Basicos_Otono_Conciliacion.xlsx","Levis_Conciliacion.xlsx","Autorizaciones_Comerciales.xlsx") if (templates/n).is_file()]:
                version.update(path.name.encode()+b"\\0")
                with path.open("rb") as source:
                    while chunk:=source.read(1024*1024):version.update(chunk)
            try:result=guardar_cierre(dbpath,tipo,anio,numero,str(u["username"]),version.hexdigest(),data,control)
            except ValueError:raise HTTPException(409,"Cierre no realizado: periodo duplicado, cobertura o exportación pendiente")
            return JSONResponse(result,headers={"Cache-Control":"no-store"})
        finally:LOCK.release()

    @web.app.post("/api/reportes-comerciales/cierres/{id}/reabrir")
    def reapertura(id:int,request:Request,motivo:str):
        u=actor(web,request,True);origin_guard(request,origin)
        if not dbpath.is_file():raise HTTPException(409,"Sin histórico")
        if not LOCK.acquire(False):raise HTTPException(409,"Otra operación comercial en curso")
        try:
            try:result=reabrir(dbpath,id,str(u["username"]),motivo)
            except ValueError:raise HTTPException(422,"Cierre activo no encontrado o motivo inválido")
            return JSONResponse(result,headers={"Cache-Control":"no-store"})
        finally:LOCK.release()

    @web.app.get("/reportes-comerciales",response_class=HTMLResponse)
    def pantalla(request:Request):
        u=actor(web,request)
        return HTMLResponse(HTML.replace("__UPLOAD__",UPLOAD if u["role"] in WRITE_ROLES and not u.get("view_role") else ""),headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Referrer-Policy":"same-origin"})

UPLOAD="""<section><h2>Carga independiente</h2><form id="carga"><label>Tipo <select name="tipo"><option value="ventas">Ventas</option><option value="inventario">Inventario</option></select></label><label>Inicio / corte <input name="inicio" type="date" required></label><label>Fin / mismo corte <input name="fin" type="date" required></label><label>Fuente <input name="archivo" type="file" accept=".xls,.xlsx" required></label><label><input type="checkbox" name="reemplazar" value="si"> Sustituir exactamente el periodo</label><button>Cargar y conciliar</button></form></section>"""
HTML="""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Reportes Comerciales</title><style>body{margin:0;background:#f3f6fa;color:#19365c;font:15px system-ui}header{padding:18px;background:#19365c;color:white}main{max-width:1100px;margin:auto;padding:16px}section{background:white;border:1px solid #dbe4ef;border-radius:8px;padding:16px;margin:12px 0}form{display:flex;gap:10px;flex-wrap:wrap;align-items:end}label{display:grid;gap:4px}button,input,select{font:inherit;padding:8px;border:1px solid #bccad9;border-radius:5px}button{background:#19365c;color:white;cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:360px;overflow:auto}a{color:inherit}</style></head><body><header><a href="/">Operaciones Ropa</a> / <strong>Reportes Comerciales</strong></header><main><p>Laboratorio. No constituye cierre oficial.</p><section><h2>Control de información</h2><pre id="estado">Consultando…</pre></section>__UPLOAD__<section><h2>Generar reporte</h2><form id="reporte"><label>Reporte <select id="rid" required></select></label><label>Inicio <input name="inicio" type="date" required></label><label>Fin <input name="fin" type="date" required></label><label>Corte de inventario <input name="corte" type="date"></label><label>Formato <select name="formato"><option value="json">Consulta</option><option value="xlsx">Excel</option><option value="pdf">PDF</option></select></label><button>Generar</button></form><pre id="resultado"></pre></section></main><script>
const out=document.getElementById("resultado");async function status(){const r=await fetch("/api/reportes-comerciales/estado");const data=await r.json();document.getElementById("estado").textContent=JSON.stringify(data,null,2);const sel=document.getElementById("rid");sel.replaceChildren();for(const p of data.plantillas||[]){const op=document.createElement("option");op.value=p.id;op.textContent=p.reporte;sel.append(op)}}status().catch(e=>out.textContent=e.message);
document.getElementById("reporte").addEventListener("submit",async e=>{e.preventDefault();try{const q=new URLSearchParams(new FormData(e.target));if(!q.get("corte"))q.delete("corte");const r=await fetch("/api/reportes-comerciales/reporte/"+encodeURIComponent(document.getElementById("rid").value)+"?"+q);if(!r.ok||q.get("formato")==="json"){out.textContent=JSON.stringify(await r.json(),null,2);return}const blob=await r.blob();const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download=document.getElementById("rid").value+"."+q.get("formato");a.click();URL.revokeObjectURL(a.href);out.textContent="Descarga generada"}catch(e){out.textContent=e.message}});
const f=document.getElementById("carga");if(f)f.addEventListener("submit",async e=>{e.preventDefault();out.textContent="Conciliando…";try{const r=await fetch("/api/reportes-comerciales/carga",{method:"POST",body:new FormData(f)});out.textContent=JSON.stringify(await r.json(),null,2);await status()}catch(e){out.textContent=e.message}});
</script></body></html>"""
