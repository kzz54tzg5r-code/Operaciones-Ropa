"""Fuente privada, separada de ventas operativas: detalle diario Básicos dic-2025."""
import gzip,json,math,sqlite3
from contextlib import closing

KEY="basicos_dic_2025_v1"
SCHEMA="PS_BASICOS_DIC_2025_1"
DAYS={f"2025-12-{d:02d}" for d in range(1,32)}

def validate(obj):
    from reportes_basicos_historico import MODELS,STORES
    if not isinstance(obj,dict) or obj.get("schema")!=SCHEMA:
        raise ValueError("Formato de histórico Básicos inválido")
    dates=obj.get("dates");rows=obj.get("rows")
    if not isinstance(dates,list) or len(dates)!=31 or set(dates)!=DAYS or not isinstance(rows,list) or len(rows)>14*17*31:
        raise ValueError("La fuente debe contener diciembre 2025 completo")
    codes={c for c,_ in MODELS};seen=set();models=set();stores=set()
    for r in rows:
        if not isinstance(r,list) or len(r)!=5:
            raise ValueError("Fila Básicos inválida")
        d,m,s,p,n=r
        if d not in DAYS or m not in codes or s not in STORES or (d,m,s) in seen:
            raise ValueError("Dimensión Básicos inválida o repetida")
        if any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>1e13 for x in (p,n)):
            raise ValueError("Venta Básicos inválida")
        seen.add((d,m,s));models.add(m);stores.add(s)
    if models!=codes or stores!=set(STORES):
        raise ValueError("Fuente incompleta: faltan modelos o tiendas")
    return {"schema":SCHEMA,"dates":sorted(dates),"rows":sorted(rows,key=lambda r:tuple(r[:3]))}

def supplement(source,dest,username,replace=False):
    if not dest.is_file():raise ValueError("Primero debe existir la base comercial")
    with gzip.open(source,"rb") as f:
        raw=f.read(2*1024*1024+1)
        if len(raw)>2*1024*1024:raise ValueError("Histórico Básicos demasiado grande")
    obj=validate(json.loads(raw))
    with closing(sqlite3.connect(dest,timeout=15)) as db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT json FROM meta").fetchone()
        if not row:raise ValueError("Base comercial sin metadatos")
        meta=json.loads(row[0])
        before=meta.get(KEY)
        if before==obj:return {"estado":"YA_INCORPORADO","periodos":["2025-12"],"filas_basicos":len(obj["rows"])}
        if before is not None and not replace:raise ValueError("Histórico Básicos existente distinto; autoriza su sustitución únicamente si procede")
        meta[KEY]=obj
        db.execute("UPDATE meta SET json=?",(json.dumps(meta,ensure_ascii=False),))
        db.commit()
    return {"estado":"INCORPORADO_REVISION","periodos":["2025-12"],"filas_basicos":len(obj["rows"])}

def comparable(data,days,model,names):
    """Usar exactamente las fechas de venta 2026, nunca todo diciembre 2025."""
    target={"2025"+d[4:] for d in days if d.startswith("2026-12-")}
    if not target:return [None,None]
    private=data.get(KEY,{})
    central=data.get("v",{})
    # La fuente explícita es una extracción completa por modelo de diciembre.
    # Si todavía no existe, usar detalle del convertidor sólo si contiene esos días.
    for obj in (private,central):
        if not target.issubset(obj.get("dates",[])):continue
        rows=obj.get("rows",[])
        if not any(r[0] in target and r[1]==model for r in rows):
            # Un origen distinto o incompleto no acredita un cero.
            # En el suplemento validado sí se conoce el mes completo.
            if obj is not private:continue
        v=[0.,0.]
        for day,code,store,p,n in rows:
            if day in target and code==model and store in names:
                v[0]+=p;v[1]+=n
        return v
    return [None,None]
