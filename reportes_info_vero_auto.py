"""INFO VERO: cierre original de noviembre y consulta mensual de ventas comerciales."""
import os,base64,zlib,json,hashlib,calendar,math,sqlite3
from collections import defaultdict
from datetime import date
from functools import lru_cache
from contextlib import closing
from reportes_privados_recortes import table,growth,total,div

KEY="info_vero_detalle_v1"
def headers(tipo,y):
    a=y-1;b=y
    if tipo=="vero":
        return [
            (["RANK","SECCIÓN","SUBCATEGORÍA",f"ID {a}",f"PZ {a}",f"VENTA $ {a}",f"UTILIDAD {a}",f"ID {b}",f"PZ {b}",f"VENTA $ {b}",f"UTILIDAD {b}","% VAR ID","% VAR PZ","% VAR $","% VAR UTIL."],"nttnn$$nn$$%%%%"),
            (["RANK","TIENDA",f"VENTA $ {a}",f"PZ {a}",f"COSTO {a}",f"UTILIDAD {a}",f"VENTA $ {b}",f"PZ {b}",f"COSTO {b}",f"UTILIDAD {b}","% VAR $","% VAR PZ","% VAR COSTO","% VAR UTIL."],"nt$n$$$n$$%%%%")]
    return [
        (["TOP","SECCIÓN","SUBCATEGORÍA",f"MOD {a}",f"MOD {b}","% MOD AA","% MOD ACT",f"PZ {a}",f"PZ {b}","% PZ AA","% PZ ACT",f"VENTA $ {a}",f"VENTA $ {b}","% $ AA","% $ ACT",f"UTILIDAD {a}",f"UTILIDAD {b}","% 80/20"],"nttnn%%nn%%$$%%$$%"),
        (["TOP","TIENDA",f"PZ {a}",f"PZ {b}","% PZ ACT",f"VENTA $ {a}",f"VENTA $ {b}","% $ ACT",f"COSTO {a}",f"COSTO {b}","% COSTO AA","% COSTO ACT",f"UTILIDAD {a}",f"UTILIDAD {b}","% 80/20"],"ntnn%$$%$$%%$$%")]
def matrix(tipo,y,index,rows,note,kind_override=None):
    h,k=headers(tipo,y)[index]
    if kind_override and kind_override!=k:raise ValueError("Estructura histórico INFO VERO")
    t=table(("SECCIÓN Y SUBCATEGORÍA","VENTA POR TIENDA / CANAL")[index],h,list(k),rows,sem=tuple(i for i,f in enumerate(k) if f=="%" and "80/20" not in h[i]))
    t["note"]=note;t["center"]=True;return t

