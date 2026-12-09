"""Fotografías privadas de responsables de Scorecard, por tienda, línea y vigencia."""
from contextlib import closing
from datetime import date
from pathlib import Path
from html import escape
from io import BytesIO
from urllib.parse import urlencode
import base64,re,sqlite3,shutil,unicodedata
from fastapi import Request,HTTPException
from starlette.concurrency import run_in_threadpool

MAX=5*1024*1024
ROLES={"ropa":("Gerente","Supervisor"),"ol":("Supervisor",)}
def norm(x):
    return " ".join(unicodedata.normalize("NFKD",str(x)).encode("ascii","ignore").decode().upper().split())
def stores():
    from reportes_scorecard_automatico import STORES
    return STORES
def canonical(x):
    n=norm(x)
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
def attach(t,root,tipo,periodo,roles):
    t=dict(t)
    t["fotos"]=[]
    for role in roles:
        data=load(root,tipo,periodo,role)
        t["fotos"].append((role,[data.get(canonical(h)) for h in t["h"]]))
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
        '<button type=submit>Guardar / cambiar foto</button><p id=scorephotostatus role=status></p></form></details></section>'
        '<script>(function(){const f=document.getElementById("scorephoto");if(!f)return;f.onsubmit=async e=>{e.preventDefault();const b=f.querySelector("button"),s=document.getElementById("scorephotostatus"),file=f.elements.foto.files[0];if(!file||file.size>5242880){s.textContent="Selecciona una imagen de máximo 5 MB.";return}b.disabled=true;try{const r=await fetch("/api/reportes-comerciales/scorecard/foto?'+cfg+'&"+new URLSearchParams({tienda:f.elements.tienda.value,rol:f.elements.rol.value}),{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});const j=await r.json();if(!r.ok){s.textContent=typeof j.detail==="string"?j.detail:"No se guardó la foto.";return}location.reload()}catch(e){s.textContent="No se pudo guardar; revisa tu conexión."}finally{b.disabled=false}}})();</script>')
def html_rows(t):
    out=[]
    for role,photos in t.get("fotos",[]):
        cells=['<td style="text-align:left;vertical-align:middle;font-weight:bold">'+escape(role)+'</td>']
        for j,blob in enumerate(photos[1:],1):
            if blob:
                src=base64.b64encode(blob).decode("ascii")
                cells.append('<td style="height:66px;text-align:center;vertical-align:middle"><img alt="'+escape(role+" de "+t["h"][j],quote=True)+'" src="data:image/jpeg;base64,'+src+'" style="width:58px;height:58px;max-width:100%;object-fit:contain;border-radius:4px;display:block;margin:auto"></td>')
            else:
                cells.append('<td style="height:66px;text-align:center;vertical-align:middle;color:#777">'+("—" if j==len(photos)-1 else "Sin foto")+'</td>')
        out.append("<tr>"+"".join(cells)+"</tr>")
    return "".join(out)
def install(m,auth,root):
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
