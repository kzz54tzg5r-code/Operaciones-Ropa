"""Resúmenes sintéticos para Disney y Básicos Otoño.
El acumulado se calcula desde enero (Disney) o mayo (Básicos) al corte.
No se utilizan IDs privados ni se mezclan existencias de diferentes cortes.
"""
from datetime import date
from calendar import monthrange
from io import BytesIO
from html import escape
from reportes_comerciales_posicionamiento_salida import periodo,font
from reportes_comerciales_mensual_demo import ratio,pct,money,display

def bounds(rid,end):
    b=date.fromisoformat(end)
    a=date(b.year,1 if rid=="disney" else 5,1)
    return a.isoformat(),b.isoformat()

def dataset(rid,end,shop,view):
    from reportes_comerciales_vistas_excel import STORES,MONTHS,val
    a,b=map(date.fromisoformat,bounds(rid,end))
    months=[(MONTHS[m-1],m,min(monthrange(b.year,m)[1],b.day if m==b.month else 31)) for m in range(a.month,b.month+1)]
    shops=STORES if shop=="TODAS" else [shop]
    rows=[]
    for t in shops:
        xs=[val(rid+"|"+(view if rid=="basicos" else "")+"|"+str(b.year)+"|"+str(m)+"|"+t,n) for _,m,n in months]
        stock=val(rid+"|"+view+"|"+end+"|"+t,1) if rid=="basicos" else None
        rows.append((t,xs,sum(x[1] for x in xs),sum(x[0] for x in xs),stock[5] if stock else 0,stock[6] if stock else 0))
    return [x[0] for x in months],rows

def summary(rid,end,shop,view):
    months,rows=dataset(rid,end,shop,view)
    v=sum(x[2] for x in rows);p=sum(x[3] for x in rows)
    ex=sum(x[4] for x in rows);s=sum(x[5] for x in rows)
    timeline=[(m,sum(r[1][i][1] for r in rows),sum(r[1][i][0] for r in rows)) for i,m in enumerate(months)]
    metrics=[("Venta acumulada",v,"$"),("Piezas acumuladas",p,"n")]
    if rid=="basicos":metrics.extend([("Existencia al corte",ex,"n"),("DDI S7",ratio(ex,s),"d")])
    else:metrics.extend([("Venta último mes",timeline[-1][1] if timeline else 0,"$"),("Tiendas con venta",sum(x[2]>0 for x in rows),"n")])
    return dict(metrics=metrics,months=timeline,shops=sorted(rows,key=lambda x:(-x[2],x[0])),total=v)

def formatted(v,k):
    if v is None:return "—"
    return f"{v:,.1f}" if k=="d" else display(v,k)

def label(rid,end):
    a,b=bounds(rid,end)
    return periodo(a,b) if a<=b else "Temporada aún no iniciada · corte "+b

def html(rid,end,shop,view):
    d=summary(rid,end,shop,view)
    out=['<section class="sheet light"><h2>RESUMEN ACUMULADO · '+escape(label(rid,end))+'</h2><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:6px;padding:8px">']
    for n,v,k in d["metrics"]:
        out.append(f'<div style="padding:7px;border:1px solid #c5d2e0;color:#19365c"><small>{escape(n)}</small><div style="font-weight:bold;font-size:17px">{formatted(v,k)}</div></div>')
    out.append('</div><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:8px;padding:8px">')
    for title,items in (("Evolución mensual",[(m,v) for m,v,p in d["months"]]),("Top 5 tiendas",[(r[0],r[2]) for r in d["shops"][:5]])):
        out.append(f'<div style="width:100%;max-width:480px;margin:auto;align-self:start"><b>{title}</b><table style="width:100%;min-width:0;table-layout:fixed;font-size:11px"><thead><tr><th style="width:45%">Clasificación</th><th>Venta $</th><th>% Part.</th></tr></thead><tbody>')
        for n,v in items:
            q=ratio(v,d["total"]);w=min(100,max(0,(q or 0)*100))
            out.append(f'<tr><td style="white-space:normal;padding:3px">{escape(n)}</td><td style="text-align:right;padding:3px">{money(v)}</td><td style="text-align:center;padding:3px;background:linear-gradient(90deg,#8bd3a0 {w}%,white {w}%)">{pct(q)}</td></tr>')
        out.append("</tbody></table></div>")
    return "".join(out)+'</div><p class="meta" style="padding:0 8px">Acumulado desde '+("enero" if rid=="disney" else "mayo")+' hasta la fecha final seleccionada. Cifras ficticias; no representan datos oficiales.</p></section>'