@lru_cache(maxsize=1)
def historical():
    encoded=os.environ.get("RC_INFO_VERO_NOV26","")
    if not encoded:return {}
    raw=zlib.decompress(base64.b64decode(encoded,validate=True))
    if hashlib.sha256(raw).hexdigest()!="a9d6a6c296cfbd93b54ad96ef67b8b2a6ee6414690c9a405b5f5c0cc1325c3d2":raise ValueError("Control de noviembre INFO VERO no coincide")
    n=int.from_bytes(raw[:4],"big");blocks,strings=json.loads(raw[4:4+n]);p=4+n
    def vi():
        nonlocal p
        v=shift=0
        while p<len(raw):
            x=raw[p];p+=1;v|=(x&127)<<shift
            if not x&128:return v
            shift+=7
            if shift>63:raise ValueError("Histórico inválido")
        raise ValueError("Histórico incompleto")
    out={}
    for tipo,filename,sheet in (("vero","INFO VERO ENE-NOV.xlsx","NOVIEMBRE"),("lenceria","LENCERIA NOVIEMBRE(1).xlsx","NOVIMEBRE")):
        tabs=[]
        for index in range(2):
            k,count=blocks.pop(0);rows=[]
            for _ in range(count):
                kind=("","total","grand")[vi()];vals=[]
                for f in k:
                    v=vi()
                    if v==0:q=None
                    elif v==1:q=strings[vi()]
                    else:
                        x=v-2;q=-(x//2)-1 if x&1 else x//2
                        if f=="%":q/=1000
                    vals.append(q)
                rows.append((vals,kind))
            tabs.append(matrix(tipo,2026,index,rows,"Cierre original de noviembre · cifras conservadas a la precisión visible del reporte. — = sin dato.",k))
        out[tipo]=dict(archivo=filename,hoja=sheet,periodo="2026-11",tablas=tabs)
    if p!=len(raw):raise ValueError("Control histórico sobrante")
    return out

def unpack(obj):
    if not obj:return None
    if not isinstance(obj,str) or len(obj)>900000:raise ValueError("Detalle INFO VERO demasiado grande; divide por meses")
    dec=zlib.decompressobj(16+zlib.MAX_WBITS)
    raw=dec.decompress(base64.b64decode(obj,validate=True),12*1024*1024+1)
    if len(raw)>12*1024*1024 or not dec.eof or dec.unused_data:raise ValueError("Detalle INFO VERO fuera de límite")
    return json.loads(raw)

def validate(meta,db,fuente):
    if fuente!="ventas":return None,set()
    scope={x[0] for x in db.execute("SELECT DISTINCT fecha FROM v WHERE familia='ROPA'")}
    obj=unpack(meta.get(KEY))
    if obj is None:return None,scope
    if not isinstance(obj,dict) or set(obj)!= {"dates","rows","ids"} or set(obj["dates"])!=scope:raise ValueError("Cobertura INFO VERO incorrecta")
    missing_cost=meta.get("ventas_costo_no_disponible",[])
    if not isinstance(missing_cost,list) or any(not isinstance(d,str) or d not in scope for d in missing_cost):raise ValueError("Cobertura de Venta Costo no disponible incorrecta")
    if len(obj["rows"])>100000 or len(obj["ids"])>150000:raise ValueError("Detalle INFO VERO fuera de límite")
    seen=set()
    for r in obj["rows"]:
        if not isinstance(r,list) or len(r)!=7 or r[0] not in scope or r[1] not in ("vero","lenceria") or any(not isinstance(x,str) or not x or len(x)>150 for x in r[2:4]) or tuple(r[:4]) in seen or any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>1e15 for x in r[4:]):raise ValueError("Fila INFO VERO inválida")
        seen.add(tuple(r[:4]))
    masks=defaultdict(int)
    for d in scope:masks[d[:7]]|=1<<(int(d[-2:])-1)
    seen=set()
    for r in obj["ids"]:
        if not isinstance(r,list) or len(r)!=6 or r[0] not in masks or r[1] not in ("vero","lenceria") or any(not isinstance(x,str) or not x or len(x)>150 for x in r[2:5]) or type(r[5]) is not int or r[5]<=0 or r[5]&~masks[r[0]] or tuple(r[:5]) in seen:raise ValueError("ID INFO VERO inválido")
        seen.add(tuple(r[:5]))
    # Reconcile detail with existing central sales, with no additional sales posted.
    expected={(d,"lenceria" if g=="LENCERIA" else "vero"):[p,n,c] for d,g,p,n,c in db.execute("SELECT fecha,CASE WHEN grupo='LENCERIA' THEN 'LENCERIA' ELSE 'ROPA' END,SUM(pesos),SUM(piezas),SUM(costo) FROM v WHERE familia='ROPA' GROUP BY 1,2")}
    actual=defaultdict(lambda:[0,0,0])
    for d,t,s,u,p,n,c in obj["rows"]:
        for i,v in enumerate((p,n,c)):actual[d,t][i]+=v
    for k in set(expected)|set(actual):
        if any(abs(x-y)>max(.02,abs(x)*1e-8) for x,y in zip(expected.get(k,[0,0,0]),actual.get(k,[0,0,0]))):raise ValueError("Detalle INFO VERO no concilia con ventas")
    return obj,scope

