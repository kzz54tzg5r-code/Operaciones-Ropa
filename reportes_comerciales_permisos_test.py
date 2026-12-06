"""Pruebas del contrato de permisos (sin cuentas ni datos reales)."""
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import FastAPI,Request,HTTPException
from fastapi.testclient import TestClient
from reportes_comerciales_web import install

def selftest():
    with tempfile.TemporaryDirectory() as tmp:
        app=FastAPI()
        # Simular exactamente la interfaz de require_user; integración real
        # depende de la sesión de Operaciones Ropa, no de estos encabezados.
        def require_user(request:Request,roles=None):
            role=request.headers.get("X-Test-Role")
            if not role:raise HTTPException(401,"Sesión requerida")
            if role not in roles:raise HTTPException(403,"No autorizado")
            preview=request.headers.get("X-Test-Preview","")
            return dict(username="prueba",role=role,real_role="superadmin" if preview else role,
                        view_role=preview,must_change_password=request.headers.get("X-Test-Password")=="1")
        web=SimpleNamespace(app=app,require_user=require_user)
        env={"REPORTES_COMERCIALES_DATA":str(Path(tmp)/"comercial"),"REPORTES_COMERCIALES_ALCANCE":"PRUEBA","REPORTES_COMERCIALES_ORIGIN":"https://prueba.example"}
        with patch.dict(os.environ,env):
            install(web,enabled=True)
        with TestClient(app) as client:
            url="/api/reportes-comerciales/estado"
            assert client.get(url).status_code==401
            for role in ("tienda","colaborador_lenceria","colaborador_operativo"):
                assert client.get(url,headers={"X-Test-Role":role}).status_code==403
            assert client.get(url,headers={"X-Test-Role":"director"}).json()["puede_cargar"] is False
            assert client.get(url,headers={"X-Test-Role":"admin"}).json()["puede_cargar"] is True
            assert client.get(url,headers={"X-Test-Role":"admin","X-Test-Password":"1"}).status_code==403
            assert client.post("/api/reportes-comerciales/carga",headers={"X-Test-Role":"director"}).status_code==403
            assert client.post("/api/reportes-comerciales/carga",headers={"X-Test-Role":"admin","X-Test-Preview":"admin","Origin":"https://prueba.example"}).status_code==403
            assert client.post("/api/reportes-comerciales/carga",headers={"X-Test-Role":"admin","Origin":"https://otro.example"}).status_code==403
            assert client.get("/reportes-comerciales",headers={"X-Test-Role":"director"}).status_code==200
            assert 'id="carga"' not in client.get("/reportes-comerciales",headers={"X-Test-Role":"director"}).text
            assert 'id="carga"' in client.get("/reportes-comerciales",headers={"X-Test-Role":"admin"}).text
            assert client.get("/api/reportes-comerciales/reporte/disney?inicio=2026-11-01&fin=2026-11-30",headers={"X-Test-Role":"director"}).status_code==409
            # La consulta de cierres sólo se permite a roles de compañía.
            base="/api/reportes-comerciales"
            assert client.get(base+"/cierres").status_code==401
            assert client.get(base+"/cierres",headers={"X-Test-Role":"tienda"}).status_code==403
            assert client.get(base+"/cierres",headers={"X-Test-Role":"director"}).json()=={"cierres":[]}
            for url in (base+"/configuracion",base+"/cierres?tipo=mes&anio=2026&numero=11&reportes=disney",base+"/cierres/1/reabrir?motivo=prueba"):
                assert client.post(url,headers={"X-Test-Role":"director","Origin":"https://prueba.example"}).status_code==403
                assert client.post(url,headers={"X-Test-Role":"admin","X-Test-Preview":"admin","Origin":"https://prueba.example"}).status_code==403
                assert client.post(url,headers={"X-Test-Role":"admin","Origin":"https://otro.example"}).status_code==403
            assert client.get(base+"/cierres/1/archivo",headers={"X-Test-Role":"director"}).status_code==404
            assert client.post(base+"/cierres?tipo=mes&anio=2026&numero=11&reportes=disney",headers={"X-Test-Role":"admin","Origin":"https://prueba.example"}).status_code==409
if __name__=="__main__":selftest()

