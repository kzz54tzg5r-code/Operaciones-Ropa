"""Motor aislado de Reportes Comerciales, etapa de laboratorio.
No importa web_app, ni altera tablas/archivos de Operaciones Ropa.
Ejecutar con: python reportes_comerciales_base.py --help
"""
import argparse
import json
import sqlite3
import unicodedata
from collections import defaultdict
from pathlib import Path

def normaliza(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).upper().split())

REGLAS = {x: "BOLSA/MOCHILA" for x in (
    "BOLSA", "BOLSAS", "BACK PACKS", "BACK PACK", "BACKPACK", "BACKPACKS", "BOLSA/MOCHILA")}
REGLAS.update({x: "FRAGANCIA" for x in (
    "FRAGANCIA", "SET DE PERFUME", "SET DE FRAGANCIAS")})
PRINCIPALES = ("IZTAPALAPA", "VALLEJO", "ECATEPEC", "TOLUCA", "ARCO NORTE",
    "IXTAPALUCA", "PUEBLA", "PUEBLA SUR", "QUERETARO", "CENTRO HISTORICO",
    "OLIVAR DEL CONDE", "LEON", "AGUASCALIENTES", "VERACRUZ", "NAUCALPAN",
    "GUADALAJARA MIRAVALLE", "GUADALAJARA ATEMAJAC")

def default_store(name):
    n = normaliza(name)
    if n == "GUADALAJARA":
        return "GUADALAJARA ATEMAJAC", True
    if n.startswith("DARKSTORE"):
        return "DARKSTORE", True
    if n.startswith("COMUNIDAD") or n == "COM":
        return "COM", True
    return n, n in PRINCIPALES

