"""Descarga masiva de laboratorio. No se mezclan periodos ni se sustituyen
plantillas no mapeadas por borradores. Los archivos privados quedan fuera de Git.
"""
import json
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from datetime import date

def generar_paquete(root, payloads, periodo, formato="ambos", renderer=None, export_excel=None, export_pdf=None):
    from reportes_comerciales_exportacion import REPORTS, exportar_excel, exportar_pdf
    if formato not in {"excel","pdf","ambos"}:raise ValueError("Formato inválido")
    a,b=map(date.fromisoformat,periodo)
    if a>b:raise ValueError("Periodo invertido")
    if not payloads:raise ValueError("Seleccionar reportes")
    if set(payloads)-set(REPORTS):raise ValueError("Reporte desconocido")
    excel=export_excel or exportar_excel
    pdf=export_pdf or exportar_pdf
    result=BytesIO()
    entries=[]
    with ZipFile(result,"w",compression=ZIP_DEFLATED) as z:
        for rid,payload in payloads.items():
            if not isinstance(payload,dict) or list(payload.get("periodo",[]))!=list(periodo):
                entries.append(dict(reporte=rid,estado="OMITIDO",motivo="Periodo no coincide"))
                continue
            for ext in (("xlsx","pdf") if formato=="ambos" else ("xlsx",) if formato=="excel" else ("pdf",)):
                try:
                    if ext=="xlsx":
                        data,_=excel(rid,root,payload)
                        if not isinstance(data,bytes) or not data.startswith(b"PK"):raise ValueError("Excel inválido")
                    else:
                        if renderer is None:raise RuntimeError("PDF pendiente: conversor no configurado")
                        data=pdf(rid,root,payload,renderer)
                        if not isinstance(data,bytes) or not data.startswith(b"%PDF-"):raise ValueError("PDF inválido")
                    filename=f"{rid}_{a}_{b}.{ext}"
                    z.writestr(filename,data)
                    entries.append(dict(reporte=rid,formato=ext,estado="GENERADO_PRUEBA",archivo=filename))
                except Exception as exc:
                    entries.append(dict(reporte=rid,formato=ext,estado="PENDIENTE",motivo=str(exc)))
        z.writestr("CONTROL.json",json.dumps(dict(periodo=list(periodo),estado="LABORATORIO_NO_OFICIAL",resultados=entries),ensure_ascii=False,indent=2))
    return result.getvalue(),entries

def selftest():
    period=["2026-11-01","2026-11-30"]
    data,entries=generar_paquete(".",{"lenceria_semanal":{"periodo":period},"disney":{"periodo":["2025-01-01","2025-01-31"]}},period,
        export_excel=lambda *args:(b"PK-test",["NOVIEMBRE"]))
    with ZipFile(BytesIO(data)) as z:
        assert z.testzip() is None
        assert len(z.namelist())==2
        assert "CONTROL.json" in z.namelist()
    assert [e["estado"] for e in entries]==["GENERADO_PRUEBA","PENDIENTE","OMITIDO"]
if __name__=="__main__":selftest()
