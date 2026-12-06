"""Importador aislado de las fuentes originales XLS/XLSX.
Crea una SQLite nueva; no sustituye días de otras extracciones ni toca producción.
Uso: python reportes_comerciales_fuentes.py ventas.xls existencia.xlsx 2026-09-28 salida.sqlite
Cada archivo de ventas constituye una extracción de alcance propio.
"""
import argparse
import math
import os
import sqlite3
import tempfile
from pathlib import Path
from datetime import date, datetime

def norm(x):
    return " ".join(str(x or "").upper().split())
def num(x):
    if x is None or str(x).strip() in ("","-"):return 0.0
    v=float(str(x).replace(",","").replace("$","").strip())
    if not math.isfinite(v):raise ValueError("Número inválido")
    return v
def ident(x):
    return str(int(x)) if isinstance(x,(int,float)) and int(x)==x else str(x or "").strip()

def load_sales(db, rows):
    it=iter(rows);dates=next(it);h=next(it);cols={};total=None
    for i in range(27,len(h),4):
        if not any(h[i:i+4]):continue
        if [norm(x) for x in h[i:i+4]]!=["VENTAS NETA PZS","DEV PZS","VENTA NETA EN $","VENTA COSTO"] or len(set(dates[i:i+4]))!=1:
            raise ValueError("Indicadores diarios incorrectos")
        if norm(dates[i])=="TOTAL":total=i;continue
        d=datetime.strptime(str(dates[i]).strip(),"%d/%m/%Y").date().isoformat()
        if d in cols:raise ValueError("Fecha duplicada")
        cols[d]=i
    fields=["TIENDA","ART PADRE","ID ART","LINEA PRICE","DIVISION","SECCION","CATEGORIA","SUB CATEGORIA","MARCA","MODELO","COLOR","CORRIDA","FAMILIA RLN","GRUPO RLN","CATALOGO MAYOR VIGENCIA","ESTATUS"]
    headers=[norm(x) for x in h];idx=[headers.index(x) for x in fields]
    if not cols or total is None:raise ValueError("Sin fechas o total")
    db.execute("CREATE TABLE ventas(fecha TEXT,tienda TEXT,padre TEXT,id TEXT,linea TEXT,division TEXT,seccion TEXT,categoria TEXT,subcat TEXT,marca TEXT,modelo TEXT,color TEXT,corrida TEXT,familia TEXT,grupo TEXT,catalogo TEXT,estatus TEXT,piezas REAL,dev REAL,pesos REAL,costo REAL)")
    n=0;count=0;sums=[0.0]*4;ref=None;batch=[]
    for r in it:
        if norm(r[0])=="TOTAL":
            if ref is not None:raise ValueError("Total duplicado")
            ref=[num(v) for v in r[total:total+4]];continue
        if not any(r):continue
        base=[ident(r[i]) if j in (1,2) else norm(r[i]) for j,i in enumerate(idx)]
        if not all(base[:3]):raise ValueError("Fila sin tienda o ID")
        n+=1
        for d,i in cols.items():
            v=[num(x) for x in r[i:i+4]]
            for j,x in enumerate(v):sums[j]+=x
            if any(v):batch.append([d,*base,*v]);count+=1
        if len(batch)>5000:
            db.executemany("INSERT INTO ventas VALUES ("+",".join("?"*21)+")",batch);batch=[]
    if batch:db.executemany("INSERT INTO ventas VALUES ("+",".join("?"*21)+")",batch)
    if not n or ref is None or any(abs(a-b)>max(.05,abs(b)*1e-9) for a,b in zip(sums,ref)):
        raise ValueError("Total de ventas no conciliado")
    db.execute("CREATE INDEX ix_ventas_fecha ON ventas(fecha)")
    return {"filas_origen":n,"movimientos":count,"fechas":sorted(cols),"total":sums,"referencia":ref}

def load_inventory(db,rows,corte):
    date.fromisoformat(corte)
    it=iter(rows);h=next(it);headers=[norm(x) for x in h]
    names=["TIENDA","ID_ART PADRE","ID_ART","DIVISIÓN","SECCIÓN","CATEGORÍA","SUBCATEGORÍA","MARCA","MODELO","COLOR","CORRIDA","FAMILIA","GRUPO","ESTATUS","EXISTENCIA TIENDA","EXISTENCIA TRÁNSITO","EXISTENCIA TOTAL","INVERSIÓN (PRECIO NETO SIN IVA)","SUGERIDO 7","SUGERIDO 21"]
    idx=[headers.index(x) for x in names]
    db.execute("CREATE TABLE inventario(corte TEXT,tienda TEXT,padre TEXT,id TEXT,division TEXT,seccion TEXT,categoria TEXT,subcat TEXT,marca TEXT,modelo TEXT,color TEXT,corrida TEXT,familia TEXT,grupo TEXT,estatus TEXT,existencia REAL,transito REAL,total REAL,inversion REAL,sug7 REAL,sug21 REAL)")
    n=0;skip=0;batch=[]
    for r in it:
        if not any(r):continue
        v=[r[i] if i<len(r) else None for i in idx]
        if not ident(v[1]) or not ident(v[2]) or norm(v[0]) in ("","-","TOTAL"):
            skip+=1;continue
        batch.append([corte,norm(v[0]),ident(v[1]),ident(v[2]),*[norm(x) for x in v[3:14]],*[num(x) for x in v[14:]]]);n+=1
        if len(batch)>5000:
            db.executemany("INSERT INTO inventario VALUES ("+",".join("?"*21)+")",batch);batch=[]
    if batch:db.executemany("INSERT INTO inventario VALUES ("+",".join("?"*21)+")",batch)
    if not n:raise ValueError("Inventario vacío")
    db.execute("CREATE INDEX ix_inventario_corte ON inventario(corte)")
    return {"registros":n,"omitidos":skip,"corte":corte}

def crear(ventas, inventario, corte, salida):
    import json
    import xlrd
    from openpyxl import load_workbook
    salida=Path(salida).resolve()
    if salida.exists():raise FileExistsError("La extracción debe tener su propia base; no se sobrescribe")
    salida.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(suffix=".sqlite",dir=salida.parent);os.close(fd)
    db=None
    try:
        db=sqlite3.connect(tmp)
        with db:
            book=xlrd.open_workbook(ventas,on_demand=True)
            try:
                sh=book.sheet_by_index(0)
                a=load_sales(db,(sh.row_values(r) for r in range(sh.nrows)))
            finally:book.release_resources()
            book=load_workbook(inventario,read_only=True,data_only=True)
            try:b=load_inventory(db,book.worksheets[0].iter_rows(values_only=True),corte)
            finally:book.close()
            report={"ventas":a,"inventario":b,"alcance":"Extracción independiente; no equivale necesariamente a compañía completa","fecha_corte":"Declarada por quien carga; requiere validación"}
            db.execute("CREATE TABLE auditoria (json TEXT NOT NULL)")
            db.execute("INSERT INTO auditoria VALUES (?)",(json.dumps(report,ensure_ascii=False),))
        db.close();db=None
        # Publicar sólo al concluir ambas cargas; no sobrescribir otro archivo.
        os.link(tmp,salida)
        return report
    finally:
        if db is not None:db.close()
        Path(tmp).unlink(missing_ok=True)

if __name__=="__main__":
    import json
    p=argparse.ArgumentParser()
    p.add_argument("ventas");p.add_argument("inventario");p.add_argument("corte");p.add_argument("salida")
    a=p.parse_args()
    print(json.dumps(crear(a.ventas,a.inventario,a.corte,a.salida),ensure_ascii=False,indent=2))
