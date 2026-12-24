"""Matrices privadas de revisión, inspiradas en las plantillas Excel autorizadas.
Una misma matriz alimenta HTML, PDF vectorial de una página y PNG.
Sin inventar metas, conteos de modelos o históricos no disponibles.
"""
from datetime import date,timedelta
from calendar import monthrange
from html import escape
from io import BytesIO
from math import ceil
from collections import defaultdict
import os
from threading import Lock
_PNG_LOCK=Lock()

def div(a,b):return a/b if a is not None and b else None
def diff(a,b):return a-b if a is not None and b is not None else None
def growth(a,b):
    n=div(a,b);return n-1 if n is not None else None
def total(items,n):
    return tuple(sum(xs) if (xs:=[v[i] for v in items if v[i] is not None]) else None for i in range(n))
def fmt(v,k):
    if v is None:return "—"
    if isinstance(v,str):return v
    if k=="t":return str(v)
    if k=="$":return f"${v:,.0f}"
    if k=="%":return f"{v:.1%}"
    if k.startswith("%") and k[1:].isdigit():return format(v,f".{int(k[1:])}%")
    if k=="d":return f"{v:,.1f}"
    return f"{v:,.0f}"
def table(title,h,k,rows,bands=(),merge=False,sem=(),ddi=(),yellow=(),black=False):
    assert len(h)==len(k) and all(len(x)==len(h) for x,_ in rows)
    return dict(title=title,h=h,k=k,rows=rows,bands=bands,merge=merge,sem=sem,ddi=ddi,yellow=yellow,black=black)
def alias(col):
    return "CASE WHEN "+col+" IN ('BOLSA','BOLSAS','BACK PACK','BACK PACKS','BACKPACK','BACKPACKS','BOLSA/MOCHILA') THEN 'BOLSA/MOCHILA' WHEN "+col+" IN ('SET DE PERFUME','SET DE FRAGANCIAS','FRAGANCIA') THEN 'FRAGANCIA' ELSE "+col+" END"
