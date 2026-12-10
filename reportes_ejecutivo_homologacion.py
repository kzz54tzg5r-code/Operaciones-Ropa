"""Homologación exclusiva del inventario de Centro Ejecutivo; no altera la base."""
from collections import defaultdict
import json
ALIASES={"CUIDADO PERSONAL":"C. PERSONAL","ARTICULOS ESCOLARES":"A. ESCOLAR","ARTICULOS P/SOCIOS":"A. P/SOCIO","PRICE PROMOCIONES":"PRICE PROM","TELEFONIA NACIONAL":"TEL. NAC.","FRAGANCIAS":"PERFUMES","CALCETAS":"CALCETINES"}
SPLITS={
 ("FRAGANCIAS","BODY"):"BODY",("FRAGANCIAS","CREMA"):"C. PERSONAL",
 ("HOME","COBIJA/COLCHA/COBERTOR"):"COLCHA",("HOME","SABANA"):"SABANA",
 ("ACCESORIOS","CALCETAS"):"CALCETINES",
 ("VEHICULO","COMBUSTION"):"MOTO COMBUSTION",("VEHICULO","ELECTRICA"):"MOTO ELECTRICA",
}
def mapped(f,g,s=None):
    if f!="OTROS":return "ROPA CABALLERO" if g=="ROPA CAB" else g
    return SPLITS.get((g,s),ALIASES.get(g,g))
def stock(db,cut,family,shop,where,args):
    if not cut:return {},set(),False
    r=db.execute("SELECT json FROM meta").fetchone()
    data=json.loads(r[0]).get("oferta_inventario",{}) if r else {}
    covered={f for day,f in data.get("cortes",[]) if day==cut and family in ("TODAS",f)}
    offers={}
    legacy=set()
    for row in data.get("filas",[]):
        day,f,t,g,*rest=row
        if day!=cut or f not in covered or shop not in ("TODAS",t):continue
        if len(rest)==2:
            legacy.add((f,g))
            key=(f,t,g,None)
            ex,sug=rest
        else:
            sub,ex,sug=rest
            key=(f,t,g,sub)
        offers[key]=(ex,sug)
    values=defaultdict(lambda:[0,0,0])
    def add(k,ex,sug,bad=0):
        row=values[k];row[0]+=ex;row[1]+=sug;row[2]+=bad
    for f,t,g,sub,ex,sug,bad in db.execute("SELECT familia,tienda,grupo,subcat,SUM(existencia),SUM(sug7),SUM(invalidas) FROM i WHERE fecha=?"+where+" GROUP BY familia,tienda,grupo,subcat",(cut,*args)):
        label=mapped(f,g,None if (f,g) in legacy else sub)
        ox,os=offers.get((f,t,g,sub),(0,0)) if g!="OFERTA" else (0,0)
        add((f,label),ex-ox,sug-os,bad)
        if ox or os:add((f,"OFERTA"),ox,os)
    for (f,t,g,sub),(ex,sug) in offers.items():
        if sub is not None or g=="OFERTA":continue
        add((f,mapped(f,g)), -ex,-sug)
        add((f,"OFERTA"),ex,sug)
    for f in covered:values.setdefault((f,"OFERTA"),[0,0,0])
    return {k:tuple(v) for k,v in values.items()},covered,bool(legacy)
