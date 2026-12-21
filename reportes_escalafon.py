"""Escalafón privado mensual. Fuentes comerciales compartidas sólo en lectura.
La plantilla y las fotos se guardan exclusivamente en el disco privado de Render.
"""
from calendar import monthrange
from contextlib import closing
from copy import copy
from datetime import date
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
PCTS_BASE={12,13,15,16,19,20,23,24,*range(25,38)}
PCTS=PCTS_BASE|{n+28 for n in PCTS_BASE}
MONEY={10,11,14,38,39,42}
# Bloques idénticos desplazados 28 columnas.
CALC={12,13,15,16,19,20,23,24,31,33,36,37}
AUTO={10,11,14}
MODEL_COLS={17,18,21,22}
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
def numeric(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)
def ratio(a,b):
    return a/b if numeric(a) and numeric(b) and b else None
def weighted(v):
    # M/P (AO/AR): mismos tramos del archivo original, sin reinterpretarlos.
    return None if v is None else .15 if v>=1 else .10 if v>=.95 else .05 if v>=.90 else .025 if v>=.85 else 0
def active_families(vals):
    families=[]
    if vals[6] or vals[7]:families.append(("ROPA",0))
    if vals[5] or vals[8]:families.append(("OTROS",28))
    if not families:families=[(line(vals),0 if line(vals)=="ROPA" else 28)]
    return families
def evaluation_weight(head,k):
    if head and len(head)>1 and len(head[1])>35+k:
        x=head[1][35+k]
        if numeric(x):return x
    return .20
def calculate(vals,metrics,head=None,model_counts=None):
    out=list(vals)
    families=active_families(out)
    active_offsets={k for _,k in families}
    for k in (0,28):
        if k not in active_offsets:
            for col in AUTO|CALC|MODEL_COLS:out[col+k-1]=None
    for fam,k in families:
        def g(n):return out[n+k-1]
        def w(n,v):out[n+k-1]=v
        ly,now,budget=metrics.get((canonical(out[0] or ""),fam),(None,None,None))
        w(10,ly);w(11,now);w(14,budget)
        model_key=(canonical(out[0] or ""),fam)
        # Los conteos heredados del Excel inicial no son fuente del mes consultado.
        # Sin corte validado del mismo mes, dejar las cifras y ponderaciones pendientes.
        current_models=(model_counts or {}).get(model_key,(None,None,None,None))
        for col,value in zip((17,18,21,22),current_models):w(col,value)
        # L=K/J, O=K/N-1; equivalentes AN=AM/AL, AQ=AM/AP-1.
        v=ratio(g(11),g(10));w(12,v);w(13,weighted(v))
        v=ratio(g(11),g(14));v=v-1 if v is not None else None
        w(15,v);w(16,weighted(v))
        v=ratio(g(18),g(17));w(19,v);w(20,None if v is None else .15 if v==0 else .10 if v<=.01 else .05 if v<=.015 else 0)
        v=ratio(g(22),g(21));w(23,v);w(24,None if v is None else .05 if v<=.30 else .025 if v<=.3999 else .01 if v<=.4999 else 0)
        a=[g(i) for i in range(25,31) if numeric(g(i))];w(31,sum(a) if a else None)
        v=g(32);w(33,None if not numeric(v) else .10 if v<=.025 else .05 if v<=.05 else .025 if v<=.10 else 0)
        a=[g(i) for i in (34,35) if numeric(g(i))];v=sum(a)/len(a) if a else None
        w(36,v);w(37,v*evaluation_weight(head,k) if v is not None else None)
    return out
