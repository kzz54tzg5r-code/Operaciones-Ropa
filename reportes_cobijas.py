"""Reporte histórico OL por Marca Price. Base privada independiente, sin duplicar
ni sustituir ventas o existencias de los demás reportes."""
from calendar import monthrange
from contextlib import closing
from datetime import date
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode
import gzip,json,math,re,sqlite3,shutil,unicodedata
from fastapi import Request,HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from reportes_posicionamiento_metas import SUBS,ORDER
from reportes_convertidor_web import WORKER

URL="/reportes-comerciales/cobijas"
API="/api/reportes-comerciales/cobijas"
DEFAULT="COBIJA/COLCHA/COBERTOR"
MONTHS={6:"Junio",7:"Julio",8:"Agosto",9:"Septiembre",10:"Octubre",11:"Noviembre",12:"Diciembre"}
HEAD=["Marca Price","2025","2026","% Var.","2025","2026","% Var.","2025","2026","% Var."]
MAX=12*1024*1024
def norm(x):
    return " ".join(unicodedata.normalize("NFKD",str(x or "")).encode("ascii","ignore").decode().upper().split())
def subcategory(x):
    s=norm(x)
    if re.fullmatch(r"(?:COBIJAS?|COBERTORES?|COLCHAS?)(?:\s*[/,\-]\s*(?:COBIJAS?|COBERTORES?|COLCHAS?))*",s):return DEFAULT
    if s in ("PERFUME","PERFUMES","PERFUMERIA","SET DE PERFUMERIA"):return "FRAGANCIA"
    return SUBS.get(s,s or "SIN SUBCATEGORIA")
def brand(x):
    s=norm(x)
    # La agrupación de Disney se aplica al consultar, no al guardar Marca Price.
    if re.search(r"\bLOONEY\s*[- ]?\s*TUNES\b",s):return "LOONEY TUNES"
    return s if s not in ("","-","—","S/M","SIN MARCA") else "SIN MARCA PRICE"
def valid_day(s):
    d=date.fromisoformat(s)
    if d.isoformat()!=s or d.year not in (2025,2026) or d.month not in MONTHS:raise ValueError("Fecha fuera de junio a diciembre 2025/2026")
    return d
def connect(path,write=False):
    if write:
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        db=sqlite3.connect(path,timeout=12)
        db.executescript("CREATE TABLE IF NOT EXISTS scope(kind TEXT,day TEXT,source TEXT,PRIMARY KEY(kind,day));CREATE TABLE IF NOT EXISTS amounts(kind TEXT,day TEXT,subcat TEXT,brand TEXT,pieces REAL NOT NULL,pesos REAL NOT NULL,PRIMARY KEY(kind,day,subcat,brand)) WITHOUT ROWID;")
        return db
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
def save(path,data,replace):
    kind=data["kind"];scope=data["scope"];rows=data["rows"]
    if kind not in ("i","v") or not isinstance(scope,dict) or not 1<=len(scope)<=428 or not isinstance(rows,list) or len(rows)>150000:raise ValueError("Paquete inválido")
    for day,source in scope.items():
        d=valid_day(day)
        if kind=="i" and d.day>7:raise ValueError("Existencia: se requiere corte de inicio de mes (día 1 a 7)")
        if not isinstance(source,str) or not source or len(source)>500:raise ValueError("Origen inválido")
    clean={}
    for row in rows:
        if not isinstance(row,list) or len(row)!=5:raise ValueError("Fila inválida")
        day,s,b,p,z=row
        if day not in scope or not isinstance(s,str) or not isinstance(b,str) or max(len(s),len(b))>200 or any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>1e14 for x in (p,z)):raise ValueError("Importes o dimensiones inválidos")
        key=(day,subcategory(s),brand(b))
        old=clean.setdefault(key,[0,0]);old[0]+=p;old[1]+=z
    if not clean:raise ValueError("Sin filas de Otras Líneas para incorporar")
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if shutil.disk_usage(path.parent).free<220*1024*1024:raise ValueError("Espacio insuficiente; base existente conservada")
    with closing(connect(path,True)) as db:
        db.execute("BEGIN IMMEDIATE")
        for day in scope:
            if db.execute("SELECT 1 FROM scope WHERE kind=? AND day=?",(kind,day)).fetchone() and not replace:raise ValueError("Fecha "+day+" ya cargada; autoriza reemplazo")
        for day,src in scope.items():
            db.execute("DELETE FROM amounts WHERE kind=? AND day=?",(kind,day))
            db.execute("INSERT OR REPLACE INTO scope VALUES(?,?,?)",(kind,day,src))
        db.executemany("INSERT INTO amounts VALUES(?,?,?,?,?,?)",[(kind,*k,*v) for k,v in clean.items()])
        db.commit()
    return {"fechas":len(scope),"filas":len(clean)}
def remove_loaded(path,data):
    """Eliminar exclusivamente el conjunto de fechas de una fuente y mes."""
    kind=data["kind"];source=data["source"];days=data["days"]
    if kind not in ("i","v") or not isinstance(source,str) or not source or len(source)>500 or not isinstance(days,list) or not 1<=len(days)<=31 or not all(isinstance(d,str) for d in days):raise ValueError("Selección inválida")
    for d in days:valid_day(d)
    if len(set(days))!=len(days) or len({d[:7] for d in days})!=1:raise ValueError("Selecciona un único mes")
    if not path.is_file():raise ValueError("No hay archivos cargados")
    month=days[0][:7]
    with closing(connect(path,True)) as db:
        db.execute("BEGIN IMMEDIATE")
        current={d for d, in db.execute("SELECT day FROM scope WHERE kind=? AND source=? AND day LIKE ?",(kind,source,month+"-%"))}
        if current!=set(days):raise ValueError("La carga cambió desde tu consulta. Actualiza el reporte antes de eliminar.")
        removed=0
        for d in days:
            removed+=db.execute("DELETE FROM amounts WHERE kind=? AND day=?",(kind,d)).rowcount
            db.execute("DELETE FROM scope WHERE kind=? AND day=? AND source=?",(kind,d,source))
        db.commit()
    return {"fechas":len(days),"filas":removed}
def loaded_files(scope,e):
    groups={}
    for (kind,day),source in scope.items():
        groups.setdefault((kind,day[:7],source),[]).append(day)
    body='<details style="margin:12px 0"><summary><b>Administrar / eliminar archivos cargados ('+str(len(groups))+')</b></summary><p class=muted>Elimina únicamente la información de una fuente y mes. Si un Excel contiene varios meses, los demás se conservan. No se modifican las bases centrales ni el archivo original.</p>'
    if not groups:return body+'<p>No hay archivos incorporados.</p></details>'
    body+='<div class=scroll><table><thead><tr><th>Fuente</th><th>Periodo</th><th>Archivo / hoja</th><th>Fecha(s) incorporadas</th><th>Acción</th></tr></thead><tbody>'
    for (kind,month,source),days in sorted(groups.items(),key=lambda x:(x[0][1],x[0][0],x[0][2])):
        days=sorted(days)
        label="Existencias" if kind=="i" else "Ventas"
        dates=days[0] if len(days)==1 else days[0]+" a "+days[-1]+" · "+str(len(days))+" días"
        payload=e(json.dumps(dict(kind=kind,source=source,days=days),ensure_ascii=False))
        body+='<tr><td>'+label+'</td><td>'+e(month)+'</td><td>'+e(source)+'</td><td>'+e(dates)+'</td><td><button type=button class="cob-delete" data-load="'+payload+'" style="background:#fff;color:#a11b1b;border:1px solid #c98b8b">Eliminar</button></td></tr>'
    return body+'</tbody></table></div></details>'
