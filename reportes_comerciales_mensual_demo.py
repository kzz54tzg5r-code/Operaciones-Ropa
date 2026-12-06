"""Modelo común sintético para Ropa y Lencería mensual.
No publica información comercial ni se usa como cierre real."""
from collections import defaultdict
from datetime import date
from io import BytesIO
from html import escape
from reportes_comerciales_posicionamiento_salida import periodo,font

def dataset(rid,start,end,shop):
    from reportes_comerciales_vistas_excel import ROPA,LENC,STORES,val
    a,b=map(date.fromisoformat,(start,end));days=(b-a).days+1
    cats=ROPA if rid=="ropa_mensual" else LENC
    shops=STORES if shop=="TODAS" else [shop]
    # Una sola fuente ficticia a nivel tienda/sección/subcategoría para las tres vistas.
    return [(s,sec,cat,val(rid+"|"+sec+"|"+cat+"|"+s+"|"+start,days))
            for s in shops for sec,cs in cats.items() for cat in cs.split("|")]

def aggregate(data,keys=()):
    result=defaultdict(lambda:[0]*9)
    for s,sec,cat,values in data:
        names=(s,sec,cat)
        k=tuple(names[i] for i in keys)
        for i,x in enumerate(values):result[k][i]+=x
    return dict(result)

def ratio(a,b):return a/b if b else None
def growth(a,b):return a/b-1 if b else None
def pct(x):return "—" if x is None else f"{x:.1%}"
def money(x):return f"${x:,.0f}"

def summary(data):
    total=aggregate(data)[()]
    p,v,po,old,m,e,z,u,uo=total
    sections=sorted([(k[0],x[1],x[3]) for k,x in aggregate(data,(1,)).items()],key=lambda x:-x[1])
    shops=sorted([(k[0],x[1],x[3]) for k,x in aggregate(data,(0,)).items()],key=lambda x:-x[1])
    return dict(total=total,sections=sections,shops=shops,
        metrics=[("Venta neta",v,"$"),("Meta de muestra",m,"$"),("Alcance",ratio(v,m),"%"),
                 ("Crec. venta $",growth(v,old),"%"),("Piezas",p,"n"),("Crec. piezas",growth(p,po),"%"),
                 ("Utilidad",u,"$"),("Margen",ratio(u,v),"%")])

def display(value,kind):
    return money(value) if kind=="$" else pct(value) if kind=="%" else f"{value:,.0f}"

def html(data,start,end):
    d=summary(data);p,v,po,old,m,e,z,u,uo=d["total"]
    out=['<section class="sheet light"><h2>RESUMEN COMERCIAL · '+escape(periodo(start,end))+'</h2><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:6px;padding:8px">']
    for n,x,k in d["metrics"]:
        out.append(f'<div style="border:1px solid #c5d2e0;padding:7px;color:#19365c"><small>{escape(n)}</small><div style="font-size:17px;font-weight:bold">{display(x,k)}</div></div>')
    out.append('</div><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:8px;padding:8px">')
    for title,items in (("Venta por sección",d["sections"]),("Top 5 tiendas",d["shops"][:5])):
        out.append(f'<div style="max-width:480px;width:100%;margin:auto;align-self:start"><b>{title}</b><table style="min-width:0;width:100%;table-layout:fixed;font-size:11px"><thead><tr><th style="width:43%">Clasificación</th><th>Venta $</th><th>% Part.</th></tr></thead><tbody>')
        for name,sales,prev in items:
            part=ratio(sales,v);bar=min(100,max(0,(part or 0)*100))
            out.append(f'<tr><td style="white-space:normal;padding:4px">{escape(name)}</td><td style="text-align:right;padding:4px">{money(sales)}</td><td style="text-align:center;padding:4px;background:linear-gradient(90deg,#8bd3a0 {bar}%,white {bar}%)">{pct(part)}</td></tr>')
        out.append("</tbody></table></div>")
    out.append('</div><p class="meta" style="padding:0 8px">Cifras y metas sintéticas. La participación usa la venta total de la consulta; los subtotales no se duplican.</p></section>')
    return "".join(out)