def imagen(rid,end,shop,view,title):
    from PIL import Image,ImageDraw
    d=summary(rid,end,shop,view);w=1200;h=195+40*max(len(d["months"]),min(5,len(d["shops"])))+80
    im=Image.new("RGB",(w,h),"white");draw=ImageDraw.Draw(im)
    def center(s,x,y,f,color="#19365C"):draw.text((x,y),s,font=f,fill=color,anchor="mm")
    draw.rectangle((12,12,w-12,83),fill="#19365C")
    center(title.upper()+(" · "+view if rid=="basicos" else ""),w/2,32,font(24,True),"white")
    center(label(rid,end)+" · "+shop,w/2,62,font(21),"white")
    for i,(n,v,k) in enumerate(d["metrics"]):
        x=12+294*i;draw.rectangle((x,94,x+286,158),fill="#F0F4F9",outline="#B4C6E7")
        center(n,x+143,110,font(18));center(formatted(v,k),x+143,139,font(24,True))
    for j,(title,items) in enumerate((("EVOLUCIÓN MENSUAL",[(m,v) for m,v,p in d["months"]]),("TOP 5 TIENDAS",[(r[0],r[2]) for r in d["shops"][:5]]))):
        x=12+j*594;y=174;draw.rectangle((x,y,x+582,y+36),fill="#006568")
        center(title,x+291,y+18,font(20,True),"white")
        for i,(n,v) in enumerate(items):
            yy=y+36+40*i;draw.rectangle((x,yy,x+582,yy+40),fill="#DCE8F4" if i%2==0 else "#F6F8FB",outline="#B4C6E7")
            draw.text((x+8,yy+20),n,font=font(17),fill="#19365C",anchor="lm")
            draw.text((x+445,yy+20),money(v),font=font(17,True),fill="#19365C",anchor="rm")
            draw.text((x+574,yy+20),pct(ratio(v,d["total"])),font=font(17,True),fill="#19365C",anchor="rm")
    center("DEMOSTRACIÓN - DATOS FICTICIOS",w/2,h-18,font(18),"#526982")
    b=BytesIO();im.save(b,format="PNG");return b.getvalue()

def summary_sheet(wb,rid,end,shop,view,title):
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    d=summary(rid,end,shop,view);ws=wb.create_sheet("Resumen ejecutivo",0)
    ws.append([title.upper()+(" · "+view if rid=="basicos" else "")+" · DATOS FICTICIOS"]);ws.merge_cells("A1:D1")
    ws.append([label(rid,end)+" · "+shop]);ws.merge_cells("A2:D2")
    for n,v,k in d["metrics"]:
        ws.append([n,v]);ws.cell(ws.max_row,2).number_format={"$":'"$"#,##0',"n":"#,##0","d":"0.0"}[k]
    for title,items in (("MES",d["months"]),("TIENDA",[(r[0],r[2],r[3]) for r in d["shops"]])):
        ws.append([title,"Venta $","Piezas","% Participación"])
        for c in ws[ws.max_row]:c.fill=PatternFill("solid",fgColor="B4C6E7");c.font=Font(bold=True)
        for n,v,p in items:
            ws.append([n,v,p,ratio(v,d["total"])])
            for j,k in ((2,'"$"#,##0'),(3,"#,##0"),(4,"0.0%")):ws.cell(ws.max_row,j).number_format=k
    ws["A1"].font=Font(bold=True,color="FFFFFF",size=12);ws["A1"].fill=PatternFill("solid",fgColor="19365C")
    ws["A1"].alignment=Alignment(horizontal="center");ws.row_dimensions[1].height=24
    for i,w in enumerate((34,23,19,19),1):ws.column_dimensions[get_column_letter(i)].width=w
    ws.print_area=f"A1:D{ws.max_row}";ws.freeze_panes="B3"
    ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=1
    return ws

def selftest():
    from PIL import Image
    for rid,view in (("disney","DISNEY RANK"),("basicos","S148")):
        d=summary(rid,"2026-11-22","TODAS",view)
        assert d["months"][-1][0]=="NOVIEMBRE"
        assert sum(x[1] for x in d["months"])==d["total"]
        assert len(d["shops"])==19
        Image.open(BytesIO(imagen(rid,"2026-11-22","TODAS",view,rid))).verify()
    assert summary("disney","2026-11-22","TODAS","DISNEY RANK")["total"]==summary("disney","2026-11-22","TODAS","DISNEY AÑO COMPLETO")["total"]
    assert not summary("basicos","2026-04-30","TODAS","S148")["months"]