def var(a,b):return b/a-1 if a not in (None,0) and b is not None else None
def group(db,kind,start,end,sub):
    result={}
    for b,p,z in db.execute("SELECT brand,SUM(pieces),SUM(pesos) FROM amounts WHERE kind=? AND day BETWEEN ? AND ? AND subcat=? GROUP BY brand",(kind,start,end,sub)):
        # Reagrupar al consultar: no modificar ni duplicar las cargas existentes.
        b="SKYHOME" if norm(b) in ("SIN MARCA PRICE","COLAP","COLAB","SKY HOME") else b
        old=result.get(b,(0,0))
        result[b]=(old[0]+p,old[1]+z)
    return result
# Agrupación comercial solicitada; conserva Marca Price original en el histórico.
LICENSES=frozenset(("DISNEY","BARBIE","BLUEY","BT21","DEMON SLAYER","HOT WHEELS","INSIDE OUT 2","MICKEY MOUSE","PEANUTS","SNOOPY","PIXAR","PRINCESAS","SANRIO","SPIDERMAN","SPIDER MAN","SONIC","STITCH","THE GRINCH","THE NIGHTMARE BEFORE CHRISTMAS","THE POWERPUFF GIRLS","WINNIE THE POOH"))
def is_license(b):
    key=norm(b).replace("-"," ")
    return key in LICENSES or "DISNEY" in key or key.startswith("SONIC ")
def sales_order(row):
    # Orden por venta neta en pesos 2026, o 2025 si el año actual aún no está cargado.
    value=row[8] if row[8] is not None else row[7]
    if value is None:value=row[2] if row[2] is not None else row[1]
    return (value is None,-(value or 0),row[0])
def license_rows(rows,detail=False):
    members=sorted((r for r in rows if is_license(r[0])),key=sales_order)
    other=[r for r in rows if not is_license(r[0])]
    if not members:return sorted(other,key=sales_order)
    values=[]
    for j in (1,2,4,5,7,8):
        nums=[r[j] for r in members if r[j] is not None]
        values.append(sum(nums) if nums else None)
    summary=["LICENCIAS",*[v for i in (0,2,4) for v in (values[i],values[i+1],var(values[i],values[i+1]))]]
    result=sorted(other+[summary],key=sales_order)
    if detail:
        index=result.index(summary)+1
        result[index:index]=[["    ↳ "+r[0],*r[1:]] for r in members]
    return result
def month_data(db,m,sub,detail=False):
    dates={k:{r[0] for r in db.execute("SELECT day FROM scope WHERE kind=?",(k,))} for k in ("i","v")} if db else {"i":set(),"v":set()}
    cuts={};days={}
    for y in (2025,2026):
        prefix=f"{y}-{m:02d}-";xs=sorted(x for x in dates["i"] if x.startswith(prefix))
        cuts[y]=xs[0] if xs else None
        ds={int(x[-2:]) for x in dates["v"] if x.startswith(prefix)}
        n=0
        while n+1 in ds:n+=1
        days[y]=n
    # Si el mes actual está incompleto, compara sólo los mismos días consecutivos.
    n=min(days.values());inv={};sales={}
    for y in (2025,2026):
        inv[y]=group(db,"i",cuts[y],cuts[y],sub) if cuts[y] else None
        # Si ambos años tienen datos, alinea el corte. Si falta uno, muestra el otro sin variación.
        through=n or days[y]
        a=f"{y}-{m:02d}-01";b=f"{y}-{m:02d}-{through:02d}"
        sales[y]=group(db,"v",a,b,sub) if through else None
    brands=sorted(set().union(*(set(x or {}) for x in (*inv.values(),*sales.values()))),key=lambda b:(0 if b=="DISNEY" else 1 if b=="LOONEY TUNES" else 2,b))
    def pick(d,b,i):return None if d is None else d.get(b,(0,0))[i]
    rows=[]
    for b in brands:
        x=[pick(inv[2025],b,0),pick(inv[2026],b,0),pick(sales[2025],b,0),pick(sales[2026],b,0),pick(sales[2025],b,1),pick(sales[2026],b,1)]
        rows.append([b,*[v for i in (0,2,4) for v in (x[i],x[i+1],var(x[i],x[i+1]))]])
    totals=[]
    for j,d in enumerate((inv[2025],inv[2026],sales[2025],sales[2026],sales[2025],sales[2026])):
        totals.append(sum(v[0 if j<4 else 1] for v in d.values()) if d is not None else None)
    total=["TOTAL",*[v for i in (0,2,4) for v in (totals[i],totals[i+1],var(totals[i],totals[i+1]))]]
    note="Existencia inicial: "+ " | ".join(str(y)+": "+(cuts[y] or "pendiente") for y in (2025,2026))
    note+=" · Venta: "+("días 1–"+str(n)+" en ambos años" if n else "sin comparativo; "+ " / ".join(str(y)+": "+str(days[y])+" días consecutivos" for y in (2025,2026)))
    if n and n<monthrange(2026,m)[1]:note+=" (parcial)"
    return license_rows(rows,detail),total,note
# Vista horizontal: una fila por marca y nueve medidas por mes.
PERIOD_NOTE="Meses de dos en dos. Total periodo: sólo ventas acumuladas de los meses disponibles. La variación de ventas se calcula sólo si coinciden los meses con datos en ambos años."
VALUE_COLS=(1,2,4,5,7,8)
def period_matrix(blocks,detail=False):
    maps=[{r[0]:r for r in rows} for _,rows,_,_ in blocks]
    totals=[t for _,_,t,_ in blocks]
    names=set().union(*(set(x) for x in maps))
    def month_row(i,name):
        if name=="TOTAL":return totals[i]
        if name in maps[i]:return maps[i][name]
        # Una marca ausente sólo equivale a cero cuando la fuente está cargada.
        v=[0 if totals[i][j] is not None else None for j in VALUE_COLS]
        return [name,*[x for k in (0,2,4) for x in (v[k],v[k+1],var(v[k],v[k+1]))]]
    def period_row(name):
        rr=[month_row(i,name) for i in range(len(blocks))]
        values=[rr[0][1],rr[0][2]]
        for j in (4,5,7,8):
            nums=[x[j] for x in rr if x[j] is not None]
            values.append(sum(nums) if nums else None)
        comparable=[totals[i][4] is not None for i in range(len(blocks))]==[totals[i][5] is not None for i in range(len(blocks))]
        return [name,values[0],values[1],var(values[0],values[1]),values[2],values[3],var(values[2],values[3]) if comparable else None,values[4],values[5],var(values[4],values[5]) if comparable else None]
    top=sorted((n for n in names if not n.startswith("    ↳ ")),key=lambda n:sales_order(period_row(n)))
    ordered=[]
    for name in top:
        ordered.append(name)
        if name=="LICENCIAS" and detail:
            ordered.extend(sorted((n for n in names if n.startswith("    ↳ ")),key=lambda n:sales_order(period_row(n))))
    def flatten(name):return [name,*[v for i in range(len(blocks)) for v in month_row(i,name)[1:]],*period_row(name)[1:]]
    return [flatten(n) for n in ordered],flatten("TOTAL")
def period_sections(blocks,detail=False,months_per_block=2):
    # El ranking y las marcas son comunes a todas las tablas del periodo.
    rows,total=period_matrix(blocks,detail)
    sections=[]
    for start in range(0,len(blocks),months_per_block):
        end=min(start+months_per_block,len(blocks))
        labels=[MONTHS[blocks[i][0]] for i in range(start,end)]
        keys=list(range(1,10))*len(labels)
        def project(r):return [r[0],*r[1+start*9:1+end*9]]
        sections.append((" y ".join(labels),labels,keys,[project(r) for r in rows],project(total),False))
    def summary(r):return [r[0],*r[-6:]]
    sections.append(("Total periodo",["TOTAL PERIODO"],[4,5,6,7,8,9],[summary(r) for r in rows],summary(total),True))
    return sections
