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
    "FRAGANCIA", "SET DE PERFUME", "SET DE FRAGANCIAS", "SET DE PERFUMERIA")})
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

def posicionamiento(db, periodo, subcat):
    tienda={a:(b,bool(c)) for a,b,c in db.execute("SELECT * FROM tienda")}
    reglas={a:(b,bool(c)) for a,b,c in db.execute("SELECT * FROM regla")}
    conf=bool(reglas)
    agg=defaultdict(lambda:[0.0]*5)
    excluidas=set()
    for t,s,s2,*values in db.execute("SELECT tienda,subcat,subcat2,piezas,pesos,existencia,sug7,monto FROM detalle WHERE periodo=?", (periodo,)):
        mapped=reglas.get(s)
        cat=(mapped[0] if mapped and mapped[1] else (s2 or s)) if conf else REGLAS.get(s,s2 or s)
        if cat!=normaliza(subcat): continue
        g,active=tienda.get(t,default_store(t) if not tienda else (t,False))
        if not active:
            excluidas.add(t); continue
        for i,v in enumerate(values): agg[g][i]+=v
    total=sum(v[1] for v in agg.values())
    rows=[]
    for g,v in sorted(agg.items(), key=lambda item:(-item[1][1],item[0])):
        p,pesos,ex,sug,monto=v
        rows.append(dict(tienda=g,posicion=1+sum(other[1]>pesos for other in agg.values()),
            piezas=p, pesos=pesos, participacion=pesos/total if total else None,
            existencia=ex if (ex or sug) else None, sug7=sug if (ex or sug) else None, ddi=ex/sug if sug>0 else None, monto=monto if monto else None,
            meta=None,cumplimiento=None))
    return {"periodo":periodo,"subcategoria":normaliza(subcat),"filas":rows,
        "tiendas_excluidas":sorted(excluidas),
        "nota":"Prueba con DETALLE; inventario en cero se trata como no conciliado. Metas por tienda pendientes de validación; no se usan metas de compañía como tienda."}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",required=True,help="Ruta SQLite independiente, fuera del repositorio")
    subs=p.add_subparsers(dest="cmd",required=True)
    a=subs.add_parser("config");a.add_argument("archivo")
    a=subs.add_parser("detalle");a.add_argument("archivo");a.add_argument("periodo")
    a=subs.add_parser("posicionamiento");a.add_argument("periodo");a.add_argument("subcategoria")
    a=p.parse_args()
    with connect(a.db) as db:
        if a.cmd=="config": import_config(db,a.archivo); print("Configuración importada")
        elif a.cmd=="detalle": print(import_detalle(db,a.archivo,a.periodo))
        else: print(json.dumps(posicionamiento(db,a.periodo,a.subcategoria),ensure_ascii=False,indent=2))
if __name__=="__main__":
    main()
