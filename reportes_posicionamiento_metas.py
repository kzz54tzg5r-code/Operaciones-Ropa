"""Posicionamiento OL: orden, tiendas y metas mensuales verificadas de la plantilla.
Los importes y participaciones se cargan privadamente en Metas; no están en Git.
"""
import re,math
ORDER=("BOLSA/MOCHILA","FRAGANCIA","CALCETAS","PELUCHE","RECIPIENTE PARA BEBIDAS","ALMOHADA/COJIN","ALMACENAMIENTO DE ALIMENTOS")
STORES={"IZT":"IZTAPALAPA","VAL":"VALLEJO","ECA":"ECATEPEC","PUE":"PUEBLA","C.H":"CENTRO HISTORICO","IXT":"IXTAPALUCA","TOL":"TOLUCA","ARC":"ARCO NORTE","QUE":"QUERETARO","NAU":"NAUCALPAN","OLI":"OLIVAR DEL CONDE","PUE SUR":"PUEBLA SUR","GUA":"GUADALAJARA","LEO":"LEON","MIR":"GUADALAJARA MIRAVALLE","VER":"VERACRUZ","AGS":"AGUASCALIENTES"}
SUBS={**{s:"BOLSA/MOCHILA" for s in ("BOLSA","BOLSA LICENCIA","BACKPACK","BACK PACK")},**{s:"FRAGANCIA" for s in ("FRAGANCIA","BODY","SET DE FRAGANCIA","SET DE FRAGANCIAS","SET DE PERFUME","SET DE PERFUMES")},**{s:s for s in ORDER[2:]}}
def subcat_expr():
    return "CASE "+" ".join("WHEN subcat='"+s+"' THEN '"+v+"'" for s,v in SUBS.items())+" WHEN subcat=\'BOLSA/MOCHILA\' THEN NULL ELSE subcat END"
def validate(meta):
    p=meta.get("posicionamiento",{})
    if not isinstance(p,dict) or len(p)>120:raise ValueError("Metas de Posicionamiento inválidas")
    for month,row in p.items():
        if not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])",month) or not isinstance(row,dict):raise ValueError("Periodo Posicionamiento inválido")
        m=row.get("metas_miles");s=row.get("participacion")
        if not isinstance(m,dict) or set(m)!=set(ORDER) or not isinstance(s,dict) or set(s)!=set(STORES):raise ValueError("Se requieren siete SUBCAT2 y 17 tiendas")
        if any(type(x) not in (float,int) or not math.isfinite(x) or not 0<=x<1e10 for x in m.values()) or any(type(x) not in (float,int) or not math.isfinite(x) or not 0<=x<=1 for x in s.values()) or abs(sum(s.values())-1)>1e-6:raise ValueError("Metas o participaciones inválidas")
def merge(old,new,replace):
    validate(new);p=dict(old.get("posicionamiento",{}));changes=0
    for period,row in new.get("posicionamiento",{}).items():
        if period in p and p[period]==row:continue
        if period in p and not replace:raise ValueError("Metas de Posicionamiento diferentes para "+period+"; autoriza sustituir")
        p[period]=row;changes+=1
    return p,changes
