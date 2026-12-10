"""Vista de laboratorio basada en la estructura de las nueve hojas Excel.
No contiene datos originales: todas las medidas son sintéticas, identificadas
como demostración. La estructura y exportación comparten el mismo modelo.
"""
from datetime import date
from calendar import monthrange
from hashlib import sha256
from functools import lru_cache
from html import escape
from urllib.parse import urlencode
from io import BytesIO
from fastapi import HTTPException
from fastapi.responses import HTMLResponse,Response
from openpyxl import Workbook
from openpyxl.styles import Font,PatternFill,Border,Side,Alignment
from openpyxl.utils import get_column_letter
from reportes_comerciales_pdf_demo import renderizar_demo as renderizar

REPORTS={"posicionamiento":"Posicionamiento","lenceria_semanal":"Lencería semanal","calcetas":"Calcetas","ropa_mensual":"Ropa mensual","lenceria_mensual":"Lencería mensual","disney":"Disney","basicos":"Básicos Otoño","levis":"Levi’s","proyecciones":"Proyecciones"}
STORES="IZTAPALAPA|VALLEJO|ECATEPEC|TOLUCA|ARCO NORTE|IXTAPALUCA|PUEBLA|PUEBLA SUR|QUERÉTARO|CENTRO HISTÓRICO|OLIVAR DEL CONDE|LEÓN|AGUASCALIENTES|VERACRUZ|NAUCALPAN|MIRAVALLE|ATEMAJAC|COM|DARKSTORE".split("|")
SUBS="BOLSA/MOCHILA|FRAGANCIA|CALCETAS|PELUCHE|RECIPIENTE PARA BEBIDAS|ALMOHADA/COJÍN|ALMACENAMIENTO DE ALIMENTOS".split("|")
MODELS="S148 S149 1022 3014 NOEL 0345 SID NGER L18D V96 3001 1214 178M HOLI 9240 HC10".split()+["COBIJA LICENCIA","CALCETAS","CATALOGO JEANS"]
MONTHS="ENERO FEBRERO MARZO ABRIL MAYO JUNIO JULIO AGOSTO SEPTIEMBRE OCTUBRE NOVIEMBRE DICIEMBRE".split()
ROPA={"DAMA":"SUDADERA|PIJAMA|PANTALON|MAMELUCO|PANTS|WABI|BLUSA|BATA|SACO|PLAYERA|CONJUNTO/TRAJE|FALDA SHORT|CHAMARRA|VESTIDO|CAPA|FILIPINA|CAMISON|CHALECO|SWEATER|TOP|PANTIBLUSA|FALDA|BERMUDA/SHORT|BLUSON|PALAZZO/HOT PANTS|CAMISOLA|ENSAMBLE|OVEROL/JUMPER|ABRIGO|BATA MEDICA|LEGGINGS|BRASIERE|PANTUFLA|CAPRI/PESCADOR/NIKER|COORDINADO|OMBLIGUERA|TUNICA","BEBE":"CONJUNTO/TRAJE|COMANDO|SUDADERA|OVEROL/JUMPER|MAMELUCO|CHAMARRA|CHALECO|SWEATER|PLAYERA|BODY|IMPERMEABLE","BEBA":"COMANDO|CHAMARRA|CONJUNTO/TRAJE|SUDADERA|OVEROL/JUMPER|CHALECO|VESTIDO|MAMELUCO|PLAYERA|BLUSON|SWEATER|BODY|IMPERMEABLE|PALAZZO/HOT PANTS","UNISEX":"MAMELUCO|BATA|COMANDO|SACO PARA DORMIR|BODY|CONJUNTO/TRAJE|PLAYERA","DISFRAZ":"BODY","NIÑA":"CHAMARRA|SUDADERA|PIJAMA|MAMELUCO|WABI|CONJUNTO/TRAJE|PLAYERA|SACO PARA DORMIR|PANTS|CHALECO|SWEATER|VESTIDO|IMPERMEABLE|PALAZZO/HOT PANTS|PANTALON|BATA DE BAÑO|BATA|BLUSA|PANTUFLA","NIÑO":"WABI|MAMELUCO|CONJUNTO/TRAJE|PIJAMA|PLAYERA|SACO PARA DORMIR|PANTUFLA|BATA DE BAÑO|BATA","CABALLERO":"PIJAMA|PANTALON|MAMELUCO|BATA|FILIPINA|SUDADERA|CHAMARRA|BATA MEDICA|WABI"}
LENC={"DAMA":"PANTALETA/BOXER/BIKINI|BRASIERE|FAJA|TOP|BUSTIER|PLAYERA|PEZONERA|MEDIAS/LIGUEROS|BABY DOLL|COORDINADO|PANTALON|DISFRAZ","CABALLERO":"PANTALON|FAJA|PLAYERA|BOXER/TRUSA","NIÑA":"TOP|PANTALETA/BOXER/BIKINI|PLAYERA|PANTALON|COORDINADO|CAMISETA","NIÑO":"BOXER/TRUSA|PLAYERA|PANTALON"}
LEVIS={"DAMA PARTE ALTA":"PLAYERA|SUDADERA|BLUSA|CAMISA|CHAMARRA","DAMA PARTE BAJA":"JEANS","CABALLERO PARTE ALTA":"PLAYERA|SUDADERA|CAMISA|CHAMARRA","CABALLERO PARTE BAJA":"JEANS|PANTALON","ACCESORIOS":"BACKPACK|BOLSA|CARTERA/MONEDERO|CINTURON|GORRA|GORRO/BOINA"}
VIEWS={"disney":["DISNEY RANK","DISNEY AÑO COMPLETO"],"basicos":MODELS,"levis":["GENERAL","DETALLE"],"proyecciones":["RESUMEN","DIC - DIARIO"],"ropa_mensual":["RESUMEN POR SECCIÓN","VENTA POR TIENDA","DETALLE TIENDA / SUBCATEGORÍA"],"lenceria_mensual":["RESUMEN POR SECCIÓN","VENTA POR TIENDA","DETALLE TIENDA / SUBCATEGORÍA"]}
def div(x,y):return x/y if y else 0
def table(title,headers,rows,fmt,theme="blue",bands=None,yellow=()):
    return dict(title=title,headers=headers,rows=rows,fmt=fmt,theme=theme,bands=bands,yellow=list(yellow))
