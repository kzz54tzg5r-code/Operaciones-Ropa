"""Histórico privado de las hojas visibles de VENTA BASICOS OTOÑO.xlsx.
No sustituye ventas recientes por modelo ni atribuye inventario a un corte sin evidencia.
"""
import os,base64,zlib
from datetime import date
from functools import lru_cache

MODELS=(("S148","CHAMARRA DAMA S148"),("S149","CHAMARRA DAMA S149"),("NOEL","PANTS NOEL"),("0345","JEANS 0345"),("SID","JEANS SID"),("NGER","JEANS NGER"),("L18D","SUDADERA L18D"),("V96","SUDADERA V96"),("3001","CHALECO 3001"),("1214","CHALECO 1214"),("178M","PANTS CABALLERO 178M"),("HOLI","PANTALON HOLI"),("9240","PLAYERA 9240"),("HC10","CAMISA HC10"))
STORES=("AGUASCALIENTES","ARCO NORTE","CENTRO HISTORICO","ECATEPEC","GUADALAJARA","GUADALAJARA MIRAVALLE","IXTAPALUCA","IZTAPALAPA","LEON","NAUCALPAN","OLIVAR DEL CONDE","PUEBLA","PUEBLA SUR","QUERETARO","TOLUCA","VALLEJO","VERACRUZ")
MONTHS=("MAY","JUN","JUL","AGO","SEP","OCT","NOV","DIC")
@lru_cache(maxsize=1)
def load():
    raw=zlib.decompress(base64.b64decode(os.environ.get("RC_BASICOS_OTONO_HIST_2026",""),validate=True))
    if len(raw)>100000:raise ValueError("Histórico Básicos fuera de límite")
    vals=[];v=shift=0
    for n in raw:
        v|=(n&127)<<shift
        if n&128:
            shift+=7
            if shift>49:raise ValueError("Histórico Básicos inválido")
            continue
        x=v-1
        vals.append(None if v==0 else -(x//2)-1 if x&1 else x//2)
        v=shift=0
    if shift or len(vals)!=len(MODELS)*(len(STORES)+2)*14:raise ValueError("Histórico Básicos incompleto")
    p=0
    def pairrow():
        nonlocal p
        r=vals[p:p+14];p+=14
        return tuple(x/100 if x is not None and i%2==0 else x for i,x in enumerate(r))
    data={}
    for code,label in MODELS:
        stores={s:pairrow() for s in STORES}
        prior=pairrow();original=pairrow()
        for i,value in enumerate(original):
            parts=[r[i] for r in stores.values() if r[i] is not None]
            if value is not None and (not parts or abs(sum(parts)-value)>(.12 if i%2==0 else 0)):raise ValueError("Control de totales Básicos no coincide")
        data[code]=(stores,prior,original)
    return data

def build(a,b,shop):
    from reportes_privados_recortes import table,total,growth
    end=date.fromisoformat(b)
    if end.year!=2026 or end.month<5:return []
    history=load()
    names=[s for s in STORES if shop in ("TODAS",s)]
    if not names:raise ValueError("Tienda fuera del histórico de Básicos")
    count=min(8,end.month-4);available=min(7,count)
    pairs=count+1
    headers=["VENTA EN $","VENTA PZ"]*pairs
    bands=[(m+(" *" if m=="DIC" else ""),2) for m in MONTHS[:count]]+[("VENTA TOTAL",2)]
    def extract(v):
        return list(v[:2*available])+[None,None]*(count-available)
    def sum_pair(v):
        return list(total([(v[i],v[i+1]) for i in range(0,2*available,2)],2))
    def summed(stores,original):
        return original if shop=="TODAS" else total([stores[n] for n in names],14)
    msg="Fuente: VENTA BASICOS OTOÑO.xlsx, histórico mensual de las 14 hojas visibles (mayo–noviembre 2026). No es venta de un rango diario; diciembre pendiente de clasificación por modelo. EX/SUG 7/DDI del corte actual no disponibles. Los modelos ocultos y hojas especiales no se incluyen."
    rows=[];details=[];summaries=[]
    for code,label in MODELS:
        stores,prior,original=history[code]
        sums=extract(summed(stores,original));summaries.append(sums)
        rows.append(([label,*sums,*sum_pair(sums)],""))
        ordered=sorted(names,key=lambda n:(-(sum_pair(extract(stores[n]))[0] or 0),n))
        detail=[]
        for rank,n in enumerate(ordered,1):
            v=extract(stores[n]);detail.append(([rank,n,*v,*sum_pair(v),None,None,None],""))
        detail.append(([None,"TOTAL 2026",*sums,*sum_pair(sums),None,None,None],"grand"))
        if shop=="TODAS":
            old=extract(prior)
            detail.append(([None,"TOTAL 2025",*old,*sum_pair(old),None,None,None],"total"))
            v=[None if not old[i] else f"{growth(sums[i],old[i]):.1%}" if sums[i] is not None else None for i in range(len(sums))]
            oldpair=sum_pair(old);newpair=sum_pair(sums)
            v.extend([f"{growth(newpair[j],oldpair[j]):.1%}" if oldpair[j] and newpair[j] is not None else None for j in range(2)])
            detail.append(([None,"% VAR",*v,None,None,None],"variation"))
        t=table(label,["RANK","TIENDA"]+headers+["EX TOTAL","SUG 7","DDI"],["n","t"]+["$","n"]*pairs+["n","d","d"],detail,[("",2)]+bands+[("INVENTARIO",3)],black=True,ddi=(2+2*pairs+2,))
        t["note"]=msg;t["center"]=True;details.append(t)
    sums=list(total(summaries,2*count))
    rows.append((["TOTAL",*sums,*sum_pair(sums)],"grand"))
    t=table("BÁSICOS OTOÑO · RESUMEN POR MODELO",["MODELO"]+headers,["t"]+["$","n"]*pairs,rows,[("",1)]+bands,black=True)
    t["note"]=msg;t["center"]=True
    return [t,*details]
