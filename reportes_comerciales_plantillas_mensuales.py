"""Adaptadores mensuales y Disney que reutilizan estilos de los bloques originales.
Las hojas actuales se generan aparte: no se reetiquetan ni sobreescriben históricos.
La falta de comparativos se mantiene en blanco y no se calcula crecimiento.
"""
from copy import copy
from collections import defaultdict
from datetime import date
from openpyxl.cell.cell import MergedCell
from openpyxl.utils import get_column_letter
from reportes_comerciales_rln import key

def new_sheet(wb, name):
    base=name[:31];n=1
    while name in wb.sheetnames:
        n+=1;name=(base[:27]+"_"+str(n))[:31]
    return wb.create_sheet(name)

def style_row(src,dst,source_row,target_row,start=1,end=15,offset=0):
    for col in range(start,end+1):
        a=src.cell(source_row,col);b=dst.cell(target_row,col+offset)
        if a.has_style:b._style=copy(a._style)
        if a.number_format:b.number_format=a.number_format
    h=src.row_dimensions[source_row].height
    if h:dst.row_dimensions[target_row].height=h

def layout(src,dst,start,end,offset=0):
    for col in range(start,end+1):
        source=get_column_letter(col);target=get_column_letter(col+offset)
        w=src.column_dimensions[source].width
        if w:dst.column_dimensions[target].width=w
    dst.sheet_view.showGridLines=False

def finish(dst,endcol,last):
    dst.print_area=f"A1:{get_column_letter(endcol)}{last}"
    dst.print_title_rows="1:2"
    dst.sheet_properties.pageSetUpPr.fitToPage=True
    dst.page_setup.orientation="landscape"
    dst.page_setup.paperSize=dst.PAPERSIZE_A4
    dst.page_setup.fitToWidth=1;dst.page_setup.fitToHeight=0
    dst.freeze_panes="D3"
    return (dst.title,)

def monthly(wb,payload,ropa):
    a,b=map(date.fromisoformat,payload["periodo"])
    if a.month!=b.month or a.year!=b.year:raise ValueError("Reporte mensual requiere un mes")
    src=wb["NOV" if ropa else "NOVIEMBRE"]
    if key(src["B2"].value)!="SECCION" or key(src["C2"].value)!="SUBCATEGORIA":
        raise ValueError("Plantilla mensual distinta")
    dst=new_sheet(wb,"ACTUAL_"+a.strftime("%Y_%m"))
    layout(src,dst,1,15)
    style_row(src,dst,1,1)
    dst.merge_cells("A1:O1");dst["A1"]=f"VENTA DEL {a:%d/%m/%Y} AL {b:%d/%m/%Y} · PRUEBA · COMPARATIVOS NO VALIDADOS"
    style_row(src,dst,2,2)
    headers=["TOP","GRUPO RLN / SECCIÓN" if ropa else "SECCION","SUBCATEGORIA",f"MOD\n{a.year-1}",f"MOD\n{a.year}","% CREC",f"VENTA PZ\n{a.year-1}",f"VENTA PZ\n{a.year}","% CREC PZA",f"VENTA $\n{a.year-1}",f"VENTA $\n{a.year}","% CREC $",f"UTILIDAD\n{a.year-1}",f"UTILIDAD\n{a.year}","% 80/20"]
    for col,value in enumerate(headers,1):dst.cell(2,col,value)
    rows=payload["subcategorias"] if ropa else payload["filas"]
    groups=defaultdict(list)
    for r in rows:
        label=(str(r["grupo_rln"])+" / "+str(r["seccion"])) if ropa else str(r["seccion"])
        groups[label].append(r)
    if not groups:raise ValueError("Sin datos incluidos")
    dst.column_dimensions["B"].width=33
    dst.column_dimensions["C"].width=29
    original_row={}
    section=""
    for i in range(3,min(src.max_row,500)+1):
        if src.cell(i,2).value:section=key(src.cell(i,2).value)
        if src.cell(i,3).value:original_row[(section,key(src.cell(i,3).value))]=i
    line=3
    for g,items in sorted(groups.items()):
        total=sum(r["venta"] for r in items)
        for rank,r in enumerate(sorted(items,key=lambda r:(-r["venta"],r["subcategoria"])),1):
            orig=original_row.get((key(r["seccion"]),key(r["subcategoria"])),3)
            style_row(src,dst,orig,line)
            vals=[rank,g,r["subcategoria"],None,r.get("ids_padre",r.get("modelos")),None,None,r["piezas"],None,None,r["venta"],None,None,r["utilidad"],r["venta"]/total if total else None]
            for col,v in enumerate(vals,1):dst.cell(line,col).value=v
            line+=1
        style_row(src,dst,2,line)
        for col,v in {2:"TOTAL "+g,8:sum(r["piezas"] for r in items),11:total,14:sum(r["utilidad"] for r in items),15:1 if total else None}.items():dst.cell(line,col).value=v
        line+=1
    style_row(src,dst,2,line)
    t=payload["total"]
    for col,v in {2:"TOTAL GENERAL",5:t.get("ids_padre",t.get("modelos")),8:t["piezas"],11:t["venta"],14:t["utilidad"]}.items():dst.cell(line,col).value=v
    return finish(dst,15,line)