def merge(old,obj,scope):
    prior=old.get(KEY,{})
    dates=set(prior.get("dates",[]))-scope
    rows=[r for r in prior.get("rows",[]) if r[0] not in scope]
    masks=defaultdict(int)
    for d in scope:masks[d[:7]]|=1<<(int(d[-2:])-1)
    ids={}
    for m,t,s,u,i,mask in prior.get("ids",[]):
        mask&=~masks[m]
        if mask:ids[m,t,s,u,i]=mask
    if obj:
        dates.update(obj["dates"]);rows+=obj["rows"]
        for m,t,s,u,i,mask in obj["ids"]:ids[m,t,s,u,i]=ids.get((m,t,s,u,i),0)|mask
    # Keep recent periods with detail; older monthly files remain independent.
    months=sorted({d[:7] for d in dates})[-25:]
    return dict(dates=sorted(d for d in dates if d[:7] in months),rows=[r for r in rows if r[0][:7] in months],ids=[[*k,v] for k,v in ids.items() if k[0] in months])

def automatic(db,tipo,p):
    y,m=map(int,p.split("-"))
    clause="grupo='LENCERIA'" if tipo=="lenceria" else "grupo<>'LENCERIA'"
    cur_days={r[0] for r in db.execute("SELECT DISTINCT fecha FROM v WHERE familia='ROPA' AND substr(fecha,1,7)=?",(p,))}
    if not cur_days:return None
    prev=f"{y-1:04d}-{m:02d}"
    prior_days={r[0] for r in db.execute("SELECT DISTINCT fecha FROM v WHERE familia='ROPA' AND substr(fecha,1,7)=?",(prev,))}
    matched={prev+d[7:] for d in cur_days}
    same=matched<=prior_days
    old_days=matched if same else set()
    row=db.execute("SELECT json FROM meta").fetchone()
    meta_doc=json.loads(row[0]) if row else {}
    detail=meta_doc.get(KEY,{})
    missing_cost=set(meta_doc.get("ventas_costo_no_disponible",[]))
    missing_old=bool(old_days & missing_cost)
    missing_current=bool(cur_days & missing_cost)
    covered=set(detail.get("dates",[]))
    exact=cur_days<=covered and (not old_days or old_days<=covered)
    def fetch(days,by_store):
        if not days:return {}
        if by_store or not exact:
            keys="tienda" if by_store else "grupo,subcat"
            sql="SELECT "+keys+",SUM(pesos),SUM(piezas),SUM(costo) FROM v WHERE familia='ROPA' AND "+clause+" AND fecha IN ("+",".join("?" for _ in days)+") GROUP BY "+keys
            return {tuple(r[:-3]):[None,r[-2],r[-3],r[-3]-r[-1],r[-1]] for r in db.execute(sql,sorted(days))}
        values=defaultdict(lambda:[0,0,0,0,0]);ids=defaultdict(set)
        for d,t,s,u,v,n,c in detail.get("rows",[]):
            if t==tipo and d in days:
                a=values[s,u];a[1]+=n;a[2]+=v;a[3]+=v-c;a[4]+=c
        masks=defaultdict(int)
        for d in days:masks[d[:7]]|=1<<(int(d[-2:])-1)
        for month,t,s,u,i,mask in detail.get("ids",[]):
            if t==tipo and masks[month]&mask:ids[s,u].add(i)
        for k,v in values.items():v[0]=len(ids[k])
        return dict(values)
    def aggregate(d,keys):
        return list(total([d[k] for k in keys if k in d],5))
    def vrow(rank,label,sub,a,b,share=None):
        ai,ap,av,au,ac=a;bi,bp,bv,bu,bc=b
        if sub is None:
            if tipo=="vero":
                out=[rank,label,av,ap,ac,au,bv,bp,bc,bu,growth(bv,av),growth(bp,ap),growth(bc,ac),growth(bu,au)]
                if missing_old:out[4]=out[5]=None
                if missing_current:out[8]=out[9]=None
                if missing_old or missing_current:out[12]=out[13]=None
                return out
            out=[rank,label,ap,bp,growth(bp,ap),av,bv,growth(bv,av),ac,bc,None,growth(bc,ac),au,bu,share]
            if missing_old:out[8]=out[12]=None
            if missing_current:out[9]=out[13]=None
            if missing_old or missing_current:out[10]=out[11]=None
            return out
        if tipo=="vero":
            out=[rank,label,sub,ai,ap,av,au,bi,bp,bv,bu,growth(bi,ai),growth(bp,ap),growth(bv,av),growth(bu,au)]
            if missing_old:out[6]=None
            if missing_current:out[10]=None
            if missing_old or missing_current:out[14]=None
            return out
        out=[rank,label,sub,ai,bi,None,growth(bi,ai),ap,bp,None,growth(bp,ap),av,bv,None,growth(bv,av),au,bu,share]
        if missing_old:out[15]=None
        if missing_current:out[16]=None
        return out
    tabs=[]
    note=f"Base comercial · {len(cur_days)} días disponibles hasta {max(cur_days)}. Comparativo de las mismas fechas del año anterior." if same else f"Base comercial · {len(cur_days)} días disponibles hasta {max(cur_days)}. Comparativo anterior no disponible para todos esos días."
    if not exact:note+=" Sección mostrada como Grupo RLN hasta reconvertir ventas con Sección e ID/Modelo; conteo sin dato."
    else:note+=" ID (Ropa) / Modelo (Lencería): distintos con movimiento de venta neta, devolución o importe; no suma conteos diarios."
    if tipo=="lenceria":note+=" Comparativos 2024 no disponibles en la base."
    missing_period=sorted((old_days|cur_days)&missing_cost)
    if missing_period:note+=" Costo y utilidad en blanco para "+str(len(missing_period))+" días: el Excel fuente no incluye Venta Costo y no se estimó."
    for i in range(2):
        a=fetch(old_days,i==1);b=fetch(cur_days,i==1);keys=set(a)|set(b)
        blank=[None]*5;zero=[0,0,0,0,0] if exact and i==0 else [None,0,0,0,0]
        av=lambda k:a.get(k,zero if same else blank)
        bv=lambda k:b.get(k,zero)
        rows=[]
        if i==0:
            for group in sorted({k[0] for k in keys}):
                kk=sorted((k for k in keys if k[0]==group),key=lambda k:(-(bv(k)[2] or 0),k))
                at=aggregate(a,kk);bt=aggregate(b,kk)
                # A distinct identifier can repeat in different subcategories: subtotal count left blank rather than double-count.
                at[0]=bt[0]=None
                for rank,k in enumerate(kk,1):
                    rows.append((vrow(rank,k[0],k[1],av(k),bv(k),div(bv(k)[2],bt[2])),""))
                rows.append((vrow(None,"TOTAL "+group,"",at,bt,1 if bt[2] else None),"total"))
        else:
            bt=aggregate(b,keys)
            for rank,k in enumerate(sorted(keys,key=lambda k:(-(bv(k)[2] or 0),k)),1):
                rows.append((vrow(rank,k[0],None,av(k),bv(k),div(bv(k)[2],bt[2])),""))
        at=aggregate(a,keys);bt=aggregate(b,keys);at[0]=bt[0]=None
        rows.append((vrow(None,"TOTAL GENERAL","" if i==0 else None,at,bt,1 if bt[2] else None),"grand"))
        tab=matrix(tipo,y,i,rows,note)
        if i==0 and not exact:tab["h"][1]="GRUPO RLN (PROVISIONAL)"
        tabs.append(tab)
    return dict(archivo="Base comercial automática",hoja="Acumulado al "+max(cur_days),periodo=p,tablas=tabs)
