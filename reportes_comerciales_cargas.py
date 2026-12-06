"""Cargas comerciales independientes, versión de laboratorio.

Una extracción por alcance. Las ventas se versionan por intervalo completo y
el inventario por fecha de corte. Nunca sobrescribir la base operativa.
"""
from datetime import date, timedelta
from pathlib import Path
from contextlib import closing
import hashlib
import json
import sqlite3
import tempfile
from reportes_comerciales_historico import SCHEMAS, METRICS

def _days(a,b):
    return [(a+timedelta(days=i)).isoformat() for i in range((b-a).days+1)]

def _totals(db,t,clause="",args=()):
    return db.execute("SELECT COUNT(*),"+",".join("COALESCE(SUM("+m+"),0)" for m in METRICS[t])+" FROM "+t+clause,args).fetchone()

def incorporar(destino,extraccion,tipo,alcance,inicio,fin,*,sha,auditoria,actor="laboratorio",reemplazar=False):
    if tipo not in SCHEMAS:raise ValueError("Tipo de carga inválido")
    a,b=map(date.fromisoformat,(inicio,fin))
    if a>b or not alcance.strip():raise ValueError("Periodo o alcance inválido")
    if tipo=="inventario" and a!=b:raise ValueError("Inventario requiere un único corte")
    if tipo=="ventas" and auditoria.get("fechas")!=_days(a,b):raise ValueError("La cobertura de fechas de la fuente no coincide con el intervalo declarado")
    if tipo=="inventario" and auditoria.get("corte")!=inicio:raise ValueError("Corte de inventario distinto al declarado")
    destino=Path(destino).resolve();extraccion=Path(extraccion).resolve()
    if destino==extraccion or not extraccion.is_file():raise ValueError("Extracción independiente requerida")
    with closing(sqlite3.connect(extraccion.as_uri()+"?mode=ro",uri=True)) as src,closing(sqlite3.connect(destino,timeout=30)) as db:
        cols=SCHEMAS[tipo];metricas=METRICS[tipo];field=cols[0]
        if src.execute("PRAGMA quick_check").fetchone()[0]!="ok":raise ValueError("Extracción dañada")
        if [r[1] for r in src.execute("PRAGMA table_info("+tipo+")")]!=cols:raise ValueError("Esquema inesperado")
        original=_totals(src,tipo)
        if not original[0]:raise ValueError("Extracción vacía")
        if src.execute("SELECT 1 FROM "+tipo+" WHERE "+field+" IS NULL OR "+field+"<? OR "+field+">? LIMIT 1",(inicio,fin)).fetchone():
            raise ValueError("Registros fuera del periodo")
        with db:
            db.execute("BEGIN IMMEDIATE")
            existing={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if existing and not {"comercial_cargas_config","comercial_cargas","ventas","inventario"}<=existing:
                raise ValueError("Destino no es un histórico de cargas independientes")
            db.execute("CREATE TABLE IF NOT EXISTS comercial_cargas_config(alcance TEXT NOT NULL)")
            prev=db.execute("SELECT alcance FROM comercial_cargas_config").fetchone()
            if prev and prev[0]!=alcance:raise ValueError("Alcance distinto; no mezclar extracciones")
            if not prev:db.execute("INSERT INTO comercial_cargas_config VALUES (?)",(alcance,))
            db.execute("CREATE TABLE IF NOT EXISTS comercial_cargas(id INTEGER PRIMARY KEY,tipo TEXT NOT NULL,inicio TEXT NOT NULL,fin TEXT NOT NULL,sha TEXT NOT NULL,actor TEXT NOT NULL,activa INTEGER NOT NULL,control TEXT NOT NULL,creado TEXT DEFAULT CURRENT_TIMESTAMP)")
            for t,cs in SCHEMAS.items():
                db.execute("CREATE TABLE IF NOT EXISTS "+t+"("+",".join('"'+k+'" '+("REAL" if k in METRICS[t] else "TEXT") for k in cs)+")")
                db.execute("CREATE INDEX IF NOT EXISTS comercial_ix_"+t+" ON "+t+"("+cs[0]+")")
            from reportes_comerciales_privado import bloqueado
            if bloqueado(db,inicio,fin):raise ValueError("Periodo cerrado; requiere reapertura autorizada")
            overlap=db.execute("SELECT id,inicio,fin,sha FROM comercial_cargas WHERE activa=1 AND tipo=? AND NOT(fin<? OR inicio>?)",(tipo,inicio,fin)).fetchall()
            if len(overlap)==1 and tuple(overlap[0][1:])==(inicio,fin,sha):
                return {"estado":"SIN_CAMBIOS","id":overlap[0][0],"tipo":tipo}
            if overlap and (not reemplazar or len(overlap)!=1 or tuple(overlap[0][1:3])!=(inicio,fin)):
                raise ValueError("Solapamiento: sólo se admite sustitución exacta del periodo")
            if overlap:
                db.execute("DELETE FROM "+tipo+" WHERE "+field+" BETWEEN ? AND ?",(inicio,fin))
                db.execute("UPDATE comercial_cargas SET activa=0 WHERE id=?",(overlap[0][0],))
            cur=src.execute("SELECT * FROM "+tipo)
            while batch:=cur.fetchmany(3000):
                db.executemany("INSERT INTO "+tipo+" VALUES ("+",".join("?" for _ in cols)+")",batch)
            after=_totals(db,tipo," WHERE "+field+" BETWEEN ? AND ?",(inicio,fin))
            if original[0]!=after[0] or any(abs(x-y)>max(.01,abs(x)*1e-9) for x,y in zip(original[1:],after[1:])):
                raise ValueError("Conciliación fallida")
            control=dict(estado="INCORPORADO",tipo=tipo,alcance=alcance,periodo=[inicio,fin],origen=original,destino=after,auditoria=auditoria)
            row=db.execute("INSERT INTO comercial_cargas(tipo,inicio,fin,sha,actor,activa,control) VALUES (?,?,?,?,?,1,?)",(tipo,inicio,fin,sha,actor,json.dumps(control,ensure_ascii=False)))
            return dict(control,id=row.lastrowid)

def importar(archivo,destino,tipo,alcance,inicio,fin,*,actor="laboratorio",reemplazar=False):
    """Parsear un archivo original en staging y publicar sólo si concilia."""
    from reportes_comerciales_fuentes import load_sales,load_inventory
    source=Path(archivo)
    with source.open("rb") as f:sha=hashlib.file_digest(f,"sha256").hexdigest()
    if tipo not in SCHEMAS:raise ValueError("Tipo inválido")
    if tipo=="ventas" and source.suffix.lower() not in {".xls",".xlsx"}:raise ValueError("Formato de ventas inválido")
    if tipo=="inventario" and source.suffix.lower()!=".xlsx":raise ValueError("Inventario requiere XLSX")
    with tempfile.TemporaryDirectory(prefix="comercial-carga-") as temp:
        stage=Path(temp)/"stage.sqlite"
        with closing(sqlite3.connect(stage)) as db,db:
            if source.suffix.lower()==".xls":
                import xlrd
                book=xlrd.open_workbook(str(source),on_demand=True)
                try:
                    sheet=book.sheet_by_index(0)
                    audit=load_sales(db,(sheet.row_values(r) for r in range(sheet.nrows)))
                finally:book.release_resources()
            else:
                from openpyxl import load_workbook
                book=load_workbook(source,read_only=True,data_only=True,keep_links=False)
                try:
                    rows=book.worksheets[0].iter_rows(values_only=True)
                    audit=load_sales(db,rows) if tipo=="ventas" else load_inventory(db,rows,inicio)
                finally:book.close()
        return incorporar(destino,stage,tipo,alcance,inicio,fin,sha=sha,auditoria=audit,actor=actor,reemplazar=reemplazar)

def cobertura(db,tipo,inicio,fin):
    """Cobertura declarada, incluso si un día no tuvo movimientos."""
    a,b=map(date.fromisoformat,(inicio,fin))
    if a>b:return False
    intervals=db.execute("SELECT inicio,fin FROM comercial_cargas WHERE activa=1 AND tipo=? AND NOT(fin<? OR inicio>?)",(tipo,inicio,fin)).fetchall()
    known=set()
    for x,y in intervals:known.update(_days(max(a,date.fromisoformat(x)),min(b,date.fromisoformat(y))))
    return set(_days(a,b))<=known

def selftest():
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)/"origen.sqlite";dest=Path(tmp)/"historico.sqlite"
        with closing(sqlite3.connect(p)) as db,db:
            for t,cols in SCHEMAS.items():
                db.execute("CREATE TABLE "+t+"("+",".join(cols)+")")
                r=["2026-11-01"]+["X"]*(len(cols)-1)
                for m in METRICS[t]:r[cols.index(m)]=1
                db.execute("INSERT INTO "+t+" VALUES ("+",".join("?" for _ in cols)+")",r)
        a,b="2026-11-01","2026-11-30"
        opts=dict(sha="v1",auditoria={"fechas":_days(date.fromisoformat(a),date.fromisoformat(b))})
        assert incorporar(dest,p,"ventas","ROPA-HOME",a,b,**opts)["estado"]=="INCORPORADO"
        assert incorporar(dest,p,"ventas","ROPA-HOME",a,b,**opts)["estado"]=="SIN_CAMBIOS"
        assert incorporar(dest,p,"inventario","ROPA-HOME",a,a,sha="i1",auditoria={"corte":a})["estado"]=="INCORPORADO"
        with closing(sqlite3.connect(dest)) as db:
            assert cobertura(db,"ventas",a,b)
            assert not cobertura(db,"ventas",a,"2026-12-01")
            assert db.execute("SELECT COUNT(*) FROM ventas").fetchone()[0]==1
            assert db.execute("SELECT COUNT(*) FROM inventario").fetchone()[0]==1
        try:incorporar(dest,p,"ventas","OTRO",a,b,**opts)
        except ValueError:pass
        else:raise AssertionError("Debe bloquear alcance distinto")
        opts["sha"]="v2"
        try:incorporar(dest,p,"ventas","ROPA-HOME",a,b,**opts)
        except ValueError:pass
        else:raise AssertionError("Debe exigir sustitución explícita")
        assert incorporar(dest,p,"ventas","ROPA-HOME",a,b,reemplazar=True,**opts)["estado"]=="INCORPORADO"
        with closing(sqlite3.connect(dest)) as db:
            assert db.execute("SELECT COUNT(*) FROM ventas").fetchone()[0]==1
            assert db.execute("SELECT COUNT(*) FROM inventario").fetchone()[0]==1
if __name__=="__main__":selftest()
