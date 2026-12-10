"""Reportes de comprador por mes: conserva las dos matrices originales, sin sumar a la base general."""
import io,json,math,os,re,sqlite3,zipfile,shutil,hashlib,threading
from datetime import datetime,timezone
from pathlib import Path
from contextlib import closing
from urllib.parse import urlencode
from fastapi import Request,HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from reportes_comprador import read_xml,NS,RID,column_index
import posixpath
from reportes_proyecciones_lineas import cells
from reportes_privados_recortes import table,html as matrix_html,pdf,png
KINDS={"vero":"INFO VERO","lenceria":"Lencería por comprador"}
MONTHS="ENERO FEBRERO MARZO ABRIL MAYO JUNIO JULIO AGOSTO SEPTIEMBRE OCTUBRE NOVIEMBRE DICIEMBRE".split()
LOCK=threading.Lock()
def norm(v):return " ".join(str(v or "").upper().split())
def parse(blob,tipo):
    if tipo not in KINDS:raise ValueError("Fuente inválida")
    out={}
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        if len(z.infolist())>500 or sum(i.file_size for i in z.infolist())>40*1024*1024:raise ValueError("Excel demasiado grande")
        wb=read_xml(z,"xl/workbook.xml")
        links={r.attrib["Id"]:r.attrib["Target"] for r in read_xml(z,"xl/_rels/workbook.xml.rels") if r.attrib.get("TargetMode")!="External"}
        ss=["".join(t.text or "" for t in x.findall(".//x:t",NS)) for x in read_xml(z,"xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in z.namelist() else []
        for sh in wb.findall("x:sheets/x:sheet",NS):
            name=sh.attrib["name"];mon=norm(name).replace("NOVIMEBRE","NOVIEMBRE")
            if sh.attrib.get("state","visible")!="visible" or mon not in MONTHS:continue
            target=links[sh.attrib[RID]]
            path=posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/"+target)
            if not path.startswith("xl/worksheets/"):raise ValueError("Referencia inválida")
            tree=read_xml(z,path);d={};hidden=set()
            for col in tree.findall("x:cols/x:col",NS):
                if col.attrib.get("hidden")=="1":hidden.update(range(int(col.attrib["min"]),min(50,int(col.attrib["max"]))+1))
            for row in tree.findall("x:sheetData/x:row",NS):
                i=int(row.attrib["r"])
                if i>500 or row.attrib.get("hidden")=="1":continue
                for cell in row.findall("x:c",NS):
                    j=column_index(cell.attrib["r"])
                    if j>44:continue
                    raw=cell.findtext("x:v",None,NS);typ=cell.attrib.get("t","n")
                    if typ=="s" and raw is not None:v=ss[int(raw)]
                    elif typ=="inlineStr":v="".join(t.text or "" for t in cell.findall(".//x:t",NS))
                    elif raw is None:continue
                    elif typ in ("str","e","d"):v=raw
                    else:
                        v=float(raw)
                        if not math.isfinite(v):raise ValueError("Número inválido")
                    d[i,j]=v
            if tipo=="vero":
                h=next((i for i in range(1,6) if norm(d.get((i,2)))=="RANK" and norm(d.get((i,3)))=="SECCION" and norm(d.get((i,19)))=="TDA"),None)
                if h is None:raise ValueError("Estructura INFO VERO no reconocida: "+name)
                a,b=int(d[h-1,6]),int(d[h-1,9])
                if b!=a+1 or int(d[h-1,20])!=a or int(d[h-1,24])!=b:raise ValueError("Años no coincidentes")
                headers=["RANK","SECCIÓN","SUBCATEGORÍA",f"ID {a}",f"PZ {a}",f"VENTA $ {a}",f"UTILIDAD {a}",f"ID {b}",f"PZ {b}",f"VENTA $ {b}",f"UTILIDAD {b}","% VAR ID","% VAR PZ","% VAR $","% VAR UTIL."]
                kinds=["n","t","t","n","n","$","$","n","n","$","$","%","%","%","%"]
                h2=["RANK","TIENDA",f"VENTA $ {a}",f"PZ {a}",f"COSTO {a}",f"UTILIDAD {a}",f"VENTA $ {b}",f"PZ {b}",f"COSTO {b}",f"UTILIDAD {b}","% VAR $","% VAR PZ","% VAR COSTO","% VAR UTIL."]
                k2=["n","t","$","n","$","$","$","n","$","$","%","%","%","%"]
                left=(2,16);right=(18,31);first=h+1
            else:
                if norm(d.get((2,1)))!="TOP" or norm(d.get((2,3)))!="SUBCATEGORIA" or norm(d.get((2,25)))!="TIENDA" or norm(d.get((1,24)))!="LENCERIA":raise ValueError("Estructura Lencería no reconocida")
                if mon not in norm(d.get((1,1))):raise ValueError("Mes no coincide")
                a,b,c=[int(re.search(r"20\d{2}",str(d[2,j])).group()) for j in (4,5,6)]
                if (a+1,a+2)!=(b,c):raise ValueError("Años no consecutivos")
                headers=["TOP","SECCIÓN","SUBCATEGORÍA",f"MOD {a}",f"MOD {b}",f"MOD {c}","% MOD AA","% MOD ACT",f"PZ {a}",f"PZ {b}",f"PZ {c}","% PZ AA","% PZ ACT",f"VENTA $ {a}",f"VENTA $ {b}",f"VENTA $ {c}","% $ AA","% $ ACT",f"UTILIDAD {a}",f"UTILIDAD {b}",f"UTILIDAD {c}","% 80/20"]
                kinds=["n","t","t","n","n","n","%","%","n","n","n","%","%","$","$","$","%","%","$","$","$","%"]
                h2=["TOP","TIENDA",f"PZ {a}",f"PZ {b}",f"PZ {c}","% PZ AA","% PZ ACT",f"VENTA $ {a}",f"VENTA $ {b}",f"VENTA $ {c}","% $ AA","% $ ACT",f"COSTO {a}",f"COSTO {b}",f"COSTO {c}","% COSTO AA","% COSTO ACT",f"UTILIDAD {a}",f"UTILIDAD {b}",f"UTILIDAD {c}","% 80/20"]
                k2=["n","t","n","n","n","%","%","$","$","$","%","%","$","$","$","%","%","$","$","$","%"]
                b=c;left=(1,22);right=(24,44);first=3
            def build(title,heads,ks,span,shop=False):
                rows=[]
                for i in range(first,max(x[0] for x in d)+1):
                    vals=[d.get((i,j)) for j in range(span[0],span[1]+1)]
                    if not any(v is not None for v in vals):continue
                    labels=[norm(v) for v in vals[:2 if shop else 3]]
                    total=next((x for x in labels if x.startswith("TOTAL")),None)
                    if total:
                        kind="grand" if total in ("TOTAL","TOTAL GENERAL") else "total"
                        if isinstance(vals[0],str):vals[1]=vals[0];vals[0]=None
                    elif isinstance(vals[0],(int,float)) and (vals[1] if shop else vals[2]):kind=""
                    else:continue
                    rows.append((vals,kind))
                    if kind=="grand" and (tipo=="vero" or shop):break
                if not rows or rows[-1][1]!="grand":raise ValueError("Falta total en "+title+" / "+name)
                idx=[i for i in range(len(heads)) if i+span[0] not in hidden]
                if tipo=="lenceria" and not shop:
                    group=""
                    for vals,kind in rows:
                        if kind=="grand":vals[1]="TOTAL "+group;vals[0]=None
                        elif vals[1]:group=str(vals[1])
                        else:vals[1]=group
                t=table(title,[heads[i] for i in idx],[ks[i] for i in idx],[([r[i] for i in idx],kind) for r,kind in rows],sem=tuple(n for n,i in enumerate(idx) if ks[i]=="%" and "80/20" not in heads[i]))
                t["note"]="FUENTE COMPRADOR · Valores originales de Excel; no se suman a la base general. — = sin dato."
                return t
            period=f"{b:04d}-{MONTHS.index(mon)+1:02d}"
            if period in out:raise ValueError("Mes repetido")
            out[period]=dict(hoja=name,tablas=[build("SECCIÓN Y SUBCATEGORÍA",headers,kinds,left),build("VENTA POR TIENDA / CANAL",h2,k2,right,True)])
    if not out:raise ValueError("Sin hojas mensuales visibles")
    return out
def connect(root):
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    db=sqlite3.connect(root/"compradores_mensuales.sqlite",timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS cierres(tipo TEXT,periodo TEXT,datos TEXT,PRIMARY KEY(tipo,periodo))")
    return db
def save(root,tipo,blob,name,actor,replace):
    data=parse(blob,tipo)
    if shutil.disk_usage(root.parent if root.parent.exists() else root.parent.parent).free<200*1024*1024+2*len(blob):raise ValueError("Espacio insuficiente")
    with closing(connect(root)) as db:
        db.execute("BEGIN IMMEDIATE")
        for p,d in data.items():
            if not replace and db.execute("SELECT 1 FROM cierres WHERE tipo=? AND periodo=?",(tipo,p)).fetchone():raise ValueError("Ya existe cierre "+p+"; autoriza sustituir")
            d.update(archivo=Path(name).name,fecha=datetime.now(timezone.utc).isoformat(),actor=actor,sha256=hashlib.sha256(blob).hexdigest())
            db.execute("INSERT OR REPLACE INTO cierres VALUES(?,?,?)",(tipo,p,json.dumps(d,ensure_ascii=False,allow_nan=False)))
        db.commit()
    return sorted(data)
def install(m,auth,layout,e):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente"/"mensuales_comprador"
    def get(tipo,periodo):
        if tipo not in KINDS:raise HTTPException(422,"Fuente inválida")
        from reportes_periodo_vigente import month
        from reportes_info_vero_auto import historical,automatic
        p=periodo or month()
        if not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])",p):raise HTTPException(422,"Mes inválido")
        periods=[];r=None
        if (root/"compradores_mensuales.sqlite").is_file():
            with closing(connect(root)) as db:
                periods=[x[0] for x in db.execute("SELECT periodo FROM cierres WHERE tipo=? ORDER BY periodo DESC",(tipo,))]
                r=db.execute("SELECT datos FROM cierres WHERE tipo=? AND periodo=?",(tipo,p)).fetchone()
        try:hist=historical().get(tipo)
        except (ValueError,OSError,KeyError,IndexError) as ex:raise HTTPException(503,"No se pudo verificar histórico INFO VERO") from ex
        if hist:periods.append("2026-11")
        dest=root.parent/"agregado.sqlite"
        if dest.is_file():
            from reportes_privados_integracion import open_db
            with closing(open_db(dest)) as db:
                periods.extend(x[0] for x in db.execute("SELECT DISTINCT substr(fecha,1,7) FROM v WHERE familia='ROPA' AND fecha>='2026-12-01'"))
                if p>="2026-12":
                    d=automatic(db,tipo,p)
                    if d:return d,sorted(set(periods),reverse=True)
        return (dict(json.loads(r[0]),periodo=p) if r else hist if p=="2026-11" else None),sorted(set(periods),reverse=True)
    @m.app.get("/reportes-comerciales/comprador-mensual")
    def page(request:Request,tipo:str="vero",periodo:str="",vista:int=0):
        from reportes_periodo_vigente import month
        periodo=periodo or month()
        auth(m,request);d,ps=get(tipo,periodo)
        ps=sorted(set(ps+[periodo,month()]),reverse=True)
        p=d["periodo"] if d else periodo
        out='<nav><a class=btn href="/reportes-comerciales">Reportes</a><a class=btn href="/reportes-comerciales/administracion">Administración</a><a class="btn primary" href="?tipo='+e(tipo)+'">INFO VERO</a></nav><h1>INFO VERO</h1>'
        out+='<nav aria-label="Reportes mensuales">'+''.join('<a class="btn '+("primary" if k==tipo else "")+'" href="?'+e(urlencode(dict(tipo=k,periodo=p)))+'"'+(' aria-current="page"' if k==tipo else '')+'>'+label+'</a>' for k,label in (("vero","Ropa mensual"),("lenceria","Lencería mensual")))+'</nav>'
        if not d:
            if ps:out+='<form class="filters panel"><input type=hidden name=tipo value="'+e(tipo)+'"><label>Mes<select name=periodo>'+''.join(f'<option {"selected" if q==p else ""}>{e(q)}</option>' for q in ps)+'</select></label><button>Consultar</button></form>'
            return layout("INFO VERO",out+'<p class=notice>Sin ventas disponibles para el periodo. Consulta otro mes o actualiza la base comercial.</p>')
        if not 0<=vista<len(d["tablas"]):raise HTTPException(422,"Vista inválida")
        p=d["periodo"];out+='<form class="filters panel"><input type=hidden name=tipo value="'+e(tipo)+'"><label>Mes<select name=periodo>'+''.join(f'<option {"selected" if q==p else ""}>{e(q)}</option>' for q in ps)+'</select></label><button>Consultar</button></form><p class=muted>Fuente: '+e(d["archivo"])+' · '+e(d["hoja"])+'</p>'
        tabs=''.join(f'<a class="btn {"primary" if j==vista else ""}" href="?{urlencode(dict(tipo=tipo,periodo=p,vista=j))}">{e(t["title"])}</a>' for j,t in enumerate(d["tablas"]))
        links=''.join(f'<a class=btn href="/reportes-comerciales/comprador-mensual/archivo?{urlencode(dict(tipo=tipo,periodo=p,vista=vista,formato=k))}">Descargar {n}</a>' for k,n in (("pdf","PDF · 1 hoja"),("png","recorte PNG")))
        return layout(KINDS[tipo],out+matrix_html(d["tablas"][vista],KINDS[tipo]+" | "+p,links,tabs))
    @m.app.get("/reportes-comerciales/comprador-mensual/archivo")
    def archivo(request:Request,tipo:str,periodo:str="",vista:int=0,formato:str="pdf"):
        auth(m,request);d,_=get(tipo,periodo)
        if not d:raise HTTPException(409,"Sin cierre publicado")
        if formato not in ("pdf","png") or not 0<=vista<len(d["tablas"]):raise HTTPException(422,"Vista o formato inválido")
        try:b=(pdf if formato=="pdf" else png)(d["tablas"][vista],KINDS[tipo]+" | "+d["periodo"])
        except ValueError as ex:raise HTTPException(422,str(ex))
        return Response(b,media_type="application/pdf" if formato=="pdf" else "image/png",headers={"Cache-Control":"no-store","Content-Disposition":f'attachment; filename="{tipo}_{d["periodo"]}_{vista+1}.{formato}"'})
    @m.app.post("/api/reportes-comerciales/comprador-mensual/cargar")
    async def upload(request:Request,tipo:str,nombre:str,reemplazar:bool=False):
        u=auth(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        if tipo not in KINDS or not nombre.lower().endswith(".xlsx"):raise HTTPException(422,"Selecciona el Excel original")
        if not LOCK.acquire(False):raise HTTPException(409,"Carga en curso")
        try:
            b=bytearray()
            async for chunk in request.stream():
                b.extend(chunk)
                if len(b)>8*1024*1024:raise HTTPException(413,"Excel máximo 8 MB")
            try:ps=await run_in_threadpool(save,root,tipo,bytes(b),nombre,u["username"],reemplazar)
            except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,zipfile.BadZipFile) as ex:raise HTTPException(422,"Carga rechazada: "+str(ex)[:160])
            return {"estado":"INCORPORADO_REVISION","periodos":ps}
        finally:LOCK.release()
