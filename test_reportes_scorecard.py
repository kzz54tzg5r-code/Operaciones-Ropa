from io import BytesIO
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape
from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfReader
from PIL import Image
import zipfile,re
from reportes_privados_integracion import install
from reportes_scorecard import parse
def sample(tipo):
    ns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rr="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg="http://schemas.openxmlformats.org/package/2006/relationships"
    names=["SCORECARD GERENTE","SCORECARD SUPERVISOR"] if tipo=="ropa" else ["SEM 27"]
    title="SCORECARD TIENDAS ROPA OCTUBRE" if tipo=="ropa" else "SCORECARD TIENDAS OTRAS LINEAS SEPTIEMBRE"
    total="V" if tipo=="ropa" else "U"
    def xml(supervisor):
        h=3 if supervisor else 2
        data={"C1":title,f"C{h}":46296 if supervisor else ("OCTUBRE 2026" if tipo=="ropa" else "SEPTIEMBRE 2026"),f"D{h}":"TDA A",f"E{h}":"TDA B",f"{total}{h}":"TOTAL "+("ROPA" if tipo=="ropa" else "OL"),"C5":"NOMINA","D5":1234567,"C6":"NOMBRE:","D6":"NOMBRE PRIVADO","C7":"PUESTO","D7":"Supervisor","C10":"ASISTENCIA","D10":4,"C15":"PORCENTAJE CUMPLIMIENTO:","D15":.75,"E15":.5,f"{total}15":.625,"C16":"RANKING","D16":1,"A19":"PRESUPUESTO VS META","C19":"VENTA 2025","D19":100,"C20":"VENTA 2026","D20":120,"C21":"% VARIACIÓN","D21":.2,"C29":"PONDERACIÓN (30%)","D29":.3,f"{total}29":.15,"C34":"DDI (MENOR 90 DDI)","D34":80,"C36":"PONDERACIÓN (20%)","D36":.2,"C37":"RESULTADO DE NEGADOS","D37":"#DIV/0!"}
        if supervisor or tipo=="ol":
            data.update({"A24":"FINDE SEM 44" if supervisor else "3X2","C24":"RESULTADO FINDE SEM 44" if supervisor else "RESULTADO FINDE","D24":.3,"E24":1.38,"C25":"PUNTOS A TOPA","D25":10,"E25":30 if supervisor else 20})
        rows={}
        for ref,v in data.items():
            i=int(re.search(r"\d+$",ref).group())
            c=f'<c r="{ref}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' if isinstance(v,str) else f'<c r="{ref}"><v>{v}</v></c>'
            rows.setdefault(i,[]).append(c)
        return f'<worksheet xmlns="{ns}"><sheetData>'+''.join(f'<row r="{i}"'+(' hidden="1"' if i==10 else '')+'>'+''.join(c)+'</row>' for i,c in sorted(rows.items()))+'</sheetData></worksheet>'
    b=BytesIO()
    with zipfile.ZipFile(b,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml",f'<workbook xmlns="{ns}" xmlns:r="{rr}"><sheets>'+''.join(f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i,n in enumerate(names,1))+'</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",f'<Relationships xmlns="{pkg}">'+''.join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i,n in enumerate(names,1))+'</Relationships>')
        for i,n in enumerate(names,1):z.writestr(f"xl/worksheets/sheet{i}.xml",xml(i==2))
    return b.getvalue()