def excel_formulas(row,k):
    """Las 12 fórmulas de cada bloque, con guardas para datos no disponibles.
    En los huecos de los tramos de descatalogados se usa cero numérico
    en lugar del FALSO que devuelve el IF original sin rama final.
    """
    from openpyxl.utils import get_column_letter
    def col(n):return get_column_letter(n+k)
    def c(n):return col(n)+str(row)
    def ratio_formula(a,b,delta=False):
        x,y=c(a),c(b)
        return f'IF(AND(ISNUMBER({x}),ISNUMBER({y}),{y}<>0),{x}/{y}'+('-1' if delta else '')+',"")'
    def guard(n,expr):
        x=c(n)
        return f'IF(ISNUMBER({x}),{expr},"")'
    def weight(n):
        x=c(n)
        return guard(n,f'IF({x}>=100%,15%,IF({x}>=95%,10%,IF({x}>=90%,5%,IF({x}>=85%,2.5%,0%))))')
    s,w,rot,avg=c(19),c(23),c(32),c(36)
    sys=f'{c(25)}:{c(30)}';ev=f'{c(34)}:{c(35)}'
    fs={
        12:ratio_formula(11,10),
        13:weight(12),
        15:ratio_formula(11,14,True),
        16:weight(15),
        19:ratio_formula(18,17),
        20:guard(19,f'IF({s}=0%,15%,IF({s}<=1%,10%,IF({s}<=1.5%,5%,0%)))'),
        23:ratio_formula(22,21),
        24:guard(23,f'IF({w}<=30%,5%,IF({w}<=39.99%,2.5%,IF({w}<=49.99%,1%,0%)))'),
        31:f'IF(COUNT({sys})=0,"",SUM({sys}))',
        33:guard(32,f'IF({rot}<=2.5%,10%,IF({rot}<=5%,5%,IF({rot}<=10%,2.5%,0%)))'),
        36:f'IF(COUNT({ev})=0,"",AVERAGE({ev}))',
        37:guard(36,f'{avg}*{col(36)}$2')
    }
    return {n+k:"="+f for n,f in fs.items()}
def metrics(dest,period,budget_reference=None):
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
        # Los importes de referencia de OL son de la plantilla de ese mismo mes
        # y nunca sustituyen una meta oficial de la base comercial.
        if budget_reference:
            used=0
            for shop,value in budget_reference.get("rows",{}).items():
                key=(canonical(shop),"OTROS")
                if key not in targets:targets[key]=value;used+=1
            if used:warnings.append(f"PPTO OL de referencia: {used} tiendas · {budget_reference.get('source','plantilla original')} · no es una meta oficial cargada.")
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
                    for col in AUTO|CALC|MODEL_COLS:vals[col+k-1]=None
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
def file_export(root,obj,period,values,budget_reference=None):
    from openpyxl import load_workbook
    from openpyxl.drawing.image import Image
    from openpyxl.utils import get_column_letter
    wb=load_workbook(root/obj.get("template","estilo.xlsx"));ws=wb.active
    styles={r["style"]:[copy(ws.cell(r["style"],j)._style) for j in range(1,COUNT+1)] for r in obj["rows"]}
    heights={r["style"]:ws.row_dimensions[r["style"]].height or 54 for r in obj["rows"]}
    ws.delete_rows(4,max(1,ws.max_row-3))
    ws["N3"]="PPTO Mes";ws["AP3"]="PPTO Mes"
    if budget_reference:
        from openpyxl.comments import Comment
        ws["AP3"].comment=Comment("Si no existe meta oficial de OL, PPTO de referencia del mismo mes: "+budget_reference.get("source","plantilla original"),"Operaciones Ropa")
    for k in (0,28):ws.cell(2,36+k).value=evaluation_weight(obj["head"],k)
    for i,(row,vals) in enumerate(zip(obj["rows"],values),4):
        for j,v in enumerate(vals,1):
            cell=ws.cell(i,j);cell._style=styles[row["style"]][j-1]
            if v is not None:
                cell.value=v
                if isinstance(v,str):cell.data_type="s"
            if j in MONEY:cell.number_format='"$"#,##0'
            if j in {12,13,15,16,40,41,43,44}:cell.number_format="0.0%"
        ws.row_dimensions[i].height=max(heights[row["style"]],50)
        if row.get("photo"):
            im=Image(BytesIO(base64.b64decode(row["photo"])));factor=min(76/im.width,64/im.height,1);im.width*=factor;im.height*=factor
            ws.add_image(im,"D"+str(i))
        # Mismas 12 fórmulas que la vista web, para ambas líneas.
        for _,offset in active_families(vals):
            for col,formula in excel_formulas(i,offset).items():
                ws.cell(i,col).value=formula
                ws.cell(i,col).number_format="0.0%"
    ws["E2"]=f"=SUBTOTAL(3,E4:E{max(4,3+len(values))})"
    ws.auto_filter.ref=f"A3:BM{max(4,3+len(values))}"
    ws.freeze_panes="F4"
    ws.print_area=f"A1:BM{max(4,3+len(values))}"
    buf=BytesIO();wb.save(buf);wb.close()
    return buf.getvalue()

