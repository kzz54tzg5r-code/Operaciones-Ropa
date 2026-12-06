"""Asistente local para actualizar archivos Excel mediante el motor común.
Requiere Python y dependencias del laboratorio; no es un vínculo Power Query.
La configuración de rutas y los archivos privados se mantienen fuera de Git.
"""
import argparse
import json
from pathlib import Path
from datetime import datetime
from reportes_comerciales_privado import periodo
from reportes_comerciales_lote import ejecutar

def rutas(path):
    base=Path(path).resolve()
    cfg=json.loads(base.read_text(encoding="utf-8"))
    def loc(key):
        v=Path(cfg[key]).expanduser()
        return (base.parent/v).resolve() if not v.is_absolute() else v.resolve()
    return cfg,loc("db"),loc("config"),loc("plantillas"),loc("salida")

def actualizar(settings,tipo,anio,numero,corte=None,reportes=None):
    cfg,db,config,plantillas,out=rutas(settings)
    inicio,fin=periodo(tipo,anio,numero)
    stamp=datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    destino=out/f"REVISION_{tipo}_{anio}_{numero:02d}_{stamp}.zip"
    return ejecutar(db,config,plantillas,inicio,fin,destino,corte=corte,
                    formato="excel",selected=reportes or cfg.get("reportes"))

def main():
    p=argparse.ArgumentParser(description="Actualización de reportes Excel (revisión, no cierre oficial)")
    p.add_argument("--ajustes",required=True,help="JSON local con db, config, plantillas y salida")
    p.add_argument("--tipo",choices=["semana","mes"])
    p.add_argument("--anio",type=int)
    p.add_argument("--numero",type=int)
    p.add_argument("--corte",help="Fecha de corte de inventario validada")
    p.add_argument("--reportes",nargs="+")
    a=p.parse_args()
    tipo=a.tipo or input("Periodo (semana/mes): ").strip().lower()
    anio=a.anio if a.anio is not None else int(input("Año: "))
    numero=a.numero if a.numero is not None else int(input("Semana ISO o número de mes: "))
    corte=a.corte
    if corte is None:corte=input("Corte de inventario confirmado AAAA-MM-DD (Enter si no disponible): ").strip() or None
    result=actualizar(a.ajustes,tipo,anio,numero,corte,a.reportes)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if any(x.get("estado")!="GENERADO_PRUEBA" for x in result["control"]):
        print("ATENCIÓN: hay archivos pendientes. Consulta CONTROL.json; no es un cierre oficial.")
if __name__=="__main__":main()
