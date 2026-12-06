"""Histórico comercial por alcance único. Importa extracciones SQLite conciliadas.
El importador original construye una extracción; este módulo la incorpora al
histórico, con reemplazo explícito de periodos y cortes. No mezclar alcances.
No se ejecuta contra la base operativa de producción.
"""
from datetime import date
from pathlib import Path
import sqlite3
import hashlib
import json

SCHEMAS={
"ventas":"fecha tienda padre id linea division seccion categoria subcat marca modelo color corrida familia grupo catalogo estatus piezas dev pesos costo".split(),
"inventario":"corte tienda padre id division seccion categoria subcat marca modelo color corrida familia grupo estatus existencia transito total inversion sug7 sug21".split()}
METRICS={"ventas":["piezas","dev","pesos","costo"],"inventario":["existencia","transito","total","inversion","sug7","sug21"]}

def incorporar(destino,extraccion,alcance,inicio,fin,corte,*,reemplazar=False):
    a,b,c=map(date.fromisoformat,(inicio,fin,corte))
    if a>b or not alcance.strip():raise ValueError("Periodo o alcance inválido")
    destino=Path(destino).resolve();extraccion=Path(extraccion).resolve()
    if destino==extraccion or not extraccion.is_file():raise ValueError("Extracción independiente requerida")
    digest=hashlib.file_digest(extraccion.open("rb"),"sha256").hexdigest()
    src=sqlite3.connect(extraccion.as_uri()+"?mode=ro",uri=True)
    db=sqlite3.connect(destino)
    try:
        if src.execute("PRAGMA quick_check").fetchone()[0]!="ok":raise ValueError("Extracción dañada")
        for t,cols in SCHEMAS.items():
            if [r[1] for r in src.execute("PRAGMA table_info("+t+")")]!=cols:
                raise ValueError("Esquema inesperado: "+t)
        n,vmin,vmax=src.execute("SELECT COUNT(*),MIN(fecha),MAX(fecha) FROM ventas").fetchone()
        if not n or not inicio<=vmin<=vmax<=fin:raise ValueError("Ventas fuera del periodo declarado")
        cuts=src.execute("SELECT DISTINCT corte FROM inventario").fetchall()
        if cuts!=[(corte,)]:raise ValueError("Corte de inventario no coincide")
        def totals(conn,t,where="",params=()):
            return conn.execute("SELECT COUNT(*),"+",".join("SUM("+m+")" for m in METRICS[t])+" FROM "+t+where,params).fetchone()
        source={t:totals(src,t) for t in SCHEMAS}
        db.execute("BEGIN IMMEDIATE")
        # Nunca adoptar una base ajena al módulo.
        existing={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if existing and not {"historial_config","cargas","ventas","inventario"}<=existing:
            raise ValueError("Destino no es un histórico comercial")
        db.execute("CREATE TABLE IF NOT EXISTS historial_config(alcance TEXT NOT NULL)")
        row=db.execute("SELECT alcance FROM historial_config").fetchone()
        if row and row[0]!=alcance:raise ValueError("Alcance distinto; utilizar otro histórico")
        if not row:db.execute("INSERT INTO historial_config VALUES (?)",(alcance,))
        db.execute("CREATE TABLE IF NOT EXISTS cargas(id INTEGER PRIMARY KEY,inicio TEXT,fin TEXT,corte TEXT,sha TEXT,activa INTEGER,control TEXT,creado TEXT DEFAULT CURRENT_TIMESTAMP)")
        for t,cols in SCHEMAS.items():
            db.execute("CREATE TABLE IF NOT EXISTS "+t+"("+",".join('"'+k+'" '+("REAL" if k in METRICS[t] else "TEXT") for k in cols)+")")
            db.execute("CREATE INDEX IF NOT EXISTS idx_hist_"+t+" ON "+t+"("+cols[0]+")")
        exact=db.execute("SELECT id,sha FROM cargas WHERE activa=1 AND inicio=? AND fin=? AND corte=?",(inicio,fin,corte)).fetchone()
        if exact and exact[1]==digest:
            db.rollback();return {"estado":"SIN_CAMBIOS","id":exact[0]}
        overlap=db.execute("SELECT id,inicio,fin,corte FROM cargas WHERE activa=1 AND (NOT(fin<? OR inicio>?) OR corte=?)",(inicio,fin,corte)).fetchall()
        if overlap and (not reemplazar or len(overlap)!=1 or tuple(overlap[0][1:])!=(inicio,fin,corte)):
            raise ValueError("Solapamiento de ventas o inventario; sólo reemplazo exacto autorizado")
        if overlap:
            db.execute("DELETE FROM ventas WHERE fecha BETWEEN ? AND ?",(inicio,fin))
            db.execute("DELETE FROM inventario WHERE corte=?",(corte,))
            db.execute("UPDATE cargas SET activa=0 WHERE id=?",(overlap[0][0],))
        for t,cols in SCHEMAS.items():
            cur=src.execute("SELECT * FROM "+t)
            while batch:=cur.fetchmany(4000):
                db.executemany("INSERT INTO "+t+" VALUES ("+",".join("?" for _ in cols)+")",batch)
        target={"ventas":totals(db,"ventas"," WHERE fecha BETWEEN ? AND ?",(inicio,fin)),
                "inventario":totals(db,"inventario"," WHERE corte=?",(corte,))}
        for t in SCHEMAS:
            if source[t][0]!=target[t][0] or any(abs(x-y)>max(.01,abs(x)*1e-9) for x,y in zip(source[t][1:],target[t][1:])):
                raise ValueError("Conciliación fallida: "+t)
        control={"estado":"INCORPORADO","alcance":alcance,"periodo":[inicio,fin],"corte":corte,"origen":source,"destino":target}
        cur=db.execute("INSERT INTO cargas(inicio,fin,corte,sha,activa,control) VALUES (?,?,?,?,1,?)",(inicio,fin,corte,digest,json.dumps(control)))
        db.commit()
        return dict(control,id=cur.lastrowid)
    except BaseException:
        db.rollback();raise
    finally:
        src.close();db.close()

def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        s=Path(td)/"src.sqlite";d=Path(td)/"hist.sqlite"
        with sqlite3.connect(s) as db:
            for t,cols in SCHEMAS.items():
                db.execute("CREATE TABLE "+t+"("+",".join(cols)+")")
                row=["2026-11-01"]+["X"]*(len(cols)-1)
                for m in METRICS[t]:row[cols.index(m)]=1
                db.execute("INSERT INTO "+t+" VALUES ("+",".join("?" for _ in cols)+")",row)
        args=(d,s,"ROPA-HOME","2026-11-01","2026-11-30","2026-11-01")
        assert incorporar(*args)["estado"]=="INCORPORADO"
        assert incorporar(*args)["estado"]=="SIN_CAMBIOS"
        try:incorporar(d,s,"ROPA-HOME","2026-10-01","2026-11-30","2026-11-01")
        except ValueError:pass
        else:raise AssertionError("Debe bloquear solapamiento")
        with sqlite3.connect(d) as db:assert db.execute("SELECT COUNT(*) FROM ventas").fetchone()[0]==1

if __name__=="__main__":
    selftest()
