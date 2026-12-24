"""Básicos: clasificación por Modelo exacto de Ropa; conserva los agregados generales."""
import json,os,zlib,base64,math
from datetime import date
from functools import lru_cache

KEY="basicos_modelo_v1"
@lru_cache(maxsize=1)
def seed():
    raw=os.environ.get("RC_BASICOS_MODELO_SEM50","")
    if not raw:return {}
    obj=json.loads(zlib.decompress(base64.b64decode(raw,validate=True)))
    for k in ("v","i"):
        if len(obj[k])!=14 or any(len(r)!=17 or any(len(p)!=2 for p in r) for r in obj[k]):raise ValueError("Semilla Básicos inválida")
    if sum(p[0] for r in obj["v"] for p in r)!=10754864 or sum(p[1] for r in obj["v"] for p in r)!=45766 or sum(p[0] for r in obj["i"] for p in r)!=228547:raise ValueError("Control de Básicos no coincide")
    return obj

def validate(meta,db,fuente):
    chosen={"ventas":"v","existencias":"i"}.get(fuente)
    scope=set(r[0] for r in db.execute("SELECT DISTINCT fecha FROM "+chosen+" WHERE familia='ROPA'")) if chosen else set()
    obj=meta.get(KEY)
    if obj is None:return scope
    from reportes_basicos_historico import MODELS,STORES
    if not chosen or not isinstance(obj,dict) or obj.get("kind")!=chosen:raise ValueError("Fuente Básicos incorrecta")
    dates,rows=obj.get("dates"),obj.get("rows")
    if not isinstance(dates,list) or not isinstance(rows,list) or len(rows)>30000 or len(dates)>366:raise ValueError("Detalle Básicos fuera de límite")
    if set(dates)!=scope or len(set(dates))!=len(dates):raise ValueError("Cobertura Básicos distinta del periodo de Ropa")
    seen=set();codes={c for c,_ in MODELS}
    for row in rows:
        if not isinstance(row,list) or len(row)!=5:raise ValueError("Fila Básicos inválida")
        day,model,store,x,y=row
        if day not in scope or model not in codes or store not in STORES or tuple(row[:3]) in seen:raise ValueError("Dimensión Básicos inválida")
        if any(type(n) not in (int,float) or not math.isfinite(n) or abs(n)>1e15 for n in (x,y)):raise ValueError("Importe Básicos inválido")
        seen.add(tuple(row[:3]))
    return scope

def merge(old,new,scope,chosen):
    prev=old.get(KEY,{})
    incoming=new.get(KEY,{})
    out=dict(prev)
    current=prev.get(chosen,{})
    out[chosen]={"dates":sorted((set(current.get("dates",[]))-scope)|set(incoming.get("dates",[]))),"rows":[r for r in current.get("rows",[]) if r[0] not in scope]+incoming.get("rows",[])}
    return out

def read(db):
    row=db.execute("SELECT json FROM meta").fetchone()
    if not row:return {}
    meta=json.loads(row[0])
    data=dict(meta.get(KEY,{}))
    from reportes_basicos_diciembre25 import KEY as dec_key
    if dec_key in meta:data[dec_key]=meta[dec_key]
    return data

def cuts(data):
    return sorted(set(data.get("i",{}).get("dates",[]))|({"2026-12-07"} if seed() else set()),reverse=True)

def current(data,year,month,model,store,cut):
    from reportes_basicos_historico import MODELS,STORES
    mi=[c for c,_ in MODELS].index(model);si=STORES.index(store)
    s=seed()
    prefix=f"{year}-{month:02d}-"
    days={d for d in data.get("v",{}).get("dates",[]) if d.startswith(prefix)}
    fallback=year==2026 and month==12 and bool(s) and not all(f"2026-12-{n:02d}" in days for n in range(1,7))
    if fallback:days={d for d in days if d>"2026-12-06"}
    v=list(s["v"][mi][si]) if fallback else [0,0]
    for day,m,t,x,y in data.get("v",{}).get("rows",[]):
        if day in days and m==model and t==store:v[0]+=x;v[1]+=y
    if fallback:days|={f"2026-12-{n:02d}" for n in range(1,7)}
    inv=None
    if cut in data.get("i",{}).get("dates",[]):
        inv=[0,0]
        for day,m,t,x,y in data.get("i",{}).get("rows",[]):
            if day==cut and m==model and t==store:inv[0]+=x;inv[1]+=y
    elif cut=="2026-12-07" and s:inv=s["i"][mi][si]
    return (v if days else [None,None]),days,(list(inv)+[inv[0]/inv[1] if inv[1]>0 else None] if inv is not None else [None,None,None])
