"""Básicos y Levi's: salida actual inspirada en los bloques originales,
sin reemplazar meses históricos ni generar venta de IDs no autorizados."""
from collections import defaultdict
from reportes_comerciales_plantillas_mensuales import new_sheet,style_row,layout,finish
from reportes_comerciales_rln import key

def sum_known(rows,field):
    vals=[r.get(field) for r in rows]
    return sum(vals) if vals and all(v is not None for v in vals) else None
def ratio(ex,sug):
    return ex/sug if ex is not None and sug and sug>0 else None

def basicos(wb,payload):
    grouped=defaultdict(list)
    for r in payload["filas"]:grouped[str(r["modelo"])].append(r)
    authorized=set(payload.get("modelos_autorizados",[]))
    if not authorized:raise ValueError("Sin IDs autorizados")
    if set(grouped)-authorized:raise ValueError("Modelo no autorizado")
    result=[]
    # Las tres hojas especiales tienen columnas distintas; para la vista
    # actual se mantiene el patrón de ranking/venta/existencia de Básicos.
    proto=wb["S148"]
    for name in sorted(authorized):
        if name not in wb.sheetnames:raise ValueError("Hoja modelo no encontrada")
        src=wb[name] if name not in {"COBIJA LICENCIA","CALCETAS","CATALOGO JEANS"} else proto
        dst=new_sheet(wb,"ACT_"+name)
        layout(src,dst,1,4)
        for r in (1,2,3):style_row(src,dst,r,r,1,4)
        for r in (2,3):style_row(proto,dst,r,r,19,21,-14)
        dst.merge_cells("A1:G1");dst["A1"]=str(wb[name]["A1"].value or name)+" · PRUEBA"
        dst.merge_cells("C2:D2");dst["C2"]=" / ".join(payload["periodo"])
        dst.merge_cells("E2:G2");dst["E2"]="Corte: "+str(payload.get("corte_inventario") or "pendiente")
        for c,v in enumerate(["RANK","TIENDA","VENTA EN $","VENTA PZ","EXISTENCIA","SUG 7","DDI"],1):dst.cell(3,c,v)
        rows=sorted(grouped.get(name,[]),key=lambda r:(r.get("venta") is None,-(r.get("venta") or 0),r["tienda"]))
        for i,r in enumerate(rows,4):
            style_row(src,dst,min(i,22),i,1,4);style_row(proto,dst,min(i,22),i,19,21,-14)
            vals=[i-3 if r.get("venta") is not None else None,r["tienda"],r.get("venta"),r.get("piezas"),r.get("existencia"),r.get("sug7"),r.get("ddi")]
            for c,v in enumerate(vals,1):dst.cell(i,c).value=v
        i=4+len(rows);style_row(proto,dst,3,i,1,7)
        dst.cell(i,2,"TOTAL CONOCIDO" if rows else "SIN REGISTROS")
        ex,sug=sum_known(rows,"existencia"),sum_known(rows,"sug7")
        for c,v in enumerate([sum_known(rows,"venta"),sum_known(rows,"piezas"),ex,sug,ratio(ex,sug)],3):dst.cell(i,c).value=v
        dst.column_dimensions["B"].width=31
        for c in ("C","D","E","F","G"):dst.column_dimensions[c].width=17
        finish(dst,7,i);dst.print_title_rows="1:3";result.append(dst.title)
    return tuple(result)

def levis(wb,payload):
    src=wb["DICIEMBRE GRAL"]
    if key(src["A1"].value)!="INVENTARIO FINAL":raise ValueError("Plantilla Levi's distinta")
    rows=payload["filas"]
    if any(r.get("parte")=="PENDIENTE" for r in rows):raise ValueError("Clasificación parte alta/baja pendiente")
    if not rows:raise ValueError("Sin registros autorizados")
    dst=new_sheet(wb,"LEVIS_ACTUAL")
    layout(src,dst,1,5)
    grouped=defaultdict(list)
    for r in rows:
        name=(str(r["grupo_rln"])+" "+str(r["parte"])).strip() if key(r["familia_rln"])=="ROPA" else "ACCESORIOS"
        grouped[name].append(r)
    period=" / ".join(str(x or "pendiente") for x in payload["periodo"])
    line=1
    for title,fields,subtitle in (("INVENTARIO FINAL",("existencia","inversion"),"Corte "+str(payload.get("corte") or "pendiente")),("VENTA",("venta",),"Periodo "+period)):
        style_row(src,dst,1 if title=="INVENTARIO FINAL" else 12,line,1,5)
        dst.cell(line,1,title+" · PRUEBA")
        dst.cell(line,4,subtitle)
        if title=="INVENTARIO FINAL":dst.cell(line,5,"INVERSIÓN NETA")
        line+=1
        for name,rs in sorted(grouped.items()):
            style_row(src,dst,2,line,1,5);dst.cell(line,1,name)
            for c,field in enumerate(fields,4):dst.cell(line,c).value=sum_known(rs,field)
            line+=1
        style_row(src,dst,10 if title=="INVENTARIO FINAL" else 21,line,1,5);dst.cell(line,1,"TOTAL CONOCIDO")
        for c,field in enumerate(fields,4):dst.cell(line,c).value=sum_known(rows,field)
        line+=2
    dst.column_dimensions["A"].width=38;dst.column_dimensions["D"].width=29;dst.column_dimensions["E"].width=23
    return finish(dst,5,line-2)
