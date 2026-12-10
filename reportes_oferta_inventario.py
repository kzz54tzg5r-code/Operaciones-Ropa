"""Clasificación por estatus para Centro Ejecutivo, sin modificar grupo original."""
import json,math
from collections import defaultdict
KEY="oferta_inventario"
def validate(meta,db,fuente):
    scope={(d,f) for d,f in db.execute("SELECT DISTINCT fecha,familia FROM i")}
    obj=meta.get(KEY)
    if obj is None:return scope
    if fuente not in ("agregado","existencias"):raise ValueError("Oferta requiere existencias")
    if not isinstance(obj,dict) or obj.get("version") not in (1,2):raise ValueError("Control Oferta inválido")
    cuts,rows=obj.get("cortes"),obj.get("filas")
    if not isinstance(cuts,list) or not isinstance(rows,list) or len(rows)>12000 or len(cuts)>100:raise ValueError("Control Oferta fuera de límite")
    seen=set()
    for cut in cuts:
        if not isinstance(cut,list) or len(cut)!=2 or not all(isinstance(x,str) for x in cut) or tuple(cut) not in scope or tuple(cut) in seen:raise ValueError("Corte Oferta inválido")
        seen.add(tuple(cut))
    if seen!=scope:raise ValueError("Cobertura de Estatus incompleta")
    keys=set()
    for row in rows:
        if not isinstance(row,list) or len(row)!=(7 if obj["version"]==2 else 6):raise ValueError("Fila Oferta inválida")
        d,f,t,g,*rest=row
        sub,ex,sug=rest if len(rest)==3 else (None,*rest)
        if sub is not None and (not isinstance(sub,str) or len(sub)>200 or "\x00" in sub):raise ValueError("Subcategoría Oferta inválida")
        if any(not isinstance(x,str) or len(x)>200 or "\x00" in x for x in (d,f,t,g)) or (d,f) not in seen or tuple(row[:-2]) in keys:raise ValueError("Dimensión Oferta inválida")
        if any(type(n) not in (int,float) or not math.isfinite(n) or abs(n)>1e15 for n in (ex,sug)):raise ValueError("Importe Oferta inválido")
        keys.add(tuple(row[:-2]))
        sql="SELECT 1 FROM i WHERE fecha=? AND familia=? AND tienda=? AND grupo=?"
        params=(d,f,t,g)
        if sub is not None:sql+=" AND subcat=?";params+=(sub,)
        if not db.execute(sql+" LIMIT 1",params).fetchone():raise ValueError("Oferta sin registro asociado")
    return scope
def merge(old,new,scope):
    prior=old.get(KEY,{})
    incoming=new.get(KEY,{})
    return {"version":2,"cortes":[r for r in prior.get("cortes",[]) if tuple(r) not in scope]+incoming.get("cortes",[]),"filas":[r for r in prior.get("filas",[]) if tuple(r[:2]) not in scope]+incoming.get("filas",[])}
def regroup(db,cut,family,shop,raw):
    row=db.execute("SELECT json FROM meta").fetchone()
    data=json.loads(row[0]).get(KEY,{}) if row else {}
    covered={f for d,f in data.get("cortes",[]) if d==cut and family in ("TODAS",f)}
    stock={k:list(v) for k,v in raw.items()}
    moved=defaultdict(lambda:[0,0])
    for d,f,t,g,ex,sug in data.get("filas",[]):
        if d!=cut or f not in covered or shop not in ("TODAS",t):continue
        g="ROPA CABALLERO" if g=="ROPA CAB" else g
        if g=="OFERTA":continue
        k=(f,g)
        if k not in stock:continue
        stock[k][0]-=ex;stock[k][1]-=sug
        moved[f][0]+=ex;moved[f][1]+=sug
    for f in covered:
        k=(f,"OFERTA")
        vals=stock.setdefault(k,[0,0,0])
        vals[0]+=moved[f][0];vals[1]+=moved[f][1]
    return {k:tuple(v) for k,v in stock.items()},covered