def initialize_november(root):
    """Carga inicial privada y de una sola vez. Nunca reemplaza un cierre existente."""
    import logging
    log=logging.getLogger("uvicorn.error")
    target=root/"2026-11.json"
    raw=os.environ.get("RC_ESCALAFON_NOV2026_SEED","")
    if target.is_file() or not raw:return
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font,PatternFill,Border,Side,Alignment
        from openpyxl.utils import get_column_letter
        import reportes_scorecard_fotos as score
        data=json.loads(raw)
        head=data["head"];rows=data["rows"]
        if len(head)!=3 or len(rows)!=80 or any(len(r)!=COUNT for r in head) or head[2][0]!="TIENDA" or any(len(r["v"])!=COUNT or not r["v"][0] or not r["v"][1] for r in rows):
            raise ValueError("Estructura inicial inválida")
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if target.exists():return
        # Reutilizar sólo fotografías inequívocas: misma identidad, puesto y tienda.
        photos={}
        for tipo,role in (("ropa","Gerente"),("ropa","Supervisor"),("ol","Supervisor")):
            try:
                known=score.identities(root.parent/"scorecard",tipo,"2026-11",role)
                images=score.load(root.parent/"scorecard",tipo,"2026-11",role)
                for store,person in known.items():
                    payroll=str(person.get("nomina","")).strip()
                    name=score.norm(person.get("nombre",""))
                    if payroll and name and images.get(store):
                        photos[(canonical(store),payroll,name)]=images[store]
            except (sqlite3.Error,OSError,ValueError):
                pass
        for i,row in enumerate(rows,4):
            row["style"]=i;row["id"]=uuid4().hex;v=row["v"]
            key=(canonical(v[0]),str(v[2] or "").strip(),score.norm(v[4] or ""))
            row["photo"]=base64.b64encode(photos[key]).decode("ascii") if key in photos else ""
            v[3]=None
        # Formato reconstruido a partir de los encabezados, dimensiones y colores de la hoja original.
        wb=Workbook();ws=wb.active;ws.title=SHEET
        widths={1:15.33203125,2:22.5546875,3:9,4:12.109375,5:14.44140625,6:13.5546875,7:10.33203125,8:6.6640625,9:6.5546875,10:14.5546875,11:14.5546875,14:15.88671875,38:15.109375,39:17,42:17,48:14.109375}
        weights={13,16,20,24,31,33,37,41,44,48,52,59,61,65}
        ratio_cols={12,15,19,23,36,40,43,47,51,64}
        dotted=Side(style="dotted",color="808080")
        thin=Side(style="thin",color="808080")
        for j in range(1,COUNT+1):
            ws.column_dimensions[get_column_letter(j)].width=widths.get(j,11.44140625)
        for i in range(1,84):
            ws.row_dimensions[i].height={1:23.25,2:41.25,3:65.25}.get(i,50.1)
            for j in range(1,COUNT+1):
                c=ws.cell(i,j);bg="FFFFFF";fg="000000"
                if i<=3:
                    c.value=head[i-1][j-1]
                    if isinstance(c.value,str):c.data_type="s"
                if i==3:
                    bg="002060" if j<=9 else "D9D9D9" if j<=37 else "F2F2F2"
                    if j in (6,7):bg="CFAFE7"
                    if j<=9:fg="FFFFFF"
                elif i>=4:
                    if j in weights:bg="D9D9D9"
                    elif j in ratio_cols:bg="F2F2F2"
                    if j in (8,9) and rows[i-4]["v"][j-1]:bg="002060";fg="FFFFFF"
                c.font=Font(name="Calibri Light",size=10,bold=i==1 and j>=10,color=fg)
                c.fill=PatternFill("solid",fgColor=bg)
                c.alignment=Alignment(horizontal="center",vertical="center",wrap_text=True)
                if i>=3:c.border=Border(left=thin,right=thin,top=dotted,bottom=dotted)
                if i==1 and j>=10:c.border=Border(top=thin,bottom=thin,left=thin if j in (10,38) else Side(),right=thin if j in (37,65) else Side())
                if j in MONEY and i>=4:c.number_format='"$"#,##0'
                elif j in PCTS and i>=4:c.number_format="0.0%"
        ws.auto_filter.ref="A3:BM83";ws.freeze_panes="F4"
        template=root/"estilo-2026-11.xlsx"
        tmp=root/("estilo-"+uuid4().hex+".xlsx")
        try:
            wb.save(tmp);os.chmod(tmp,0o600);os.replace(tmp,template)
        finally:wb.close();tmp.unlink(missing_ok=True)
        snapshot(target,dict(head=head,rows=rows,template=template.name,initial_source="ESCALAFON ROPA Y OL NOVIEMBRE.xlsx",seed_partial_photos=True))
        log.info("RC_ESCALAFON_INICIAL: OK filas=%d columnas=%d fotos_confirmadas=%d",len(rows),COUNT,sum(bool(r["photo"]) for r in rows))
    except (ValueError,TypeError,KeyError,OSError,IndexError,sqlite3.Error):
        log.error("RC_ESCALAFON_INICIAL: carga no aplicada; cierre existente conservado")

