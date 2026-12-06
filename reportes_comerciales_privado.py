"""Administración privada del módulo comercial. No se instala en la demo pública.
Cierres de revisión (no oficiales) con ZIP inmutable, actor y versión de configuración.
La base y los archivos deben residir en almacenamiento privado persistente.
"""
from contextlib import closing
from datetime import date, timedelta
from calendar import monthrange
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile
import hashlib
import json
import os
import sqlite3
import tempfile

def periodo(tipo,anio,numero):
    if not 2000<=anio<=2100:raise ValueError("Año inválido")
    if tipo=="semana":
        a=date.fromisocalendar(anio,numero,1);b=a+timedelta(days=6)
    elif tipo=="mes":
        a=date(anio,numero,1);b=date(anio,numero,monthrange(anio,numero)[1])
    else:raise ValueError("Tipo inválido")
    return a.isoformat(),b.isoformat()

def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS comercial_cierres(
        id INTEGER PRIMARY KEY,tipo TEXT NOT NULL,inicio TEXT NOT NULL,fin TEXT NOT NULL,
        actor TEXT NOT NULL,activo INTEGER NOT NULL,creado TEXT DEFAULT CURRENT_TIMESTAMP,
        config_sha TEXT NOT NULL,control TEXT NOT NULL,paquete BLOB NOT NULL,
        reapertura TEXT,reabierto_por TEXT,reabierto TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS comercial_ix_cierres ON comercial_cierres(activo,inicio,fin)")

def bloqueado(db,inicio,fin):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='comercial_cierres'").fetchone():return False
    return bool(db.execute("SELECT 1 FROM comercial_cierres WHERE activo=1 AND NOT(fin<? OR inicio>?) LIMIT 1",(inicio,fin)).fetchone())

def guardar_cierre(dbpath,tipo,anio,numero,actor,config_sha,paquete,control):
    from reportes_comerciales_cargas import cobertura
    a,b=periodo(tipo,anio,numero)
    if not actor or len(config_sha)!=64 or not paquete.startswith(b"PK") or len(paquete)>64*1024*1024:
        raise ValueError("Instantánea inválida")
    if not control or any(x.get("estado")!="GENERADO_PRUEBA" for x in control):
        raise ValueError("No se puede cerrar: hay reportes pendientes")
    if not Path(dbpath).is_file():raise ValueError("Sin histórico")
    with ZipFile(BytesIO(paquete)) as z:
        if z.testzip() is not None or "CONTROL.json" not in z.namelist():raise ValueError("ZIP inválido")
        manifest=json.loads(z.read("CONTROL.json"))
        if manifest.get("periodo")!=[a,b] or manifest.get("resultados")!=control:raise ValueError("Manifiesto no coincide")
    with closing(sqlite3.connect(dbpath,timeout=30)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        if not cobertura(db,"ventas",a,b):raise ValueError("Cobertura de ventas incompleta")
        if db.execute("SELECT 1 FROM comercial_cierres WHERE activo=1 AND tipo=? AND inicio=? AND fin=?",(tipo,a,b)).fetchone():
            raise ValueError("Periodo ya cerrado")
        cur=db.execute("INSERT INTO comercial_cierres(tipo,inicio,fin,actor,activo,config_sha,control,paquete) VALUES (?,?,?,?,1,?,?,?)",(tipo,a,b,actor,config_sha,json.dumps(control,ensure_ascii=False),paquete))
        return {"id":cur.lastrowid,"periodo":[a,b],"estado":"CIERRE_DE_REVISION_NO_OFICIAL"}

def reabrir(dbpath,id,actor,motivo):
    motivo=motivo.strip()
    if not motivo or len(motivo)>500:raise ValueError("Motivo obligatorio, máximo 500 caracteres")
    with closing(sqlite3.connect(dbpath,timeout=30)) as db,db:
        db.execute("BEGIN IMMEDIATE");schema(db)
        cur=db.execute("UPDATE comercial_cierres SET activo=0,reapertura=?,reabierto_por=?,reabierto=CURRENT_TIMESTAMP WHERE id=? AND activo=1",(motivo,actor,id))
        if cur.rowcount!=1:raise ValueError("Cierre activo no encontrado")
        return {"id":id,"estado":"REABIERTO"}

def lista(dbpath):
    if not Path(dbpath).is_file():return []
    with closing(sqlite3.connect(Path(dbpath).resolve().as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='comercial_cierres' AND type='table'").fetchone():return []
        cols="id tipo inicio fin actor activo creado config_sha reapertura reabierto_por reabierto".split()
        return [dict(zip(cols,r)) for r in db.execute("SELECT "+",".join(cols)+" FROM comercial_cierres ORDER BY id DESC")]

def archivo_cierre(dbpath,id):
    if not Path(dbpath).is_file():raise ValueError("Sin cierres")
    with closing(sqlite3.connect(Path(dbpath).resolve().as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='comercial_cierres' AND type='table'").fetchone():raise ValueError("Sin cierres")
        r=db.execute("SELECT paquete FROM comercial_cierres WHERE id=?",(id,)).fetchone()
        if not r:raise ValueError("Cierre no encontrado")
        return r[0]

def guardar_config(root,data,actor):
    """Valida Excel antes de publicar; conserva versiones por hash y bitácora.
    Nunca ejecuta macros ni vínculos externos."""
    from reportes_comerciales_orquestador import config
    from openpyxl import load_workbook
    root=Path(root);versions=root/"config_versiones";versions.mkdir(exist_ok=True,mode=0o700)
    if len(data)>15*1024*1024:raise ValueError("Configuración supera 15 MB")
    with ZipFile(BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist())>100*1024*1024:raise ValueError("Excel expandido demasiado grande")
        if any("vbaproject" in n.lower() or n.lower().startswith("xl/externallinks/") for n in z.namelist()):raise ValueError("No se admiten macros ni vínculos externos")
    with tempfile.NamedTemporaryFile(suffix=".xlsx",dir=root,delete=False) as f:
        f.write(data);f.flush();os.fsync(f.fileno());temp=Path(f.name)
    try:
        cfg=config(temp)
        if not cfg["tiendas"] or not cfg["metas"] or not cfg["disney"]:raise ValueError("Catálogos obligatorios incompletos")
        if any(abs(sum(v.values())-1)>.000001 for v in cfg["participaciones"].values()):raise ValueError("Participaciones deben sumar 100% por periodo")
        with closing(load_workbook(temp,read_only=True,data_only=True,keep_links=False)) as wb:
            if "Catalogo RLN" not in wb.sheetnames and "Catálogo RLN" not in wb.sheetnames:raise ValueError("Falta catálogo RLN")
        sha=hashlib.sha256(data).hexdigest();version=versions/(sha+".xlsx")
        if not version.exists():os.link(temp,version)
        # Registrar primero la versión; publicación atómica del archivo vigente.
        with closing(sqlite3.connect(root/"config_auditoria.sqlite")) as audit,audit:
            audit.execute("CREATE TABLE IF NOT EXISTS versiones(id INTEGER PRIMARY KEY,sha TEXT,actor TEXT,creado TEXT DEFAULT CURRENT_TIMESTAMP)")
            audit.execute("INSERT INTO versiones(sha,actor) VALUES (?,?)",(sha,actor))
        os.replace(temp,root/"config.xlsx")
        return {"estado":"CONFIGURACION_VALIDADA","sha":sha,"tiendas":len(cfg["tiendas"]),"metas":len(cfg["metas"])}
    finally:temp.unlink(missing_ok=True)

def selftest():
    from reportes_comerciales_paquete import generar_paquete
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)/"test.sqlite"
        with closing(sqlite3.connect(p)) as db,db:
            db.execute("CREATE TABLE comercial_cargas(tipo TEXT,inicio TEXT,fin TEXT,activa INTEGER)")
            db.execute("INSERT INTO comercial_cargas VALUES ('ventas','2026-11-01','2026-11-30',1)")
        a,b=periodo("mes",2026,11)
        data,control=generar_paquete(".",{"disney":{"periodo":[a,b]}},[a,b],formato="excel",export_excel=lambda *args:(b"PK-test",["PRUEBA"]))
        r=guardar_cierre(p,"mes",2026,11,"prueba","a"*64,data,control)
        with closing(sqlite3.connect(p)) as db:assert bloqueado(db,a,b) and not bloqueado(db,"2026-12-01","2026-12-31")
        assert archivo_cierre(p,r["id"])==data
        reabrir(p,r["id"],"prueba","Corrección")
        with closing(sqlite3.connect(p)) as db:assert not bloqueado(db,a,b)
        assert lista(p)[0]["reapertura"]=="Corrección" and archivo_cierre(p,r["id"])==data
if __name__=="__main__":selftest()
