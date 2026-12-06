"""Resúmenes de Levi's y Proyecciones para la demo pública.
La proyección es ilustrativa: base lineal, tendencia comparable y reducción del
crecimiento en 30%/60%. Los factores originales sólo corresponden al motor privado.
"""
from datetime import date
from calendar import monthrange
from io import BytesIO
from html import escape
from reportes_comerciales_posicionamiento_salida import periodo,font
from reportes_comerciales_mensual_demo import ratio,pct,money,display

GROUPS=["ROPA DAMA","ROPA CABALLERO","ROPA INFANTIL","LENCERIA","NAVIDAD"]
SCENARIOS=["PROYECCIÓN BASE","TENDENCIA ACTUAL","SOBRE TENDENCIA -30%","SOBRE TENDENCIA -60%"]

def daily(end,shop):
    from reportes_comerciales_vistas_excel import STORES,val
    b=date.fromisoformat(end);days=monthrange(b.year,b.month)[1]
    shops=STORES if shop=="TODAS" else [shop]
    result={}
    for g in GROUPS:
        records=[]
        for d in range(1,days+1):
            xs=[val(f"proyecciones|{g}|{t}|{b.year}-{b.month:02d}|{d}",1) for t in shops]
            p,v,po,old,m,*_=map(sum,zip(*xs))
            records.append((d,po,round(old*.96),po,old,p if d<=b.day else None,v if d<=b.day else None,m))
        result[g]=records
    return result

def projection(end,shop):
    data=daily(end,shop);b=date.fromisoformat(end)
    full=monthrange(b.year,b.month)[1];out={}
    for g,rs in data.items():
        prev2=sum(r[2] for r in rs);prev=sum(r[4] for r in rs);meta=sum(r[7] for r in rs)
        o2=sum(r[2] for r in rs[:b.day]);old=sum(r[4] for r in rs[:b.day]);sales=sum(r[6] for r in rs[:b.day])
        trend=ratio(sales,old)-1 if old else 0
        projs=[round(sales*full/b.day)]+[round(prev*(1+trend*k)) for k in (1,.7,.4)]
        out[g]=(prev2,prev,meta,o2,old,sales,projs)
    return out

def levis_summary(tables):
    inv=tables[0]["rows"][-1][0];sales=tables[1]["rows"][-1][0]
    section=[]
    from reportes_comerciales_vistas_excel import LEVIS
    def get(t,name):
        return next(r[3] for r,k in t["rows"] if r[0] in (name,"TOTAL "+name))
    for name in LEVIS:section.append((name,get(tables[1],name),get(tables[0],name)))
    return dict(metrics=[("Venta neta",sales[3],"$"),("Existencia final",inv[3],"n"),("Inversión",inv[4],"$"),("Venta accesorios",get(tables[1],"ACCESORIOS"),"$")],
        headers=["Sección","Venta $","Existencia"],rows=section,formats=["t","$","n"],note="Inventario al corte final simulado; inversión a costo unitario ilustrativo. No es inventario oficial.")

def proy_summary(end,shop):
    vals=list(projection(end,shop).values());v=sum(r[5] for r in vals);m=sum(r[2] for r in vals);prev=sum(r[4] for r in vals)
    rows=[(name,sum(r[6][i] for r in vals),ratio(sum(r[6][i] for r in vals),m)) for i,name in enumerate(SCENARIOS)]
    return dict(metrics=[("Venta acumulada",v,"$"),("Presupuesto de muestra",m,"$"),("Alcance",ratio(v,m),"%"),("Crecimiento comparable",ratio(v,prev)-1 if prev else None,"%")],
        headers=["Escenario","Proyección $","Alcance PPTO"],rows=rows,formats=["t","$","%"],note="Base lineal ilustrativa. -30% y -60% reducen el crecimiento, no la venta. Los factores originales aún no se aplican aquí. Navidad es un grupo de muestra separado.")

def label(rid,start,end):
    if rid=="proyecciones":start=date.fromisoformat(end).replace(day=1).isoformat()
    return periodo(start,end)

def summary(rid,tables,start,end,shop):
    return levis_summary(tables) if rid=="levis" else proy_summary(end,shop)

