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

def build(a,b,shop,data=None,cut=""):
    from reportes_basicos_modelo import current
    data=data or {}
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
        return list(total([(v[i],v[i+1]) for i in range(0,2*count,2)],2))
    def summed(stores,original):
        return original if shop=="TODAS" else total([stores[n] for n in names],14)
    msg="Histórico mensual del Excel original; diciembre según Modelo. DDI = EX TOTAL / SUG 7. Inventario: "+(cut or "sin corte disponible")+". 14 modelos visibles; 17 tiendas."
    rows=[];details=[];summaries=[];coverage=set()
    for code,label in MODELS:
        stores,prior,original=history[code]
        model_rows={}
        inv_rows=[]
        for n in names:
            dec,days,inv=current(data,2026,12,code,n,cut)
            if count==8:coverage.update(days)
            v=extract(stores[n])
            if count==8:v[-2:]=dec
            model_rows[n]=(v,inv);inv_rows.append(inv[:2])
        sums=extract(summed(stores,original))
        if count==8:sums[-2:]=total([model_rows[n][0][-2:] for n in names],2)
        ex,sug=total(inv_rows,2)
        stock=[ex,sug,ex/sug if ex is not None and sug and sug>0 else None]
        summaries.append([*sums,ex,sug])
        rows.append(([label,*sums,*sum_pair(sums),*stock],""))
        ordered=sorted(names,key=lambda n:(-(sum_pair(model_rows[n][0])[0] or 0),n))
        detail=[]
        for rank,n in enumerate(ordered,1):
            v,inv=model_rows[n];detail.append(([rank,n,*v,*sum_pair(v),*inv],""))
        detail.append(([None,"TOTAL 2026",*sums,*sum_pair(sums),*stock],"grand"))
        if shop=="TODAS":
            old=extract(prior)
            detail.append(([None,"TOTAL 2025",*old,*sum_pair(old),None,None,None],"total"))
            v=[None if not old[i] else f"{growth(sums[i],old[i]):.1%}" if sums[i] is not None else None for i in range(len(sums))]
            oldpair=sum_pair(old);newpair=sum_pair([sums[i] if old[i] is not None else None for i in range(len(sums))])
            v.extend([f"{growth(newpair[j],oldpair[j]):.1%}" if oldpair[j] and newpair[j] is not None else None for j in range(2)])
            detail.append(([None,"% VAR",*v,None,None,None],"variation"))
        t=table(label,["RANK","TIENDA"]+headers+["EX TOTAL","SUG 7","DDI"],["n","t"]+["$","n"]*pairs+["n","n","n"],detail,[("",2)]+bands+[("INVENTARIO",3)],black=True,ddi=(2+2*pairs+2,))
        t["note"]=msg;t["center"]=True;details.append(t)
    allvals=list(total(summaries,2*count+2));sums=allvals[:2*count];ex,sug=allvals[-2:]
    rows.append((["TOTAL",*sums,*sum_pair(sums),ex,sug,ex/sug if ex is not None and sug and sug>0 else None],"grand"))
    t=table("BÁSICOS OTOÑO · RESUMEN POR MODELO",["MODELO"]+headers+["EX TOTAL","SUG 7","DDI"],["t"]+["$","n"]*pairs+["n","n","n"],rows,[("",1)]+bands+[("INVENTARIO",3)],black=True,ddi=(len(headers)+3,))
    suffix=(" Diciembre: "+str(len(coverage))+" días disponibles hasta "+max(coverage)+".") if coverage else (" Diciembre sin datos por modelo." if count==8 else "")
    for tab in [t,*details]:tab["note"]=msg+suffix;tab["center"]=True
    return [t,*details]
