"""Menú de áreas y consultas comerciales privadas. No comparte tablas con Operativo.
Carga agregada validada desde el paquete local; nunca recibe bases SQLite externas.
"""
from datetime import date,timedelta
from reportes_periodo_vigente import resolve as resolve_period,today as local_today
from pathlib import Path
from html import escape
from urllib.parse import urlencode,quote
from contextlib import closing
from io import BytesIO
import gzip,json,math,os,sqlite3,shutil,tempfile,threading
from fastapi import Request,HTTPException
from fastapi.responses import HTMLResponse,Response,RedirectResponse
from starlette.concurrency import run_in_threadpool

READ=("superadmin","admin","director")
WRITE=("superadmin","admin")
REPORTS={"ejecutivo":"Centro Ejecutivo","posicionamiento":"Posicionamiento · OL","posicionamiento_v2":"Posicionamiento V2 · OL","lenceria_semanal":"Lencería · Ropa","calcetas":"Calcetas · OL","disney":"Disney","basicos":"Básicos Otoño · Ropa","levis":"Levi's · Ropa","proyecciones":"Proyecciones"}
FIXED_FAMILY={"posicionamiento":"OTROS","posicionamiento_v2":"OTROS","lenceria_semanal":"ROPA","calcetas":"OTROS","basicos":"ROPA","levis":"ROPA"}
REMOVED={"ropa_mensual","lenceria_mensual"}
def report_family(r,f):
    if r in FIXED_FAMILY:return FIXED_FAMILY[r]
    if r in ("disney","proyecciones"):return "OTROS" if f=="OTROS" else "ROPA"
    return f
