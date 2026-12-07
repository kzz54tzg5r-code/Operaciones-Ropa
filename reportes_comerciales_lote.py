"""Actualización centralizada local para Excel, sin escribir en producción.
Ejecutar desde la rama de laboratorio:
python reportes_comerciales_lote.py --db base.sqlite --config config.xlsx --plantillas carpeta --inicio 2026-11-01 --fin 2026-11-30 --salida reportes.zip
Las fuentes y catálogos se guardan fuera del repositorio. No modifica plantillas.
"""
import argparse
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path
from reportes_comerciales_exportacion import REPORTS
from reportes_comerciales_orquestador import config,generar
from reportes_comerciales_paquete import generar_paquete
from reportes_comerciales_pdf import disponible,renderizar

def autorizaciones(root,inicio=None):
    """Lee catálogos editables de forma explícita, sin aprobar candidatos automáticamente."""
    from openpyxl import load_workbook
    from reportes_comerciales_rln import key
    from collections import defaultdict
    root=Path(root); result={}
    def rows(file,sheet):
        with closing(load_workbook(root/file,read_only=True,data_only=True)) as wb:
            it=wb[sheet].iter_rows(values_only=True);h=next(it)
            for r in it:yield dict(zip(h,r))
    def ident(i):
        return str(int(i)) if isinstance(i,(int,float)) and int(i)==i else str(i or "").strip()
    if (root/"Basicos_Otono_Conciliacion.xlsx").is_file():
        cat=defaultdict(set)
        for r in rows("Basicos_Otono_Conciliacion.xlsx","IDs candidatos"):
            if key(r["Autorización"])=="SI":
                if not all(r.get(k) for k in ("Hoja","ID artículo","Familia RLN","Grupo RLN")):raise ValueError("ID de Básicos sin clasificación")
                cat[str(r["Hoja"])].add((ident(r["ID artículo"]),key(r["Familia RLN"]),key(r["Grupo RLN"])))
        result["basicos_ids"]=dict(cat)
    if (root/"Levis_Conciliacion.xlsx").is_file():
        result["levis_ids"]={ident(r["ID artículo"]) for r in rows("Levis_Conciliacion.xlsx","Catalogo candidatos") if key(r["Incluir"])=="SI"}
    # Reglas privadas opcionales, nunca inferidas. Sólo filas explícitamente autorizadas.
    if (root/"Autorizaciones_Comerciales.xlsx").is_file():
        import math
        from collections import defaultdict
        shares=defaultdict(dict)
        for r in rows("Autorizaciones_Comerciales.xlsx","Calcetas REGLA"):
            if key(r["Autorización"])!="SI":continue
            y,m=int(r["Año"]),int(r["Mes"]);t=key(r["Tienda"]);v=r["Regla"]
            if not 2000<=y<=2100 or not 1<=m<=12 or not t or isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=1:
                raise ValueError("Regla Calcetas inválida; usar porcentaje decimal")
            if t in shares[y,m]:raise ValueError("Regla Calcetas duplicada")
            shares[y,m][t]=v
        if any(abs(sum(s.values())-1)>1e-8 for s in shares.values()):raise ValueError("Regla Calcetas debe sumar 100% por mes")
        if inicio:
            d=date.fromisoformat(inicio)
            if (d.year,d.month) in shares:result["calcetas_participaciones"]=shares[d.year,d.month]
        parts={}
        for r in rows("Autorizaciones_Comerciales.xlsx","Levis clasificación"):
            if key(r["Autorización"])!="SI":continue
            f,g,s,part=(key(r[k]) for k in ("Familia RLN","Grupo RLN","Subcategoría","Parte"))
            if g=="ROPA CAB":g="ROPA CABALLERO"
            if not f or not g or not s or part not in ("PARTE ALTA","PARTE BAJA","ACCESORIOS"):raise ValueError("Clasificación Levi's inválida")
            if (f,g,s) in parts:raise ValueError("Clasificación Levi's duplicada")
            parts[f,g,s]=part
        if parts:result["levis_clasificacion"]=parts
    return result

def ejecutar(dbpath,cfgpath,root,inicio,fin,output,*,corte=None,formato="excel",selected=None,auth=None):
    root=Path(root);output=Path(output)
    if output.exists():raise FileExistsError("Elegir un nombre de salida nuevo")
    a,b=map(date.fromisoformat,(inicio,fin))
    if a>b or (b-a).days>366:raise ValueError("Periodo inválido")
    if not Path(dbpath).is_file():raise FileNotFoundError("Base comercial no disponible")
    cfg=config(cfgpath)
    ids=list(REPORTS) if selected is None else list(dict.fromkeys(selected))
    if not ids or set(ids)-set(REPORTS):raise ValueError("Selección de reportes inválida")
    payloads={}
    auth=auth if auth is not None else autorizaciones(root,inicio)
    with closing(sqlite3.connect(Path(dbpath).resolve().as_uri()+"?mode=ro",uri=True)) as db:
        for rid in ids:
            try:payloads[rid]=generar(db,rid,inicio,fin,cfg,root,corte=corte,autorizaciones=auth)
            except Exception as exc:payloads[rid]=dict(periodo=[inicio,fin],estado="PENDIENTE",motivo=type(exc).__name__+": "+str(exc),filas=[])
    # El paquete conserva un registro de TODOS los reportes solicitados.
    data,control=generar_paquete(root,payloads,[inicio,fin],formato=formato,renderer=renderizar if disponible() else None)
    output.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(dir=output.parent,prefix="reportes-",suffix=".tmp")
    try:
        with os.fdopen(fd,"wb") as f:f.write(data)
        os.link(temp,output)
    finally:Path(temp).unlink(missing_ok=True)
    return {"archivo":str(output),"control":control,"reportes":{k:{"estado":p.get("estado"),"motivo":p.get("motivo")} for k,p in payloads.items()}}

def main():
    p=argparse.ArgumentParser()
    for f in ("db","config","plantillas","inicio","fin","salida"):p.add_argument("--"+f,required=True)
    p.add_argument("--corte");p.add_argument("--formato",choices=["excel","pdf","ambos"],default="excel")
    p.add_argument("--reportes",nargs="+",choices=list(REPORTS))
    a=p.parse_args()
    print(json.dumps(ejecutar(a.db,a.config,a.plantillas,a.inicio,a.fin,a.salida,corte=a.corte,formato=a.formato,selected=a.reportes),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
