"""Centro Ejecutivo Comercial del laboratorio. Universo sintético parcial.
Se construye desde bloques disjuntos de muestra: ropa mensual (sin lencería),
lencería mensual y siete subcategorías de posicionamiento. No suma reportes
especializados que se solapan. Clasificaciones de grupos sólo ilustrativas.
"""
from collections import defaultdict
from datetime import date
from html import escape
from io import BytesIO
from urllib.parse import urlencode
from fastapi import HTTPException
from fastapi.responses import Response
from reportes_comerciales_posicionamiento_salida import periodo,font
from reportes_comerciales_mensual_demo import dataset as mensual,ratio,pct,money

FAMILIES=("TODAS","ROPA","OTRAS LÍNEAS")
# Equivalencias únicamente para la demostración, no sustituyen Grupo RLN real.
OTHER_GROUP={"BOLSA/MOCHILA":"Bolsas","FRAGANCIA":"Fragancias","CALCETAS":"Calcetines","PELUCHE":"Peluches","RECIPIENTE PARA BEBIDAS":"Home","ALMOHADA/COJÍN":"Home","ALMACENAMIENTO DE ALIMENTOS":"Home"}

def dataset(start,end,shop,family):
    from reportes_comerciales_vistas_excel import STORES,SUBS,val
    try:a,b=map(date.fromisoformat,(start,end))
    except ValueError:raise HTTPException(422,"Fechas inválidas")
    days=(b-a).days+1
    if not 1<=days<=366 or shop not in ["TODAS"]+STORES or family not in FAMILIES:
        raise HTTPException(422,"Periodo, tienda o familia inválidos")
    rows=[]
    if family in ("TODAS","ROPA"):
        for rid in ("ropa_mensual","lenceria_mensual"):
            for t,sec,cat,vals in mensual(rid,start,end,shop):
                group="Lencería" if rid=="lenceria_mensual" else {"DAMA":"Ropa Dama","CABALLERO":"Ropa Caballero","DISFRAZ":"Sin grupo RLN confirmado"}.get(sec,"Ropa Infantil (muestra)")
                rows.append(("ROPA",group,t,cat,vals))
    if family in ("TODAS","OTRAS LÍNEAS"):
        for t in STORES if shop=="TODAS" else [shop]:
            for cat in SUBS:
                rows.append(("OTRAS LÍNEAS",OTHER_GROUP[cat],t,cat,val("posicionamiento|"+cat+"|"+t+"|"+start,days)))
    return rows

def aggregate(data,keys=()):
    out=defaultdict(lambda:[0]*9)
    for *dims,vals in data:
        k=tuple(dims[i] for i in keys)
        for i,x in enumerate(vals):out[k][i]+=x
    return dict(out)

def metrics(vals):
    p,v,po,old,m,e,s,u,uo=vals
    return [("Venta neta",v,"$"),("Meta de muestra",m,"$"),("Alcance",ratio(v,m),"%"),
            ("Crec. venta $",ratio(v-old,old),"%"),("Piezas",p,"n"),("Utilidad",u,"$"),
            ("Margen",ratio(u,v),"%"),("Existencia simulada",e,"n"),("DDI S7",ratio(e,s),"d"),
            ("Inversión",None,"$")]

def format_value(v,k):
    if v is None:return "—"
    return money(v) if k=="$" else pct(v) if k=="%" else f"{v:,.1f}" if k=="d" else f"{v:,.0f}"

def summary(data):
    total=aggregate(data)[()]
    def ranking(keys):
        return sorted(aggregate(data,keys).items(),key=lambda x:(-x[1][1],x[0]))
    groups=ranking((0,1));stores=ranking((2,));cats=ranking((0,1,3))
    # Las brechas sólo priorizan metas de muestra, no representan recomendaciones oficiales.
    focus=sorted(stores,key=lambda x:(x[1][1]-x[1][4],x[0]))
    return dict(total=total,families=ranking((0,)),groups=groups,stores=stores,cats=cats,
                focus=[(k,v) for k,v in focus if v[1]<v[4]],
                ddi_alerts=[(k,v) for k,v in cats if v[6]>0 and v[5]/v[6]>120])