def run():
    for tipo in ("ropa","ol"):
        d=parse(sample(tipo),tipo)
        assert d["periodo"]==("2026-10" if tipo=="ropa" else "2026-09")
        assert len(d["vistas"])==(2 if tipo=="ropa" else 1)
        for v in d["vistas"]:
            assert v["score"]==.625 and v["tiendas"]==2
            assert "NOMBRE PRIVADO" not in str(v) and "1234567" not in str(v) and "ASISTENCIA" not in str(v)
            assert "$120" in str(v) and "20.0%" in str(v) and "#DIV/0!" in str(v)
    with TemporaryDirectory() as tmp:
        app=FastAPI()
        def current(req):
            role=req.headers.get("X-Test-Role")
            return dict(username="test",role=role,real_role=role,view_role=req.headers.get("X-Test-Preview",""),must_change_password=False) if role else None
        def require(req,roles=None):
            u=current(req)
            if not u:raise HTTPException(401,"Sesión requerida")
            if roles and u["role"] not in roles:raise HTTPException(403,"No autorizado")
            return u
        install(SimpleNamespace(app=app,DATA_ROOT=Path(tmp),current_user=current,require_user=require),legacy_imports=True)
        admin={"X-Test-Role":"superadmin","Origin":"https://operaciones-ropa.onrender.com"}
        director={"X-Test-Role":"director","Origin":"https://operaciones-ropa.onrender.com"}
        with TestClient(app) as c:
            ep="/api/reportes-comerciales/scorecard/cargar"
            assert "Scorecard" in c.get("/reportes-comerciales",headers=admin).text
            assert "Consultar Scorecard" in c.get("/reportes-comerciales/administracion",headers=admin).text
            for tipo in ("ropa","ol"):
                q=dict(tipo=tipo,nombre="scorecard.xlsx");b=sample(tipo)
                assert c.post(ep,params=q,content=b,headers=director).status_code==403
                assert c.post(ep,params=q,content=b,headers={**admin,"Origin":"https://bad.example"}).status_code==403
                assert c.post(ep,params=q,content=b,headers={**admin,"X-Test-Preview":"superadmin"}).status_code==403
                r=c.post(ep,params=q,content=b,headers=admin);assert r.status_code==200,r.text
                assert c.post(ep,params=q,content=b,headers=admin).status_code==422
                page=c.get("/reportes-comerciales/scorecard",params={"tipo":tipo},headers=director)
                assert page.status_code==200 and "62.5%" in page.text and "NOMBRE PRIVADO" not in page.text
                assert c.get("/reportes-comerciales/scorecard",params={"tipo":tipo}).status_code==401
                for vista in range(2 if tipo=="ropa" else 1):
                    for ext in ("pdf","png"):
                        r=c.get("/reportes-comerciales/scorecard/archivo",params=dict(tipo=tipo,vista=vista,formato=ext),headers=director)
                        assert r.status_code==200
                        if ext=="pdf":
                            doc=PdfReader(BytesIO(r.content));assert len(doc.pages)==1 and "NOMBRE PRIVADO" not in doc.pages[0].extract_text()
                        else:Image.open(BytesIO(r.content)).verify()
            import hashlib
            for tipo in ("ropa","ol"):
                view=1 if tipo=="ropa" else 0
                periodo="2026-10" if tipo=="ropa" else "2026-09"
                q=dict(tipo=tipo,periodo=periodo,vista=view)
                ep="/api/reportes-comerciales/scorecard/manual"
                data=dict(fuente=hashlib.sha256(sample(tipo)).hexdigest(),revision=0,valores={"TDA A":40,"TDA B":138})
                # El ZIP de prueba se genera en el mismo segundo; para evitar depender de su timestamp, lee el hash realmente importado.
                import json
                saved=json.loads((Path(tmp)/"reportes_comerciales_independiente"/"scorecard"/tipo/(periodo+".json")).read_text())
                data["fuente"]=saved["sha256"]
                page=c.get("/reportes-comerciales/scorecard",params=q,headers=admin)
                assert "Editar resultados por tienda" in page.text
                assert c.post(ep,params=q,json=data,headers=director).status_code==403
                assert c.post(ep,params=q,json=data,headers={**admin,"Origin":"https://bad.example"}).status_code==403
                assert c.post(ep,params=q,json={**data,"valores":{"FALSA":40}},headers=admin).status_code==422
                response=c.post(ep,params=q,json=data,headers=admin);assert response.status_code==200,response.text
                assert c.post(ep,params=q,json=data,headers=admin).status_code==422
                page=c.get("/reportes-comerciales/scorecard",params=q,headers=director)
                assert "RESULTADO MANUAL" in page.text and "138%" in page.text and "Editar resultados por tienda" not in page.text
                pdf=c.get("/reportes-comerciales/scorecard/archivo",params=q,headers=director)
                doc=PdfReader(BytesIO(pdf.content));assert len(doc.pages)==1 and "138%" in doc.pages[0].extract_text()
                response=c.post(ep,params=q,json={**data,"revision":response.json()["revision"],"valores":{"TDA A":0,"TDA B":None}},headers=admin)
                assert response.status_code==200,response.text
                assert json.loads((Path(tmp)/"reportes_comerciales_independiente"/"scorecard"/tipo/(periodo+".json")).read_text())==saved
            print("CAPTURA MANUAL OK: FINDE, 3x2, permisos, revision, valores >100%, cero, pendientes y PDF")
    print("SCORECARD OK: Ropa Gerente/Supervisor, OL, cierre, datos privados, roles, PDF/PNG")
if __name__=="__main__":run()
