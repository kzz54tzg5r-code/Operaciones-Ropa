"""Inicialización privada de metas: datos en variables de entorno de Render, no en Git.
Sólo completa claves ausentes. Las cargas posteriores autorizadas prevalecen.
No toca ventas, inventarios, histórico operativo ni imprime importes.
"""
import json,os,sqlite3,shutil,logging,math,re
from contextlib import closing
from reportes_scorecard_automatico import validate_metadata,canonical
from reportes_posicionamiento_metas import validate as validate_pos

ENV="RC_METAS_PRIVADAS_INICIALES"
POS_ENV="RC_POSICIONAMIENTO_CLASIFICACION_V2"
log=logging.getLogger("uvicorn.error")
def seed():
    raw=os.environ.get(ENV,"")
    revision=os.environ.get(POS_ENV,"")
    if not raw and not revision:return None
    if not raw:raw='{"scorecard":{"version":1,"metas":[],"modelos":[]},"posicionamiento":{}}'
    if len(raw)>65536:raise ValueError("Configuración de metas demasiado grande")
    d=json.loads(raw)
    if not isinstance(d,dict) or not {"scorecard","posicionamiento"}.issubset(d) or set(d)-{"scorecard","posicionamiento","metas_grupos"}:raise ValueError("Configuración de metas inválida")
    validate_metadata(d);validate_pos(d)
    if d["scorecard"]["modelos"]:raise ValueError("Sólo se inicializan metas")
    validate_groups(d.get("metas_grupos",{}))
    if revision:
        from reportes_posicionamiento_metas import ORDER
        if len(revision)>16384:raise ValueError("Revisión Posicionamiento demasiado grande")
        correction=json.loads(revision)
        if not isinstance(correction,dict) or not correction or len(correction)>120:raise ValueError("Revisión inválida")
        for month,targets in correction.items():
            if not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])",month) or not isinstance(targets,dict) or set(targets)!=set(ORDER) or any(type(x) not in (int,float) or not math.isfinite(x) or not 0<=x<1e10 for x in targets.values()):raise ValueError("Revisión Posicionamiento inválida")
        d["posicionamiento_v2"]=correction
    return d

def validate_groups(groups):
    if not isinstance(groups,dict) or len(groups)>60:raise ValueError("Grupos de metas inválidos")
    for key,values in groups.items():
        if not isinstance(key,str) or not re.fullmatch(r"20\d{2}/[RO]_[A-Z0-9._]+",key) or not isinstance(values,list) or len(values)!=12 or any(type(x) not in (int,float) or not math.isfinite(x) or not 0<=x<1e13 for x in values):raise ValueError("Meta de grupo inválida")

def apply(meta,initial):
    if not initial:return meta,0,0,0
    sc=dict(meta.get("scorecard",{}));sc.setdefault("version",1);sc.setdefault("metas",[]);sc.setdefault("modelos",[])
    key=lambda r:(r[0],r[1],canonical(r[2]))
    ms={key(r):r for r in sc["metas"]};n=p=conflicts=0
    for r in initial["scorecard"]["metas"]:
        k=key(r)
        if k not in ms:ms[k]=r;n+=1
        elif abs(ms[k][3]-r[3])>0.000001:conflicts+=1
    sc["metas"]=list(ms.values())
    pos=dict(meta.get("posicionamiento",{}))
    for month,row in initial["posicionamiento"].items():
        if month not in pos:pos[month]=row;p+=1
        elif any(pos[month].get(k)!=row.get(k) for k in ("metas_miles","participacion")):conflicts+=1
    groups=dict(meta.get("metas_grupos",{}));validate_groups(groups)
    for k,values in initial.get("metas_grupos",{}).items():
        if k not in groups:groups[k]=values;p+=1
        elif groups[k]!=values:conflicts+=1
    out=dict(meta,scorecard=sc,posicionamiento=pos,metas_grupos=groups)
    correction=initial.get("posicionamiento_v2",{})
    if correction and meta.get("posicionamiento_revision")!="LICENCIAS_BODY_V2":
        if not set(correction).issubset(pos):raise ValueError("Faltan participaciones de Posicionamiento")
        for month,targets in correction.items():
            pos[month]=dict(pos[month],metas_miles=targets,origen="SegmPerf / suma de subcategorías autorizadas; participación de referencia conservada")
            p+=1
        out["posicionamiento_revision"]="LICENCIAS_BODY_V2"
    validate_metadata(out);validate_pos(out)
    return out,n,p,conflicts
def initialize(dest):
    """Transacción corta exclusivamente en la tabla meta del SQLite comercial."""
    try:
        initial=seed()
        if not initial:return
        if not dest.is_file():
            log.info("RC_METAS_INICIAL: sin base; se completará con la primera carga")
            return
        if shutil.disk_usage(dest.parent).free<200*1024*1024:
            log.warning("RC_METAS_INICIAL: reserva insuficiente; no se modifica la base")
            return
        with closing(sqlite3.connect(dest,timeout=10)) as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT json FROM meta").fetchone()
            if not row:raise ValueError("Sin encabezado comercial")
            old=json.loads(row[0]);new,n,p,conflicts=apply(old,initial)
            if n or p:
                db.execute("UPDATE meta SET json=?",(json.dumps(new,ensure_ascii=False,allow_nan=False),))
            db.commit()
            # Confirmación posterior a la transacción, sin datos de ventas ni importes.
            verify=json.loads(db.execute("SELECT json FROM meta").fetchone()[0])
            months=sorted(verify.get("posicionamiento",{}))
            cia={f:len({r[0] for r in verify.get("scorecard",{}).get("metas",[]) if r[1]==f and r[2]=="CIA"}) for f in ("ROPA","OTROS")}
            log.info("RC_METAS_INICIAL: OK nuevas=%s periodos_nuevos=%s conflictos_conservados=%s cia_ropa=%s cia_ol=%s posicionamiento=%s grupos_anuales=%s",n,p,conflicts,cia["ROPA"],cia["OTROS"],",".join(months),len(verify.get("metas_grupos",{})))
    except (ValueError,KeyError,TypeError,IndexError,sqlite3.Error,OSError):
        log.error("RC_METAS_INICIAL: no se pudo incorporar configuración; base conservada")
