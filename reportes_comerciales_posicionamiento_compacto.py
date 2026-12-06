"""Posicionamiento compacto: leer sólo el bloque M:Y de la plantilla original.
No cargar caches de tablas dinámicas ni hojas DETALLE/EXISTENCIAS de 500 MB.
Conserva tema, tipografía, bordes y colores de las celdas de salida.
"""
from collections import defaultdict
from copy import copy
from io import BytesIO
from openpyxl import Workbook,load_workbook
from openpyxl.utils import get_column_letter
from reportes_comerciales_rln import key
from reportes_comerciales_plantillas_otros import CODES,BLOCKS,tienda

def _style(source,target):
    if getattr(source,"has_style",False):
        for name in ("font","fill","border","alignment","protection"):
            setattr(target,name,copy(getattr(source,name)))
        target.number_format=source.number_format

def _ratio(a,b):
    return a/b if a is not None and b not in (None,0) else None

def _known(rows,field):
    v=[r.get(field) for r in rows if r.get(field) is not None]
    return sum(v) if v else None

def exportar(path,payload):
    src=load_workbook(path,read_only=True,data_only=True,keep_links=False)
    dst=Workbook()
    try:
        dst.loaded_theme=src.loaded_theme
        origin=src["POSICIONAMIENTO"]
        data=dict(zip(range(3,134),origin.iter_rows(min_row=3,max_row=133,min_col=13,max_col=25)))
        if key(data[6][0].value)!="SUBCAT2" or key(data[6][7].value)!="VTA $":
            raise ValueError("Plantilla distinta")
        ws=dst.active;ws.title="POSICIONAMIENTO"
        def put(line,ref,values):
            for i,v in enumerate(values,1):
                c=ws.cell(line,i);_style(data[ref][i-1],c);c.value=v
        put(1,3,["POSICIONAMIENTO POR SUBCATEGORÍA · PRUEBA"]+[None]*12);ws.merge_cells("A1:M1")
        put(2,6,["SUBCAT2","TIENDA","POS","MTA TDA","META CIA (miles)","VTA PZS","% TDA","VTA $","% CUMP","% PART","EX","S7","DDI S7"])
        ws.row_dimensions[1].height=24;ws.row_dimensions[2].height=22
        grouped=defaultdict(list)
        for r in payload["filas"]:grouped[key(r["subcategoria"])].append(r)
        if set(grouped)!=set(BLOCKS):raise ValueError("Validar las siete subcategorías originales")
        line=3;allrows=[]
        for g,start in BLOCKS.items():
            rows=grouped[g];by={}
            for r in rows:
                name=tienda(r["tienda"])
                if name in by:raise ValueError("Tienda repetida")
                by[name]=r
            for name in list(CODES)+["COM","DARKSTORE"]:
                if name not in by:by[name]={"tienda":name}
            rows=list(by.values())
            rows.sort(key=lambda r:(r.get("venta_pesos") is None,-(r.get("venta_pesos") or 0),tienda(r["tienda"])))
            metas={r.get("meta_compania") for r in rows if r.get("meta_compania") is not None}
            if len(metas)>1:raise ValueError("Metas de compañía inconsistentes")
            mt=next(iter(metas),None)
            vt=_known(rows,"venta_pesos")
            first=line
            for j,r in enumerate(rows):
                name=tienda(r["tienda"])
                v,m,ex,sug=[r.get(k) for k in ("venta_pesos","meta_tienda","existencia","sug7")]
                pos=r.get("posicion") if v is not None else None
                put(line,start if j==0 else start+16 if j==len(rows)-1 else start+1,
                    [g if j==0 else None,CODES.get(name,name),pos,m,mt/1000 if mt is not None else None,r.get("venta_piezas"),r.get("participacion_tienda"),v,_ratio(v,m),_ratio(v,vt),ex,sug,_ratio(ex,sug)])
                line+=1
            if line-first>1:ws.merge_cells(start_row=first,start_column=1,end_row=line-1,end_column=1)
            ex,sug=_known(rows,"existencia"),_known(rows,"sug7")
            matched=[r for r in rows if r.get("venta_pesos") is not None and r.get("meta_tienda") is not None]
            m=_known(rows,"meta_tienda")
            comp=_ratio(_known(matched,"venta_pesos"),_known(matched,"meta_tienda"))
            put(line,start+17,["Total conocido "+g,None,None,m,mt/1000 if mt is not None else None,_known(rows,"venta_piezas"),None,vt,comp,1 if vt else None,ex,sug,_ratio(ex,sug)])
            ws.merge_cells(start_row=line,start_column=1,end_row=line,end_column=2)
            line+=1;allrows.extend(rows)
        ex,sug=_known(allrows,"existencia"),_known(allrows,"sug7")
        matched=[r for r in allrows if r.get("venta_pesos") is not None and r.get("meta_tienda") is not None]
        put(line,133,["TOTAL CONOCIDO",None,None,_known(allrows,"meta_tienda"),None,_known(allrows,"venta_piezas"),None,_known(allrows,"venta_pesos"),_ratio(_known(matched,"venta_pesos"),_known(matched,"meta_tienda")),None,ex,sug,_ratio(ex,sug)])
        ws.merge_cells(start_row=line,start_column=1,end_row=line,end_column=2)
        for i,w in enumerate([33,15,6,15,13,12,9,15,10,10,10,10,10],1):ws.column_dimensions[get_column_letter(i)].width=w
        # Igual que la plantilla: columnas auxiliares E/J ocultas.
        ws.column_dimensions["E"].hidden=True;ws.column_dimensions["J"].hidden=True
        ws.freeze_panes="C3";ws.sheet_view.showGridLines=False
        ws.print_area=f"A1:M{line}";ws.print_title_rows="1:2"
        ws.sheet_properties.pageSetUpPr.fitToPage=True
        ws.page_setup.orientation="landscape";ws.page_setup.paperSize=ws.PAPERSIZE_A4
        ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
        out=BytesIO();dst.save(out)
        return out.getvalue(),(ws.title,)
    finally:src.close();dst.close()
