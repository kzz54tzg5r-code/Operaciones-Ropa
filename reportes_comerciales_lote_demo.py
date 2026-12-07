"""Generador masivo público: exclusivamente datos sintéticos.
Reutiliza las vistas y descargas existentes; nunca accede al histórico real.
"""
from datetime import date
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
import json
from threading import Lock
from fastapi import HTTPException, Query
from fastapi.responses import Response
from reportes_comerciales_vistas_excel import REPORTS, VIEWS, STORES, download
LOCK=Lock()

def paquete(ids,inicio,fin,tienda,formato="xlsx",alcance="principal",exporter=download):
    try:a,b=map(date.fromisoformat,(inicio,fin))
    except ValueError:raise HTTPException(422,"Fecha inválida")
    if not 1<=(b-a).days+1<=366 or tienda not in ["TODAS"]+STORES:
        raise HTTPException(422,"Periodo o tienda inválidos")
    ids=list(dict.fromkeys(ids))
    if not ids or set(ids)-set(REPORTS) or formato not in ("xlsx","pdf","png","ambos","todos") or alcance not in ("principal","todas"):
        raise HTTPException(422,"Selección inválida")
    views=[(rid,i,v) for rid in ids for i,v in enumerate(VIEWS.get(rid,["REPORTE"]) if alcance=="todas" else VIEWS.get(rid,["REPORTE"])[:1],1)]
    if formato in ("pdf","ambos","todos") and len(views)>12:
        raise HTTPException(422,"Por estabilidad del laboratorio gratuito, divide los PDF en paquetes de hasta 12 vistas. Los nueve reportes principales caben en un paquete.")
    formats={"ambos":("xlsx","pdf"),"todos":("xlsx","pdf","png")}.get(formato,(formato,))
    out=BytesIO();control=[]
    with ZipFile(out,"w",ZIP_DEFLATED) as z:
        for rid,i,v in views:
            for ext in formats:
                effective_start=inicio
                if rid=="disney":effective_start=date.fromisoformat(fin).replace(month=1,day=1).isoformat()
                if rid=="basicos":effective_start=date.fromisoformat(fin).replace(month=5,day=1).isoformat()
                if rid=="proyecciones":effective_start=date.fromisoformat(fin).replace(day=1).isoformat()
                filename=f"DEMO_{rid}_{i:02d}_{effective_start}_{fin}.{ext}"
                item=dict(reporte=rid,vista=v,formato=ext,periodo_efectivo=[effective_start,fin])
                try:
                    data=exporter(rid,inicio,fin,tienda,v,ext).body
                    if not data.startswith({"xlsx":b"PK","pdf":b"%PDF-","png":b"\x89PNG"}[ext]):raise ValueError("Formato inválido")
                    z.writestr(filename,data);item.update(estado="GENERADO",archivo=filename)
                except Exception:item.update(estado="PENDIENTE",motivo="No se pudo generar esta vista")
                control.append(item)
        z.writestr("CONTROL.json",json.dumps(dict(estado="DEMOSTRACION_SINTETICA",periodo=[inicio,fin],tienda=tienda,archivos=control),ensure_ascii=False,indent=2))
    if not any(r["estado"]=="GENERADO" for r in control):raise HTTPException(503,"No se generó ningún archivo")
    return out.getvalue()

def install(app):
    @app.get("/api/demo/lote/zip")
    def lote(reportes:list[str]=Query(...),inicio:str="2026-11-01",fin:str="2026-11-30",tienda:str="TODAS",formato:str="xlsx",alcance:str="principal"):
        if not LOCK.acquire(False):raise HTTPException(409,"Ya hay un paquete en proceso")
        try:data=paquete(reportes,inicio,fin,tienda,formato,alcance)
        finally:LOCK.release()
        return Response(data,media_type="application/zip",headers={"Content-Disposition":f'attachment; filename="DEMO_reportes_{inicio}_{fin}.zip"',"Cache-Control":"no-store"})

def selftest():
    def fake(*args):return Response(b"PK-test" if args[-1]=="xlsx" else b"%PDF-test")
    data=paquete(list(REPORTS),"2026-11-01","2026-11-30","TODAS",exporter=fake)
    with ZipFile(BytesIO(data)) as z:
        assert z.testzip() is None and len(z.namelist())==10
        assert len(json.loads(z.read("CONTROL.json"))["archivos"])==9
    data=paquete(["disney"],"2026-11-01","2026-11-30","TODAS","ambos","todas",fake)
    with ZipFile(BytesIO(data)) as z:assert len(z.namelist())==5
    try:paquete(list(REPORTS),"2026-11-01","2026-11-30","TODAS","pdf","todas",fake)
    except HTTPException as exc:assert exc.status_code==422
    else:raise AssertionError("Debe limitar PDF")
    # Una descarga real de Excel, además del control de selección.
    data=paquete(["lenceria_semanal"],"2026-11-01","2026-11-30","TODAS")
    with ZipFile(BytesIO(data)) as z:assert z.testzip() is None and len(z.namelist())==2
if __name__=="__main__":selftest()