def matrix(items,total):
    out=[]
    for k,v in items:
        p,sales,po,old,m,e,z,u,uo=v
        out.append([" / ".join(k),sales,m,ratio(sales,m),ratio(sales-old,old),ratio(sales,total[1]),p,u,e,ratio(e,z),sales-m])
    return out

HEADS=["Clasificación","Venta $","Meta $","Alcance","Crec. $","% Part.","Piezas","Utilidad $","Existencia","DDI S7","Brecha $"]
FORMATS=["t","$","$","%","%","%","n","$","n","d","$"]
NOTE="Universo parcial de demostración: Ropa, Lencería y siete subcategorías de Otras Líneas. No incluye toda la compañía ni suma Disney, Levi's, Básicos, Calcetas, Lencería semanal o Proyecciones. Grupo RLN, metas e inventario ilustrativos; inversión pendiente de fuente. No es cierre oficial."

def html(start,end,shop,family):
    from reportes_comerciales_vistas_excel import STORES,REPORTS
    from reportes_comerciales_controles_demo import selector,narrative_html
    controls=selector(start,end)
    d=summary(dataset(start,end,shop,family));t=d["total"]
    q=urlencode(dict(inicio=start,fin=end,tienda=shop,familia=family))
    def options(items,value):return "".join(f'<option {"selected" if x==value else ""}>{escape(x)}</option>' for x in items)
    out=['<style>.ej-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:6px;margin:8px 0}.ej-card{background:white;border:1px solid #c5d2e0;padding:9px;color:#19365c}.ej-card b{display:block;font-size:19px;margin-top:4px;overflow-wrap:anywhere}.ej-tables{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:8px}.ej-tables section{min-width:0}.ej-tables table{font-size:11px}.ej-tables td,.ej-tables th{padding:4px 6px}.ej-tables .scroll{max-height:370px}.ej-compact td:first-child{white-space:normal}@media(max-width:600px){.ej-cards{grid-template-columns:repeat(2,minmax(0,1fr))}.ej-card b{font-size:17px}}</style><h1>Centro Ejecutivo Comercial</h1><p class="meta">'+escape(periodo(start,end))+' · '+escape(shop)+' · '+escape(family)+'</p>']
    out.append(f'<form action="/">{controls}<label>Desde<input type=date name=inicio value="{escape(start)}" required></label><label>Hasta<input type=date name=fin value="{escape(end)}" required></label><label>Tienda<select name=tienda>{options(["TODAS"]+STORES,shop)}</select></label><label>Familia RLN<select name=familia>{options(FAMILIES,family)}</select></label><button>Consultar</button></form>')
    out.append('<div class=actions>'+''.join(f'<a class=btn href="/ejecutivo/archivo?{escape(q,quote=True)}&amp;formato={ext}">Descargar {label}</a>' for ext,label in (("xlsx","Excel"),("pdf","PDF"),("png","imagen PNG")))+f'<a class="btn" style="background:#19365c;color:white" href="/ejecutivo/storytelling?{escape(q,quote=True)}">Ver Storytelling Ejecutivo</a></div><div class=ej-cards>')
    for n,v,k in metrics(t):out.append(f'<div class=ej-card><small>{escape(n)}</small><b>{format_value(v,k)}</b></div>')
    out.append('</div><div class=ej-cards>')
    for n,v in (("Tiendas bajo meta",len(d["focus"])),("Subcategorías/grupos con DDI > 120",len(d["ddi_alerts"]))):
        out.append(f'<div class=ej-card><small>{n}</small><b>{v}</b></div>')
    out.append('</div><div class=ej-tables>')
    def section(title,items,columns):
        out.append(f'<section class="sheet light"><h2>{escape(title)}</h2><div class=scroll><table class=ej-compact><thead><tr>'+''.join(f'<th>{HEADS[j]}</th>' for j in columns)+'</tr></thead><tbody>')
        rows=matrix(items,t)
        if not rows:out.append(f'<tr><td colspan="{len(columns)}">Sin alertas en la muestra</td></tr>')
        for r in rows:
            out.append('<tr>')
            for j in columns:
                v=r[j];k=FORMATS[j];style=""
                if j==3 and v is not None:style="background:"+("#a9d9ad" if v>=1 else "#ffe89a" if v>=.8 else "#f8c5bc")
                if j==9 and v is not None:style="background:"+("#a9d9ad" if v<=90 else "#ffe89a" if v<=120 else "#f8c5bc")
                out.append(f'<td class="{"label" if k=="t" else "num"}" style="{style}">{escape(str(v) if k=="t" else format_value(v,k))}</td>')
            out.append('</tr>')
        out.append('</tbody></table></div></section>')
    section("Familia RLN",d["families"],[0,1,3,4,5])
    section("Grupo RLN · muestra",d["groups"],[0,1,3,5,9])
    section("Ranking de tiendas",d["stores"],[0,1,3,4,5])
    section("Tiendas bajo meta · mayor brecha",d["focus"],[0,1,2,3,10])
    section("Top 10 subcategorías",d["cats"][:10],[0,1,3,5,9])
    section("Alertas de inventario · DDI > 120",sorted(d["ddi_alerts"],key=lambda x:-x[1][5]/x[1][6]),[0,8,9,3])
    out.append('</div><p class=meta>'+escape(NOTE)+'</p>'+narrative_html(d,start,end,shop,family)+'<h2>Acceso a los nueve reportes</h2><div class=tiles>')
    for rid,name in REPORTS.items():
        url="/vista/"+rid+"?"+urlencode(dict(inicio=start,fin=end,tienda=shop))
        out.append(f'<a href="{escape(url,quote=True)}">{escape(name)}</a>')
    return "".join(out)+'</div><p class=foot><a href="/healthz">Estado técnico</a></p>'