def ropa_mensual(wb,payload):return monthly(wb,payload,True)
def lenceria_mensual(wb,payload):return monthly(wb,payload,False)

def disney(wb,payload):
    src=wb["DISNEY RANK"]
    if key(src["A3"].value)!="RANK" or key(src["C3"].value)!="VENTA EN $":raise ValueError("Plantilla Disney distinta")
    dst=new_sheet(wb,"RANK_ACTUAL")
    layout(src,dst,1,4)
    for line in (1,2,3):style_row(src,dst,line,line,1,4)
    dst.merge_cells("A1:D1");dst["A1"]="LICENCIAS ROPA · PRUEBA"
    dst.merge_cells("A2:D2");dst["A2"]=" / ".join(payload["periodo"])
    for c in range(1,5):dst.cell(3,c).value=src.cell(3,c).value
    rows=sorted(payload["filas"],key=lambda r:(-r["venta"],r["tienda"]))
    for i,r in enumerate(rows,4):
        style_row(src,dst,min(i,24),i,1,4)
        for c,v in enumerate([r["rank"],r["tienda"],r["venta"],r["piezas"]],1):dst.cell(i,c).value=v
    i=4+len(rows);style_row(src,dst,25,i,1,4)
    dst.cell(i,2,"TOTAL INCLUIDO");dst.cell(i,3,sum(r["venta"] for r in rows));dst.cell(i,4,sum(r["piezas"] for r in rows))
    dst.column_dimensions["B"].width=30
    dst.column_dimensions["C"].width=19
    dst.column_dimensions["D"].width=17
    dst.print_title_rows="1:3"
    return finish(dst,4,i)

def proyecciones(wb,payload):
    src=wb["RESUMEN"]
    if key(src["B4"].value)!="ROPA DAMA":raise ValueError("Plantilla Proyecciones distinta")
    dst=new_sheet(wb,"PROYECCION_ACTUAL")
    layout(src,dst,2,15,offset=-1)
    groups={key(r["grupo"]):r for r in payload["filas"]}
    period=" / ".join(payload["periodo"])
    for block,(title,measure) in enumerate((("PROYECCIÓN BASE","proyeccion_base"),("TENDENCIA ACTUAL","tendencia"),("TENDENCIA REDUCIDA 30%","menos_30"),("TENDENCIA REDUCIDA 60%","menos_60"))):
        start=block*10+1
        style_row(src,dst,2,start,2,15,-1)
        dst.merge_cells(start_row=start,start_column=1,end_row=start,end_column=14)
        dst.cell(start,1,f"{title} · {period} · PRUEBA")
        style_row(src,dst,3,start+1,2,15,-1)
        for c in range(2,16):dst.cell(start+1,c-1).value=src.cell(3,c).value
        # Históricos de mes y corte no vienen como importes en payload; dejar blanco.
        for i,g in enumerate(("ROPA DAMA","ROPA CABALLERO","ROPA INFANTIL","LENCERIA"),start+2):
            r=groups.get(g,{})
            style_row(src,dst,4 if g!="LENCERIA" else 9,i,2,15,-1)
            for c,v in {1:g,4:r.get("meta"),7:r.get("venta"),8:r.get("crecimiento_24"),9:r.get("crecimiento_25"),10:r.get("alcance"),12:r.get(measure),14:r.get(measure)/r["meta"]-1 if r.get(measure) is not None and r.get("meta") else None}.items():dst.cell(i,c).value=v
        line=start+6;style_row(src,dst,13,line,2,15,-1);dst.cell(line,1,"TOTAL CC")
        for c,k in ((4,"meta"),(7,"venta"),(12,measure)):
            values=[groups.get(g,{}).get(k) for g in ("ROPA DAMA","ROPA CABALLERO","ROPA INFANTIL","LENCERIA")]
            if all(v is not None for v in values):dst.cell(line,c,sum(values))
        if dst.cell(line,4).value and dst.cell(line,7).value is not None:dst.cell(line,10,dst.cell(line,7).value/dst.cell(line,4).value)
        if dst.cell(line,4).value and dst.cell(line,12).value is not None:dst.cell(line,14,dst.cell(line,12).value/dst.cell(line,4).value-1)
    dst.column_dimensions["A"].width=29
    return finish(dst,14,37)
