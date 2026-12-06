"""Básicos Otoño: selección por IDs autorizados y periodos independientes.
No usar coincidencias de modelo como autorización ni mezclar inventarios con ventas.
"""
from collections import defaultdict
from datetime import date
from reportes_comerciales_rln import key

def leer_catalogo(path):
    from openpyxl import load_workbook
    wb=load_workbook(path,read_only=True,data_only=True)
    try:
        rows=wb["IDs candidatos"].iter_rows(values_only=True)
        h=next(rows)
        cols=[h.index(x) for x in ("Hoja","ID artículo","Familia RLN","Grupo RLN","Autorización")]
        result=defaultdict(set)
        for row in rows:
            modelo,id_,familia,grupo,activo=[row[i] for i in cols]
            if key(activo)!="SI":continue
            if not modelo or not id_ or not familia or not grupo:
                raise ValueError("ID autorizado sin clasificación")
            id_=str(int(id_)) if isinstance(id_,(int,float)) and int(id_)==id_ else str(id_).strip()
            result[str(modelo)].add((id_,key(familia),key(grupo)))
        return dict(result)
    finally:wb.close()

def calcular(db,catalogo,inicio,fin,tiendas,corte=None):
    if date.fromisoformat(inicio)>date.fromisoformat(fin):raise ValueError("Periodo invertido")
    if corte:date.fromisoformat(corte)
    lo,hi=db.execute("SELECT MIN(fecha),MAX(fecha) FROM ventas").fetchone()
    if not lo or inicio<lo or fin>hi:raise ValueError("Periodo fuera de cobertura")
    if corte and not db.execute("SELECT 1 FROM inventario WHERE corte=? LIMIT 1",(corte,)).fetchone():
        raise ValueError("Corte no disponible")
    reverse=defaultdict(set)
    for modelo,ids in catalogo.items():
        for item in ids:reverse[item].add(modelo)
    # A single authorized ID/classification must not belong to multiple model tabs.
    if any(len(m)>1 for m in reverse.values()):raise ValueError("IDs compartidos entre modelos: validar catálogo")
    agg=defaultdict(lambda:[0.,0.,0.])
    inv=defaultdict(lambda:[0.,0.])
    pendientes=set()
    def group(g):
        g=key(g)
        return "ROPA CABALLERO" if g=="ROPA CAB" else g
    reverse2=defaultdict(set)
    for (i,f,g),m in reverse.items():reverse2[(i,f,group(g))].update(m)
    if any(len(m)>1 for m in reverse2.values()):raise ValueError("IDs compartidos tras homologar RLN")
    for t,i,f,g,p,v,c in db.execute("SELECT tienda,id,familia,grupo,SUM(piezas),SUM(pesos),SUM(costo) FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY 1,2,3,4",(inicio,fin)):
        ms=reverse2.get((str(i),key(f),group(g)),set())
        if not ms:continue
        visible,activo=tiendas.get(key(t),(t,False))
        if not activo:pendientes.add(t);continue
        for m in ms:
            a=agg[m,visible]
            for j,x in enumerate((p,v,c)):a[j]+=x
    if corte:
        for t,i,f,g,ex,sug in db.execute("SELECT tienda,id,familia,grupo,SUM(existencia),SUM(sug7) FROM inventario WHERE corte=? GROUP BY 1,2,3,4",(corte,)):
            ms=reverse2.get((str(i),key(f),group(g)),set())
            if not ms:continue
            visible,activo=tiendas.get(key(t),(t,False))
            if not activo:pendientes.add(t);continue
            for m in ms:
                a=inv[m,visible];a[0]+=ex;a[1]+=sug
    rows=[]
    for m,t in sorted(set(agg)|set(inv)):
        p,v,c=agg.get((m,t),(None,None,None))
        ex,sug=inv.get((m,t),(None,None))
        rows.append(dict(modelo=m,tienda=t,piezas=p,venta=v,costo=c,
                         utilidad=v-c if v is not None else None,
                         existencia=ex,sug7=sug,ddi=ex/sug if ex is not None and sug and sug>0 else None))
    return dict(periodo=[inicio,fin],corte_inventario=corte,filas=rows,
                modelos_autorizados=sorted(catalogo),tiendas_pendientes=sorted(pendientes),
                nota="Sin autorización no se generan resultados; los cortes permanecen independientes.")

def selftest():
    import sqlite3
    db=sqlite3.connect(":memory:")
    db.execute("CREATE TABLE ventas(fecha,tienda,id,familia,grupo,piezas,pesos,costo)")
    db.executemany("INSERT INTO ventas VALUES (?,?,?,?,?,?,?,?)",[
        ("2026-11-01","A","1","ROPA","ROPA DAMA",1,100,60),
        ("2026-11-30","B","1","ROPA","ROPA DAMA",2,200,120),
        ("2026-11-30","B","2","ROPA","ROPA DAMA",2,999,100)])
    r=calcular(db,{"NOEL":{("1","ROPA","ROPA DAMA")}},"2026-11-01","2026-11-30",{"A":("COM",True),"B":("COM",True)})
    assert len(r["filas"])==1 and r["filas"][0]["venta"]==300
    assert r["filas"][0]["ddi"] is None
    assert not calcular(db,{},"2026-11-01","2026-11-30",{})["filas"]
if __name__=="__main__":selftest()
