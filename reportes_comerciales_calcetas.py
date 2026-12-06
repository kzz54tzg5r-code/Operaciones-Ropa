"""Calcetas / Calcetines: cálculo de conciliación. Sin acceso a producción.
No usa Línea Price. No confunde un grupo ausente con venta cero.
Meta de proyección O_CALCETINES, distribución de REGLA por tienda.
"""
from calendar import monthrange
from datetime import date
from collections import defaultdict
from reportes_comerciales_rln import key

def ventas_calcetas(db, inicio, fin, tiendas, grupos_autorizados=("CALCETINES",)):
    a,b=date.fromisoformat(inicio),date.fromisoformat(fin)
    if a>b: raise ValueError("Periodo invertido")
    grupos={key(g) for g in grupos_autorizados}
    agg=defaultdict(float); pendientes=defaultdict(float); count=0
    for tienda,f,g,v in db.execute(
        "SELECT tienda,familia,grupo,SUM(pesos) FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY 1,2,3",(inicio,fin)):
        if key(f)!="OTROS" or key(g) not in grupos: continue
        count+=1
        t,activo=tiendas.get(key(tienda),(key(tienda),False))
        (agg if activo else pendientes)[key(t)]+=v
    return {"ventas":dict(agg) if count else None,"pendientes":dict(pendientes),
            "estado":"DISPONIBLE" if count else "GRUPO AUSENTE EN EXTRACCION"}

def calcular(meta_mensual, participaciones, ventas, inicio, fin,
             ventas_anteriores=None, inventario=None):
    a,b=date.fromisoformat(inicio),date.fromisoformat(fin)
    if a>b or (a.year,a.month)!=(b.year,b.month):
        raise ValueError("El corte debe pertenecer al mismo mes")
    if meta_mensual<0 or abs(sum(participaciones.values())-1)>1e-8:
        raise ValueError("Validar presupuesto y distribución de tiendas")
    if any(p<0 for p in participaciones.values()):raise ValueError("Regla negativa")
    dias=(b-a).days+1
    meta_corte=meta_mensual*dias/monthrange(a.year,a.month)[1]
    total=sum(ventas.values()) if ventas is not None else None
    grupos=set(participaciones)|set(ventas or {})|set(ventas_anteriores or {})
    result=[]
    for t in sorted(grupos,key=lambda t:(-(ventas or {}).get(t,0),t)):
        v=(ventas or {}).get(t)
        ant=(ventas_anteriores or {}).get(t)
        regla=participaciones.get(t)
        m=meta_corte*regla if regla is not None else None
        part=v/total if v is not None and total else None
        ex,sug=(inventario or {}).get(t,(None,None))
        result.append({"tienda":t,"venta":v,"venta_anterior":ant,"meta":m,
                       "cumplimiento":v/m if v is not None and m else None,
                       "crecimiento":v/ant-1 if v is not None and ant else None,
                       "participacion":part,"regla":regla,
                       "variacion_regla":part/regla-1 if part is not None and regla else None,
                       "existencia":ex,"sug7":sug,"ddi":ex/sug if ex is not None and sug and sug>0 else None})
    return {"periodo":[inicio,fin],"meta_corte":meta_corte,"venta":total,
            "filas":result,"nota":"Prorrateo por días naturales, según REGLA; verificar cobertura y corte."}

def selftest():
    r=calcular(300,{"A":.5,"B":.5},{"A":100,"B":50},"2026-11-01","2026-11-22")
    assert abs(r["meta_corte"]-220)<1e-10
    assert abs(r["filas"][0]["cumplimiento"]-100/110)<1e-10
    assert calcular(300,{"A":1},None,"2026-11-01","2026-11-22")["filas"][0]["venta"] is None
if __name__=="__main__":selftest()
