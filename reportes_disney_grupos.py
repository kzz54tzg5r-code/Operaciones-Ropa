"""Agrupación explícita Disney: 21 filas como la plantilla TOTO/DISNEY.
COM y MER son clasificación provisional de canales, sin cambiar la base de origen.
"""
from reportes_posicionamiento_metas import STORES
from datetime import date
GROUPS={("CEN" if code=="C.H" else "AGU" if code=="AGS" else code):[name] for code,name in STORES.items()}
GROUPS.update({"DAR":["DARKSTORE","DARKSTORE GDL"],"COM":["CAPS TEHUACAN","CARDENAS","CELAYA","CHALCO","CHIHUAHUA","COATZACOALCOS","CORDOBA","GDL CENTRO","GUADALAJARA MEDRANO","HERMOSILLO","MERIDA","MEXICALI","NICOLAS ROMERO","NOGALES","OBREGON","PUEBLA CENTRO","QUERETARO CENTRO","SAN ANDRES TUXTLA","SAN LUIS","TAPACHULA","TECATE","TIJUANA","TIJUANA CENTRO","TOLUCA CENTRO","TUXPAN","TUXTLA","XALAPA"],"OUT":["OUTLET ARCO NORTE","OUTLET ECATEPEC"],"MER":["MERCADO LIBRE","AMAZON"]})
GROUPS["GUA"].append("GUADALAJARA ATEMAJAC")
def expr():
    return "CASE "+" ".join("WHEN tienda IN ("+",".join("'"+s+"'" for s in origins)+") THEN '"+code+"'" for code,origins in GROUPS.items())+" END"
def origins():
    return [s for values in GROUPS.values() for s in values]
def year_range(inicio,fin):
    a=date.fromisoformat(inicio);b=date.fromisoformat(fin)
    if b<a:raise ValueError("Periodo inválido")
    return f"{a.year}-01-01",f"{a.year}-12-31"
