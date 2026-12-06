"""Levi's: laboratorio de consultas comerciales.
Selección de IDs autorizados y marca exacta, sin imputar ventas ausentes.
Mantiene periodos de ventas y cortes de inventario independientes.
"""
from collections import defaultdict
from datetime import date
from reportes_comerciales_rln import key

def consultar(db, ids, inicio=None, fin=None, corte=None, tiendas=None,
              marca="LEVI´S STRAUSS", clasificacion=None):
    ids={str(x).strip() for x in ids}
    if not ids:raise ValueError("Autorizar IDs antes de calcular")
    if (inicio is None)!=(fin is None):raise ValueError("Indicar ambas fechas")
    if inicio and date.fromisoformat(inicio)>date.fromisoformat(fin):raise ValueError("Periodo invertido")
    if corte:date.fromisoformat(corte)
    ventas=defaultdict(lambda:[0.,0.,0.])
    inv=defaultdict(lambda:[0.,0.])
    pendientes=set()
    def group(t,f,g,s):
        f,g,s=key(f),key(g),key(s)
        if g=="ROPA CAB":g="ROPA CABALLERO"
        if tiendas is not None:
            t,activo=tiendas.get(key(t),(t,False))
            if not activo:pendientes.add(t);return None
        # La parte alta/baja debe provenir de una regla explícita y editable.
        parte=(clasificacion or {}).get((f,g,s),"PENDIENTE")
        return t,f,g,parte,s
    if inicio:
        lo,hi=db.execute("SELECT MIN(fecha),MAX(fecha) FROM ventas").fetchone()
        if not lo or inicio<lo or fin>hi:raise ValueError("Periodo fuera de cobertura")
        for t,i,m,f,g,s,p,v,c in db.execute("SELECT tienda,id,marca,familia,grupo,subcat,SUM(piezas),SUM(pesos),SUM(costo) FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY 1,2,3,4,5,6",(inicio,fin)):
            if str(i) not in ids or key(m)!=key(marca):continue
            k=group(t,f,g,s)
            if k is not None:
                for j,x in enumerate((p,v,c)):ventas[k][j]+=x
    if corte:
        if not db.execute("SELECT 1 FROM inventario WHERE corte=? LIMIT 1",(corte,)).fetchone():raise ValueError("Corte no disponible")
        for t,i,m,f,g,s,p,v in db.execute("SELECT tienda,id,marca,familia,grupo,subcat,SUM(existencia),SUM(inversion) FROM inventario WHERE corte=? GROUP BY 1,2,3,4,5,6",(corte,)):
            if str(i) not in ids or key(m)!=key(marca):continue
            k=group(t,f,g,s)
            if k is not None:inv[k][0]+=p;inv[k][1]+=v
    # Ausencia de registros en extracción no significa venta cero.
    rows=[]
    for k in sorted(set(ventas)|set(inv)):
        t,f,g,parte,s=k
        p,v,c=ventas.get(k,(None,None,None))
        ex,i=inv.get(k,(None,None))
        rows.append(dict(tienda=t,familia_rln=f,grupo_rln=g,parte=parte,subcategoria=s,
            piezas=p,venta=v,costo_venta=c,existencia=ex,inversion=i))
    return dict(periodo=[inicio,fin],corte=corte,filas=rows,tiendas_pendientes=sorted(pendientes),
        estado_ventas="REGISTROS ENCONTRADOS" if ventas else "SIN REGISTROS INCLUIDOS",
        nota="No homologar inversión a costo histórico sin validar; no sumar cortes.")