def row(values,kind=""):return (values,kind)
def sumcols(rows,indices):return [sum(r[i] for r in rows) for i in indices]
@lru_cache(maxsize=8192)
def val(seed,days):
    n=int(sha256(seed.encode()).hexdigest()[:8],16)
    p=(5+n%95)*days;v=p*(100+n%210);old=round(v/(.78+(n%51)/100));po=max(1,round(p/(.8+(n%43)/100)));m=round(v/(.75+(n%60)/100));ex=p*2+200+n%900;s=max(1,round(p/days*.7));u=round(v*.36);uo=round(old*.35)
    return p,v,po,old,m,ex,s,u,uo

def build(rid,start,end,shop,view):
    if rid not in REPORTS:raise HTTPException(404,"Reporte desconocido")
    try:a,b=date.fromisoformat(start),date.fromisoformat(end)
    except ValueError:raise HTTPException(422,"Fechas inválidas")
    days=(b-a).days+1
    if not 1<=days<=366 or shop not in ["TODAS"]+STORES:raise HTTPException(422,"Periodo o tienda inválidos")
    choices=VIEWS.get(rid,["REPORTE"])
    view=view or choices[0]
    if view not in choices:raise HTTPException(422,"Vista inválida")
    shops=STORES if shop=="TODAS" else [shop]
    period=f"{a:%d/%m/%Y} AL {b:%d/%m/%Y}"
    month=MONTHS[a.month-1];y=a.year;py=y-1
    def v(label,t="",d=days):return val(rid+"|"+label+"|"+t+"|"+start,d)
    tables=[]
    if rid=="posicionamiento":
        h=["SUBCAT2","TIENDA","POS","MTA TDA","MTA TDA (MILES)","VTA PZS","% TDA","VTA $","% CUMP","% PART","EX","S7","DDI S7"]
        for cat in SUBS:
            items=sorted([(t,v(cat,t)) for t in shops],key=lambda z:-z[1][1])
            total=sum(x[1] for _,x in items);meta=sum(x[4] for _,x in items);ps=sum(x[0] for _,x in items);ex=sum(x[5] for _,x in items);s=sum(x[6] for _,x in items)
            rows=[row([cat if i==1 else "",t,i,m,meta/1000,p,div(m,meta),sales,div(sales,m),div(sales,total),e,z,div(e,z)]) for i,(t,(p,sales,po,old,m,e,z,u,uo)) in enumerate(items,1)]
            rows.append(row(["Total "+cat,"",None,meta,meta/1000,ps,1,total,div(total,meta),1,ex,s,div(ex,s)],"total"))
            tables.append(table("POSICIONAMIENTO POR SUBCATEGORIA "+month,h,rows,["t","t","n","$","n","n","%","$","%","%","n","n","d"],"light",yellow=(4,)))
    elif rid in ("lenceria_semanal","calcetas"):
        h=["#","TIENDA","VTA "+str(py)[-2:],"META","REAL "+str(y)[-2:],f"{str(py)[-2:]} VS {str(y)[-2:]}",f"{str(y)[-2:]} VS META",f"{str(py)[-2:]} VS {str(y)[-2:]}",f"{str(y)[-2:]} VS META","REG","%","VAR","EX","SUG7","DDI"]
        items=sorted([(t,v(rid,t)) for t in shops],key=lambda z:-z[1][1])
        total=sum(x[1] for _,x in items);meta=sum(x[4] for _,x in items);old=sum(x[3] for _,x in items);ex=sum(x[5] for _,x in items);s=sum(x[6] for _,x in items)
        rows=[row([i,t,o,m,sales,sales-o,sales-m,div(sales,o)-1,div(sales,m)-1,div(m,meta),div(sales,total),div(div(sales,total),div(m,meta))-1,e,z,div(e,z)]) for i,(t,(p,sales,po,o,m,e,z,u,uo)) in enumerate(items,1)]
        rows.append(row([None,"TOTAL",old,meta,total,total-old,total-meta,div(total,old)-1,div(total,meta)-1,1,1,0,ex,s,div(ex,s)],"total"))
        bands=[("META DEL "+period,2),("VENTA",7),("PARTICIPACIÓN",3),("EXISTENCIA",3)]
        tables.append(table(REPORTS[rid].upper()+" · "+month+" VTA",h,rows,["n","t","$","$","$","$","$","%","%","%","%","%","n","n","d"],"light",bands))
    elif rid in ("ropa_mensual","lenceria_mensual"):
        cats=ROPA if rid=="ropa_mensual" else LENC
        from reportes_comerciales_mensual_demo import dataset,aggregate
        monthly=dataset(rid,start,end,shop)
        bycat=aggregate(monthly,(1,2));byshop=aggregate(monthly,(0,));bydetail=aggregate(monthly,(0,1,2))
        if view=="RESUMEN POR SECCIÓN":
            h=["TOP","SECCION","SUBCATEGORIA",f"MOD {py}",f"MOD {y}","% CREC",f"VENTA PZ {py}",f"VENTA PZ {y}","% CREC PZA",f"VENTA $ {py}",f"VENTA $ {y}","% CREC $",f"UTILIDAD {py}",f"UTILIDAD {y}","% 80/20"]
            for sec,cs in cats.items():
                data=sorted([(c,bycat[(sec,c)]) for c in cs.split("|")],key=lambda z:-z[1][1]);total=sum(x[1] for _,x in data);rows=[]
                for i,(cat,(p,sales,po,old,m,e,z,u,uo)) in enumerate(data,1):
                    mo=max(1,po//35);mn=max(1,p//35)
                    rows.append(row([i,sec,cat,mo,mn,div(mn,mo)-1,po,p,div(p,po)-1,old,sales,div(sales,old)-1,uo,u,div(sales,total)]))
                nums=[r[0] for r in rows];mo,mn,po,p,old,sales,uo,u=sumcols(nums,[3,4,6,7,9,10,12,13])
                rows.append(row([None,"TOTAL "+sec,"",mo,mn,div(mn,mo)-1,po,p,div(p,po)-1,old,sales,div(sales,old)-1,uo,u,1],"total"))
                tables.append(table("VENTA DEL "+period+" · "+sec,h,rows,["n","t","t","n","n","%","n","n","%","$","$","%","$","$","%"],yellow=(12,13)))
        elif view=="VENTA POR TIENDA":
            h=["TOP","TIENDA",f"VENTA PZ {py}",f"VENTA PZ {y}","% VS AÑO ANT.","DIF. PZ",f"VENTA $ {py}",f"VENTA $ {y}","% VS AÑO ANT.","DIF. $",f"VENTA COSTO {py}",f"VENTA COSTO {y}","% VAR",f"UTILIDAD {py}",f"UTILIDAD {y}","% 80/20"]
            data=sorted([(t,byshop[(t,)]) for t in shops],key=lambda z:-z[1][1]);tot=sum(x[1] for _,x in data)
            rows=[row([i,t,po,p,div(p,po)-1,p-po,old,sales,div(sales,old)-1,sales-old,old-uo,sales-u,div(sales-u,old-uo)-1,uo,u,div(sales,tot)]) for i,(t,(p,sales,po,old,m,e,z,u,uo)) in enumerate(data,1)]
            tables.append(table("VENTA DEL "+period+" · TIENDAS",h,rows,["n","t","n","n","%","n","$","$","%","$","$","$","%","$","$","%"],yellow=(13,14)))
        else:
            h=["SECCION","SUBCATEGORIA"]+["$","PZ","$","PZ","% $","% PZ"]*len(shops)
            bands=[("CLASIFICACIÓN",2)]+[(t,6) for t in shops]
            for sec,cs in cats.items():
                rows=[]
                for c in cs.split("|"):
                    vals=[sec,c]
                    for t in shops:
                        p,sales,po,old,*_=bydetail[(t,sec,c)];vals.extend([old,po,sales,p,div(sales,old)-1,div(p,po)-1])
                    rows.append(row(vals))
                tables.append(table("VENTA POR TIENDA · "+sec,h,rows,["t","t"]+["$","n","$","n","%","%"]*len(shops),bands=bands))
    elif rid=="disney":
        from reportes_comerciales_especiales_demo import dataset
        months,source=dataset(rid,end,shop,view)
        if view=="DISNEY RANK":
            h=[];bands=[];data=[];kinds=[]
            for idx,mon in enumerate(months):
                bands.append((mon,4 if idx==0 else 5));h+=["RANK","TDA","VENTA EN $","VENTA PZ"] if idx==0 else ["RANK","VAR","TDA","VENTA EN $","VENTA PZ"];kinds+=["n","t","$","n"] if idx==0 else ["n","n","t","$","n"]
                data.append(sorted([(t,xs[idx]) for t,xs,*_ in source],key=lambda z:(-z[1][1],z[0])))
            rows=[]
            for i in range(len(shops)):
                vals=[]
                for j,d in enumerate(data):
                    t,x=d[i];vals.extend([i+1,t,x[1],x[0]] if j==0 else [i+1,next(k+1 for k,z in enumerate(data[j-1]) if z[0]==t)-(i+1),t,x[1],x[0]])
                rows.append(row(vals))
            vals=[]
            for j,d in enumerate(data):
                vals.extend([None,"TOTAL",sum(x[1] for _,x in d),sum(x[0] for _,x in d)] if j==0 else [None,None,"TOTAL",sum(x[1] for _,x in d),sum(x[0] for _,x in d)])
            rows.append(row(vals,"total"));tables.append(table("LICENCIAS ROPA · DISNEY RANK",h,rows,kinds,"black",bands))
        else:
            h=["RANK","TIENDA"]+["VENTA EN $","VENTA PZ"]*(len(months)+1);bands=[("",2)]+[(m,2) for m in months]+[("VENTA TOTAL",2)]
            data=[]
            for t,xs,sales,p,*_ in source:data.append((t,xs,sales,p))
            rows=[row([i,t]+[z for x in xs for z in (x[1],x[0])]+[sales,p]) for i,(t,xs,sales,p) in enumerate(sorted(data,key=lambda x:-x[2]),1)]
            rows.append(row([None,"TOTAL"]+[sum(r[0][i] for r in rows) for i in range(2,len(h))],"total"));tables.append(table("LICENCIAS ROPA · DISNEY AÑO COMPLETO",h,rows,["n","t"]+["$","n"]*(len(months)+1),"black",bands))
    elif rid=="basicos":
        from reportes_comerciales_especiales_demo import dataset
        months,data=dataset(rid,end,shop,view);h=["RANK","TIENDA"]+["VENTA EN $","VENTA PZ"]*(len(months)+1)+["EX TOTAL","SUG 7","DDI"]
        bands=[("",2)]+[(m,2) for m in months]+[("VENTA TOTAL",2),("EXISTENCIA",3)]
        rows=[row([i,t]+[n for x in xs for n in (x[1],x[0])]+[sales,p,e,z,div(e,z)]) for i,(t,xs,sales,p,e,z) in enumerate(sorted(data,key=lambda x:-x[2]),1)]
        totals=[sum(r[0][i] for r in rows) for i in range(2,len(h)-1)]
        rows.append(row([None,"TOTAL"]+totals+[div(totals[-2],totals[-1])],"total"))
        tables.append(table(view,h,rows,["n","t"]+["$","n"]*(len(months)+1)+["n","n","d"],"black",bands,tuple(range(len(h)-3,len(h)))))
    elif rid=="levis":
        for metric in ("INVENTARIO FINAL","VENTA"):
            h=[metric,"SECCIÓN","SUB",month,"COSTO INVENTARIO" if metric=="INVENTARIO FINAL" else ""]
            rows=[];totals={}
            for sec,cs in LEVIS.items():
                vals=[]
                for c in cs.split("|"):
                    p,sales,po,old,m,e,z,u,uo=map(sum,zip(*(v(sec+c,t) for t in shops)));vals.append((c,e,e*155) if metric=="INVENTARIO FINAL" else (c,sales,None))
                if view=="DETALLE":
                    rows.extend(row(["",sec,c,n,k]) for c,n,k in vals)
                tot=sum(x[1] for x in vals);cost=sum(x[2] or 0 for x in vals) if metric=="INVENTARIO FINAL" else None
                totals[sec]=(tot,cost);rows.append(row([("TOTAL " if view=="DETALLE" else "")+sec,"","",tot,cost],"total" if view=="DETALLE" else ""))
                if sec in ("DAMA PARTE BAJA","CABALLERO PARTE BAJA"):
                    label=sec.split()[0];xs=[x for g,x in totals.items() if g.startswith(label+" ")]
                    rows.append(row(["TOTAL "+label,"","",sum(x[0] for x in xs),sum(x[1] or 0 for x in xs) if cost is not None else None],"total"))
            for label,xs in [("TOTAL ROPA",[x for g,x in totals.items() if g!="ACCESORIOS"]),("TOTAL ACCESORIOS",[totals["ACCESORIOS"]]),("TOTAL GENERAL",list(totals.values()))]:
                rows.append(row([label,"","",sum(x[0] for x in xs),sum(x[1] or 0 for x in xs) if metric=="INVENTARIO FINAL" else None],"total"))
            tables.append(table(metric+" · "+month,h,rows,["t","t","t","n" if metric=="INVENTARIO FINAL" else "$","$"],"slate"))
    else:
        from reportes_comerciales_finales_demo import GROUPS,SCENARIOS,daily,projection
        groups=GROUPS;y=b.year;py=y-1
        if view=="RESUMEN":
            h=["GRUPO RLN",f"Venta {y-2} Acum total mes",f"Venta {py} Acum total mes",f"PPTO {y}",f"Venta Día {y-2}",f"Venta Día {py}",f"Venta Día {y}",f"var % {y-2} vs {y}",f"var % {py} vs {y}","Alcance PPTO","Proy",f"Proy vs {py} %","Proy vs PPTO %"]
            bands=[("",1),("VENTA ACUMULADA",2),("META",1),("VENTA AL DÍA QUE VAMOS",6),("PROYECCIÓN",3)]
            source=projection(end,shop)
            for i,title in enumerate(SCENARIOS):
                data={g:[*x[:6],x[6][i]] for g,x in source.items()}
                def rr(g,x,kind=""):
                    c,d,e,f,g0,h0,m=x
                    return row([g,c,d,e,f,g0,h0,div(h0,f)-1,div(h0,g0)-1,div(h0,e),m,div(m,d)-1,div(m,e)-1],kind)
                rows=[rr(g,data[g]) for g in groups[:3]]
                rows.append(rr("Subtotal ROPA:",[sum(data[g][j] for g in groups[:3]) for j in range(7)],"total"))
                rows.extend(rr(g,data[g]) for g in groups[3:])
                rows.append(rr("TOTAL CC:",[sum(data[g][j] for g in groups) for j in range(7)],"total"))
                tables.append(table(title,h,rows,["t","$","$","$","$","$","$","%","%","%","$","%","%"],bands=bands,yellow=(10,11,12)))
        else:
            h=["DÍA","Total Pzas","Total $","DÍA","Total Pzas","Total $","DÍA","Total Pzas","Total $","% VAR","% PART"]
            bands=[(str(y-2),3),(str(py),3),(str(y),5)]
            for g,records in daily(end,shop).items():
                rows=[];total_sales=sum(r[6] or 0 for r in records)
                for d,p24,v24,p25,v25,p26,v26,m in records:
                    rows.append(row([d,p24,v24,d,p25,v25,d,p26,v26,div(v26,v25)-1 if v26 is not None else None,div(v26,total_sales) if v26 is not None else None]))
                tables.append(table("PROYECCIÓN DIARIA · "+g,h,rows,["n","n","$","n","n","$","n","n","$","%","%"],bands=bands))
    return tables,view,period

def fmt(v,f):
    if v is None:return ""
    if f=="t":return str(v)
    if f=="%":return f"{v:.2%}"
    if f=="$":return ("-" if v<0 else "")+f"${abs(v):,.0f}"
    if f=="d":return f"{v:,.1f}"
    return f"{v:,.0f}"
def render_table(t):
    h=t["headers"];out=[f'<section class="sheet {t["theme"]}"><h2>{escape(t["title"])}</h2><div class="scroll"><table>']
    out.append("<thead>")
    if t["bands"]:out.append("<tr class=band>"+"".join(f'<th colspan="{n}">{escape(s)}</th>' for s,n in t["bands"])+"</tr>")
    out.append("<tr>"+"".join(f'<th class="{"yellow" if i in t["yellow"] else ""}">{escape(s)}</th>' for i,s in enumerate(h))+"</tr></thead><tbody>")
    for vals,kind in t["rows"]:
        cells=[]
        for v,f in zip(vals,t["fmt"]):
            cls=("num" if f!="t" else "label")+(" neg" if isinstance(v,(int,float)) and v<0 else "")
            cells.append(f'<td class="{cls}">{escape(fmt(v,f))}</td>')
        out.append(f'<tr class="{kind}">'+''.join(cells)+'</tr>')
    return "".join(out)+"</tbody></table></div></section>"

CSS="""*{box-sizing:border-box}[hidden]{display:none!important}main,.sheet,.scroll{min-width:0}nav,.views,.scroll{overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch}input[type=date]{min-width:0}textarea{max-width:100%}body{margin:0;font:14px Arial,sans-serif;background:#e9edf3;color:#111}header{background:#19365c;color:white;padding:12px 20px;display:flex;justify-content:space-between;align-items:center}header strong{font-size:20px}header small{display:block}main{max-width:1700px;margin:auto;padding:12px}nav,.views{display:flex;gap:5px;overflow:auto;padding:7px 0;white-space:nowrap}a,button,select,input{font:inherit}nav a,.views a,.btn,button{display:inline-block;text-decoration:none;border:1px solid #bcc7d5;background:white;padding:8px 11px;color:#19365c;border-radius:4px;white-space:nowrap}nav a.active,.views a.active,button{background:#002060;color:white}form{display:flex;gap:8px;flex-wrap:wrap;align-items:end;background:white;padding:10px;border:1px solid #c4cbd7}label{display:grid;gap:4px;font-size:11px;font-weight:bold}select,input{padding:7px;border:1px solid #aeb9c8;background:white;max-width:100%}.notice{color:#705212;background:#fff5d4;border:1px solid #d7bd72;padding:8px;margin:8px 0;font-size:12px}.sheet{margin:12px 0 18px;background:#fff;border:1px solid #bdc5d1}.sheet h2{margin:0;background:#002060;color:white;font-size:15px;text-align:center;padding:8px 5px}.sheet.light h2{background:#fff;color:black;font-weight:700}.sheet.black h2{background:#222;color:white}.sheet.slate h2{background:#44546a;color:white}.scroll{overflow:auto;max-height:70vh}table{border-collapse:collapse;width:max-content;min-width:100%;font-size:12px;background:white}th,td{border:1px solid #555;padding:5px 7px;white-space:nowrap}th{background:#002060;color:white;text-align:center;white-space:normal;min-width:70px;font-weight:bold}thead{position:sticky;top:0;z-index:2}.light th{background:#b4c6e7;color:black}.black th{background:#222;color:white}.slate th{background:#44546a;color:white}th.yellow{background:#ffff00;color:black}.band th{border-bottom:1px solid #333;padding:6px}.num{text-align:right;font-variant-numeric:tabular-nums}.label{text-align:left}.neg{color:#c00000}.total td{background:#fff2cc;font-weight:bold;border-top:2px solid #333}.black .total td{background:#e5e5e5}.slate .total td{background:#d6dce5}.actions{display:flex;gap:7px;margin:10px 0;flex-wrap:wrap}h1{margin:9px 0;font-size:20px}.meta{color:#566476;font-size:12px}.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:8px}.tiles a{background:white;border:1px solid #ccd3df;padding:15px;text-decoration:none;color:#002060;font-weight:bold}.foot{font-size:12px;color:#566476;padding:12px}@media(max-width:600px){main{padding:7px}header{padding:10px}header strong{font-size:17px}table{font-size:10px}th,td{padding:4px 5px}th{min-width:57px}.sheet h2{font-size:12px}form label{flex:1 1 40%;min-width:0}form label select,form label input{width:100%;min-width:0}.actions .btn{white-space:normal;text-align:center;flex:1 1 40%}.sheet h2{overflow-wrap:anywhere}.scroll{max-width:100%}h1{font-size:18px}}"""
def page(rid="",start="2026-11-01",end="2026-11-30",shop="TODAS",view="",family="TODAS"):
    from reportes_comerciales_controles_demo import selector,SCRIPT
    from reportes_comerciales_diseno_demo import marker,SCRIPT as DESIGN_SCRIPT
    params=dict(inicio=start,fin=end,tienda=shop)
    def url(id,**extra):return "/vista/"+id+"?"+urlencode({**params,**extra})
    def opt(items,current):return "".join(f'<option value="{escape(x,quote=True)}" {"selected" if x==current else ""}>{escape(x)}</option>' for x in items)
    home="/?"+urlencode({**params,"familia":family})
    monthly=("ropa_mensual","lenceria_mensual")
    nav=f'<a href="{escape(home,quote=True)}">Inicio</a><a href="/administracion">Administración</a>'
    for k,n in REPORTS.items():
        if k=="lenceria_mensual":continue
        target=rid if k=="ropa_mensual" and rid in monthly else k
        label="INFO VERO" if k=="ropa_mensual" else n
        active=rid in monthly if k=="ropa_mensual" else k==rid
        nav+=f'<a class="{"active" if active else ""}" href="{escape(url(target),quote=True)}">{escape(label)}</a>'
    head='<!doctype html><html lang=es><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Reportes Comerciales</title><style>'+CSS+'</style><header><div><strong>PRICE SHOES</strong><small>Operaciones Ropa · Reportes Comerciales</small></div><small>LABORATORIO</small></header><main><div class=notice><b>Demostración de estructura Excel:</b> cifras sintéticas, no oficiales. Sin datos privados ni acceso a producción.</div><nav>'+nav+'</nav>'
    if not rid:
        SCRIPT+=marker("ejecutivo","REPORTE")+DESIGN_SCRIPT
        from reportes_comerciales_ejecutivo_demo import html
        return HTMLResponse(head+html(start,end,shop,family)+SCRIPT+'</main></html>',headers={"Cache-Control":"no-store"})

    tables,view,period=build(rid,start,end,shop,view)
    SCRIPT+=marker(rid,view)+DESIGN_SCRIPT
    tabs='<div class=views>'+''.join(f'<a class="{"active" if x==view else ""}" href="{escape(url(rid,vista=x),quote=True)}">{escape(x)}</a>' for x in VIEWS.get(rid,["REPORTE"]))+'</div>'
    qs=escape(urlencode({**params,"vista":view}),quote=True)
    controls=selector(start,end,cutoff=rid in ("disney","basicos","proyecciones"))
    form=f'<form action="/vista/{rid}"><input type=hidden name=vista value="{escape(view,quote=True)}">{controls}<label>Desde<input type=date name=inicio value="{escape(start)}" required></label><label>Hasta<input type=date name=fin value="{escape(end)}" required></label><label>Tienda<select name=tienda>{opt(["TODAS"]+STORES,shop)}</select></label><button>Consultar</button></form>'
    actions=f'<div class=actions><a class=btn href="/vista/{rid}/archivo?{qs}&formato=xlsx">Descargar Excel de muestra</a><a class=btn href="/vista/{rid}/archivo?{qs}&formato=pdf">Descargar PDF de muestra</a></div>'
    if rid=="posicionamiento":
        from reportes_comerciales_posicionamiento_salida import html,periodo
        actions=actions.replace("</div>",f'<a class="btn" href="/vista/{rid}/archivo?{qs}&formato=png">Descargar imagen de porcentajes (PNG)</a></div>')
        return HTMLResponse(head+f'<h1>Posicionamiento</h1>'+tabs+form+actions+f'<div class=meta>{escape(periodo(start,end))} · {escape(shop)} · Datos ficticios</div>'+html(tables,start,end,shop,fmt)+SCRIPT+'</main></html>')
    if rid in ("lenceria_semanal","calcetas"):
        from reportes_comerciales_semanal_salida import html
        from reportes_comerciales_posicionamiento_salida import periodo as etiqueta_periodo
        actions=actions.replace("</div>",f'<a class="btn" href="/vista/{rid}/archivo?{qs}&formato=png">Descargar imagen de porcentajes (PNG)</a></div>')
        return HTMLResponse(head+f'<h1>{escape(REPORTS[rid])}</h1>'+tabs+form+actions+f'<div class=meta>{escape(etiqueta_periodo(start,end))} · {escape(shop)} · Datos ficticios</div>'+html(tables[0],start,end)+''.join(render_table(t) for t in tables)+SCRIPT+'</main></html>')
    if rid in monthly:
        monthly_tabs='<div class=views aria-label="INFO VERO">'+''.join(f'<a class="{"active" if k==rid else ""}" href="{escape(url(k,vista=view),quote=True)}">{escape(REPORTS[k])}</a>' for k in monthly)+'</div>'
        tabs=monthly_tabs+tabs
        from reportes_comerciales_mensual_demo import dataset,html
        from reportes_comerciales_posicionamiento_salida import periodo as etiqueta_periodo
        actions=actions.replace("</div>",f'<a class="btn" href="/vista/{rid}/archivo?{qs}&formato=png">Descargar resumen (PNG)</a></div>')
        return HTMLResponse(head+'<h1>INFO VERO</h1>'+tabs+form+actions+f'<div class=meta>{escape(etiqueta_periodo(start,end))} · {escape(shop)} · Datos ficticios</div>'+html(dataset(rid,start,end,shop),start,end)+''.join(render_table(t) for t in tables)+SCRIPT+'</main></html>')
    if rid in ("disney","basicos"):
        from reportes_comerciales_especiales_demo import html,label
        actions=actions.replace("</div>",f'<a class="btn" href="/vista/{rid}/archivo?{qs}&formato=png">Descargar resumen (PNG)</a></div>')
        return HTMLResponse(head+f'<h1>{escape(REPORTS[rid])}</h1>'+tabs+form+actions+f'<div class=meta>{escape(label(rid,end))} · {escape(shop)} · Datos ficticios</div>'+html(rid,end,shop,view)+''.join(render_table(t) for t in tables)+SCRIPT+'</main></html>')
    if rid in ("levis","proyecciones"):
        from reportes_comerciales_finales_demo import summary,html,label
        tag=label(rid,start,end)
        actions=actions.replace("</div>",f'<a class="btn" href="/vista/{rid}/archivo?{qs}&formato=png">Descargar resumen (PNG)</a></div>')
        return HTMLResponse(head+f'<h1>{escape(REPORTS[rid])}</h1>'+tabs+form+actions+f'<div class=meta>{escape(tag)} · {escape(shop)} · Datos ficticios</div>'+html(summary(rid,tables,start,end,shop),tag)+''.join(render_table(t) for t in tables)+SCRIPT+'</main></html>')
    return HTMLResponse(head+f'<h1>{escape(REPORTS[rid])}</h1>'+tabs+form+actions+f'<div class=meta>{period} · {escape(shop)} · Datos ficticios</div>'+''.join(render_table(t) for t in tables)+'<div class=foot>Adaptación web de los bloques originales; fórmulas, gráficas e información privada no incluidas.</div>'+SCRIPT+'</main></html>')

def download(rid,start,end,shop,view,formato):
    tables,view,period=build(rid,start,end,shop,view)
    if rid=="posicionamiento":
        from reportes_comerciales_posicionamiento_salida import excel,pdf,imagen,filename
        if formato=="xlsx":data=excel(tables,start,end,shop);mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        elif formato=="pdf":data=pdf(tables,start,end,shop,fmt);mime="application/pdf"
        elif formato=="png":data=imagen(tables,start,end,shop);mime="image/png"
        else:raise HTTPException(422,"Formato inválido")
        return Response(data,media_type=mime,headers={"Content-Disposition":f'attachment; filename="{filename(start,end,formato,formato=="png")}"',"Cache-Control":"no-store"})
    if rid in ("lenceria_semanal","calcetas") and formato=="pdf":
        from reportes_comerciales_semanal_salida import pdf
        return Response(pdf(tables[0],start,end,shop,REPORTS[rid],fmt),media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="DEMO_{rid}_{start}_al_{end}.pdf"',"Cache-Control":"no-store"})
    if rid in ("lenceria_semanal","calcetas") and formato=="png":
        from reportes_comerciales_semanal_salida import imagen
        return Response(imagen(tables[0],start,end,shop,REPORTS[rid]),media_type="image/png",headers={"Content-Disposition":f'attachment; filename="DEMO_alcance_{rid}_{start}_al_{end}.png"',"Cache-Control":"no-store"})
    if rid in ("ropa_mensual","lenceria_mensual") and formato=="png":
        from reportes_comerciales_mensual_demo import dataset,imagen
        return Response(imagen(dataset(rid,start,end,shop),start,end,shop,REPORTS[rid]),media_type="image/png",headers={"Content-Disposition":f'attachment; filename="DEMO_resumen_{rid}_{start}_al_{end}.png"',"Cache-Control":"no-store"})
    if rid in ("disney","basicos") and formato=="png":
        from reportes_comerciales_especiales_demo import imagen,bounds
        inicio_acum,_=bounds(rid,end)
        suffix=f"_{VIEWS[rid].index(view)+1:02d}"
        return Response(imagen(rid,end,shop,view,REPORTS[rid]),media_type="image/png",headers={"Content-Disposition":f'attachment; filename="DEMO_resumen_{rid}{suffix}_{inicio_acum}_al_{end}.png"',"Cache-Control":"no-store"})
    if rid in ("levis","proyecciones") and formato=="png":
        from reportes_comerciales_finales_demo import summary,imagen,label
        actual_start=date.fromisoformat(end).replace(day=1).isoformat() if rid=="proyecciones" else start
        return Response(imagen(summary(rid,tables,start,end,shop),label(rid,start,end),shop,REPORTS[rid]),media_type="image/png",headers={"Content-Disposition":f'attachment; filename="DEMO_resumen_{rid}_{actual_start}_al_{end}.png"',"Cache-Control":"no-store"})
    if formato not in ("xlsx","pdf"):raise HTTPException(422,"Formato inválido")
    wb=Workbook();wb.remove(wb.active)
    if rid in ("levis","proyecciones"):
        from reportes_comerciales_finales_demo import summary,summary_sheet,label
        period=label(rid,start,end)
        summary_sheet(wb,summary(rid,tables,start,end,shop),period,shop,REPORTS[rid])
    if rid in ("disney","basicos"):
        from reportes_comerciales_especiales_demo import summary_sheet,label,bounds
        summary_sheet(wb,rid,end,shop,view,REPORTS[rid])
        period=label(rid,end)
        if formato=="pdf":
            chunks=[]
            for t in tables:
                # Conservar todos los meses, agrupados en bloques legibles.
                groups=[];offset=0
                for name,n in t["bands"]:
                    groups.append((name,list(range(offset,offset+n))));offset+=n
                fixed=groups[:1] if not groups[0][0] else []
                tail=groups[1:] if fixed else groups
                for i in range(0,len(tail),3):
                    selected=fixed+tail[i:i+3]
                    cols=[j for _,js in selected for j in js]
                    chunks.append(dict(t,title=t["title"]+" · "+str(i//3+1),headers=[t["headers"][j] for j in cols],fmt=[t["fmt"][j] for j in cols],rows=[([r[j] for j in cols],k) for r,k in t["rows"]],bands=[(name,len(js)) for name,js in selected],yellow=tuple(k for k,j in enumerate(cols) if j in t["yellow"])))
            tables=chunks
    if rid in ("ropa_mensual","lenceria_mensual"):
        from reportes_comerciales_mensual_demo import dataset,summary_sheet
        summary_sheet(wb,dataset(rid,start,end,shop),start,end,shop,REPORTS[rid])
        if formato=="pdf" and view=="DETALLE TIENDA / SUBCATEGORÍA":
            # Mantener el detalle completo pero dividir las columnas en grupos de 3 tiendas para lectura.
            chunks=[]
            for t in tables:
                for i in range(0,len(t["bands"])-1,3):
                    selected=[0,1]+list(range(2+6*i,min(len(t["headers"]),2+6*(i+3))))
                    chunks.append(dict(t,title=t["title"]+" · "+" / ".join(x[0] for x in t["bands"][i+1:i+4]),headers=[t["headers"][j] for j in selected],fmt=[t["fmt"][j] for j in selected],rows=[([r[j] for j in selected],k) for r,k in t["rows"]],bands=[t["bands"][0]]+t["bands"][i+1:i+4]))
            tables=chunks
    for idx,t in enumerate(tables,1):
        ws=wb.create_sheet(f"Bloque {idx}");n=len(t["headers"]);theme=t["theme"];bg={"blue":"002060","black":"222222","light":"B4C6E7","slate":"44546A"}[theme]
        ws.append([t["title"]+" · DATOS FICTICIOS"]);ws.merge_cells(start_row=1,start_column=1,end_row=1,end_column=n)
        if rid in ("lenceria_semanal","calcetas"):
            from reportes_comerciales_posicionamiento_salida import periodo as etiqueta_periodo
            ws.append([etiqueta_periodo(start,end)+" · "+shop])
        else:ws.append([period+" · "+shop])
        ws.merge_cells(start_row=2,start_column=1,end_row=2,end_column=n)
        ws["A1"].font=Font(bold=True,color="FFFFFF");ws["A1"].fill=PatternFill("solid",fgColor="002060")
        if rid in ("lenceria_semanal","calcetas"):
            from reportes_comerciales_semanal_salida import indicadores
            total=t["rows"][-1][0]
            metrics=[(total[4],'"$"#,##0'),(total[3],'"$"#,##0'),(total[4]/total[3] if total[3] else None,"0%"),((total[4]-total[2])/total[2] if total[2] else None,"0%")]
            for i,((label,_),(value,number_format)) in enumerate(zip(indicadores(t),metrics)):
                left=1+i*3;right=left+2 if i<3 else n
                for rr in (3,4):ws.merge_cells(start_row=rr,start_column=left,end_row=rr,end_column=right)
                cc=ws.cell(3,left,label);cc.fill=PatternFill("solid",fgColor="B4C6E7");cc.font=Font(bold=True);cc.alignment=Alignment(horizontal="center")
                cc=ws.cell(4,left,value);cc.number_format=number_format;cc.font=Font(size=15,bold=True,color="19365C");cc.alignment=Alignment(horizontal="center")
            ws.row_dimensions[4].height=24
        if t["bands"]:
            line=ws.max_row+1;col=1
            for label,count in t["bands"]:
                ws.cell(line,col,label)
                if count>1:ws.merge_cells(start_row=line,start_column=col,end_row=line,end_column=col+count-1)
                col+=count
        ws.append(t["headers"]);header=ws.max_row
        for c in ws[header]:
            yellow=c.column-1 in t["yellow"];c.fill=PatternFill("solid",fgColor="FFFF00" if yellow else bg);c.font=Font(bold=True,color="000000" if yellow or theme=="light" else "FFFFFF");c.alignment=Alignment(wrap_text=True,horizontal="center")
        ws.row_dimensions[header].height=30
        for vals,kind in t["rows"]:
            ws.append(vals)
            for c,f in zip(ws[ws.max_row],t["fmt"]):
                c.border=Border(bottom=Side(style="thin",color="888888"),left=Side(style="thin",color="BBBBBB"))
                c.font=Font(bold=kind=="total",color="C00000" if isinstance(c.value,(int,float)) and c.value<0 else "000000")
                if kind=="total":c.fill=PatternFill("solid",fgColor="FFF2CC")
                if rid in ("lenceria_semanal","calcetas") and c.column in (8,9,12) and isinstance(c.value,(int,float)):c.fill=PatternFill("solid",fgColor="A9D9AD" if c.value>=0 else "F8C5BC")
                c.number_format={"%":"0.00%","$":'"$"#,##0;[Red]-"$"#,##0',"n":"#,##0","d":"#,##0.0"}.get(f,"General")
        for i,f in enumerate(t["fmt"],1):ws.column_dimensions[get_column_letter(i)].width=29 if f=="t" else 15
        ws.print_area=f"A1:{get_column_letter(n)}{ws.max_row}";ws.print_title_rows=f"1:{header}";ws.freeze_panes=f"A{header+1}"
        ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
    names=wb.sheetnames;buf=BytesIO();wb.save(buf);wb.close();data=buf.getvalue()
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if formato=="pdf":
        try:data=renderizar(data,names);mime="application/pdf"
        except Exception:raise HTTPException(503,"Conversor PDF no disponible para esta vista")
    file_start=date.fromisoformat(end).replace(day=1).isoformat() if rid=="proyecciones" else start
    suffix=f"_{VIEWS[rid].index(view)+1:02d}" if rid in ("levis","proyecciones") else ""
    if rid in ("disney","basicos"):
        from reportes_comerciales_especiales_demo import bounds
        file_start,_=bounds(rid,end);suffix=f"_{VIEWS[rid].index(view)+1:02d}"
    return Response(data,media_type=mime,headers={"Content-Disposition":f'attachment; filename="DEMO_{rid}{suffix}_{file_start}_al_{end}.{formato}"'})

def install(app):
    from reportes_comerciales_admin_demo import install as install_admin
    install_admin(app)
    from reportes_comerciales_diseno_demo import install as install_diseno
    install_diseno(app)
    from reportes_comerciales_ejecutivo_demo import install as install_ejecutivo
    install_ejecutivo(app)
    @app.get("/vista/{rid}",response_class=HTMLResponse)
    def vista(rid:str,inicio:str="2026-11-01",fin:str="2026-11-30",tienda:str="TODAS",vista:str=""):
        return page(rid,inicio,fin,tienda,vista)
    @app.get("/vista/{rid}/archivo")
    def archivo(rid:str,inicio:str="2026-11-01",fin:str="2026-11-30",tienda:str="TODAS",vista:str="",formato:str="xlsx"):
        return download(rid,inicio,fin,tienda,vista,formato)
def selftest():
    for rid in REPORTS:
        for view in VIEWS.get(rid,["REPORTE"]):
            tables,_,_=build(rid,"2026-11-01","2026-11-30","TODAS",view)
            assert tables
            for t in tables:
                assert len(t["headers"])==len(t["fmt"])
                assert all(len(r)==len(t["headers"]) for r,k in t["rows"]), (rid,view,t["title"])
                if t["bands"]:assert sum(n for _,n in t["bands"])==len(t["headers"])
            assert page(rid,view=view).status_code==200
    assert download("lenceria_semanal","2026-11-01","2026-11-30","TODAS","","xlsx").body.startswith(b"PK")
    from openpyxl import load_workbook
    for rid in ("lenceria_semanal","calcetas"):
        data=download(rid,"2026-11-01","2026-11-30","TODAS","","xlsx").body
        book=load_workbook(BytesIO(data));assert book.active["A3"].value=="Venta neta" and book.active["D3"].value=="Meta";book.close()
        assert download(rid,"2026-11-01","2026-11-30","TODAS","","pdf").body.startswith(b"%PDF-")
    from reportes_comerciales_semanal_salida import selftest as test_semanal
    test_semanal()
    from reportes_comerciales_mensual_demo import selftest as test_mensual,dataset,summary
    test_mensual()
    for rid in ("ropa_mensual","lenceria_mensual"):
        d=summary(dataset(rid,"2026-11-01","2026-11-30","TODAS"))["total"]
        ts,_,_=build(rid,"2026-11-01","2026-11-30","TODAS","RESUMEN POR SECCIÓN")
        assert sum(t["rows"][-1][0][10] for t in ts)==d[1]
        ts,_,_=build(rid,"2026-11-01","2026-11-30","TODAS","VENTA POR TIENDA")
        assert sum(r[7] for r,k in ts[0]["rows"] if k!="total")==d[1]
        book=load_workbook(BytesIO(download(rid,"2026-11-01","2026-11-30","TODAS","","xlsx").body));assert book.sheetnames[0]=="Resumen ejecutivo";book.close()
    from reportes_comerciales_especiales_demo import selftest as test_especiales,summary
    test_especiales()
    for rid in ("disney","basicos"):
        vv=VIEWS[rid][-1]
        s=summary(rid,"2026-11-22","TODAS",vv)
        ts,_,_=build(rid,"2026-11-01","2026-11-22","TODAS",vv)
        assert ts[0]["rows"][-1][0][-2 if rid=="disney" else -5]==s["total"]
        book=load_workbook(BytesIO(download(rid,"2026-11-01","2026-11-22","TODAS",vv,"xlsx").body));assert book.sheetnames[0]=="Resumen ejecutivo";book.close()
    from reportes_comerciales_finales_demo import summary as final_summary
    from PIL import Image
    for rid in ("levis","proyecciones"):
        for vv in VIEWS[rid]:
            ts,_,_=build(rid,"2026-11-01","2026-11-22","TODAS",vv)
            s=final_summary(rid,ts,"2026-11-01","2026-11-22","TODAS")
            Image.open(BytesIO(download(rid,"2026-11-01","2026-11-22","TODAS",vv,"png").body)).verify()
            book=load_workbook(BytesIO(download(rid,"2026-11-01","2026-11-22","TODAS",vv,"xlsx").body));assert book.sheetnames[0]=="Resumen ejecutivo";book.close()
            if rid=="proyecciones" and vv=="RESUMEN":
                assert all(t["rows"][-1][0][10]==x[1] for t,x in zip(ts,s["rows"]))
            if rid=="proyecciones" and vv!="RESUMEN":
                assert sum(r[6+2] or 0 for t in ts for r,k in t["rows"])==s["metrics"][0][1]
                assert all(r[8] is None for t in ts for r,k in t["rows"] if r[0]>22)
    from reportes_comerciales_ejecutivo_demo import selftest as test_ejecutivo
    test_ejecutivo()
    from reportes_comerciales_controles_demo import selftest as test_controles
    test_controles()
    assert b"data-period-mode" in page("posicionamiento").body
    assert b"data-period-mode" in page().body
    assert b'data-report="ejecutivo"' in page().body
    assert b'data-report="posicionamiento"' in page("posicionamiento").body
    from reportes_comerciales_diseno_demo import page as design_page
    assert b"design-catalog" in design_page().body
if __name__=="__main__":selftest()
