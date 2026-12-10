"""Catálogo Disney privado, persistente y versionado. Sin IDs comerciales en Git."""
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone
import base64,hashlib,json,os,re,sqlite3,zlib,shutil
from fastapi import Request,HTTPException
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

ENV="RC_DISNEY_CATALOGO_SEM50_V1"
SEED_HASH="5b1b3ce305c7a8cdf3ce6239622114c20f18000a88bc4b33556731ff79d598d6"
MAX_BYTES=2*1024*1024
MAX_IDS=200000
HEADERS={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","X-Robots-Tag":"noindex"}

def revision(ids):
    return hashlib.sha256(",".join(ids).encode("ascii")).hexdigest()

def seed(familia="ROPA"):
    if familia=="OTROS":env,expected,check="RC_DISNEY_OL_HOJA1_E_V1",1816,"38e907390d8b1a0124d37280720eb64432d7ef02bb62fbfaad271770a0bce9ba"
    else:env,expected,check=ENV,2440,SEED_HASH
    encoded=os.environ.get(env,"")
    if not encoded:return []
    try:
        raw=zlib.decompress(base64.b64decode(encoded,validate=True))
        ids=[];value=0;shift=0;last=0
        for n in raw:
            value|=(n&127)<<shift
            if n&128:
                shift+=7
                if shift>35:raise ValueError("Semilla inválida")
                continue
            if value<=0:raise ValueError("Semilla inválida")
            last+=value;ids.append(str(last));value=shift=0
        if shift or len(ids)!=expected or revision(ids)!=check:raise ValueError("Control de catálogo inicial no coincide")
        return ids
    except (ValueError,zlib.error) as e:raise ValueError("Catálogo inicial Disney inválido; no se clasificará sin catálogo") from e

def path(root,familia="ROPA"):
    return root/("catalogo_disney_ol.sqlite" if familia=="OTROS" else "catalogo_disney.sqlite")

def current(root,familia="ROPA"):
    if path(root,familia).is_file():
        with closing(sqlite3.connect(path(root,familia),timeout=5)) as db:
            row=db.execute("SELECT revision,ids,fecha FROM versiones ORDER BY version DESC LIMIT 1").fetchone()
            if row:
                ids=json.loads(row[1])
                if revision(ids)!=row[0]:raise ValueError("Control de catálogo almacenado no coincide")
                return dict(ids=ids,revision=row[0],fecha=row[2],origen="Render",total=len(ids))
    ids=seed(familia)
    return dict(ids=ids,revision=revision(ids),fecha="",origen="Catálogo inicial" if ids else "Sin catálogo",total=len(ids))

def catalogs(root):
    values={f:current(root,f) for f in ("ROPA","OTROS")}
    rev=hashlib.sha256("|".join(values[f]["revision"] for f in ("ROPA","OTROS")).encode("ascii")).hexdigest()
    return dict(catalogos=values,revision=rev,total=sum(v["total"] for v in values.values()))
def parse_csv(blob):
    try:lines=[s.strip() for s in blob.decode("utf-8-sig").splitlines() if s.strip()]
    except UnicodeError as ex:raise ValueError("Guarda el catálogo como CSV UTF-8") from ex
    if not lines or lines[0].upper()!="ID":raise ValueError("CSV esperado: una sola columna con encabezado ID")
    if not 1<=len(lines)-1<=MAX_IDS:raise ValueError("Cantidad de IDs fuera de límite")
    ids=set()
    for line in lines[1:]:
        if not re.fullmatch(r"[0-9]{1,18}(?:\.0+)?",line):raise ValueError("El catálogo debe contener únicamente IDs numéricos")
        value=int(line.split(".")[0])
        if value<=0:raise ValueError("ID debe ser mayor que cero")
        ids.add(str(value))
    return sorted(ids,key=int)

def save(root,blob,mode,expected,username,familia="ROPA"):
    incoming=parse_csv(blob)
    previous=current(root,familia)
    if expected!=previous["revision"]:raise ValueError("El catálogo cambió; actualiza la página antes de guardar")
    old=set(previous["ids"]);new=set(incoming)
    final=sorted(old|new if mode=="agregar" else new,key=int)
    if len(final)>MAX_IDS:raise ValueError("Catálogo excede límite")
    rev=revision(final)
    result=dict(ids=final,revision=rev,total=len(final),nuevos=len(set(final)-old),retirados=len(old-set(final)),fecha=previous["fecha"],origen=previous["origen"])
    if rev==previous["revision"]:return result
    root.mkdir(parents=True,mode=0o700,exist_ok=True)
    if shutil.disk_usage(root).free<200*1024*1024:raise ValueError("Espacio insuficiente; catálogo anterior conservado")
    now=datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path(root,familia),timeout=5)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS versiones(version INTEGER PRIMARY KEY,revision TEXT NOT NULL,ids TEXT NOT NULL,fecha TEXT NOT NULL,actor TEXT NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO versiones(revision,ids,fecha,actor) VALUES(?,?,?,?)",(rev,json.dumps(final,separators=(",",":")),now,str(username)))
        # Retener las 10 últimas revisiones privadas para auditoría.
        db.execute("DELETE FROM versiones WHERE version NOT IN (SELECT version FROM versiones ORDER BY version DESC LIMIT 10)")
        db.commit()
    os.chmod(path(root,familia),0o600)
    result.update(fecha=now,origen="Render")
    return result

def install(m,actor,lock):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente"
    endpoint="/api/reportes-comerciales/catalogo-disney"
    @m.app.get(endpoint)
    def get_catalog(request:Request):
        actor(m,request,True)
        try:return JSONResponse(catalogs(root),headers=HEADERS)
        except (ValueError,sqlite3.Error,OSError) as ex:raise HTTPException(503,"No se pudo verificar el catálogo Disney") from ex

    @m.app.post(endpoint)
    async def update_catalog(request:Request,modo:str,revision:str,familia:str="ROPA"):
        u=actor(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        if familia not in ("ROPA","OTROS"):raise HTTPException(422,"Familia inválida")
        if modo not in ("agregar","sustituir") or not re.fullmatch(r"[0-9a-f]{64}",revision):raise HTTPException(422,"Modo o revisión inválidos")
        if not lock.acquire(False):raise HTTPException(409,"Otra carga comercial en proceso")
        try:
            blob=bytearray()
            async for chunk in request.stream():
                blob.extend(chunk)
                if len(blob)>MAX_BYTES:raise HTTPException(413,"CSV máximo 2 MB")
            try:
                result=await run_in_threadpool(save,root,bytes(blob),modo,revision,u["username"],familia)
                return JSONResponse(dict(catalogs(root),nuevos=result["nuevos"],retirados=result["retirados"]),headers=HEADERS)
            except ValueError as ex:raise HTTPException(422,str(ex))
            except (sqlite3.Error,OSError) as ex:raise HTTPException(503,"No se confirmó la actualización; consulta el catálogo antes de repetir") from ex
        finally:lock.release()