def connect(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS tienda (origen TEXT PRIMARY KEY, grupo TEXT NOT NULL, activo INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS regla (origen TEXT PRIMARY KEY, grupo TEXT NOT NULL, activo INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS disney (id TEXT PRIMARY KEY, activo INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS meta (anio INTEGER, mes INTEGER, bloque TEXT, pestana TEXT, nivel TEXT,
        pesos REAL, piezas REAL, PRIMARY KEY(anio,mes,pestana));
    CREATE TABLE IF NOT EXISTS detalle (periodo TEXT, tienda TEXT, subcat TEXT, subcat2 TEXT,
        piezas REAL, pesos REAL, existencia REAL, sug7 REAL, monto REAL,
        PRIMARY KEY(periodo,tienda,subcat,subcat2));
    CREATE TABLE IF NOT EXISTS carga (periodo TEXT PRIMARY KEY, archivo TEXT, filas INTEGER);
    CREATE TABLE IF NOT EXISTS inventario (corte TEXT, tienda TEXT, subcat TEXT, existencia REAL, sug7 REAL, inversion REAL, PRIMARY KEY(corte,tienda,subcat));
    """)
    return db

def _rows(wb, sheet):
    return wb[sheet].iter_rows(min_row=2, values_only=True)

def import_config(db, path):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    active = lambda v: int(normaliza(v) in ("SI", "TRUE", "1"))
    try:
        with db:
            for t in ("tienda", "regla", "disney", "meta"):
                db.execute("DELETE FROM " + t)
            for r in _rows(wb, "Tiendas"):
                if r[0] and r[1]:
                    db.execute("INSERT INTO tienda VALUES (?,?,?)", (normaliza(r[0]), normaliza(r[1]), active(r[3])))
            for r in _rows(wb, "Homologacion"):
                if r[0] and r[1]:
                    db.execute("INSERT INTO regla VALUES (?,?,?)", (normaliza(r[0]), normaliza(r[1]), active(r[3])))
            for r in _rows(wb, "Disney"):
                if r[0] is not None:
                    db.execute("INSERT INTO disney VALUES (?,?)", (str(r[0]), active(r[2])))
            for r in _rows(wb, "Metas"):
                if r[0] is not None:
                    db.execute("INSERT INTO meta VALUES (?,?,?,?,?,?,?)", tuple(r[:7]))
    finally:
        wb.close()

def import_detalle(db, path, periodo):
    """Importa DETALLE de Otras Líneas (estructura de SEM 49).
    Reemplaza atómicamente un periodo de prueba; nunca combina cortes.
    Valida encabezados antes de escribir. Los datos quedan locales, fuera de Git.
    """
    from openpyxl import load_workbook
    if not periodo or len(periodo)>32:
        raise ValueError("Periodo obligatorio, por ejemplo 2026-11")
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb["DETALLE"]
        headers = next(ws.iter_rows(max_row=1, values_only=True))
        def col(name):
            return next(i for i,v in enumerate(headers) if normaliza(v)==normaliza(name))
        cols = [col(x) for x in ("Tienda","Sub Categoria","SUBCAT2","Ventas Neta Pzs",
                                "Venta Neta en $","Existencia","Sug 7","Monto")]
        agg = defaultdict(lambda:[0.0]*5)
        count = 0
        for row in _rows(wb,"DETALLE"):
            vals = [row[i] if i<len(row) else None for i in cols]
            if not vals[0] or not vals[1]: continue
            key = tuple(normaliza(x) for x in vals[:3])
            for i,v in enumerate(vals[3:]):
                if isinstance(v,(int,float)): agg[key][i]+=v
                elif v not in (None,""): raise ValueError("Valor no numérico en DETALLE")
            count+=1
        if not count: raise ValueError("DETALLE vacío")
        with db:
            db.execute("DELETE FROM detalle WHERE periodo=?", (periodo,))
            db.executemany("INSERT INTO detalle VALUES (?,?,?,?,?,?,?,?,?)",
                [(periodo,*key,*values) for key,values in agg.items()])
            db.execute("INSERT OR REPLACE INTO carga VALUES (?,?,?)",
                (periodo,Path(path).name,count))
        return count
    finally:
        wb.close()

def import_inventario(db, path, corte):
    """Carga la hoja EXISTENCIAS del reporte; requiere fecha de corte explícita."""
    from datetime import date
    from openpyxl import load_workbook
    date.fromisoformat(corte)
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb["EXISTENCIAS"]
        headers = next(ws.iter_rows(max_row=1, values_only=True))
        def col(name):
            return next(i for i,v in enumerate(headers) if normaliza(v)==normaliza(name))
        cols = [col(x) for x in ("Tienda","SubCategoría","Existencia Tienda",
                                 "Sugerido 7","Inversión (Precio Neto Sin Iva)")]
        agg = defaultdict(lambda:[0.0]*3)
        count=0
        for row in ws.iter_rows(min_row=2,values_only=True):
            vals=[row[i] if i<len(row) else None for i in cols]
            if not vals[0] or not vals[1]: continue
            key=tuple(normaliza(x) for x in vals[:2])
            for i,v in enumerate(vals[2:]):
                if isinstance(v,(int,float)): agg[key][i]+=v
                elif v not in (None,""): raise ValueError("Valor no numérico en EXISTENCIAS")
            count+=1
        if not count: raise ValueError("EXISTENCIAS vacía")
        with db:
            db.execute("DELETE FROM inventario WHERE corte=?",(corte,))
            db.executemany("INSERT INTO inventario VALUES (?,?,?,?,?,?)",
                [(corte,*key,*values) for key,values in agg.items()])
        return count
    finally:
        wb.close()

def posicionamiento(db, periodo, subcat, corte=None):
    tienda={a:(b,bool(c)) for a,b,c in db.execute("SELECT * FROM tienda")}
    reglas={a:(b,bool(c)) for a,b,c in db.execute("SELECT * FROM regla")}
    def cat(s):
        mapped=reglas.get(s)
        if reglas: return mapped[0] if mapped and mapped[1] else s
        return REGLAS.get(s,s)
    def store(t):
        return tienda.get(t,default_store(t) if not tienda else (t,False))
    agg=defaultdict(lambda:[0.0,0.0])
    inv=defaultdict(lambda:[0.0,0.0,0.0])
    excluidas=set()
    target=normaliza(subcat)
    for t,s,piezas,pesos in db.execute("SELECT tienda,subcat,piezas,pesos FROM detalle WHERE periodo=?", (periodo,)):
        if cat(s)!=target: continue
        g,active=store(t)
        if not active: excluidas.add(t);continue
        agg[g][0]+=piezas
        agg[g][1]+=pesos
    if corte:
        if not db.execute("SELECT 1 FROM inventario WHERE corte=? LIMIT 1",(corte,)).fetchone():
            raise ValueError("Corte de inventario no cargado")
        for t,s,ex,sug,monto in db.execute("SELECT tienda,subcat,existencia,sug7,inversion FROM inventario WHERE corte=?",(corte,)):
            if cat(s)!=target:continue
            g,active=store(t)
            if not active:excluidas.add(t);continue
            for i,v in enumerate((ex,sug,monto)):inv[g][i]+=v
    groups=set(agg)|set(inv)
    total=sum(v[1] for v in agg.values())
    rows=[]
    for g in sorted(groups,key=lambda g:(-agg.get(g,[0,0])[1],g)):
        p,pesos=agg.get(g,[0,0])
        ex,sug,monto=inv.get(g,[None,None,None])
        rows.append(dict(tienda=g,posicion=1+sum(other[1]>pesos for other in agg.values()),
            piezas=p,pesos=pesos,participacion=pesos/total if total else None,
            existencia=ex,sug7=sug,ddi=ex/sug if ex is not None and sug and sug>0 else None,
            monto=monto,meta=None,cumplimiento=None))
    return {"periodo":periodo,"corte_inventario":corte,"subcategoria":target,"filas":rows,
        "tiendas_excluidas":sorted(excluidas),"nota":"Conciliación de fuentes independientes; metas por tienda pendientes."}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",required=True,help="Ruta SQLite independiente, fuera del repositorio")
    subs=p.add_subparsers(dest="cmd",required=True)
    a=subs.add_parser("config");a.add_argument("archivo")
    a=subs.add_parser("detalle");a.add_argument("archivo");a.add_argument("periodo")
    a=subs.add_parser("inventario");a.add_argument("archivo");a.add_argument("corte")
    a=subs.add_parser("posicionamiento");a.add_argument("periodo");a.add_argument("subcategoria");a.add_argument("--corte")
    a=p.parse_args()
    with connect(a.db) as db:
        if a.cmd=="config": import_config(db,a.archivo); print("Configuración importada")
        elif a.cmd=="detalle": print(import_detalle(db,a.archivo,a.periodo))
        elif a.cmd=="inventario": print(import_inventario(db,a.archivo,a.corte))
        else: print(json.dumps(posicionamiento(db,a.periodo,a.subcategoria,a.corte),ensure_ascii=False,indent=2))
if __name__=="__main__":
    main()
