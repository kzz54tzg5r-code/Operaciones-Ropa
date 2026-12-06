"""Resumen compacto compartido por Lencería semanal y Calcetas.
Usa exclusivamente las tablas sintéticas de la vista del laboratorio."""
from io import BytesIO
from html import escape
from reportes_comerciales_posicionamiento_salida import periodo,font

def ratio(a,b):return a/b if b else None
def pct(v):return "—" if v is None else f"{v:.0%}"
def resumen(t):
    total=t["rows"][-1][0]
    items=sorted([(r[1],ratio(r[4],r[3])) for r,k in t["rows"] if k!="total"],key=lambda x:(x[1] is None,-(x[1] or 0),x[0]))
    return total,items

def html(t,start,end):
    total,items=resumen(t)
    cards=[("Venta",f"${total[4]:,.0f}"),("Meta",f"${total[3]:,.0f}"),("Alcance",pct(ratio(total[4],total[3]))),("Crecimiento",pct(ratio(total[4]-total[2],total[2])))]
    out=['<section class="sheet light"><h2>'+escape(periodo(start,end))+'</h2><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:6px;padding:8px">']
    for n,v in cards:out.append(f'<div style="border:1px solid #c5d2e0;padding:7px;color:#19365c"><small>{escape(n)}</small><div style="font-size:17px;font-weight:bold">{escape(v)}</div></div>')
    out.append('</div><details style="max-width:480px;margin:8px auto;padding:5px"><summary>Alcance por tienda</summary><table style="width:100%;min-width:0;font-size:11px;table-layout:fixed"><thead><tr><th style="width:72%">Tienda</th><th>Alcance</th></tr></thead><tbody>')
    for n,v in items:
        w=max(0,min(100,(v or 0)*100));out.append(f'<tr><td style="white-space:normal;padding:3px">{escape(n)}</td><td style="padding:3px;text-align:center;background:linear-gradient(90deg,#8bd3a0 {w}%,white {w}%)">{pct(v)}</td></tr>')
    out.append(f'<tr class="total"><td>TOTAL</td><td style="text-align:center">{pct(ratio(total[4],total[3]))}</td></tr></tbody></table></details></section>')
    return "".join(out)

def imagen(t,start,end,shop,title):
    from PIL import Image,ImageDraw
    total,items=resumen(t);items=items+[("TOTAL",ratio(total[4],total[3]))]
    w=1000;h=150+34*len(items)+40
    im=Image.new("RGB",(w,h),"white");d=ImageDraw.Draw(im)
    def center(s,x,y,f,fill="#111111"):d.text((x,y),s,font=f,fill=fill,anchor="mm")
    d.rectangle((12,12,w-12,90),fill="#006568")
    center(title.upper(),w/2,32,font(26,True),"white")
    center(periodo(start,end),w/2,65,font(23),"white")
    split=700;right=w-12
    d.rectangle((12,90,right,124),fill="#b4c6e7")
    center("Tienda",356,107,font(21,True));center("Alcance",(split+right)/2,107,font(21,True))
    for i,(n,v) in enumerate(items):
        y=124+i*34
        d.rectangle((12,y,split,y+34),fill="#fff2cc" if n=="TOTAL" else "#dce8f4",outline="#8393a5")
        center(n,356,y+17,font(19,n=="TOTAL"))
        d.rectangle((split,y,right,y+34),fill="white",outline="#8393a5")
        bw=int((right-split-8)*max(0,min(1,v or 0)))
        if bw:d.rectangle((split+4,y+4,split+4+bw,y+30),fill="#8bd3a0")
        center(pct(v),(split+right)/2,y+17,font(21,True))
    center(shop+" · DEMOSTRACIÓN - DATOS FICTICIOS",w/2,h-20,font(18),"#526982")
    b=BytesIO();im.save(b,format="PNG");return b.getvalue()

