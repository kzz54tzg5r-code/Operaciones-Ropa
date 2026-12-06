"""Registro central de los nueve reportes y exportación por plantilla original.
Laboratorio, sin conexión a producción. Los archivos comerciales se montan fuera
de GitHub. Sólo se habilita exportación actualizada para adaptadores validados.
"""
from dataclasses import dataclass
from pathlib import Path
from io import BytesIO
from importlib import import_module
import math

@dataclass(frozen=True)
class Report:
    title: str
    template: str
    sheets: tuple
    engine: str
    function: str
    adapter: str = ""

REPORTS = {
    "posicionamiento": Report("Posicionamiento", "VTAS VS META OTRAS LINEAS SEM 49.xlsx", ("POSICIONAMIENTO",), "reportes_comerciales_posicionamiento", "calcular", "posicionamiento_v1"),
    "lenceria_semanal": Report("Lencería semanal", "LENCERIA SEM 49.xlsx", ("NOVIEMBRE",), "reportes_comerciales_lenceria", "calcular", "lenceria_v1"),
    "calcetas": Report("Calcetas", "CALCETAS SEM 48.xlsx", ("OCT TDA GRANDES",), "reportes_comerciales_calcetas", "calcular", "calcetas_v1"),
    "ropa_mensual": Report("Ropa mensual", "ROPA DICIEMBRE 2026.xlsx", ("NOV","DIC"), "reportes_comerciales_ropa_mensual", "calcular", "ropa_mensual_v1"),
    "lenceria_mensual": Report("Lencería mensual", "LENCERIA NOVIEMBRE.xlsx", ("NOVIEMBRE","DICIEMBRE"), "reportes_comerciales_lenceria_mensual", "calcular", "lenceria_mensual_v1"),
    "disney": Report("Disney", "VENTA DISNEY ROPA X MESx.xlsx", ("DISNEY RANK","DISNEY AÑO COMPLETO"), "reportes_comerciales_disney", "calcular", "disney_v1"),
    "basicos": Report("Básicos Otoño", "VENTA BASICOS OTOÑO.xlsx", ("S148","S149","1022","3014","NOEL","0345","SID","NGER","L18D","V96","3001","1214","178M","HOLI","9240","HC10","COBIJA LICENCIA","CALCETAS","CATALOGO JEANS"), "reportes_comerciales_basicos", "calcular", "basicos_v1"),
    "levis": Report("Levi's", "VENTAS LEVIS DIC 2025 Y ENE FEB 2026.xlsx", ("DICIEMBRE GRAL","ENERO GRAL","FEBRERO GRAL","DICIEMBRE","ENERO","FEBRERO"), "reportes_comerciales_levis", "consultar", "levis_v1"),
    "proyecciones": Report("Proyecciones", "Proyecciones Diciembre.xlsx", ("RESUMEN","DIC"), "reportes_comerciales_proyecciones", "calcular", "proyecciones_v1"),
}

def catalogo(root):
    """Estado técnico, no equivale a reporte listo."""
    root=Path(root)
    rows=[]
    for key,r in REPORTS.items():
        rows.append(dict(id=key,reporte=r.title,plantilla_disponible=(root/r.template).is_file(),
                         motor=r.engine,exportador=r.adapter or None,
                         estado="ADAPTADOR DE PRUEBA" if r.adapter else "PENDIENTE MAPEO"))
    return rows

def motor(report_id):
    r=REPORTS[report_id]
    return getattr(import_module(r.engine),r.function)

def _number(value):
    if value is None:return None
    if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value):
        raise ValueError("Medida inválida")
    return value