def group_expr():return "CASE WHEN grupo='ROPA CAB' THEN 'ROPA CABALLERO' ELSE grupo END"
def build(db,d,a,b,r,where,args,previous):
    """where y args provienen exclusivamente de los filtros validados del servidor."""
    if "blocked" in d:return []
    y=date.fromisoformat(a).year;py=y-1;x,z=previous
    current_ok=d["complete"];old_ok=d["old"][0] is not None
    cut=d["cut"]
    def sales(start,end,keys):
        cols=",".join(keys)
        return {tuple(row[:len(keys)]):tuple(row[len(keys):]) for row in db.execute("SELECT "+cols+",SUM(pesos),SUM(piezas),SUM(dev),SUM(costo) FROM v WHERE fecha BETWEEN ? AND ?"+where+" GROUP BY "+cols,(start,end,*args))}
    def inventory(keys):
        if not cut:return {}
        cols=",".join(keys)
        return {tuple(row[:len(keys)]):tuple(row[len(keys):]) for row in db.execute("SELECT "+cols+",SUM(existencia),SUM(sug7),SUM(invalidas) FROM i WHERE fecha=?"+where+" GROUP BY "+cols,(cut,*args))}
    def sources(keys):
        c=sales(a,b,keys);o=sales(x,z,keys) if old_ok else {};i=inventory(keys)
        ks=set(c)|set(o)|set(i)
        return [(k,c.get(k,(0,0,0,0) if current_ok else (None,)*4),o.get(k,(0,0,0,0) if old_ok else (None,)*4),i.get(k,(None,)*3)) for k in ks]
    def stocks(v):
        e,s,bad=v;return [e,s,div(e,s) if not bad else None]
    def combine(rows):
        return (total([c for _,c,_,_ in rows],4),total([o for _,_,o,_ in rows],4),total([i for _,_,_,i in rows],3))
    def sorted_rows(rows):return sorted(rows,key=lambda r:(-(r[1][0] or 0),r[0]))
    # The family-wide feed identifies loaded dates even when a store/subcategory has zero sales.
    # The same calendar dates in the previous year, not its entire month, form the comparison.
    if r in ("lenceria_semanal","calcetas","posicionamiento","posicionamiento_v2"):
        import json
        from reportes_posicionamiento_metas import ORDER,STORES,subcat_expr
        family=d["familia"]
        d["same_day_report"]=True
        actual_days=[q[0] for q in db.execute("SELECT DISTINCT fecha FROM v WHERE familia=? AND fecha BETWEEN ? AND ? ORDER BY fecha",(family,a,b))]
        def previous_date(ds):
            dt=date.fromisoformat(ds)
            try:return dt.replace(year=dt.year-1).isoformat()
            except ValueError:return None # Feb 29 has no corresponding prior-year date.
        prior_days=[previous_date(ds) for ds in actual_days]
        valid_prior=[ds for ds in prior_days if ds is not None]
        oldloaded={q[0] for q in db.execute("SELECT DISTINCT fecha FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(family,min(valid_prior),max(valid_prior)))} if valid_prior else set()
        comparable=bool(actual_days) and all(ds in oldloaded for ds in prior_days)
        month_fractions=defaultdict(float)
        for ds in actual_days:
            dt=date.fromisoformat(ds);month_fractions[ds[:7]]+=1/monthrange(dt.year,dt.month)[1]
        def date_sales(days,keys):
            if not days:return {}
            cols=",".join(keys)
            return {tuple(row[:len(keys)]):tuple(row[len(keys):]) for row in db.execute("SELECT "+cols+",SUM(pesos),SUM(piezas),SUM(dev),SUM(costo) FROM v WHERE fecha IN ("+",".join("?" for _ in days)+")"+where+" GROUP BY "+cols,(*days,*args))}
        def current_value(data,key):return data.get(key,(0,)*4 if actual_days else (None,)*4)
        def prior_value(data,key):return data.get(key,(0,)*4) if comparable else (None,)*4
        def strict_sum(values):
            return sum(values) if values and all(v is not None for v in values) else None
        def prorated(monthly):
            vals=[monthly(period) for period in month_fractions]
            return sum(v*fraction for v,fraction in zip(vals,month_fractions.values())) if vals and all(v is not None for v in vals) else None
        shown_period=sales_period(d,a,b).split(" | ")[0].upper()
        comparison_note=(f"Meta proporcional a {len(actual_days)} días de venta cargados, por mes. "+("Comparativo al mismo periodo del año anterior. " if comparable else "Histórico de los mismos días incompleto: venta AA y variación no disponibles. ")+ "— = sin dato.")
        heads_week=["#","TIENDA",f"VTA {str(py)[-2:]}","META",f"REAL {str(y)[-2:]}",f"{str(py)[-2:]} VS {str(y)[-2:]}",f"{str(py)[-2:]} VS META",f"{str(py)[-2:]} VS {str(y)[-2:]}",f"{str(py)[-2:]} VS META","REG","%","VAR","EX","SUG7","DDI"]
        kinds_week=["n","t","$","$","$","$","$","%","%","%","%","%","n","n","n"]
        def week_line(rank,name,cc,oo,ii,meta,reg,den):
            share=div(cc[0],den);ex,sug,bad=ii
            return [rank,name,oo[0],meta,cc[0],diff(cc[0],oo[0]),diff(cc[0],meta),growth(cc[0],oo[0]),growth(cc[0],meta),reg,share,growth(share,reg),ex,sug,div(ex,sug) if not bad else None]
        if r in ("lenceria_semanal","calcetas"):
            selected=d.get("tienda","TODAS")
            if r=="lenceria_semanal":
                from reportes_disney_grupos import GROUPS
                names=("IZTAPALAPA","VALLEJO","ECATEPEC","PUEBLA","ARCO NORTE","TOLUCA","IXTAPALUCA","CENTRO HISTORICO","NAUCALPAN","QUERETARO","PUEBLA SUR","OLIVAR DEL CONDE","GUADALAJARA","DARKSTORE","GUADALAJARA MIRAVALLE","LEON","VERACRUZ","AGUASCALIENTES","COM")
                aliases={s:("COM" if k=="COM" else "DARKSTORE" if k=="DAR" else "GUADALAJARA" if k=="GUA" else s) for k,ss in GROUPS.items() for s in ss}
                aliases.update({name:name for name in names})
                names=tuple(n for n in names if selected=="TODAS" or n==aliases.get(selected,selected))
                goals=json.loads(os.environ.get("RC_LENCERIA_METAS_2026","{}"))
                def target(n):
                    vals=goals.get(n)
                    return prorated(lambda period:vals[int(period[5:])-1] if vals and period[:4]=="2026" and len(vals)>=int(period[5:]) else None)
                label="LENCERIA"
            else:
                names=tuple(n for n in STORES.values() if selected in ("TODAS",n))
                aliases={name:name for name in names}
                weights=json.loads(os.environ.get("RC_CALCETAS_REGLA","{}"))
                plans=json.loads(db.execute("SELECT json FROM meta").fetchone()[0]).get("posicionamiento",{})
                early=json.loads(os.environ.get("RC_CALCETAS_META_PV_2026","{}"))
                def month_budget(period):
                    val=early.get(period)
                    if val is None:val=plans.get(period,{}).get("metas_miles",{}).get("CALCETAS")
                    return val*1000 if val is not None else None
                budget=prorated(month_budget)
                def target(n):return budget*weights[n] if budget is not None and n in weights else None
                label="CALCETAS"
            def mapped(data,width):
                grouped=defaultdict(list)
                for (name,),vals in data.items():
                    name=aliases.get(name,name)
                    if name in names:grouped[(name,)].append(vals)
                return {k:total(vals,width) for k,vals in grouped.items()}
            current=mapped(date_sales(actual_days,["tienda"]),4)
            old=mapped(date_sales(valid_prior,["tienda"]),4) if comparable else {}
            inv=mapped(inventory(["tienda"]),3)
            items=[((n,),current_value(current,(n,)),prior_value(old,(n,)),inv.get((n,),(None,)*3)) for n in names]
            items=sorted(items,key=lambda item:(-(item[1][0] or 0),names.index(item[0][0])))
            c,o,i=combine(items);goal=strict_sum([target(n) for n in names])
            def reg(n):
                return weights.get(n) if r=="calcetas" else div(target(n),goal)
            rows=[(week_line(j,n[0],cc,oo,ii,target(n[0]),reg(n[0]),c[0]),"") for j,(n,cc,oo,ii) in enumerate(items,1)]
            summary=week_line(None,"TOTAL",c,o,i,goal,strict_sum([reg(n) for n in names]),c[0])
            rows.append(([None,"TOTAL"]+[None]*10+summary[12:],"total"))
            title=label+" · "+shown_period
            t=table(title,heads_week,kinds_week,rows,sem=(5,6,7,8,11),ddi=(14,))
            t["lenceria_original"]=True;t["center"]=True
            weekly_header(t,label,summary,"META DEL "+shown_period,b)
            t["weekly_header"]["month"]=shown_period+" · VTA"
            if r=="lenceria_semanal":
                # The store codes and the full totals are presentation-only changes.
                t.update(weekly_compact_footer=True,weekly_full_totals=True)
                t["rows"][-1]=(summary,"total")
            t["note"]=comparison_note+(" Faltan metas o participaciones del periodo." if goal is None else "")
            return [t]

        # Posicionamiento: all seven existing subcategories, original store allocation and SegmPerf corrections.
        expr=subcat_expr()
        current=date_sales(actual_days,[expr,"tienda"])
        old=date_sales(valid_prior,[expr,"tienda"]) if comparable else {}
        inv=inventory([expr,"tienda"])
        plans=d.get("posicionamiento",{})
        bolsa=json.loads(os.environ.get("RC_POS_BOLSA_META_V3","{}"))
        plans={m:dict(p,metas_miles=dict(p["metas_miles"],**{"BOLSA/MOCHILA":bolsa[m]})) if m in bolsa else p for m,p in plans.items()}
        def monthly_goal(name,code=None):
            def get(period):
                p=plans.get(period)
                if p is None:return None
                val=p["metas_miles"].get(name)
                part=1 if code is None else p["participacion"].get(code)
                return val*part*1000 if val is not None and part is not None else None
            return prorated(get)
        stores=[(code,name) for code,name in STORES.items() if d.get("tienda","TODAS") in ("TODAS",name)]
        rows=[];sections=[];allrows=[];allgoals=[]
        for name in ORDER:
            items=[]
            for code,store in stores:
                key=(name,store)
                items.append(((name,code),current_value(current,key),prior_value(old,key),inv.get(key,(None,)*3)))
            items=sorted_rows(items);c,o,i=combine(items);allrows.extend(items)
            target=monthly_goal(name);goals=[monthly_goal(name,k[1]) for k,_,_,_ in items]
            goal=strict_sum(goals);allgoals.extend(goals)
            if r=="posicionamiento_v2":
                section_rows=[]
                for n,((_,code),cc,oo,ii) in enumerate(items,1):
                    g=monthly_goal(name,code)
                    section_rows.append((week_line(n,STORES[code],cc,oo,ii,g,div(g,target),c[0]),""))
                summary=week_line(None,"TOTAL",c,o,i,goal,div(goal,target),c[0])
                section_rows.append((summary,"total"))
                t=table(name,heads_week.copy(),kinds_week.copy(),section_rows,sem=(5,6,7,8,11),ddi=(14,))
                t.update(lenceria_original=True,calcetas_style=True,center=True,weekly_compact_footer=True,weekly_full_totals=True)
                weekly_header(t,name,summary,"META DEL "+shown_period,b)
                t["weekly_header"]["month"]=shown_period+" · VTA"
                sections.append(t)
            else:
                for n,(k,cc,oo,ii) in enumerate(items,1):
                    g=monthly_goal(name,k[1])
                    rows.append(([name if n==1 else "",k[1],n,g,cc[1],div(g,target),cc[0],div(cc[0],g),*stocks(ii)],""))
                rows.append((["Total "+name,"",None,goal,c[1],div(goal,target),c[0],div(c[0],goal),*stocks(i)],"total"))
        c,o,i=combine(allrows);goal=strict_sum(allgoals)
        if r=="posicionamiento_v2":
            global_goal=strict_sum([monthly_goal(name) for name in ORDER])
            summary=week_line(None,"TOTAL GENERAL",c,o,i,goal,div(goal,global_goal),c[0])
            # Keep the global summary, without repeating the ranked stores.
            grand=table("TOTAL GENERAL",heads_week.copy(),kinds_week.copy(),[([None,"TOTAL"]+summary[2:],"total")],sem=(5,6,7,8,11),ddi=(14,))
            grand.update(lenceria_original=True,calcetas_style=True,center=True,weekly_compact_footer=True,weekly_full_totals=True,omit_pdf=True)
            weekly_header(grand,"TOTAL GENERAL",summary,"META DEL "+shown_period,b)
            grand["weekly_header"]["month"]=shown_period+" · VTA"
            sections.append(grand)
            return [dict(sections[0],title="POSICIONAMIENTO V2 · OL POR SUBCATEGORÍA",sections=sections,note=comparison_note+(" Faltan metas o participaciones del periodo." if goal is None else ""))]
        rows.append((["TOTAL GENERAL","",None,goal,c[1],None,c[0],div(c[0],goal),*stocks(i)],"grand"))
        h=["SUBCAT2","TIENDA","POS","MTA TDA","VTA PZS","% TDA","VTA $","% CUMP","EX","S7","DDI S7"]
        t=table("POSICIONAMIENTO POR SUBCATEGORÍA",h,["t","t","n","$","n","%0","$","%","n","d","d"],rows,merge=True,sem=(7,),ddi=(10,))
        t["center"]=True;t["compliance"]=(7,)
        t["note"]="BASE CENTRAL · "+comparison_note+(" Faltan metas o participaciones del periodo." if goal is None else "")
        progress=[(row[0][6:],row[7]) for row,kind in rows if kind=="total"]
        progress.sort(key=lambda x:(x[1] is None,-(x[1] or 0)))
        t["advance"]={"title":sales_period(d,a,b).upper(),"rows":progress}
        return [t]
    if r in ("ropa_mensual","lenceria_mensual"):
        src=sorted_rows(sources([group_expr(),"subcat"]));c,o,i=combine(src);groups=defaultdict(list)
        for rr in src:groups[rr[0][0]].append(rr)
        rows=[]
        h=["TOP","SECCIÓN / GRUPO RLN","SUBCATEGORÍA",f"MOD {py}",f"MOD {y}","% CREC",f"VENTA PZ {py}",f"VENTA PZ {y}","% CREC PZA",f"VENTA $ {py}",f"VENTA $ {y}","% CREC $",f"UTILIDAD {py}",f"UTILIDAD {y}","% PART."]
        def line(n,g,s,cc,oo,den):
            return [n,g,s,None,None,None,oo[1],cc[1],growth(cc[1],oo[1]) if current_ok else None,oo[0],cc[0],growth(cc[0],oo[0]) if current_ok else None,diff(oo[0],oo[3]),diff(cc[0],cc[3]),div(cc[0],den)]
        for group,items in sorted(groups.items()):
            cc,oo,ii=combine(items)
            for n,(k,cv,ov,iv) in enumerate(sorted_rows(items),1):rows.append((line(n,group if n==1 else "",k[1],cv,ov,cc[0]),""))
            rows.append((line(None,"TOTAL "+group,"",cc,oo,cc[0]),"total"))
        rows.append((line(None,"TOTAL GENERAL","",c,o,c[0]),"grand"))
        first=table("RESUMEN POR SECCIÓN",h,["n","t","t","n","n","%","n","n","%","$","$","%","$","$","%"],rows,sem=(5,8,11),yellow=(12,13))
        src=sorted_rows(sources(["tienda"]));c,o,i=combine(src)
        h=["TOP","TIENDA",f"VENTA PZ {py}",f"VENTA PZ {y}","% VS AÑO ANT.","DIF. PZ",f"VENTA $ {py}",f"VENTA $ {y}","% VS AÑO ANT.","DIF. $",f"VENTA COSTO {py}",f"VENTA COSTO {y}","% VAR",f"UTILIDAD {py}",f"UTILIDAD {y}","% PART."]
        def line(n,g,cc,oo):return [n,g,oo[1],cc[1],growth(cc[1],oo[1]) if current_ok else None,diff(cc[1],oo[1]),oo[0],cc[0],growth(cc[0],oo[0]) if current_ok else None,diff(cc[0],oo[0]),oo[3],cc[3],growth(cc[3],oo[3]) if current_ok else None,diff(oo[0],oo[3]),diff(cc[0],cc[3]),div(cc[0],c[0])]
        rows=[(line(n,k[0],cc,oo),"") for n,(k,cc,oo,ii) in enumerate(src,1)]+[(line(None,"TOTAL",c,o),"grand")]
        second=table("VENTA POR TIENDA",h,["n","t","n","n","%","n","$","$","%","$","$","$","%","$","$","%"],rows,sem=(4,8,12),yellow=(13,14))
        src=sorted(sources(["tienda",group_expr(),"subcat"]),key=lambda rr:rr[0]);c,o,i=combine(src)
        h=["TIENDA","GRUPO RLN","SUBCATEGORÍA",f"$ {py}",f"PZ {py}",f"$ {y}",f"PZ {y}","% $","% PZ"]
        def line(k,cc,oo):return [*k,oo[0],oo[1],cc[0],cc[1],growth(cc[0],oo[0]) if current_ok else None,growth(cc[1],oo[1]) if current_ok else None]
        third=table("DETALLE TIENDA / SUBCATEGORÍA",h,["t","t","t","$","n","$","n","%","%"],[(line(k,cc,oo),"") for k,cc,oo,ii in src]+[(line(("TOTAL GENERAL","",""),c,o),"grand")],sem=(7,8))
        return [first,second,third]
    if r=="proyecciones":
        # Presupuesto mensual exacto y avance acumulado; no inventar factores de cierre.
        import json
        meta=json.loads(db.execute("SELECT json FROM meta").fetchone()[0])
        from reportes_scorecard_automatico import canonical
        from collections import Counter
        family=d["familia"];targets={}
        for period,f,shop,amount,source in meta.get("scorecard",{}).get("metas",[]):
            if f==family:targets[period,canonical(shop)]=amount
        from reportes_disney_grupos import expr as store_group_expr
        shops=sorted_rows(sources(["COALESCE("+store_group_expr()+",tienda)"]));c,o,i=combine(shops)
        aliases=Counter(canonical(k[0]) for k,cc,oo,ii in shops)
        month=a[:7] if a[:7]==b[:7] else None
        h=["TIENDA / CANAL","VENTA AA $","VENTA REAL $","% CREC","PIEZAS","META MENSUAL $","% ALCANCE","PENDIENTE META $","PROYECCIÓN CIERRE $","EX","SUG 7","DDI"]
        def line(name,cc,oo,ii,goal):
            return [name,oo[0],cc[0],growth(cc[0],oo[0]) if current_ok else None,cc[1],goal,div(cc[0],goal) if current_ok and a.endswith("-01") else None,diff(goal,cc[0]) if current_ok and a.endswith("-01") else None,None,*stocks(ii)]
        rows=[(line(k[0],cc,oo,ii,targets.get((month,canonical(k[0]))) if month and aliases[canonical(k[0])]==1 else None),"") for k,cc,oo,ii in shops]
        # El total de compañía no se asigna a canales ni se mezcla con un subtotal de tiendas.
        goals=[r[0][5] for r in rows]
        total_goal=sum(goals) if goals and all(v is not None for v in goals) else None
        rows.append((line("TOTAL ÁMBITO CONSULTADO",c,o,i,total_goal),"grand"))
        if month and targets.get((month,"CIA")) is not None:
            rows.append((["META COMPAÑÍA (REFERENCIA)",None,None,None,None,targets[month,"CIA"],None,None,None,None,None,None],"total"))
        t=table("PROYECCIONES · "+("ROPA" if family=="ROPA" else "OL"),h,["t","$","$","%","n","$","%","$","$","n","d","d"],rows,sem=(3,),ddi=(11,))
        t["note"]="BASE CENTRAL · Avance vs meta del mes. Proyección de cierre pendiente de homologar factores; no es pronóstico oficial."
        detail=t;detail["title"]="POR TIENDA / CANAL"
        if not month:return [detail]
        start=month+"-01";end=f"{month}-{monthrange(y,int(month[5:]))[1]:02d}"
        latest=db.execute("SELECT MAX(fecha) FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(family,start,end)).fetchone()[0]
        actual_end=min(b,latest) if latest else None
        mm=int(month[5:])
        def dates(yr):
            return f"{yr}-{mm:02d}-01",f"{yr}-{mm:02d}-{monthrange(yr,mm)[1]:02d}"
        def covered(yr,day):
            aa,zz=dates(yr);zz=f"{yr}-{mm:02d}-{min(day,monthrange(yr,mm)[1]):02d}"
            return db.execute("SELECT COUNT(DISTINCT fecha) FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(family,aa,zz)).fetchone()[0]==int(zz[-2:])
        day=int(actual_end[-2:]) if actual_end else 0
        keys=[group_expr()]
        def fetch(yr,day):
            aa,zz=dates(yr);zz=f"{yr}-{mm:02d}-{min(day,monthrange(yr,mm)[1]):02d}"
            return sales(aa,zz,keys) if day and covered(yr,day) else {}
        f24=fetch(y-2,31);f25=fetch(y-1,31);a24=fetch(y-2,day);a25=fetch(y-1,day);a26=fetch(y,day);ii=inventory(keys)
        groups=["ROPA DAMA","ROPA CABALLERO","ROPA INFANTIL","LENCERIA"] if family=="ROPA" else sorted({k[0] for data in (f24,f25,a24,a25,a26,ii) for k in data if "NAVIDAD" not in k[0]})
        historic=json.loads(os.environ.get("RC_PROYECCION_DIC_HISTORICO","{}")).get(family,{}) if month=="2026-12" and d.get("tienda","TODAS")=="TODAS" else {}
        if family=="OTROS" and historic:
            groups=["OTRAS LINEAS"]
            def aggregate(data):return {("OTRAS LINEAS",):total(list(data.values()),len(next(iter(data.values()))))} if data else {}
            f24,f25,a24,a25,a26,ii=map(aggregate,(f24,f25,a24,a25,a26,ii))
        def val(data,g):return data.get((g,),(None,))[0]
        from reportes_proyeccion_combinada import combined_forecast,daily_weights,allocate
        # Una consulta diaria por año y ámbito, en lugar de repetir consultas por sección.
        day_rows={}
        loaded={}
        for yr in (y-2,y-1,y):
            aa,zz=dates(yr)
            if yr==y:zz=actual_end or aa
            loaded[yr]={q[0] for q in db.execute("SELECT DISTINCT fecha FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(family,aa,zz))}
            source=sales(aa,zz,["fecha",group_expr()]) if yr!=y or actual_end else {}
            if family=="OTROS" and historic:
                by_date=defaultdict(list)
                for (dt,g),values in source.items():by_date[dt].append(values)
                source={(dt,"OTRAS LINEAS"):total(values,4) for dt,values in by_date.items()}
            day_rows[yr]=source
        def observation(yr,dd,g):
            if dd>monthrange(yr,mm)[1]:return None,None
            dt=f"{yr}-{mm:02d}-{dd:02d}"
            if yr==y and dd>day:return None,None
            row=day_rows[yr].get((dt,g))
            value,pieces=(row[0],row[1]) if row else ((0,0) if dt in loaded[yr] else (None,None))
            hist=historic.get(g,{})
            series=hist.get("daily24" if yr==y-2 else "daily25") if yr!=y else None
            if series is not None and dd<=len(series):value=series[dd-1]
            return value,pieces
        def series(yr,g):return [observation(yr,dd,g)[0] for dd in range(1,monthrange(yr,mm)[1]+1)]
        profiles={}
        total_target=d.get("proyeccion_total_pct")
        manual_variations=d.get("section_variations",{})
        sections={}
        month_days=monthrange(y,mm)[1]
        def projection_stock(v):
            ex,sug,bad=v
            return [ex,sug,ex/sug if ex is not None and sug is not None and sug>0 else None]
        def calc(g):
            v24,v25,old24,old25,real=[val(data,g) for data in (f24,f25,a24,a25,a26)]
            hist=historic.get(g,{})
            if hist:
                v24=hist["total24"];v25=hist["total25"]
                old24=sum(hist["daily24"][:day]) if day else None
                old25=sum(hist["daily25"][:day]) if day else None
            rate=growth(real,old25)
            current,prior,older=series(y,g),series(y-1,g),series(y-2,g)
            proj,factors=combined_forecast(real,old25,v25,old24,v24,day,month_days,current,prior)
            weights=daily_weights(y,mm,day,month_days,older,prior)
            profiles[g]=(weights,factors)
            if proj is not None and day<month_days and proj>real and not allocate(proj-real,weights):
                proj=None
            goal=historic.get(g,{}).get("meta") if historic else None
            if day==month_days and real is not None:proj=real
            # El porcentaje editable corresponde al cierre del mes completo, no a los días pendientes.
            minimum=max(-100,(real/v25-1)*100) if v25 and v25>0 and real is not None else None
            editable=bool(0<day<month_days and minimum is not None and minimum<=1000 and old25 is not None and v25>old25 and any(w is not None and w>0 for w in weights.values()))
            manual=manual_variations.get(g)
            sections[g]=dict(group=g,automatic=growth(proj,v25),manual=manual if editable else None,minimum=minimum,editable=editable)
            if manual is not None and editable:
                if manual<minimum-1e-9:raise ValueError(f"{g}: la proyección no puede ser menor que la venta real acumulada (mínimo {minimum:.2f}%).")
                proj=max(real,v25*(1+manual/100))
            return [g,v24,v25,goal,old24,old25,real,growth(real,old24),rate,growth(real,goal),proj,growth(proj,v25),growth(proj,goal),*projection_stock(ii.get((g,),(None,)*3))]
        heads=["SECCIÓN","Venta 24 Total mes","Venta 25 Total mes","PPTO 26","Venta Día 24","Venta Día 25","Venta Día 26","Var % 24 vs 26","Var % 25 vs 26","Alcance PPTO","Proy","Proy vs 25 %","Proy vs PPTO %","EX","SUG 7","DDI"]
        rows=[(calc(g),"") for g in groups]
        # Un objetivo global fija la venta total del mes vs. el total del año anterior.
        # Conservar los pesos relativos de la venta pendiente que pronostica cada tendencia.
        historical_total=sum(r[2] for r,_ in rows) if rows and all(r[2] is not None for r,_ in rows) else None
        actual_total=sum(r[6] for r,_ in rows) if rows and all(r[6] is not None for r,_ in rows) else None
        d["projection_total_min"]=growth(actual_total,historical_total)*100 if historical_total and actual_total is not None else None
        d["projection_total_editable"]=bool(d["projection_total_min"] is not None and any(v["editable"] for v in sections.values()))
        distributed=set()
        if total_target is not None:
            if historical_total is None or historical_total<=0 or actual_total is None:
                raise ValueError("No hay venta histórica y real completa para ajustar el porcentaje total.")
            target=historical_total*(1+total_target/100)
            movable=[r for r,_ in rows if sections[r[0]]["editable"] and sections[r[0]]["manual"] is None]
            movable_names={r[0] for r in movable}
            fixed=[r for r,_ in rows if r[0] not in movable_names]
            if any(r[10] is None for r in fixed):
                raise ValueError("No hay proyección disponible en todas las secciones para alcanzar el porcentaje total.")
            floor=sum(r[10] for r in fixed)+sum(r[6] for r in movable)
            remaining=target-floor
            if remaining < -0.000001:
                raise ValueError(f"El porcentaje total es menor que la venta real y los ajustes manuales (mínimo {(floor/historical_total-1)*100:.2f}%). Aumenta el objetivo o borra algún ajuste de sección.")
            if not movable:
                if abs(remaining)>0.000001:
                    raise ValueError("No hay secciones automáticas para alcanzar el porcentaje total. Borra un ajuste de sección o cambia el porcentaje total.")
            else:
                remaining=max(0,remaining)
                weights=[max(0,r[10]-r[6]) if r[10] is not None else max(0,r[2]-r[5]) for r in movable]
                if sum(weights)<=0:weights=[max(0,r[2]-r[5]) for r in movable]
                weight_total=sum(weights)
                if weight_total<=0 and remaining>0:
                    raise ValueError("No hay venta histórica pendiente para distribuir el objetivo total.")
                # Asignar el residuo a la última sección con peso positivo para evitar diferencias de redondeo.
                last=max((i for i,w in enumerate(weights) if w>0),default=len(movable)-1)
                allocated=0.0
                for i,(r,weight) in enumerate(zip(movable,weights)):
                    share=remaining*weight/weight_total if weight_total else 0.0
                    if i==last:share=remaining-allocated
                    allocated+=share
                    r[10]=r[6]+share;r[11]=growth(r[10],r[2]);r[12]=growth(r[10],r[3])
                    sections[r[0]]["automatic"]=r[11]
                    distributed.add(r[0])
        d["projection_sections"]=list(sections.values())
        def sumrow(label,rr):
            vals=[None]*16;vals[0]=label
            for j in (1,2,3,4,5,6,10,13,14):
                vals[j]=sum(r[j] for r in rr) if rr and all(r[j] is not None for r in rr) else None
            for j,n,k in ((7,6,4),(8,6,5),(11,10,2),(12,10,3)):vals[j]=growth(vals[n],vals[k])
            vals[9]=growth(vals[6],vals[3]);vals[15]=projection_stock((vals[13],vals[14],None))[2];return vals
        if family=="ROPA" and len(rows)>=4:rows.insert(3,(sumrow("Subtotal Ropa",[r for r,_ in rows[:3]]),"total"))
        if family=="ROPA" and any(r[0]=="LENCERIA" for r,kind in rows if not kind):rows.append((sumrow("Subtotal Lencería",[r for r,kind in rows if not kind and r[0]=="LENCERIA"]),"total"))
        rows.append((sumrow("TOTAL CC",[r for r,kind in rows if not kind]),"grand"))
        d["projection_total_rate"]=rows[-1][0][11]
        from decimal import Decimal
        rate_precision=max(1,min(8,-Decimal(str(total_target)).normalize().as_tuple().exponent)) if total_target is not None else 1
        rate_format="%" if rate_precision==1 else "%"+str(rate_precision)
        summary=table("RESUMEN · PROYECCIONES",heads,["t","$","$","$","$","$","$","%","%","%","$",rate_format,"%","n","n","n"],rows,bands=(("",1),("VENTA ACUMULADA",2),("META",1),("VENTA AL DÍA QUE VAMOS",3),("",3),("PROYECCIÓN",3),("EXISTENCIA",3)),sem=(7,8,9,11,12),ddi=(15,),yellow=(10,))
        summary["note"]="Venta real al corte "+str(actual_end or "sin datos")+"; proyección combinada: 7 días 35%, 14 días 25%, acumulado 20%, participación histórica 2024/25 20%. Los pesos se redistribuyen si falta un factor válido."
        if total_target is not None:
            summary["note"]+=f" Objetivo TOTAL CC {total_target:g}% vs año anterior, distribuido por pronóstico combinado de las secciones."
            if any(section["manual"] is not None for section in d["projection_sections"]):summary["note"]+=" Se respetan ajustes manuales."
        elif any(section["manual"] is not None for section in d["projection_sections"]):
            summary["note"]+=" Proy vs 25 % manual = crecimiento del mes completo."
        summary["note"]+=" — sin fuente histórica o meta homologada."
        low_stock=[r[0] for r,k in rows if not k and r[15] is not None and r[15]<month_days-day]
        if day and day<month_days and low_stock:summary["note"]+=" Alerta: DDI inferior a días pendientes en "+", ".join(low_stock)+"; indicador global, no límite de venta."
        summary["note"]+=" DDI = EX / SUG 7 sin redondear; corte provisional."
        summary["center"]=True;summary["projection_summary"]=True
        daily=[]
        for g in groups:
            rr=[]
            actual=val(a26,g)
            manual=sections[g]["manual"]
            weights,factors=profiles[g]
            projected_total=next(row[10] for row,kind in rows if not kind and row[0]==g)
            projected=allocate(max(0,projected_total-actual),weights) if projected_total is not None and actual is not None and day<month_days else {}
            if projected_total is not None and actual is not None and projected_total>actual and not projected:
                raise ValueError(f"{g}: histórico diario insuficiente para distribuir la proyección.")
            for dd in range(1,month_days+1):
                vals=[]
                for yr in (y-2,y-1,y):
                    dt=f"{yr}-{mm:02d}-{dd:02d}" if dd<=monthrange(yr,mm)[1] else None
                    amount,pieces=observation(yr,dd,g)
                    if yr==y and dd>day:amount=projected.get(dd);pieces=None
                    vals.extend([dt,pieces,amount])
                rr.append((vals,"projection" if dd in projected else ""))
            dt=table("VER DETALLE · "+g,["DÍA","PZAS","VENTA $"]*3,["t","n","$"]*3,rr,[(str(y-2),3),(str(y-1),3),(str(y),3)])
            rate_note=f"crecimiento de cierre manual {manual:g}% vs año anterior" if manual is not None else f"distribución del objetivo total {total_target:g}%" if g in distributed else "pronóstico combinado"
            factor_labels={7:"7 días",14:"14 días","month":"acumulado","history":"histórico"}
            factors_note=", ".join(f"{factor_labels[k]}: {v-1:+.1%}" for k,v in factors.items())
            dt["note"]="Morado: venta proyectada en pesos; "+rate_note+". Distribución diaria por fechas comerciales y día de semana del histórico 2024/25 cuando disponible. "+("Factores de venta pendiente: "+factors_note+". " if factors_note else "")+"Piezas futuras no estimadas; venta real conservada."
            daily.append(dt)
        return [summary,*daily,detail]
    if r=="disney":
        from reportes_disney_grupos import GROUPS,expr
        names=[k for k in GROUPS if d.get("disney_tienda","TODAS") in ("TODAS",k)]
        mundo_codes={"ARC","VAL","PUE SUR","CEN"}
        scope=d.get("disney_scope","gral")
        if scope=="con_mundo": names=[k for k in names if k in mundo_codes]
        elif scope=="sin_mundo": names=[k for k in names if k not in mundo_codes]
        group=expr();family=d["familia"]
        # La cobertura se mide en la fuente general de la misma familia, no en IDs Disney.
        import json
        historic=json.loads(os.environ.get("RC_DISNEY_ROPA_2026_HISTORICO","{}")) if y==2026 and family=="ROPA" else {}
        ol_historic=json.loads(os.environ.get("RC_DISNEY_OL_2026_MAY_OCT","{}")) if y==2026 and family=="OTROS" else {}
        historic_ol_labels=[]
        verified=d.get("disney_ol_cobertura",{})
        verified_days=set(verified.get("v",[]))
        recovered=d.get("disney_ol_recuperacion",{}) if family=="OTROS" else {}
        recovered_labels=[]
        months=[];monthnames="ENE FEB MAR ABR MAY JUN JUL AGO SEP OCT NOV DIC".split()
        for month,mon in enumerate(monthnames,1):
            start=f"{y}-{month:02d}-01";last=f"{y}-{month:02d}-{monthrange(y,month)[1]}"
            days=db.execute("SELECT COUNT(DISTINCT fecha),MAX(fecha) FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(family,start,last)).fetchone()
            count,latest=days;ok=count==monthrange(y,month)[1]
            label=mon+(" *" if count and not ok else "")
            data=sales(start,last,[group]) if count and family!="OTROS" else {}
            if family=="OTROS":
                confirmed=sorted(dt for dt in verified_days if start<=dt<=last)
                count=len(confirmed);latest=confirmed[-1] if confirmed else None;ok=count==monthrange(y,month)[1];label=mon+(" *" if count and not ok else "")
                if confirmed:
                    sql="SELECT "+group+",SUM(pesos),SUM(piezas) FROM v WHERE fecha IN ("+",".join("?" for _ in confirmed)+")"+where+" GROUP BY "+group
                    data={(r[0],):tuple(r[1:]) for r in db.execute(sql,(*confirmed,*args))}
            seed=recovered.get(f"{y}-{month:02d}",{})
            if seed and (not count or count<seed["days"]):
                data={(name,):tuple(seed["stores"][name]) for name in names if name in seed["stores"]}
                count=seed["days"];latest=seed["latest"];ok=count==monthrange(y,month)[1];label=mon+(" *" if not ok else "")
                recovered_labels.append(mon)
            if ol_historic and 5<=month<=10 and not ok:
                offset=2*(month-5)
                data={(name,):tuple(ol_historic[name][offset:offset+2]) for name in names if name in ol_historic}
                count=monthrange(y,month)[1];ok=True;latest=last;label=mon
                historic_ol_labels.append(mon)
            if historic and month<=10:
                data={(name,):tuple(historic[name][2*(month-1):2*month]) for name in names if name in historic}
                count=monthrange(y,month)[1];ok=True;latest=last;label=mon
            months.append((label,data,count,ok,latest))
        # El reporte Disney inicia en mayo según la plantilla autorizada.
        # No incluir enero-abril en columnas, ranking ni acumulado visible.
        min_month=4
        first=next((idx for idx,(_,_,count,_,_) in enumerate(months) if idx>=min_month and count),min_month)
        hidden_months=[mon for mon,*_ in months[:first]]
        months=months[first:]
        inv=inventory([group]) if family!="OTROS" or cut in verified.get("i",[]) else {}
        seed_inv=recovered.get("inventory",{})
        if family=="OTROS" and cut and cut==seed_inv.get("cut") and cut not in verified.get("i",[]):
            inv={(name,):(*seed_inv["stores"][name],0) for name in names if name in seed_inv["stores"]}
        annual={}
        def pair(data,name,count,ok):
            row=data.get((name,))
            return row[:2] if row is not None else (0,0) if ok else (None,None)
        for name in names:
            annual[name]=total([pair(data,name,count,ok) for _,data,count,ok,_ in months],2)
        ordered=sorted(names,key=lambda n:(annual[n][0] is None,-(annual[n][0] or 0),n))
        pairs=len(months)+1
        h=["RANK","TIENDA"]+["VENTA EN $","VENTA PZ"]*pairs+["EX TOTAL","SUG 7","DDI"]
        rows=[]
        for n,name in enumerate(ordered,1):
            vals=[v for _,data,count,ok,_ in months for v in pair(data,name,count,ok)]
            rows.append(([n if annual[name][0] is not None else None,name,*vals,*annual[name],*stocks(inv.get((name,),(None,)*3))],"mundo" if scope=="gral" and name in mundo_codes else ""))
        monthly_tot=[total([pair(data,name,count,ok) for name in names],2) for _,data,count,ok,_ in months]
        allsales=total(list(annual.values()),2)
        allinv=total([inv.get((name,),(None,)*3) for name in names],3)
        rows.append(([None,str(y),*[v for p in monthly_tot for v in p],*allsales,*stocks(allinv)],"grand"))
        # El Excel histórico contiene únicamente totales compañía del año anterior.
        old_seed=json.loads(os.environ.get("RC_DISNEY_2025_COMPARATIVOS","{}")).get(family,{}) if y==2026 and d.get("disney_tienda","TODAS")=="TODAS" and scope=="gral" else {}
        old_pairs=[]
        # Recuperación diaria por grupo, exclusivamente del Excel original DICIEMBRE 25
        # clasificado con Hoja1 columna E. Nunca usar el cierre completo para un mes parcial.
        prior_daily=json.loads(os.environ.get("RC_DISNEY_OL_DICIEMBRE_2025_DIARIO","{}")) if family=="OTROS" and y==2026 else {}
        prior_daily_labels=[]
        for idx,(mon,_,count,ok,latest) in enumerate(months,first+1):
            prev=None
            if count and latest:
                # Comparar las mismas fechas; los meses históricos completos se
                # contrastan con el cierre del Excel original si no hay detalle.
                start=f"{y-1}-{idx:02d}-01"
                last=f"{y-1}-{idx:02d}-{monthrange(y-1,idx)[1] if ok else min(int(latest[-2:]),monthrange(y-1,idx)[1]):02d}"
                current_dates=[r[0] for r in db.execute("SELECT DISTINCT fecha FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(family,f"{y}-{idx:02d}-01",latest))]
                if family=="OTROS":current_dates=[day for day in current_dates if day in verified_days]
                previous_dates=[day[0:0]+str(y-1)+day[4:] for day in current_dates if int(day[-2:])<=monthrange(y-1,idx)[1]]
                actual={r[0] for r in db.execute("SELECT DISTINCT fecha FROM v WHERE familia=? AND fecha BETWEEN ? AND ?",(family,start,last))}
                if family=="OTROS":actual&=verified_days
                # Only compare fully verified equivalent days, never a partial Excel total to a full month.
                if ok and len(actual)==monthrange(y-1,idx)[1]:
                    prior_data=sales(start,last,[group])
                    prev=total([prior_data.get((name,),(0,0))[:2] for name in names],2)
                elif not ok and len(current_dates)==count and len(previous_dates)==count and set(previous_dates)<=actual:
                    sql="SELECT "+group+",SUM(pesos),SUM(piezas) FROM v WHERE fecha IN ("+",".join("?" for _ in previous_dates)+")"+where+" GROUP BY "+group
                    prior_data={(row[0],):tuple(row[1:]) for row in db.execute(sql,(*previous_dates,*args))}
                    prev=total([prior_data.get((name,),(0,0)) for name in names],2)
                elif family=="OTROS" and idx==12 and prior_daily:
                    comparable_dates=[f"{y-1}-{idx:02d}-{day:02d}" for day in range(1,monthrange(y-1,idx)[1]+1)] if ok else previous_dates if len(current_dates)==count and len(previous_dates)==count else []
                    if comparable_dates and all(day in prior_daily and all(name in prior_daily[day] for name in names) for day in comparable_dates):
                        prev=total([prior_daily[day][name] for day in comparable_dates for name in names],2)
                        prior_daily_labels.append(mon)
                elif ok and f"{idx:02d}" in old_seed:prev=tuple(old_seed[f"{idx:02d}"])
            old_pairs.append(prev or (None,None))
        # La falta de un mes no debe ocultar todos los comparativos acumulados.
        matched=[i for i,(now,old) in enumerate(zip(monthly_tot,old_pairs)) if all(v is not None for v in (*now,*old))]
        all_comparable=bool(months) and len(matched)==len(months)
        prior_total=total([old_pairs[i] for i in matched],2)
        current_comparable=total([monthly_tot[i] for i in matched],2)
        def var_pair(now,old):return [f"{growth(v,p):.0%}" if growth(v,p) is not None else None for v,p in zip(now,old)]
        # Tres filas como en el Excel: año actual, año anterior y variación.
        # El año anterior muestra sus meses disponibles; la variación acumulada
        # usa exclusivamente periodos equivalentes para no comparar años incompletos.
        prior_available=total(old_pairs,2)
        rows.append(([None,str(y-1),*[v for p in old_pairs for v in p],*prior_available,None,None,None],"total"))
        rows.append(([None,"% VAR",*[v for now,old in zip(monthly_tot,old_pairs) for v in var_pair(now,old)],*var_pair(current_comparable,prior_total),None,None,None],"variation"))
        bands=[("",2)]+[(mon,2) for mon,*_ in months]+[("VENTA TOTAL",2),("INVENTARIO",3)]
        title="DISNEY · "+("OL" if family=="OTROS" else "ROPA")+f" · {y}"
        full=table(title+" · VENTA MENSUAL",h,["n","t"]+["$","n"]*pairs+["n","d","d"],rows,bands,black=True,ddi=(len(h)-1,))
        partial=", ".join(f"{mon.replace(' *','')} ({count} días hasta {latest})" for mon,_,count,ok,latest in months if count and not ok)
        missing=", ".join(mon for mon,_,count,_,_ in months if not count)
        note_text="REVISIÓN NO OFICIAL · 21 grupos; DAR agrupa Darkstore, OUT outlets, COM comercio y MER marketplaces (COM/MER provisionales). Excluye CEDIS, resguardo y sin tienda. Total = meses disponibles; — sin dato. "+("Sin histórico: "+missing+". " if missing else "")+("* Parcial: "+partial+". " if partial else "")+"Inventario según corte."
        if hidden_months:note_text+=" Meses iniciales ocultos: "+", ".join(hidden_months)+"."
        if family=="OTROS":
            note_text+=" Catálogo OL: Hoja1 columna E."
            if historic_ol_labels:note_text+=" Histórico de hoja DISNEY del Excel original: "+", ".join(historic_ol_labels)+"."
            if recovered_labels:note_text+=" Ventas recuperadas del Excel original: "+", ".join(recovered_labels)+"."
            if prior_daily_labels:note_text+=" Comparativo diciembre 2025: detalle diario del Excel original VENTAS 25 26, mismo corte de 2026."
            if cut==seed_inv.get("cut") and cut not in verified.get("i",[]):note_text+=" Existencias recuperadas del Excel original, corte provisional "+cut+"."
            elif cut not in verified.get("i",[]):note_text+=" Corte sin reclasificar; selecciona el corte recuperado "+str(seed_inv.get("cut","—"))+" o reconvierte el Excel correspondiente."
            note_text+=" — = periodo o corte no disponible; reconvertir Excel original en Administración."
        note_text+=f" Comparativo {y-1}: cierre original o mismas fechas si el mes es parcial. Histórico del Excel sólo para TODAS las tiendas."
        if not all_comparable:
            comparable=", ".join(months[i][0] for i in matched)
            missing_comparison=", ".join(months[i][0] for i in range(len(months)) if i not in matched)
            note_text+=(" % VAR total: sólo meses equivalentes "+comparable+"; cada año muestra el total de sus meses disponibles." if matched else " Sin meses equivalentes para calcular % VAR total.")
            if missing_comparison:note_text+=" Sin comparativo verificable: "+missing_comparison+"."
        full["note"]=note_text;full["center"]=True;full["disney_comparison"]=True
        h=[];kinds=[];bands=[];rankings=[]
        for mon,data,count,ok,_ in months:
            ranks=sorted([(name,pair(data,name,count,ok)) for name in names if pair(data,name,count,ok)[0] is not None],key=lambda p:(-p[1][0],p[0]))
            rankings.append((ranks,ok));h+=["RANK","VAR","TDA","VENTA EN $","VENTA PZ"];kinds+=["n","n","t","$","n"];bands.append((mon,5))
        rows=[]
        for i0 in range(len(names)):
            vals=[]
            for j,(rr,ok) in enumerate(rankings):
                if i0>=len(rr):vals.extend([None]*5);continue
                name,vs=rr[i0];prev_r=next((n for n,(kk,vv) in enumerate(rankings[j-1][0],1) if kk==name),None) if j and ok and rankings[j-1][1] else None
                vals.extend([i0+1,prev_r-i0-1 if prev_r is not None else None,name,*vs])
            rows.append((vals,""))
        rows.append(([v for pair0 in monthly_tot for v in (None,None,"TOTAL",*pair0)],"grand"))
        rank=table(title+" · RANKING MENSUAL",h,kinds,rows,bands,black=True)
        rank["note"]=note_text;rank["center"]=True
        return [full]
    src=sorted_rows(sources(["familia",group_expr()]));c,o,i=combine(src)
    from reportes_ejecutivo_homologacion import stock as executive_inventory
    regrouped,oferta_covered,legacy_offer=executive_inventory(db,cut,d.get("familia","TODAS"),d.get("tienda","TODAS"),where,args)
    seen_groups={k for k,_,_,_ in src}
    src=[(k,cc,oo,regrouped.get(k,(None,)*3)) for k,cc,oo,ii in src if k in regrouped or any(v not in (None,0) for v in (*cc,*oo))]
    for k,ii in regrouped.items():
        if k not in seen_groups:src.append((k,(0,)*4 if current_ok else (None,)*4,(0,)*4 if old_ok else (None,)*4,ii))
    src=sorted_rows(src)
    h=["FAMILIA RLN","GRUPO RLN",f"VENTA $ {py}",f"VENTA $ {y}","% CREC $","PIEZAS","UTILIDAD $","% PART.","EX","SUG7","DDI"]
    def executive_stocks(ii):
        ex,sug,bad=ii
        return [ex,sug,ex/sug if ex is not None and sug is not None and sug>0 else None]
    def line(k,cc,oo,ii):return [*k,oo[0],cc[0],growth(cc[0],oo[0]) if current_ok else None,cc[1],diff(cc[0],cc[3]),div(cc[0],c[0]),*executive_stocks(ii)]
    group_rows=[]
    families=sorted({k[0] for k,_,_,_ in src},key=lambda f:({"ROPA":0,"OTROS":1}.get(f,2),f))
    for fam in families:
        block=[item for item in src if item[0][0]==fam]
        bc,bo,bi=combine(block)
        group_rows.append((line((fam,),bc,bo,bi),"total"))
        group_rows.extend((line(("\u00a0\u00a0"+k[1],),cc,oo,ii),"") for k,cc,oo,ii in block if not (k[0]=="ROPA" and k[1].strip().upper()=="TOONS ROPA"))
    group_rows.append((line(("TOTAL GENERAL",),c,o,i),"grand"))
    groups=table("CENTRO EJECUTIVO · GRUPO RLN",["GRUPO RLN"]+h[2:],["t","$","$","%","n","$","%","n","d","d"],group_rows,sem=(3,),ddi=(9,))
    oferta_missing=any(k[0]=="ROPA" and k[1].strip().upper()=="OFERTA" and ii[0] is None and ii[1] is None for k,cc,oo,ii in src)
    from reportes_disney_grupos import expr as store_group_expr
    src=sorted_rows(sources(["COALESCE("+store_group_expr()+",tienda)"]));c,o,i=combine(src)
    ranking=table("CENTRO EJECUTIVO · TIENDAS",["TIENDA"]+h[2:],["t","$","$","%","n","$","%","n","d","d"],[(line(("",k[0]),cc,oo,ii)[1:],"") for k,cc,oo,ii in src]+[(line(("","TOTAL GENERAL"),c,o,i)[1:],"grand")],sem=(3,),ddi=(9,))
    for t,part in ((groups,6),(ranking,6)):
        t["executive_compact"]=True
        t["executive_part"]=part
        t["note"]="REVISIÓN NO OFICIAL · DDI = EX / SUG 7 cuando el sugerido es positivo; inventario según corte provisional. — = sin dato."
    groups["note"]+=" Inventario OL homologado por grupo y subcategoría; licencias y demás coincidencias ambiguas permanecen en su grupo original. TOONS ROPA oculto."
    if legacy_offer:groups["note"]+=" Corte con Oferta antigua: reconvertir para separar subcategorías afectadas."
    if oferta_covered:groups["note"]+=" OFERTA incluye estatus OFERTA y OUTLET en "+", ".join(sorted(oferta_covered))+"; sin duplicar EX/SUG 7."
    if oferta_missing:groups["note"]+=" OFERTA: sin registros asociados; reconvertir el corte original con Estatus."
    return [groups,ranking]

def sc_number(v):
    try:return float(str(v).replace("%","").replace(",","").replace("$","").strip())
    except (ValueError,TypeError):return None

def sc_rank_color(t,value):
    from statistics import median
    vals=[n for row,kind in t["rows"] if kind=="rank" for v in row[2:-1] if (n:=sc_number(v)) is not None and n>0]
    if not vals:return "#ffffff"
    lo,mid,hi=min(vals),median(vals),max(vals)
    if lo==hi:return "#63be7b"
    if value<=mid:
        first,last=(99,190,123),(255,235,132)
        frac=(value-lo)/(mid-lo) if mid>lo else 0
    else:
        first,last=(255,235,132),(248,105,107)
        frac=(value-mid)/(hi-mid) if hi>mid else 1
    frac=max(0,min(1,frac))
    return "#"+"".join(f"{round(x+(y-x)*frac):02x}" for x,y in zip(first,last))

def scorecard_color(t,j,v,kind):
    if kind in ("gap","innergap"):return "#ffffff"
    if j==0:return "#002060" if v else "#ffffff"
    if j==1:return "#dceaf4"
    if kind=="cluster":return "#002060" if str(v) in ("A","C") else "#5b9bd5" if str(v) in ("B","D","E","F") else "#ffffff"
    val=sc_number(v)
    if val is None:return "#e7e6e6" if kind in ("score","rank") else "#ffffff"
    green,yellow,red="#00b050","#ffc000","#ff0000"
    role=t.get("scorecard_role","gerente")
    if kind=="rank":return sc_rank_color(t,val) if val>0 else "#e7e6e6"
    if kind=="score":
        # Prioridad Excel: amarillo de Gerente hasta 75%, aunque el verde se traslapa desde 70%.
        if role=="gerente":return red if val<=35 else yellow if val<=75 else green
        if role=="supervisor":return red if val<=35 else yellow if val<60 else green
        return red if val<=38 else yellow if val<70 else green
    if kind=="growth":return green if val>0 else red if val<0 else "#ffffff"
    if kind=="budget":
        if role=="ol":return green if val>=1 else red if val<0 else "#ffffff"
        return green if val>=0 else red
    if kind=="ddi_score":return green if val<=90 else yellow if val<121 else red
    if kind=="rotation":return green if val<=10 else yellow if val<15 else red
    if kind=="coverage":return green if val>=100 else yellow if val>=80 else red
    if kind=="supervisor":return green if val>=60 else yellow if val>=40 else red
    if kind=="promo":
        if role=="supervisor":return green if val>=40 else yellow if val>10 else red
        return green if val>=40 else yellow if val>0 else red
    if kind=="zero":return green if val<=30 else yellow if val<50 else red
    if kind=="deliveries":return green if val>=8 else yellow if val>=6 else red
    # Negados y ES no tienen formato condicional completo por tienda.
    # Los colores de Negados se basan en los ejemplos de septiembre, no en ponderaciones.
    if kind=="negados":return green if val<=0.9 else yellow if val<3 else red
    if kind=="es":return green if val>=100 else yellow if val>=90 else red
    return "#ffffff"

def cell_text_color(t,j,v,kind=""):
    if kind=="mundo":return "#ffffff" if j==1 else "#17324d"
    if t.get("disney_comparison") and kind in ("grand","total","variation"):
        return "#ff7777" if kind=="variation" and isinstance(v,str) and v.startswith("-") else "#ffffff"
    if t.get("executive_compact"):
        if isinstance(v,(int,float)) and j in t["sem"]:return "#b91c1c" if v<0 else "#176b39" if v>0 else "#111111"
        return "#111111"
    if t.get("scorecard_excel"):
        bg=scorecard_color(t,j,v,kind)
        if bg in ("#002060","#5b9bd5"):return "#ffffff"
        if kind=="difference" and j>=2:
            val=sc_number(v)
            if val is not None and val<0:return "#ff0000"
        return "#111111"
    if t.get("weekly_header"):return "#ff0000" if j in (5,6,7,8,11) and isinstance(v,(int,float)) and v<0 else "#111111"
    return "#c00000" if t.get("lenceria_original") and j in (5,6,7,8,11) and isinstance(v,(int,float)) and v<0 else "#19365c"

def cell_color(t,j,v,kind):
    if kind=="mundo":return "#5b9bd5" if j==1 else "#d9eaf7"
    if t.get("disney_comparison") and kind in ("grand","total","variation"):return "#19365c"
    if t.get("executive_compact"):
        if isinstance(v,(int,float)) and j in t["ddi"]:return "#a9d18e" if v<=90 else "#ffd966" if v<=120 else "#f4a3a3"
        if kind in ("total","grand"):return "#9dc3e6" if kind=="total" else "#b4c6e7"
        if isinstance(v,(int,float)) and j==t["executive_part"] and v>0:
            f=min(1,v)
            return "#"+"".join(f"{round(255-(255-x)*f):02x}" for x in (124,181,225))
        return "#ffffff"
    if t.get("scorecard_excel"):return scorecard_color(t,j,v,kind)
    if t.get("lenceria_original"):
        if kind=="category":return "#bce4ef"
        if t.get("weekly_full_totals") and kind in ("total","grand"):return "#bce4ef" if kind=="total" else "#9dc3e6"
        if (j==4 and t.get("weekly_header",{}).get("name")!="CALCETAS" and not t.get("calcetas_style") and (not t.get("weekly_full_totals") or t.get("weekly_compact_footer"))) or (kind=="total" and j<12):return "#bce4ef"
        return "#ffffff"
    if kind=="projection" and j>=6:return "#d4a1f4"
    if t.get("projection_summary"):
        if j in (7,8,9,11,12) and isinstance(v,(int,float)):return "#f9cbca" if v<0 else "#c6e6bd"
        if j in (10,11,12) and kind in ("total","grand"):return "#fff2cc"
    if isinstance(v,(int,float)) and j in t.get("compliance",()):return "#ff5353" if v<0.70 else "#ffdf75" if v<1 else "#a9d18e"
    if kind=="variation" and j>=2 and isinstance(v,str) and v.endswith("%"):return "#f9cbca" if v.startswith("-") else "#c6e6bd"
    if kind=="grand":return "#d3dfed"
    if kind=="total":return "#e9dfcc"
    if isinstance(v,(int,float)) and j in t["sem"]:return "#f9cbca" if v<0 else "#c6e6bd"
    if isinstance(v,(int,float)) and j in t["ddi"]:return "#c6e6bd" if v<=90 else "#ffe8a1" if v<=120 else "#f9cbca"
    if j in t["yellow"]:return "#fff2cc"
    return "#ffffff"
def row_spans(t):
    spans={};skip=set()
    if t.get("scorecard_excel"):
        rows=t["rows"];i=0
        while i<len(rows):
            if not rows[i][0][0]:i+=1;continue
            end=i+1
            while end<len(rows) and not rows[end][0][0] and rows[end][1]!="gap":end+=1
            spans[i]=end-i;skip.update(range(i+1,end));i=end
        return spans,skip
    if t["merge"]:
        rows=t["rows"];i=0
        while i<len(rows):
            vals,kind=rows[i]
            if kind or not vals[0]:i+=1;continue
            end=i+1
            while end<len(rows) and not rows[end][1] and not rows[end][0][0]:end+=1
            spans[i]=end-i;skip.update(range(i+1,end));i=end
    return spans,skip
def weekly_header(t,name,summary,period,b):
    t["weekly_header"]=dict(name=name,summary=summary,period=period,month="ENERO FEBRERO MARZO ABRIL MAYO JUNIO JULIO AGOSTO SEPTIEMBRE OCTUBRE NOVIEMBRE DICIEMBRE".split()[int(b[5:7])-1]+" VTA")
    # El Excel original muestra SUG7 y DDI como enteros, sin alterar los cálculos.
    t["k"][13:15]=["n","n"]

def weekly_header_cells(t):
    w=t["weekly_header"]
    if t.get("weekly_compact_footer"):
        # The section replaces the old "META DEL MES" cell; period and inventory
        # share the header line, with all totals aligned beneath the stores.
        name="LENCERÍA" if w["name"]=="LENCERIA" else w["name"]
        name_size=10 if len(name)>16 else 12
        name={"RECIPIENTE PARA BEBIDAS":"RECIPIENTE PARA\nBEBIDAS","ALMACENAMIENTO DE ALIMENTOS":"ALMACENAMIENTO\nDE ALIMENTOS"}.get(name,name)
        return [(26,[(0,2,name,"#bce4ef","#111111",name_size),(2,10,w["month"],"#ffffff","#111111",16),(12,3,"EXISTENCIA","#ffffff","#111111",12)])]
    suffix=len(t["h"])-15
    top=[(0,2,w["name"],"#bce4ef","#111111",14),(2,13+suffix,w["month"],"#ffffff","#111111",16)]
    second=[(0,2,w["period"],"#ffffff","#111111",9)]
    for j in range(2,9):
        v=w["summary"][j]
        second.append((j,1,fmt(v,t["k"][j]),"#ffffff",cell_text_color(t,j,v,"grand"),9))
    second.extend([(9,3,"","#ffffff","#111111",9),(12,3,"EXISTENCIA","#ffffff","#111111",12)])
    if suffix:second.append((15,suffix,"","#ffffff","#111111",8))
    return [(24,top),(30,second)]

def with_store_suffix(t):
    """Presentación solamente: conserva la tienda inicial y repite su clave al extremo derecho."""
    if t.get("store_suffix") or t.get("compact_store_codes") or t.get("scorecard_excel") or t.get("fotos"):return t
    import unicodedata
    from reportes_posicionamiento_metas import STORES
    def norm(s):
        return " ".join(unicodedata.normalize("NFKD",str(s or "")).encode("ascii","ignore").decode().upper().split())
    ix=next((i for i,h in enumerate(t["h"]) if norm(h) in ("TIENDA","TIENDA / CANAL","TIENDA/CANAL","SUCURSAL")),None)
    if ix is None:return t
    aliases={norm(v):k for k,v in STORES.items()}
    aliases.update({norm(k):k for k in STORES})
    aliases.update({"CENTRO":"C.H","OLIVAR":"OLI","MIRAVALLE":"MIR","GUADALAJARA ATEMAJAC":"GUA","ATEMAJAC":"GUA","DARKSTORE":"DAR","DARKSTORE GDL":"DAR","CEN":"CEN","AGU":"AGU","DAR":"DAR","COM":"COM","MER":"MER","OUT":"OUT"})
    def short(value,kind):
        name=norm(value)
        if not name:return ""
        if t.get("disney_comparison") and kind in ("grand","total","variation"):return ""
        if t.get("weekly_header") and kind in ("total","category"):return ""
        if kind=="grand" or name.startswith("TOTAL"):return "TOTAL"
        return aliases.get(name,str(value))
    if t.get("weekly_compact_footer"):
        rows=[([*row[:ix],short(row[ix],kind) if not kind else row[ix],*row[ix+1:]],kind) for row,kind in t["rows"]]
        return dict(t,rows=rows,compact_store_codes=True)
    bands=list(t["bands"])
    if bands:bands.append(("",1))
    return dict(t,h=[*t["h"],"TDA"],k=[*t["k"],"t"],rows=[([*row,short(row[ix],kind)],kind) for row,kind in t["rows"]],bands=bands,store_suffix=True)

def layout(t):
    # Widths computed from all displayed strings, not sampled/truncated.
    from reportlab.pdfbase.pdfmetrics import stringWidth
    widths=[]
    for j,(h,k) in enumerate(zip(t["h"],t["k"])):
        vals=[fmt(row[j],k) for row,_ in t["rows"]]
        if t.get("weekly_header") and 2<=j<=8:vals.append(fmt(t["weekly_header"]["summary"][j],k))
        w=max([stringWidth(h,"Helvetica-Bold",8)+12,22]+[stringWidth(v,"Helvetica",8)+12 for v in vals])
        if t.get("executive_compact"):w=max(30,w-4)
        if t.get("scorecard_excel"):
            w=47 if j==0 else 210 if j==1 else max(74,min(110,w))
        widths.append(w)
    if t.get("weekly_compact_footer") and t.get("calcetas_style"):
        _,cells=weekly_header_cells(t)[0]
        _,_,name,_,_,size=cells[0]
        required=max(stringWidth(line,"Helvetica-Bold",size) for line in name.splitlines())+12
        widths[1]+=max(0,required-sum(widths[:2]))
    return widths
def grouped_sections(t):
    sections=[with_store_suffix(section) for section in t["sections"]]
    widths=[max(values) for values in zip(*(layout(section) for section in sections))]
    return sections,widths

def sales_period(d,a,b):
    months="enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
    start=d.get("ventas_desde");end=d.get("ventas_hasta")
    if not start or not end:return "Sin ventas registradas en el periodo consultado"
    aa,bb=date.fromisoformat(start),date.fromisoformat(end)
    if (aa.year,aa.month)==(bb.year,bb.month):
        label=f"{aa.day} al {bb.day} de {months[bb.month-1]}"
    else:
        label=f"{aa.day} de {months[aa.month-1]} al {bb.day} de {months[bb.month-1]}"
        if aa.year!=bb.year:label=f"{aa.day} de {months[aa.month-1]} de {aa.year} al {bb.day} de {months[bb.month-1]} de {bb.year}"
    days=d.get("ventas_dias")
    if days is not None and days<(bb-aa).days+1:label+=" | faltan días de venta"
    return label
def note(d,a,b,shop,family):
    if d.get("basicos_historico"):return f"Histórico mensual desde mayo de 2026 hasta mes {b[:7]} | {shop} | ROPA | Inventario: {d.get('cut') or 'sin corte disponible'}"
    if d.get("same_day_report"):
        return f"Venta: {sales_period(d,a,b)} | {shop} | {family} | Inventario: {d['cut'] or 'sin corte'} (provisional)"
    return f"Periodo {a} al {b} | {shop} | {family} | Inventario: {d['cut'] or 'sin corte'} (provisional)"+(" | PERIODO INCOMPLETO" if not d["complete"] else "")
NOTE="REVISIÓN NO OFICIAL · Metas, modelos, canales y corte de inventario pendientes de conciliación. — = no disponible."
CSS="""<style>.rc-sheet{background:#fff;border:1px solid #bbcadd;margin:0;padding:4px;min-width:0}.rc-sheet h2{font-size:15px;margin:5px 0;text-align:center}.rc-matrix{border-collapse:separate;border-spacing:0;width:100%;table-layout:fixed;font-size:11px}.rc-matrix thead{position:sticky;top:0;z-index:5;box-shadow:0 1px 0 #19365c}.rc-matrix td,.rc-matrix th{background-clip:padding-box}.rc-matrix td,.rc-matrix th{border:1px solid #aab9cb;padding:3px;text-align:right;white-space:normal;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}.rc-matrix th{position:static;background:#b4c6e7;color:#17345b;text-align:center;font-weight:bold}.rc-matrix .rc-band{background:#19365c;color:white}.rc-matrix .rc-text{text-align:left}.rc-matrix .rc-total{font-weight:bold}.rc-viewport{width:100%;overflow:auto;min-width:0;max-height:70vh;overscroll-behavior:contain;position:relative;isolation:isolate}.rc-full .rc-viewport{max-height:none}.rc-scale{transform:none;transform-origin:top left}.rc-actions{display:flex;flex-wrap:wrap;gap:5px;margin:8px 0}.rc-full{position:fixed!important;inset:0!important;z-index:99999;background:#edf1f7;overflow:auto;padding:5px!important;margin:0!important;width:100vw!important;height:100dvh!important}.rc-fit-note{font-size:11px;color:#526780}.rc-sheet .rc-note{font-size:11px;margin:4px 0;color:#526780}@media(max-width:700px){main{padding:3px!important;max-width:none!important}.rc-sheet{padding:2px}.rc-actions .btn,.rc-actions button{font-size:11px;padding:6px}.rc-matrix{font-size:10px}}@media print{.rc-actions,.rc-fit-note{display:none!important}}</style>"""
SCRIPT="""<script>(function(){
const el=document.getElementById('rc-view');if(!el)return;
const vp=el.querySelector('.rc-viewport'),inner=el.querySelector('.rc-scale'),t=inner.querySelector('table'),fit=document.getElementById('rc-fit'),full=document.getElementById('rc-full');
let mode=0,previous=0;
function size(){
 const natural=Number(t.dataset.width);
 for(const table of inner.querySelectorAll('table'))table.style.width=natural+'px';inner.style.width=natural+'px';inner.style.zoom='1';inner.style.marginLeft='0';inner.style.transform='none';
 const height=inner.getBoundingClientRect().height;
 const available=Math.max(120,el.classList.contains('rc-full')?window.innerHeight-(el.querySelector('.rc-actions').offsetHeight||0)-(el.querySelector('.rc-fit-note').offsetHeight||0)-(el.querySelector('.rc-sheet h2').offsetHeight||0)-[...el.querySelectorAll('.rc-note')].reduce((n,p)=>n+p.offsetHeight,0)-44:Math.floor(window.innerHeight*.68));
 vp.style.height=Math.min(available,Math.ceil(height))+'px';vp.style.overflowY='auto';vp.style.overflowX='auto';
 const w=vp.clientWidth;
 const scale=mode===2?1:Math.min(1,w/natural,mode===1?available/Math.max(1,height):1);
 inner.style.zoom=String(scale);
 inner.style.marginLeft=Math.max(0,(w-natural*scale)/(2*scale))+'px';
 vp.style.height=Math.min(available,Math.ceil(height*scale)+(mode===2?18:2))+'px';
 vp.style.overflowX=mode===2?'auto':'hidden';
 vp.dataset.fitMode=['ancho','hoja','detalle'][mode];
 fit.textContent=['Ver hoja completa','Ampliar / deslizar','Ajustar al ancho'][mode];
}
fit.onclick=()=>{mode=(mode+1)%3;size()};
full.onclick=()=>{const entering=!el.classList.contains('rc-full');if(entering){previous=mode;mode=1}else mode=previous;el.classList.toggle('rc-full',entering);document.body.style.overflow=entering?'hidden':'';full.textContent=entering?'Salir de pantalla completa':'Pantalla completa';size();};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&el.classList.contains('rc-full'))full.click()});
window.addEventListener('resize',size);window.addEventListener('orientationchange',size);size();
})();</script>"""
def advance_html(advance):
    out=['<div style="width:370px;max-width:100%;margin:10px auto 14px"><table style="width:100%;border:2px solid #172c32;border-collapse:collapse;font-size:12px;color:#142c33"><thead><tr><th colspan="2" style="position:static;background:#006568;color:white;text-align:center;padding:4px">',escape(advance["title"]),'</th></tr><tr><th style="position:static;background:#006568;color:white;text-align:center;padding:3px">Subcategoría</th><th style="position:static;background:#dceaf2;text-align:center;width:28%;padding:3px">Alcance</th></tr></thead><tbody>']
    for name,value in advance["rows"]:
        pct=max(0,min(100,(value or 0)*100))
        out.append(f'<tr><td style="background:#dceaf2;text-align:center;white-space:normal;padding:3px;border:0">{escape(name)}</td><td style="background:white;text-align:center;padding:2px;border:0"><div style="position:relative;background:#f7faf7;height:18px;line-height:18px"><span style="position:absolute;inset:0 auto 0 0;width:{pct:.2f}%;background:linear-gradient(90deg,#65bc80,#c6e7c9)"></span><b style="position:relative;color:#142c33">{escape(fmt(value,"%")) if value is None else format(value,".0%")}</b></div></td></tr>')
    return "".join(out)+"</tbody></table></div>"

def advance_png(advance):
    from PIL import Image,ImageDraw,ImageFont
    from pathlib import Path
    import reportlab
    fontdir=Path(reportlab.__file__).parent/"fonts"
    normal=ImageFont.truetype(str(fontdir/"Vera.ttf"),23)
    bold=ImageFont.truetype(str(fontdir/"VeraBd.ttf"),23)
    small=ImageFont.truetype(str(fontdir/"VeraBd.ttf"),21)
    w=760;left=540;rh=46;h=92+rh*len(advance["rows"])
    im=Image.new("RGB",(w,h),"white");dr=ImageDraw.Draw(im)
    dr.rectangle((0,0,w-1,45),fill="#006568")
    dr.text((w/2,23),advance["title"],font=bold,fill="white",anchor="mm")
    dr.rectangle((0,46,left-1,91),fill="#006568");dr.rectangle((left,46,w-1,91),fill="#dceaf2")
    dr.text((left/2,69),"Subcategoría",font=bold,fill="white",anchor="mm");dr.text(((left+w)/2,69),"Alcance",font=bold,fill="#142c33",anchor="mm")
    for j,(name,value) in enumerate(advance["rows"]):
        y=92+j*rh
        dr.rectangle((0,y,left-1,y+rh-1),fill="#dceaf2")
        dr.text((left/2,y+rh/2),name,font=normal,fill="#142c33",anchor="mm")
        pct=max(0,min(1,value or 0))
        if pct:dr.rectangle((left+4,y+5,left+4+int((w-left-8)*pct),y+rh-5),fill="#9bd4a4")
        dr.text(((left+w)/2,y+rh/2),"—" if value is None else format(value,".0%"),font=small,fill="#142c33",anchor="mm")
    dr.rectangle((0,0,w-1,h-1),outline="#172c32",width=3);dr.line((left,46,left,h),fill="#172c32",width=2)
    buf=BytesIO();im.save(buf,format="PNG");return buf.getvalue()

def html(t,tag,links,tabs,projection_inputs=None,projection_form_id=None):
    t=with_store_suffix(t)
    widths=layout(t);natural=ceil(sum(widths)*1.36);spans,skip=row_spans(t)
    if projection_inputs and projection_form_id:
        tabs=f'<button type="submit" form="{escape(projection_form_id,quote=True)}">Aplicar proyección</button>'+tabs
    out=[CSS,'<section id=rc-view><div class=rc-actions>',tabs,links,'<button id=rc-fit type=button>Ver hoja completa</button><button id=rc-full type=button>Pantalla completa</button></div><div class=rc-fit-note>Ajusta al ancho, a la hoja completa o amplía para leer. Gira el móvil para tener más espacio.</div><div class=rc-sheet><h2>',escape(t["title"]),'</h2><p class=rc-note>',escape(tag),'</p>',advance_html(t['advance']) if t.get('advance') else '']
    if t.get("scorecard_excel"):out[0]+="<style>#rc-view .rc-matrix td,#rc-view .rc-matrix th{border:1px solid #666;text-align:center;vertical-align:middle}#rc-view .rc-matrix th{background:#dceaf4}#rc-view .rc-matrix tr.sc-score td{font-size:17px;font-weight:bold}#rc-view .rc-matrix tr.sc-weight td{font-weight:bold}#rc-view .rc-matrix td.sc-block{padding:2px;position:relative;overflow:hidden}#rc-view .rc-matrix .sc-block-label{display:inline-block;writing-mode:vertical-rl;transform:rotate(180deg);white-space:nowrap;font-size:10px;font-weight:bold;line-height:1.15}#rc-view .rc-matrix td.sc-label{text-align:left;padding-left:5px;font-weight:normal;overflow-wrap:normal;word-break:normal}#rc-view .rc-matrix tr.sc-gap td,#rc-view .rc-matrix tr.sc-innergap td{height:8px;padding:0;border-color:#ddd}#rc-view .rc-matrix tr.sc-nombre td{height:34px;overflow-wrap:normal;word-break:normal;font-weight:normal}#rc-view .rc-matrix tr.sc-score td{height:28px}#rc-view .rc-matrix tr.sc-cluster td,#rc-view .rc-matrix tr.sc-nomina td,#rc-view .rc-matrix tr.sc-puesto td{font-size:11px}#rc-view .rc-matrix tr.sc-weight td.sc-label,#rc-view .rc-matrix tr.sc-budget td.sc-label,#rc-view .rc-matrix tr.sc-ddi_score td.sc-label{font-weight:bold}</style>"
    if t.get("projection_summary"):out[0]+="<style>#rc-view .rc-matrix tr.sc-total td{border-top:2px solid #19365c;border-bottom:2px solid #19365c}#rc-view .rc-matrix tr.sc-grand td{border-top:4px double #19365c}#rc-view .rc-projection-input{display:flex;align-items:center;justify-content:flex-end;gap:1px;border:1px dashed #65809c;border-radius:3px;padding:0 2px;background:#ffffff66}#rc-view .rc-projection-input:focus-within{outline:2px solid #1769e8}#rc-view .rc-projection-input input{width:100%;min-width:0;border:0;background:transparent;padding:1px;color:inherit;font:inherit;text-align:right;appearance:textfield;-moz-appearance:textfield}#rc-view .rc-projection-input input:focus{outline:0}#rc-view .rc-projection-input input::placeholder{color:inherit;opacity:1}#rc-view .rc-projection-input input::-webkit-inner-spin-button,#rc-view .rc-projection-input input::-webkit-outer-spin-button{-webkit-appearance:none;margin:0}#rc-view .rc-projection-input input:not(:placeholder-shown){font-weight:bold}</style>"
    if t.get("executive_compact"):out[0]+="<style>#rc-view .rc-matrix{font-size:10px;line-height:1.12}#rc-view .rc-matrix td,#rc-view .rc-matrix th{padding:2px 3px;border:1px solid #a5a5a5;white-space:nowrap;overflow-wrap:normal}#rc-view .rc-matrix th{background:#b4c6e7;color:#111}#rc-view .rc-matrix tr.sc-total td{border-top:2px solid #19365c;border-bottom:1px solid #19365c}#rc-view .rc-matrix tr.sc-grand td{border-top:4px double #19365c}@media(max-width:700px){#rc-view .rc-matrix{font-size:10px}#rc-view .rc-matrix td,#rc-view .rc-matrix th{padding:1px 3px}}</style>"
    if t.get("weekly_header"):out[0]+="<style>#rc-view .rc-matrix td,#rc-view .rc-matrix th{border:1px solid #111;color:#111}#rc-view .rc-matrix thead th{background:#fff;color:#111;white-space:normal;line-height:1.2}#rc-view .rc-matrix .weekly-title{padding:5px 2px;font-weight:bold}#rc-view .rc-matrix .weekly-summary{padding:6px 2px;font-weight:bold}#rc-view .rc-matrix .weekly-footer{text-align:left;font-size:18px;font-weight:bold;padding:4px 5px}</style>"
    if t.get("store_suffix"):out[0]+="<style>#rc-view .rc-matrix td:last-child,#rc-view .rc-matrix thead tr:last-child th:last-child{text-align:center;font-weight:bold;border-left:2px solid #19365c}#rc-view .rc-matrix td:last-child{position:sticky;right:0;z-index:2;background-clip:padding-box}#rc-view .rc-matrix thead th:last-child{position:sticky;right:0;z-index:2;background-clip:padding-box}</style>"
    if projection_inputs:
        out.insert(1,'<p class="muted" style="margin:4px 0">Proyección combinada automática. Edita <strong>Proy vs 25 %</strong> en TOTAL CC o por sección y pulsa Aplicar proyección. El total se reparte según el pronóstico de las secciones no fijadas, respetando los ajustes manuales. Vacío = automático.</p>')
    # The existing toolbar and viewport apply to every table in the report.
    out.append('<div class=rc-viewport><div class=rc-scale>')
    if t.get("sections"):
        sections,widths=grouped_sections(t)
        for j,section in enumerate(sections):
            if j:out.append('<div aria-hidden="true" style="height:18px"></div>')
            out.append(_html_matrix(section,widths,None))
    else:
        out.append(_html_matrix(t,widths,projection_inputs))
    return "".join(out)+'</div></div><p class=rc-note>'+escape(t.get("note",NOTE))+'</p></div></section>'+SCRIPT

def _html_matrix(t,widths,projection_inputs):
    natural=ceil(sum(widths)*1.36);spans,skip=row_spans(t)
    out=[f'<table class="rc-matrix" data-width="{natural}" data-center="{1 if t.get("center") else 0}"><colgroup>']
    for w in widths:out.append(f'<col style="width:{w/sum(widths)*100:.5f}%">')
    out.append('</colgroup><thead>')
    if t.get("weekly_header"):
        for idx,(_,cells) in enumerate(weekly_header_cells(t)):
            out.append('<tr>')
            for j,n,label,bg,color,size in cells:
                cls="weekly-title" if idx==0 else "weekly-summary"
                out.append(f'<th class="{cls}" colspan="{n}" style="background:{bg};color:{color};font-size:{size*1.28:g}px;position:static;white-space:pre-line">{escape(label)}</th>')
            out.append('</tr>')
    if t["bands"]:out.append('<tr>'+''.join(f'<th class=rc-band colspan="{n}">{escape(name)}</th>' for name,n in t["bands"])+'</tr>')
    out.append('<tr>'+''.join('<th'+(' style="background:#111;color:#fff"' if t["black"] else '')+'>'+escape(h)+'</th>' for h in t["h"])+'</tr></thead><tbody>')
    if t.get("fotos"):
        from reportes_scorecard_fotos import html_rows
        out.append(html_rows(t))
    for i,(r,k) in enumerate(t["rows"]):
        if k=="category":
            out.append(f'<tr><td colspan="{len(t["h"])}" style="background:#bce4ef;color:#111;font-weight:bold;text-align:left;padding:7px;border:1px solid #111">{escape(str(r[1]))}</td></tr>')
            continue
        out.append('<tr'+(' class="rc-total sc-'+k+'"' if k else '')+'>')
        for j,(v,f) in enumerate(zip(r,t["k"])):
            if t.get("weekly_compact_footer") and k=="total" and j<2:
                if j==0:out.append('<td colspan="2" style="background:#bce4ef;color:#111;text-align:left;font-weight:bold">TOTAL</td>')
                continue
            if t.get("weekly_header") and not t.get("weekly_full_totals") and k=="total" and j<12:
                if j==0:out.append('<td colspan="12" class="weekly-footer" style="background:#bce4ef;color:#111">TOTAL</td>')
                continue
            if j==0 and i in skip:continue
            span=f' rowspan="{spans[i]}"' if j==0 and i in spans else ''
            border_css="border-color:#666" if t.get("scorecard_excel") else "border-color:#111" if t.get("lenceria_original") else ""
            content=escape(fmt(v,f))
            if projection_inputs and t.get("projection_summary") and (not k or k=="grand") and j==11:
                content=projection_inputs.get(r[0],content)
            cls="rc-text" if f=="t" else ""
            if t.get("scorecard_excel"):
                if j==0 and v:
                    cls+=" sc-block"
                    content='<span class=sc-block-label>'+escape(str(v))+'</span>'
                elif j==1:cls+=" sc-label"
                if k in ("gap","innergap"):content=""
            out.append(f'<td{span} class="{cls}" style="background:{cell_color(t,j,v,k)};color:{cell_text_color(t,j,v,k)};{border_css}">{content}</td>')
        out.append('</tr>')
    return "".join(out)+"</tbody></table>"

def row_heights(t,rh):
    if t.get("weekly_header"):return [22 if kind in ("total","category","grand") else rh for _,kind in t["rows"]]
    if t.get("executive_compact"):return [13 if kind in ("total","grand") else 11 for _,kind in t["rows"]]
    if not t.get("scorecard_excel"):return [rh]*len(t["rows"])
    return [7 if kind in ("gap","innergap") else 28 if kind=="nombre" else 25 if kind=="score" else 22 if kind in ("rotation","coverage","supervisor") or kind=="weight" or (row[0] and kind not in ("growth","budget","ddi_score")) else 16 for row,kind in t["rows"]]

def geometry(t,tag,widths=None,header=True,footer=True):
    from reportlab.pdfbase.pdfmetrics import stringWidth
    widths=widths or layout(t);rw=sum(widths);pad=12;rh=14;head=16;bands=16 if t["bands"] else 0
    w=max(560,rw+2*pad,stringWidth(tag,"Helvetica",8)+2*pad,stringWidth(t.get("note",NOTE),"Helvetica",8)+2*pad)
    h=18+40*header+22*footer+bands+head+(sum(hh for hh,_ in weekly_header_cells(t)) if t.get("weekly_header") else 0)+sum(row_heights(t,rh))+(86 if t.get("scorecard_excel") else 64)*len(t.get("fotos",[]))
    return widths,w,h,pad,rh,head,bands
def render_blocks(t,tag,show_header=True):
    """One report, independent tables with the same columns and a shared title/note."""
    if not t.get("sections"):
        section=with_store_suffix(t)
        return [(section,geometry(section,tag,header=show_header),show_header,True)]
    sections,widths=grouped_sections(t)
    blocks=[]
    for j,section in enumerate(sections):
        first=j==0;last=j==len(sections)-1
        section=dict(section,title=t["title"] if first else section["title"],note=t.get("note",NOTE))
        header=first and show_header
        blocks.append((section,geometry(section,tag,widths,header,last),header,last))
    return blocks

def pdf(t,tag):
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import A4,A3,landscape
    # Exclude only sections marked for the PDF; HTML and PNG continue to use the original report.
    if t.get("sections"):
        t=dict(t,sections=[section for section in t["sections"] if not section.get("omit_pdf")])
    # Compact tables already carry their name and period; do not repeat them in the PDF.
    blocks=render_blocks(t,tag,show_header=not t.get("weekly_compact_footer"))
    w=max(geo[1] for _,geo,_,_ in blocks);h=sum(geo[2] for _,geo,_,_ in blocks)
    candidates=[A4,landscape(A4),A3,landscape(A3)]
    page=next((p for p in candidates if min(p[0]/w,p[1]/h)>=.85),None)
    if page is None:page=(w,h)
    if max(page)>14400:raise ValueError("Detalle demasiado extenso para una hoja legible: filtra por tienda o acorta el periodo.")
    scale=min(page[0]/w,page[1]/h)
    buf=BytesIO();c=canvas.Canvas(buf,pagesize=page,pageCompression=1)
    c.setTitle(t["title"]);c.translate((page[0]-w*scale)/2,page[1]-h*scale);c.scale(scale,scale)
    top=h
    for section,geo,header,footer in blocks:
        top-=geo[2]
        c.saveState();c.translate((w-geo[1])/2,top)
        _draw_pdf(c,section,tag,geo,header,footer)
        c.restoreState()
    c.showPage();c.save();return buf.getvalue()

def _draw_pdf(c,t,tag,geo,header,footer):
    from reportlab.lib.colors import HexColor
    widths,w,h,pad,rh,head,bands=geo
    def rect(x,y,ww,hh,fill,stroke="#aab9cb"):
        c.setFillColor(HexColor(fill));c.setStrokeColor(HexColor("#111111" if t.get("weekly_header") else stroke));c.setLineWidth(.65 if t.get("weekly_header") else .35);c.rect(x,y,ww,hh,fill=1,stroke=1)
    def txt(s,x,y,ww,hh,align="center",font="Helvetica",size=8,color="#19365c"):
        from reportlab.pdfbase.pdfmetrics import stringWidth
        size=min(size,(ww-6)*size/max(stringWidth(s,font,size),1))
        c.setFont(font,size);c.setFillColor(HexColor(color));yy=y+(hh-size)/2+1
        if align=="left":c.drawString(x+3,yy,s)
        elif align=="right":c.drawRightString(x+ww-3,yy,s)
        else:c.drawCentredString(x+ww/2,yy,s)
    rw=sum(widths);x0=(w-rw)/2;top=h-12
    if header:
        rect(12,top-22,w-24,22,"#19365c","#19365c");txt(t["title"],12,top-22,w-24,22,font="Helvetica-Bold",size=11,color="#ffffff")
        txt(tag,12,top-35,w-24,13,align="left");top-=40
    if bands:
        x=x0
        idx=0
        for name,count in t["bands"]:
            ww=sum(widths[idx:idx+count]);rect(x,top-bands,ww,bands,"#19365c");txt(name,x,top-bands,ww,bands,color="#ffffff",font="Helvetica-Bold");x+=ww;idx+=count
        top-=bands
    if t.get("weekly_header"):
        for hh,cells in weekly_header_cells(t):
            for j,n,label,bg,color,size in cells:
                xx=x0+sum(widths[:j]);ww=sum(widths[j:j+n])
                rect(xx,top-hh,ww,hh,bg)
                lines=label.split("\n");line_h=hh/len(lines)
                for i,line in enumerate(lines):txt(line,xx,top-(i+1)*line_h,ww,line_h,font="Helvetica-Bold",size=size,color=color)
            top-=hh
    x=x0
    for ww,name in zip(widths,t["h"]):
        rect(x,top-head,ww,head,"#ffffff" if t.get("weekly_header") else "#111111" if t["black"] else "#b4c6e7");txt(name,x,top-head,ww,head,font="Helvetica-Bold",color="#111111" if t.get("weekly_header") else "#ffffff" if t["black"] else "#19365c");x+=ww
    top-=head
    ph=86 if t.get("scorecard_excel") else 64
    if t.get("fotos"):
        from reportlab.lib.utils import ImageReader
        from PIL import Image
        for role,photos in t["fotos"]:
            x=x0
            for j,(ww,blob) in enumerate(zip(widths,photos)):
                rect(x,top-ph,ww,ph,"#ffffff")
                if blob:
                    with Image.open(BytesIO(blob)) as im:
                        factor=min((ww-6)/im.width,(ph-6)/im.height)
                        iw,ih=im.width*factor,im.height*factor
                        c.drawImage(ImageReader(im),x+(ww-iw)/2,top-ph/2-ih/2,iw,ih)
                elif not (t.get("scorecard_excel") and j==0):txt(role if j==0 else "—" if j==len(photos)-1 else "Sin foto",x,top-ph,ww,ph)
                x+=ww
            top-=ph
    spans,skip=row_spans(t);heights=row_heights(t,rh);offset=0
    for i,(r,kind) in enumerate(t["rows"]):
        if kind=="category":
            hh=heights[i];yy=top-offset-hh
            rect(x0,yy,rw,hh,"#bce4ef");txt(str(r[1]),x0,yy,rw,hh,"left","Helvetica-Bold",size=10,color="#111111")
            offset+=hh;continue
        x=x0
        for j,(v,k,ww) in enumerate(zip(r,t["k"],widths)):
            if t.get("weekly_compact_footer") and kind=="total" and j<2:
                if j==0:
                    hh=heights[i];wide=sum(widths[:2]);yy=top-offset-hh
                    rect(x,yy,wide,hh,"#bce4ef");txt("TOTAL",x,yy,wide,hh,"left","Helvetica-Bold",size=9,color="#111111")
                x+=ww;continue
            if t.get("weekly_header") and not t.get("weekly_full_totals") and kind=="total" and j<12:
                if j==0:
                    hh=heights[i];wide=sum(widths[:12]);yy=top-offset-hh
                    rect(x,yy,wide,hh,"#bce4ef");txt("TOTAL",x,yy,wide,hh,"left","Helvetica-Bold",size=15,color="#111111")
                x+=ww;continue
            if j==0 and i in skip:x+=ww;continue
            hh=sum(heights[i:i+spans.get(i,1)]) if j==0 else heights[i];y0=top-offset-hh
            rect(x,y0,ww,hh,cell_color(t,j,v,kind),"#666666" if t.get("scorecard_excel") else "#111111" if t.get("lenceria_original") else "#aab9cb")
            color=cell_text_color(t,j,v,kind)
            if t.get("scorecard_excel") and j==0 and v:
                c.saveState();c.translate(x+ww/2,y0+hh/2);c.rotate(90)
                txt(fmt(v,k),-hh/2,-ww/2,hh,ww,font="Helvetica-Bold",size=8,color=color);c.restoreState()
            elif t.get("scorecard_excel") and kind=="nombre" and j>=2 and v not in ("—",""):
                from reportlab.lib.utils import simpleSplit
                lines=simpleSplit(str(v),"Helvetica",8,ww-6)
                for line_no,line in enumerate(lines[:3]):txt(line,x,y0+hh/2+(len(lines[:3])-1-2*line_no)*4-4,ww,8,size=8,color=color)
            elif kind not in ("gap","innergap"):
                align=("left" if j==1 else "center") if t.get("scorecard_excel") else "left" if k=="t" else "right"
                txt(fmt(v,k),x,y0,ww,hh,align,"Helvetica-Bold" if kind else "Helvetica",size=12 if kind=="score" and t.get("scorecard_excel") else 8,color=color)
            x+=ww
        offset+=heights[i]
    if t.get("projection_summary") or t.get("executive_compact"):
        c.saveState();c.setStrokeColor(HexColor("#19365c"))
        offset=0
        boundaries={}
        for i,(_,kind) in enumerate(t["rows"]):
            if kind=="total":
                boundaries.setdefault(offset,"single")
                if not t.get("executive_compact"):boundaries.setdefault(offset+heights[i],"single")
            elif kind=="grand":boundaries[offset]="double"
            offset+=heights[i]
        for off,style in boundaries.items():
            yy=top-off
            if style=="double":
                c.setLineWidth(.8);c.line(x0,yy+.9,x0+sum(widths),yy+.9);c.line(x0,yy-.9,x0+sum(widths),yy-.9)
            else:
                c.setLineWidth(1.2);c.line(x0,yy,x0+sum(widths),yy)
        c.restoreState()
    if footer:txt(t.get("note",NOTE),12,5,w-24,15,align="left",size=8)

def png(t,tag):
    if not _PNG_LOCK.acquire(blocking=False):raise ValueError("Hay otro recorte PNG en generación. Intenta nuevamente.")
    try:return advance_png(t["advance"]) if t.get("advance") else _png(t,tag)
    finally:_PNG_LOCK.release()
def _png(t,tag):
    from PIL import Image
    blocks=render_blocks(t,tag)
    w=max(geo[1] for _,geo,_,_ in blocks);h=sum(geo[2] for _,geo,_,_ in blocks)
    # Bound the total report, including every subcategory, not each table separately.
    scale=min(2.5,6000/w,12000/h,(18_000_000/(w*h))**.5)
    if scale<.8:raise ValueError("Recorte demasiado grande para PNG; usa el PDF vectorial o filtra por tienda.")
    if len(blocks)==1:
        section,geo,header,footer=blocks[0]
        im=_draw_png(section,tag,geo,scale,header,footer)
    else:
        im=Image.new("RGB",(ceil(w*scale),sum(ceil(geo[2]*scale) for _,geo,_,_ in blocks)),"white")
        top=0
        for section,geo,header,footer in blocks:
            tile=_draw_png(section,tag,geo,scale,header,footer)
            im.paste(tile,((im.width-tile.width)//2,top));top+=tile.height;tile.close()
    buf=BytesIO();im.save(buf,format="PNG");im.close();return buf.getvalue()

def _draw_png(t,tag,geo,scale,header,footer):
    from PIL import Image,ImageDraw,ImageFont
    widths,w,h,pad,rh,head,bands=geo
    im=Image.new("RGB",(ceil(w*scale),ceil(h*scale)),"white");dr=ImageDraw.Draw(im)
    from pathlib import Path
    import PIL
    from functools import lru_cache
    @lru_cache(maxsize=64)
    def font(size,bold=False):
        # ReportLab ships Vera TrueType fonts; works in slim images.
        import reportlab
        f=Path(reportlab.__file__).parent/"fonts"/("VeraBd.ttf" if bold else "Vera.ttf")
        return ImageFont.truetype(str(f),max(1,round(size*scale)))
    def rect(x,y,ww,hh,fill):
        dr.rectangle((round(x*scale),round(y*scale),round((x+ww)*scale),round((y+hh)*scale)),fill=fill,outline="#111111" if t.get("weekly_header") else "#aab9cb")
    def txt(s,x,y,ww,hh,align="center",bold=False,size=8,color="#19365c"):
        f=font(size,bold)
        if dr.textlength(s,font=f)>(ww-5)*scale:
            f=font(max(1,size*(ww-5)*scale/max(dr.textlength(s,font=f),1)),bold)
        xx=x+3 if align=="left" else x+ww-3 if align=="right" else x+ww/2
        dr.text((xx*scale,(y+hh/2)*scale),s,font=f,fill=color,anchor={"left":"lm","right":"rm","center":"mm"}[align])
    x0=(w-sum(widths))/2;top=12
    if header:
        rect(12,top,w-24,22,"#19365c");txt("PRICE SHOES | "+t["title"],12,top,w-24,22,bold=True,size=11,color="#ffffff");top+=22
        txt(tag,12,top,w-24,13,"left");top+=18
    if bands:
        idx=0;x=x0
        for name,n in t["bands"]:
            ww=sum(widths[idx:idx+n]);rect(x,top,ww,bands,"#19365c");txt(name,x,top,ww,bands,bold=True,color="#ffffff");idx+=n;x+=ww
        top+=bands
    if t.get("weekly_header"):
        for hh,cells in weekly_header_cells(t):
            for j,n,label,bg,color,size in cells:
                xx=x0+sum(widths[:j]);ww=sum(widths[j:j+n])
                rect(xx,top,ww,hh,bg)
                lines=label.split("\n");line_h=hh/len(lines)
                for i,line in enumerate(lines):txt(line,xx,top+i*line_h,ww,line_h,bold=True,size=size,color=color)
            top+=hh
    x=x0
    for ww,name in zip(widths,t["h"]):
        rect(x,top,ww,head,"#ffffff" if t.get("weekly_header") else "#111111" if t["black"] else "#b4c6e7");txt(name,x,top,ww,head,bold=True,color="#111111" if t.get("weekly_header") else "#ffffff" if t["black"] else "#19365c");x+=ww
    top+=head
    ph=86 if t.get("scorecard_excel") else 64
    for role,photos in t.get("fotos",[]):
        x=x0
        for j,(ww,blob) in enumerate(zip(widths,photos)):
            rect(x,top,ww,ph,"#ffffff")
            if blob:
                with Image.open(BytesIO(blob)) as source:
                    photo=source.convert("RGB")
                    photo.thumbnail((max(1,round((ww-6)*scale)),max(1,round((ph-6)*scale))))
                    im.paste(photo,(round((x+ww/2)*scale-photo.width/2),round((top+ph/2)*scale-photo.height/2)))
            elif not (t.get("scorecard_excel") and j==0):txt(role if j==0 else "—" if j==len(photos)-1 else "Sin foto",x,top,ww,ph)
            x+=ww
        top+=ph
    spans,skip=row_spans(t);heights=row_heights(t,rh);offset=0
    for i,(r,kind) in enumerate(t["rows"]):
        if kind=="category":
            hh=heights[i];yy=top+offset
            rect(x0,yy,sum(widths),hh,"#bce4ef");txt(str(r[1]),x0,yy,sum(widths),hh,"left",True,size=10,color="#111111")
            offset+=hh;continue
        x=x0
        for j,(v,k,ww) in enumerate(zip(r,t["k"],widths)):
            if t.get("weekly_compact_footer") and kind=="total" and j<2:
                if j==0:
                    hh=heights[i];wide=sum(widths[:2]);yy=top+offset
                    rect(x,yy,wide,hh,"#bce4ef");txt("TOTAL",x,yy,wide,hh,"left",True,size=9,color="#111111")
                x+=ww;continue
            if t.get("weekly_header") and not t.get("weekly_full_totals") and kind=="total" and j<12:
                if j==0:
                    hh=heights[i];wide=sum(widths[:12]);yy=top+offset
                    rect(x,yy,wide,hh,"#bce4ef");txt("TOTAL",x,yy,wide,hh,"left",True,size=15,color="#111111")
                x+=ww;continue
            if j==0 and i in skip:x+=ww;continue
            hh=sum(heights[i:i+spans.get(i,1)]) if j==0 else heights[i];yy=top+offset
            rect(x,yy,ww,hh,cell_color(t,j,v,kind));color=cell_text_color(t,j,v,kind)
            if t.get("scorecard_excel") and j==0 and v:
                tile=Image.new("RGBA",(max(1,round(hh*scale)),max(1,round(ww*scale))),(0,0,0,0));dd=ImageDraw.Draw(tile);f=font(8,True)
                if dd.textlength(str(v),font=f)>(hh-4)*scale:f=font(max(1,8*(hh-4)*scale/max(dd.textlength(str(v),font=f),1)),True)
                dd.text((tile.width/2,tile.height/2),str(v),font=f,fill=color,anchor="mm");tile=tile.rotate(90,expand=True);im.paste(tile,(round(x*scale),round(yy*scale)),tile)
            elif t.get("scorecard_excel") and kind=="nombre" and j>=2 and v not in ("—",""):
                from reportlab.lib.utils import simpleSplit
                lines=simpleSplit(str(v),"Helvetica",8,ww-6)[:3]
                for line_no,line in enumerate(lines):txt(line,x,yy+hh/2+(line_no-(len(lines)-1)/2)*8-4,ww,8,size=8,color=color)
            elif kind not in ("gap","innergap"):
                align=("left" if j==1 else "center") if t.get("scorecard_excel") else "left" if k=="t" else "right"
                txt(fmt(v,k),x,yy,ww,hh,align,bool(kind),size=12 if kind=="score" and t.get("scorecard_excel") else 8,color=color)
            x+=ww
        offset+=heights[i]
    if t.get("projection_summary") or t.get("executive_compact"):
        offset=0
        boundaries={}
        for i,(_,kind) in enumerate(t["rows"]):
            if kind=="total":
                boundaries.setdefault(offset,"single")
                if not t.get("executive_compact"):boundaries.setdefault(offset+heights[i],"single")
            elif kind=="grand":boundaries[offset]="double"
            offset+=heights[i]
        for off,style in boundaries.items():
            yy=round((top+off)*scale);left=round(x0*scale);right=round((x0+sum(widths))*scale)
            if style=="double":
                gap=max(1,round(.9*scale))
                for yline in (yy-gap,yy+gap):dr.line((left,yline,right,yline),fill="#19365c",width=max(1,round(.8*scale)))
            else:dr.line((left,yy,right,yy),fill="#19365c",width=max(1,round(1.2*scale)))
    if footer:txt(t.get("note",NOTE),12,h-20,w-24,15,"left")
    return im

