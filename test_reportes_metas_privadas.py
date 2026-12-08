import os,json,sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
from reportes_metas_privadas import initialize,seed,apply,ENV,POS_ENV
from reportes_posicionamiento_metas import ORDER,STORES

def run():
    pos={"metas_miles":{s:1000 for s in ORDER},"participacion":{s:1/17 for s in STORES}}
    initial={"scorecard":{"version":1,"metas":[["2026-12","ROPA","CIA",120000,"prueba"],["2026-12","OTROS","CIA",30000,"prueba"]],"modelos":[]},"posicionamiento":{"2026-12":pos},"metas_grupos":{"2026/R_DAMA":[1000]*12,"2026/O_CALCETINES":[200]*12}}
    os.environ[ENV]=json.dumps(initial)
    try:
        assert seed()==initial
        old={"scorecard":{"version":1,"metas":[["2026-12","ROPA","CIA",150000,"revisada"]],"modelos":[]},"posicionamiento":{}}
        new,n,p,conflicts=apply(old,initial)
        assert (n,p,conflicts)==(1,3,1)
        assert new["scorecard"]["metas"][0][3]==150000
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"agregado.sqlite"
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE meta(json TEXT)")
                db.execute("INSERT INTO meta VALUES (?)",(json.dumps(old),))
                db.execute("CREATE TABLE v(x INTEGER)")
                db.execute("INSERT INTO v VALUES(999)")
                db.execute("CREATE TABLE i(x INTEGER)")
                db.execute("INSERT INTO i VALUES(123)")
                db.commit()
            initialize(path);initialize(path)
            with closing(sqlite3.connect(path)) as db:
                stored=json.loads(db.execute("SELECT json FROM meta").fetchone()[0])
                assert stored==new
                assert db.execute("SELECT x FROM v").fetchone()[0]==999
                assert db.execute("SELECT x FROM i").fetchone()[0]==123
            updated={s:2000 for s in ORDER}
            os.environ[POS_ENV]=json.dumps({"2026-12":updated})
            initialize(path)
            with closing(sqlite3.connect(path)) as db:
                new=json.loads(db.execute("SELECT json FROM meta").fetchone()[0])
                assert new["posicionamiento"]["2026-12"]["metas_miles"]==updated
                assert new["posicionamiento"]["2026-12"]["participacion"]==pos["participacion"]
                assert new["posicionamiento_revision"]=="LICENCIAS_BODY_V2"
                assert db.execute("SELECT x FROM v").fetchone()[0]==999
                assert db.execute("SELECT x FROM i").fetchone()[0]==123
            revised,n,p,conflicts=apply(new,seed());assert revised==new and n==0 and p==0
            os.environ.pop(POS_ENV)
            os.environ.pop(ENV)
            initialize(path)
            with closing(sqlite3.connect(path)) as db:
                assert json.loads(db.execute("SELECT json FROM meta").fetchone()[0])==new
    finally:os.environ.pop(ENV,None);os.environ.pop(POS_ENV,None)
    print("OK: metas automáticas persistentes; sin modificar ventas, inventario ni metas actualizadas")
if __name__=="__main__":run()
