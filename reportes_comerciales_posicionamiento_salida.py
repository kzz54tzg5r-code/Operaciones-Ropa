"""Salidas de Posicionamiento: una matriz, resumen de alcance y periodo real.
El laboratorio sólo recibe las tablas sintéticas de build(); no publica fuentes privadas.
"""
from datetime import date
from calendar import monthrange
from io import BytesIO
from html import escape
from pathlib import Path

MONTHS="enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()

def periodo(start,end):
    a,b=map(date.fromisoformat,(start,end))
    if a>b:raise ValueError("Periodo invertido")
    if a.day==1 and a.year==b.year and a.month==b.month and b.day==monthrange(b.year,b.month)[1]:
        return f"{MONTHS[a.month-1].capitalize()} {a.year}"
    if (b-a).days==6 and a.weekday()==0:
        y,w,_=a.isocalendar()
        return f"Semana {w} de {y} · {a:%d/%m/%Y} al {b:%d/%m/%Y}"
    if a.year==b.year and a.month==b.month:
        return f"Del {a.day} al {b.day} de {MONTHS[a.month-1]} de {a.year}"
    return f"Del {a:%d/%m/%Y} al {b:%d/%m/%Y}"

def resumen(tables):
    out=[]
    for t in tables:
        vals=t["rows"][-1][0]
        out.append((str(vals[0]).removeprefix("Total "), vals[7]/vals[3] if vals[3] else None))
    return sorted(out,key=lambda x:(x[1] is None,-(x[1] or 0),x[0]))

def total(tables):
    rows=[t["rows"][-1][0] for t in tables]
    m,p,v,e,s=[sum(r[i] for r in rows) for i in (3,5,7,10,11)]
    return ["Total general","",None,m,m/1000,p,None,v,v/m if m else None,None,e,s,e/s if s else None]

def pct(v):
    return "—" if v is None else f"{v:.0%}"

def filename(start,end,ext,summary=False):
    return f"DEMO_{'alcance' if summary else 'posicionamiento'}_{start}_al_{end}.{ext}"

def html(tables,start,end,shop,fmt):
    head=escape(periodo(start,end))
    out=['<style>.alcance-compacto{width:100%;max-width:500px;margin:8px auto 12px}.alcance-compacto h2{font-size:12px;padding:5px 7px;line-height:1.25}.alcance-compacto table{width:100%;min-width:0;table-layout:fixed;font-size:11px}.alcance-compacto th,.alcance-compacto td{padding:3px 5px;line-height:1.2;min-width:0;white-space:normal}.alcance-compacto th:first-child{width:72%}.alcance-compacto th:last-child{width:28%}@media(max-width:600px){.alcance-compacto{max-width:340px;width:96%}.alcance-compacto h2{font-size:11px;padding:4px}.alcance-compacto table{font-size:10px}.alcance-compacto th,.alcance-compacto td{padding:3px 4px}}</style><section class="sheet light alcance-compacto"><h2 style="background:#006568;color:white">ALCANCE POR SUBCATEGORÍA · '+head+'</h2><div class="scroll"><table><thead><tr><th>Subcategoría</th><th>Alcance</th></tr></thead><tbody>']
    for name,v in resumen(tables):
        width=max(0,min(100,100*(v or 0)))
        out.append(f'<tr><td style="background:#dce8f4;text-align:center">{escape(name)}</td><td style="text-align:center;font-weight:bold;background:linear-gradient(90deg,#79c995 {width}%,white {width}%)">{pct(v)}</td></tr>')
    out.append('</tbody></table></div></section><section class="sheet light"><h2>POSICIONAMIENTO POR SUBCATEGORÍA · '+head+'</h2><div class="scroll" style="max-height:none"><table><thead><tr>')
    out.extend(f'<th>{escape(h)}</th>' for h in tables[0]["headers"])
    out.append('</tr></thead><tbody>')
    def cell(v,f,i):
        css='text-align:right' if f!="t" else 'text-align:left'
        if i==8 and isinstance(v,(int,float)):css+=';background:'+("#a9d9ad" if v>=1 else "#ffe89a" if v>=.8 else "#f8c5bc")
        return f'<td style="{css}">{escape(fmt(v,f))}</td>'
    for t in tables:
        rows=t["rows"];n=len(rows)-1
        for j,(r,k) in enumerate(rows):
            out.append(f'<tr class="{k}">')
            if j==0:out.append(f'<td rowspan="{n}" style="text-align:center;vertical-align:middle;font-weight:bold;white-space:normal;min-width:145px;max-width:220px">{escape(str(r[0]))}</td>')
            if k=="total":out.append(f'<td colspan="3" style="font-weight:bold;text-align:center">{escape(str(r[0]))}</td>')
            startcol=3 if k=="total" else 1
            out.extend(cell(r[i],t["fmt"][i],i) for i in range(startcol,len(r)))
            out.append('</tr>')
    r=total(tables);out.append('<tr class="total"><td colspan="3" style="background:#d6e4f5;text-align:center">Total general</td>')
    out.extend(cell(r[i],tables[0]["fmt"][i],i) for i in range(3,len(r)))
    out.append('</tr></tbody></table></div></section>')
    return "".join(out)

