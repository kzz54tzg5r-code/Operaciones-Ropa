"""Fotografías privadas de responsables de Scorecard, por tienda, línea y vigencia."""
from contextlib import closing
from datetime import date
from pathlib import Path
from html import escape
from io import BytesIO
from urllib.parse import urlencode
import base64,re,sqlite3,shutil,unicodedata,zipfile,json
from fastapi import Request,HTTPException
from starlette.concurrency import run_in_threadpool

LOGO=base64.b64decode("/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABcQERQRDhcUEhQaGBcbIjklIh8fIkYyNSk5UkhXVVFIUE5bZoNvW2F8Yk5QcptzfIeLkpSSWG2grJ+OqoOPko3/2wBDARgaGiIeIkMlJUONXlBejY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY3/wAARCAA3AE8DASIAAhEBAxEB/8QAGgAAAgMBAQAAAAAAAAAAAAAAAAUBBAYDAv/EADMQAAIBAwEGAggGAwAAAAAAAAECAwAEERIFEyExQVEUMwYyYWKBkaHBFSJxsdHhQlJy/8QAFwEBAQEBAAAAAAAAAAAAAAAAAQIAA//EABwRAAMBAAMBAQAAAAAAAAAAAAABEQISIVExQf/aAAwDAQACEQMRAD8A1leDLGCQZFBHtqZHWJC7sFVRkk1l9vQldNyEMe9Y4BPH9T2/Sqznk4TrUVNFLe28RCl9THkqcSajfXL+XbBR3lcD6DNZe7W1TZ8EkMpFyQNShqaQ7WlstmwPcQO4YY1Zq3jrolb77GuL09bcfBjXNZrkuUWS1dhzUZH81W/G0M8cKwOWccxyzS7ZpiTbrDTIshJyGPAULL/Rel+D3f3CeZakjvE4b6HFe4rqGVtCth/9GGlvkaozbbjTetFE0kcRw7g4AqZtpWUtgk0i61c4VSOOaOL8HkvRnRSaHajW90LedJNJGQGOWUfcfX9acKwdQykFSMgjrUtNCnSuR4i7wfLgwcd3P8D96S+k9zDIscSOC6MdS9qd2vBrgHnvTn5CkbTjaG0JIYFhiCkku44tV4+3wjXyel3ZEdhPaxBUjeZVBbhyrh6UMgs441KghvVHQVCi7s7uGECNd6cb1BwNcIbtptrmG93bImQzFe1Ul3Qb6g62fuWsYXAQ6F5jpWfidD6QzMHXB1YOeHKtLbeGaIrbaCnULVfRswS6MQh+2alOUpqwSbIuYLY3FrfjSJDx1danaoRkt5rWJlto2xw4fGtHLbW7nXLGh94ipUwSpu0MbKP8Rginn3Q4dQSQJs+WeB4ZJZZsjA1Z003iG4ujCPLkBdB2PUfXPzqFFpAX3ZiRwPlXCISeKtyxYglmBPbT/dS3RShYmPh7jfnynAWT3T0P2PwrMS7NluZpZrEFlDkEZ4g1sCAQQRkHpST8IubUtJazfmJJKqccPZnhTjUDeaKLZ7yxvYd8rDLAAPxrvb28dzt64SUZX8xxTKG18TIDcXZeZOKRuNJU98Goi2LcRXTXK3I3jZzw71b0iVliayuJLaO9EJIGnkOnGrMdpE3o69yRmbVnX1pha7Ca3mZmmDJJwdccxU/gJCGFblhbk5KVnpUyy4Kpr6eTZ9nE5OktxOcahmri2t5HeR3McSQpjBAfgaZ3OyLe4tEt8aRH6pHSqcdoIJAk129wyepEgyfj/dHJNdDxa+ijW1tJIt1FqWRjiXr8609kDJidgQoQJGD26n4/aqA2RcTWwhnlCRlslPWI+NOIoxFEsa8lGBU70mOctHqiiiuZ0PEsMUy4ljVx7wzXHwYXyppo/YHyPkc0UU0ITuLkcrsn/qMfajcXB53ZA92MD980UVqaEeCRvNlml9jPgfIYFd44o4l0xIqL2UYoorUYeqh3VF1McCiigUq4f//Z")
MAX=5*1024*1024
ROLES={"ropa":("Gerente","Supervisor"),"ol":("Supervisor",)}
def norm(x):
    return " ".join(unicodedata.normalize("NFKD",str(x)).encode("ascii","ignore").decode().upper().split())
