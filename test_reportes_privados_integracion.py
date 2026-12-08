import sqlite3
from contextlib import closing
"""Validación aislada de la integración: sin usuarios ni bases de producción."""
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
import gzip,json
from fastapi import FastAPI,HTTPException,Request
from fastapi.testclient import TestClient
from reportes_privados_integracion import install,import_package,open_db,query_data

def run():
    with TemporaryDirectory() as tmp:
        root=Path(tmp);app=FastAPI()
        def current(request):
            role=request.headers.get("X-Test-Role")
            if not role:return None
            return dict(username="prueba",role=role,real_role=role,view_role=request.headers.get("X-Test-Preview",""),must_change_password=request.headers.get("X-Test-Password")=="1")
        def require(request,roles=None):
            u=current(request)
            if not u:raise HTTPException(401,"Sesión requerida")
            if roles and u["role"] not in roles:raise HTTPException(403,"No autorizado")
            return u
        m=SimpleNamespace(app=app,DATA_ROOT=root,current_user=current,require_user=require)
        install(m)
        src=root/"test.gz"
        rows=[["v","2025-11-01","IZTAPALAPA","ROPA","ROPA DAMA","BLUSA",1,5,1,100,60],["v","2026-11-01","IZTAPALAPA","ROPA","ROPA DAMA","BLUSA",1,10,2,150,90],["v","2026-11-01","TIENDA A","OTROS","CALCETINES","CALCETAS",0,3,0,50,20],["i","2026-12-07","IZTAPALAPA","ROPA","ROPA DAMA","BLUSA",1,30,2,32,1000,3,0]]
        with gzip.open(src,"wt") as f:
            for x in [{"schema":"PS_RC_AGREGADO_1","estado":"REVISION_NO_OFICIAL"},*rows,{"fin":True,"filas":{"v":3,"i":1},"totales":{"v":[18,3,300,170],"i":[30,2,32,1000,3,0]}}]:f.write(json.dumps(x)+"\n")
        with TestClient(app) as c:
            admin={"X-Test-Role":"admin"};director={"X-Test-Role":"director"};store={"X-Test-Role":"tienda"}
            assert c.get("/menu",follow_redirects=False).status_code==303
            assert c.get("/menu",headers=store,follow_redirects=False).status_code==303
            assert "Entrar a Reportes" in c.get("/menu",headers=admin).text
            assert c.get("/reportes-comerciales").status_code==401
            assert c.get("/reportes-comerciales",headers=store).status_code==403
            assert c.get("/reportes-comerciales/administracion",headers=director).status_code==403
            assert c.get("/reportes-comerciales",headers={**admin,"X-Test-Password":"1"}).status_code==403
            assert "Sin base publicada" in c.get("/reportes-comerciales",headers=admin).text
            superadmin={"X-Test-Role":"superadmin"}
            page=c.get("/reportes-comerciales",headers=superadmin)
            assert page.status_code==200 and "Administración / Cargar datos" in page.text and "Carga habilitada" in page.text
            assert "Ir al centro de carga" in page.text
            assert 'id=file' in c.get("/reportes-comerciales/administracion",headers=superadmin).text
            preview={**admin,"X-Test-Preview":"admin"}
            page=c.get("/reportes-comerciales",headers=preview)
            assert "Vista temporal activa" in page.text and "Administración / Cargar datos" in page.text
            page=c.get("/reportes-comerciales/administracion",headers=preview)
            assert page.status_code==403 and "Vista temporal activa" in page.text and 'id=file' not in page.text
            page=c.get("/reportes-comerciales/administracion",headers=director)
            assert page.status_code==403 and "sesión actual es de consulta" in page.text and 'id=file' not in page.text
            endpoint="/api/reportes-comerciales/cargar-agregado"
            origin={"Origin":"https://operaciones-ropa.onrender.com"}
            assert c.post(endpoint,headers={**admin,"Origin":"https://otro.example"},content=src.read_bytes()).status_code==403
            assert c.post(endpoint,headers={**director,**origin},content=src.read_bytes()).status_code==403
            assert c.post(endpoint,headers={**admin,**origin,"X-Test-Preview":"admin"},content=src.read_bytes()).status_code==403
            r=c.post(endpoint,headers={**admin,**origin},content=src.read_bytes())
            assert r.status_code==200,r.text
            assert c.post(endpoint,headers={**admin,**origin},content=src.read_bytes()).status_code==422
            path=root/"reportes_comerciales_independiente"/"agregado.sqlite"
            before=path.read_bytes()
            assert c.post(endpoint+"?reemplazar=true",headers={**admin,**origin},content=b"bad").status_code==422
            assert path.read_bytes()==before
            with open_db(path) as db:
                d=query_data(db,"2026-11-01","2026-11-01","ejecutivo","TODAS","TODAS","")
                assert d["total"][0]==200 and d["old"][0]==100
                assert query_data(db,"2026-11-01","2026-11-01","disney","TODAS","TODAS","")["total"][0]==150
                disney=query_data(db,"2026-11-01","2026-11-01","disney","ROPA","TODAS","")
                t=disney["recortes"][0]
                assert len(t["rows"])==22 and len(t["h"])==31
                assert [n for n,_ in t["bands"][1:13]]==["ENE","FEB","MAR","ABR","MAY","JUN","JUL","AGO","SEP","OCT","NOV *","DIC"]
                assert t["rows"][0][0][1]=="IZT" and t["rows"][0][0][2] is None
                assert t["rows"][0][0][22:24]==[150,10] and t["rows"][0][0][26:28]==[150,10]
                assert len(disney["recortes"][1]["h"])==60
                from reportes_disney_grupos import GROUPS,expr
                assert len(GROUPS)==21
                with closing(sqlite3.connect(":memory:")) as tmpdb:
                    tmpdb.execute("CREATE TABLE canales(tienda TEXT,pesos INTEGER)")
                    tmpdb.executemany("INSERT INTO canales VALUES (?,?)",[("DARKSTORE",10),("DARKSTORE GDL",20),("OUTLET ECATEPEC",30),("OUTLET ARCO NORTE",40),("MERCADO LIBRE",50),("AMAZON",60),("CELAYA",70),("CEDIS TULTITLAN",90)])
                    rr=dict(tmpdb.execute("SELECT "+expr()+",sum(pesos) FROM canales GROUP BY 1"))
                    assert rr["DAR"]==30 and rr["OUT"]==70 and rr["MER"]==110 and rr["COM"]==70 and rr[None]==90
            assert "$200" in c.get("/reportes-comerciales?inicio=2026-11-01&fin=2026-11-01",headers=director).text
            from io import BytesIO
            from pypdf import PdfReader
            from PIL import Image
            base="/reportes-comerciales/archivo"
            q=dict(inicio="2026-11-01",fin="2026-11-01")
            assert c.get(base,params=q).status_code==401
            assert c.get(base,params=q,headers=store).status_code==403
            n=0
            for rid,views in (("ejecutivo",2),("posicionamiento",1),("lenceria_semanal",1),("calcetas",1)):
                for view in range(views):
                    params={**q,"reporte":rid,"vista":view}
                    page=c.get("/reportes-comerciales",params=params,headers=director)
                    assert page.status_code==200,(rid,view,page.text)
                    assert "Pantalla completa" in page.text and "Descargar PDF" in page.text and "recorte PNG" in page.text
                    for ext in ("pdf","png"):
                        response=c.get(base,params={**params,"formato":ext},headers=director)
                        assert response.status_code==200,(rid,view,ext,response.status_code,response.text[:200] if response.status_code!=200 else "")
                        assert "attachment" in response.headers["content-disposition"]
                        if ext=="pdf":
                            doc=PdfReader(BytesIO(response.content));assert len(doc.pages)==1
                            assert "NO OFICIAL" in doc.pages[0].extract_text()
                        else:Image.open(BytesIO(response.content)).verify()
                        n+=1
            assert c.get(base,params={**q,"reporte":"levis"},headers=director).status_code==409
            assert c.get(base,params={**q,"vista":99},headers=director).status_code==422
            print("RECORTES OK:",n,"archivos de matrices, PDF de una página, PNG, roles",flush=True)
            assert "pendiente" in c.get("/reportes-comerciales?reporte=basicos",headers=director).text.lower()
            for rid in ("ropa_mensual","lenceria_mensual"):
                assert c.get("/reportes-comerciales",params={"reporte":rid},headers=director,follow_redirects=False).status_code==303
                assert c.get(base,params={**q,"reporte":rid},headers=director).status_code==404
            for rid in ("disney","proyecciones"):
                for family in ("ROPA","OTROS"):
                    params={**q,"reporte":rid,"familia":family}
                    response=c.get("/reportes-comerciales",params=params,headers=director,follow_redirects=False)
                    assert response.status_code==200 and 'aria-label="Línea"' in response.text
                    if rid=="disney" and family=="OTROS":
                        assert "homologar los IDs" in response.text
                        assert c.get(base,params=params,headers=director).status_code==409
                    else:
                        assert "Pantalla completa" in response.text
                        p=c.get(base,params=params,headers=director)
                        assert p.status_code==200 and len(PdfReader(BytesIO(p.content)).pages)==1
            admin_page=c.get("/reportes-comerciales/administracion",headers=admin).text
            assert all(f'value="{v}"' in admin_page for v in ("ventas","metas","existencias","mensual_vero","mensual_lenceria"))
            assert not any(f'value="{v}"' in admin_page for v in ("ropa","ol","proy_ropa","score_ol"))
            # Cada fuente modifica exclusivamente sus filas, manteniendo las demás.
            def partial(name,rows,metas=None):
                p=root/(name+".gz");m={"schema":"PS_RC_AGREGADO_1","estado":"REVISION_NO_OFICIAL","scorecard":{"version":1,"metas":metas or [],"modelos":[]}}
                counts={"v":0,"i":0};tot={"v":[0.]*4,"i":[0.]*6}
                for row in rows:
                    k=row[0];counts[k]+=1
                    for j,x in enumerate(row[7:]):tot[k][j]+=x
                with gzip.open(p,"wt") as f:
                    for x in [m,*rows,{"fin":True,"filas":counts,"totales":tot}]:f.write(json.dumps(x)+"\n")
                return p.read_bytes()
            sales=partial("ventas",[["v","2026-11-02","IZTAPALAPA","ROPA","ROPA DAMA","BLUSA",1,2,0,40,20]])
            inv=partial("existencias",[["i","2026-12-08","IZTAPALAPA","ROPA","ROPA DAMA","BLUSA",1,10,0,10,100,2,0]])
            goals=partial("metas",[],[["2026-11","ROPA","CIA",1000,"prueba"]])
            for kind,payload in (("ventas",sales),("existencias",inv),("metas",goals)):
                response=c.post(endpoint,params={"fuente":kind},headers={**admin,**origin},content=payload)
                assert response.status_code==200,response.text
                retry=c.post(endpoint,params={"fuente":kind},headers={**admin,**origin},content=payload)
                assert retry.status_code==(200 if kind=="metas" else 422)
                if kind=="metas":
                    assert retry.json()["estado"]=="YA_INCORPORADO" and retry.json()["metas_iguales"]==1
                assert c.post(endpoint,params={"fuente":kind,"reemplazar":True},headers={**admin,**origin},content=payload).status_code==200
            with open_db(path) as db:
                assert db.execute("SELECT COUNT(*) FROM v").fetchone()[0]==4
                assert db.execute("SELECT COUNT(*) FROM i").fetchone()[0]==2
                assert json.loads(db.execute("SELECT json FROM meta").fetchone()[0])["scorecard"]["metas"][0][3]==1000
            assert c.post(endpoint,params={"fuente":"ventas"},headers={**admin,**origin},content=goals).status_code==422
            # Excel original de Plan Global, sin fórmulas ejecutadas.
            import zipfile
            from xml.sax.saxutils import escape
            ns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
            rr="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
            pkg="http://schemas.openxmlformats.org/package/2006/relationships"
            buf=BytesIO()
            def cell(ref,v):
                return f'<c r="{ref}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' if isinstance(v,str) else f'<c r="{ref}"><v>{v}</v></c>'
            with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
                z.writestr("xl/workbook.xml",f'<workbook xmlns="{ns}" xmlns:r="{rr}"><sheets><sheet name="ROPA" sheetId="1" r:id="rId1"/><sheet name="OTROS" sheetId="2" r:id="rId2"/></sheets></workbook>')
                z.writestr("xl/_rels/workbook.xml.rels",f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
                for ix in (1,2):
                    heads="".join(cell(col+"2",month) for col,month in zip("CDEFGHIJKLMN","Ene Feb Mar Abr May Jun Jul Ago Sep Oct Nov Dic".split()))
                    vals=cell("A11","Venta Neta (Miles)")+cell("B11","Plan 2026")+"".join(cell(col+"11",ix*100+i) for i,col in enumerate("CDEFGHIJKLMN"))
                    z.writestr(f"xl/worksheets/sheet{ix}.xml",f'<worksheet xmlns="{ns}"><sheetData><row r="2">{heads}</row><row r="11">{vals}</row></sheetData></worksheet>')
            xlsx=buf.getvalue()
            assert c.post(endpoint,params={"fuente":"metas"},headers={**admin,**origin},content=xlsx).status_code==422
            before=path.read_bytes()
            same=c.post(endpoint,params={"fuente":"metas"},headers={**admin,**origin},content=goals)
            assert same.status_code==200 and same.json()["estado"]=="YA_INCORPORADO"
            assert path.read_bytes()==before
            different=partial("metas-diferentes",[],[["2026-11","ROPA","CIA",2000,"prueba"]])
            conflict=c.post(endpoint,params={"fuente":"metas"},headers={**admin,**origin},content=different)
            assert conflict.status_code==422 and "Meta diferente" in conflict.text and path.read_bytes()==before
            assert c.post(endpoint,params={"fuente":"ventas","reemplazar":True},headers={**admin,**origin},content=xlsx).status_code==422
            result=c.post(endpoint,params={"fuente":"metas","reemplazar":True},headers={**admin,**origin},content=xlsx)
            assert result.status_code==200,result.text
            with open_db(path) as db:
                meta=json.loads(db.execute("SELECT json FROM meta").fetchone()[0])
                assert len(meta["scorecard"]["metas"])==24
                assert "Metas almacenadas: 24" in c.get("/reportes-comerciales/administracion",headers=admin).text
                before=path.read_bytes()
                same=c.post(endpoint,params={"fuente":"metas"},headers={**admin,**origin},content=xlsx)
                assert same.status_code==200 and same.json()["metas_iguales"]==24 and same.json()["estado"]=="YA_INCORPORADO"
                assert path.read_bytes()==before
                assert next(x[3] for x in meta["scorecard"]["metas"] if x[:3]==["2026-01","ROPA","CIA"])==100000
                assert db.execute("SELECT COUNT(*) FROM v").fetchone()[0]==4
                assert db.execute("SELECT COUNT(*) FROM i").fetchone()[0]==2
            for old in ("compradores","proyecciones","scorecard"):
                assert c.post("/api/reportes-comerciales/"+old+"/cargar",params={"tipo":"ropa","nombre":"original.xlsx"},headers={**admin,**origin},content=b"test").status_code==410

            with open_db(path) as db:
                assert query_data(db,"2026-11-01","2026-11-01","posicionamiento","ROPA","TODAS","")["total"][0] is None
                assert query_data(db,"2026-11-01","2026-11-01","calcetas","ROPA","TODAS","")["total"][0]==50
            from reportes_posicionamiento_metas import ORDER,STORES
            pos={"metas_miles":{s:1000 for s in ORDER},"participacion":{s:1/17 for s in STORES}}
            p=root/"posicionamiento.gz"
            with gzip.open(p,"wt") as f:
                for x in [{"schema":"PS_RC_AGREGADO_1","estado":"REVISION_NO_OFICIAL","posicionamiento":{"2026-11":pos}},{"fin":True,"filas":{"v":0,"i":0},"totales":{"v":[0]*4,"i":[0]*6}}]:f.write(json.dumps(x)+"\n")
            res=c.post(endpoint,params={"fuente":"metas"},headers={**admin,**origin},content=p.read_bytes())
            assert res.status_code==200 and res.json()["posicionamiento_cambios"]==1,res.text
            same=c.post(endpoint,params={"fuente":"metas"},headers={**admin,**origin},content=p.read_bytes())
            assert same.status_code==200 and same.json()["estado"]=="YA_INCORPORADO"
            with open_db(path) as db:
                d=query_data(db,"2026-11-01","2026-11-01","posicionamiento","OTROS","TODAS","")
                rows=d["recortes"][0]["rows"]
                assert len(rows)==127
                assert len(d["recortes"][0]["h"])==12 and d["recortes"][0]["center"]
                from reportes_posicionamiento_metas import SUBS,subcat_expr
                assert all(SUBS[k]=="BOLSA/MOCHILA" for k in ("BOLSA","BACKPACK","BACK PACK","BOLSA LICENCIA","BACKPACK LICENCIA")) and SUBS["BODY"]=="FRAGANCIA"
                with closing(sqlite3.connect(":memory:")) as tmpdb:
                    tmpdb.execute("CREATE TABLE x(subcat TEXT, pesos INTEGER)")
                    tmpdb.executemany("INSERT INTO x VALUES (?,?)",[(s,1) for s in SUBS]+[("SET DE PERFUME",99)])
                    rr=dict(tmpdb.execute("SELECT "+subcat_expr()+",sum(pesos) FROM x GROUP BY 1"))
                    assert rr["BOLSA/MOCHILA"]==7 and rr["FRAGANCIA"]==2 and rr["SET DE PERFUME"]==99
                assert [row[0][0] for row in rows if row[1]=="total"]==["Total "+s for s in ORDER]
                assert {row[0][1] for row in rows if row[1]==""}==set(STORES)
                assert abs(rows[0][0][3]-1000000/17)<.001 and "MTA TDA (MILES)" not in d["recortes"][0]["h"]
                assert abs(rows[-1][0][3]-7000000)<.001
                assert len(json.loads(db.execute("SELECT json FROM meta").fetchone()[0])["scorecard"]["metas"])==24
                assert query_data(db,"2026-12-01","2026-12-01","posicionamiento","OTROS","TODAS","")["recortes"][0]["rows"][0][0][3] is None
            assert c.get("/reportes-comerciales?inicio=mal",headers=admin).status_code==422
        assert not (root/"operaciones_ropa_users.sqlite3").exists()
    print("OK: menú, roles, sesión, origen, carga, reemplazo atómico, venta y Disney")
if __name__=="__main__":run()
