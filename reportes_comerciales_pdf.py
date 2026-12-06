"""Conversión PDF de plantillas XLSX en laboratorio.
Sólo libros generados por el exportador; nunca subir archivos arbitrarios aquí.
Requiere LibreOffice Calc instalado y ejecución en entorno aislado sin red.
No modifica el XLSX original. No usar en producción hasta validar RAM y estilos.
"""
from io import BytesIO
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import threading
import zipfile

_LOCK=threading.Lock()
MAX_XLSX=80*1024*1024
MAX_EXPANDED=500*1024*1024
MAX_PDF=50*1024*1024

def disponible():
    return bool(shutil.which("soffice")) and os.environ.get("REPORTES_COMERCIALES_PDF")=="1"

def renderizar(xlsx_bytes, hojas, *, timeout=90):
    if not disponible():
        raise RuntimeError("Conversor PDF de laboratorio no habilitado")
    if not isinstance(xlsx_bytes,bytes) or len(xlsx_bytes)>MAX_XLSX:
        raise ValueError("Tamaño de Excel fuera de límite")
    if not hojas or len(set(hojas))!=len(hojas):
        raise ValueError("Seleccionar hojas únicas")
    with zipfile.ZipFile(BytesIO(xlsx_bytes)) as z:
        if sum(x.file_size for x in z.infolist())>MAX_EXPANDED:
            raise ValueError("Libro expandido demasiado grande")
        if any("vbaproject" in n.lower() or n.lower().startswith("xl/externallinks/") for n in z.namelist()):
            raise ValueError("Conversión de libros con macros o vínculos externos no permitida")
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("Ya hay una conversión PDF en ejecución")
    try:
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory(prefix="commercial-pdf-") as td:
            root=Path(td)
            source=root/"reporte.xlsx"
            wb=load_workbook(BytesIO(xlsx_bytes),keep_links=False)
            try:
                if not set(hojas)<=set(wb.sheetnames):
                    raise ValueError("Hoja solicitada inexistente")
                # Calc puede imprimir hojas ocultas. Aislar exclusivamente las
                # hojas de salida; no borrar dependencias silenciosamente.
                for name in hojas:
                    ws=wb[name]
                    if not ws.print_area:
                        raise ValueError("Definir área de impresión: "+name)
                    for row in ws.iter_rows():
                        for cell in row:
                            if cell.data_type=="f" and ("!" in str(cell.value) or "[" in str(cell.value)):
                                raise ValueError("Fórmula con dependencia de otra hoja: "+name+" "+cell.coordinate)
                            if cell.data_type=="e":
                                raise ValueError("Error de Excel en "+name+" "+cell.coordinate)
                for ws in list(wb.worksheets):
                    if ws.title not in hojas:
                        wb.remove(ws)
                for ws in wb.worksheets:
                    ws.sheet_state="visible"
                    ws.sheet_view.tabSelected=ws.title==hojas[0]
                    ws.page_setup.orientation="landscape"
                    ws.page_setup.paperSize=ws.PAPERSIZE_A4
                    ws.sheet_properties.pageSetUpPr.fitToPage=True
                    ws.page_setup.fitToWidth=1
                    ws.page_setup.fitToHeight=0
                wb.active=wb.sheetnames.index(hojas[0])
                wb.save(source)
            finally:
                wb.close()
            env=os.environ.copy()
            env.update({"HOME":td,"TMPDIR":td,"SAL_USE_VCLPLUGIN":"svp"})
            executable=shutil.which("soffice")
            cp=subprocess.run([executable,"-env:UserInstallation="+(root/"profile").as_uri(),
                "--headless","--nologo","--nodefault","--norestore","--nolockcheck",
                "--convert-to","pdf:calc_pdf_Export","--outdir",td,str(source)],
                cwd=td,env=env,capture_output=True,timeout=timeout,check=False)
            path=root/"reporte.pdf"
            if cp.returncode or not path.is_file():
                raise RuntimeError("Falló conversión PDF; revisar plantilla y límites del servicio")
            if path.stat().st_size>MAX_PDF:raise ValueError("PDF demasiado grande")
            data=path.read_bytes()
            if not data.startswith(b"%PDF-"):raise ValueError("PDF inválido")
            return data
    finally:_LOCK.release()
