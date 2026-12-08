from io import BytesIO
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape
import zipfile
from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfReader
from PIL import Image
from reportes_privados_integracion import install
from reportes_comprador import parse
def sample(tipo):
    sheet,title=("TOTO","LICENCIAS ROPA") if tipo=="ropa" else ("DISNEY","LICENCIAS OL")
    cells={
        "A1":title,"C2":"MAYO","E2":"JULIO","G2":"JULIO","I2":"VENTA TOTAL","K2":"INVENTARIO",
        "A3":"RANK","B3":"TIENDA","C3":"VENTA EN $","D3":"VENTA PZ","E3":"VENTA EN $","F3":"VENTA PZ","G3":"VENTA EN $","H3":"VENTA PZ","I3":"VENTA EN $","J3":"VENTA PZ","K3":"EX TOTAL","L3":"SUG 7","M3":"DDI",
        "A4":1,"B4":"TDA A","C4":100,"D4":4,"E4":999,"F4":999,"G4":250,"H4":10,"I4":350,"J4":14,"K4":100,"L4":2,"M4":50,
        "A5":2026,"C5":100,"D5":4,"G5":250,"H5":10,"I5":350,"J5":14,"K5":99,"L5":2,"M5":49.5,
        "A6":2025,"C6":80,"D6":3,"G6":200,"H6":8,"I6":280,"J6":11,
        "A7":"% VAR","C7":.25,"D7":.3333,"G7":.25,"H7":.25,"I7":.25,"J7":.2727}
    ns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rr="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg="http://schemas.openxmlformats.org/package/2006/relationships"
    buf=BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml",f'<workbook xmlns="{ns}" xmlns:r="{rr}"><sheets><sheet name="{sheet}" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        rows=[]
        for i in range(1,8):
            parts=[]
            for ref,v in cells.items():
                if not ref.endswith(str(i)):continue
                parts.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' if isinstance(v,str) else f'<c r="{ref}"><v>{v}</v></c>')
            rows.append(f'<row r="{i}">{"".join(parts)}</row>')
        z.writestr("xl/worksheets/sheet1.xml",f'<worksheet xmlns="{ns}"><cols><col min="5" max="6" hidden="1"/></cols><sheetData>{"".join(rows)}</sheetData></worksheet>')
    return buf.getvalue()
def run():
    with TemporaryDirectory() as tmp:
        root=Path(tmp);app=FastAPI()
        def current(req):
            role=req.headers.get("X-Test-Role")
            return dict(username="test",role=role,real_role=role,view_role=req.headers.get("X-Test-Preview",""),must_change_password=False) if role else None
        def require(req,roles=None):
            u=current(req)
            if not u:raise HTTPException(401,"Sesión requerida")
            if roles and u["role"] not in roles:raise HTTPException(403,"No autorizado")
            return u
        install(SimpleNamespace(app=app,DATA_ROOT=root,current_user=current,require_user=require),legacy_imports=True)
        admin={"X-Test-Role":"superadmin","Origin":"https://operaciones-ropa.onrender.com"}
        director={"X-Test-Role":"director","Origin":"https://operaciones-ropa.onrender.com"}
        with TestClient(app) as c:
            endpoint="/api/reportes-comerciales/compradores/cargar"
            assert "Consultar ventas por comprador" in c.get("/reportes-comerciales/administracion",headers=admin).text
            assert "Ventas por comprador" in c.get("/reportes-comerciales",headers=admin).text
            for tipo in ("ropa","ol"):
                src=sample(tipo);d=parse(src,tipo)
                assert d["tiendas"]==1 and len(d["encabezados"])==11
                assert d["bandas"]==[("CLASIFICACIÓN",2),("MAYO",2),("JULIO",2),("VENTA TOTAL",2),("INVENTARIO",3)]
                assert d["filas"][0][0][4]==250 and d["filas"][0][0][6]==350
                assert d["controles"]==[{"indicador":"EX TOTAL","diferencia":1.0}]
                q=dict(tipo=tipo,nombre="original.xlsx")
                assert c.post(endpoint,params=q,content=src,headers=director).status_code==403
                assert c.post(endpoint,params=q,content=src,headers={**admin,"Origin":"https://bad.example"}).status_code==403
                assert c.post(endpoint,params=q,content=src,headers={**admin,"X-Test-Preview":"superadmin"}).status_code==403
                r=c.post(endpoint,params=q,content=src,headers=admin);assert r.status_code==200,r.text
                assert c.post(endpoint,params=q,content=src,headers=admin).status_code==422
                assert c.post(endpoint,params={**q,"reemplazar":"true"},content=b"bad",headers=admin).status_code==422
                p=c.get("/reportes-comerciales/compradores",params={"tipo":tipo},headers=director)
                assert p.status_code==200 and "$350" in p.text and "25.0%" in p.text and "EX TOTAL" in p.text
                assert c.get("/reportes-comerciales/compradores",params={"tipo":tipo}).status_code==401
                for ext in ("pdf","png"):
                    u=c.get("/reportes-comerciales/compradores/archivo",params={"tipo":tipo,"formato":ext},headers=director);assert u.status_code==200,u.text[:300] if u.status_code!=200 else ""
                    if ext=="pdf":
                        reader=PdfReader(BytesIO(u.content));assert len(reader.pages)==1 and "$350" in reader.pages[0].extract_text()
                    else:Image.open(BytesIO(u.content)).verify()
            assert not (root/"reportes_comerciales_independiente"/"agregado.sqlite").exists()
    print("COMPRADORES OK: Ropa/OL, columnas ocultas, totales, XLSX, permisos, duplicados, PDF 1 hoja y PNG")
if __name__=="__main__":run()
