from io import BytesIO
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape
import zipfile
from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfReader
from reportes_privados_integracion import install
from reportes_proyecciones_lineas import parse
def sample(tipo,nav_value=None):
    ns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rr="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg="http://schemas.openxmlformats.org/package/2006/relationships"
    group="OTRAS LINEAS" if tipo=="ol" else "ROPA DAMA"
    dailyname="DICIEMBRE 26" if tipo=="ol" else "DIC"
    summary={"C3":"Venta 24 Acum Dic Total mes","D3":"Venta 25 Acum Dic Total mes","E3":"PPTO 26","F3":"Venta Día 24","G3":"Venta Día 25","H3":"Venta Día 26","I3":"var %","M3":"Proy","B5":group,"C5":100,"D5":120,"E5":150,"F5":10,"G5":12,"H5":15,"I5":.5,"M5":160,"B10":"NAVIDAD","I10":"#DIV/0!","B12":"TOTAL CC:","C12":100,"D12":120,"E12":150,"H12":15,"M12":160}
    if nav_value is not None:summary["C10"]=nav_value
    if tipo=="ropa":
        summary.update({"B6":"ROPA CABALLERO","B7":"ROPA INFANTIL","B8":"LENCERIA"})
    daily={"A3":group,"C5":2024,"J5":2025,"R5":2026,"C7":"01/12/2024","D7":3,"E7":10,"J7":"01/12/2025","K7":4,"L7":12,"R7":"01/12/2025","S7":5,"T7":15,"C8":"Total","E8":100,"J8":"Total","L8":120,"R8":"Total","T8":160,"A12":"TOONS /NAVIDAD","C14":2024,"J14":2025,"R14":2026,"C16":"01/12/2024","E16":999,"J16":"01/12/2025","L16":999,"R16":"01/12/2026","T16":999}
    def xml(data):
        import re
        rows={}
        for ref,v in data.items():
            i=int(re.search(r"\d+$",ref).group())
            c=f'<c r="{ref}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' if isinstance(v,str) else f'<c r="{ref}"><v>{v}</v></c>'
            rows.setdefault(i,[]).append(c)
        return f'<worksheet xmlns="{ns}"><sheetData>'+''.join(f'<row r="{i}">'+''.join(c)+'</row>' for i,c in sorted(rows.items()))+'</sheetData></worksheet>'
    b=BytesIO()
    with zipfile.ZipFile(b,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml",f'<workbook xmlns="{ns}" xmlns:r="{rr}"><sheets><sheet name="RESUMEN" sheetId="1" r:id="rId1"/><sheet name="{dailyname}" sheetId="2" r:id="rId2"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml",xml(summary));z.writestr("xl/worksheets/sheet2.xml",xml(daily))
    return b.getvalue()
def run():
    for tipo in ("ropa","ol"):
        d=parse(sample(tipo),tipo);assert len(d["tablas"])==2
        assert not any("NAVIDAD" in str(t["title"]).upper() or any("NAVIDAD" in str(v).upper() for row,_ in t["rows"] for v in row) for t in d["tablas"])
        assert not any(v==999 for t in d["tablas"] for row,_ in t["rows"] for v in row)
        assert d["tablas"][0]["rows"][-1][0][-1]==160
        try:parse(sample(tipo,10),tipo)
        except ValueError as ex:assert "Navidad" in str(ex)
        else:raise AssertionError("Navidad con valores no conciliados")
    with TemporaryDirectory() as tmp:
        app=FastAPI()
        def current(req):
            role=req.headers.get("X-Test-Role")
            return dict(username="test",role=role,real_role=role,view_role="",must_change_password=False) if role else None
        def require(req,roles=None):
            u=current(req)
            if not u:raise HTTPException(401,"Sesión requerida")
            if roles and u["role"] not in roles:raise HTTPException(403,"No autorizado")
            return u
        install(SimpleNamespace(app=app,DATA_ROOT=Path(tmp),current_user=current,require_user=require),legacy_imports=True)
        admin={"X-Test-Role":"superadmin","Origin":"https://operaciones-ropa.onrender.com"}
        director={"X-Test-Role":"director","Origin":"https://operaciones-ropa.onrender.com"}
        with TestClient(app) as c:
            ep="/api/reportes-comerciales/proyecciones/cargar"
            for tipo in ("ropa","ol"):
                params=dict(tipo=tipo,nombre="proyeccion.xlsx")
                assert c.post(ep,params=params,content=sample(tipo),headers=director).status_code==403
                resp=c.post(ep,params=params,content=sample(tipo),headers=admin);assert resp.status_code==200,resp.text
                page=c.get("/reportes-comerciales/proyecciones",params={"tipo":tipo},headers=director)
                assert page.status_code==200 and "Ropa" in page.text and "Otras Líneas" in page.text
                for vista in (0,1):
                    res=c.get("/reportes-comerciales/proyecciones/archivo",params=dict(tipo=tipo,vista=vista),headers=director)
                    assert res.status_code==200
                    doc=PdfReader(BytesIO(res.content));assert len(doc.pages)==1 and "NAVIDAD" not in doc.pages[0].extract_text().upper()
    print("OK: Proyecciones Ropa/OL, Navidad excluida, control de totales, permisos y PDF")
if __name__=="__main__":run()
