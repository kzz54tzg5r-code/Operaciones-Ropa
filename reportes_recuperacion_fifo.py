"""Resumen FIFO de devoluciones por cohorte, generado desde detalle local de ventas."""
from datetime import date,timedelta
from math import isfinite
from collections import defaultdict
from contextlib import closing
import json,sqlite3

KEY="recuperacion_fifo_v1"
def monday(day):
    d=date.fromisoformat(day)
    return (d-timedelta(days=d.weekday())).isoformat()

def totals(db):
    return {(d,s):(p or 0,v or 0,m or 0) for d,s,p,v,m in db.execute(
        "SELECT fecha,tienda,SUM(piezas),SUM(dev),SUM(pesos) FROM v WHERE familia='ROPA' GROUP BY fecha,tienda")}
def close(a,b):
    return abs(a-b)<=max(.001,abs(b)*1e-9)
def validate(meta,db):
    scope=totals(db)
    obj=meta.get(KEY)
    if obj is None:return {},{monday(d) for d,s in scope}
    if not isinstance(obj,dict) or obj.get("version")!=1 or not isinstance(obj.get("rows"),list):
        raise ValueError("Formato recuperación inválido")
    result={}
    groups=defaultdict(set)
    for r in obj["rows"]:
        if not isinstance(r,list) or len(r)!=7:raise ValueError("Fila recuperación inválida")
        d,s,dev,rec,val,rv,unknown=r
        k=(d,s)
        if k in result or k not in scope or any(type(x) not in (int,float) or not isfinite(x) or x<0 for x in r[2:]):
            raise ValueError("Cobertura recuperación inválida")
        if not close(dev,max(scope[k][1],0)) or rec>dev+.001 or rv>val+.001 or unknown>dev+.001:
            raise ValueError("Recuperación no concilia con DEV de ventas")
        result[k]=r
        groups[monday(d),s].add(d)
    for (w,s),dates in groups.items():
        # Cobertura exacta de todas las fechas publicadas de esa tienda en la semana.
        expected={d for d,st in scope if st==s and monday(d)==w}
        if dates!=expected or w not in dates or len(dates)!=(date.fromisoformat(max(dates))-date.fromisoformat(w)).days+1:
            raise ValueError("Semana de recuperación incompleta")
    return result,{monday(d) for d,s in scope}
def merge(old,new,weeks,db=None):
    if db is not None:
        actual=defaultdict(set);incoming=defaultdict(set)
        for d,s in totals(db):
            if monday(d) in weeks:actual[monday(d),s].add(d)
        for d,s in new:incoming[monday(d),s].add(d)
        new={k:r for k,r in new.items() if incoming[monday(k[0]),k[1]]==actual[monday(k[0]),k[1]]}
    rows=[r for r in old.get(KEY,{}).get("rows",[]) if monday(r[0]) not in weeks]
    return {"version":1,"rows":sorted(rows+list(new.values()),key=lambda r:(r[0],r[1]))}
def supplement(dest,incoming,meta,username):
    if not dest.is_file():raise ValueError("Primero incorpora ventas")
    new,weeks=validate(meta,incoming)
    if not new:raise ValueError("No hay semanas de recuperación conciliables")
    # Sólo actualizar semanas que se pueden reconciliar y no reemplazar ventas.
    weeks={monday(k[0]) for k in new}
    source=totals(incoming)
    with closing(sqlite3.connect(dest,timeout=15)) as db:
        db.execute("BEGIN IMMEDIATE")
        previous=totals(db)
        a={k:v for k,v in source.items() if monday(k[0]) in weeks}
        b={k:v for k,v in previous.items() if monday(k[0]) in weeks}
        if a.keys()!=b.keys() or any(not all(close(x,y) for x,y in zip(v,b[k])) for k,v in a.items()):
            raise ValueError("Las ventas del Excel no coinciden con las publicadas en esas semanas. Incorpora primero ventas actualizadas")
        old=json.loads(db.execute("SELECT json FROM meta").fetchone()[0])
        old[KEY]=merge(old,new,weeks)
        db.execute("UPDATE meta SET json=?",(json.dumps(old,ensure_ascii=False),))
        db.commit()
    return {"estado":"RECUPERACION_CONCILIADA","filas":old.get("filas",{}),"recuperacion_dias":len({d for d,s in new}),"recuperacion_dev":sum(r[2] for r in new.values()),"recuperacion_pzs":sum(r[3] for r in new.values())}