def section_groups(labels,summary):
    return [(label,("Venta Pzs.","Venta $") if summary else ("Exist. Pzs.","Venta Pzs.","Venta $")) for label in labels]
def period_html(blocks,e,detail_url,detail):
    s='<p class=muted>'+e(PERIOD_NOTE)+'</p><details style="margin:4px 0 8px"><summary>Fechas de corte y cobertura de ventas</summary>'+''.join('<p class=muted>'+e(MONTHS[m]+': '+note)+'</p>' for m,_,_,note in blocks)+'</details>'
    s+='<style>.cob-wide{overflow:auto;max-height:65vh;margin:3px 0 16px}.cob-wide table{border-collapse:separate;border-spacing:0;width:100%;min-width:0;font-size:11px;line-height:1.2;table-layout:fixed}.cob-wide th,.cob-wide td{padding:4px 4px!important;border-right:1px solid #c6d0de;border-bottom:1px solid #c6d0de;white-space:nowrap;font-size:11px;line-height:1.2}.cob-wide th{height:24px;box-sizing:border-box;background:#17365D;color:white;position:sticky;z-index:3;text-align:center}.cob-wide thead tr:nth-child(1) th{top:0}.cob-wide thead tr:nth-child(2) th{top:24px}.cob-wide thead tr:nth-child(3) th{top:48px}.cob-wide .brandcol{position:sticky;left:0;white-space:normal;overflow-wrap:anywhere;text-align:left;z-index:2;background:#fff}.cob-wide th.brandcol{z-index:5;background:#17365D}.cob-wide td:not(.brandcol){text-align:right;font-variant-numeric:tabular-nums}.cob-wide .boundary{border-left:2px solid #71859c}.cob-wide .periodhead{background:#274b73}.cob-wide .periodcell{background:#edf2f7;font-weight:600}.cob-wide .total td{background:#dce6f1;font-weight:700}.cob-wide .license-group td{background:#e4edf8;font-weight:700}.cob-wide .license-child td.brandcol{padding-left:9px!important;color:#365477}.cob-wide .license-toggle{font-size:10px;margin-left:3px}.cob-wide .up{color:#008044}.cob-wide .down{color:#c00000}.cob-wide.cob-summary{max-width:100%}</style>'
    for title,labels,keys,rows,total,summary in period_sections(blocks,detail):
        groups=section_groups(labels,summary)
        brand_width=145
        month_widths=[70 if k in (7,8) else 51 if k in (3,6,9) else 49 for k in range(1,10)]
        month_width=sum(month_widths)
        full_width=brand_width+2*month_width
        widths=[month_widths[k-1] for k in keys]
        if summary:
            # El total ocupa exactamente Marca Price + el ancho de un mes.
            sales_width=sum(widths)
            widths=[w*month_width/sales_width for w in widths]
        table_width=brand_width+sum(widths)
        percent=100*table_width/full_width
        col_widths=[brand_width,*widths]
        s+='<div class="cob-wide'+(' cob-summary' if summary else '')+'"><table style="width:'+f'{percent:.8f}'+'%;min-width:'+str(round(table_width))+'px"><colgroup>'+''.join('<col style="width:'+f'{100*w/table_width:.8f}'+'%">' for w in col_widths)+'</colgroup><thead><tr><th class=brandcol rowspan=3>Marca Price</th>'
        for label,metrics in groups:s+='<th colspan="'+str(3*len(metrics))+'" class="boundary '+('periodhead' if summary else '')+'">'+e(label)+'</th>'
        s+='</tr><tr>'
        for label,metrics in groups:
            for j,metric in enumerate(metrics):s+='<th colspan=3 class="'+('boundary ' if j==0 else '')+('periodhead' if summary else '')+'">'+metric+'</th>'
        s+='</tr><tr>'+''.join('<th class="'+('boundary ' if j%(6 if summary else 9)==0 else '')+('periodhead' if summary else '')+'">'+HEAD[k]+'</th>' for j,k in enumerate(keys))+'</tr></thead><tbody>'
        for row in rows+[total]:
            name=row[0];cls="total" if row is total else "license-group" if name=="LICENCIAS" else "license-child" if name.startswith("    ↳ ") else ""
            label=e(name.strip())
            if name=="LICENCIAS":label+=' <a class=license-toggle href="'+detail_url+'" aria-expanded="'+str(detail).lower()+'">'+('− Detalle' if detail else '+ Detalle')+'</a>'
            s+='<tr class="'+cls+'"><td class=brandcol>'+label+'</td>'
            for j,(k,v) in enumerate(zip(keys,row[1:])):
                classes=[]
                if j%(6 if summary else 9)==0:classes.append("boundary")
                if summary:classes.append("periodcell")
                if v is not None and k in (3,6,9) and v!=0:classes.append("up" if v>0 else "down")
                s+='<td class="'+" ".join(classes)+'">'+e(fmt(v,k))+'</td>'
            s+='</tr>'
        s+='</tbody></table></div>'
    return s
def period_excel(blocks,sub,detail=False):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment,Border,Side
    from openpyxl.utils import get_column_letter
    from openpyxl.formatting.rule import CellIsRule
    wb=Workbook();ws=wb.active;ws.title="Periodo";sections=period_sections(blocks,detail)
    last=max(1+len(sec[2]) for sec in sections)
    ws.merge_cells(start_row=1,start_column=1,end_row=1,end_column=last);ws.cell(1,1,f"REPORTE DE COBIJAS · {sub} · {MONTHS[blocks[0][0]]} a {MONTHS[blocks[-1][0]]} · 2025 vs 2026")
    ws.merge_cells(start_row=2,start_column=1,end_row=2,end_column=last);ws.cell(2,1,PERIOD_NOTE)
    for i in (1,2):
        c=ws.cell(i,1);c.fill=PatternFill("solid",fgColor="17365D" if i==1 else "E9EFF5");c.font=Font(bold=i==1,color="FFFFFF" if i==1 else "17365D");c.alignment=Alignment(wrap_text=True,vertical="center");ws.row_dimensions[i].height=26
    widths={};start=4
    for title,labels,keys,rows,total,summary in sections:
        end=1+len(keys);groups=section_groups(labels,summary)
        ws.merge_cells(start_row=start,start_column=1,end_row=start+2,end_column=1);ws.cell(start,1,"Marca Price")
        col=2
        for label,metrics in groups:
            span=3*len(metrics);ws.merge_cells(start_row=start,start_column=col,end_row=start,end_column=col+span-1);ws.cell(start,col,label)
            for j,metric in enumerate(metrics):
                k=col+j*3;ws.merge_cells(start_row=start+1,start_column=k,end_row=start+1,end_column=k+2);ws.cell(start+1,k,metric)
            col+=span
        for j,k in enumerate(keys,2):ws.cell(start+2,j,HEAD[k])
        for rr in ws.iter_rows(min_row=start,max_row=start+2,max_col=end):
            for c in rr:
                c.fill=PatternFill("solid",fgColor="274B73" if summary else "17365D");c.font=Font(name="Calibri",size=10,bold=True,color="FFFFFF");c.alignment=Alignment(horizontal="center",vertical="center",wrap_text=True)
        first=start+3
        for i,r in enumerate(rows+[total],first):
            for j,v in enumerate(r,1):
                c=ws.cell(i,j);k=keys[j-2] if j>1 else 0
                if k in (3,6,9) and v is not None:
                    x=get_column_letter(j-2)+str(i);y=get_column_letter(j-1)+str(i);c.value=f'=IF(AND(ISNUMBER({x}),ISNUMBER({y}),{x}<>0),{y}/{x}-1,"")'
                else:c.value=v
                if isinstance(v,str):c.data_type="s"
                if k:c.number_format="0.0%" if k in (3,6,9) else '"$"#,##0' if k in (7,8) else '#,##0'
                bg="DCE6F1" if r is total else "E4EDF8" if r[0]=="LICENCIAS" else "EDF2F7" if summary else "FFFFFF"
                c.fill=PatternFill("solid",fgColor=bg);c.font=Font(name="Calibri",size=10,bold=r is total or r[0]=="LICENCIAS" or summary)
                c.alignment=Alignment(horizontal="left" if j==1 else "right",vertical="center",wrap_text=j==1)
                c.border=Border(bottom=Side(style="thin",color="D5DFEA"),left=Side(style="medium",color="71859C") if j>1 and (j-2)%(6 if summary else 9)==0 else Side())
            if r[0].startswith("    ↳ "):ws.row_dimensions[i].outlineLevel=1
        for j,k in enumerate(keys,2):
            widths[j]=max(widths.get(j,0),13 if k in (7,8) else 10 if k in (3,6,9) else 9)
            if k in (3,6,9):
                c=get_column_letter(j);rg=f"{c}{first}:{c}{first+len(rows)}"
                ws.conditional_formatting.add(rg,CellIsRule(operator="greaterThan",formula=["0"],font=Font(color="008044")))
                ws.conditional_formatting.add(rg,CellIsRule(operator="lessThan",formula=["0"],font=Font(color="C00000")))
        start=first+len(rows)+3
    for j,w in widths.items():ws.column_dimensions[get_column_letter(j)].width=w
    ws.column_dimensions["A"].width=24;ws.freeze_panes="B3";ws.sheet_view.showGridLines=False
    ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.orientation="landscape";ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
    notes=wb.create_sheet("Cortes y cobertura");notes.append(["Mes","Fechas y cobertura"])
    for m,_,_,note in blocks:notes.append([MONTHS[m],note])
    notes.column_dimensions["A"].width=18;notes.column_dimensions["B"].width=115
    out=BytesIO();wb.save(out);wb.close();return out.getvalue()
