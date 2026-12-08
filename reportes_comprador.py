"""Ventas por comprador: captura privada del recorte original de Excel.
No suma a la base comercial ni publica archivos fuente en Git.
Conserva valores de fórmulas almacenados por Excel, columnas visibles y orden original.
"""
import io,json,math,os,re,shutil,tempfile,threading,zipfile,hashlib,posixpath
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from fastapi import Request,HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from reportes_privados_recortes import table,html as matrix_html,pdf,png

KINDS={"ropa":("Ropa","TOTO","LICENCIAS ROPA"),"ol":("Otras Líneas","DISNEY","LICENCIAS OL")}
MAX=8*1024*1024
EXPANDED=40*1024*1024
RESERVE=200*1024*1024
LOCK=threading.Lock()
NS={"x":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
RID="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

def column_index(ref):
    v=0
    for ch in re.match(r"^[A-Z]+",ref).group():v=v*26+ord(ch)-64
    return v

def read_xml(z,path):
    data=z.read(path)
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():raise ValueError("XML no permitido")
    return ET.fromstring(data)

def parse(blob,kind):
    if kind not in KINDS:raise ValueError("Fuente no reconocida")
    label,sheet,title=KINDS[kind]
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        if len(z.infolist())>400 or sum(x.file_size for x in z.infolist())>EXPANDED:raise ValueError("Excel expandido demasiado grande")
        wb=read_xml(z,"xl/workbook.xml")
        links={r.attrib["Id"]:r.attrib["Target"] for r in read_xml(z,"xl/_rels/workbook.xml.rels") if r.attrib.get("TargetMode")!="External"}
        sh=next((s for s in wb.findall("x:sheets/x:sheet",NS) if s.attrib.get("name","").strip().upper()==sheet),None)
        if sh is None:raise ValueError("No existe la hoja "+sheet)
        target=links[sh.attrib[RID]]
        path=posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/"+target)
        if not path.startswith("xl/worksheets/"):raise ValueError("Referencia de hoja inválida")
        root=read_xml(z,path)
        ss=[]
        if "xl/sharedStrings.xml" in z.namelist():
            ss=["".join(t.text or "" for t in item.findall(".//x:t",NS)) for item in read_xml(z,"xl/sharedStrings.xml")]
        cells={};hidden=set()
        for c in root.findall("x:cols/x:col",NS):
            if c.attrib.get("hidden")=="1":
                hidden.update(range(int(c.attrib["min"]),int(c.attrib["max"])+1))
        for row in root.findall("x:sheetData/x:row",NS):
            nr=int(row.attrib["r"])
            if nr>500:raise ValueError("El recorte excede 500 filas")
            for c in row.findall("x:c",NS):
                v=c.find("x:v",NS);typ=c.attrib.get("t","n");col=column_index(c.attrib["r"])
                if col>250:continue
                raw=v.text if v is not None else None
                if typ=="s" and raw is not None:val=ss[int(raw)]
                elif typ=="inlineStr":val="".join(t.text or "" for t in c.findall(".//x:t",NS))
                elif typ=="e":val=None
                elif raw is None:val=None
                elif typ=="str":val=raw
                else:
                    val=float(raw)
                    if not math.isfinite(val):raise ValueError("Importe inválido")
                if isinstance(val,str):
                    val=val.strip()
                    if len(val)>200:raise ValueError("Texto demasiado largo")
                cells[nr,col]=val
    if str(cells.get((1,1),"")).upper().strip()!=title:raise ValueError("La hoja no corresponde a "+label)
    expected={"RANK","TIENDA","VENTA EN $","VENTA PZ","EX TOTAL","SUG 7","DDI"}
    cols=[j for (i,j),v in sorted(cells.items()) if i==3 and j not in hidden and v in expected]
    headers=[cells[3,j] for j in cols]
    if headers[:2]!=["RANK","TIENDA"] or headers[-3:]!=["EX TOTAL","SUG 7","DDI"]:raise ValueError("Encabezados originales no reconocidos")
    kinds=["n","t"]+[{"VENTA EN $":"$","VENTA PZ":"n","EX TOTAL":"n","SUG 7":"d","DDI":"d"}[h] for h in headers[2:]]
    bands=[("CLASIFICACIÓN",2)]
    for j,h in zip(cols[2:],headers[2:]):
        band=cells.get((2,j))
        if band:
            bands.append((str(band),1))
        else:
            if len(bands)<2:raise ValueError("Encabezado de mes faltante")
            bands[-1]=(bands[-1][0],bands[-1][1]+1)
    if bands[-2]!=("VENTA TOTAL",2) or bands[-1]!=("INVENTARIO",3) or any(n!=2 for _,n in bands[1:-1]):raise ValueError("Bloques mensuales inválidos")
    rows=[];summary={};stores=set()
    for i in sorted({i for i,j in cells if i>=4}):
        a,b=cells.get((i,cols[0])),cells.get((i,cols[1]))
        if a is None and not b:continue
        vals=[cells.get((i,j)) for j in cols]
        if isinstance(a,(int,float)) and 1<=a<=500 and isinstance(b,str) and b:
            if b in stores:raise ValueError("Tienda repetida")
            stores.add(b)
            rowkind=""
        elif isinstance(a,(int,float)) and 2000<=a<=2100:
            if a in summary:raise ValueError("Año total repetido")
            vals[0]=None;vals[1]=str(int(a));summary[a]=vals;rowkind="grand"
        elif isinstance(a,str) and a.upper()=="% VAR":
            vals[0]=None;vals[1]="% VAR";rowkind="variation"
            vals=[f"{v:.1%}" if j>=2 and isinstance(v,(int,float)) else v for j,v in enumerate(vals)]
        else:continue
        for j,v in enumerate(vals):
            if isinstance(v,str) and v in ("-","—",""):vals[j]=None
            elif j>=2 and isinstance(v,str) and rowkind!="variation":raise ValueError("Valor no numérico en columna de medida")
        rows.append((vals,rowkind))
    if not stores or not summary or len(rows)>503:raise ValueError("No hay filas válidas")
    current=max(summary);reported=summary[current];checks=[]
    for j in range(len(headers)-5,len(headers)-1):
        vs=[r[j] for r,k in rows if k=="" and isinstance(r[j],(float,int))]
        if not vs or not isinstance(reported[j],(float,int)):continue
        delta=sum(vs)-reported[j]
        if abs(delta)>0.05:checks.append({"indicador":headers[j],"diferencia":round(delta,4)})
    # Verifica ventas acumuladas vs detalle; conserva diferencias de origen.
    if kind=="ropa" and any(n.upper()=="DICIEMBRE" for n,_ in bands):
        warnings=["El acumulado 2026 incluye diciembre; el acumulado 2025 puede excluirlo según la fórmula original. No es una comparación homogénea hasta conciliar el corte."]
    else:warnings=["Se respetan las columnas visibles de la hoja original; los meses ocultos no se duplican."]
    warnings.append("Cifras de origen guardadas por Excel; no se recalculan ni se suman a las ventas generales. Corte de inventario y periodos parciales según archivo, sin inferir fechas.")
    return {"schema":1,"tipo":kind,"hoja":sheet,"titulo":title,"encabezados":headers,"formatos":kinds,"bandas":bands,"filas":rows,"tiendas":len(stores),"controles":checks,"advertencias":warnings}

def save(root,kind,blob,name,actor,replace):
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    path=root/(kind+".json")
    if path.exists() and not replace:raise ValueError("Ya existe una versión; autoriza su sustitución")
    if shutil.disk_usage(root).free<RESERVE+len(blob)*2:raise ValueError("Espacio insuficiente para proteger Operativo")
    data=parse(blob,kind)
    data.update(archivo=Path(name).name[:180],sha256=hashlib.sha256(blob).hexdigest(),cargado=datetime.now(timezone.utc).isoformat(),actor=actor)
    fd,tmp=tempfile.mkstemp(dir=root,prefix="comprador-",suffix=".tmp")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as out:json.dump(data,out,ensure_ascii=False,allow_nan=False);out.flush();os.fsync(out.fileno())
        os.replace(tmp,path)
    finally:Path(tmp).unlink(missing_ok=True)
    return data

def get(root,kind):
    if kind not in KINDS:raise HTTPException(422,"Selecciona Ropa u Otras Líneas")
    p=root/(kind+".json")
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
def matrix(data):
    h=data["encabezados"]
    t=table(data["titulo"]+" · "+data["hoja"],h,data["formatos"],data["filas"],data["bandas"],ddi=(len(h)-1,),black=True)
    t["note"]="FUENTE ORIGINAL · Cifras de revisión del Excel. Se preservan acumulados, valores guardados y columnas visibles."
    return t

def install(m,auth,layout,e,allow_import=True):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente"/"compradores"
    def nav(tipo,modo):
        return '<nav><a class=btn href="/reportes-comerciales">Reportes</a><a class=btn href="/reportes-comerciales/administracion">Administración</a>'+''.join(f'<a class="btn {"primary" if k==tipo else ""}" href="/reportes-comerciales/compradores?tipo={k}&amp;modo={modo}">{e("Ropa" if k=="ropa" else "OL")}</a>' for k,n in KINDS.items())+'</nav>'
    @m.app.get("/reportes-comerciales/compradores")
    def page(request:Request,tipo:str="ropa",modo:str="comprador"):
        u=auth(m,request);data=get(root,tipo)
        if modo not in ("comprador","disney"):raise HTTPException(422,"Modo inválido")
        title=("Disney" if modo=="disney" else "Ventas por comprador")+" · "+KINDS[tipo][0]
        out=nav(tipo,modo)+"<h1>"+e(title)+"</h1>"
        if not allow_import:out+='<p class=notice>Archivo histórico de referencia; consulta Disney en la base central.</p><a class=btn href="/reportes-comerciales?reporte=disney">Disney · Base central</a>'
        if data is None:return layout(title,out+'<section class=panel><h2>'+e(KINDS[tipo][0])+'</h2><p>Sin archivo publicado. Selecciona la fuente Ventas por comprador en Administración.</p><a class="btn primary" href="/reportes-comerciales/administracion">Cargar Excel original</a></section>')
        out+='<p class=muted>Archivo: '+e(data["archivo"])+' · Hoja '+e(data["hoja"])+' · '+str(data["tiendas"])+' tiendas/canales · Cargado '+e(data["cargado"])+'</p>'
        for n in data["advertencias"]:out+='<p class=notice>'+e(n)+'</p>'
        for c in data["controles"]:out+='<p class=notice>Control de '+e(c["indicador"])+': suma de filas menos total publicado = '+e(c["diferencia"])+'</p>'
        links="".join(f'<a class=btn href="/reportes-comerciales/compradores/archivo?{urlencode(dict(tipo=tipo,formato=x))}">Descargar {n}</a>' for x,n in (("pdf","PDF · 1 hoja"),("png","recorte PNG")))
        return layout(title,out+matrix_html(matrix(data),"Hoja "+data["hoja"]+" | "+data["archivo"],links,""))
    @m.app.get("/reportes-comerciales/compradores/archivo")
    def archivo(request:Request,tipo:str="ropa",formato:str="pdf"):
        auth(m,request);data=get(root,tipo)
        if data is None:raise HTTPException(409,"Sin archivo publicado")
        if formato not in ("pdf","png"):raise HTTPException(422,"Formato inválido")
        try:blob=(pdf if formato=="pdf" else png)(matrix(data),"Hoja "+data["hoja"]+" | "+data["archivo"])
        except ValueError as ex:raise HTTPException(422,str(ex))
        return Response(blob,media_type="application/pdf" if formato=="pdf" else "image/png",headers={"Cache-Control":"no-store","Content-Disposition":f'attachment; filename="VENTAS_COMPRADOR_{tipo}.{formato}"'})
    @m.app.post("/api/reportes-comerciales/compradores/cargar")
    async def upload(request:Request,tipo:str,nombre:str,reemplazar:bool=False):
        u=auth(m,request,True)
        if not allow_import:raise HTTPException(410,"Fuente histórica de referencia; actualiza ventas, metas y existencias en el centro de carga central.")
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        if tipo not in KINDS or not nombre.lower().endswith(".xlsx"):raise HTTPException(422,"Selecciona el Excel original .xlsx y su tipo")
        try:n=int(request.headers.get("content-length","0"))
        except ValueError:raise HTTPException(422,"Tamaño inválido")
        if not 0<n<=MAX:raise HTTPException(413,"Excel máximo 8 MB")
        if not LOCK.acquire(False):raise HTTPException(409,"Otra carga de compradores en curso")
        try:
            blob=bytearray()
            async for chunk in request.stream():
                blob.extend(chunk)
                if len(blob)>n:raise HTTPException(413,"Tamaño fuera de límite")
            if len(blob)!=n:raise HTTPException(422,"Archivo incompleto")
            try:data=await run_in_threadpool(save,root,tipo,bytes(blob),nombre,u["username"],reemplazar)
            except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,zipfile.BadZipFile,ET.ParseError) as ex:raise HTTPException(422,"Carga rechazada: "+str(ex)[:180]) from ex
            return {"estado":"INCORPORADO_REVISION","hoja":data["hoja"],"tiendas":data["tiendas"],"controles":data["controles"]}
        finally:LOCK.release()
