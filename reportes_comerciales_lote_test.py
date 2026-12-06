"""Prueba integrada local: base SQLite, catálogos, cálculo y exportación ZIP.
Usa datos sintéticos. No sube ni toca información de producción.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from contextlib import closing
import json
import sqlite3
from openpyxl import Workbook,load_workbook
from reportes_comerciales_lote import ejecutar
from reportes_comerciales_exportacion import REPORTS

def selftest():
    with TemporaryDirectory() as td:
        root=Path(td)
        dbpath=root/"base.sqlite"
        with closing(sqlite3.connect(dbpath)) as db,db:
            db.execute("CREATE TABLE ventas(fecha TEXT,tienda TEXT,familia TEXT,grupo TEXT,seccion TEXT,subcat TEXT,padre TEXT,id TEXT,piezas REAL,dev REAL,pesos REAL,costo REAL)")
            db.executemany("INSERT INTO ventas VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",[
                ("2026-11-01","A","ROPA","ROPA DAMA","DAMA","BLUSA","001","001",2,0,100,60),
                ("2026-11-30","B","ROPA","ROPA DAMA","DAMA","BLUSA","001","001",1,0,50,30),
                ("2026-11-30","B","OTROS","HOME","HOME","BOLSA","999","999",1,0,999,200)])
        wb=Workbook();wb.remove(wb.active)
        sheets={
            "Tiendas":[["Origen","Grupo visible","Abrev.","Incluir"],["A","COM","COM","Sí"],["B","COM","COM","Sí"]],
            "Metas":[["Año","Mes","Bloque","Pestaña","Nivel","Meta pesos","Meta piezas"],[2026,11,"ROPA","R_DAMA","Grupo",500,10]],
            "Metas subcategoria":[["Año","Mes","Subcategoría","Meta pesos"]],
            "Participaciones":[["Año","Mes","Grupo visible","Abrev.","Participación"]],
            "Disney":[["ID artículo","Repeticiones","Incluir"],["001",2,"Sí"]]}
        for name,rows in sheets.items():
            ws=wb.create_sheet(name)
            for row in rows:ws.append(row)
        cfg=root/"config.xlsx";wb.save(cfg);wb.close()
        wb=Workbook();ws=wb.active;ws.title="NOV"
        ws["B2"]="SECCION";ws["C2"]="SUBCATEGORIA"
        ws["B3"]="DAMA";ws["C3"]="BLUSA"
        wb.save(root/REPORTS["ropa_mensual"].template);wb.close()
        wb=Workbook();ws=wb.active;ws.title="DISNEY RANK"
        ws["A3"]="RANK";ws["B3"]="TDA";ws["C3"]="VENTA EN $";ws["D3"]="VENTA PZ"
        wb.save(root/REPORTS["disney"].template);wb.close()
        result=ejecutar(dbpath,cfg,root,"2026-11-01","2026-11-30",root/"reportes.zip",selected=["ropa_mensual","disney","calcetas"])
        assert result["reportes"]["calcetas"]["estado"]=="PENDIENTE"
        assert result["reportes"]["ropa_mensual"]["estado"]=="PRUEBA_NO_OFICIAL"
        with ZipFile(root/"reportes.zip") as z:
            assert z.testzip() is None
            for r in ("ropa_mensual","disney"):
                path=r+"_2026-11-01_2026-11-30.xlsx"
                assert path in z.namelist(),(path,result)
                from io import BytesIO
                with closing(load_workbook(BytesIO(z.read(path)),data_only=True)) as out:
                    ws=out.worksheets[-1]
                    if r=="ropa_mensual":
                        assert ws["K3"].value==150 and ws["N3"].value==60
                    else:assert ws["C4"].value==150 and ws["D4"].value==3
            assert not any(n.startswith("calcetas_") for n in z.namelist())
            manifest=json.loads(z.read("CONTROL.json"))
            assert any(e["reporte"]=="calcetas" and e["estado"]=="PENDIENTE" for e in manifest["resultados"])
        try:ejecutar(dbpath,cfg,root,"2026-11-01","2026-11-30",root/"reportes.zip")
        except FileExistsError:pass
        else:raise AssertionError("No debe sobrescribir un cierre existente")
if __name__=="__main__":selftest()
