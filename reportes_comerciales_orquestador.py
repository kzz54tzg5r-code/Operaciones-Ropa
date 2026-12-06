"""Orquestador de laboratorio para los nueve reportes. No escribe en producción.
Cada resultado lleva un estado; una fuente ausente no se convierte en ventas cero.
"""
from datetime import date
from calendar import monthrange
from pathlib import Path
from collections import defaultdict
from reportes_comerciales_rln import key
from reportes_comerciales_exportacion import REPORTS, motor

def _rows(wb,name):
    return wb[name].iter_rows(min_row=2,values_only=True)
def config(path):
    from openpyxl import load_workbook
    wb=load_workbook(path,read_only=True,data_only=True)
    try:
        stores={}
        for r in _rows(wb,"Tiendas"):
            if not r[0] or not r[1]:continue
            k=key(r[0])
            if k in stores:raise ValueError("Origen duplicado: "+k)
            stores[k]=(key(r[1]),key(r[3])=="SI")
        metas={(int(r[0]),int(r[1]),str(r[3])):float(r[5]) for r in _rows(wb,"Metas") if r[0] is not None and r[5] is not None}
        sub={(int(r[0]),int(r[1]),key(r[2])):float(r[3]) for r in _rows(wb,"Metas subcategoria") if r[0] is not None and r[3] is not None}
        shares=defaultdict(dict)
        for r in _rows(wb,"Participaciones"):
            if r[0] is not None and r[4] is not None:shares[(int(r[0]),int(r[1]))][key(r[2])]=float(r[4])
        ids={str(int(r[0])) if isinstance(r[0],(int,float)) else str(r[0]) for r in _rows(wb,"Disney") if r[0] is not None and key(r[2])=="SI"}
        return dict(tiendas=stores,metas=metas,submetas=sub,participaciones=dict(shares),disney=ids)
    finally:wb.close()

def generar(db,rid,inicio,fin,cfg,root,*,corte=None,autorizaciones=None):
    if rid not in REPORTS:raise ValueError("Reporte desconocido")
    a,b=date.fromisoformat(inicio),date.fromisoformat(fin)
    if a>b:raise ValueError("Periodo invertido")
    period=[inicio,fin]
    def blocked(reason):return dict(periodo=period,estado="PENDIENTE",motivo=reason,filas=[])
    root=Path(root);t=cfg["tiendas"];auth=autorizaciones or {}
    full_month=a.year==b.year and a.month==b.month and a.day==1 and b.day==monthrange(a.year,a.month)[1]
    lo,hi=db.execute("SELECT MIN(fecha),MAX(fecha) FROM ventas").fetchone()
    if rid not in {"levis"} and (not lo or inicio<lo or fin>hi):
        return blocked("Periodo fuera de cobertura de ventas")
    try:
        if rid=="ropa_mensual" or rid=="lenceria_mensual":
            if not full_month:return blocked("Seleccionar mes completo")
            result=motor(rid)(db,a.year,a.month,t)
        elif rid=="disney":
            result=motor(rid)(db,cfg["disney"],inicio,fin,t)
        elif rid=="lenceria_semanal":
            from reportes_comerciales_lenceria import leer_metas
            m,r=leer_metas(root/REPORTS[rid].template)
            result=motor(rid)(db,inicio,fin,t,m,r)
        elif rid=="calcetas":
            from reportes_comerciales_calcetas import ventas_calcetas
            source=ventas_calcetas(db,inicio,fin,t)
            if source["ventas"] is None:return blocked("La extracción no contiene Grupo RLN Calcetines")
            shares=auth.get("calcetas_participaciones")
            if not shares:return blocked("Distribución de metas Calcetas pendiente de validar")
            m=cfg["metas"].get((a.year,a.month,"O_CALCETINES"))
            if m is None:return blocked("Meta de Calcetas no cargada")
            result=motor(rid)(m,shares,source["ventas"],inicio,fin)
        elif rid=="posicionamiento":
            from reportes_comerciales_posicionamiento import homologar
            if not full_month or (a.year,a.month)!=(2026,11):return blocked("Metas de subcategoría autorizadas sólo para noviembre 2026")
            metas={s:v for (y,m,s),v in cfg["submetas"].items() if (y,m)==(a.year,a.month)}
            shares=cfg["participaciones"].get((a.year,a.month),{})
            rows=list(db.execute("SELECT familia,grupo,subcat,tienda,SUM(piezas),SUM(pesos) FROM ventas WHERE fecha BETWEEN ? AND ? GROUP BY 1,2,3,4",(inicio,fin)))
            present={homologar(r[2]) for r in rows if key(r[0])=="OTROS"}
            if not metas or not set(metas)<=present:return blocked("Faltan subcategorías de Otras Líneas en la extracción original")
            result=motor(rid)(rows,t,metas,shares)
        elif rid=="basicos":
            cat=auth.get("basicos_ids")
            if not cat:return blocked("IDs candidatos de Básicos pendientes de autorización")
            result=motor(rid)(db,cat,inicio,fin,t,corte)
        elif rid=="levis":
            ids=auth.get("levis_ids")
            if not ids:return blocked("IDs de Levi's y Accesorios pendientes de autorización")
            valid=bool(lo and inicio>=lo and fin<=hi)
            result=motor(rid)(db,ids,inicio if valid else None,fin if valid else None,corte,t,clasificacion=auth.get("levis_clasificacion"))
        elif rid=="proyecciones":
            from reportes_comerciales_proyecciones import leer_plantilla,GRUPOS
            if (a.year,a.month)!=(2026,12) or a.day!=1 or a.month!=b.month:
                return blocked("Históricos/factores de proyección disponibles sólo para diciembre 2026")
            hist=leer_plantilla(root/REPORTS[rid].template)
            metas={g:cfg["metas"].get((a.year,a.month,v[0])) for g,v in GRUPOS.items()}
            result=motor(rid)(db,a.year,a.month,b.day,metas,hist,{g:h["factores"] for g,h in hist.items()})
        else:raise ValueError("Reporte no mapeado")
        result["periodo"]=period
        result["estado"]="PRUEBA_NO_OFICIAL"
        return result
    except (ValueError,FileNotFoundError,KeyError,StopIteration) as exc:
        return blocked(str(exc))
