"""Servicio público de comprobación técnica: sin información comercial, cuentas
reales, cargas ni acceso a la base de producción. Usa únicamente datos sintéticos."""
from contextlib import asynccontextmanager
from io import BytesIO
from fastapi import FastAPI
from fastapi.responses import HTMLResponse,JSONResponse
from reportes_comerciales_cargas import selftest as test_cargas
from reportes_comerciales_permisos_test import selftest as test_permisos
from reportes_comerciales_pdf_demo import renderizar_demo as renderizar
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
        pdf=renderizar(buf.getvalue(),["PRUEBA"])
        assert pdf.startswith(b"%PDF-")
        result["pdf_sintetico"]="OK"
    except Exception:result["pdf_sintetico"]="ERROR"
    try:
        from reportes_comerciales_lote_demo import selftest as test_lote_demo
        test_lote_demo()
        result["zip_demo"] = "OK"
    except Exception:
        result["zip_demo"] = "ERROR"
    try:
        from reportes_comerciales_privado import selftest as test_privado
        test_privado()
        result["cierres_privados_sinteticos"]="OK"
    except Exception:result["cierres_privados_sinteticos"]="ERROR"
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

# Navegación pública de demostración: sin datos internos ni acceso a producción.
from datetime import date
from calendar import monthrange
from fastapi import HTTPException
from fastapi.responses import Response
from openpyxl.styles import Font,PatternFill,Alignment,Border,Side
from openpyxl.utils import get_column_letter
import hashlib

STORES=["Iztapalapa","Vallejo","Ecatepec","Toluca","Arco Norte","Ixtapaluca","Puebla","Puebla Sur","Querétaro","Centro","Olivar","León","Aguascalientes","Veracruz","Naucalpan","Miravalle","Atemajac","COM","DARKSTORE"]
SUBS=["Bolsa/Mochila","Fragancia","Calcetas","Peluche","Recipiente para bebidas","Almohada/Cojín","Almacenamiento de alimentos"]
GROUPS=["Ropa Dama","Ropa Caballero","Ropa Infantil","Lencería","Toons"]
SCENARIOS=["Proyección base","Tendencia actual","Tendencia reducida 30%","Tendencia reducida 60%"]