MAX_COMPRESSED=16*1024*1024
MAX_EXPANDED=160*1024*1024
RESERVE=200*1024*1024
LOCK=threading.Lock()
HEADERS={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","X-Robots-Tag":"noindex","Referrer-Policy":"same-origin","X-Frame-Options":"DENY"}
CSS="""*{box-sizing:border-box}body{margin:0;font:14px Arial,sans-serif;color:#19365c;background:#eef1f6}header{background:#19365c;color:white;padding:14px 20px;display:flex;align-items:center;justify-content:space-between;gap:10px}header a{color:white}main{max-width:1450px;margin:auto;padding:16px}h1{font-size:24px;margin:12px 0}h2{font-size:17px}nav{display:flex;gap:6px;overflow:auto;padding:9px 0}a,button,select,input{font:inherit}a.btn,button{display:inline-block;padding:9px 13px;border:1px solid #b5c4d5;border-radius:6px;background:white;color:#19365c;text-decoration:none;white-space:nowrap;cursor:pointer}.primary,button{background:#19365c!important;color:white!important}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:12px}.panel{background:white;border:1px solid #c8d2df;padding:16px;border-radius:8px;min-width:0;margin:8px 0}.hero{padding:24px;text-align:center}.hero h2{font-size:26px}.hero a{display:block;margin-top:20px}.notice{background:#fff4d7;padding:12px;color:#745111;margin:9px 0}.muted{font-size:12px;color:#586e87}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:8px}.card{background:white;border-top:4px solid #006568;padding:10px;overflow-wrap:anywhere}.card b{display:block;font-size:22px;margin-top:7px}.filters{display:flex;flex-wrap:wrap;align-items:end;gap:8px}label{display:grid;gap:4px;font-weight:bold;font-size:12px;min-width:0}input,select{padding:8px;border:1px solid #b5c4d5;max-width:100%}.scroll{max-width:100%;overflow:auto;max-height:430px}table{width:100%;border-collapse:collapse;font-size:12px}td,th{padding:6px;border:1px solid #c2d0e0;text-align:right;white-space:nowrap}td:first-child,th:first-child{text-align:left}th{background:#b4c6e7;position:sticky;top:0}tr:nth-child(even){background:#f4f6f9}@media(max-width:600px){main{padding:9px}.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.card b{font-size:18px}.filters label{flex:1 1 42%}h1{font-size:20px}}
/* Filtros de reportes: evita el ancho intrínseco de los controles nativos. */
.filters > *{min-width:0;max-width:100%}
.filters label{grid-template-columns:minmax(0,1fr)}
.filters input:not([type=checkbox]):not([type=radio]):not([type=hidden]),.filters select{box-sizing:border-box;min-width:0;max-width:100%}
.filters[hidden],.filters > [hidden]{display:none!important}
@media (max-width:700px), (max-width:950px) and (pointer:coarse){
  .filters{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));align-items:end;gap:10px}
  .filters label{font-size:13px;line-height:1.25;overflow-wrap:anywhere}
  .filters input:not([type=checkbox]):not([type=radio]):not([type=hidden]),.filters select{
    display:block;width:100%;min-width:0;min-height:44px;font-size:16px;line-height:1.25;
    padding:8px 10px;border-radius:6px;background-color:#fff;color:#19365c;
  }
  .filters select{
    -webkit-appearance:none;appearance:none;padding-right:28px;
    background-image:linear-gradient(45deg,transparent 50%,#19365c 50%),linear-gradient(135deg,#19365c 50%,transparent 50%);
    background-position:right 15px center,right 10px center;background-size:5px 5px;background-repeat:no-repeat;
    text-overflow:ellipsis;
  }
  .filters input[type=date]::-webkit-date-and-time-value,
  .filters input[type=month]::-webkit-date-and-time-value,
  .filters input[type=week]::-webkit-date-and-time-value{min-width:0;text-align:left}
  .filters input:focus-visible,.filters select:focus-visible,.filters button:focus-visible,.filters a.btn:focus-visible{outline:2px solid #1769e8;outline-offset:2px}
  .filters > button,.filters > a.btn{display:flex;align-items:center;justify-content:center;width:100%;min-height:44px;white-space:normal;overflow-wrap:anywhere;text-align:center;padding:8px;font-size:14px;line-height:1.25}
  .filters input[type=checkbox],.filters input[type=radio]{flex:none;max-width:100%}
}
@media (max-width:350px){.filters{grid-template-columns:minmax(0,1fr)}}

/* iOS WebKit puede sumar el padding y el borde al ancho declarado de fechas.
   El contenedor dibuja la caja; el input nativo no añade ancho. */
.filters .rc-calendar{display:contents}
@media (max-width:700px), (max-width:950px) and (pointer:coarse){
  .filters.panel{padding:12px;gap:8px}
  .filters label{overflow:hidden}
  .filters label input:focus-visible,.filters label select:focus-visible{outline-offset:-2px}
  .filters input:is([type=date],[type=month],[type=week],[type=datetime-local]){
    -webkit-appearance:none;appearance:none;
    box-sizing:border-box;display:block;width:100%;inline-size:100%;
    min-width:0;min-inline-size:0;max-width:100%;max-inline-size:100%;
    height:44px;min-height:44px;margin:0;padding:0;border:0;
    border-radius:6px;box-shadow:inset 0 0 0 1px #b5c4d5;
    overflow:hidden;text-overflow:ellipsis;text-align:left;
  }
  .filters input:is([type=date],[type=month],[type=week],[type=datetime-local])::-webkit-date-and-time-value{
    min-width:0;max-width:100%;margin:0;padding:0;text-align:left;text-indent:10px
  }
  .filters input:is([type=date],[type=month],[type=week],[type=datetime-local])::-webkit-datetime-edit{min-width:0;padding:0 0 0 10px}
  .filters .rc-calendar{
    box-sizing:border-box;display:grid;grid-template-columns:minmax(0,1fr);align-items:center;
    width:100%;min-width:0;max-width:100%;height:44px;padding:0 10px;
    border:1px solid #b5c4d5;border-radius:6px;background:#fff;overflow:hidden;
  }
  .filters .rc-calendar input:is([type=date],[type=month],[type=week],[type=datetime-local]){
    width:100%;max-width:100%;height:42px;min-height:42px;padding:0;border:0;
    background:transparent;box-shadow:none;border-radius:0;outline:none;
  }
  .filters .rc-calendar input::-webkit-date-and-time-value{margin:0;padding:0;min-width:0;text-indent:0}
  .filters .rc-calendar input::-webkit-datetime-edit{padding:0;min-width:0}
  .filters .rc-calendar input::-webkit-calendar-picker-indicator{margin:0;padding:0}
  .filters .rc-calendar:focus-within{outline:2px solid #1769e8;outline-offset:-2px}
}
@media print{header,nav,form,button,.no-print{display:none!important}.scroll{max-height:none}body{background:white}}"""
def e(v):return escape(str(v),quote=True)
def html(title,body):
    area_menu=title=="Seleccionar área"
    brand='<div class="or-ui-brand"><img src="/static/price_shoes_white.svg?v=403" alt="Price Shoes"><div><b>Operaciones Ropa</b><small>'+('Áreas de trabajo' if area_menu else 'Reportes comerciales')+'</small></div></div>'
    return HTMLResponse('<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#123b73"><title>'+e(title)+'</title><style>'+CSS+'</style><link rel="stylesheet" href="/static/ui_responsive_v501.css?v=501"><link rel="stylesheet" href="/static/ui_mobile_v503.css?v=511"></head><body class="or-ui-commercial'+(' or-ui-area-menu' if area_menu else '')+'"><header>'+brand+('' if area_menu else '<a class="or-ui-menu-link" href="/menu">Menú principal</a>')+'</header><main>'+body+'</main><script src="/static/pwa_install.js"></script><script defer src="/static/ui_responsive_v501.js?v=511"></script><script defer src="/static/ui_mobile_v503.js?v=511"></script></body></html>',headers=HEADERS)
def write_block(u):
    if u.get("must_change_password"):return "Actualiza tu contraseña"
    if u.get("view_role") or u.get("real_role",u["role"])!=u["role"]:return "Vista temporal activa. Vuelve a tu rol real desde Operativo."
    if u["role"] not in WRITE:return "La sesión actual es de consulta. Se necesita Administrador o Super Administrador."
    return ""
def actor(m,request,write=False):
    u=m.require_user(request,WRITE if write else READ)
    if u.get("must_change_password"):raise HTTPException(403,"Actualiza tu contraseña")
    if write and write_block(u):raise HTTPException(403,write_block(u))
    return u
def access_panel(u):
    role={"superadmin":"Super Administrador","admin":"Administrador","director":"Director"}
    msg=write_block(u)
    status="Sesión: "+role.get(u["role"],u["role"])
    if msg:status+=" · "+msg
    else:status+=" · Carga habilitada"
    return '<section class=panel style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin:0 0 8px"><div><b>Administración de Reportes</b><br><small>'+e(status)+'</small></div><a class="btn primary" href="/reportes-comerciales/administracion">Administración / Cargar datos</a></section>'
def menu(m,request):
    u=m.current_user(request)
    if not u or u.get("must_change_password"):return RedirectResponse("/?area=operativo",status_code=303,headers=HEADERS)
    m.require_user(request)
    if u["role"] not in READ:return RedirectResponse("/?area=operativo",status_code=303,headers=HEADERS)
    return html("Seleccionar área",'<h1>Selecciona tu área de trabajo</h1><p>Bienvenido, '+e(u["username"])+'</p><div class="grid or-ui-area-grid"><section class="panel hero"><h2>Operativo</h2><p>Cambios y Muertos · Operación · Productividad · Recorridos · Análisis Comercial · Bonos · Checklist</p><a class="btn primary" href="/?area=operativo">Entrar a Operativo</a></section><section class="panel hero"><h2>Reportes</h2><p>Centro Ejecutivo · Posicionamiento OL · Lencería Ropa · Calcetas OL · Disney Ropa/OL · Básicos Ropa · Levi’s Ropa · Proyecciones Ropa/OL</p><a class="btn primary" href="/reportes-comerciales">Entrar a Reportes</a></section></div>')
def open_db(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
def validate_date(v):
    if not isinstance(v,str) or date.fromisoformat(v).isoformat()!=v:raise ValueError("Fecha inválida")
    return v
def import_package(source,dest,username,replace,fuente='agregado'):
    if fuente not in ('agregado','ventas','metas','existencias','recuperacion','basicos_2025'):raise ValueError('Fuente desconocida')
    if fuente=="basicos_2025":
        from reportes_basicos_diciembre25 import supplement as supplement_basicos
        return supplement_basicos(source,dest,username,replace)
    if fuente=="agregado" and dest.exists() and not replace:raise ValueError("Ya existe una carga; autoriza su sustitución")
    free=shutil.disk_usage(dest.parent).free
    if free<RESERVE+100*1024*1024:raise ValueError("Espacio insuficiente: se protege el histórico operativo (reserva 200 MB)")
    fd,tmp=tempfile.mkstemp(prefix="rc-agregado-",suffix=".sqlite",dir=dest.parent);os.close(fd)
    p=Path(tmp)
    meta_result={}
    try:
        counts={"v":0,"i":0};tot={"v":[0.]*4,"i":[0.]*6};expanded=0;done=False
        with closing(sqlite3.connect(p)) as db, gzip.open(source,"rb") as f:
            db.execute("PRAGMA journal_mode=DELETE");db.execute("PRAGMA cache_size=-4096");db.execute("PRAGMA temp_store=FILE")
            db.execute("CREATE TABLE v(fecha TEXT,tienda TEXT,familia TEXT,grupo TEXT,subcat TEXT,disney INTEGER,piezas REAL,dev REAL,pesos REAL,costo REAL,PRIMARY KEY(fecha,tienda,familia,grupo,subcat,disney)) WITHOUT ROWID")
            db.execute("CREATE TABLE i(fecha TEXT,tienda TEXT,familia TEXT,grupo TEXT,subcat TEXT,disney INTEGER,existencia REAL,transito REAL,total REAL,inversion REAL,sug7 REAL,invalidas REAL,PRIMARY KEY(fecha,tienda,familia,grupo,subcat,disney)) WITHOUT ROWID")
            db.execute("CREATE TABLE meta(json TEXT)")
            raw=f.readline(1048577);expanded+=len(raw)
            if len(raw)>1048576:raise ValueError("Encabezado demasiado grande")
            meta=json.loads(raw)
            if not isinstance(meta,dict) or meta.get("schema")!="PS_RC_AGREGADO_1" or meta.get("estado")!="REVISION_NO_OFICIAL":raise ValueError("Paquete no reconocido")
            if fuente in ("ventas","existencias") and "disney_catalogo_revision" in meta:
                from reportes_catalogo_disney import catalogs as catalog_current
                if meta["disney_catalogo_revision"]!=catalog_current(dest.parent)["revision"]:raise ValueError("El catálogo Disney cambió después de convertir; genera el paquete de nuevo")
            from reportes_scorecard_automatico import validate_metadata
            validate_metadata(meta)
            from reportes_posicionamiento_metas import validate as validate_pos,merge as merge_pos
            validate_pos(meta)
            while True:
                raw=f.readline(4097)
                if not raw:break
                expanded+=len(raw)
                if len(raw)>4096 or expanded>MAX_EXPANDED:raise ValueError("Paquete expandido fuera de límites")
                row=json.loads(raw)
                if isinstance(row,dict):
                    if row.get("fin") is not True or row.get("filas")!=counts:raise ValueError("Control de filas no coincide")
                    if fuente=="agregado" and not all(counts.values()):raise ValueError("Paquete consolidado incompleto")
                    if fuente in ("ventas","existencias") and not counts["v" if fuente=="ventas" else "i"]:raise ValueError("El paquete no contiene la fuente seleccionada")
                    if fuente=="metas" and not (meta.get("scorecard",{}).get("metas") or meta.get("posicionamiento")):raise ValueError("El paquete no contiene metas")
                    for k in counts:
                        values=row["totales"][k]
                        if len(values)!=len(tot[k]) or any(not math.isfinite(v) or abs(a-v)>max(.1,abs(v)*1e-9) for a,v in zip(tot[k],values)):raise ValueError("Control de totales no coincide")
                    if f.read(1):raise ValueError("Contenido adicional")
                    done=True;break
                if not isinstance(row,list) or len(row)<7 or row[0] not in counts:raise ValueError("Fila inválida")
                k,*values=row
                if len(values)!=(10 if k=="v" else 12):raise ValueError("Columnas inválidas")
                validate_date(values[0])
                if any(not isinstance(v,str) or len(v)>200 or "\x00" in v for v in values[:5]) or values[2] not in ("ROPA","OTROS") or type(values[5]) is not int or values[5] not in (0,1):raise ValueError("Dimensiones inválidas")
                for j,v in enumerate(values[6:]):
                    if type(v) not in (int,float) or not math.isfinite(v) or abs(v)>1e15:raise ValueError("Importe inválido")
                    tot[k][j]+=v
                counts[k]+=1
                if sum(counts.values())>800000:raise ValueError("Demasiadas filas para este servicio")
                db.execute("INSERT INTO "+k+" VALUES("+",".join("?" for _ in values)+")",values)
                if sum(counts.values())%5000==0 and shutil.disk_usage(dest.parent).free<RESERVE:raise ValueError("Reserva de disco insuficiente")
            if not done:raise ValueError("Paquete incompleto")
            from reportes_recuperacion_fifo import KEY as fifo_key,validate as validate_fifo,merge as merge_fifo,supplement
            if fuente=="recuperacion":
                return supplement(dest,db,meta,username)
            fifo_new,fifo_weeks=validate_fifo(meta,db) if fuente in ("ventas","agregado") else ({},set())
            from reportes_oferta_inventario import validate as validate_oferta,merge as merge_oferta,KEY as oferta_key
            oferta_scope=validate_oferta(meta,db,fuente)
            from reportes_basicos_modelo import validate as validate_basic,merge as merge_basic,KEY as basic_key
            basic_scope=validate_basic(meta,db,fuente)
            from reportes_info_vero_auto import validate as validate_vero,merge as merge_vero,KEY as vero_key
            vero_obj,vero_scope=validate_vero(meta,db,fuente)
            ol_scope={k:[r[0] for r in db.execute("SELECT DISTINCT fecha FROM "+k+" WHERE familia='OTROS'")] for k in ("v","i")}
            ol_verified=bool(meta.get("disney_catalogo_revision")) and fuente in ("ventas","existencias")
            if fuente!="agregado":
                from reportes_scorecard_automatico import canonical
                original=meta;old={}
                if dest.is_file():
                    db.execute("ATTACH DATABASE ? AS anterior",(dest.resolve().as_uri()+"?mode=ro",))
                    row=db.execute("SELECT json FROM anterior.meta").fetchone()
                    old=json.loads(row[0]) if row else {}
                meta=dict(old or {"schema":"PS_RC_AGREGADO_1","estado":"REVISION_NO_OFICIAL"})
                sc=dict(meta.get("scorecard",{}));sc.setdefault("version",1);sc.setdefault("metas",[]);sc.setdefault("modelos",[])
                chosen={"ventas":"v","existencias":"i"}.get(fuente)
                changed=False
                for k in ("v","i"):
                    if k!=chosen:
                        db.execute("DELETE FROM "+k)
                        if dest.is_file():db.execute("INSERT INTO "+k+" SELECT * FROM anterior."+k)
                    elif dest.is_file():
                        db.execute("CREATE TEMP TABLE ambito AS SELECT DISTINCT fecha,familia FROM "+k)
                        overlap=db.execute("SELECT 1 FROM anterior."+k+" o JOIN ambito a ON o.fecha=a.fecha AND o.familia=a.familia LIMIT 1").fetchone()
                        if overlap and not replace:raise ValueError("Ya existen fechas o cortes de esta fuente; autoriza sustituir esos periodos")
                        previous="SELECT o.* FROM anterior."+k+" o JOIN ambito a ON o.fecha=a.fecha AND o.familia=a.familia"
                        changed=bool(db.execute("SELECT * FROM "+k+" EXCEPT "+previous+" LIMIT 1").fetchone() or db.execute(previous+" EXCEPT SELECT * FROM "+k+" LIMIT 1").fetchone())
                        db.execute("INSERT INTO "+k+" SELECT o.* FROM anterior."+k+" o WHERE NOT EXISTS(SELECT 1 FROM ambito a WHERE a.fecha=o.fecha AND a.familia=o.familia)")
                        db.execute("DROP TABLE ambito")
                    else:changed=True
                if fuente=="metas":
                    key=lambda r:(r[0],r[1],canonical(r[2]))
                    ms={key(r):r for r in sc["metas"]}
                    nuevas=iguales=actualizadas=0
                    for r in original.get("scorecard",{}).get("metas",[]):
                        k=key(r)
                        if k in ms:
                            if abs(float(ms[k][3])-float(r[3]))<0.000001:
                                iguales+=1
                                continue
                            if not replace:raise ValueError("Meta diferente ya existente para "+str(k[0])+" / "+str(k[1])+" / "+str(k[2])+". Autoriza sustitución sólo si deseas actualizarla")
                            actualizadas+=1
                        else:nuevas+=1
                        ms[k]=r
                    sc["metas"]=list(ms.values())
                    pos,pc=merge_pos(old,original,replace)
                    meta["posicionamiento"]=pos
                    meta_result={"metas_nuevas":nuevas,"metas_iguales":iguales,"metas_actualizadas":actualizadas,"metas_total":len(ms),"posicionamiento_periodos":sorted(pos),"posicionamiento_cambios":pc}
                    if dest.is_file() and not nuevas and not actualizadas and not pc:
                        return {"estado":"YA_INCORPORADO","filas":old.get("filas",{}),**meta_result}
                if fuente=="existencias":
                    meta["corte_provisional"]=bool(original.get("corte_provisional",True))
                    meta[oferta_key]=merge_oferta(old,original,oferta_scope)
                if chosen:
                    if chosen=="v":
                        meta[fifo_key]=merge_fifo(old,fifo_new,fifo_weeks,db)
                        meta_result["recuperacion_dias"]=len({d for d,s in fifo_new});meta_result["recuperacion_dev"]=sum(r[2] for r in fifo_new.values());meta_result["recuperacion_pzs"]=sum(r[3] for r in fifo_new.values())
                        meta[vero_key]=merge_vero(old,vero_obj,vero_scope)
                        incoming_missing=original.get("ventas_costo_no_disponible",[])
                        if not isinstance(incoming_missing,list) or any(not isinstance(d,str) or d not in vero_scope for d in incoming_missing):raise ValueError("Cobertura de Venta Costo no disponible inválida")
                        meta["ventas_costo_no_disponible"]=sorted((set(old.get("ventas_costo_no_disponible",[]))-vero_scope)|set(incoming_missing))
                    meta[basic_key]=merge_basic(old,original,basic_scope,chosen)
                    coverage=dict(old.get("disney_ol_cobertura",{}))
                    coverage[chosen]=sorted((set(coverage.get(chosen,[]))-set(ol_scope[chosen]))|(set(ol_scope[chosen]) if ol_verified else set()))
                    meta["disney_ol_cobertura"]=coverage
                if changed:sc["modelos"]=[];sc["criterio_modelos"]="Pendiente recalcular controles por ID tras actualizar ventas o existencia"
                meta["scorecard"]=sc
                updates=dict(meta.get("actualizaciones_fuente",{}));updates[fuente]={"usuario":str(username),"fecha":__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()};meta["actualizaciones_fuente"]=updates
                validate_metadata(meta)
                counts={k:db.execute("SELECT COUNT(*) FROM "+k).fetchone()[0] for k in ("v","i")}
                if sum(counts.values())>800000:raise ValueError("Demasiadas filas para el servicio")
                tot={k:list(db.execute("SELECT "+",".join("COALESCE(SUM("+n+"),0)" for n in cols)+" FROM "+k).fetchone()) for k,cols in (("v",("piezas","dev","pesos","costo")),("i",("existencia","transito","total","inversion","sug7","invalidas")))}
            from reportes_metas_privadas import seed,apply as apply_seed
            meta,_,_,_=apply_seed(meta,seed())
            meta["actor"]=str(username);meta["filas"]=counts;meta["totales"]=tot
            db.execute("INSERT INTO meta VALUES (?)",(json.dumps(meta,ensure_ascii=False),));db.commit()
            if db.execute("PRAGMA quick_check").fetchone()[0]!="ok":raise ValueError("Integridad de base incorrecta")
        os.chmod(p,0o600)
        if shutil.disk_usage(dest.parent).free<RESERVE:raise ValueError("Reserva insuficiente")
        os.replace(p,dest)
        return {"estado":"INCORPORADO_REVISION","filas":counts,**meta_result}
    finally:p.unlink(missing_ok=True)
def fmt(v,kind="$"):
    if v is None:return "—"
    return f"${v:,.0f}" if kind=="$" else f"{v:,.0f}" if kind=="n" else f"{v:.1%}"
def prev(v):
    d=date.fromisoformat(v)
    try:return d.replace(year=d.year-1).isoformat()
    except ValueError:return d.replace(year=d.year-1,day=28).isoformat()
def options(items,value):
    return "".join(f'<option value="{e(v)}" {"selected" if v==value else ""}>{e(n)}</option>' for v,n in items)
SECTION_VARIATION_PREFIX="proyeccion_seccion_"
PROJECTION_FORM_ID="rc-projection-filters"
def parse_section_variations(values):
    result={}
    for group,value in (values or {}).items():
        if value is None or not str(value).strip():continue
        if not isinstance(group,str) or not group or len(group)>160:raise ValueError("Sección inválida")
        try:pct=float(value)
        except (TypeError,ValueError):raise ValueError("Variación manual inválida")
        if not math.isfinite(pct) or not -100<=pct<=1000:raise ValueError("Variación manual fuera de rango (-100 a 1000%)")
        result[group]=pct
    if len(result)>100:raise ValueError("Demasiadas secciones ajustadas")
    return result

def parse_total_projection(value):
    if value is None or not str(value).strip():return None
    try:pct=float(value)
    except (TypeError,ValueError):raise ValueError("Porcentaje total inválido")
    if not math.isfinite(pct) or not -100<=pct<=1000:raise ValueError("Porcentaje total fuera de rango (-100 a 1000%)")
    return pct

def request_section_variations(request,reset_for_total_change=False):
    # Changing the total starts a new scenario; later edits to individual rows can retain that target.
    previous=request.query_params.get("proyeccion_total_anterior")
    if reset_for_total_change and previous is not None:
        if parse_total_projection(previous)!=parse_total_projection(request.query_params.get("proyeccion_total_pct")):return {}
    return {name[len(SECTION_VARIATION_PREFIX):]:value for name,value in request.query_params.items() if name.startswith(SECTION_VARIATION_PREFIX)}

def projection_total_control(d):
    target=d.get("proyeccion_total_pct");rate=d.get("projection_total_rate")
    value="" if target is None else str(target)
    hint="" if rate is None else f"{rate*100:.1f}"
    minimum=d.get("projection_total_min")
    minimum=-100 if minimum is None else max(-100,minimum)
    return (f'<label>Porcentaje total vs 25 (%)<input type="number" name="proyeccion_total_pct" '
            f'min="{minimum}" max="1000" step="any" inputmode="decimal" placeholder="{e(hint)}" value="{e(value)}" '
            'title="Crecimiento del TOTAL CC al cierre vs 2025. Cambiarlo redistribuye por tendencia; dejarlo vacío restaura la tendencia."></label>'
            f'<input type="hidden" name="proyeccion_total_anterior" value="{e(value)}">')

def projection_section_controls(d):
    inputs={}
    if d.get("projection_total_editable"):
        target=d.get("proyeccion_total_pct");rate=d.get("projection_total_rate")
        value="" if target is None else str(target)
        hint="" if rate is None else f"{rate*100:.1f}"
        minimum=max(-100,d["projection_total_min"])
        title="Objetivo de cierre TOTAL CC vs año anterior. Vacío restaura el pronóstico combinado."
        inputs["TOTAL CC"]=(f'<span class="rc-projection-input"><input type="number" form="{PROJECTION_FORM_ID}" '
            f'name="proyeccion_total_pct" min="{minimum}" max="1000" step="any" inputmode="decimal" '
            f'placeholder="{e(hint)}" value="{e(value)}" title="{e(title)}" aria-label="Proy vs 25 % TOTAL CC"><span aria-hidden="true">%</span></span>')
    for section in d.get("projection_sections",[]):
        if not section["editable"]:continue
        group=section["group"];rate=section["automatic"];manual=section["manual"]
        automatic="Sin tendencia disponible" if rate is None else f"Automática: {rate:.1%}"
        value="" if manual is None else str(manual)
        hint="" if rate is None else f"{rate*100:.1f}"
        minimum=section["minimum"]
        help_text=f"{automatic}. Vacío restaura la proyección automática. Mínimo: {minimum:.2f}% (venta real acumulada)."
        inputs[group]=(f'<span class="rc-projection-input"><input type="number" form="{PROJECTION_FORM_ID}" '
                       f'name="{e(SECTION_VARIATION_PREFIX+group)}" min="{minimum}" max="1000" step="any" inputmode="decimal" '
                       f'placeholder="{e(hint)}" value="{e(value)}" title="{e(help_text)}" '
                       f'aria-label="Proy vs 25 % de {e(group)}"><span aria-hidden="true">%</span></span>')
    return inputs

def query_data(db,a,b,r,f,t,cut,proyeccion_total_pct=None,disney_scope="gral",section_variations=None):
    proyeccion_total_pct=parse_total_projection(proyeccion_total_pct) if r=="proyecciones" else None
    validate_date(a);validate_date(b)
    if r=="proyecciones":a=date.fromisoformat(b).replace(day=1).isoformat()
    f=report_family(r,f)
    if r=="disney":
        from reportes_disney_grupos import GROUPS,expr,origins,year_range
        a,b=year_range(a,b)
    if not 0<=(date.fromisoformat(b)-date.fromisoformat(a)).days<=366 or r not in REPORTS or f not in ("TODAS","ROPA","OTROS"):raise ValueError("Consulta inválida")
    stores=[z[0] for z in db.execute("SELECT DISTINCT tienda FROM v ORDER BY tienda")];cuts=[z[0] for z in db.execute("SELECT DISTINCT fecha FROM i ORDER BY fecha DESC")]
    if r in ("posicionamiento","posicionamiento_v2"):
        from reportes_posicionamiento_metas import STORES,SUBS
        stores=list(STORES.values())
    if r=="disney":stores=list(GROUPS)
    if t!="TODAS" and t not in stores:raise ValueError("Tienda desconocida")
    if r=="disney" and f=="OTROS":
        row=db.execute("SELECT json FROM meta").fetchone()
        ol_coverage=json.loads(row[0]).get("disney_ol_cobertura",{}) if row else {}
        ol_recovery=json.loads(os.environ.get("RC_DISNEY_OL_RECUPERACION_SEM50","{}"))
        recovered_cut=ol_recovery.get("inventory",{}).get("cut")
        if recovered_cut and recovered_cut not in cuts:cuts=sorted(set(cuts+[recovered_cut]),reverse=True)
        usable=sorted(set(ol_coverage.get("i",[]))|({recovered_cut} if recovered_cut else set()),reverse=True)
        if not cut and usable:cut=usable[0]
    if r=="basicos":
        from reportes_basicos_modelo import read as read_basic,cuts as basic_cuts
        basic_data=read_basic(db);cuts=basic_cuts(basic_data)
        if cut not in cuts:cut=cuts[0] if cuts else ""
    if cut and cut not in cuts:raise ValueError("Corte no disponible")
    if not cut:cut=cuts[0] if cuts else ""
    result=dict(stores=stores,cuts=cuts,cut=cut,disney_scope=disney_scope)
    if r=="basicos":
        from reportes_basicos_historico import build,STORES
        result["stores"]=list(STORES)
        try:tables=build(a,b,t,basic_data,cut)
        except (ValueError,OSError,TypeError,KeyError) as ex:
            result["blocked"]="No se pudo verificar el histórico de Básicos: "+str(ex);return result
        if not tables:
            result["blocked"]="Sin histórico disponible antes de mayo de 2026 o para el año seleccionado.";return result
        result.update(recortes=tables,complete=False,total=(None,)*4,old=(None,)*4,inventory=(None,)*5,basicos_historico=True)
        return result
    if r=="levis":
        result["blocked"]="Sólo marca LEVIS: ropa de dama y caballero por partes altas/bajas, sin accesorios; todos los accesorios de la marca en bloque independiente. La base agregada no contiene marca/ID; falta la fuente detallada.";return result
    filters=[];args=[]
    if f!="TODAS":filters.append("familia=?");args.append(f)
    if t!="TODAS":filters.append((expr() if r=="disney" else "tienda")+"=?");args.append(t)
    if r in ("lenceria_semanal","lenceria_mensual"):filters.append("familia='ROPA' AND grupo='LENCERIA'")
    if r=="ropa_mensual":filters.append("familia='ROPA' AND grupo<>'LENCERIA'")
    if r=="calcetas":filters.append("familia='OTROS' AND grupo='CALCETINES'")
    if r=="disney":
        filters.append("disney=1")
        filters.append("tienda IN ("+",".join("?" for _ in origins())+")");args.extend(origins())
        result["disney_tienda"]=t
        result["years"]=[z[0] for z in db.execute("SELECT DISTINCT substr(fecha,1,4) FROM v WHERE familia=? ORDER BY 1 DESC",(f,))]
    if r=="disney" and f=="OTROS":
        result["disney_ol_cobertura"]=ol_coverage
        result["disney_ol_recuperacion"]=ol_recovery
    if r in ("posicionamiento","posicionamiento_v2"):
        filters.append("subcat IN ("+",".join("?" for _ in SUBS)+") AND tienda IN ("+",".join("?" for _ in STORES)+")")
        args.extend(SUBS);args.extend(STORES.values())
        row=db.execute("SELECT json FROM meta").fetchone()
        result["posicionamiento"]=json.loads(row[0]).get("posicionamiento",{}) if row else {}
        result["tienda"]=t
    where=" AND "+" AND ".join(filters) if filters else ""
    def coverage(x,y):
        n=db.execute("SELECT COUNT(DISTINCT fecha) FROM v WHERE fecha BETWEEN ? AND ?",(x,y)).fetchone()[0]
        return n==(date.fromisoformat(y)-date.fromisoformat(x)).days+1
    def q(x,y,g=""):
        return db.execute("SELECT "+(g+"," if g else "")+"SUM(pesos),SUM(piezas),SUM(dev),SUM(costo) FROM v WHERE fecha BETWEEN ? AND ?"+where+(" GROUP BY "+g+" ORDER BY SUM(pesos) DESC" if g else ""),(x,y,*args)).fetchall()
    x,y=prev(a),prev(b);current=q(a,b)[0];old=q(x,y)[0] if coverage(x,y) else (None,)*4
    result.update(total=current,old=old,complete=coverage(a,b),compare=(x,y),groups=q(a,b,"familia || ' / ' || grupo"),stores_rank=q(a,b,expr() if r=="disney" else "tienda"),subs=q(a,b,"subcat"))
    result["inventory"]=db.execute("SELECT SUM(existencia),SUM(transito),SUM(inversion),SUM(sug7),SUM(invalidas) FROM i WHERE fecha=?"+where,(cut,*args)).fetchone() if cut else (None,)*5
    from reportes_privados_recortes import build
    actual_dates=db.execute("SELECT MIN(fecha),MAX(fecha),COUNT(DISTINCT fecha) FROM v WHERE fecha BETWEEN ? AND ?"+(" AND familia=?" if f!="TODAS" else ""),(a,b,*([f] if f!="TODAS" else []))).fetchone()
    result["ventas_desde"],result["ventas_hasta"],result["ventas_dias"]=actual_dates
    if r=="posicionamiento" and result["ventas_hasta"]:
        # Calendar coverage uses the family-wide sales feed, not sparse SKU/store activity.
        # Permit a week crossing the month boundary if its Sunday falls in the selected period.
        first=date.fromisoformat(a);last=date.fromisoformat(result["ventas_hasta"])
        first_monday=first-timedelta(days=first.weekday())
        loaded={date.fromisoformat(row[0]) for row in db.execute("SELECT DISTINCT fecha FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(f,first_monday.isoformat(),last.isoformat()))}
        sunday=last-timedelta(days=(last.weekday()+1)%7)
        while sunday>=first:
            if all(sunday-timedelta(days=i) in loaded for i in range(7)):
                iso=sunday.isocalendar();result["ultima_semana_completa"]=iso.week;result["anio_semana_completa"]=iso.year
                break
            sunday-=timedelta(days=7)

    result["familia"]=f
    result["tienda"]=t
    result["proyeccion_total_pct"]=proyeccion_total_pct
    if r=="proyecciones":result["section_variations"]=parse_section_variations(section_variations)
    result["recortes"]=build(db,result,a,b,r,where,args,(x,y))
    return result
def report_table(title,rows):
    return '<section class=panel><h2>'+e(title)+'</h2><div class=scroll><table><tr><th>Clasificación</th><th>Venta $</th><th>Piezas</th><th>Dev.</th><th>Utilidad $</th></tr>'+''.join('<tr>'+''.join('<td>'+e(v)+'</td>' for v in (n,fmt(s),fmt(p,"n"),fmt(d,"n"),fmt(s-c) if s is not None and c is not None else "—"))+'</tr>' for n,s,p,d,c in rows)+'</table></div></section>'
def install(m,legacy_imports=False):
    from reportes_convertidor_web import install as install_converter
    install_converter(m,actor)
    from reportes_catalogo_disney import install as install_catalogo_disney
    install_catalogo_disney(m,actor,LOCK)
    root=Path(m.DATA_ROOT)/"reportes_comerciales_independiente"
    dest=root/"agregado.sqlite"
    from reportes_metas_privadas import initialize as initialize_metas
    initialize_metas(dest)
    from reportes_comprador import install as install_compradores
    install_compradores(m,actor,html,e,allow_import=legacy_imports)
    from reportes_proyecciones_lineas import install as install_proyecciones
    install_proyecciones(m,actor,html,e,allow_import=legacy_imports)
    from reportes_scorecard import install as install_scorecard
    install_scorecard(m,actor,html,e,allow_import=legacy_imports)
    from reportes_scorecard_automatico import install as install_scorecard_auto
    install_scorecard_auto(m,actor,html,e)
    from reportes_escalafon import install as install_escalafon
    install_escalafon(m,actor,html,e)
    from reportes_cobijas import install as install_cobijas
    install_cobijas(m,actor,html,e)
    from reportes_compradores_mensual import install as install_comprador_mensual
    install_comprador_mensual(m,actor,html,e)
    @m.app.get("/menu",include_in_schema=False)
    def menu_route(request:Request):return menu(m,request)
    @m.app.get("/reportes-comerciales",include_in_schema=False)
    def page(request:Request,inicio:str="",fin:str="",reporte:str="ejecutivo",familia:str="TODAS",tienda:str="TODAS",corte:str="",vista:int=0,proyeccion_total_pct:str="",modo_periodo:str="",mundo:str="gral"):
        u=actor(m,request)
        if reporte in REMOVED:return RedirectResponse("/reportes-comerciales/comprador-mensual?"+urlencode(dict(tipo="vero" if reporte=="ropa_mensual" else "lenceria")),status_code=303,headers=HEADERS)
        if reporte not in REPORTS:raise HTTPException(404,"Reporte no disponible")
        familia=report_family(reporte,familia)
        try:
            latest=None
            now=local_today()
            if dest.is_file() and reporte!="disney":
                with closing(open_db(dest)) as db:
                    latest=db.execute("SELECT MAX(fecha) FROM v WHERE fecha BETWEEN ? AND ?"+(" AND familia=?" if familia!="TODAS" else ""),(now.replace(day=1).isoformat(),now.isoformat(),*([familia] if familia!="TODAS" else []))).fetchone()[0]
            inicio,fin,modo_periodo=resolve_period(reporte,inicio,fin,latest,modo_periodo)
        except ValueError as ex:raise HTTPException(422,str(ex))
        if reporte=="proyecciones":
            try:inicio=date.fromisoformat(fin).replace(day=1).isoformat()
            except ValueError:raise HTTPException(422,"Fecha de cierre inválida")
        if reporte=="disney":
            try:
                from reportes_disney_grupos import year_range,GROUPS
                inicio,fin=year_range(inicio,fin)
                if tienda not in GROUPS:tienda="TODAS"
            except ValueError as ex:raise HTTPException(422,str(ex))
        nav=access_panel(u)+'<nav><a class=btn href="/?area=operativo">Operativo</a>'+''.join(f'<a class="btn {"primary" if k==reporte else ""}" href="/reportes-comerciales?{e(urlencode(dict(reporte=k)))}">{e(n)}</a>' for k,n in REPORTS.items())+'<a class="btn" href="/reportes-comerciales/comprador-mensual?tipo=vero">INFO VERO</a><a class="btn" href="/reportes-comerciales/scorecard/automatico">Scorecard</a><a class="btn" href="/reportes-comerciales/escalafon">Escalafón</a><a class="btn" href="/reportes-comerciales/cobijas">Reporte de Cobijas</a></nav>'
        if reporte in ("disney","proyecciones"):
            nav+='<nav aria-label="Línea">'+''.join(f'<a class="btn {"primary" if familia==f else ""}" href="/reportes-comerciales?{e(urlencode(dict(inicio=inicio,fin=fin,reporte=reporte,familia=f,tienda="TODAS",corte=corte,vista=0)))}">{label}</a>' for f,label in (("ROPA","Ropa"),("OTROS","OL")))+'</nav>'
        if not dest.is_file():
            return html("Reportes",nav+'<h1>Reportes Comerciales</h1><p class=notice>Sin base publicada. No se muestran datos ficticios.</p><section class=panel><h2>Primera carga de información real</h2><p>Abre el centro de carga y selecciona el paquete comercial .jsonl.gz.</p><a class="btn primary" href="/reportes-comerciales/administracion">Ir al centro de carga</a></section>')
        try:
            with closing(open_db(dest)) as db:d=query_data(db,inicio,fin,reporte,familia,tienda,corte,proyeccion_total_pct,mundo,request_section_variations(request))
        except ValueError as ex:raise HTTPException(422,str(ex))
        proyeccion_total_pct=d.get("proyeccion_total_pct")
        form=f'<form class="filters panel"><input type=hidden name=reporte value="{e(reporte)}"><input type=hidden name=vista value="{vista}"><label>Desde<span class="rc-calendar"><input type=date name=inicio value="{e(inicio)}"></span></label><label>Hasta<span class="rc-calendar"><input type=date name=fin value="{e(fin)}"></span></label><label>Familia<select name=familia>{options([("TODAS","Todas"),("ROPA","Ropa"),("OTROS","Otras Líneas")] if reporte=="ejecutivo" else [(familia,"Ropa" if familia=="ROPA" else "Otras Líneas")],familia)}</select></label><label>Tienda/canal<select name=tienda>{options([(s,s) for s in ["TODAS"]+d["stores"]],tienda)}</select></label><label>Corte provisional<select name=corte>{options([(s,s) for s in d["cuts"]],d["cut"])}</select></label><button>Consultar</button></form>'
        if reporte=="basicos":
            form=f'<form class="filters panel"><input type=hidden name=reporte value="basicos"><input type=hidden name=inicio value="{inicio}"><input type=hidden name=fin value="{fin}"><input type=hidden name=familia value="ROPA"><input type=hidden name=vista value="{vista}"><label>Histórico hasta el mes<span class="rc-calendar"><input type=month value="{fin[:7]}" onchange="this.form.inicio.value=this.value+\'-01\';this.form.fin.value=this.value+\'-01\'"></span></label><label>Tienda<select name=tienda>{options([(s,s) for s in ["TODAS"]+d["stores"]],tienda)}</select></label><label>Corte inventario<select name=corte>{options([(s,s) for s in d["cuts"]],d["cut"])}</select></label><button>Consultar</button></form>'
        if reporte=="disney":
            years=sorted(set(d.get("years",[])+[inicio[:4]]),reverse=True)
            opts=options([(y,y) for y in years],inicio[:4])
            form=f'<form class="filters panel"><input type=hidden name=reporte value="disney"><input type=hidden name=vista value="{vista}"><input type=hidden name=inicio value="{inicio}"><input type=hidden name=fin value="{fin}"><input type=hidden name=familia value="{e(familia)}"><label>Año<select name=anio onchange="this.form.inicio.value=this.value+\'-01-01\';this.form.fin.value=this.value+\'-12-31\'">{opts}</select></label><label>Vista<select name=mundo>{options([("gral","Gral"),("con_mundo","C/Mundo"),("sin_mundo","S/Mundo")],mundo)}</select></label><label>Tienda / grupo<select name=tienda>{options([(s,s) for s in ["TODAS"]+d["stores"]],tienda)}</select></label><label>Corte inventario<select name=corte>{options([(s,s) for s in d["cuts"]],d["cut"])}</select></label><button>Consultar</button></form>'
        if reporte in ("posicionamiento","posicionamiento_v2","lenceria_semanal","calcetas"):
            from calendar import monthrange
            aa=date.fromisoformat(inicio);bb=date.fromisoformat(fin);iso=bb.isocalendar()
            mode=modo_periodo or ("mes" if aa.day==1 and aa.month==bb.month and aa.year==bb.year and bb.day==monthrange(aa.year,aa.month)[1] else "semana" if aa.day==1 and aa.month==bb.month and aa.year==bb.year and bb.weekday()==6 else "rango")
            selectors=f'<label>Consultar por<select id="rc-period-mode" name="modo_periodo"><option value="rango" {"selected" if mode=="rango" else ""}>Rango de fechas</option><option value="semana" {"selected" if mode=="semana" else ""}>Semana ISO acumulada</option><option value="mes" {"selected" if mode=="mes" else ""}>Mes</option></select></label><label id="rc-week-label">Semana (acumulado del mes)<span class="rc-calendar"><input type="week" id="rc-week" value="{iso.year}-W{iso.week:02d}"></span></label><label id="rc-month-label">Mes<span class="rc-calendar"><input type="month" id="rc-month" value="{aa:%Y-%m}"></span></label>'
            form=form.replace('<label>Desde',selectors+'<label>Desde',1)
            form+="""<script>(function(){
const m=document.getElementById("rc-period-mode"),w=document.getElementById("rc-week"),n=document.getElementById("rc-month"),f=m.form,a=f.elements.inicio,b=f.elements.fin;
const iso=d=>d.toISOString().slice(0,10);
function sync(apply){
 const mode=m.value;
 document.getElementById("rc-week-label").style.display=mode==="semana"?"grid":"none";
 document.getElementById("rc-month-label").style.display=mode==="mes"?"grid":"none";
 a.readOnly=b.readOnly=mode!=="rango";
 w.required=mode==="semana";n.required=mode==="mes";
 if(!apply)return;
 if(mode==="semana"&&w.value){const [y,k]=w.value.split("-W").map(Number);const d=new Date(Date.UTC(y,0,4));d.setUTCDate(d.getUTCDate()-((d.getUTCDay()+6)%7)+(k-1)*7+6);b.value=iso(d);a.value=b.value.slice(0,7)+"-01";}
 if(mode==="mes"&&n.value){const [y,k]=n.value.split("-").map(Number);a.value=n.value+"-01";b.value=iso(new Date(Date.UTC(y,k,0)));}
}
m.addEventListener("change",()=>sync(true));w.addEventListener("change",()=>sync(true));n.addEventListener("change",()=>sync(true));f.addEventListener("submit",()=>sync(true));sync(false);
})();</script>"""
        if reporte=="proyecciones":
            total_control=projection_total_control(d) if vista!=0 and d.get("projection_total_editable") else ""
            form=form.replace("<button>Consultar</button>",total_control+f'<button>Consultar</button><a class=btn href="/reportes-comerciales?{e(urlencode(dict(inicio=inicio,fin=fin,reporte=reporte,familia=familia,tienda=tienda,corte=corte)))}">Restablecer proyección automática</a>')
            form=form.replace('<form class=',f'<form id="{PROJECTION_FORM_ID}" class=',1)
            if vista!=0:
                hidden="".join(f'<input type="hidden" name="{e(SECTION_VARIATION_PREFIX+section["group"])}" value="{e(section["manual"])}">' for section in d.get("projection_sections",[]) if section["manual"] is not None)
                form=form.replace("</form>",hidden+"</form>",1)
        out=nav+'<h1>'+e(REPORTS[reporte])+'</h1>'+('' if reporte=="basicos" else '<p class=notice>Información real agregada de revisión, no cierre oficial. Metas, canales y corte de inventario pendientes de conciliación.</p>')+form
        if "blocked" in d:return html("Reportes",out+'<p class=panel>'+e(d["blocked"])+'</p>')
        v,p,dev,c=d["total"];o=d["old"][0];ex,tr,inv,s7,bad=d["inventory"];profit=v-c if v is not None and c is not None else None
        items=[("Venta neta",fmt(v)),("Año anterior",fmt(o)),("Crecimiento",fmt(v/o-1,"%") if o and v is not None and d["complete"] else "—"),("Piezas",fmt(p,"n")),("Devoluciones",fmt(dev,"n")),("Utilidad",fmt(profit)),("Margen",fmt(profit/v,"%") if v and profit is not None else "—"),("Existencia",fmt(ex,"n")),("Tránsito",fmt(tr,"n")),("Inversión",fmt(inv)),("DDI S7",f"{ex/s7:.1f}" if ex is not None and s7 and not bad else "Pendiente")]
        if not d["complete"] and reporte!="basicos":out+='<p class=notice>Periodo incompleto: no interpretar como cierre.</p>'
        from reportes_privados_recortes import html as matrix_html,note
        tables=d["recortes"]
        if reporte=="disney":vista=0
        if not 0<=vista<len(tables):raise HTTPException(422,"Vista inválida")
        params=dict(inicio=inicio,fin=fin,reporte=reporte,familia=familia,tienda=tienda,corte=d["cut"],mundo=mundo)
        if modo_periodo:params["modo_periodo"]=modo_periodo
        if reporte=="proyecciones":
            if proyeccion_total_pct is not None:params["proyeccion_total_pct"]=proyeccion_total_pct
            params.update({SECTION_VARIATION_PREFIX+section["group"]:section["manual"] for section in d.get("projection_sections",[]) if section["manual"] is not None})
        tabs="".join(f'<a class="btn {"primary" if j==vista else ""}" href="/reportes-comerciales?{e(urlencode(dict(params,vista=j)))}">{e(t["title"])}</a>' for j,t in enumerate(tables)) if len(tables)>1 else ""
        if reporte=="proyecciones" and len(tables)>1:
            if vista==0:
                tabs=f'<a class="btn primary" href="/reportes-comerciales?{e(urlencode(dict(params,vista=1)))}">+Detalle</a>'
            else:
                tabs=f'<a class="btn primary" href="/reportes-comerciales?{e(urlencode(dict(params,vista=0)))}">Volver al resumen</a>'+''.join(f'<a class="btn {"primary" if j==vista else ""}" href="/reportes-comerciales?{e(urlencode(dict(params,vista=j)))}">{e(t["title"])}</a>' for j,t in enumerate(tables) if j>0)
        links="".join(f'<a class=btn href="/reportes-comerciales/archivo?{e(urlencode(dict(params,vista=vista,formato=ext)))}">Descargar {label}</a>' for ext,label in (("pdf","PDF · 1 hoja"),("png","recorte PNG")))

        if reporte=="proyecciones" and vista==0:
            out+=matrix_html(tables[vista],note(d,inicio,fin,tienda,familia),links,tabs,projection_inputs=projection_section_controls(d),projection_form_id=PROJECTION_FORM_ID)
        else:
            out+=matrix_html(tables[vista],note(d,inicio,fin,tienda,familia),links,tabs)
        return html("Reportes",out)
    @m.app.get("/reportes-comerciales/archivo")
    def archivo(request:Request,inicio:str="",fin:str="",reporte:str="ejecutivo",familia:str="TODAS",tienda:str="TODAS",corte:str="",vista:int=0,formato:str="pdf",proyeccion_total_pct:str="",mundo:str="gral"):
        actor(m,request)
        familia=report_family(reporte,familia)
        if not inicio and not fin:
            try:
                now=local_today();latest=None
                if dest.is_file() and reporte!="disney":
                    with closing(open_db(dest)) as db:latest=db.execute("SELECT MAX(fecha) FROM v WHERE fecha BETWEEN ? AND ?"+(" AND familia=?" if familia!="TODAS" else ""),(now.replace(day=1).isoformat(),now.isoformat(),*([familia] if familia!="TODAS" else []))).fetchone()[0]
                inicio,fin,_=resolve_period(reporte,inicio,fin,latest)
            except ValueError as ex:raise HTTPException(422,str(ex))
        if reporte=="proyecciones":
            try:inicio=date.fromisoformat(fin).replace(day=1).isoformat()
            except ValueError:raise HTTPException(422,"Fecha de cierre inválida")
        if reporte=="disney":
            try:
                from reportes_disney_grupos import year_range,GROUPS
                inicio,fin=year_range(inicio,fin)
                if tienda not in GROUPS:tienda="TODAS"
            except ValueError as ex:raise HTTPException(422,str(ex))
        if reporte in REMOVED:raise HTTPException(404,"Reporte retirado")
        if not dest.is_file():raise HTTPException(409,"Sin base publicada")
        if formato not in ("pdf","png"):raise HTTPException(422,"Formato inválido")
        from reportes_privados_recortes import pdf,png,note
        try:
            with closing(open_db(dest)) as db:d=query_data(db,inicio,fin,reporte,familia,tienda,corte,proyeccion_total_pct,mundo,request_section_variations(request))
            if "blocked" in d:raise HTTPException(409,d["blocked"])
            tables=d["recortes"]
            if not 0<=vista<len(tables):raise ValueError("Vista inválida")
            from reportes_privados_recortes import sales_period
            tag=note(d,inicio,fin,tienda,familia) if reporte=="basicos" or formato!="pdf" else sales_period(d,inicio,fin)
            selected=tables[vista]
            if formato=="pdf" and reporte=="posicionamiento":
                week=d.get("ultima_semana_completa")
                title=f"VTAS VS META OTRAS LINEAS SEM {week:02d}" if week is not None else "VTAS VS META OTRAS LINEAS · SIN SEMANA COMPLETA"
                selected=dict(selected,title=title)
            filename=f"REVISION_{reporte}_{vista+1}_{inicio}_al_{fin}.{formato}"
            if reporte=="posicionamiento":
                if formato=="pdf":
                    selected=dict(selected)
                    selected.pop("advance",None)
                    filename=selected["title"]+".pdf"
                else:
                    if not selected.get("advance"):raise ValueError("Tabla de avance no disponible")
                    period=sales_period(d,inicio,fin).split(" | ",1)[0]
                    filename=f"Alcance Posicionamiento del periodo ({period}).png"
            data=(pdf if formato=="pdf" else png)(selected,tag)
        except ValueError as ex:raise HTTPException(422,str(ex))
        import unicodedata
        fallback=unicodedata.normalize("NFKD",filename).encode("ascii","ignore").decode("ascii")
        fallback=fallback.replace("/","-").replace(chr(34),"").replace(chr(92),"-")
        filename=filename.replace("/","-")
        disposition=f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{quote(filename,safe="")}'
        return Response(data,media_type="application/pdf" if formato=="pdf" else "image/png",headers={**HEADERS,"Content-Disposition":disposition})
    @m.app.get("/reportes-comerciales/administracion",include_in_schema=False)
    def admin(request:Request):
        u=actor(m,request)
        msg=write_block(u)
        if msg:
            response=html("Acceso a carga",access_panel(u)+'<h1>Carga de datos</h1><p class=notice>'+e(msg)+'</p><a class=btn href="/?area=operativo">Volver a Operativo</a> <a class=btn href="/reportes-comerciales">Regresar a Reportes</a>')
            response.status_code=403
            return response
        actor(m,request,True)
        free=shutil.disk_usage(m.DATA_ROOT).free//(1024*1024)
        state="Sin carga" if not dest.is_file() else "Base agregada disponible"
        meta_status=""
        if dest.is_file():
            try:
                with closing(open_db(dest)) as db:
                    stored=json.loads(db.execute("SELECT json FROM meta").fetchone()[0])
                goals=stored.get("scorecard",{}).get("metas",[])
                summary=[]
                for family in ("ROPA","OTROS"):
                    periods=sorted({r[0] for r in goals if r[1]==family and r[2]=="CIA"})
                    summary.append(f"{family}: {len(periods)} meses de compañía"+(f" ({periods[0]} a {periods[-1]})" if periods else ""))
                meta_status='<p class=panel><b>Metas almacenadas: '+str(len(goals))+'</b> · '+e(" · ".join(summary))+'</p>'
            except (sqlite3.Error,ValueError,KeyError,TypeError,IndexError):meta_status='<p class=notice>No fue posible consultar el estado de metas.</p>'
        from reportes_convertidor_web import PANEL
        return html("Carga privada",PANEL+f'<h1>Carga privada comercial</h1><p>{state} · espacio libre actual: {free} MB</p>{meta_status}<p class=notice>Selecciona la fuente. El histórico diciembre 2025 de Básicos se incorpora por separado sin sustituir ventas. Ventas y Existencias reciben paquete .jsonl.gz. Metas acepta el Excel original de Plan Global (.xlsx) o paquete .jsonl.gz. INFO VERO y Lencería reciben Excel .xlsx independiente. Los demás reportes se calculan desde la base central. No se escribe en la base operativa. Se reserva un mínimo de 200 MB.</p><section class=panel><form id=load class=filters><label>Fuente<select id=fuente><option value="ventas">Ventas</option><option value="metas">Metas</option><option value="existencias">Existencias</option><option value="basicos_2025">Básicos Otoño · Histórico diciembre 2025</option><option value="mensual_vero">INFO VERO · Compradora</option><option value="mensual_lenceria">Lencería · Comprador</option></select></label><label>Archivo<input type=file id=file accept=".gz" required></label><label><input type=checkbox id=rep> Autorizar sustitución de periodos coincidentes</label><button>Validar e incorporar</button></form><p id=status role=status></p><p><a class="btn" href="/reportes-comerciales/comprador-mensual?tipo=vero">Consultar ventas por comprador</a> <a class="btn" href="/reportes-comerciales/scorecard/automatico">Consultar Scorecard</a></p></section><p><a class=btn href="/reportes-comerciales">Volver a Reportes</a></p>'+"""<script>const src=document.getElementById('fuente'),file=document.getElementById('file');src.onchange=()=>{file.value='';file.accept=src.value.startsWith('mensual_')?'.xlsx':src.value==='metas'?'.xlsx,.gz':'.gz'};document.getElementById('load').onsubmit=async e=>{e.preventDefault();const f=document.getElementById('file').files[0],r=document.getElementById('rep').checked,s=document.getElementById('status'),b=e.target.querySelector('button');if(!f)return;const name=f.name.toLowerCase(),valid=src.value==='metas'?name.endsWith('.xlsx')||name.endsWith('.gz'):src.value.startsWith('mensual_')?name.endsWith('.xlsx'):name.endsWith('.gz');if(!valid){s.textContent='Formato incorrecto para la fuente seleccionada: '+file.accept;return}if(r&&!confirm('¿Sustituir la fuente seleccionada?'))return;b.disabled=true;s.textContent='Validando paquete…';try{const endpoint=!src.value.startsWith('mensual_')?'/api/reportes-comerciales/cargar-agregado?fuente='+encodeURIComponent(src.value)+'&reemplazar='+r:'/api/reportes-comerciales/comprador-mensual/cargar?tipo='+encodeURIComponent(src.value.slice(8))+'&nombre='+encodeURIComponent(f.name)+'&reemplazar='+r;const res=await fetch(endpoint,{method:'POST',body:f,headers:{'Content-Type':'application/octet-stream'}});const raw=await res.text();let data;try{data=JSON.parse(raw)}catch(err){s.textContent='El servidor respondió HTTP '+res.status+' sin confirmación de carga. Actualiza la página y consulta las metas almacenadas.';return}if(res.ok&&typeof data.metas_total==='number'){s.textContent=(data.estado==='YA_INCORPORADO'?'Metas verificadas: ya estaban incorporadas.':'Metas incorporadas correctamente.')+' Nuevas: '+data.metas_nuevas+' · Idénticas: '+data.metas_iguales+' · Actualizadas: '+data.metas_actualizadas+' · Total almacenado: '+data.metas_total+'.'+(data.posicionamiento_periodos?' · Posicionamiento: '+data.posicionamiento_periodos.join(', '):'');return}s.textContent=res.ok?'Carga incorporada para revisión.'+(data.hoja?' Hoja '+data.hoja+' · '+data.tiendas+' tiendas/canales.':'')+(data.periodo?' Cierre '+data.periodo+' · '+data.vistas+' vistas.':'')+(data.periodos?' Meses: '+data.periodos.join(', '):''):(data.detail||'Carga rechazada');}catch(ex){s.textContent='No hubo confirmación del servidor. Comprueba tu conexión y actualiza la página para consultar el estado de la carga.'}finally{b.disabled=false}};</script>""")
    @m.app.post("/api/reportes-comerciales/cargar-agregado")
    async def upload(request:Request,reemplazar:bool=False,fuente:str="agregado"):
        u=actor(m,request,True)
        from urllib.parse import urlsplit
        origin=request.headers.get("origin","")
        # En producción exige HTTPS y el host exacto del proyecto.
        if origin.rstrip("/")!="https://operaciones-ropa.onrender.com":raise HTTPException(403,"Origen no autorizado")
        try:n=int(request.headers.get("content-length","0"))
        except ValueError:raise HTTPException(422,"Tamaño inválido")
        if not 0<n<=MAX_COMPRESSED:raise HTTPException(413,"Paquete máximo 16 MB")
        if not LOCK.acquire(False):raise HTTPException(409,"Otra carga en proceso")
        try:
            root.mkdir(mode=0o700,parents=True,exist_ok=True)
            if shutil.disk_usage(root).free<RESERVE+100*1024*1024:raise HTTPException(507,"Espacio insuficiente; no se afectará Operativo")
            with tempfile.TemporaryDirectory(dir=root,prefix="carga-") as temp:
                src=Path(temp)/"fuente.gz";size=0
                with src.open("wb") as fh:
                    async for chunk in request.stream():
                        size+=len(chunk)
                        if size>n or size>MAX_COMPRESSED:raise HTTPException(413,"Paquete demasiado grande")
                        fh.write(chunk)
                if size!=n:raise HTTPException(422,"Carga incompleta")
                import zipfile
                from xml.etree.ElementTree import ParseError
                try:
                    with src.open("rb") as fh:magic=fh.read(4)
                    if magic.startswith(b"PK"):
                        if fuente!="metas":raise ValueError("Esta fuente requiere un paquete .jsonl.gz")
                        from reportes_metas_excel import convert_plan
                        converted=Path(temp)/"metas.gz"
                        await run_in_threadpool(convert_plan,src,converted)
                        src=converted
                    elif not magic.startswith(b"\x1f\x8b"):raise ValueError("Formato no reconocido. Selecciona Excel de metas o paquete .jsonl.gz.")
                    return await run_in_threadpool(import_package,src,dest,u["username"],reemplazar,fuente)
                except ValueError as exc:raise HTTPException(422,str(exc)[:220]+"; base anterior conservada")
                except (KeyError,TypeError,EOFError,OSError,sqlite3.Error,zipfile.BadZipFile,ParseError):raise HTTPException(422,"Estructura inválida o error de lectura; base anterior conservada")
        finally:LOCK.release()

