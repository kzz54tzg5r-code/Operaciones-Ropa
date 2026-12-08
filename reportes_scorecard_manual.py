"""Captura manual de FINDE y 3x2, separada del cierre original.
Los puntos son informativos y siguen las fórmulas del Excel revisado.
No recalcula el score, ranking ni total publicado mientras existan reglas en conflicto.
"""
import copy,json,math,re,sqlite3,shutil
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from html import escape
from urllib.parse import urlencode

def context(d,v,norm):
    if v["rol"]!="Supervisor":return None
    metric="FINDE" if d["tipo"]=="ropa" else "3x2"
    t=v["tabla"]
    matches=[]
    for i,(row,kind) in enumerate(t["rows"]):
        label=norm(row[0])
        if metric=="FINDE" and "RESULTADO FINDE" in label and "3X2" not in label:matches.append(i)
        if metric=="3x2" and "3X2" in label and "RESULTADO FINDE" in label:matches.append(i)
    if len(matches)!=1:return None
    return dict(metric=metric,index=matches[0],stores=t["h"][1:-1],original=t["rows"][matches[0]][0][1:-1],sha=d.get("sha256",""))

def connect(root):
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    db=sqlite3.connect(root/"capturas_manuales.sqlite",timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS capturas(id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, periodo TEXT NOT NULL, fuente TEXT NOT NULL, metric TEXT NOT NULL, actor TEXT NOT NULL, fecha TEXT NOT NULL, datos TEXT NOT NULL)")
    db.execute("CREATE INDEX IF NOT EXISTS captura_clave ON capturas(tipo,periodo,fuente,metric,id)")
    return db

def latest(root,d,ctx):
    if not ctx or not (root/"capturas_manuales.sqlite").is_file():return dict(revision=0,valores={},fecha="",actor="")
    with closing(connect(root)) as db:
        row=db.execute("SELECT id,datos,fecha,actor FROM capturas WHERE tipo=? AND periodo=? AND fuente=? AND metric=? ORDER BY id DESC LIMIT 1",(d["tipo"],d["periodo"],ctx["sha"],ctx["metric"])).fetchone()
    return dict(revision=row[0],valores=json.loads(row[1]),fecha=row[2],actor=row[3]) if row else dict(revision=0,valores={},fecha="",actor="")

def save(root,d,ctx,payload,actor):
    if not ctx or not ctx["sha"]:raise ValueError("No hay una fila manual reconocida")
    if not isinstance(payload,dict) or payload.get("fuente")!=ctx["sha"]:raise ValueError("El Excel cambió; vuelve a abrir el reporte")
    vals=payload.get("valores");rev=payload.get("revision")
    if type(rev) is not int or not isinstance(vals,dict) or set(vals)!=set(ctx["stores"]):raise ValueError("Captura incompleta o tiendas incorrectas")
    clean={}
    for store,val in vals.items():
        if val is None:continue
        if type(val) not in (float,int) or not math.isfinite(val) or abs(val)>1000000:raise ValueError("Resultado inválido para "+store)
        clean[store]=round(val,4)
    if shutil.disk_usage(root).free<200*1024*1024:raise ValueError("Espacio insuficiente para proteger Operativo")
    with closing(connect(root)) as db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT id FROM capturas WHERE tipo=? AND periodo=? AND fuente=? AND metric=? ORDER BY id DESC LIMIT 1",(d["tipo"],d["periodo"],ctx["sha"],ctx["metric"])).fetchone()
        if rev!=(row[0] if row else 0):raise ValueError("Otra captura modificó este cierre; actualiza antes de guardar")
        cur=db.execute("INSERT INTO capturas(tipo,periodo,fuente,metric,actor,fecha,datos) VALUES(?,?,?,?,?,?,?)",(d["tipo"],d["periodo"],ctx["sha"],ctx["metric"],actor,datetime.now(timezone.utc).isoformat(),json.dumps(clean,ensure_ascii=False,allow_nan=False)))
        db.commit();return cur.lastrowid

def points(metric,v):
    return (30 if metric=="FINDE" else 20) if v>39 else 10 if v>19 else 0

def matrix(v,ctx,record):
    if not ctx:return v["tabla"]
    t=copy.deepcopy(v["tabla"]);rows=t["rows"];i=ctx["index"];vals=record["valores"];label=ctx["metric"]
    source=list(rows[i][0]);source[0]+=" · ORIGINAL EXCEL"
    rows[i]=[source,rows[i][1]]
    manual=[vals.get(s) for s in ctx["stores"]]
    extra=[
      ([label+" · RESULTADO MANUAL",*[f"{a:g}%" if a is not None else "Pendiente" for a in manual],None],"total"),
      ([label+" · PUNTOS SEGÚN FÓRMULA ORIGINAL (REVISIÓN)",*[str(points(label,a)) if a is not None else None for a in manual],None],""),
    ]
    rows[i+1:i+1]=extra
    t["note"]="SCORECARD · Captura manual separada. Cumplimiento, ranking y ponderaciones publicados siguen siendo los del Excel original."
    return t

def panel(d,v,ctx,record,can_write):
    if not ctx:return ""
    metric=ctx["metric"];vals=record["valores"];n=len(vals);count=len(ctx["stores"])
    html='<section class=panel><h2>Captura manual · '+escape(metric)+'</h2><p>'+str(n)+' de '+str(count)+' tiendas capturadas. El resultado original se conserva. Los puntos son informativos; el cumplimiento y ranking del Excel no se recalculan.</p>'
    if metric=="3x2":html+='<p class=notice>El Excel dice ponderación 10%, pero su fórmula otorga hasta 20 puntos. Pendiente de autorizar criterio definitivo.</p>'
    if record["fecha"]:html+='<p class=muted>Última edición: '+escape(record["fecha"])+' · '+escape(record["actor"])+'</p>'
    if not can_write:return html+'<p>Consulta de resultados manuales.</p></section>'
    html+='<details><summary><b>Editar resultados por tienda (%)</b></summary><form id=scoremanual><div class=scroll><table><thead><tr><th>Tienda</th><th>Original Excel</th><th>Resultado manual (%)</th></tr></thead><tbody>'
    for j,s in enumerate(ctx["stores"]):
        value=vals.get(s,"");old=ctx["original"][j]
        html+='<tr><td>'+escape(s)+'</td><td>'+escape(str(old if old is not None else "—"))+'</td><td><input aria-label="'+escape(s,quote=True)+'" data-store="'+escape(s,quote=True)+'" type=number step=0.0001 value="'+escape(str(value),quote=True)+'" placeholder="Pendiente" style="width:120px;max-width:100%"></td></tr>'
    url="/api/reportes-comerciales/scorecard/manual?"+urlencode(dict(tipo=d["tipo"],periodo=d["periodo"],vista=d["vistas"].index(v)))
    html+='</tbody></table></div><p>Escribe 40 para 40%; 0 es un resultado válido. Vacío = pendiente.</p><button type=submit>Guardar resultados</button><p id=scoremanualstatus role=status></p></form></details></section>'
    config=json.dumps(dict(url=url,revision=record["revision"],fuente=ctx["sha"])).replace("<","\\u003c")
    return html+"""<script>(function(){const cfg="""+config+""";const f=document.getElementById('scoremanual');if(!f)return;f.onsubmit=async e=>{e.preventDefault();const b=f.querySelector('button'),s=document.getElementById('scoremanualstatus');b.disabled=true;try{const valores=Object.create(null);f.querySelectorAll('[data-store]').forEach(x=>{valores[x.dataset.store]=x.value===''?null:Number(x.value)});const r=await fetch(cfg.url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({revision:cfg.revision,fuente:cfg.fuente,valores})});const j=await r.json();if(!r.ok){s.textContent=j.detail||'No se guardó';return}location.reload()}catch(err){s.textContent='No se pudo guardar; revisa tu conexión.'}finally{b.disabled=false}}})();</script>"""
