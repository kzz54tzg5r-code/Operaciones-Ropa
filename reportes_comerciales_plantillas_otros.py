"""Adaptadores de tablas originales de Calcetas y Posicionamiento.
Laboratorio: conservar estilos, no modificar las fuentes. Los 17 espacios del
formato original no admiten COM/DARKSTORE sin una extensión visual validada.
"""
from reportes_comerciales_rln import key

ALIASES={"GUADALAJARA ATEMAJAC":"GUADALAJARA","CENTRO":"CENTRO HISTORICO","OLIVAR":"OLIVAR DEL CONDE"}
def tienda(t):
    n=key(t)
    return ALIASES.get(n,n)

def ratio(a,b,offset=0):
    return a/b-offset if a is not None and b not in (None,0) else None
def diff(a,b):
    return a-b if a is not None and b is not None else None
def total(rows,field):
    values=[r.get(field) for r in rows]
    return sum(values) if values and all(v is not None for v in values) else None
def map_rows(rows,expected):
    by={}
    for r in rows:
        t=tienda(r["tienda"])
        if t in by:raise ValueError("Tienda duplicada: "+t)
        if t not in expected:
            if any(r.get(k) not in (None,0) for k in ("venta","venta_pesos","venta_piezas","meta","meta_tienda","existencia")):
                raise ValueError("Ampliar formato para incluir "+t)
            continue
        by[t]=r
    if set(by)!=set(expected):raise ValueError("Faltan tiendas del formato original")
    return by

def calcetas(wb,payload):
    ws=wb["OCT TDA GRANDES"]
    if key(ws["A1"].value)!="CALCETAS" or key(ws["E3"].value)!="REAL 26":
        raise ValueError("Plantilla Calcetas distinta")
    expected=[tienda(ws.cell(i,2).value) for i in range(4,21)]
    by=map_rows(payload["filas"],expected)
    rows=sorted(by.values(),key=lambda r:(r.get("venta") is None,-(r.get("venta") or 0),tienda(r["tienda"])))
    inicio,fin=payload["periodo"]
    ws["A2"]=f"PRUEBA {inicio} / {fin}"
    ws["C1"]="CALCETAS · CONCILIACIÓN"
    vtotal=total(rows,"venta")
    for i,r in enumerate(rows,4):
        v,a,m,reg,ex,sug=[r.get(k) for k in ("venta","venta_anterior","meta","regla","existencia","sug7")]
        p=ratio(v,vtotal)
        vals=[i-3 if v is not None else None,tienda(r["tienda"]),a,m,v,diff(v,a),diff(v,m),ratio(v,a,1),ratio(v,m,1),reg,p,ratio(p,reg,1),ex,sug,ratio(ex,sug)]
        for j,value in enumerate(vals,1):ws.cell(i,j).value=value
        ws.cell(i,16).value=None
    a=total(rows,"venta_anterior");m=total(rows,"meta")
    for j,value in enumerate([a,m,vtotal,diff(vtotal,a),diff(vtotal,m),ratio(vtotal,a,1),ratio(vtotal,m,1)],3):
        ws.cell(2,j).value=value
    ex=total(rows,"existencia");sug=total(rows,"sug7")
    ws["M21"]=ex;ws["N21"]=sug;ws["O21"]=ratio(ex,sug)
    ws.print_area="A1:O21"
    return ("OCT TDA GRANDES",)

BLOCKS={"BOLSA/MOCHILA":7,"FRAGANCIA":25,"CALCETAS":43,"PELUCHE":61,
        "RECIPIENTE PARA BEBIDAS":79,"ALMOHADA/COJIN":97,"ALMACENAMIENTO DE ALIMENTOS":115}
CODES={"IZTAPALAPA":"IZT","VALLEJO":"VAL","ECATEPEC":"ECA","PUEBLA":"PUE","CENTRO HISTORICO":"C.H",
       "IXTAPALUCA":"IXT","TOLUCA":"TOL","ARCO NORTE":"ARC","QUERETARO":"QUE","NAUCALPAN":"NAU",
       "OLIVAR DEL CONDE":"OLI","PUEBLA SUR":"PUE SUR","GUADALAJARA":"GUA","LEON":"LEO",
       "GUADALAJARA MIRAVALLE":"MIR","VERACRUZ":"VER","AGUASCALIENTES":"AGS"}

def posicionamiento(wb,payload):
    ws=wb["POSICIONAMIENTO"]
    if key(ws["M6"].value)!="SUBCAT2" or key(ws["T6"].value)!="VTA $":
        raise ValueError("Plantilla Posicionamiento distinta")
    grouped={g:[] for g in BLOCKS}
    for row in payload["filas"]:
        g=key(row["subcategoria"])
        if g not in grouped:raise ValueError("Subcategoría no mapeada: "+g)
        grouped[g].append(row)
    included=[]
    for g,start in BLOCKS.items():
        rows=list(map_rows(grouped[g],CODES).values())
        rows.sort(key=lambda r:(r.get("venta_pesos") is None,-(r.get("venta_pesos") or 0),tienda(r["tienda"])))
        vt=total(rows,"venta_pesos")
        meta_values={r.get("meta_compania") for r in rows}
        if len(meta_values)!=1:raise ValueError("Metas de compañía inconsistentes: "+g)
        mt=next(iter(meta_values))
        for i,r in enumerate(rows,start):
            v=r.get("venta_pesos");m=r.get("meta_tienda");ex=r.get("existencia");sug=r.get("sug7")
            vals=[g,CODES[tienda(r["tienda"])],i-start+1 if v is not None else None,m,
                  mt/1000 if mt is not None else None,r.get("venta_piezas"),r.get("participacion_tienda"),
                  v,ratio(v,m),ratio(v,vt),ex,sug,ratio(ex,sug)]
            for j,value in enumerate(vals,13):ws.cell(i,j).value=value
        m=total(rows,"meta_tienda");ex=total(rows,"existencia");sug=total(rows,"sug7")
        vals=["Total "+g,None,None,m,mt/1000 if mt is not None else None,total(rows,"venta_piezas"),None,vt,ratio(vt,m),1 if vt else None,ex,sug,ratio(ex,sug)]
        for j,value in enumerate(vals,13):ws.cell(start+17,j).value=value
        included.extend(rows)
    m=total(included,"meta_tienda");vt=total(included,"venta_pesos");ex=total(included,"existencia");sug=total(included,"sug7")
    for j,value in enumerate(["Total general",None,None,m,None,total(included,"venta_piezas"),None,vt,ratio(vt,m),None,ex,sug,ratio(ex,sug)],13):
        ws.cell(133,j).value=value
    ws["M3"]="POSICIONAMIENTO POR SUBCATEGORIA · PRUEBA"
    ws.print_area="M3:Y133"
    return ("POSICIONAMIENTO",)