def indicadores(t):
    r=t["rows"][-1][0]
    return [("Venta neta",f"${r[4]:,.0f}"),("Meta",f"${r[3]:,.0f}"),("Alcance",pct(ratio(r[4],r[3]))),("Crecimiento",pct(ratio(r[4]-r[2],r[2])))]

def pdf(t,start,end,shop,title,fmt):
    from reportlab.pdfgen import canvas
    from reportlab.lib.colors import HexColor
    widths=[30,123,83,83,83,82,82,63,63,54,54,54,58,55,49]
    w=sum(widths)+28;rh=16;header_h=34
    # Compact summary at the top, followed by the complete ranking.
    h=170+header_h+rh*(len(t["rows"])+1)
    buf=BytesIO();c=canvas.Canvas(buf,pagesize=(w,h),pageCompression=1)
    c.setTitle(title+" - "+periodo(start,end)+" - DEMOSTRACIÓN")
    def box(x,y,ww,hh,text,fill="#FFFFFF",bold=False,align="center",size=8):
        c.setFillColor(HexColor(fill));c.setStrokeColor(HexColor("#9AABBE"));c.setLineWidth(.4)
        c.rect(x,y,ww,hh,fill=1,stroke=1)
        c.setFillColor(HexColor("#172C48"));fn="Helvetica-Bold" if bold else "Helvetica"
        while c.stringWidth(str(text),fn,size)>ww-5 and size>4.5:size-=.25
        c.setFont(fn,size)
        yy=y+(hh-size)/2+1
        if align=="left":c.drawString(x+3,yy,str(text))
        elif align=="right":c.drawRightString(x+ww-3,yy,str(text))
        else:c.drawCentredString(x+ww/2,yy,str(text))
    c.setFillColor(HexColor("#19365C"));c.setFont("Helvetica-Bold",16);c.drawCentredString(w/2,h-23,title.upper())
    c.setFont("Helvetica",11);c.drawCentredString(w/2,h-40,periodo(start,end)+" · "+shop)
    c.setFont("Helvetica-Bold",9);c.drawCentredString(w/2,h-55,"DEMOSTRACIÓN - DATOS FICTICIOS")
    kw=(w-28)/4
    for i,(name,val) in enumerate(indicadores(t)):
        x=14+i*kw;box(x,h-80,kw,16,name,"#B4C6E7",True);box(x,h-110,kw,30,val,"#F0F4F9",True,size=15)
    y=h-134
    x=14;i=0
    for label,n in t["bands"]:
        ww=sum(widths[i:i+n]);box(x,y,ww,rh,label,"#DCE8F4",True);x+=ww;i+=n
    y-=header_h
    x=14
    for i,name in enumerate(t["headers"]):
        box(x,y,widths[i],header_h,name,"#B4C6E7",True);x+=widths[i]
    y-=rh
    for r,k in t["rows"]:
        x=14
        for i,(v,f) in enumerate(zip(r,t["fmt"])):
            fill="#FFF2CC" if k=="total" else "#FFFFFF"
            if i in (7,8,11) and isinstance(v,(int,float)):fill="#A9D9AD" if v>=0 else "#F8C5BC"
            box(x,y,widths[i],rh,fmt(v,f),fill,k=="total","left" if i==1 else "right" if f!="t" else "center")
            x+=widths[i]
        y-=rh
    c.showPage();c.save();return buf.getvalue()

def selftest():
    from reportes_comerciales_vistas_excel import build,fmt
    from PIL import Image
    for rid in ("lenceria_semanal","calcetas"):
        t,_,_=build(rid,"2026-11-01","2026-11-30","TODAS","")
        total,rows=resumen(t[0]);assert len(rows)==19
        assert abs(total[4]/total[3]-1-total[8])<1e-9
        assert "Alcance por tienda" in html(t[0],"2026-11-01","2026-11-30")
        Image.open(BytesIO(imagen(t[0],"2026-11-01","2026-11-30","TODAS",rid))).verify()
        assert pdf(t[0],"2026-11-01","2026-11-30","TODAS",rid,fmt).startswith(b"%PDF-")
if __name__=="__main__":selftest()