def html(d,period):
    out=['<section class="sheet light"><h2>RESUMEN EJECUTIVO · '+escape(period)+'</h2><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:6px;padding:8px">']
    for n,v,k in d["metrics"]:
        out.append(f'<div style="border:1px solid #c5d2e0;padding:7px;color:#19365c"><small>{escape(n)}</small><div style="font-size:17px;font-weight:bold">{display(v,k)}</div></div>')
    out.append('</div><div style="max-width:620px;margin:8px auto;padding:4px"><table style="width:100%;min-width:0;table-layout:fixed;font-size:11px"><thead><tr>')
    out.extend(f'<th style="width:{48 if i==0 else 26}%">{escape(n)}</th>' for i,n in enumerate(d["headers"]))
    out.append('</tr></thead><tbody>')
    for r in d["rows"]:
        out.append('<tr>'+''.join(f'<td style="white-space:normal;padding:4px;text-align:{"left" if k=="t" else "right"}">{escape(str(v) if k=="t" else display(v,k))}</td>' for v,k in zip(r,d["formats"]))+'</tr>')
    return "".join(out)+'</tbody></table></div><p class="meta" style="padding:0 8px">'+escape(d["note"])+'</p></section>'

def imagen(d,period,shop,title):
    from PIL import Image,ImageDraw
    w=1200;h=245+44*len(d["rows"])+42
    im=Image.new("RGB",(w,h),"white");dr=ImageDraw.Draw(im)
    def center(s,x,y,f,fill="#19365C"):dr.text((x,y),s,font=f,fill=fill,anchor="mm")
    dr.rectangle((12,12,w-12,83),fill="#19365C");center(title.upper(),w/2,33,font(27,True),"white");center(period+" · "+shop,w/2,62,font(21),"white")
    for i,(n,v,k) in enumerate(d["metrics"]):
        x=12+i*294;dr.rectangle((x,94,x+286,158),fill="#F0F4F9",outline="#B4C6E7")
        center(n,x+143,110,font(17));center(display(v,k),x+143,139,font(24,True))
    xs=[12,590,905,1188];y=178
    for j,n in enumerate(d["headers"]):
        dr.rectangle((xs[j],y,xs[j+1],y+40),fill="#006568");center(n,(xs[j]+xs[j+1])/2,y+20,font(21,True),"white")
    for i,r in enumerate(d["rows"]):
        yy=y+40+44*i
        for j,(v,k) in enumerate(zip(r,d["formats"])):
            dr.rectangle((xs[j],yy,xs[j+1],yy+44),fill="#DCE8F4" if i%2==0 else "#F6F8FB",outline="#B4C6E7")
            center(str(v) if k=="t" else display(v,k),(xs[j]+xs[j+1])/2,yy+22,font(20,j>0))
    center("DEMOSTRACIÓN - DATOS Y PROYECCIONES FICTICIOS",w/2,h-20,font(18),"#526982")
    b=BytesIO();im.save(b,format="PNG");return b.getvalue()

def summary_sheet(wb,d,period,shop,title):
    from openpyxl.styles import Font,PatternFill,Alignment
    ws=wb.create_sheet("Resumen ejecutivo",0)
    ws.append([title.upper()+" · DATOS FICTICIOS"]);ws.merge_cells("A1:C1")
    ws.append([period+" · "+shop]);ws.merge_cells("A2:C2")
    formats={"$":'"$"#,##0',"n":"#,##0","%":"0.0%","t":"General"}
    for n,v,k in d["metrics"]:
        ws.append([n,v]);ws.cell(ws.max_row,2).number_format=formats[k]
    ws.append(d["headers"])
    for c in ws[ws.max_row]:c.fill=PatternFill("solid",fgColor="B4C6E7");c.font=Font(bold=True)
    for r in d["rows"]:
        ws.append(r)
        for c,k in zip(ws[ws.max_row],d["formats"]):c.number_format=formats[k]
    ws.append([d["note"]]);ws.merge_cells(start_row=ws.max_row,start_column=1,end_row=ws.max_row,end_column=3)
    ws.cell(ws.max_row,1).alignment=Alignment(wrap_text=True);ws.row_dimensions[ws.max_row].height=42
    ws["A1"].font=Font(bold=True,color="FFFFFF",size=14);ws["A1"].fill=PatternFill("solid",fgColor="19365C");ws["A1"].alignment=Alignment(horizontal="center")
    for k,w in (("A",38),("B",24),("C",24)):ws.column_dimensions[k].width=w
    ws.print_area=f"A1:C{ws.max_row}";ws.freeze_panes="B3"
    ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=1
