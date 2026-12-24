"""Enlace de DEV PZS ROPA desde la base comercial. Sólo lectura; no altera FIFO."""
import sqlite3,unicodedata,math,json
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
            from reportes_recuperacion_fifo import KEY
            try:summary=json.loads(db.execute("SELECT json FROM meta").fetchone()[0]).get(KEY,{}).get("rows",[])
            except (sqlite3.Error,ValueError,AttributeError,TypeError):summary=[]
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
    actual_summary={}
    for r in summary:
        day,store,dev,rec,val,rv,unknown=r
        st=key(canon(store))
        if (day,st) in fresh and abs(max(fresh[day,st],0)-dev)<=.001:
            actual_summary[day,st]=[dev,rec,val,rv,unknown]
    combined=defaultdict(lambda:[0.,0.,0.,0.,0.])
    updated={st for day,st in actual_summary}
    for r in fifo or ():
        day=str(r.get("date",""))[:10];st=key(canon(r.get("store")))
        if st in updated and _belongs({"date":day},kind,period,start,end) and (day,st) not in actual_summary:
            for i,f in enumerate(("dev_pzs","converted_pieces","return_value","recovered_value")):combined[st][i]+=max(float(r.get(f) or 0),0)
        if (day,st) in fresh:
            before[day,st]+=max(float(r.get("dev_pzs") or 0),0)
            legacy[st]+=max(float(r.get("dev_pzs") or 0),0)
    for (day,st),dev in fresh.items():new[st]+=max(dev,0)
    delta={st:new[st]-legacy[st] for st in new}
    # Informar por tienda las diferencias, sin sustituir ni editar el FIFO.
    mismatches=defaultdict(list)
    covered_days=defaultdict(list)
    for (day,st),dev in fresh.items():
        covered_days[st].append(day)
        if (day,st) not in actual_summary and abs(max(dev,0)-before[day,st])>.001:
            mismatches[st].append(day)
    for (day,st),values in actual_summary.items():
        for i,v in enumerate(values):combined[st][i]+=v
    return dict(verified_by_store=dict(combined),delta=delta,days=sorted({day for day,_ in fresh}),dev=sum(new.values()),
                mismatch=bool(mismatches),covered=len(fresh),
                covered_by_store={st:sorted(days) for st,days in covered_days.items()},
                mismatch_by_store={st:sorted(days) for st,days in mismatches.items()})