def lenceria_v1(wb,payload):
    """Preserva la tabla original y sus reglas visuales.
    Sólo acepta 19 grupos del diseño vigente. No deja históricos/inventarios
    antiguos en la salida. Pendientes en blanco. Totales con alcance comparable.
    """
    ws=wb["NOVIEMBRE"]
    if ws["B1"].value!="LENCERIA" or ws["E3"].value!="REAL 26":
        raise ValueError("Plantilla de Lencería distinta a la autorizada")
    rows=payload["filas"]
    if len(rows)!=19 or len({r["tienda"] for r in rows})!=19:
        raise ValueError("Validar 19 grupos de tienda antes de exportar")
    inicio,fin=payload["periodo"]
    from datetime import date
    a,b=date.fromisoformat(inicio),date.fromisoformat(fin)
    if a>b:raise ValueError("Periodo invertido")
    ordered=sorted(rows,key=lambda r:(r.get("venta") is None,-(r.get("venta") or 0),r["tienda"]))
    ws["B2"]=f"PRUEBA {inicio} / {fin}"
    ws["C1"]="LENCERIA · PRUEBA · DATOS FALTANTES EN BLANCO"
    ws["B3"]="TIENDA";ws["G3"]="26 VS META";ws["I3"]="26 VS META"
    total=sum(_number(r.get("venta")) or 0 for r in ordered)
    for i,r in enumerate(ordered,4):
        v=_number(r.get("venta"));m=_number(r.get("meta"));rule=_number(r.get("regla"))
        part=v/total if v is not None and total else None
        values=[r.get("posicion") if v is not None else None,str(r["tienda"]),None,m,v,None,
            v-m if v is not None and m is not None else None,None,
            v/m-1 if v is not None and m else None,rule,part,
            part/rule-1 if part is not None and rule else None,None,None,None]
        for j,value in enumerate(values,1):ws.cell(i,j).value=value
    for col in ("C","D","E","F","G","H","I"):ws[f"{col}2"]=None
    # No comparar ventas de grupos sin meta con el presupuesto de otros grupos.
    known=[r for r in ordered if r.get("venta") is not None and r.get("meta") is not None]
    ws["E2"]=total
    if known and all(r.get("meta") is not None for r in ordered if r.get("venta") is not None):
        m=sum(r["meta"] for r in known)
        ws["D2"]=m;ws["G2"]=total-m;ws["I2"]=total/m-1 if m else None
    for col in ("M","N","O"):ws[f"{col}23"]=None
    ws.print_area="A1:O23"
    # Excel incluye hojas de referencia; el PDF sólo debe mostrar NOVIEMBRE.
    return ("NOVIEMBRE",)

def exportar_excel(report_id,root,payload):
    from openpyxl import load_workbook
    report=REPORTS[report_id]
    from reportes_comerciales_plantillas_otros import calcetas,posicionamiento
    from reportes_comerciales_plantillas_mensuales import ropa_mensual,lenceria_mensual,disney,proyecciones
    from reportes_comerciales_plantillas_articulos import basicos,levis
    adapters={"lenceria_v1":lenceria_v1,"calcetas_v1":calcetas,"posicionamiento_v1":posicionamiento,
        "ropa_mensual_v1":ropa_mensual,"lenceria_mensual_v1":lenceria_mensual,"disney_v1":disney,
        "proyecciones_v1":proyecciones,"basicos_v1":basicos,"levis_v1":levis}
    if payload.get("estado")=="PENDIENTE":
        raise ValueError("No exportar información incompleta como reporte generado")
    if report.adapter not in adapters:
        raise NotImplementedError("Mapeo de plantilla aún no validado")
    path=Path(root)/report.template
    if not path.is_file():raise FileNotFoundError(report.template)
    if report_id=="posicionamiento":
        from reportes_comerciales_posicionamiento_compacto import exportar
        return exportar(path,payload)
    wb=load_workbook(path,keep_links=False)
    try:
        selected=adapters[report.adapter](wb,payload)
        result=BytesIO()
        wb.save(result)
        return result.getvalue(),selected
    finally:wb.close()

def exportar_pdf(report_id,root,payload,renderer):
    """renderer(xlsx_bytes, hojas) debe ser un convertidor confiable y aislado,
    con límites de RAM, tiempo y tamaño. No enviar las hojas auxiliares al PDF.
    Nunca sustituir el diseño por una tabla genérica. Sin renderer configurado,
    el Centro de Control debe mostrar PDF pendiente, no una descarga falsa.
    """
    if not callable(renderer):raise RuntimeError("Renderizador PDF no configurado")
    data,sheets=exportar_excel(report_id,root,payload)
    pdf=renderer(data,sheets)
    if not isinstance(pdf,bytes) or not pdf.startswith(b"%PDF-"):
        raise ValueError("Conversión PDF inválida")
    return pdf