def imagen(data,start,end,shop,title):
    from PIL import Image,ImageDraw
    d=summary(data);w=1200;items=d["sections"];h=270+40*(max(len(items),min(5,len(d["shops"])))+1)+45
    im=Image.new("RGB",(w,h),"white");draw=ImageDraw.Draw(im)
    def center(s,x,y,f,color="#19365C"):draw.text((x,y),s,font=f,fill=color,anchor="mm")
    draw.rectangle((12,12,w-12,82),fill="#19365C")
    center(title.upper(),w/2,33,font(27,True),"white")
    center(periodo(start,end)+" · "+shop,w/2,63,font(21),"white")
    for i,(n,v,k) in enumerate(d["metrics"]):
        x=12+(i%4)*294;y=92+(i//4)*64
        draw.rectangle((x,y,x+286,y+58),fill="#F0F4F9",outline="#B4C6E7")
        center(n,x+143,y+15,font(17));center(display(v,k),x+143,y+39,font(24,True))
    for j,(label,rows) in enumerate((("VENTA POR SECCIÓN",items),("TOP 5 TIENDAS",d["shops"][:5]))):
        x=12+j*594;y=230;draw.rectangle((x,y,x+582,y+36),fill="#006568")
        center(label,x+291,y+18,font(20,True),"white")
        for i,(name,sales,prev) in enumerate(rows):
            yy=y+36+i*40
            draw.rectangle((x,yy,x+582,yy+40),fill="#DCE8F4" if i%2==0 else "#F6F8FB",outline="#B4C6E7")
            draw.text((x+8,yy+20),name,font=font(17),fill="#19365C",anchor="lm")
            draw.text((x+446,yy+20),money(sales),font=font(17,True),fill="#19365C",anchor="rm")
            draw.text((x+574,yy+20),pct(ratio(sales,d["total"][1])),font=font(17,True),fill="#19365C",anchor="rm")
    center("DEMOSTRACIÓN - DATOS Y METAS FICTICIOS",w/2,h-18,font(18),"#526982")
    b=BytesIO();im.save(b,format="PNG");return b.getvalue()

def summary_sheet(wb,data,start,end,shop,title):
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    d=summary(data);ws=wb.create_sheet("Resumen ejecutivo",0)
    ws.append([title.upper()+" · DATOS Y METAS FICTICIOS"]);ws.merge_cells("A1:D1")
    ws.append([periodo(start,end)+" · "+shop]);ws.merge_cells("A2:D2")
    for row in d["metrics"]:
        n,v,k=row;ws.append([n,v]);ws.cell(ws.max_row,2).number_format={"$":'"$"#,##0',"%":"0.0%","n":"#,##0"}[k]
    for label,items in (("SECCIÓN",d["sections"]),("TIENDA",d["shops"])):
        ws.append([label,"Venta actual","Venta anterior","% Participación"]);header=ws.max_row
        for cell in ws[header]:cell.fill=PatternFill("solid",fgColor="B4C6E7");cell.font=Font(bold=True)
        for n,v,old in items:
            ws.append([n,v,old,ratio(v,d["total"][1])])
            for j in (2,3):ws.cell(ws.max_row,j).number_format='"$"#,##0'
            ws.cell(ws.max_row,4).number_format="0.0%"
    ws["A1"].font=Font(bold=True,color="FFFFFF",size=14);ws["A1"].fill=PatternFill("solid",fgColor="19365C")
    ws["A1"].alignment=Alignment(horizontal="center");ws.row_dimensions[1].height=24
    for i,w in enumerate((34,23,23,19),1):ws.column_dimensions[get_column_letter(i)].width=w
    ws.print_area=f"A1:D{ws.max_row}";ws.freeze_panes="B3"
    ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=1
    return ws

def selftest():
    from PIL import Image
    for rid in ("ropa_mensual","lenceria_mensual"):
        data=dataset(rid,"2026-11-01","2026-11-30","TODAS");d=summary(data)
        assert sum(v for _,v,_ in d["sections"])==sum(v for _,v,_ in d["shops"])==d["total"][1]
        assert len(d["shops"])==19
        assert "RESUMEN COMERCIAL" in html(data,"2026-11-01","2026-11-30")
        Image.open(BytesIO(imagen(data,"2026-11-01","2026-11-30","TODAS",rid))).verify()
