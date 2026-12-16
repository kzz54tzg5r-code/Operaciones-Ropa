"""Escalafón privado mensual. Fuentes comerciales compartidas sólo en lectura.
La plantilla y las fotos se guardan exclusivamente en el disco privado de Render.
"""
from calendar import monthrange
from contextlib import closing
from copy import copy
from datetime import date
from html import escape
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4
import base64,json,math,os,posixpath,re,sqlite3,threading,zipfile
from xml.etree import ElementTree as ET
from fastapi import Request,HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from reportes_scorecard_automatico import canonical,period_ok

URL="/reportes-comerciales/escalafon"
API="/api/reportes-comerciales/escalafon"
LIMIT=25*1024*1024
LOCK=threading.RLock()
SHEET="ROPA Y OTRAS LINEAS"
COUNT=65
PCTS={12,13,15,16,19,20,23,24,*range(25,38),40,41,42,43,46,47,50,51,54,55,*range(56,66)}
# Los índices son de Excel (1..65).
PCTS={12,13,15,16,19,20,23,24,*range(25,38),40,41,43,44,46,47,50,51,54,55,*range(56,66)}
# AL/AM son ventas, AP es presupuesto; AN/AO/AQ/AR son porcentajes.
PCTS={12,13,15,16,19,20,23,24,*range(25,38),40,41,42+0,43,46,47,50,51,54,55,*range(56,66)}-{38,39,42,48,49,52,53}
MONEY={10,11,14,38,39,42}
# Bloques idénticos desplazados 28 columnas.
CALC={12,13,15,16,19,20,23,24,31,33,36,37}
AUTO={10,11,14}
def clean(value):
    if value is None or isinstance(value,(int,float,str,bool)):
        if isinstance(value,float) and not math.isfinite(value):return None
        return value if not isinstance(value,str) or not value.startswith(("#VALUE!","#REF!","#DIV/0!","#N/A","#NAME?","#NUM!")) else None
    return str(value)
def line(vals):
    return "OTROS" if any(str(vals[i-1] or "").strip() for i in (6,9)) and not any(str(vals[i-1] or "").strip() for i in (7,8)) else "ROPA"
def snapshot(path,obj):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    tmp=path.with_name(path.name+"."+uuid4().hex+".tmp")
    try:
        with tmp.open("w",encoding="utf-8") as f:json.dump(obj,f,ensure_ascii=False,allow_nan=False)
        os.chmod(tmp,0o600);os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)
def ratio(a,b):
    return a/b if isinstance(a,(int,float)) and isinstance(b,(int,float)) and b else None
def weighted(v):
    return None if v is None else .15 if v>=1 else .10 if v>=.95 else .05 if v>=.90 else .025 if v>=.85 else 0
def calculate(vals,metrics):
    out=list(vals)
    families=[]
    if out[6] or out[7]:families.append(("ROPA",0))
    if out[5] or out[8]:families.append(("OTROS",28))
    if not families:families=[(line(out),0 if line(out)=="ROPA" else 28)]
    for fam,k in families:
        def g(n):return out[n+k-1]
        def w(n,v):out[n+k-1]=v
        ly,now,budget=metrics.get((canonical(out[0] or ""),fam),(None,None,None))
        w(10,ly);w(11,now);w(14,budget)
        for a,b in ((12,13),(15,16)):
            v=ratio(g(11),g(10 if a==12 else 14));w(a,v);w(b,weighted(v))
        v=ratio(g(18),g(17));w(19,v);w(20,None if v is None else .15 if v==0 else .10 if v<=.01 else .05 if v<=.015 else 0)
        v=ratio(g(22),g(21));w(23,v);w(24,None if v is None else .05 if v<=.30 else .025 if v<.40 else .01 if v<.50 else 0)
        a=[g(i) for i in range(25,31)];w(31,sum(a) if all(isinstance(x,(int,float)) for x in a) else None)
        v=g(32);w(33,None if not isinstance(v,(int,float)) else .10 if v<=.025 else .05 if v<=.05 else .025 if v<=.10 else 0)
        a=[g(34),g(35)];v=sum(a)/2 if all(isinstance(x,(int,float)) for x in a) else None
        w(36,v);w(37,v*.20 if v is not None else None)
    return out
