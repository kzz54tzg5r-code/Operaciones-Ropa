"""Ropa mensual: resumen RLN con medidas aditivas y conteo distinto de ID padre.
Laboratorio, no conecta ni altera producción.
"""
from datetime import date
from calendar import monthrange
from collections import defaultdict
from reportes_comerciales_rln import key

def calcular(db, anio, mes, tiendas=None):
    a=date(anio,mes,1).isoformat()
    b=date(anio,mes,monthrange(anio,mes)[1]).isoformat()
    bounds=db.execute("SELECT MIN(fecha),MAX(fecha) FROM ventas").fetchone()
    if not bounds[0] or a<bounds[0] or b>bounds[1]:
        raise ValueError("Mes fuera de cobertura de la extracción")
    groups=defaultdict(lambda:[set(),0,0,0,0])
    detail=defaultdict(lambda:[set(),0,0,0,0])
    by_store=defaultdict(lambda:[set(),0,0,0,0])
    total=[set(),0,0,0,0]
    excluded=defaultdict(float)
    def add(x,padre,p,d,v,c):
        if padre:x[0].add(str(padre))
        for i,n in enumerate((p,d,v,c),1):x[i]+=n
    for t,g,s,sub,padre,p,d,v,c in db.execute(
        "SELECT tienda,grupo,seccion,subcat,padre,SUM(piezas),SUM(dev),SUM(pesos),SUM(costo) FROM ventas WHERE fecha BETWEEN ? AND ? AND familia='ROPA' GROUP BY 1,2,3,4,5",(a,b)):
        if tiendas is not None:
            visible,activo=tiendas.get(key(t),(t,False))
            if not activo:excluded[t]+=v;continue
            t=visible
        g=key(g)
        if g=="ROPA CAB":g="ROPA CABALLERO"
        add(total,padre,p,d,v,c)
        add(groups[g],padre,p,d,v,c)
        add(detail[g,s,sub],padre,p,d,v,c)
        add(by_store[t,g],padre,p,d,v,c)
    def item(x):
        ids,p,d,v,c=x
        return dict(ids_padre=len(ids),piezas=p,devoluciones=d,venta=v,costo=c,
            utilidad=v-c,margen=(v-c)/v if v else None,participacion=v/total[3] if total[3] else None)
    def rows(data,names):
        result=[];acc=0
        for k,x in sorted(data.items(),key=lambda y:-y[1][3]):
            r=dict(zip(names,k if isinstance(k,tuple) else (k,)))
            r.update(item(x))
            acc+=r["participacion"] or 0
            r["participacion_acumulada"]=acc if total[3] else None
            result.append(r)
        return result
    return dict(periodo=[a,b],total=item(total),grupos=rows(groups,["grupo_rln"]),
        subcategorias=rows(detail,["grupo_rln","seccion","subcategoria"]),
        tiendas=rows(by_store,["tienda","grupo_rln"]),excluidas=dict(excluded),
        nota="ID padre con actividad, criterio provisional. Comparativos históricos y metas no incluidos.")

def selftest():
    import sqlite3
    db=sqlite3.connect(":memory:")
    db.execute("CREATE TABLE ventas(fecha,tienda,familia,grupo,seccion,subcat,padre,piezas,dev,pesos,costo)")
    db.executemany("INSERT INTO ventas VALUES (?,?,?,?,?,?,?,?,?,?,?)",[
        ("2026-11-01","A","ROPA","ROPA DAMA","DAMA","BLUSA","1",2,0,100,50),
        ("2026-11-30","B","ROPA","ROPA DAMA","DAMA","BLUSA","1",1,0,50,25),
        ("2026-11-30","B","OTROS","HOME","DAMA","BLUSA","2",3,0,200,100)])
    r=calcular(db,2026,11,{"A":("COM",True),"B":("COM",True)})
    assert r["total"]["venta"]==150 and r["total"]["ids_padre"]==1
    assert len(r["tiendas"])==1 and r["total"]["utilidad"]==75

if __name__=="__main__":selftest()
