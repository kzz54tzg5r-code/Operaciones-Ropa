"""Disney Ropa: selección exclusiva de IDs de Hoja1 columna E (FINAL).
No modificar producción. Se conserva el catálogo completo, incluso los IDs
sin movimientos. La clasificación comercial viene de Familia RLN.
"""
from collections import defaultdict
from datetime import date
from reportes_comerciales_rln import key

def id_text(value):
    if isinstance(value,(int,float)) and int(value)==value:
        return str(int(value))
    return str(value or "").strip()

def leer_ids(archivo):
    from openpyxl import load_workbook
    wb=load_workbook(archivo,read_only=True,data_only=True)
    try:
        ws=wb["Hoja1"]
        if key(ws["E1"].value)!="FINAL":
            raise ValueError("Verificar encabezado de columna E")
        ids=set()
        for (v,) in ws.iter_rows(min_row=2,min_col=5,max_col=5,values_only=True):
            if v is None or v=="":continue
            i=id_text(v)
            if not i.isdigit():raise ValueError("ID inválido: "+i)
            ids.add(i)
        return ids
    finally:wb.close()

def calcular(db, ids, inicio, fin, tiendas):
    if date.fromisoformat(inicio)>date.fromisoformat(fin):
        raise ValueError("Periodo invertido")
    lo,hi=db.execute("SELECT MIN(fecha),MAX(fecha) FROM ventas").fetchone()
    if not lo or inicio<lo or fin>hi:raise ValueError("Periodo fuera de cobertura")
    ids={id_text(i) for i in ids}
    if not ids:raise ValueError("Catálogo vacío")
    matched=set();ropa=set()
    agg=defaultdict(lambda:[0.,0.,0.])
    pendientes=defaultdict(lambda:[0.,0.,0.])
    fuera=defaultdict(lambda:[0.,0.,0.])
    for t,f,g,i,p,v,c in db.execute("SELECT tienda,familia,grupo,id,SUM(piezas),SUM(pesos),SUM(costo) FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY 1,2,3,4",(inicio,fin)):
        i=id_text(i)
        if i not in ids:continue
        matched.add(i)
        if key(f)!="ROPA":dest=fuera[key(f),key(g)]
        else:
            ropa.add(i)
            visible,activo=tiendas.get(key(t),(t,False))
            dest=agg[visible] if activo else pendientes[t]
        for j,x in enumerate((p,v,c)):dest[j]+=x
    total=sum(v[1] for v in agg.values())
    filas=[]
    for t,(p,v,c) in sorted(agg.items(),key=lambda a:(-a[1][1],a[0])):
        filas.append(dict(tienda=t,rank=1+sum(a[1]>v for a in agg.values()),piezas=p,venta=v,costo=c,utilidad=v-c,participacion=v/total if total else None))
    return dict(periodo=[inicio,fin],ids_catalogo=len(ids),ids_en_extraccion=len(matched),ids_ropa=len(ropa),
                ids_sin_movimiento=sorted(ids-matched),filas=filas,
                venta_incluida=total,venta_ropa_total=total+sum(v[1] for v in pendientes.values()),
                pendientes=dict(pendientes),fuera_ropa=[dict(familia=f,grupo=g,piezas=a[0],venta=a[1],costo=a[2]) for (f,g),a in fuera.items()],
                nota="No se imputan meses históricos ni tiendas COM sin clasificación.")

def selftest():
    import sqlite3
    db=sqlite3.connect(":memory:")
    db.execute("CREATE TABLE ventas(fecha,tienda,familia,grupo,id,piezas,pesos,costo)")
    db.executemany("INSERT INTO ventas VALUES (?,?,?,?,?,?,?,?)",[
        ("2026-11-01","A","ROPA","ROPA DAMA","1",1,100,50),
        ("2026-11-30","B","ROPA","ROPA DAMA","1",1,100,50),
        ("2026-11-30","B","OTROS","HOME","2",1,999,500),
        ("2026-11-30","B","ROPA","ROPA DAMA","3",1,888,400)])
    r=calcular(db,["1","1","2","4"],"2026-11-01","2026-11-30",{"A":("DARKSTORE",True),"B":("DARKSTORE",True)})
    assert r["venta_incluida"]==200 and r["ids_catalogo"]==3
    assert r["ids_sin_movimiento"]==["4"] and r["fuera_ropa"][0]["venta"]==999
if __name__=="__main__":selftest()