def period_pdf(blocks,sub,detail=False):
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate,Table,TableStyle,Paragraph,Spacer,KeepTogether
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
    from xml.sax.saxutils import escape
    if len(blocks)==1:
        m,rows,total,note=blocks[0]
        sections=[(MONTHS[m],[MONTHS[m]],list(range(1,10)),rows,total,False)]
    else:
        sections=period_sections(blocks,detail,months_per_block=2)
        if len(blocks)%2:
            # El último mes y el total comparten Marca Price y el mismo bloque.
            mt,ml,mk,mr,m_total,_=sections[-2]
            st,sl,sk,sr,s_total,_=sections[-1]
            summary_by_name={r[0]:r for r in sr}
            merged_rows=[[r[0],*r[1:],*summary_by_name[r[0]][1:]] for r in mr]
            sections=sections[:-2]+[(mt+" y "+st,ml+sl,mk+sk,merged_rows,[m_total[0],*m_total[1:],*s_total[1:]],False)]
    def widths(keys):
        month=[22,22,24,22,22,24,36,36,26]
        return [82]+(month+[34,34,35,46,46,39] if len(keys)==15 else [72,72,65,94,94,71] if len(keys)==6 else month*2 if len(keys)==18 else [45,45,46,45,45,46,75,75,46])
    out=BytesIO();doc=SimpleDocTemplate(out,pagesize=A4,leftMargin=16,rightMargin=16,topMargin=20,bottomMargin=20);styles=getSampleStyleSheet()
    cell=ParagraphStyle("CobijaMarca",parent=styles["Normal"],fontSize=6.5,leading=8)
    note_style=ParagraphStyle("CobijaNota",parent=styles["Normal"],fontSize=7.2,leading=8.5,spaceAfter=1)
    title=f"Reporte de Cobijas · {sub} · {MONTHS[blocks[0][0]]}"+(f" a {MONTHS[blocks[-1][0]]}" if len(blocks)>1 else "")+" · 2025 vs 2026"
    title_style=ParagraphStyle("CobijaTitulo",parent=styles["Heading2"],fontSize=10.5,leading=12.5,spaceAfter=4)
    story=[Paragraph(escape(title),title_style)]
    if len(blocks)>1:story.append(Paragraph("Total periodo: ventas acumuladas de los meses disponibles; variación sólo con cobertura comparable.",note_style))
    story.append(Spacer(1,6))
    for title,labels,keys,rows,total,summary in sections:
        data=[["Marca Price"],[""],[""]];spans=[("SPAN",(0,0),(0,2))];col=1
        boundaries=[];month_boundaries=[];summary_start=None
        for label in labels:
            is_summary=label=="TOTAL PERIODO"
            metrics=("Venta Pzs.","Venta $") if is_summary else ("Exist. Pzs.","Venta Pzs.","Venta $")
            if col>1:month_boundaries.append(col)
            if is_summary:summary_start=col
            span=3*len(metrics);data[0]+=[label]+[""]*(span-1);spans.append(("SPAN",(col,0),(col+span-1,0)))
            for j,metric in enumerate(metrics):
                data[1]+=[metric,"",""];k=col+j*3;spans.append(("SPAN",(k,1),(k+2,1)))
                if j>0:boundaries.append(k)
            col+=span
        data[2]+=[HEAD[k] for k in keys]
        for r in rows+[total]:data.append([Paragraph(escape(r[0].strip()),cell),*[fmt(v,k) for k,v in zip(keys,r[1:])]])
        col_widths=widths(keys)
        paired=len(labels)==2
        base=6.2 if paired else 7.5
        t=Table(data,colWidths=col_widths,repeatRows=3,hAlign="LEFT")
        style=spans+[("LEFTPADDING",(0,0),(-1,-1),1),("RIGHTPADDING",(0,0),(-1,-1),1),("TOPPADDING",(0,0),(-1,-1),2),("BOTTOMPADDING",(0,0),(-1,-1),2),("BACKGROUND",(0,0),(-1,2),colors.HexColor("#274B73" if summary else "#17365D")),("TEXTCOLOR",(0,0),(-1,2),colors.white),("FONTNAME",(0,0),(-1,2),"Helvetica-Bold"),("FONTSIZE",(0,0),(-1,-1),base),("LEADING",(0,0),(-1,-1),8.5 if paired else 10),("ALIGN",(1,0),(-1,2),"CENTER"),("ALIGN",(1,3),(-1,-1),"RIGHT"),("VALIGN",(0,0),(-1,-1),"MIDDLE"),("GRID",(0,2),(-1,-1),.25,colors.HexColor("#D5DFEA")),("BACKGROUND",(0,-1),(-1,-1),colors.HexColor("#DCE6F1")),("FONTNAME",(0,-1),(-1,-1),"Helvetica-Bold")]
        if paired and summary_start is not None:style.append(("BACKGROUND",(summary_start,0),(-1,2),colors.HexColor("#274B73")))
        # Separar horizontalmente el nombre del mes de los encabezados de indicadores.
        style.append(("LINEBELOW",(1,0),(-1,0),.8,colors.HexColor("#A5B9D0")))
        style.append(("LINEBEFORE",(1,0),(1,-1),.8,colors.HexColor("#8A9DB3")))
        for k in boundaries:style.append(("LINEBEFORE",(k,1),(k,-1),.8,colors.HexColor("#8A9DB3")))
        for k in month_boundaries:style.append(("LINEBEFORE",(k,0),(k,-1),1.2,colors.HexColor("#71859C")))
        for i,r in enumerate(rows+[total],3):
            if r[0]=="LICENCIAS":style.append(("BACKGROUND",(0,i),(-1,i),colors.HexColor("#E4EDF8")))
            for j,(k,v) in enumerate(zip(keys,r[1:]),1):
                font="Helvetica-Bold" if r is total else "Helvetica"
                measured=stringWidth(fmt(v,k),font,base)
                if measured>col_widths[j]-2:style.append(("FONTSIZE",(j,i),(j,i),base*(col_widths[j]-2)/measured))
                if k in (3,6,9) and v is not None and v!=0:style.append(("TEXTCOLOR",(j,i),(j,i),colors.HexColor("#008044" if v>0 else "#C00000")))
        t.setStyle(TableStyle(style))
        if len(rows)<=15:story.append(KeepTogether([t,Spacer(1,7)]))
        else:story.extend([t,Spacer(1,7)])
    for m,_,_,note in blocks:story.append(Paragraph(escape(MONTHS[m]+": "+note),note_style))
    doc.build(story);return out.getvalue()

