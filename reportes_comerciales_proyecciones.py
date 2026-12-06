"""Proyecciones: cálculo por Grupo RLN y plantilla original, sin tocar producción.
El escenario base usa los factores diarios de la plantilla DIC (columna V).
Los escenarios de tendencia usan crecimiento comparable 2026/2025, y reducen
ese crecimiento 30% y 60%, no el total de ventas. No imputar históricos ausentes.
"""
from datetime import date
from calendar import monthrange
from collections import defaultdict
from reportes_comerciales_rln import key

GRUPOS={"ROPA DAMA":("R_DAMA",5,38,4),"ROPA CABALLERO":("R_CABALLERO",42,75,5),
        "ROPA INFANTIL":("R_INFANTIL",79,112,6),"LENCERIA":("R_LENCERIA",156,189,9)}

def leer_plantilla(path):
    from openpyxl import load_workbook
    wb=load_workbook(path,read_only=True,data_only=True)
    try:
        ws=wb["DIC"]
        if key(ws["A2"].value)!="ROPA DAMA":raise ValueError("Plantilla distinta")
        out={}
        for g,(_,start,_,_) in GRUPOS.items():
            out[g]={"historico_2024":{d:ws.cell(start+d-1,5).value for d in range(1,32)},
                    "historico_2025":{d:ws.cell(start+d-1,12).value for d in range(1,32)},
                    "factores":{d:ws.cell(start+d-1,22).value for d in range(1,32)}}
        return out
    finally:wb.close()

def calcular(db,anio,mes,dia_corte,metas,historicos,factores=None):
    days=monthrange(anio,mes)[1]
    if not 1<=dia_corte<=days:raise ValueError("Corte inválido")
    a,b=date(anio,mes,1).isoformat(),date(anio,mes,dia_corte).isoformat()
    lo,hi=db.execute("SELECT MIN(fecha),MAX(fecha) FROM ventas").fetchone()
    if not lo or a<lo or b>hi:raise ValueError("Periodo fuera de cobertura")
    ventas=defaultdict(lambda:defaultdict(float))
    for f,g,fecha,v in db.execute("SELECT familia,grupo,fecha,SUM(pesos) FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY 1,2,3",(a,b)):
        if key(f)!="ROPA":continue
        g=key(g)
        if g=="ROPA CAB":g="ROPA CABALLERO"
        ventas[g][date.fromisoformat(fecha).day]+=v
    rows=[]
    for g in GRUPOS:
        daily=ventas.get(g)
        venta=sum(daily.values()) if daily is not None else None
        meta=metas.get(g)
        hist=historicos.get(g,{})
        actual25=hist.get("historico_2025",{})
        actual24=hist.get("historico_2024",{})
        def total_if_complete(values,last):
            return sum(values[d] for d in range(1,last+1)) if all(isinstance(values.get(d),(int,float)) for d in range(1,last+1)) else None
        prev25=total_if_complete(actual25,dia_corte)
        prev24=total_if_complete(actual24,dia_corte)
        full25=total_if_complete(actual25,days)
        trend=venta/prev25-1 if venta is not None and prev25 else None
        base=None
        if daily is not None and dia_corte==days:base=venta
        elif daily is not None and dia_corte in daily:
            prev=daily[dia_corte];base=venta
            factors=(factores or {}).get(g,{})
            for d in range(dia_corte+1,days+1):
                factor=factors.get(d)
                if not isinstance(factor,(int,float)):base=None;break
                prev*=1+factor;base+=prev
        scenarios={name:(full25*(1+trend*mult) if full25 is not None and trend is not None else None)
                   for name,mult in [("tendencia",1),("menos_30",.7),("menos_60",.4)]}
        rows.append(dict(grupo=g,venta=venta,meta=meta,alcance=venta/meta if venta is not None and meta else None,
                         variacion_meta=venta/meta-1 if venta is not None and meta else None,
                         crecimiento_24=venta/prev24-1 if venta is not None and prev24 else None,
                         crecimiento_25=trend,proyeccion_base=base,**scenarios))
    return dict(periodo=[a,b],filas=rows,grupos_fuera_de_plantilla=sorted(set(ventas)-set(GRUPOS)),
        nota="Históricos y factores deben corresponder al mes seleccionado; validar cobertura. Toons separado.")
def selftest():
    import sqlite3
    db=sqlite3.connect(":memory:")
    db.execute("CREATE TABLE ventas(familia,grupo,fecha,pesos)")
    db.executemany("INSERT INTO ventas VALUES (?,?,?,?)",[("ROPA","ROPA DAMA","2026-11-01",100),("ROPA","ROPA DAMA","2026-11-02",200)])
    r=calcular(db,2026,11,2,{"ROPA DAMA":1000},{"ROPA DAMA":{"historico_2025":{d:100 for d in range(1,31)}}},{"ROPA DAMA":{d:0 for d in range(3,31)}})
    a=r["filas"][0]
    assert a["venta"]==300 and a["proyeccion_base"]==5900
    from math import isclose
    assert isclose(a["tendencia"],4500,abs_tol=0.005) and isclose(a["menos_30"],4050,abs_tol=0.005)
    assert isclose(a["menos_60"],3600,abs_tol=0.005)
    assert r["filas"][1]["venta"] is None
if __name__=="__main__":selftest()
