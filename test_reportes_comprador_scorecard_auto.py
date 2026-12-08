from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from io import BytesIO
from xml.sax.saxutils import escape
from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfReader
from reportes_privados_integracion import install,import_package,open_db
from reportes_scorecard_automatico import collect,manual_context,validate_metadata
from reportes_compradores_mensual import parse
import gzip,json,re,zipfile
def book(tipo):
    ns="http://schemas.openxmlformats.org/spreadsheetml/2006/main";rr="http://schemas.openxmlformats.org/officeDocument/2006/relationships";pkg="http://schemas.openxmlformats.org/package/2006/relationships"
    if tipo=="vero":
        cells={"F1":2025,"I1":2026,"T1":2025,"X1":2026,"B2":"RANK","C2":"Seccion","D2":"SUB","S2":"TDA","B3":1,"C3":"DAMA","D3":"BLUSA","G3":100,"K3":120,"O3":.2,"R3":1,"S3":"TIENDA A","T3":100,"X3":120,"C4":"TOTAL GENERAL","G4":100,"K4":120,"S4":"TOTAL","T4":100,"X4":120}
        cols=""
    else:
        cells={"A1":"VENTA DEL 1 AL 30 DE NOVIEMBRE","X1":"LENCERIA","A2":"TOP","C2":"SUBCATEGORIA","D2":"MOD 2024","E2":"MOD 2025","F2":"MOD 2026","Y2":"TIENDA","A3":1,"B3":"DAMA","C3":"BRASIERE","O3":100,"P3":120,"A4":"TOTAL GENERAL","O4":100,"P4":120,"X3":1,"Y3":"TIENDA A","AF3":100,"AG3":120,"X4":"TOTAL GENERAL","AF4":100,"AG4":120,"A6":1,"B6":"NIÑA","C6":"TOP","P6":50,"A7":"TOTAL GENERAL","P7":50}
        cols='<cols><col min="4" max="4" hidden="1"/></cols>'
    rows={}
    for ref,v in cells.items():
        i=int(re.search(r"\d+$",ref).group());val=f'<c r="{ref}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' if isinstance(v,str) else f'<c r="{ref}"><v>{v}</v></c>'
        rows.setdefault(i,[]).append(val)
    b=BytesIO()
    with zipfile.ZipFile(b,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml",f'<workbook xmlns="{ns}" xmlns:r="{rr}"><sheets><sheet name="NOVIEMBRE" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml",f'<worksheet xmlns="{ns}">'+cols+'<sheetData>'+''.join(f'<row r="{i}">'+''.join(v)+'</row>' for i,v in sorted(rows.items()))+'<row r="3100"/></sheetData></worksheet>')
    return b.getvalue()