def demo(rid,inicio,fin,tienda="Todas",sub="Todas"):
    if rid not in REPORTS:raise HTTPException(404,"Reporte desconocido")
    try:a,b=date.fromisoformat(inicio),date.fromisoformat(fin)
    except ValueError:raise HTTPException(422,"Fecha inválida")
    days=(b-a).days+1
    if not 1<=days<=366:raise HTTPException(422,"Periodo inválido")
    if tienda not in ["Todas"]+STORES:raise HTTPException(422,"Tienda inválida")
    if sub not in ["Todas"]+SUBS+GROUPS:raise HTTPException(422,"Clasificación inválida")
    shops=STORES if tienda=="Todas" else [tienda]
    def values(label,shop=""):
        n=int(hashlib.sha256((rid+"|"+label+"|"+shop+"|"+inicio).encode()).hexdigest()[:8],16)
        pieces=(30+n%140)*days
        sales=pieces*(110+n%190)
        target=round(sales/(.76+(n%55)/100))
        ex=pieces*2+200+n%900
        sug=max(1,round(pieces/days*.82))
        return pieces,sales,target,ex,sug,round(sales*(.27+(n%15)/100))
    rows=[]
    if rid=="posicionamiento":
        headers=["Subcategoría","Tienda","Pos.","Meta tienda","Venta pzs","Venta $","% Cump.","% Part.","EX","S7","DDI S7"]
        kinds=SUBS if sub not in SUBS else [sub]
        for cat in kinds:
            vals=sorted([(s,values(cat,s)) for s in shops],key=lambda x:-x[1][1])
            total=sum(v[1] for s,v in vals)
            for i,(s,(p,v,m,e,z,u)) in enumerate(vals,1):rows.append([cat,s,i,m,p,v,v/m,v/total,e,z,e/z])
    elif rid in ("lenceria_semanal","calcetas"):
        headers=["Pos.","Tienda","Real anterior","Meta","Real actual","Dif. vs meta","% Var. anterior","% Var. meta","Regla","% Part.","EX","SUG 7","DDI"]
        vals=sorted([(s,values(rid,s)) for s in shops],key=lambda x:-x[1][1]);total=sum(v[1] for s,v in vals);budget=sum(v[2] for s,v in vals)
        for i,(s,(p,v,m,e,z,u)) in enumerate(vals,1):
            old=round(v/.94)
            rows.append([i,s,old,m,v,v-m,v/old-1,v/m-1,m/budget,v/total,e,z,e/z])
    elif rid in ("ropa_mensual","lenceria_mensual"):
        headers=["Top","Grupo / sección","Subcategoría","Modelos","Venta pzs","Venta $","Utilidad $","% Utilidad","% Part."]
        categories={"Ropa Dama":["Blusa","Vestido","Jeans"],"Ropa Caballero":["Playera","Camisa","Pantalón"],"Ropa Infantil":["Conjunto","Playera","Pantalón"],"Lencería":["Brasiere","Pantaleta/Boxer/Bikini","Faja","Top"],"Toons":["Playera","Sudadera"]}
        kinds=["Lencería"] if rid=="lenceria_mensual" else ([sub] if sub in GROUPS else GROUPS)
        for g in kinds:
            vals=sorted([(cat,values(g+cat,tienda)) for cat in categories[g]],key=lambda x:-x[1][1]);total=sum(v[1] for cat,v in vals)
            for i,(cat,(p,v,m,e,z,u)) in enumerate(vals,1):rows.append([i,g,cat,max(1,p//40),p,v,u,u/v,v/total])
    elif rid=="disney":
        headers=["Rank","Tienda","Venta en $","Venta pz","% Part.","Utilidad $"]
        vals=sorted([(s,values("Disney",s)) for s in shops],key=lambda x:-x[1][1]);total=sum(v[1] for s,v in vals)
        for i,(s,(p,v,m,e,z,u)) in enumerate(vals,1):rows.append([i,s,v,p,v/total,u])
    elif rid=="basicos":
        headers=["Modelo de ejemplo","Tienda","Venta $","Venta pz","Existencia","SUG 7","DDI"]
        for model in ["BÁSICO A","BÁSICO B","BÁSICO C"]:
            for s in shops:
                p,v,m,e,z,u=values(model,s);rows.append([model,s,v,p,e,z,e/z])
    elif rid=="levis":
        headers=["Grupo RLN","Clasificación","Venta $","Venta pz","Existencia","Inversión de ejemplo"]
        for g,k in [("Ropa Dama","Parte alta"),("Ropa Dama","Parte baja"),("Ropa Caballero","Parte alta"),("Ropa Caballero","Parte baja"),("Otros","Accesorios")]:
            p,v,m,e,z,u=values(g+k,tienda);rows.append([g,k,v,p,e,round(e*155)])
    else:
        headers=["Escenario","Grupo RLN","Meta mensual","Venta al corte","% Alcance","Proyección","% vs meta"]
        for i,scenario in enumerate(SCENARIOS):
            for g in GROUPS[:4]:
                p,v,m,e,z,u=values(g,tienda);m=round(m*monthrange(a.year,a.month)[1]/days)
                projected=round(v*monthrange(a.year,a.month)[1]/days*(1.10-.07*i))
                rows.append([scenario,g,m,v,v/m,projected,projected/m-1])
    return dict(reporte=REPORTS[rid].title,periodo=[inicio,fin],tienda=tienda,encabezados=headers,filas=rows,estado="DEMOSTRACION_SINTETICA")

@app.get("/api/demo/{rid}")
def api_demo(rid:str,inicio:str="2026-11-01",fin:str="2026-11-30",tienda:str="Todas",sub:str="Todas"):
    return JSONResponse(demo(rid,inicio,fin,tienda,sub),headers={"Cache-Control":"no-store"})

@app.get("/api/demo/{rid}/descarga")
def descarga(rid:str,formato:str="xlsx",inicio:str="2026-11-01",fin:str="2026-11-30",tienda:str="Todas",sub:str="Todas"):
    if formato not in ("xlsx","pdf"):raise HTTPException(422,"Formato inválido")
    d=demo(rid,inicio,fin,tienda,sub)
    wb=Workbook();ws=wb.active;ws.title="DEMOSTRACION"
    heads=d["encabezados"];last=len(heads)
    ws.append([d["reporte"].upper()+" | DEMOSTRACIÓN - DATOS FICTICIOS"])
    ws.merge_cells(start_row=1,start_column=1,end_row=1,end_column=last)
    ws["A1"].fill=PatternFill("solid",fgColor="19365C");ws["A1"].font=Font(color="FFFFFF",bold=True,size=14)
    ws.append([inicio+" al "+fin+" | "+tienda])
    ws.merge_cells(start_row=2,start_column=1,end_row=2,end_column=last)
    ws.append(heads)
    for c in ws[3]:
        c.fill=PatternFill("solid",fgColor="B4C7E7");c.font=Font(bold=True,color="19365C");c.alignment=Alignment(wrap_text=True,horizontal="center")
    for row in d["filas"]:ws.append(row)
    for j,h in enumerate(heads,1):
        w=max([len(h)+2]+[len(str(row[j-1]))+1 for row in d["filas"] if isinstance(row[j-1],str)])
        ws.column_dimensions[get_column_letter(j)].width=min(37,max(13,w))
        for i in range(4,ws.max_row+1):
            c=ws.cell(i,j)
            c.fill=PatternFill("solid",fgColor="F0F4FA" if i%2==0 else "FFFFFF")
            c.border=Border(bottom=Side(style="hair",color="C7D4E4"))
            if "%" in h or h=="Regla":c.number_format="0.00%;[Red]-0.00%"
            elif "$" in h or "Meta" in h or h in ("Real anterior","Real actual","Proyección","Inversión de ejemplo","Venta al corte","Dif. vs meta"):c.number_format='"$"#,##0;[Red]-"$"#,##0'
            elif isinstance(c.value,(int,float)):c.number_format="#,##0.0" if "DDI" in h else "#,##0"
    ws.freeze_panes="C4";ws.print_area=f"A1:{get_column_letter(last)}{ws.max_row}";ws.print_title_rows="1:3"
    ws.sheet_properties.pageSetUpPr.fitToPage=True;ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
    buf=BytesIO();wb.save(buf);wb.close();data=buf.getvalue()
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if formato=="pdf":
        try:data=renderizar(data,["DEMOSTRACION"]);mime="application/pdf"
        except Exception:raise HTTPException(503,"Conversor ocupado o no disponible")
    return Response(data,media_type=mime,headers={"Content-Disposition":f'attachment; filename="DEMO_{rid}.{formato}"',"Cache-Control":"no-store"})

@app.get("/",response_class=HTMLResponse)
@app.get("/reportes-comerciales",response_class=HTMLResponse)
def inicio(inicio:str="2026-11-01",fin:str="2026-11-30",tienda:str="TODAS",familia:str="TODAS"):
    from reportes_comerciales_vistas_excel import page
    return page(start=inicio,end=fin,shop=tienda,family=familia)

PAGE=r"""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Reportes Comerciales | Operaciones Ropa</title><style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f9;color:#183357;font:14px system-ui,-apple-system,sans-serif}header{background:#19365c;color:#fff;padding:15px 20px;display:flex;align-items:center;justify-content:space-between;gap:8px}header strong{font-size:20px;letter-spacing:.5px}header small{display:block;opacity:.8}main{max-width:1500px;margin:auto;padding:14px}nav{display:flex;gap:6px;overflow-x:auto;padding:5px 0 12px;scrollbar-width:thin}button,select,input,a.btn{font:inherit;border:1px solid #c8d3e1;background:white;color:#19365c;border-radius:7px;padding:9px 12px;cursor:pointer;white-space:nowrap;text-decoration:none}button.active,button.primary{background:#19365c;color:white;border-color:#19365c}button:hover,a.btn:hover{filter:brightness(.96)}.notice{background:#fff7dd;border:1px solid #e6cf83;border-radius:7px;padding:10px 12px;font-size:13px;color:#684e12;margin-bottom:12px}.panel{background:white;border:1px solid #dbe3ed;border-radius:10px;padding:14px;margin-bottom:12px;box-shadow:0 2px 5px #19365c09}h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:0 0 12px}.muted{color:#61758c;font-size:12px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px;margin:12px 0}.card{border:1px solid #dbe3ed;border-radius:8px;padding:12px;background:white}.card b{display:block;font-size:22px;margin-top:4px}.filters{display:flex;align-items:end;gap:8px;flex-wrap:wrap}.filters label{display:grid;gap:3px;font-size:11px;font-weight:600}.filters input,.filters select{min-width:0;max-width:100%}.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}.tablewrap{overflow:auto;max-height:65vh;border:1px solid #ccd6e4}table{border-collapse:collapse;width:100%;white-space:nowrap;font-size:12px}th{background:#b4c7e7;color:#183357;position:sticky;top:0;text-align:center;z-index:1}td,th{padding:7px 10px;border:1px solid #dce4ee}td.num{text-align:right;font-variant-numeric:tabular-nums}tr:nth-child(even){background:#f0f4fa}.neg{color:#b42318}.subtotal{background:#ffe39a!important;font-weight:700}.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px}.tile{text-align:left;padding:14px;white-space:normal;font-weight:650}.tile span{display:block;font-size:11px;font-weight:400;color:#667c96;margin-top:5px}.hide{display:none}footer{padding:8px;color:#61758c;font-size:12px;text-align:center}a{color:#19365c}@media(max-width:600px){header{padding:12px}header strong{font-size:17px}main{padding:9px}.panel{padding:10px}.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.card b{font-size:19px}.filters label{flex:1 1 42%}.filters input,.filters select{width:100%}.actions a,.actions button{flex:1;text-align:center}h1{font-size:20px}}
</style></head><body><header><div><strong>PRICE SHOES</strong><small>Operaciones Ropa | Reportes Comerciales</small></div><small>LABORATORIO</small></header><main><div class="notice"><b>Vista de demostración.</b> Todas las cifras son ficticias. No contiene datos comerciales privados, no guarda cargas y no sustituye el sistema de producción.</div><nav id="nav"></nav><section id="home" class="panel"><h1>Centro de control comercial</h1><div class="muted">Selecciona un reporte para consultar su diseño y probar Excel o PDF.</div><div class="cards"><div class="card">Reportes<b>9</b></div><div class="card">Grupos de tiendas<b>19</b></div><div class="card">Formatos<b>Excel / PDF</b></div><div class="card">Datos<b>Demo</b></div></div><div class="tiles" id="tiles"></div></section><section id="config" class="panel hide"><h1>Configuración de ejemplo</h1><p class="muted">Catálogo ilustrativo. Los cambios y las cargas reales no están habilitados en este servicio público.</p><div class="tablewrap"><table><thead><tr><th>Tienda / canal</th><th>Agrupación visible</th><th>Tipo</th></tr></thead><tbody id="stores"></tbody></table></div><h2 style="margin-top:16px">Jerarquía comercial</h2><p>Familia RLN → Grupo RLN → Subcategoría → ID artículo</p><p>Bolsa / Bolsas / Back Pack → Bolsa/Mochila. Set de Perfume / Set de Fragancias → Fragancia.</p></section><section id="report" class="panel hide"><h1 id="title"></h1><div class="muted">Diseño preliminar navegable · muestra ficticia</div><div class="filters" style="margin-top:12px"><label>Vista<select id="period"><option value="month">Mensual</option><option value="week">Semanal</option><option value="custom">Personalizado</option></select></label><label>Desde<input type="date" id="inicio" value="2026-11-01"></label><label>Hasta<input type="date" id="fin" value="2026-11-30"></label><label>Tienda<select id="tienda"></select></label><label>Clasificación<select id="sub"></select></label><button class="primary" id="apply">Consultar</button></div><div class="actions"><a class="btn" id="xlsx">↓ Excel de ejemplo</a><a class="btn" id="pdf">↓ PDF de ejemplo</a></div><div class="cards" id="metrics"></div><p class="muted" id="status"></p><div class="tablewrap"><table id="table"></table></div></section><footer>Laboratorio independiente · <a href="/healthz">Estado técnico</a> · Sin acceso a producción</footer></main><script>
const items=[["posicionamiento","Posicionamiento"],["lenceria_semanal","Lencería semanal"],["calcetas","Calcetas"],["ropa_mensual","Ropa mensual"],["lenceria_mensual","Lencería mensual"],["disney","Disney"],["basicos","Básicos Otoño"],["levis","Levi’s"],["proyecciones","Proyecciones"]];
const stores=["Iztapalapa","Vallejo","Ecatepec","Toluca","Arco Norte","Ixtapaluca","Puebla","Puebla Sur","Querétaro","Centro","Olivar","León","Aguascalientes","Veracruz","Naucalpan","Miravalle","Atemajac","COM","DARKSTORE"];
const subs=["Bolsa/Mochila","Fragancia","Calcetas","Peluche","Recipiente para bebidas","Almohada/Cojín","Almacenamiento de alimentos"],groups=["Ropa Dama","Ropa Caballero","Ropa Infantil","Lencería","Toons"];
let current="home",serial=0;const el=id=>document.getElementById(id);
function opt(id,vals){el(id).replaceChildren(...vals.map(v=>{let o=document.createElement("option");o.value=v;o.textContent=v;return o}))}
opt("tienda",["Todas",...stores]);opt("sub",["Todas"]);for(const s of stores){let tr=document.createElement("tr");for(const v of [s,s,s==="COM"||s==="DARKSTORE"?"Agrupada":"Individual"]){let td=document.createElement("td");td.textContent=v;tr.append(td)}el("stores").append(tr)}
function button(id,label,container,tile=false){let b=document.createElement("button");b.textContent=label;b.dataset.id=id;if(tile){b.className="tile";let s=document.createElement("span");s.textContent="Consultar · Excel · PDF";b.append(s)}b.onclick=()=>show(id);container.append(b)}
button("home","Inicio",el("nav"));for(const [id,name] of items){button(id,name,el("nav"));button(id,name,el("tiles"),true)}button("config","Configuración",el("nav"));
function show(id){current=id;serial++;for(const p of ["home","config","report"])el(p).classList.toggle("hide",p!==(id==="home"||id==="config"?id:"report"));for(const b of el("nav").children)b.classList.toggle("active",b.dataset.id===id);if(id!=="home"&&id!=="config"){el("title").textContent=items.find(x=>x[0]===id)[1];opt("sub",["Todas",...(id==="posicionamiento"?subs:id==="ropa_mensual"?groups:[])]);load()} }
function fmt(v,h){if(typeof v!=="number")return String(v??"");if(h.includes("%")||h==="Regla")return (v*100).toFixed(2)+"%";if(h.includes("$")||h.includes("Meta")||["Real anterior","Real actual","Proyección","Inversión de ejemplo","Venta al corte","Dif. vs meta"].includes(h))return v.toLocaleString("es-MX",{style:"currency",currency:"MXN",maximumFractionDigits:0});return v.toLocaleString("es-MX",{maximumFractionDigits:h.includes("DDI")?1:0})}
function query(){return new URLSearchParams({inicio:el("inicio").value,fin:el("fin").value,tienda:el("tienda").value,sub:el("sub").value})}
async function load(){let id=current,k=++serial,q=query();el("status").textContent="Consultando muestra…";el("table").replaceChildren();el("metrics").replaceChildren();for(const f of ["xlsx","pdf"])el(f).removeAttribute("href");try{let res=await fetch("/api/demo/"+id+"?"+q),d=await res.json();if(k!==serial)return;if(!res.ok)throw Error(d.detail||"Error");for(const f of ["xlsx","pdf"])el(f).href="/api/demo/"+id+"/descarga?"+q+"&formato="+f;let table=el("table"),thead=document.createElement("thead"),tr=document.createElement("tr");for(const h of d.encabezados){let th=document.createElement("th");th.textContent=h;tr.append(th)}thead.append(tr);table.append(thead);let body=document.createElement("tbody");for(const row of d.filas){let tr=document.createElement("tr");row.forEach((v,i)=>{let td=document.createElement("td");td.textContent=fmt(v,d.encabezados[i]);if(typeof v==="number")td.className="num"+(v<0?" neg":"");tr.append(td)});body.append(tr)}table.append(body);let metrics=[["Filas",d.filas.length],["Periodo",d.periodo.join(" / ")],["Tienda",d.tienda],["Origen","Ficticio"]];for(const [label,val] of metrics){let c=document.createElement("div");c.className="card";c.textContent=label;let b=document.createElement("b");b.textContent=val;if(label==="Periodo")b.style.fontSize="14px";c.append(b);el("metrics").append(c)}el("status").textContent="Vista de ejemplo · "+d.filas.length+" registros · no es un cierre oficial"}catch(e){if(k===serial)el("status").textContent=e.message}}
el("apply").onclick=load;el("tienda").onchange=load;el("sub").onchange=load;el("period").onchange=()=>{let d=new Date(el("inicio").value+"T12:00:00");if(!Number.isFinite(+d))return;let f=new Date(d);if(el("period").value==="week")f.setDate(d.getDate()+6);else if(el("period").value==="month"){d.setDate(1);f=new Date(d.getFullYear(),d.getMonth()+1,0,12)}else return;let iso=x=>[x.getFullYear(),String(x.getMonth()+1).padStart(2,"0"),String(x.getDate()).padStart(2,"0")].join("-");el("inicio").value=iso(d);el("fin").value=iso(f);load()};show("home");
</script></body></html>"""

from reportes_comerciales_vistas_excel import install as install_vistas_excel
install_vistas_excel(app)