def font(size,bold=False):
    from PIL import ImageFont
    choices=("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
    for path in choices:
        try:return ImageFont.truetype(path,size)
        except OSError:pass
    return ImageFont.load_default(size=size)

def imagen(tables,start,end,shop):
    from PIL import Image,ImageDraw
    data=resumen(tables);w=1240;h=130+64*len(data)+44
    im=Image.new("RGB",(w,h),"white");d=ImageDraw.Draw(im);x=20;right=w-20;split=875
    def center(text,cx,cy,f,fill):
        d.text((cx,cy),text,font=f,fill=fill,anchor="mm")
    d.rectangle((x,16,right,72),fill="#006568",outline="#172b32",width=2)
    center(periodo(start,end).upper(),w/2,44,font(30,True),"white")
    d.rectangle((x,72,split,120),fill="#006568",outline="#172b32",width=2)
    d.rectangle((split,72,right,120),fill="#dce8f4",outline="#172b32",width=2)
    center("Subcategoría",(x+split)/2,96,font(27,True),"white")
    center("Alcance",(split+right)/2,96,font(27,True),"#111111")
    for i,(name,v) in enumerate(data):
        y=120+64*i
        d.rectangle((x,y,split,y+64),fill="#dce8f4",outline="#172b32",width=1)
        center(name,(x+split)/2,y+32,font(26),"#111111")
        d.rectangle((split,y,right,y+64),fill="white",outline="#172b32",width=1)
        bw=int((right-split-12)*max(0,min(1,v or 0)))
        if bw:d.rectangle((split+6,y+7,split+6+bw,y+57),fill="#8bd3a0",outline="#58a875",width=1)
        center(pct(v),(split+right)/2,y+32,font(31,True),"#111111")
    center(f"{shop} · DEMOSTRACIÓN - DATOS FICTICIOS",w/2,h-24,font(21),"#526982")
    b=BytesIO();im.save(b,format="PNG");return b.getvalue()

def pdf(tables,start,end,shop,fmt):
    from reportlab.pdfgen import canvas
    from reportlab.lib.colors import HexColor
    from reportlab.lib.utils import ImageReader
    # Una sola página vertical de longitud ajustada, sin separar subcategorías.
    widths=[160,110,34,84,77,60,50,87,55,50,55,43,49]
    w=sum(widths)+32;rh=15;summary_h=320
    h=summary_h+rh*(sum(len(t["rows"]) for t in tables)+2)+76
    buf=BytesIO();c=canvas.Canvas(buf,pagesize=(w,h),pageCompression=1)
    c.setTitle("Posicionamiento - "+periodo(start,end)+" - DEMOSTRACIÓN")
    def box(x,y,ww,hh,text,fill="#ffffff",bold=False,align="center",size=8.5):
        c.setFillColor(HexColor(fill));c.setStrokeColor(HexColor("#657080"));c.setLineWidth(.35);c.rect(x,y,ww,hh,fill=1,stroke=1)
        c.setFillColor(HexColor("#111111"));fn="Helvetica-Bold" if bold else "Helvetica"
        c.setFont(fn,size)
        # Ajustar sólo el tamaño de texto cuando una etiqueta exceda su celda.
        while c.stringWidth(str(text),fn,size)>ww-5 and size>5.5:size-=.25
        c.setFont(fn,size)
        if align=="right":c.drawRightString(x+ww-3,y+(hh-size)/2+1,str(text))
        elif align=="left":c.drawString(x+3,y+(hh-size)/2+1,str(text))
        else:c.drawCentredString(x+ww/2,y+(hh-size)/2+1,str(text))
    c.setFillColor(HexColor("#19365c"));c.setFont("Helvetica-Bold",15)
    c.drawCentredString(w/2,h-24,"POSICIONAMIENTO POR SUBCATEGORÍA")
    c.setFont("Helvetica",11);c.drawCentredString(w/2,h-41,periodo(start,end)+" · "+shop)
    c.setFont("Helvetica-Bold",9);c.drawCentredString(w/2,h-56,"DEMOSTRACIÓN - DATOS FICTICIOS")
    img=ImageReader(BytesIO(imagen(tables,start,end,shop)))
    iw,ih=img.getSize();dw=min(w-32,490);dh=dw*ih/iw
    c.drawImage(img,(w-dw)/2,h-65-dh,dw,dh)
    y=h-summary_h-30
    xx=16
    for j,head in enumerate(tables[0]["headers"]):
        box(xx,y,widths[j],rh,head,"#b4c6e7",True);xx+=widths[j]
    y-=rh
    def data_cells(r,t,k,offset):
        xx=16+sum(widths[:offset])
        for j in range(offset,len(r)):
            fill="#fff2cc" if k=="total" else "#ffffff"
            if j==8 and isinstance(r[j],(int,float)):
                fill="#a9d9ad" if r[j]>=1 else "#ffe89a" if r[j]>=.8 else "#f8c5bc"
            box(xx,y,widths[j],rh,fmt(r[j],t["fmt"][j]),fill,k=="total","left" if t["fmt"][j]=="t" else "right")
            xx+=widths[j]
    for t in tables:
        n=len(t["rows"])-1
        box(16,y-(n-1)*rh,widths[0],n*rh,t["rows"][0][0][0],bold=True)
        for r,k in t["rows"]:
            if k=="total":box(16,y,sum(widths[:3]),rh,r[0],"#fff2cc",True)
            data_cells(r,t,k,3 if k=="total" else 1);y-=rh
    r=total(tables);box(16,y,sum(widths[:3]),rh,r[0],"#d6e4f5",True)
    data_cells(r,tables[0],"total",3)
    c.showPage();c.save();return buf.getvalue()

def excel(tables,start,end,shop):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment,Border,Side
    from openpyxl.formatting.rule import DataBarRule,ColorScaleRule
    from openpyxl.utils import get_column_letter
    wb=Workbook();ws=wb.active;ws.title="Posicionamiento";n=len(tables[0]["headers"])
    def merged(row,text,color="19365C"):
        ws.merge_cells(start_row=row,start_column=1,end_row=row,end_column=n)
        c=ws.cell(row,1,text);c.fill=PatternFill("solid",fgColor=color);c.font=Font(color="FFFFFF",bold=True,size=12);c.alignment=Alignment(horizontal="center")
        ws.row_dimensions[row].height=22
    merged(1,"POSICIONAMIENTO POR SUBCATEGORÍA · DATOS FICTICIOS")
    merged(2,periodo(start,end)+" · "+shop,"006568")
    ws.append(["Subcategoría","Alcance"])
    for name,v in resumen(tables):ws.append([name,v]);ws.cell(ws.max_row,2).number_format="0%"
    ws.conditional_formatting.add(f"B4:B{ws.max_row}",DataBarRule(start_type="num",start_value=0,end_type="num",end_value=1,color="83C995"))
    ws.append([]);ws.append(tables[0]["headers"]);header=ws.max_row
    for c in ws[header]:c.fill=PatternFill("solid",fgColor="B4C6E7");c.font=Font(bold=True);c.alignment=Alignment(horizontal="center",wrap_text=True)
    def add(r,k,t):
        ws.append(r);line=ws.max_row
        for c,f in zip(ws[line],t["fmt"]):
            c.number_format={"%":"0.00%","$":'"$"#,##0',"n":"#,##0","d":"#,##0.0"}.get(f,"General")
            c.border=Border(bottom=Side(style="thin",color="999999"),left=Side(style="thin",color="999999"))
            if k=="total":c.fill=PatternFill("solid",fgColor="FFF2CC");c.font=Font(bold=True)
        if k=="total":ws.merge_cells(start_row=line,start_column=1,end_row=line,end_column=3)
    for t in tables:
        first=ws.max_row+1
        for r,k in t["rows"]:add(r,k,t)
        last=ws.max_row-1
        if last>first:ws.merge_cells(start_row=first,start_column=1,end_row=last,end_column=1)
        ws.cell(first,1).alignment=Alignment(horizontal="center",vertical="center",wrap_text=True);ws.cell(first,1).font=Font(bold=True)
    add(total(tables),"total",tables[0])
    ws.conditional_formatting.add(f"I{header+1}:I{ws.max_row}",ColorScaleRule(start_type="num",start_value=0,start_color="F8696B",mid_type="num",mid_value=.8,mid_color="FFEB84",end_type="num",end_value=1,end_color="63BE7B"))
    for j in range(1,n+1):ws.column_dimensions[get_column_letter(j)].width=42 if j==1 else 25 if j==2 else 16
    ws.freeze_panes=f"C{header+1}";ws.print_area=f"A1:{get_column_letter(n)}{ws.max_row}"
    b=BytesIO();wb.save(b);wb.close();return b.getvalue()

def selftest():
    from reportes_comerciales_vistas_excel import build,fmt
    from openpyxl import load_workbook
    from PIL import Image
    t,_,_=build("posicionamiento","2026-11-01","2026-11-22","TODAS","")
    a,b="2026-11-01","2026-11-22"
    assert periodo(a,b)=="Del 1 al 22 de noviembre de 2026"
    assert len(resumen(t))==7 and total(t)[3]==sum(x["rows"][-1][0][3] for x in t)
    assert html(t,a,b,"TODAS",fmt).count('rowspan="19"')==7
    assert 'sheet light alcance-compacto' in html(t,a,b,"TODAS",fmt)
    im=Image.open(BytesIO(imagen(t,a,b,"TODAS")));assert im.format=="PNG";im.verify()
    assert pdf(t,a,b,"TODAS",fmt).startswith(b"%PDF-")
    wb=load_workbook(BytesIO(excel(t,a,b,"TODAS")));assert len(wb.sheetnames)==1
    assert sum(r.min_col==r.max_col==1 and r.max_row-r.min_row==18 for r in wb.active.merged_cells.ranges)==7
    wb.close()
if __name__=="__main__":selftest()