def run():
    for tipo in ("vero","lenceria"):
        d=parse(book(tipo),tipo)["2026-11"];assert len(d["tablas"])==2
        if tipo=="lenceria":
            assert "MOD 2024" not in d["tablas"][0]["h"]
            assert any("NIÑA" in str(row) for row,_ in d["tablas"][0]["rows"])
    with TemporaryDirectory() as tmp:
        root=Path(tmp);app=FastAPI()
        def current(req):
            role=req.headers.get("X-Test-Role")
            return dict(username="test",role=role,real_role=role,view_role="",must_change_password=False) if role else None
        def require(req,roles=None):
            u=current(req)
            if not u:raise HTTPException(401,"Sesión requerida")
            if roles and u["role"] not in roles:raise HTTPException(403,"No autorizado")
            return u
        install(SimpleNamespace(app=app,DATA_ROOT=root,current_user=current,require_user=require))
        folder=root/"reportes_comerciales_independiente";folder.mkdir();dest=folder/"agregado.sqlite";src=root/"test.gz"
        meta={"schema":"PS_RC_AGREGADO_1","estado":"REVISION_NO_OFICIAL","corte_provisional":True,"scorecard":{"version":1,"metas":[["2026-12","ROPA","IZT",200,"fuente"],["2026-12","ROPA","CIA",1000,"plan"]],"modelos":[["2026-12-02","2026-11-02","2026-12-01","ROPA","IZTAPALAPA",3,1,1,1]]}}
        rows=[["v","2025-12-01","IZTAPALAPA","ROPA","DAMA","BLUSA",0,2,0,100,50],["v","2026-12-01","IZTAPALAPA","ROPA","DAMA","BLUSA",0,3,0,150,70],["v","2026-12-01","IZTAPALAPA","OTROS","CALCETINES","CALCETAS",0,1,0,40,20],["i","2026-12-02","IZTAPALAPA","ROPA","DAMA","BLUSA",0,30,2,32,300,3,0]]
        with gzip.open(src,"wt") as f:
            for r in [meta,*rows,{"fin":True,"filas":{"v":3,"i":1},"totales":{"v":[6,0,290,140],"i":[30,2,32,300,3,0]}}]:f.write(json.dumps(r)+"\n")
        import_package(src,dest,"test",False)
        with open_db(dest) as db:
            d=collect(db,"ropa","2026-12");r=d["records"][0]
            assert r["venta"]==150 and r["anterior"]==100 and r["meta"]==200 and r["cumplimiento"]==.75 and r["ddi"]==10 and r["ids"]==3 and not d["complete"]
            assert collect(db,"ropa","2026-11")["records"][0]["ddi"] is None
            assert collect(db,"ol","2026-12")["records"][0]["venta"]==40
        try:validate_metadata({"scorecard":{"version":1,"metas":[["2026-12","ROPA","IZT",1,"x"],["2026-12","ROPA","IZTAPALAPA",2,"y"]],"modelos":[]}})
        except ValueError:pass
        else:raise AssertionError("Meta duplicada")
        admin={"X-Test-Role":"superadmin","Origin":"https://operaciones-ropa.onrender.com"};director={"X-Test-Role":"director","Origin":"https://operaciones-ropa.onrender.com"}
        with TestClient(app) as c:
            q={"tipo":"ropa","periodo":"2026-12"}
            p="/reportes-comerciales/scorecard/automatico";ep="/api/reportes-comerciales/scorecard/manual-auto"
            assert c.get(p,params=q).status_code==401
            resp=c.get(p,params=q,headers=admin);assert resp.status_code==200 and "75.0%" in resp.text and "Scorecard automático" in resp.text
            md,v,ctx=manual_context("ropa","2026-12");payload={"fuente":ctx["sha"],"revision":0,"valores":{s:(40 if s=="IZTAPALAPA" else None) for s in ctx["stores"]}}
            assert c.post(ep,params=q,json=payload,headers=director).status_code==403
            response=c.post(ep,params=q,json=payload,headers=admin);assert response.status_code==200,response.text
            r=c.get(p+"/archivo",params=q,headers=director);assert r.status_code==200 and len(PdfReader(BytesIO(r.content)).pages)==1
            for tipo in ("vero","lenceria"):
                params=dict(tipo=tipo,nombre="original.xlsx");ep="/api/reportes-comerciales/comprador-mensual/cargar"
                assert c.post(ep,params=params,content=book(tipo),headers=director).status_code==403
                r=c.post(ep,params=params,content=book(tipo),headers=admin);assert r.status_code==200,r.text
                assert c.post(ep,params=params,content=book(tipo),headers=admin).status_code==422
                for vista in (0,1):
                    r=c.get("/reportes-comerciales/comprador-mensual/archivo",params=dict(tipo=tipo,vista=vista),headers=director);assert r.status_code==200 and len(PdfReader(BytesIO(r.content)).pages)==1
    print("OK comprador mensual y Scorecard automático: metas, ventas, inventario, meses, permisos, manuales y PDF")
if __name__=="__main__":run()
