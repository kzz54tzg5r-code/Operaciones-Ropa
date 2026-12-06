"""Etapa 4: Posicionamiento de noviembre 2026 desde DETALLE SEM 49.
Prueba aislada. No modifica producción, no inventa metas por tienda ni mezcla inventarios.
Ejecutar: python reportes_comerciales_posicionamiento.py CONFIG.xlsx REPORTE.xlsx
"""
from collections import defaultdict
from pathlib import Path
import argparse
import json
from reportes_comerciales_rln import key

def homologar(s):
    s=key(s)
    if s in {"BOLSA","BOLSAS","BACK PACK","BACK PACKS","BACKPACK","BACKPACKS"}:
        return "BOLSA/MOCHILA"
    if s in {"SET DE PERFUME","SET DE FRAGANCIAS"}:
        return "FRAGANCIA"
    return s

def calcular(registros, tiendas, metas, participaciones):
    """registros=(familia,grupo,subcategoria,tienda,piezas,pesos).
    metas: presupuesto pesos por subcategoría de noviembre.
    participaciones: porcentaje por tienda visible. No se reasigna el faltante.
    """
    total_part=sum(participaciones.values())
    if abs(total_part-1)>1e-6:
        raise ValueError("Las participaciones originales deben sumar 100%")
    agg=defaultdict(lambda:[0,0])
    excluidos=set()
    conocidos=set()
    for familia,grupo,subcat,tienda,piezas,pesos in registros:
        if key(familia)!="OTROS":
            continue
        subcat=homologar(subcat)
        if subcat not in metas:
            continue
        t=key(tienda)
        visible,activo=tiendas.get(t,(t,False))
        if not activo:
            excluidos.add(t);continue
        conocidos.add((subcat,visible))
        agg[subcat,visible][0]+=piezas or 0
        agg[subcat,visible][1]+=pesos or 0
    visibles={g for g,a in tiendas.values() if a}|set(participaciones)
    result=[]
    for subcat,meta in metas.items():
        total=sum(agg[subcat,t][1] for t in visibles)
        for t in sorted(visibles,key=lambda t:((subcat,t) not in conocidos,-agg[subcat,t][1],t)):
            p,v=agg[subcat,t]
            known=(subcat,t) in conocidos
            cuota=participaciones.get(t)
            mt=meta*cuota if cuota is not None else None
            result.append(dict(subcategoria=subcat,tienda=t,
                posicion=(1+sum(agg[subcat,other][1]>v for other in visibles if (subcat,other) in conocidos)) if known else None,
                meta_compania=meta,participacion_tienda=cuota,meta_tienda=mt,
                venta_piezas=p if known else None,venta_pesos=v if known else None,cumplimiento=v/mt if mt and known else None,
                participacion_venta=v/total if total and known else None,existencia=None,ddi=None))
    return {"periodo":"2026-11","estado":"CONCILIACION","filas":result,
            "tiendas_excluidas":sorted(excluidos),
            "advertencia":"DETALLE no es la descarga original diaria; inventario pendiente de corte y RLN."}

def leer_config(ruta):
    from openpyxl import load_workbook
    wb=load_workbook(ruta,read_only=True,data_only=True)
    try:
        tiendas={key(r[0]):(key(r[1]),key(r[3])=="SI") for r in wb["Tiendas"].iter_rows(min_row=2,values_only=True) if r[0] and r[1]}
        metas={key(r[2]):float(r[3]) for r in wb["Metas subcategoria"].iter_rows(min_row=2,values_only=True) if r[0]==2026 and r[1]==11 and r[2]}
        participaciones=defaultdict(float)
        for r in wb["Participaciones"].iter_rows(min_row=2,values_only=True):
            if r[0]==2026 and r[1]==11 and r[2]:
                participaciones[key(r[2])]+=float(r[4])
        if not metas:raise ValueError("No hay metas de noviembre")
        return tiendas,metas,dict(participaciones)
    finally:wb.close()

def leer_detalle(ruta):
    from openpyxl import load_workbook
    wb=load_workbook(ruta,read_only=True,data_only=True)
    try:
        it=wb["DETALLE"].iter_rows(values_only=True)
        h=[key(v) for v in next(it)]
        cols=[h.index(n) for n in ("FAMILIA AP RLN","GRUPO RLN","SUB CATEGORIA","TIENDA","VENTAS NETA PZS","VENTA NETA EN $")]
        for r in it:
            vals=tuple(r[i] for i in cols)
            if vals[0] and vals[2] and vals[3]:
                yield vals
    finally:wb.close()

def selftest():
    rows=[("OTROS","BOLSA","BOLSAS","A",2,50),("OTROS","BOLSA","BACK PACK","B",3,75),
          ("ROPA","LENCERIA","BOLSA","A",9,999)]
    r=calcular(rows,{"A":("COM",True),"B":("COM",True)},{"BOLSA/MOCHILA":250},{"COM":1})
    assert len(r["filas"])==1
    a=r["filas"][0]
    assert a["venta_piezas"]==5 and a["venta_pesos"]==125 and a["cumplimiento"]==0.5
    assert a["existencia"] is None

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("config",nargs="?")
    p.add_argument("reporte",nargs="?")
    p.add_argument("--selftest",action="store_true")
    args=p.parse_args()
    if args.selftest:selftest();print("OK")
    else:
        if not args.config or not args.reporte:p.error("Se requieren CONFIG y REPORTE")
        t,m,s=leer_config(args.config)
        print(json.dumps(calcular(leer_detalle(args.reporte),t,m,s),ensure_ascii=False,indent=2))
