"""Prueba del contrato de reglas explícitas privadas; archivos temporales ficticios."""
from tempfile import TemporaryDirectory
from pathlib import Path
from openpyxl import Workbook
from reportes_comerciales_lote import autorizaciones

def selftest():
    with TemporaryDirectory() as temp:
        root=Path(temp)
        assert autorizaciones(root,"2026-11-01")=={}
        p=root/"Autorizaciones_Comerciales.xlsx"
        w=Workbook();s=w.active;s.title="Calcetas REGLA"
        s.append(["Año","Mes","Tienda","Regla","Autorización"])
        s.append([2026,11,"Tienda A",.6,"SI"]);s.append([2026,11,"Tienda B",.4,"SI"])
        s.append([2026,12,"Tienda A",1,"SI"]);s.append([2026,11,"NO APROBADA",.9,"NO"])
        l=w.create_sheet("Levis clasificación");l.append(["Familia RLN","Grupo RLN","Subcategoría","Parte","Autorización"])
        l.append(["ROPA","ROPA CAB","JEANS","PARTE BAJA","SI"])
        l.append(["ROPA","ROPA DAMA","BLUSA","PARTE ALTA","NO"])
        w.save(p);w.close()
        a=autorizaciones(root,"2026-11-01")
        assert a["calcetas_participaciones"]=={"TIENDA A":.6,"TIENDA B":.4}
        assert a["levis_clasificacion"]=={("ROPA","ROPA CABALLERO","JEANS"):"PARTE BAJA"}
        assert autorizaciones(root,"2026-12-01")["calcetas_participaciones"]=={"TIENDA A":1}
        assert "calcetas_participaciones" not in autorizaciones(root,"2027-01-01")
        from openpyxl import load_workbook
        w=load_workbook(p);w["Calcetas REGLA"]["D2"]=.7;w.save(p);w.close()
        try:autorizaciones(root,"2026-11-01")
        except ValueError as e:assert "100%" in str(e)
        else:raise AssertionError("No aceptar reglas que no suman 100%")
if __name__=="__main__":selftest()
