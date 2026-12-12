"""Enlace de DEV PZS ROPA desde la base comercial. Sólo lectura; no altera FIFO."""
import sqlite3,unicodedata,math
from pathlib import Path
from collections import defaultdict
from contextlib import closing

def key(value):
    v=" ".join(unicodedata.normalize("NFKD",str(value or "")).encode("ascii","ignore").decode().upper().split())
    return {"CENTRO":"CENTRO HISTORICO","OLIVAR":"OLIVAR DEL CONDE","MIRAVALLE":"GUADALAJARA MIRAVALLE","ATEMAJAC":"GUADALAJARA","GUADALAJARA ATEMAJAC":"GUADALAJARA","C.H":"CENTRO HISTORICO","CEN":"CENTRO HISTORICO"}.get(v,v)

def read(m,kind,period,start,end,result,fifo):
    from v372_dev_total_pending_patch import _belongs
    dest=Path(m.DATA_ROOT)/"reportes_comerciales_independiente"/"agregado.sqlite"
    if not dest.is_file() or kind not in ("all","day","week","month","year") or (kind!="all" and not period):return {}
    canon=getattr(m,"_normalize_store_value",lambda v:v)
    allowed={key(canon(r["store"])) for r in result.get("stores",[]) if r.get("store")}
    if not allowed:return {}
    try:
        with closing(sqlite3.connect(dest.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
            records=db.execute("SELECT fecha,tienda,SUM(dev) FROM v WHERE familia='ROPA' AND fecha>='2026-11-01' GROUP BY fecha,tienda").fetchall()
    except (sqlite3.Error,OSError):return {}
    fresh=defaultdict(float)
    for day,store,dev in records:
        st=key(canon(store))
        if st in allowed and _belongs({"date":day},kind,period,start,end):
            fresh[day,st]+=float(dev or 0)
    if not fresh:return {}
    # Replace only covered dates and stores; uncovered dates retain their FIFO.
    # Preserve recovery amounts and rates separately until SKU-level comparison is available.
    before=defaultdict(float);legacy=defaultdict(float);new=defaultdict(float)
    for r in fifo or ():
        day=str(r.get("date",""))[:10];st=key(canon(r.get("store")))
        if (day,st) in fresh:
            before[day,st]+=max(float(r.get("dev_pzs") or 0),0)
            legacy[st]+=max(float(r.get("dev_pzs") or 0),0)
    for (day,st),dev in fresh.items():new[st]+=max(dev,0)
    delta={st:new[st]-legacy[st] for st in new}
    mismatch=any(abs(max(v,0)-before[k])>.001 for k,v in fresh.items())
    return dict(delta=delta,days=sorted({day for day,_ in fresh}),dev=sum(new.values()),mismatch=mismatch,covered=len(fresh))
