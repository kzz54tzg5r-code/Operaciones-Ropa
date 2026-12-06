"""Lencería semanal/mensual: motor de laboratorio independiente.
Consume la SQLite de reportes_comerciales_fuentes y los catálogos existentes.
Las metas y reglas provienen de LENCERIA SEM 49.xlsx, no de Línea Price.
No se publican datos privados ni se conecta producción.
"""
from collections import defaultdict
from datetime import date, timedelta
from reportes_comerciales_rln import key

def leer_metas(ruta):
    from openpyxl import load_workbook
    wb=load_workbook(ruta,read_only=True,data_only=True)
    try:
        metas=defaultdict(float)
        reglas={}
        for row in wb["METAS"].iter_rows(min_row=3,max_row=46,values_only=True):
            t=key(row[0])
            if not t or t=="TOTAL":continue
            for mes,v in enumerate(row[1:13],1):
                if isinstance(v,(float,int)):metas[t,mes]+=v*1000
        for row in wb["REGLA"].iter_rows(min_row=3,max_row=21,values_only=True):
            if row[0] and isinstance(row[1],(float,int)):
                reglas[key(row[0])]=float(row[1])
        return dict(metas),reglas
    finally:wb.close()

def calcular(db, inicio, fin, tiendas, metas, reglas):
    """tiendas: origen -> (nombre visible, activo). Meta sólo mes completo 2026.
    Para fechas parciales, no inventar reparto diario. No usar corte de inventario
    de otro periodo ni comparar 2025 sin extracción equivalente.
    """
    a,b=date.fromisoformat(inicio),date.fromisoformat(fin)
    if a>b:raise ValueError("Periodo invertido")
    lo,hi=db.execute("SELECT MIN(fecha),MAX(fecha) FROM ventas").fetchone()
    if lo is None or inicio<lo or fin>hi:
        raise ValueError("Periodo fuera de extracción")
    agg=defaultdict(lambda:[0.,0.])
    pendientes=defaultdict(float)
    disponibles=set()
    for t,f,g,p,v in db.execute("SELECT tienda,familia,grupo,SUM(piezas),SUM(pesos) FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY 1,2,3",(inicio,fin)):
        if key(f)!="ROPA" or key(g)!="LENCERIA":continue
        visible,activo=tiendas.get(key(t),(key(t),False))
        if not activo:pendientes[key(t)]+=v;continue
        visible=key(visible);disponibles.add(visible)
        agg[visible][0]+=p;agg[visible][1]+=v
    visibles={key(g) for g,activo in tiendas.values() if activo}|{"COM"}
    # Metas ya agrupadas en la fuente (COM y DARKSTORE), no asignar a cada sucursal.
    def meta_group(t):
        if t in {"COM","DARKSTORE"}:return t
        return key(tiendas.get(t,(t,False))[0])
    presupuesto=defaultdict(float)
    cuota=defaultdict(float)
    for (t,mes),v in metas.items():
        if mes==a.month:presupuesto[meta_group(t)]+=v
    for t,v in reglas.items():cuota[meta_group(t)]+=v
    completo=a.year==2026 and a.day==1 and a.month==b.month and (b+timedelta(days=1)).day==1
    total=sum(v[1] for v in agg.values())
    rows=[]
    for t in sorted(visibles,key=lambda t:(-agg[t][1],t)):
        p,v=agg[t]
        faltante=t=="COM" and t not in disponibles
        m=presupuesto.get(t) if completo else None
        r=cuota.get(t)
        part=v/total if total and not faltante else None
        rows.append(dict(tienda=t,piezas=None if faltante else p,
            venta=None if faltante else v,meta=m,
            cumplimiento=v/m if m and not faltante else None,
            variacion_meta=v/m-1 if m and not faltante else None,
            regla=r,participacion=part,variacion_regla=part/r-1 if r and part is not None else None,
            posicion=1+sum(x[1]>v for x in agg.values()) if not faltante else None,
            venta_2025=None,existencia=None,sug7=None,ddi=None))
    return dict(periodo=[inicio,fin],ventas_incluidas=total,
                ventas_pendientes=dict(pendientes),suma_regla=sum(reglas.values()),
                filas=rows,estado="PRUEBA",
                nota="Meta mensual sólo para mes completo 2026; comparar cobertura de la extracción antes de publicar.")

def selftest():
    import sqlite3
    db=sqlite3.connect(":memory:")
    db.execute("CREATE TABLE ventas(fecha,tienda,familia,grupo,piezas,pesos)")
    db.executemany("INSERT INTO ventas VALUES (?,?,?,?,?,?)",[
        ("2026-11-01","A","ROPA","LENCERÍA",2,50),
        ("2026-11-30","B","ROPA","LENCERIA",3,75),
        ("2026-11-30","C","OTROS","LENCERIA",4,100)])
    r=calcular(db,"2026-11-01","2026-11-30",
        {"A":("DARKSTORE",True),"B":("DARKSTORE",True)},
        {("DARKSTORE",11):250},{"DARKSTORE":1})
    assert r["ventas_incluidas"]==125
    assert r["filas"][0]["cumplimiento"]==.5
    assert r["filas"][0]["ddi"] is None

if __name__=="__main__":
    selftest()