def install(m,auth,layout,e):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente"/"escalafon"
    dest=root.parent/"agregado.sqlite"
    initialize_november(root)
    from reportes_escalafon_modelos import install as install_models,load as load_models,load_budget_reference,PANEL as MODELS_PANEL
    install_models(m,auth,root,snapshot)
    def write(request):
        auth(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
    def fmt(v,j):
        if v is None:return "—"
        if j==3:return str(v)
        if j in MONEY and isinstance(v,(int,float)):return "$"+format(v,",.0f")
        if j in PCTS and isinstance(v,(int,float)):return format(v,".1%")
        if isinstance(v,(int,float)):return format(v,",.0f")
        return str(v)
    @m.app.get(URL,include_in_schema=False)
    def page(request:Request,periodo:str=""):
        u=auth(m,request);p=safe_month(periodo or "2026-11")
        from reportes_privados_integracion import write_block
        can=not write_block(u)
        obj=load_month(root,p)
        metrics_map,warnings=metrics(dest,p,load_budget_reference(root,p))
        model_counts,model_notes=load_models(root,p,dest)
        rows=obj["rows"]
        params=urlencode(dict(periodo=p))
        body='<nav><a class=btn href="/reportes-comerciales">Reportes</a><a class=btn href="/reportes-comerciales/scorecard/automatico">Scorecard</a><a class="btn primary" href="'+URL+'">Escalafón</a></nav><h1>Escalafón · Ropa y Otras Líneas</h1><form class=filters><label>Mes y año<span class="rc-calendar"><input type=month name=periodo value="'+p+'" required onchange="this.form.submit()"></span></label><a class=btn href="'+URL+'/excel?'+e(params)+'">Descargar Excel</a></form>'
        body+='<p class=muted>Venta del mes y del mismo mes del año anterior · presupuesto del mes por tienda y línea · Ropa a la izquierda y Otras Líneas a la derecha. Modelos únicos por ID padre: vigentes (Vigente / Próximo a salir; Línea / Línea por inventario), descatalogados (todo estatus Oferta / Outlet; Descontinuado se excluye). Total con existencia física positiva; sin venta = venta neta cero en 30 días y existencia mayor a 5 piezas. — indica información no disponible. '+str(len(rows))+' registros.</p>'
        if obj.get("seed_partial_photos") and any(not row.get("photo") for row in rows):body+='<p class=muted>Plantilla inicial incorporada. Las fotos no recuperadas del Scorecard pueden completarse con clic en la celda.</p>'
        if warnings:body+='<p class=notice>'+e(" · ".join(warnings))+'</p>'
        if model_notes:body+='<p class=muted>'+e(' · '.join(model_notes))+'</p>'
        expected_models={(canonical(row["v"][0] or ""),fam) for row in rows for fam,_ in active_families(row["v"])}
        missing_models=expected_models-set(model_counts)
        if missing_models:body+='<p class=notice>'+e("Modelos pendientes para "+p+": "+str(len(missing_models))+" combinaciones tienda/línea sin conteos validados con las nuevas reglas. No se reutilizan conteos de temporada ni de otros meses.")+'</p>'
        if can:
            body+=MODELS_PANEL
            body+='<details class=panel'+(' open' if not obj["rows"] else '')+'><summary>Importar escalafón del mes</summary><p>Selecciona el Excel original. Se importan padrón, fotos e indicadores manuales; las ventas y el presupuesto se consultan desde la base central. No se reemplaza un mes existente sin autorización.</p><input type=file id=source accept=".xlsx"><button type=button id=import>Importar Excel</button><label><input type=checkbox id=replace> Autorizar reemplazo del mes</label></details>'
        if not obj["head"]:
            return layout("Escalafón",body+'<p class=notice>Primera carga: importa el formato original del escalafón.</p><p id=status role=status></p>'+JS.replace("__PERIOD__",p))
        body+='<p id=status role=status></p><style>.es-wrap{overflow:auto;max-height:72vh;background:white}.es-table{border-collapse:separate;border-spacing:0;width:max-content;font-size:12px}.es-table th,.es-table td{min-width:84px;max-width:150px;white-space:normal;text-align:center;vertical-align:middle;padding:5px;border:0;border-right:1px solid #bfc8d4;border-bottom:1px dotted #8996a7}.es-table thead th{position:sticky;z-index:3;background:#d9d9d9;color:#152c51;height:38px}.es-table thead tr:first-child th{top:0;height:29px;background:#fff}.es-table thead tr:nth-child(2) th{top:29px;height:24px;background:#fff}.es-table thead tr:nth-child(3) th{top:53px;height:65px}.es-table td:nth-child(1),.es-table th:nth-child(1){min-width:110px}.es-table td:nth-child(2),.es-table th:nth-child(2){min-width:155px}.es-table td:nth-child(5),.es-table th:nth-child(5){min-width:145px}.es-table thead tr:nth-child(3) th:nth-child(-n+9){background:#0b2459;color:white}.es-table thead tr:nth-child(3) th:nth-child(6),.es-table thead tr:nth-child(3) th:nth-child(7){background:#c4a5e3}.es-table td{height:64px;background:white;position:relative}.es-table .weighted{background:#dedede}.es-table .editable:hover{outline:2px solid #18846b;cursor:pointer}.es-table img{height:56px;max-width:76px;object-fit:contain}.es-table .plus{position:absolute;bottom:-8px;left:4px;height:18px;width:24px;padding:0;opacity:0;z-index:2;border:0;border-radius:9px;background:#006c5d!important}.es-table tr:hover .plus,.es-table .plus:focus{opacity:1}.es-table .editable input{width:100%;padding:3px}.es-table .photo-edit{cursor:pointer}.es-table .photo-edit:hover{outline:2px solid #18846b}@media(hover:none){.es-table .plus{opacity:1}}</style><div class=es-wrap><table class=es-table><thead>'
        top=obj["head"][0];second=obj["head"][1]
        body+='<tr><th colspan="9">Datos del colaborador</th><th colspan="28">ROPA</th><th colspan="28">OTRAS LÍNEAS</th></tr>'
        body+="<tr>"+"".join("<th>"+e(str(len(rows)) if i==4 else (str(int(v)) if i+1 in {*range(25,31),*range(53,59)} and numeric(v) and v>=1 else (fmt(v,i+1) if v is not None else "")))+"</th>" for i,v in enumerate(second))+"</tr><tr>"
        headers=list(obj["head"][2]);headers[13]="PPTO Mes";headers[41]="PPTO Mes"
        body+=''.join('<th>'+e(h or "")+'</th>' for h in headers)+'</tr></thead><tbody>'
        for row in rows:
            vals=calculate(row["v"],metrics_map,obj["head"],model_counts);rid=row["id"];body+='<tr data-id="'+rid+'">'
            for j,v in enumerate(vals,1):
                cls=("weighted " if j in {13,16,20,24,31,33,37,41,44,48,52,59,61,65} else "")+("editable" if can and j in (1,2,3,5) else "")
                if j==4:
                    pic=('<img loading=lazy src="'+API+'/foto?periodo='+p+'&id='+rid+'" alt="Foto">') if row.get("photo") else "Sin foto"
                    body+='<td class="'+("photo-edit" if can else "")+'" data-col="4">'+pic+'</td>'
                else:
                    plus='<button class=plus type=button title="Agregar fila debajo" aria-label="Agregar fila debajo">+</button>' if can and j==1 else ""
                    body+='<td class="'+cls+'" data-col="'+str(j)+'"'+(' style="background:#002060;color:white"' if j in (8,9) and v else '')+'>'+e(fmt(v,j))+plus+'</td>'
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
                    obj["template"]="estilo-"+p+".xlsx"
                    os.replace(sty,root/obj["template"])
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
    def export(request:Request,periodo:str):
        auth(m,request);p=safe_month(periodo);obj=load_month(root,p)
        if not obj["head"] or not (root/obj.get("template","estilo.xlsx")).is_file():raise HTTPException(409,"Importa el Excel original")
        reference=load_budget_reference(root,p);mm,_=metrics(dest,p,reference);model_counts,_=load_models(root,p,dest);values=[calculate(r["v"],mm,obj["head"],model_counts) for r in obj["rows"]]
        raw=file_export(root,obj,p,values,reference)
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