def workbook(d,start,end,shop,family):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    wb=Workbook();ws=wb.active;ws.title="Resumen ejecutivo"
    ws.append(["CENTRO EJECUTIVO COMERCIAL · DATOS FICTICIOS"]);ws.merge_cells("A1:D1")
    ws.append([periodo(start,end)+" · "+shop+" · "+family]);ws.merge_cells("A2:D2")
    fmt={"$":'"$"#,##0;[Red]-"$"#,##0',"%":"0.0%","n":"#,##0","d":"0.0","t":"General"}
    for n,v,k in metrics(d["total"]):
        ws.append([n,v]);ws.cell(ws.max_row,2).number_format=fmt[k]
    ws.append([NOTE]);ws.merge_cells(start_row=ws.max_row,start_column=1,end_row=ws.max_row,end_column=4)
    ws.cell(ws.max_row,1).alignment=Alignment(wrap_text=True);ws.row_dimensions[ws.max_row].height=60
    for j in range(1,5):ws.column_dimensions[get_column_letter(j)].width=35
    for name,key in (("Familias","families"),("Grupos","groups"),("Tiendas","stores"),("Tiendas bajo meta","focus"),("Subcategorias","cats"),("Alertas DDI","ddi_alerts")):
        s=wb.create_sheet(name);s.append([name.upper()+" · DATOS FICTICIOS"]);s.merge_cells(start_row=1,start_column=1,end_row=1,end_column=len(HEADS))
        s.append([periodo(start,end)+" · "+shop+" · "+family]);s.merge_cells(start_row=2,start_column=1,end_row=2,end_column=len(HEADS))
        s.append(HEADS)
        for c in s[3]:c.fill=PatternFill("solid",fgColor="B4C6E7");c.font=Font(bold=True);c.alignment=Alignment(wrap_text=True)
        for r in matrix(d[key],d["total"]):
            s.append(r)
            for c,k in zip(s[s.max_row],FORMATS):c.number_format=fmt[k]
        s.column_dimensions["A"].width=56
        for j in range(2,len(HEADS)+1):s.column_dimensions[get_column_letter(j)].width=16
        s.freeze_panes="B4";s.print_title_rows="1:3"
    for s in wb:
        s["A1"].fill=PatternFill("solid",fgColor="19365C");s["A1"].font=Font(color="FFFFFF",bold=True,size=12);s["A1"].alignment=Alignment(horizontal="center")
        s.print_area=f"A1:{get_column_letter(s.max_column)}{s.max_row}";s.sheet_properties.pageSetUpPr.fitToPage=True;s.page_setup.fitToWidth=1;s.page_setup.fitToHeight=0
    names=wb.sheetnames;buf=BytesIO();wb.save(buf);wb.close();return buf.getvalue(),names