def metrics(dest,period):
    out={};warnings=[]
    if not dest.is_file():return out,["Sin base comercial cargada."]
    y,m=map(int,period.split("-")); old=f"{y-1}-{m:02d}"
    with closing(sqlite3.connect(dest.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        raw=db.execute("SELECT json FROM meta").fetchone()
        meta=json.loads(raw[0]) if raw else {}
        targets={(canonical(s),f):v for p,f,s,v,src in meta.get("scorecard",{}).get("metas",[]) if p==period and canonical(s)!="CIA"}
        if y==2026:
            f=Path(__file__).resolve().parent/"data"/"metas_ropa_2026.json"
            if f.is_file():
                for s,months in json.loads(f.read_text(encoding="utf-8")).get("stores",{}).items():
                    if f"{m:02d}" in months:targets.setdefault((canonical(s),"ROPA"),months[f"{m:02d}"])
        sales={}
        for p in (old,period):
            yy,mm=map(int,p.split("-"));a=p+"-01";b=f"{p}-{monthrange(yy,mm)[1]:02d}"
            for fam in ("ROPA","OTROS"):
                days=db.execute("SELECT COUNT(DISTINCT fecha) FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(fam,a,b)).fetchone()[0]
                if days<monthrange(yy,mm)[1]:warnings.append(f"{p} · {fam}: {days} días de venta cargados.")
                for s,v in db.execute("SELECT tienda,SUM(pesos) FROM v WHERE familia=? AND fecha BETWEEN ? AND ? GROUP BY tienda",(fam,a,b)):
                    key=(canonical(s),fam,p);sales[key]=sales.get(key,0)+v
        keys=set(targets)|{(s,f) for s,f,p in sales}
        for s,f in keys:out[s,f]=(sales.get((s,f,old)),sales.get((s,f,period)),targets.get((s,f)))
    return out,warnings
def picture(raw):
    from PIL import Image,ImageOps
    with Image.open(BytesIO(raw)) as im:
        if im.width*im.height>24000000:raise ValueError("Imagen demasiado grande")
        im=ImageOps.exif_transpose(im).convert("RGB");im.thumbnail((320,320))
        b=BytesIO();im.save(b,"JPEG",quality=85,optimize=True)
    return base64.b64encode(b.getvalue()).decode("ascii")
def photos_from_excel(path):
    """Lee tanto imágenes flotantes como las modernas imágenes dentro de celda."""
    pics={}; R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist())>180*1024*1024:raise ValueError("Excel expandido demasiado grande")
        def xml(name):return ET.fromstring(z.read(name))
        def rels(part):
            d,b=posixpath.split(part)
            name=posixpath.join(d,"_rels",b+".rels")
            if name not in z.namelist():return {}
            return {r.get("Id"):posixpath.normpath(posixpath.join(d,r.get("Target").lstrip("/"))) if not r.get("Target").startswith("/") else r.get("Target").lstrip("/") for r in xml(name) if r.get("TargetMode")!="External"}
        wb=xml("xl/workbook.xml");link=rels("xl/workbook.xml")
        sheet=next(s for s in wb.findall(".//{*}sheet") if s.get("name")==SHEET)
        part=link[sheet.get(R+"id")]; sr=xml(part); sl=rels(part)
        def add(row,img):
            if 4<=row<=1000 and img.startswith("xl/media/") and img in z.namelist():
                try:pics[row]=picture(z.read(img))
                except (ValueError,OSError):pass
        for drawing in sr.findall("{*}drawing"):
            target=sl.get(drawing.get(R+"id"))
            if not target:continue
            dr=xml(target);dl=rels(target)
            for anchor in dr:
                fr=anchor.find("{*}from");blip=anchor.find(".//{*}blip")
                if fr is not None and blip is not None and fr.findtext("{*}col")=="3":
                    img=dl.get(blip.get(R+"embed"))
                    if img:add(int(fr.findtext("{*}row"))+1,img)
        try:
            vm=xml("xl/metadata.xml").find("{*}valueMetadata")
            rv=xml("xl/richData/rdrichvalue.xml")
            rr=xml("xl/richData/richValueRel.xml");rl=rels("xl/richData/richValueRel.xml")
            for c in sr.findall(".//{*}c"):
                ref=c.get("r","")
                if not re.fullmatch(r"D\d+",ref) or not c.get("vm"):continue
                idx=int(vm[int(c.get("vm"))-1][0].get("v"));ix=int(rv[idx][0].text)
                img=rl.get(rr[ix].get(R+"id"))
                if img:add(int(ref[1:]),img)
        except (KeyError,IndexError,AttributeError,ValueError,TypeError):pass
    return pics
def read_template(path,template):
    from openpyxl import load_workbook,Workbook
    from openpyxl.utils import get_column_letter
    pics=photos_from_excel(path)
    src=load_workbook(path,read_only=True,data_only=True,keep_links=False)
    try:
        if SHEET not in src.sheetnames:raise ValueError("No se encuentra la hoja "+SHEET)
        sh=src[SHEET];out=Workbook();ws=out.active;ws.title=SHEET
        rows=[];head=[]
        for rid,cells in enumerate(sh.iter_rows(min_row=1,max_row=min(sh.max_row or 1000,1000),min_col=1,max_col=COUNT),1):
            vals=[clean(c.value) for c in cells]
            if rid<=3:head.append(vals)
            if rid>3 and (not vals[0] or not vals[1]):continue
            for j,c in enumerate(cells,1):
                n=ws.cell(rid,j)
                if getattr(c,"has_style",False):
                    for attr in ("font","fill","border","alignment","protection","number_format"):
                        setattr(n,attr,copy(getattr(c,attr)))
                if rid<=3:n.value=vals[j-1]
            if rid>3:
                vals[3]=None
                for k in (0,28):
                    for col in AUTO|CALC:vals[col+k-1]=None
                rows.append({"id":uuid4().hex,"style":rid,"v":vals,"photo":pics.get(rid,"")})
        if len(head)!=3 or str(head[2][0]).strip().upper()!="TIENDA" or len(rows)==0:raise ValueError("Estructura de escalafón inválida")
        # Se preservan los anchos de la hoja fuente mediante su XML.
        with zipfile.ZipFile(path) as z:
            ns="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
            w=ET.fromstring(z.read("xl/workbook.xml"));s=next(t for t in w.findall(".//{*}sheet") if t.get("name")==SHEET)
            rel=next(x for x in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")) if x.get("Id")==s.get(ns+"id"))
            target=rel.get("Target");p=target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/"+target)
            sr=ET.fromstring(z.read(p))
            for c in sr.findall(".//{*}col"):
                for col in range(int(c.get("min")),min(COUNT,int(c.get("max")))+1):
                    ws.column_dimensions[get_column_letter(col)].width=float(c.get("width","12"))
            for row in sr.findall(".//{*}row"):
                if row.get("ht"):ws.row_dimensions[int(row.get("r"))].height=float(row.get("ht"))
        ws.freeze_panes="F4";ws.auto_filter.ref=f"A3:BM{max(4,3+len(rows))}"
        # La plantilla compacta conserva el estilo, pero nunca contiene nombres ni fotos.
        out.save(template);out.close()
        return {"head":head,"rows":rows}
    finally:src.close()
def load_month(root,p):
    path=root/(p+".json")
    if path.is_file():return json.loads(path.read_text(encoding="utf-8"))
    previous=sorted(x for x in root.glob("20??-??.json") if x.stem<p)
    if not previous:return {"head":[],"rows":[]}
    src=json.loads(previous[-1].read_text(encoding="utf-8"))
    # Sólo se hereda padrón y foto, nunca indicadores de otro mes.
    for r in src["rows"]:r["v"][9:]=[None]*(COUNT-9)
    return src
def safe_month(p):
    if not period_ok(p):raise HTTPException(422,"Mes inválido")
    return p
def file_export(root,obj,period,values):
    from openpyxl import load_workbook
    from openpyxl.drawing.image import Image
    from openpyxl.utils import get_column_letter
    wb=load_workbook(root/"estilo.xlsx");ws=wb.active
    styles={r["style"]:[copy(ws.cell(r["style"],j)._style) for j in range(1,COUNT+1)] for r in obj["rows"]}
    heights={r["style"]:ws.row_dimensions[r["style"]].height or 54 for r in obj["rows"]}
    ws.delete_rows(4,max(1,ws.max_row-3))
    ws["N1"]="ROPA";ws["AP1"]="OTRAS LINEAS";ws["N3"]="PPTO Mes";ws["AP3"]="PPTO Mes"
    for i,(row,vals) in enumerate(zip(obj["rows"],values),4):
        for j,v in enumerate(vals,1):
            cell=ws.cell(i,j);cell._style=styles[row["style"]][j-1]
            if v is not None:
                cell.value=v
                if isinstance(v,str):cell.data_type="s"
            if j in MONEY:cell.number_format='"$"#,##0'
            if j in PCTS:cell.number_format="0.0%"
        ws.row_dimensions[i].height=max(heights[row["style"]],50)
        if row.get("photo"):
            im=Image(BytesIO(base64.b64decode(row["photo"])));factor=min(76/im.width,64/im.height,1);im.width*=factor;im.height*=factor
            ws.add_image(im,"D"+str(i))
        # Fórmulas comerciales, sin convertir faltantes en cero.
        for offset in (0,28):
            if vals[10+offset] is None:continue
            def addr(n):return get_column_letter(n+offset)+str(i)
            for a,b in ((12,10),(15,14)):
                x=addr(a);v=addr(11);d=addr(b)
                ws[x]=f'=IF(AND(ISNUMBER({v}),ISNUMBER({d}),{d}<>0),{v}/{d},"")'
                w=addr(a+1)
                ws[w]=f'=IF(ISNUMBER({x}),IF({x}>=1,15%,IF({x}>=95%,10%,IF({x}>=90%,5%,IF({x}>=85%,2.5%,0)))),"")'
    ws["E2"]=f"=SUBTOTAL(3,E4:E{max(4,3+len(values))})"
    ws.auto_filter.ref=f"A3:BM{max(4,3+len(values))}"
    ws.freeze_panes="F4"
    ws.print_area=f"A1:BM{max(4,3+len(values))}"
    buf=BytesIO();wb.save(buf);wb.close()
    return buf.getvalue()
def install(m,auth,layout,e):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente"/"escalafon"
    dest=root.parent/"agregado.sqlite"
    def write(request):
        auth(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
    def fmt(v,j):
        if v is None:return "—"
        if j in MONEY and isinstance(v,(int,float)):return "$"+format(v,",.0f")
        if j in PCTS and isinstance(v,(int,float)):return format(v,".1%")
        if isinstance(v,(int,float)):return format(v,",.0f")
        return str(v)
    @m.app.get(URL,include_in_schema=False)
    def page(request:Request,periodo:str="",familia:str="TODAS",tienda:str="TODAS"):
        u=auth(m,request);p=safe_month(periodo or date.today().strftime("%Y-%m"))
        from reportes_privados_integracion import write_block
        can=not write_block(u)
        obj=load_month(root,p)
        metrics_map,warnings=metrics(dest,p)
        rows=[r for r in obj["rows"] if (familia=="TODAS" or line(r["v"])==familia) and (tienda=="TODAS" or canonical(r["v"][0])==tienda)]
        stores=sorted({canonical(r["v"][0]) for r in obj["rows"]})
        options=''.join(f'<option value="{e(s)}"'+(' selected' if tienda==s else '')+'>'+e(s)+'</option>' for s in ["TODAS"]+stores)
        fs=''.join(f'<option value="{f}"'+(' selected' if familia==f else '')+'>'+n+'</option>' for f,n in (("TODAS","Ropa y OL"),("ROPA","Ropa"),("OTROS","OL")))
        params=urlencode(dict(periodo=p,familia=familia,tienda=tienda))
        body='<nav><a class=btn href="/reportes-comerciales">Reportes</a><a class=btn href="/reportes-comerciales/scorecard/automatico">Scorecard</a><a class="btn primary" href="'+URL+'">Escalafón</a></nav><h1>Escalafón · Ropa y Otras Líneas</h1><form class=filters><label>Mes<input type=month name=periodo value="'+p+'" onchange="this.form.submit()"></label><label>Línea<select name=familia onchange="this.form.submit()">'+fs+'</select></label><label>Tienda<select name=tienda onchange="this.form.submit()">'+options+'</select></label><a class=btn href="'+URL+'/excel?'+e(params)+'">Descargar Excel</a></form>'
        body+='<p class=muted>Ventas del mes y del mismo mes anterior anual · presupuesto original por tienda, sin distribuir metas de compañía. — indica información no disponible. '+str(len(rows))+' registros.</p>'
        if warnings:body+='<p class=notice>'+e(" · ".join(warnings))+'</p>'
        if can:
            body+='<details class=panel'+(' open' if not obj["rows"] else '')+'><summary>Importar escalafón del mes</summary><p>Selecciona el Excel original. Se importan padrón, fotos e indicadores manuales; las ventas y el presupuesto se consultan desde la base central. No se reemplaza un mes existente sin autorización.</p><input type=file id=source accept=".xlsx"><button type=button id=import>Importar Excel</button><label><input type=checkbox id=replace> Autorizar reemplazo del mes</label></details>'
        if not obj["head"]:
            return layout("Escalafón",body+'<p class=notice>Primera carga: importa el formato original del escalafón.</p><p id=status role=status></p>'+JS.replace("__PERIOD__",p))
        body+='<p id=status role=status></p><style>.es-wrap{overflow:auto;max-height:72vh;background:white}.es-table{border-collapse:separate;border-spacing:0;width:max-content;font-size:12px}.es-table th,.es-table td{min-width:84px;max-width:150px;white-space:normal;text-align:center;vertical-align:middle;padding:5px;border:0;border-right:1px solid #bfc8d4;border-bottom:1px dotted #8996a7}.es-table thead th{position:sticky;z-index:3;background:#d9d9d9;color:#152c51;height:38px}.es-table thead tr:first-child th{top:0;height:29px;background:#fff}.es-table thead tr:nth-child(2) th{top:29px;height:65px}.es-table td:nth-child(1),.es-table th:nth-child(1){min-width:110px}.es-table td:nth-child(2),.es-table th:nth-child(2){min-width:155px}.es-table td:nth-child(5),.es-table th:nth-child(5){min-width:145px}.es-table thead tr:nth-child(2) th:nth-child(-n+9){background:#0b2459;color:white}.es-table thead tr:nth-child(2) th:nth-child(6),.es-table thead tr:nth-child(2) th:nth-child(7){background:#c4a5e3}.es-table td{height:64px;background:white;position:relative}.es-table .weighted{background:#dedede}.es-table .editable:hover{outline:2px solid #18846b;cursor:pointer}.es-table img{height:56px;max-width:76px;object-fit:contain}.es-table .plus{position:absolute;bottom:-8px;left:4px;height:18px;width:24px;padding:0;opacity:0;z-index:2;border:0;border-radius:9px;background:#006c5d!important}.es-table tr:hover .plus,.es-table .plus:focus{opacity:1}.es-table .editable input{width:100%;padding:3px}.es-table .photo-edit{cursor:pointer}.es-table .photo-edit:hover{outline:2px solid #18846b}@media(hover:none){.es-table .plus{opacity:1}}</style><div class=es-wrap><table class=es-table><thead><tr><th colspan=9>PADRÓN</th><th colspan=28>ROPA</th><th colspan=28>OTRAS LÍNEAS</th></tr><tr>'
        headers=obj["head"][2]
        body+=''.join('<th>'+e(h or "")+'</th>' for h in headers)+'</tr></thead><tbody>'
        for row in rows:
            vals=calculate(row["v"],metrics_map);rid=row["id"];body+='<tr data-id="'+rid+'">'
            for j,v in enumerate(vals,1):
                cls=("weighted " if j in {13,16,20,24,33,37,41,44,48,52,61,65} else "")+("editable" if can and j in (1,2,3,5) else "")
                if j==4:
                    pic=('<img loading=lazy src="'+API+'/foto?periodo='+p+'&id='+rid+'" alt="Foto">') if row.get("photo") else "Sin foto"
                    body+='<td class="'+("photo-edit" if can else "")+'" data-col="4">'+pic+'</td>'
                else:
                    plus='<button class=plus type=button title="Agregar fila debajo" aria-label="Agregar fila debajo">+</button>' if can and j==1 else ""
                    body+='<td class="'+cls+'" data-col="'+str(j)+'">'+e(fmt(v,j))+plus+'</td>'
            body+='</tr>'
        body+='</tbody></table></div>'
        if can:body+='<button type=button id=add>Agregar colaborador</button>'
        return layout("Escalafón",body+JS.replace("__PERIOD__",p))
    @m.app.get(API+"/foto",include_in_schema=False)
    def photo(request:Request,periodo:str,id:str):
        auth(m,request);obj=load_month(root,safe_month(periodo))
        row=next((r for r in obj["rows"] if r["id"]==id),None)
        if not row or not row.get("photo"):raise HTTPException(404)
        return Response(base64.b64decode(row["photo"]),media_type="image/jpeg",headers={"Cache-Control":"private,no-store","X-Content-Type-Options":"nosniff"})
    @m.app.post(API+"/importar")
    async def upload(request:Request,periodo:str,reemplazar:bool=False):
        write(request);p=safe_month(periodo)
        try:n=int(request.headers.get("content-length","0"))
        except ValueError:raise HTTPException(422,"Tamaño inválido")
        if not 0<n<=LIMIT:raise HTTPException(413,"Máximo 25 MB")
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        tmp=root/("carga-"+uuid4().hex+".xlsx");sty=tmp.with_suffix(".style.xlsx")
        try:
            size=0
            with tmp.open("wb") as f:
                async for ch in request.stream():
                    size+=len(ch)
                    if size>LIMIT:raise HTTPException(413,"Máximo 25 MB")
                    f.write(ch)
            if size!=n:raise HTTPException(422,"Carga incompleta")
            def finish():
                with LOCK:
                    target=root/(p+".json")
                    if target.is_file() and not reemplazar:raise HTTPException(409,"Mes existente. Autoriza el reemplazo.")
                    obj=read_template(tmp,sty)
                    # Un único formato estable. Para una nueva carga se usa el formato ya instalado.
                    if not (root/"estilo.xlsx").is_file():os.replace(sty,root/"estilo.xlsx")
                    snapshot(target,obj)
                    return {"filas":len(obj["rows"]),"fotos":sum(bool(r["photo"]) for r in obj["rows"])}
            return await run_in_threadpool(finish)
        except (ValueError,KeyError,zipfile.BadZipFile,OSError) as ex:raise HTTPException(422,"No se pudo leer el escalafón: "+str(ex)[:160])
        finally:tmp.unlink(missing_ok=True);sty.unlink(missing_ok=True)
    @m.app.post(API+"/editar")
    async def edit(request:Request,periodo:str):
        write(request);p=safe_month(periodo)
        try:n=int(request.headers.get("content-length","0"))
        except ValueError:raise HTTPException(422,"Tamaño inválido")
        if not 0<n<=3*1024*1024:raise HTTPException(413,"Edición demasiado grande")
        data=await request.json()
        with LOCK:
            obj=load_month(root,p)
            if not obj["head"]:raise HTTPException(409,"Importa el formato original primero")
            rows=obj["rows"];rid=data.get("id");index=next((i for i,r in enumerate(rows) if r["id"]==rid),None)
            op=data.get("op")
            if op=="insert":
                if len(rows)>=1000:raise HTTPException(422,"Límite de filas")
                family=data.get("familia")
                if family not in ("ROPA","OTROS"):raise HTTPException(422,"Línea inválida")
                vals=[None]*COUNT
                for idx,key in ((0,"tienda"),(1,"puesto"),(2,"nomina"),(4,"nombre")):
                    vals[idx]=str(data.get(key,"")).strip()[:180]
                if not vals[0] or not vals[1]:raise HTTPException(422,"Tienda y puesto obligatorios")
                vals[6 if family=="ROPA" else 5]="ROPA" if family=="ROPA" else "OTRAS LÍNEAS"
                vals[7 if family=="ROPA" else 8]="ROPA" if family=="ROPA" else "O. L."
                style=next((r["style"] for r in rows if line(r["v"])==family),4)
                rows.insert(index+1 if index is not None else len(rows),{"id":uuid4().hex,"style":style,"v":vals,"photo":""})
            else:
                if index is None:raise HTTPException(404,"Fila no encontrada")
                row=rows[index]
                if op=="cell":
                    col=data.get("col")
                    if col not in (1,2,3,5):raise HTTPException(422,"Celda no editable")
                    value=str(data.get("value","")).strip()[:180]
                    if col in (1,2) and not value:raise HTTPException(422,"Campo obligatorio")
                    row["v"][col-1]=value
                elif op=="photo":
                    try:row["photo"]=picture(base64.b64decode(data.get("value",""),validate=True))
                    except (ValueError,OSError):raise HTTPException(422,"Foto inválida")
                else:raise HTTPException(422,"Operación inválida")
            snapshot(root/(p+".json"),obj)
        return {"ok":True}
    @m.app.get(URL+"/excel",include_in_schema=False)
    def export(request:Request,periodo:str,familia:str="TODAS",tienda:str="TODAS"):
        auth(m,request);p=safe_month(periodo);obj=load_month(root,p)
        if not obj["head"] or not (root/"estilo.xlsx").is_file():raise HTTPException(409,"Importa el Excel original")
        obj["rows"]=[r for r in obj["rows"] if (familia=="TODAS" or line(r["v"])==familia) and (tienda=="TODAS" or canonical(r["v"][0])==tienda)]
        mm,_=metrics(dest,p);values=[calculate(r["v"],mm) for r in obj["rows"]]
        raw=file_export(root,obj,p,values)
        return Response(raw,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Cache-Control":"no-store","Content-Disposition":f'attachment; filename="ESCALAFON_ROPA_OL_{p}.xlsx"'})
JS="""<script>
(()=>{const p='__PERIOD__',api='/api/reportes-comerciales/escalafon',status=document.getElementById('status');
const msg=t=>{if(status)status.textContent=t};
async function save(d){msg('Guardando…');try{const r=await fetch(api+'/editar?periodo='+p,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)});const j=await r.json();if(!r.ok)throw Error(j.detail||'No se guardó');location.reload()}catch(e){msg(e.message)}}
const imp=document.getElementById('import');if(imp)imp.onclick=async()=>{const f=document.getElementById('source').files[0];if(!f){msg('Selecciona el Excel original');return}imp.disabled=true;msg('Importando formato y fotos…');try{const r=await fetch(api+'/importar?periodo='+p+'&reemplazar='+document.getElementById('replace').checked,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:f});const j=await r.json();if(!r.ok)throw Error(j.detail||'Carga rechazada');msg(j.filas+' filas y '+j.fotos+' fotos importadas');location.reload()}catch(e){msg(e.message)}finally{imp.disabled=false}};
function insert(id){const tienda=prompt('Tienda');if(!tienda)return;const puesto=prompt('Posición');if(!puesto)return;const f=prompt('Línea: ROPA u OL','ROPA');if(!f)return;const familia=f.toUpperCase()==='ROPA'?'ROPA':f.toUpperCase()==='OL'?'OTROS':null;if(!familia){msg('Selecciona ROPA u OL');return}const nomina=prompt('Nómina (opcional)','');if(nomina===null)return;const nombre=prompt('Nombre (o VACANTE)','VACANTE');if(nombre===null)return;save({op:'insert',id,tienda,puesto,familia,nomina,nombre})}
document.querySelectorAll('.plus').forEach(b=>b.onclick=e=>{e.stopPropagation();insert(b.closest('tr').dataset.id)});
const add=document.getElementById('add');if(add)add.onclick=()=>insert(null);
document.querySelectorAll('.editable').forEach(td=>td.onclick=e=>{if(e.target.closest('button')||td.querySelector('input'))return;const col=Number(td.dataset.col),id=td.closest('tr').dataset.id,old=td.childNodes[0]?.textContent.trim()||'',input=document.createElement('input');input.value=old==='—'?'':old;td.textContent='';td.append(input);input.focus();input.select();let canceled=false;input.onkeydown=e=>{if(e.key==='Escape'){canceled=true;location.reload()}if(e.key==='Enter')input.blur()};input.onblur=()=>{if(!canceled&&input.value!==(old==='—'?'':old))save({op:'cell',id,col,value:input.value});else if(!canceled)location.reload()}});
document.querySelectorAll('.photo-edit').forEach(td=>td.onclick=()=>{const f=document.createElement('input');f.type='file';f.accept='image/png,image/jpeg,image/webp';f.onchange=()=>{const file=f.files[0];if(!file)return;if(file.size>2*1024*1024){msg('Foto máxima 2 MB');return}const r=new FileReader();r.onload=()=>save({op:'photo',id:td.closest('tr').dataset.id,value:String(r.result).split(',')[1]});r.readAsDataURL(file)};f.click()});
})();
</script>"""