def all_options(db,central):
    opts={DEFAULT,*ORDER}
    if db:opts.update(x[0] for x in db.execute("SELECT DISTINCT subcat FROM amounts"))
    if central.is_file():
        try:
            with closing(sqlite3.connect(central.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as c:
                opts.update(subcategory(x[0]) for x in c.execute("SELECT DISTINCT subcat FROM v WHERE familia='OTROS' UNION SELECT DISTINCT subcat FROM i WHERE familia='OTROS'"))
        except sqlite3.Error:pass
    return [DEFAULT,*[x for x in ORDER if x!=DEFAULT],*sorted(opts-{DEFAULT,*ORDER})]
def fmt(v,j):
    if v is None:return "—"
    if j in (3,6,9):return f"{v:.1%}"
    if j in (7,8):return f"${v:,.0f}"
    return f"{v:,.0f}"
def table_html(rows,total,note,e,detail_url='',detail=False):
    s='<p class=muted>'+e(note)+'</p><div class=cob-scroll><table class=cob-table><thead><tr><th rowspan=2>Marca Price</th><th colspan=3>Existencia Pzs.</th><th colspan=3>Venta Pzs.</th><th colspan=3>Venta $</th></tr><tr>'+''.join('<th>'+h+'</th>' for h in HEAD[1:])+'</tr></thead><tbody>'
    for row in rows+[total]:
        is_group=row[0]=="LICENCIAS"
        is_child=row[0].startswith("    ↳ ")
        cls="total" if row is total else "license-group" if is_group else "license-child" if is_child else ""
        label=e(row[0].strip())
        if is_group and detail_url:label+=' <a class="license-toggle" href="'+detail_url+'" aria-expanded="'+str(detail).lower()+'">'+('− Detalle' if detail else '+ Detalle')+'</a>'
        s+='<tr class="'+cls+'"><td>'+label+'</td>'
        for j,v in enumerate(row[1:],1):
            color=('up' if v>0 else 'down' if v<0 else '') if v is not None and j in (3,6,9) else ''
            s+='<td class="'+color+'">'+e(fmt(v,j))+'</td>'
        s+='</tr>'
    return s+'</tbody></table></div>'
def excel(blocks,sub):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment,Border,Side
    from openpyxl.utils import get_column_letter
    from openpyxl.formatting.rule import CellIsRule
    wb=Workbook();wb.remove(wb.active)
    for m,rows,total,note in blocks:
        ws=wb.create_sheet(MONTHS[m]);ws.merge_cells("A1:J1");ws["A1"]=f"REPORTE DE COBIJAS · {sub} · {MONTHS[m]} 2025 / 2026";ws.merge_cells("A2:J2");ws["A2"]=note
        ws.merge_cells("A3:A4");ws["A3"]="Marca Price"
        for a,b,label in ((2,4,"Existencia Pzs."),(5,7,"Venta Pzs."),(8,10,"Venta $")):ws.merge_cells(start_row=3,start_column=a,end_row=3,end_column=b);ws.cell(3,a,label)
        for j,h in enumerate(HEAD[1:],2):ws.cell(4,j,h)
        for i,r in enumerate(rows+[total],5):
            for j,v in enumerate(r,1):
                c=ws.cell(i,j)
                if j in (4,7,10):
                    x=get_column_letter(j-2)+str(i);y=get_column_letter(j-1)+str(i);c.value=f'=IF(AND(ISNUMBER({x}),ISNUMBER({y}),{x}<>0),{y}/{x}-1,"")';c.number_format="0.0%"
                else:
                    c.value=v
                    if isinstance(v,str):c.data_type="s"
                    if j>1:c.number_format='"$"#,##0' if j in (8,9) else '#,##0'
                c.alignment=Alignment(horizontal="left" if j==1 else "right",vertical="center")
                c.border=Border(bottom=Side(style="thin",color="D5DFEA"))
                if r is total:c.fill=PatternFill("solid",fgColor="DCE6F1");c.font=Font(bold=True,color="17365D")
        for row in ws.iter_rows(min_row=1,max_row=4,max_col=10):
            for c in row:
                c.fill=PatternFill("solid",fgColor="17365D" if c.row!=2 else "E9EFF5")
                c.font=Font(bold=c.row!=2,color="FFFFFF" if c.row!=2 else "17365D",size=11)
                c.alignment=Alignment(horizontal="center",vertical="center",wrap_text=True)
        ws.column_dimensions["A"].width=30
        for j in range(2,11):ws.column_dimensions[get_column_letter(j)].width=17 if j in (8,9) else 13
        ws.row_dimensions[1].height=25;ws.row_dimensions[2].height=27;ws.row_dimensions[3].height=23;ws.row_dimensions[4].height=22
        for c in ("D","G","J"):
            rg=f"{c}5:{c}{5+len(rows)}"
            ws.conditional_formatting.add(rg,CellIsRule(operator="greaterThan",formula=["0"],font=Font(color="008044")))
            ws.conditional_formatting.add(rg,CellIsRule(operator="lessThan",formula=["0"],font=Font(color="C00000")))
        ws.freeze_panes="B5";ws.print_title_rows="1:4";ws.sheet_view.showGridLines=False
        ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.orientation="landscape";ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
    out=BytesIO();wb.save(out);wb.close();return out.getvalue()
def pdf(blocks,sub):
    return period_pdf(blocks,sub)

def install(m,auth,layout,e):
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente";path=root/"cobijas"/"historico.sqlite";central=root/"agregado.sqlite"
    from reportes_privados_integracion import write_block
    def selected_months(month,until=0):
        if month not in (0,*MONTHS) or until not in (0,*MONTHS):raise HTTPException(422,"Periodo inválido")
        if month==0:return list(MONTHS)
        end=until if until>=month else month
        return list(range(month,end+1))
    def query(month,sub,detail=False,until=0):
        period=selected_months(month,until)
        sub=subcategory(sub)
        with closing(connect(path)) if path.is_file() else _empty() as db:
            opts=all_options(db,central)
            if sub not in opts:raise HTTPException(422,"Subcategoría inválida")
            blocks=[(n,*month_data(db,n,sub,detail)) for n in period]
            scope={(k,d):src for k,d,src in db.execute("SELECT kind,day,source FROM scope")} if db else {}
        return opts,blocks,scope
    @m.app.get(URL,include_in_schema=False)
    def page(request:Request,mes:int=6,subcat:str=DEFAULT,detalle:bool=False,hasta:int=0):
        u=auth(m,request);opts,blocks,scope=query(mes,subcat,detalle,hasta);subcat=subcategory(subcat)
        hasta=hasta if mes and hasta>mes else 0
        month_opts=''.join(f'<option value="{n}"'+(' selected' if n==mes else '')+'>'+e(label)+'</option>' for n,label in [*MONTHS.items(),(0,"Junio a diciembre")])
        until_opts='<option value="0">Mismo mes</option>'+''.join(f'<option value="{n}"'+(' selected' if n==hasta else '')+'>'+e(label)+'</option>' for n,label in MONTHS.items() if n>mes and mes)
        options=''.join('<option value="'+e(x)+'"'+(' selected' if x==subcat else '')+'>'+e("Perfumes / Fragancia" if x=="FRAGANCIA" else x)+'</option>' for x in opts)
        params=e(urlencode(dict(mes=mes,hasta=hasta,subcat=subcat,detalle=int(detalle))))
        detail_url=URL+'?'+e(urlencode(dict(mes=mes,hasta=hasta,subcat=subcat,detalle=int(not detalle))))
        body='<nav><a class=btn href="/reportes-comerciales">Reportes</a><a class=btn href="/reportes-comerciales?reporte=posicionamiento">Posicionamiento · OL</a><a class="btn primary" href="'+URL+'">Reporte de Cobijas</a></nav><h1>Reporte de Cobijas</h1><form class=filters><input type=hidden name=detalle value="'+str(int(detalle))+'"><label>Desde<select name=mes onchange="if(Number(this.value)===0 || Number(this.form.hasta.value)&lt;Number(this.value))this.form.hasta.value=0;this.form.submit()">'+month_opts+'</select></label><label>Hasta<select name=hasta onchange="this.form.submit()"'+(' disabled' if not mes else '')+'>'+until_opts+'</select></label><label>Subcategoría<select name=subcat onchange="this.form.submit()">'+options+'</select></label><a class=btn href="'+URL+'/archivo?'+params+'&amp;formato=xlsx">Descargar Excel</a><a class=btn href="'+URL+'/archivo?'+params+'&amp;formato=pdf">Descargar PDF</a>'+('<button type=button id=cob-open aria-expanded=false aria-controls=cob-load>Agregar archivos</button>' if not write_block(u) else '')+'</form>'
        body+='<p class=muted>Otras Líneas · Marca Price · Licencias agrupadas; Love to Lounge y Looney Tunes independientes; COLAP y Sin Marca Price incluidos en Skyhome; Sonic en Licencias · Detalle por Marca Price (las cargas previas conservaron Disney agrupado) · Orden por venta $ 2026 (2025 si no está cargada; existencia si aún no hay ventas) · Comparativo 2025 vs 2026. — = fuente pendiente o base cero.</p><style>.cob-scroll{overflow:auto;max-height:65vh;background:white;margin:8px 0 20px}.cob-table{min-width:1030px;font-size:13px}.cob-table th{background:#17365D;color:white;text-align:center;position:sticky;top:0}.cob-table thead tr:nth-child(2) th{top:28px}.cob-table td{padding:8px}.cob-table td:first-child{font-weight:500;position:sticky;left:0;background:white;min-width:165px}.cob-table .total td{background:#DCE6F1;font-weight:bold}.cob-table .up{color:#008044}.cob-table .down{color:#C00000}.cob-table th:nth-child(1){z-index:2}.cob-table .license-group td{background:#e4edf8;font-weight:700}.cob-table .license-child td:first-child{padding-left:28px;color:#365477}.license-toggle{display:inline-block;margin-left:8px;color:#174d83;font-size:12px;text-decoration:underline}</style>'
        if not write_block(u):
            body+='<section class=panel id=cob-load hidden><div style="display:flex;justify-content:space-between;align-items:center;gap:8px"><h2>Agregar archivos · Generador histórico</h2><button type=button id=cob-close>Cerrar</button></div><p>Selecciona los Excel de existencias por separado; asigna fecha de inicio a cada uno. Para ventas, puedes elegir varios archivos o un libro con pestañas mensuales. Los días completamente vacíos o sin movimiento de OL no se consideran cargados. No es necesario unirlos.</p><div class=scroll><table><tr><th>Mes</th><th>Exist. 2025</th><th>Exist. 2026</th><th>Venta 2025</th><th>Venta 2026</th></tr>'
            for n,label in MONTHS.items():
                body+='<tr><td>'+label+'</td>'
                for k,y in (("i",2025),("i",2026),("v",2025),("v",2026)):
                    ds=sorted(d for kind,d in scope if kind==k and d.startswith(f"{y}-{n:02d}-"))
                    body+='<td>'+e((ds[0] if k=="i" else str(len(ds))+" / "+str(monthrange(y,n)[1])+" días") if ds else "Pendiente")+'</td>'
                body+='</tr>'
            body+='</table></div>'+loaded_files(scope,e)+PANEL+'</section><style>#cob-load[hidden],#cob-load [hidden]{display:none!important}</style>'
        if len(blocks)>1:
            body+='<h2>Periodo: '+MONTHS[blocks[0][0]]+' a '+MONTHS[blocks[-1][0]]+'</h2>'+period_html(blocks,e,detail_url,detalle)
        else:
            for month,rows,total,note in blocks:
                body+='<h2>'+MONTHS[month]+' · 2025 vs 2026</h2>'+table_html(rows,total,note,e,detail_url,detalle)
        return layout("Reporte de Cobijas",body)
    @m.app.get(URL+"/archivo",include_in_schema=False)
    def export(request:Request,mes:int=6,subcat:str=DEFAULT,formato:str="xlsx",detalle:bool=False,hasta:int=0):
        auth(m,request);_,blocks,_=query(mes,subcat,detalle,hasta)
        if formato not in ("xlsx","pdf"):raise HTTPException(422,"Formato inválido")
        period=str(blocks[0][0]).zfill(2) if len(blocks)==1 else f"{blocks[0][0]:02d}_A_{blocks[-1][0]:02d}"
        name=f"REPORTE_COBIJAS_{period}_2025_2026.{formato}"
        if len(blocks)>1:raw=(period_excel if formato=="xlsx" else period_pdf)(blocks,subcategory(subcat),detalle)
        else:raw=(excel if formato=="xlsx" else pdf)(blocks,subcategory(subcat))
        return Response(raw,media_type="application/pdf" if formato=="pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers={"Cache-Control":"no-store","Content-Disposition":f'attachment; filename="{name}"'})
    @m.app.get(API+"/worker",include_in_schema=False)
    def worker(request:Request):
        auth(m,request,True);return Response(WORKER.split("self.onmessage=async")[0]+JS,media_type="application/javascript",headers={"Cache-Control":"no-store"})
    @m.app.post(API+"/cargar")
    async def upload(request:Request,reemplazar:bool=False):
        auth(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>MAX:raise HTTPException(413,"Paquete máximo 12 MB; divide por meses")
        def unpack_save():
            if raw[:2]==b"\x1f\x8b":
                with gzip.GzipFile(fileobj=BytesIO(raw)) as f:payload=f.read(MAX+1)
                if len(payload)>MAX:raise ValueError("Paquete expandido supera 12 MB; divide por meses")
                data=json.loads(payload)
                if data.get("schema")!="PS_COBIJAS_1":raise ValueError("Paquete no corresponde al generador de Cobijas")
            else:data=json.loads(raw)
            return save(path,data,reemplazar)
        try:return await run_in_threadpool(unpack_save)
        except (ValueError,TypeError,KeyError,IndexError,sqlite3.Error,OSError,EOFError) as ex:raise HTTPException(422,str(ex)[:200])
    @m.app.post(API+"/eliminar")
    async def delete_loaded(request:Request):
        auth(m,request,True)
        if request.headers.get("origin","").rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>16384:raise HTTPException(413,"Selección demasiado grande")
        try:return await run_in_threadpool(remove_loaded,path,json.loads(raw))
        except (ValueError,TypeError,KeyError,sqlite3.Error) as ex:raise HTTPException(422,str(ex)[:200])
from contextlib import contextmanager
@contextmanager
def _empty():yield None
PANEL=r"""<h3>Convertir e incorporar archivos</h3><p class=muted>Selecciona los Excel originales. Al convertirlos, el paquete se incorpora automáticamente a la base histórica del reporte; no necesitas descargarlo ni volver a seleccionarlo. Los originales permanecen en tu equipo.</p><form id=cob-form class=filters><label>Fuente<select id=cob-kind><option value=i>Existencias de inicio de mes</option><option value=v>Ventas diarias 2025 / 2026</option></select></label><label>Excel originales<input type=file id=cob-files accept=".xlsx" multiple required></label><div id=cob-dates></div><label style="display:flex;align-items:center;gap:5px"><input type=checkbox id=cob-replace> Autorizar reemplazar fechas ya cargadas</label><button>Convertir e incorporar</button></form><p id=cob-status role=status aria-live=polite></p><button type=button id=cob-retry hidden>Reintentar incorporación</button><details style="margin-top:12px"><summary>Importar un paquete generado anteriormente (opcional)</summary><div class=filters><label>Paquete histórico<input type=file id=cob-package accept=".gz,.json.gz,application/gzip"></label><button type=button id=cob-upload>Incorporar paquete</button></div></details><script>
(()=>{const $=id=>document.getElementById(id),f=$('cob-form'),kind=$('cob-kind'),files=$('cob-files'),dates=$('cob-dates'),status=$('cob-status'),panel=$('cob-load'),open=$('cob-open'),close=$('cob-close'),pack=$('cob-package'),upload=$('cob-upload'),retry=$('cob-retry'),rep=$('cob-replace');let generated=null,busy=false;
if(!f||!open)return;
function show(on){panel.hidden=!on;open.setAttribute('aria-expanded',String(on));if(on)panel.scrollIntoView({block:'nearest'});else open.focus()}
open.onclick=()=>show(panel.hidden);close.onclick=()=>show(false);
try{const previous=sessionStorage.getItem('cobijas-import-success');if(previous){sessionStorage.removeItem('cobijas-import-success');panel.hidden=false;open.setAttribute('aria-expanded','true');status.textContent=previous;status.style.color='#008044'}}catch(_){}
function reset(){generated=null;retry.hidden=true;status.style.color='';status.textContent=''}
function lock(on){busy=on;for(const el of f.querySelectorAll('input,select,button'))el.disabled=on;pack.disabled=on;upload.disabled=on;retry.disabled=on;document.querySelectorAll(".cob-delete").forEach(b=>b.disabled=on)}
function render(){reset();dates.replaceChildren();if(kind.value!=='i')return;for(const file of files.files){const l=document.createElement('label');l.textContent=file.name+' · fecha de corte';const d=document.createElement('input');d.type='date';d.min='2025-06-01';d.max='2026-12-07';d.required=true;d.onchange=reset;const shell=document.createElement('span');shell.className='rc-calendar';shell.append(d);l.append(shell);dates.append(l)}}kind.onchange=render;files.onchange=render;
async function incorporate(file,replace,summary=''){
 if(!file)throw Error('Selecciona un archivo válido.');
 if(file.size>12*1024*1024)throw Error('Paquete máximo 12 MB; divide por meses.');
 status.textContent='Validación completa. Incorporando histórico…';
 const res=await fetch('/api/reportes-comerciales/cobijas/cargar?reemplazar='+replace,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
 let j;try{j=await res.json()}catch(_){throw Error('No hubo confirmación del servidor (HTTP '+res.status+'). Consulta el control de fechas antes de reintentar.')}
 if(!res.ok)throw Error(typeof j.detail==='string'?j.detail:'Carga rechazada');
 if(!Number.isInteger(j.fechas)||!Number.isInteger(j.filas))throw Error('Respuesta sin confirmación de carga. Consulta el control de fechas.');
 const message='Información incorporada correctamente: '+j.fechas+' fechas · '+j.filas.toLocaleString('es-MX')+' registros agrupados'+summary+'.';
 generated=null;retry.hidden=true;status.style.color='#008044';status.textContent=message;
 try{sessionStorage.setItem('cobijas-import-success',message)}catch(_){}
 location.reload();
}
f.onsubmit=async e=>{
 e.preventDefault();if(busy)return;reset();
 const payload={kind:kind.value,files:[...files.files],cuts:[...dates.querySelectorAll('input')].map(x=>x.value)},replace=rep.checked;
 if(replace&&!confirm('¿Autorizar la sustitución de fechas coincidentes de esta fuente?'))return;
 lock(true);status.textContent='Leyendo y validando Excel…';
 // Los archivos pequeños se copian a memoria antes de enviarlos al worker.
 // Los libros grandes conservan lectura por bloques, sin multiplicar memoria.
 try{
  if(payload.files.reduce((n,f)=>n+f.size,0)<=32*1024*1024){
   const local=[];
   for(const file of payload.files){status.textContent='Leyendo '+file.name+'…';try{local.push(new File([await file.arrayBuffer()],file.name,{type:file.type,lastModified:file.lastModified}))}catch(_){throw Error('No se pudo leer '+file.name+'. Guarda una copia local en Descargas, cierra Excel y vuelve a seleccionarla. No se incorporó información.')}}
   payload.files=local;
  }
 }catch(ex){status.textContent=ex.message;lock(false);return}
 let worker;try{worker=new Worker('/api/reportes-comerciales/cobijas/worker')}catch(ex){status.textContent=ex.message;lock(false);return}
 const done=()=>{worker.terminate();lock(false)};
 worker.onerror=()=>{status.textContent='No se pudo ejecutar el generador';done()};
 worker.onmessage=async({data:d})=>{
  if(d.type==='progress'){status.textContent=d.message;return}
  try{
   if(d.type==='error')throw Error(d.message);
   const obj={schema:'PS_COBIJAS_1',...d.result},json=new Blob([JSON.stringify(obj)],{type:'application/json'});
   if(json.size>12*1024*1024)throw Error('Paquete expandido superior a 12 MB; divide por meses');
   const blob=await new Response(json.stream().pipeThrough(new CompressionStream('gzip'))).blob();
   generated={blob,summary:' · '+(d.skippedEmpty||0)+' filas vacías omitidas'};
   await incorporate(blob,replace,generated.summary);
  }catch(ex){status.textContent=ex.message;retry.hidden=!generated}finally{done()}
 };
 worker.postMessage(payload);
};
document.querySelectorAll('.cob-delete').forEach(button=>button.onclick=async()=>{
 if(busy)return;
 const data=JSON.parse(button.dataset.load),label=data.kind==='i'?'Existencias':'Ventas';
 if(!confirm('¿Eliminar '+label+' de '+data.days[0].slice(0,7)+'?\nArchivo: '+data.source+'\nFechas: '+data.days.length+'\n\nSe eliminarán los datos de esas fechas para todas las subcategorías de este reporte. Los otros meses y las bases centrales se conservan.'))return;
 lock(true);status.style.color='';status.textContent='Eliminando fechas seleccionadas…';
 try{
  const res=await fetch('/api/reportes-comerciales/cobijas/eliminar',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  let j;try{j=await res.json()}catch(_){throw Error('No hubo confirmación. Actualiza el control de archivos antes de intentar nuevamente.')}
  if(!res.ok)throw Error(typeof j.detail==='string'?j.detail:'No se pudo eliminar');
  if(!Number.isInteger(j.fechas)||!Number.isInteger(j.filas))throw Error('Respuesta sin confirmación de eliminación.');
  const msg='Archivo eliminado del histórico: '+j.fechas+' fechas · '+j.filas.toLocaleString('es-MX')+' registros.';
  status.textContent=msg;status.style.color='#008044';
  try{sessionStorage.setItem('cobijas-import-success',msg)}catch(_){}
  location.reload();
 }catch(ex){status.textContent=ex.message;status.style.color='#a11b1b'}finally{lock(false)}
});
retry.onclick=async()=>{if(busy||!generated)return;const replace=rep.checked;if(replace&&!confirm('¿Autorizar la sustitución de fechas coincidentes?'))return;lock(true);try{await incorporate(generated.blob,replace,generated.summary)}catch(ex){status.textContent=ex.message}finally{lock(false)}};
upload.onclick=async()=>{if(busy)return;const file=pack.files[0],replace=rep.checked;if(!file){status.textContent='Selecciona el paquete histórico.';return}if(replace&&!confirm('¿Autorizar la sustitución de fechas coincidentes?'))return;lock(true);try{await incorporate(file,replace)}catch(ex){status.textContent=ex.message}finally{lock(false)}};
})();
</script>"""
JS=r"""
const brandPrice=x=>{let s=norm(x);if(/LOONEY\s*[- ]?\s*TUNES/.test(s))return "LOONEY TUNES";return ["","-","—","S/M","SIN MARCA"].includes(s)?"SIN MARCA PRICE":s};
const subcatPrice=x=>{let s=norm(x);if(/^(?:COBIJAS?|COBERTORES?|COLCHAS?)(?:\s*[/,\-]\s*(?:COBIJAS?|COBERTORES?|COLCHAS?))*$/.test(s))return "COBIJA/COLCHA/COBERTOR";if(["BOLSA","BOLSA LICENCIA","BACKPACK","BACK PACK"].includes(s))return "BOLSA/MOCHILA";if(["FRAGANCIA","BODY","SET DE FRAGANCIA","SET DE FRAGANCIAS","SET DE PERFUME","SET DE PERFUMES","PERFUME","PERFUMES","PERFUMERIA","SET DE PERFUMERIA"].includes(s))return "FRAGANCIA";return s||"SIN SUBCATEGORIA"};
function alias(h,names){let matches=Object.keys(h).filter(k=>names.includes(norm(h[k]).replace(/\s/g,"")));if(matches.length!==1)fail("Falta o se repite columna: "+names.join(" / "));return matches[0]}
function historical(d){return typeof d==="string"&&dateOk(d)&&/^202[56]-(06|07|08|09|10|11|12)-/.test(d)}
function cobDate(v){
 const s=String(v??"").trim();
 let m=/^(\d{1,2})[\/-](\d{1,2})[\/-](20\d{2})(?:\s+00:00:00)?$/.exec(s);
 if(m){const d=m[3]+"-"+m[2].padStart(2,"0")+"-"+m[1].padStart(2,"0");return dateOk(d)?d:null}
 if(/^\d{4}-\d{2}-\d{2}$/.test(s))return dateOk(s)?s:null;
 return dateSerial(v);
}
self.onmessage=async({data})=>{try{
 const {kind,files,cuts}=data,inv=kind==="i";if(!["i","v"].includes(kind)||!files.length||files.some(f=>!/\.xlsx$/i.test(f.name)))fail("Selecciona Excel .xlsx");
 if(files.reduce((n,f)=>n+f.size,0)>800*1024*1024)fail("Divide la carga en archivos de hasta 800 MB en total");
 const agg=new Map(),scope={},seenDates=new Set();let skippedEmpty=0;
 for(let fi=0;fi<files.length;fi++){
  const file=files[fi],cut=cuts[fi];readingFile=file.name;if(inv&&(!historical(cut)||Number(cut.slice(-2))>7))fail("Asigna corte real de inicio de mes (1 a 7) a "+file.name);
  const b=await book(file);let recognized=false,hasOL=false;
  for(const name of b.sheets.keys()){
   const it=b.rows(name),first=await it.next();if(first.done)continue;let h1=first.value[1],hdr=h1;
   if(!inv){const next=await it.next();if(next.done)continue;hdr=next.value[1]}
   if(!Object.values(hdr).some(v=>norm(v)===(inv?"EXISTENCIA TIENDA":"FAMILIA RLN"))){await it.return();continue}
   let columns=[],ex=null;
   if(inv){ex=col(hdr,"Existencia Tienda")}else{
    const days=new Map();for(const [c,v] of Object.entries(h1)){let d=cobDate(v);if(historical(d)){if(!days.has(d))days.set(d,[]);days.get(d).push(c)}}
    for(const [day,cs] of days){let p=cs.filter(c=>norm(hdr[c])==="VENTAS NETA PZS"),z=cs.filter(c=>norm(hdr[c])==="VENTA NETA EN $");if(p.length!==1||z.length!==1)fail("Faltan ventas netas diarias del "+day);columns.push([day,p[0],z[0]])}
    if(!columns.length){await it.return();continue}
   }
   const required=[["Familia",inv?["FAMILIA"]:["FAMILIARLN"]],["Subcategoría",["SUBCATEGORIA"]],["MarcaPrice",["MARCAPRICE"]],["ID Art",["IDART","ID_ART"]],["Tienda",["TIENDA"]]];
   const missing=required.filter(([,names])=>!Object.values(hdr).some(v=>names.includes(norm(v).replace(/\s/g,"")))).map(([label])=>label);
   if(missing.length)fail(file.name+" / "+name+": formato resumido o incompleto. Faltan: "+missing.join(", ")+". Selecciona el Excel detallado de Otras Líneas; no se incorporó información.");
   const family=alias(hdr,inv?["FAMILIA"]:["FAMILIARLN"]),sub=alias(hdr,["SUBCATEGORIA"]),brand=alias(hdr,["MARCAPRICE"]),art=alias(hdr,inv?["ID_ART","IDART"]:["IDART","ID_ART"]),shop=alias(hdr,["TIENDA"]);
   recognized=true;let count=0,ol=false,activeDays=new Set();
   for await(const [nr,r] of it){
    if(!Object.keys(r).length||!["OTROS","OTRAS LINEAS","OL"].includes(norm(r[family])))continue;
    if(!id(r[art])||["","-","—","#N/A","ERROR_EXCEL:#N/A"].includes(norm(r[shop]))){
     const hasAmount=inv?num(r[ex])!==0:columns.some(([,p,z])=>num(r[p])!==0||num(r[z])!==0);
     if(!hasAmount){skippedEmpty++;continue}
     fail("ID o tienda inválida con importe distinto de cero: "+file.name+" / "+name+" fila "+nr);
    }
    ol=true;const s=subcatPrice(r[sub]),b=brandPrice(r[brand]);
    if(inv){plus(agg,[cut,s,b],[num(r[ex]),0])}
    else for(const [day,p,z] of columns){const pieces=num(r[p]),pesos=num(r[z]);if(pieces||pesos){plus(agg,[day,s,b],[pieces,pesos]);activeDays.add(day)}}
    if(++count%25000===0)say(file.name+" / "+name+" · "+count.toLocaleString("es-MX")+" filas OL");
   }
   if(ol){hasOL=true;for(const day of inv?[cut]:columns.map(x=>x[0]).filter(d=>activeDays.has(d))){if(seenDates.has(day))fail("Fecha OL repetida entre archivos u hojas: "+day);seenDates.add(day);scope[day]=(file.name+" / "+name).slice(0,500)}}
  }
  if(!recognized||!hasOL)fail("No se encontró detalle de Otras Líneas en "+file.name);
 }
 const rows=[...agg].map(([k,v])=>[...JSON.parse(k),...v]);if(!rows.length)fail("Sin movimientos o existencias OL");postMessage({type:"done",result:{kind,scope,rows},skippedEmpty});
}catch(e){postMessage({type:"error",message:fileReadError(e)?"No se pudo leer "+(readingFile||"el Excel")+". Guarda una copia local en Descargas, cierra Excel y vuelve a seleccionar el archivo. No se incorporó información.":String(e.message||e)})}};
"""