def stores():
    from reportes_scorecard_automatico import STORES
    return STORES
def canonical(x):
    n=norm(x)
    if n=="IXT":return None # Abreviatura ambigua: resolver por orden de columnas.
    for row in stores():
        if n in {norm(v) for v in row}:return row[0]
    extras={"GDL":"GUADALAJARA","GDL ATEMAJAC":"GUADALAJARA","GDL MIRAVALLE":"GUADALAJARA MIRAVALLE","C.H.":"CENTRO HISTORICO","PUEBLA SUR":"PUEBLA SUR","IXTAPALAPA":"IZTAPALAPA"}
    return extras.get(n)
def valid(tipo,periodo,rol):
    return tipo in ROLES and rol in ROLES[tipo] and isinstance(periodo,str) and bool(re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])",periodo))
def dbpath(root):return root/"responsables_fotos.sqlite"
def load(root,tipo,periodo,rol):
    if not valid(tipo,periodo,rol) or not dbpath(root).is_file():return {}
    with closing(sqlite3.connect(dbpath(root),timeout=5)) as db:
        rows=db.execute("SELECT tienda,foto FROM fotos WHERE tipo=? AND rol=? AND periodo<=? ORDER BY periodo",(tipo,rol,periodo))
        return dict(rows)
def save(root,tipo,periodo,rol,tienda,blob,actor):
    from PIL import Image,ImageOps,UnidentifiedImageError
    try:
        with Image.open(BytesIO(blob)) as src:
            if src.format not in ("JPEG","PNG","WEBP") or src.width*src.height>12_000_000:raise ValueError("Usa JPG, PNG o WEBP de hasta 12 megapíxeles.")
            src.load()
            im=ImageOps.exif_transpose(src).convert("RGB")
            im.thumbnail((480,480),Image.Resampling.LANCZOS)
            # Re-encode pixels only; strip EXIF, GPS and other metadata.
            buf=BytesIO();im.save(buf,format="JPEG",quality=88)
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError) as ex:raise ValueError("No se pudo leer la imagen.") from ex
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if shutil.disk_usage(root).free<200*1024*1024:raise ValueError("Espacio insuficiente para proteger Operativo.")
    with closing(sqlite3.connect(dbpath(root),timeout=5)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS fotos(tipo TEXT,periodo TEXT,rol TEXT,tienda TEXT,foto BLOB,actor TEXT, PRIMARY KEY(tipo,periodo,rol,tienda))")
        db.execute("INSERT INTO fotos VALUES(?,?,?,?,?,?) ON CONFLICT(tipo,periodo,rol,tienda) DO UPDATE SET foto=excluded.foto,actor=excluded.actor",(tipo,periodo,rol,tienda,buf.getvalue(),actor))
        db.commit()
def identity_table(db):
    db.execute("CREATE TABLE IF NOT EXISTS identidades(tipo TEXT,periodo TEXT,rol TEXT,tienda TEXT,cluster TEXT,nomina TEXT,nombre TEXT,puesto TEXT,actor TEXT, PRIMARY KEY(tipo,periodo,rol,tienda))")
def identities(root,tipo,periodo,rol):
    if not valid(tipo,periodo,rol) or not dbpath(root).is_file():return {}
    with closing(sqlite3.connect(dbpath(root),timeout=5)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='identidades'").fetchone():return {}
        return {s:dict(cluster=c,nomina=n,nombre=nm,puesto=p) for s,c,n,nm,p in db.execute("SELECT tienda,cluster,nomina,nombre,puesto FROM identidades WHERE tipo=? AND rol=? AND periodo<=? ORDER BY periodo",(tipo,rol,periodo))}
def validate_identities(payload):
    if not isinstance(payload,list) or len(payload)>102:raise ValueError("Datos de responsables inválidos")
    valid_stores={r[0] for r in stores()};seen=set();rows=[]
    for item in payload:
        if not isinstance(item,dict) or set(item)!={"tipo","periodo","rol","tienda","cluster","nomina","nombre","puesto"} or not all(isinstance(v,str) for v in item.values()):raise ValueError("Registro inválido")
        t,p,r,s=(item[k] for k in ("tipo","periodo","rol","tienda"))
        if not valid(t,p,r) or s not in valid_stores or (t,p,r,s) in seen:raise ValueError("Tienda, puesto o periodo inválido")
        seen.add((t,p,r,s))
        cl,nu,nm,pu=(item[k].strip() for k in ("cluster","nomina","nombre","puesto"))
        if not re.fullmatch(r"[A-Z0-9]{0,4}",cl) or not re.fullmatch(r"[0-9]{0,20}",nu) or len(nm)>120 or len(pu)>50 or any(ord(ch)<32 for ch in nm+pu):raise ValueError("Dato de responsable inválido")
        rows.append((t,p,r,s,cl,nu,nm,pu))
    return rows
def attach(t,root,tipo,periodo,roles):
    t=dict(t)
    t["fotos"]=[]
    if t.get("scorecard_excel") and roles:
        info=identities(root,tipo,periodo,roles[0])
        rows=[]
        for old,kind in t["rows"]:
            row=list(old)
            if kind in ("cluster","nomina","nombre","puesto"):
                for j in range(2,len(row)-1):
                    person=info.get(canonical(t["h"][j]),{})
                    if kind in person:row[j]=person[kind] or "—"
            rows.append((row,kind))
        t["rows"]=rows
    for role in roles:
        data=load(root,tipo,periodo,role)
        headers=t["h"]
        keys=[canonical(h) for h in headers]
        if len(headers)==len(stores())+2:
            for j,row in enumerate(stores(),1):
                if norm(headers[j])=="IXT" and row[0] in ("IZTAPALAPA","IXTAPALUCA"):keys[j]=row[0]
        images=[data.get(k) for k in keys]
        if t.get("scorecard_excel"):images[1]=LOGO
        t["fotos"].append((role,images))
    return t
def panel(root,tipo,periodo,roles,editable):
    if not editable:return ""
    counts=[]
    for role in roles:
        counts.append(escape(role)+": "+str(len(load(root,tipo,periodo,role)))+"/"+str(len(stores())))
    opts="".join('<option value="'+escape(s[0],quote=True)+'">'+escape(s[0])+'</option>' for s in stores())
    ropts="".join('<option>'+escape(r)+'</option>' for r in roles)
    cfg=urlencode(dict(tipo=tipo,periodo=periodo))
    return ('<section class=panel><details><summary><b>📷 Fotografías de responsables</b> · '+' | '.join(counts)+'</summary>'
        '<p>Selecciona la tienda y el puesto. La foto queda vigente desde este mes hasta que se sustituya en un cierre posterior. No modifica los indicadores.</p>'
        '<form id=scorephoto><label>Tienda<select name=tienda required>'+opts+'</select></label> '
        '<label>Puesto<select name=rol required>'+ropts+'</select></label> '
        '<label>Fotografía<input name=foto type=file accept="image/jpeg,image/png,image/webp" required></label> '
        '<button type=submit>Guardar / cambiar foto</button><p id=scorephotostatus role=status></p></form>'
        '<hr><h3>Importar responsables y fotografías originales en bloque</h3><p>Selecciona el ZIP de Scorecard con cluster, nómina, nombre, puesto y fotografías. Conserva los registros existentes del mismo mes y puesto.</p>'
        '<form id=scorephotobulk><input type=file name=paquete accept=".zip,application/zip" required> <button type=submit>Importar responsables</button><p id=scorephotobulkstatus role=status></p></form></details></section>'
        '<script>(function(){const f=document.getElementById("scorephoto");if(!f)return;f.onsubmit=async e=>{e.preventDefault();const b=f.querySelector("button"),s=document.getElementById("scorephotostatus"),file=f.elements.foto.files[0];if(!file||file.size>5242880){s.textContent="Selecciona una imagen de máximo 5 MB.";return}b.disabled=true;try{const r=await fetch("/api/reportes-comerciales/scorecard/foto?'+cfg+'&"+new URLSearchParams({tienda:f.elements.tienda.value,rol:f.elements.rol.value}),{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});const j=await r.json();if(!r.ok){s.textContent=typeof j.detail==="string"?j.detail:"No se guardó la foto.";return}location.reload()}catch(e){s.textContent="No se pudo guardar; revisa tu conexión."}finally{b.disabled=false}}})();</script>'
        '<script>(function(){const f=document.getElementById("scorephotobulk");if(!f)return;f.onsubmit=async e=>{e.preventDefault();const b=f.querySelector("button"),s=document.getElementById("scorephotobulkstatus"),file=f.elements.paquete.files[0];if(!file||file.size>8388608){s.textContent="Selecciona un ZIP de máximo 8 MB.";return}b.disabled=true;try{const r=await fetch("/api/reportes-comerciales/scorecard/fotos-importar",{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});const j=await r.json();if(!r.ok){s.textContent=typeof j.detail==="string"?j.detail:"No se importaron las fotografías.";return}alert("Fotografías importadas: "+j.importadas+". Responsables importados: "+(j.responsables||0)+". Existentes conservados: "+(j.existentes+(j.responsables_existentes||0)));location.reload()}catch(e){s.textContent="No se pudo importar; revisa tu conexión."}finally{b.disabled=false}}})();</script>')
def html_rows(t):
    out=[]
    for role,photos in t.get("fotos",[]):
        if t.get("scorecard_excel"):
            cells=['<td colspan="2" style="text-align:center;vertical-align:middle"><img alt="Price Shoes" src="data:image/jpeg;base64,'+base64.b64encode(LOGO).decode("ascii")+'" style="height:80px;max-width:100%;object-fit:contain"></td>'];offset=2
        else:
            cells=['<td style="text-align:left;vertical-align:middle;font-weight:bold">'+escape(role)+'</td>'];offset=1
        for j,blob in enumerate(photos[offset:],offset):
            if blob:
                src=base64.b64encode(blob).decode("ascii")
                cells.append('<td style="height:66px;text-align:center;vertical-align:middle"><img alt="'+escape(role+" de "+t["h"][j],quote=True)+'" src="data:image/jpeg;base64,'+src+'" style="width:100%;height:90px;max-width:100%;object-fit:contain;border-radius:0;display:block;margin:auto"></td>')
            else:
                cells.append('<td style="height:66px;text-align:center;vertical-align:middle;color:#777">'+("—" if j==len(photos)-1 else "Sin foto")+'</td>')
        out.append("<tr>"+"".join(cells)+"</tr>")
    return "".join(out)
def import_zip(root,blob,actor):
    from PIL import Image,ImageOps,UnidentifiedImageError
    rows=[];seen=set();people=[];has_people=False
    try:
        with zipfile.ZipFile(BytesIO(blob)) as z:
            infos=z.infolist()
            if not 1<=len(infos)<=102 or sum(i.file_size for i in infos)>16*1024*1024:raise ValueError("Paquete fuera de límite")
            for info in infos:
                if info.filename=="responsables.json":
                    if has_people or info.file_size>128*1024:raise ValueError("Archivo de responsables inválido")
                    people=validate_identities(json.loads(z.read(info)));has_people=True;continue
                parts=info.filename.split("/")
                if len(parts)!=4 or not parts[3].endswith(".jpg") or info.is_dir() or info.file_size>MAX:raise ValueError("Ruta de fotografía inválida")
                tipo,periodo,rol,name=parts;tienda=name[:-4]
                if not valid(tipo,periodo,rol) or tienda not in {r[0] for r in stores()}:raise ValueError("Tienda, puesto o periodo inválido en el paquete")
                key=(tipo,periodo,rol,tienda)
                if key in seen:raise ValueError("Fotografía repetida en el paquete")
                seen.add(key)
                with Image.open(BytesIO(z.read(info))) as src:
                    if src.format!="JPEG" or src.width*src.height>12_000_000:raise ValueError("Imagen JPEG inválida")
                    src.load();im=ImageOps.exif_transpose(src).convert("RGB");im.thumbnail((480,480),Image.Resampling.LANCZOS)
                    buf=BytesIO();im.save(buf,format="JPEG",quality=88)
                rows.append((*key,buf.getvalue(),actor))
    except (zipfile.BadZipFile,UnidentifiedImageError,OSError,Image.DecompressionBombError,RuntimeError) as ex:raise ValueError("Paquete o imágenes inválidas") from ex
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if shutil.disk_usage(root).free<200*1024*1024:raise ValueError("Espacio insuficiente para proteger Operativo.")
    with closing(sqlite3.connect(dbpath(root),timeout=5)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS fotos(tipo TEXT,periodo TEXT,rol TEXT,tienda TEXT,foto BLOB,actor TEXT, PRIMARY KEY(tipo,periodo,rol,tienda))")
        db.execute("BEGIN IMMEDIATE")
        cur=db.executemany("INSERT OR IGNORE INTO fotos VALUES(?,?,?,?,?,?)",rows)
        count=cur.rowcount
        identity_table(db)
        pcur=db.executemany("INSERT OR IGNORE INTO identidades VALUES(?,?,?,?,?,?,?,?,?)",[(*r,actor) for r in people]);pcount=pcur.rowcount
        db.commit()
    return {"importadas":count,"existentes":len(rows)-count,"responsables":pcount,"responsables_existentes":len(people)-pcount}

def install(m,auth,root):
    @m.app.post("/api/reportes-comerciales/scorecard/fotos-importar")
    async def upload_photos(request:Request):
        u=auth(m,request,True)
        if u.get("role") not in ("admin","superadmin") or u.get("view_role") or u.get("real_role",u.get("role"))!=u.get("role"):raise HTTPException(403,"Sin permiso de edición")
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        blob=bytearray()
        async for chunk in request.stream():
            blob.extend(chunk)
            if len(blob)>8*1024*1024:raise HTTPException(413,"ZIP máximo 8 MB")
        try:return await run_in_threadpool(import_zip,root,bytes(blob),u["username"])
        except ValueError as ex:raise HTTPException(422,str(ex))

    @m.app.post("/api/reportes-comerciales/scorecard/foto")
    async def upload_photo(request:Request,tipo:str,periodo:str,rol:str,tienda:str):
        u=auth(m,request,True)
        if u.get("role") not in ("admin","superadmin") or u.get("view_role") or u.get("real_role",u.get("role"))!=u.get("role"):raise HTTPException(403,"Sin permiso de edición")
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        if not valid(tipo,periodo,rol) or canonical(tienda) not in {s[0] for s in stores()}:raise HTTPException(422,"Tienda, puesto o periodo inválido")
        blob=bytearray()
        async for chunk in request.stream():
            blob.extend(chunk)
            if len(blob)>MAX:raise HTTPException(413,"Foto máxima de 5 MB")
        if not blob:raise HTTPException(422,"Selecciona una fotografía")
        try:await run_in_threadpool(save,root,tipo,periodo,rol,canonical(tienda),bytes(blob),u["username"])
        except ValueError as ex:raise HTTPException(422,str(ex))
        return {"estado":"GUARDADO"}
