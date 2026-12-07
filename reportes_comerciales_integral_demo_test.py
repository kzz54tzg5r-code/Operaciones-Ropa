"""Pruebas integrales HTTP del laboratorio, sin datos reales."""
from io import BytesIO
from zipfile import ZipFile
import json
from time import perf_counter
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image
from pypdf import PdfReader
from reportes_comerciales_smoke import app
from reportes_comerciales_vistas_excel import REPORTS,VIEWS

def verify(r,ext):
    assert r.status_code==200,(r.status_code,r.text[:300] if r.status_code!=200 else "")
    if ext=="xlsx":
        w=load_workbook(BytesIO(r.content),read_only=True,data_only=True);assert w.sheetnames;w.close()
    elif ext=="png":
        Image.open(BytesIO(r.content)).verify()
    elif ext=="pdf":
        p=PdfReader(BytesIO(r.content));assert len(p.pages)>0
        assert any("FICTICI" in (pg.extract_text() or "").upper() or "DEMOSTRACI" in (pg.extract_text() or "").upper() for pg in p.pages[:2])
    assert "attachment" in r.headers.get("content-disposition","")

def selftest():
    t=perf_counter();views=0;files=0
    params=dict(inicio="2026-11-01",fin="2026-11-22",tienda="TODAS")
    with TestClient(app) as client:
        health=client.get("/healthz")
        assert health.status_code==200,health.text
        for url in ("/","/administracion","/administracion/diseno","/ejecutivo/storytelling"):
            r=client.get(url,params=params);assert r.status_code==200,(url,r.status_code)
            assert "PRICE SHOES" in r.text
        for rid in REPORTS:
            for vv in VIEWS.get(rid,["REPORTE"]):
                r=client.get("/vista/"+rid,params={**params,"vista":vv})
                assert r.status_code==200,(rid,vv,r.status_code)
                assert 'data-report="'+rid+'"' in r.text
                views+=1
                for ext in ("xlsx","pdf","png"):
                    r=client.get("/vista/"+rid+"/archivo",params={**params,"vista":vv,"formato":ext})
                    verify(r,ext);files+=1
                print("OK",rid,vv,flush=True)
            r=client.get("/vista/"+rid,params={**params,"tienda":"VALLEJO"})
            assert r.status_code==200 and "VALLEJO" in r.text
        for family in ("TODAS","ROPA","OTRAS LÍNEAS"):
            for ext in ("xlsx","pdf","png"):
                verify(client.get("/ejecutivo/archivo",params={**params,"familia":family,"formato":ext}),ext);files+=1
        for bad in (dict(inicio="2026-11-23",fin="2026-11-22"),dict(tienda="NO_EXISTE"),dict(fin="fecha")):
            r=client.get("/vista/posicionamiento",params={**params,**bad})
            assert r.status_code==422,(bad,r.status_code)
        assert client.get("/vista/posicionamiento/archivo",params={**params,"formato":"exe"}).status_code==422
        r=client.get("/api/demo/lote/zip",params=[*params.items(),("formato","todos"),*[("reportes",rid) for rid in REPORTS]])
        assert r.status_code==200,(r.status_code,r.text[:300] if r.status_code!=200 else "")
        with ZipFile(BytesIO(r.content)) as z:
            assert z.testzip() is None
            c=json.loads(z.read("CONTROL.json"))
            assert len(c["archivos"])==27 and all(x["estado"]=="GENERADO" for x in c["archivos"]),c
            assert len(z.namelist())==28
        assert client.get("/ejecutivo/storytelling",params={**params,"familia":"ROPA"}).text.count('class="scene"')==6
    print(f"INTEGRAL OK: {views} vistas, {files} archivos individuales, 27 archivos en ZIP, {perf_counter()-t:.1f}s")
if __name__=="__main__":selftest()