def imagen(d,start,end,shop,family):
    from PIL import Image,ImageDraw
    w=1200;h=680
    im=Image.new("RGB",(w,h),"white");dr=ImageDraw.Draw(im)
    def center(s,x,y,f,fill="#19365C"):dr.text((x,y),s,font=f,fill=fill,anchor="mm")
    dr.rectangle((12,12,w-12,82),fill="#19365C")
    center("CENTRO EJECUTIVO COMERCIAL",w/2,33,font(28,True),"white")
    center(periodo(start,end)+" · "+shop+" · "+family,w/2,62,font(19),"white")
    for i,(n,v,k) in enumerate(metrics(d["total"])):
        x=12+(i%5)*236;y=92+(i//5)*70
        dr.rectangle((x,y,x+228,y+64),fill="#F0F4F9",outline="#B4C6E7")
        center(n,x+114,y+15,font(16));center(format_value(v,k),x+114,y+43,font(22,True))
    for j,(title,items) in enumerate((("FAMILIA RLN",d["families"]),("TOP 5 TIENDAS",d["stores"][:5]))):
        x=12+j*594;y=244;dr.rectangle((x,y,x+582,y+36),fill="#006568")
        center(title,x+291,y+18,font(20,True),"white")
        for i,(k,v) in enumerate(items):
            yy=y+36+i*40;dr.rectangle((x,yy,x+582,yy+40),fill="#DCE8F4",outline="#B4C6E7")
            dr.text((x+8,yy+20)," / ".join(k),font=font(17),fill="#19365C",anchor="lm")
            dr.text((x+438,yy+20),money(v[1]),font=font(18,True),fill="#19365C",anchor="rm")
            dr.text((x+574,yy+20),pct(ratio(v[1],v[4])),font=font(18,True),fill="#19365C",anchor="rm")
    center(f"Tiendas bajo meta: {len(d['focus'])}   |   Subcategorías con DDI > 120: {len(d['ddi_alerts'])}",w/2,535,font(23,True))
    center("DEMO PARCIAL · DATOS FICTICIOS · NO ES CIERRE OFICIAL",w/2,h-29,font(19,True),"#526982")
    buf=BytesIO();im.save(buf,format="PNG");return buf.getvalue()

def download(start,end,shop,family,formato):
    d=summary(dataset(start,end,shop,family))
    if formato=="png":data=imagen(d,start,end,shop,family);mime="image/png"
    elif formato in ("xlsx","pdf"):
        data,names=workbook(d,start,end,shop,family);mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if formato=="pdf":
            from reportes_comerciales_pdf_demo import renderizar_demo as renderizar
            try:data=renderizar(data,names);mime="application/pdf"
            except Exception:raise HTTPException(503,"Conversor PDF ocupado o no disponible")
    else:raise HTTPException(422,"Formato inválido")
    return Response(data,media_type=mime,headers={"Content-Disposition":f'attachment; filename="DEMO_ejecutivo_{start}_al_{end}.{formato}"',"Cache-Control":"no-store"})

def install(app):
    from reportes_comerciales_storytelling_demo import install as install_storytelling
    install_storytelling(app)
    @app.get("/ejecutivo/archivo")
    def archivo(inicio:str="2026-11-01",fin:str="2026-11-30",tienda:str="TODAS",familia:str="TODAS",formato:str="xlsx"):
        return download(inicio,fin,tienda,familia,formato)

def selftest():
    from openpyxl import load_workbook
    from PIL import Image
    a,b="2026-11-01","2026-11-30"
    d=summary(dataset(a,b,"TODAS","TODAS"))
    for key in ("families","groups","stores","cats"):
        assert sum(v[1] for k,v in d[key])==d["total"][1]
    assert len(d["stores"])==19 and len(d["families"])==2
    assert sum(summary(dataset(a,b,"TODAS",f))["total"][1] for f in FAMILIES[1:])==d["total"][1]
    assert "Centro Ejecutivo Comercial" in html(a,b,"TODAS","TODAS")
    assert "Copiar resumen" in html(a,b,"TODAS","TODAS")
    assert "Ver Storytelling Ejecutivo" in html(a,b,"TODAS","TODAS")
    from reportes_comerciales_storytelling_demo import selftest as test_storytelling
    test_storytelling()
    wb=load_workbook(BytesIO(download(a,b,"TODAS","TODAS","xlsx").body));assert len(wb.sheetnames)==7;wb.close()
    Image.open(BytesIO(download(a,b,"TODAS","TODAS","png").body)).verify()
