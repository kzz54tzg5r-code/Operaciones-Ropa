"""Lencería mensual: resumen por sección/subcategoría para la base comercial.
Laboratorio; sin escritura en producción. Histórico debe conciliarse aparte.
"""
from calendar import monthrange
from datetime import date
from collections import defaultdict
from reportes_comerciales_rln import key

def calcular(db, anio, mes, tiendas=None):
    inicio=date(anio,mes,1).isoformat()
    fin=date(anio,mes,monthrange(anio,mes)[1]).isoformat()
    lo,hi=db.execute("SELECT MIN(fecha),MAX(fecha) FROM ventas").fetchone()
    if not lo or inicio<lo or fin>hi:
        raise ValueError("Mes fuera de cobertura")
    data=defaultdict(lambda:[set(),0,0,0,0])
    total=[set(),0,0,0,0]
    excluidas=defaultdict(float)
    def add(x,padre,p,d,v,c):
        if padre:x[0].add(str(padre))
        for i,n in enumerate((p,d,v,c),1):x[i]+=n
    for t,f,g,s,sub,padre,p,d,v,c in db.execute(
        "SELECT tienda,familia,grupo,seccion,subcat,padre,SUM(piezas),SUM(dev),SUM(pesos),SUM(costo) FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY 1,2,3,4,5,6",(inicio,fin)):
        if key(f)!="ROPA" or key(g)!="LENCERIA":continue
        if tiendas is not None and not tiendas.get(key(t),(t,False))[1]:
            excluidas[t]+=v;continue
        add(data[s,sub],padre,p,d,v,c)
        add(total,padre,p,d,v,c)
    def metric(x):
        ids,p,d,v,c=x
        return dict(modelos=len(ids),piezas=p,devoluciones=d,venta=v,costo=c,
                    utilidad=v-c,margen=(v-c)/v if v else None)
    secciones=defaultdict(float)
    for (s,_),x in data.items():secciones[s]+=x[3]
    acumulados=defaultdict(float)
    filas=[]
    for (s,sub),x in sorted(data.items(),key=lambda pair:(pair[0][0],-pair[1][3],pair[0][1])):
        part=x[3]/secciones[s] if secciones[s] else None
        if part is not None:acumulados[s]+=part
        filas.append(dict(seccion=s,subcategoria=sub,**metric(x),
                          participacion=part,acumulado=acumulados[s] if part is not None else None))
    return dict(periodo=[inicio,fin],total=metric(total),filas=filas,
                excluidas=dict(excluidas),nota="IDs padre distintos con actividad; comparativos históricos pendientes de homologación.")

def selftest():
    import sqlite3
    db=sqlite3.connect(":memory:")
    db.execute("CREATE TABLE ventas(fecha,tienda,familia,grupo,seccion,subcat,padre,piezas,dev,pesos,costo)")
    db.executemany("INSERT INTO ventas VALUES (?,?,?,?,?,?,?,?,?,?,?)",[
        ("2026-11-01","A","ROPA","LENCERÍA","DAMA","TOP","1",2,0,100,50),
        ("2026-11-30","B","ROPA","LENCERIA","DAMA","TOP","1",1,0,50,25),
        ("2026-11-30","B","OTROS","LENCERIA","DAMA","TOP","2",3,0,200,100)])
    r=calcular(db,2026,11)
    assert r["total"]["venta"]==150 and r["total"]["modelos"]==1
    assert r["filas"][0]["participacion"]==1
if __name__=="__main__":selftest()
