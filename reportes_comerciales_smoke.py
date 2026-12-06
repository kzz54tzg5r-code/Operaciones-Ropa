"""Servicio público de comprobación técnica: sin información comercial, cuentas
reales, cargas ni acceso a la base de producción. Usa únicamente datos sintéticos."""
from contextlib import asynccontextmanager
from io import BytesIO
from fastapi import FastAPI
from fastapi.responses import HTMLResponse,JSONResponse
from reportes_comerciales_cargas import selftest as test_cargas
from reportes_comerciales_permisos_test import selftest as test_permisos
from reportes_comerciales_pdf import renderizar
from reportes_comerciales_exportacion import REPORTS,motor
from openpyxl import Workbook

def checks():
    result={}
    for name,fn in (("cargas_independientes",test_cargas),("permisos_sinteticos",test_permisos)):
        try:fn();result[name]="OK"
        except Exception:result[name]="ERROR"
    try:
        assert len(REPORTS)==9 and all(callable(motor(r)) and REPORTS[r].adapter for r in REPORTS)
        result["registro_motores"]="OK"
    except Exception:result["registro_motores"]="ERROR"
    try:
        wb=Workbook();ws=wb.active;ws.title="PRUEBA"
        ws["A1"]="Prueba sintética";ws["B1"]=123
        ws.print_area="A1:B1"
        aux=wb.create_sheet("NO_IMPRIMIR");aux["A1"]="Auxiliar"
        buf=BytesIO();wb.save(buf);wb.close()
        pdf=renderizar(buf.getvalue(),["PRUEBA"],timeout=45)
        assert pdf.startswith(b"%PDF-")
        result["pdf_sintetico"]="OK"
    except Exception:result["pdf_sintetico"]="ERROR"
    return result

@asynccontextmanager
async def lifespan(app):
    app.state.checks=checks()
    yield

app=FastAPI(title="Laboratorio Reportes Comerciales",lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
@app.get("/healthz")
def health():
    result=app.state.checks
    ready=all(v=="OK" for v in result.values())
    return JSONResponse(dict(estado="OK" if ready else "ERROR",pruebas=result,datos="SINTETICOS",produccion=False),status_code=200 if ready else 503)
@app.get("/",response_class=HTMLResponse)
def inicio():
    result=app.state.checks
    rows="".join(f"<tr><td>{k.replace('_',' ')}</td><td>{v}</td></tr>" for k,v in result.items())
    return HTMLResponse("<!doctype html><html lang=es><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Reportes Comerciales · Laboratorio</title><style>body{font:16px system-ui;margin:0;background:#f4f6fa;color:#19365c}header{background:#19365c;color:white;padding:24px}main{max-width:750px;padding:22px;margin:auto}table{border-collapse:collapse;background:white;width:100%}td{border:1px solid #dce3ed;padding:12px}</style><header>Operaciones Ropa | Laboratorio de Reportes Comerciales</header><main><h1>Validación técnica</h1><p>Pruebas sintéticas. No hay datos privados, usuarios ni acceso a producción.</p><table>"+rows+"</table><p>Los resultados de este servicio no equivalen a la liberación del módulo comercial completo.</p></main></html>")
