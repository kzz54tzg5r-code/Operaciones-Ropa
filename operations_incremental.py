"""Integrar productividad por fecha y tienda, preservando la recuperación."""
from collections import defaultdict,Counter
from datetime import date,datetime,timedelta
from zoneinfo import ZoneInfo
import re

def today():
    return datetime.now(ZoneInfo("America/Mexico_City")).date()

def validate_mode(mode,start,end):
    if mode=="auto" and not start and not end:return mode,"",""
    if mode not in ("dia","periodo","correccion"):raise ValueError("Tipo de actualización inválido")
    try:d1=date.fromisoformat(start);d2=date.fromisoformat(end)
    except (ValueError,TypeError):raise ValueError("Selecciona fechas válidas")
    if d1.isoformat()!=start or d2.isoformat()!=end or d2<d1 or d2>today():raise ValueError("Periodo inválido o futuro")
    if mode=="dia" and d1!=d2:raise ValueError("Selecciona un solo día")
    return mode,start,end

def stage_options(path):
    match=re.fullmatch(r"operations_job_[0-9a-f]+__(dia|periodo|correccion)__(\d{4}-\d{2}-\d{2})__(\d{4}-\d{2}-\d{2})\.xlsx",path.name)
    return validate_mode(*match.groups()) if match else ("auto","","")

def bucket(row,canon):
    return str(row.get("date") or "")[:10],str(canon(row.get("store")) or "").strip()

def signature(row,norm):
    fields=("occurrence","activity_original","activity","area","pieces","start_time","end_time","name","reason","table","recorridos","capture_timestamp")
    return tuple(norm(row.get(k) or "") if k not in ("pieces","recorridos") else float(row.get(k) or 0) for k in fields)

def merge(previous,incoming,canon,norm,mode="auto",start="",end=""):
    validate_mode(mode,start,end)
    if not incoming.get("rows"):raise ValueError("No hay productividad válida")
    if incoming.get("errors"):raise ValueError("Hay errores de lectura; corrige el Excel antes de publicar")
    has_monthly=bool(incoming.get("monthly_sheets"))
    if mode!="auto" and has_monthly:raise ValueError("Usa exclusivamente el Excel de productividad de Binnacle")
    def group(rows):
        out=defaultdict(list)
        for row in rows:
            day,store=bucket(row,canon)
            date.fromisoformat(day)
            if not store:raise ValueError("Registro sin tienda")
            out[day,store].append(row)
        return out
    old=group(previous.get("rows") or [])
    new=group(incoming["rows"])
    if mode!="auto" and any(not start<=day<=end for day,_ in new):raise ValueError("El Excel contiene fechas fuera del periodo elegido")
    if any(day>today().isoformat() for day,_ in new):raise ValueError("El Excel contiene fechas futuras")
    overlap=set(old)&set(new)
    changed={k for k in overlap if Counter(signature(r,norm) for r in old[k])!=Counter(signature(r,norm) for r in new[k])}
    if changed and not (mode=="correccion" or (mode=="auto" and has_monthly)):
        raise ValueError("Hay días/tiendas ya cargados con diferencias: "+", ".join(d+" "+s for d,s in sorted(changed)[:5])+". Selecciona Corregir periodo y exporta el día completo por tienda.")
    if changed and (incoming.get("rejected_rows") or any(incoming.get("missing_columns_by_sheet",{}).values())):raise ValueError("La corrección contiene rechazos o columnas faltantes; no se reemplazarán días incompletos")
    result=dict(incoming)
    result["rows"]=[r for k,rs in old.items() if k not in changed for r in rs]+[r for k,rs in new.items() if k not in old or k in changed for r in rs]
    if not has_monthly:
        for field in ("recovery_fifo","commercial_daily","monthly_sheets","recovery_header_audit","commercial_weeks"):
            if field in previous:result[field]=previous[field]
            elif field in ("recovery_fifo","commercial_daily"):result.pop(field,None)
    else:
        before=previous.get("recovery_fifo") or previous.get("commercial_daily") or []
        after=incoming.get("recovery_fifo") or incoming.get("commercial_daily") or []
        if {bucket(r,canon) for r in before}-{bucket(r,canon) for r in after}:raise ValueError("El Excel integral perdería fechas/tiendas de recuperación. Incluye el histórico completo.")
    result["incremental_productivity"]=True
    for field in ("operational_sheets","sheets_used","sheets_all"):
        result[field]=list(dict.fromkeys((previous.get(field) or [])+(incoming.get(field) or [])))
    recovery=result.get("recovery_fifo") or result.get("commercial_daily") or []
    all_days={k[0] for k in set(old)|set(new)}|{str(r["date"])[:10] for r in recovery if r.get("date")}
    weeks=set()
    for day in all_days:
        iso=date.fromisoformat(day).isocalendar();weeks.add(f"{iso.year}-W{iso.week:02d}")
    result["weeks"]=sorted(weeks);result["months"]=sorted({d[:7] for d in all_days})
    result["meta_index"]={"available_dates":sorted(all_days),"available_weeks":result["weeks"],"available_months":result["months"]}
    for f in ("store","area","activity"):result["meta_index"][{"store":"stores","area":"areas","activity":"activities"}[f]]=sorted({str(r[f]).strip() for r in result["rows"] if r.get(f)})
    actual=sorted({k[0] for k in new})
    expected=[]
    if mode!="auto":
        d=date.fromisoformat(start)
        while d<=date.fromisoformat(end):
            expected.append(d.isoformat());d+=timedelta(days=1)
    result["incremental_last"]={"mode":mode,"from":actual[0],"to":actual[-1],"dates":actual,"added_groups":len(set(new)-set(old)),"corrected_groups":len(changed),"unchanged_groups":len(overlap-changed),"missing_dates":sorted(set(expected)-set(actual)),"total_rows":len(result["rows"])}
    return result

def coverage(data,canon,stores):
    counts=defaultdict(set)
    for r in data.get("rows") or []:
        day,store=bucket(r,canon)
        if day and store:counts[day].add(store)
    latest=max(counts,default="")
    yesterday=today()-timedelta(days=1)
    next_day=date.fromisoformat(latest)+timedelta(days=1) if latest else yesterday
    required=sorted({str(canon(s)) for s in stores if s})
    end=max(yesterday,date.fromisoformat(latest)) if latest else yesterday
    calendar=[]
    for i in range(30,-1,-1):
        d=(end-timedelta(days=i)).isoformat();present=counts.get(d,set())
        calendar.append({"date":d,"stores":sorted(present),"missing":[s for s in required if s not in present]})
    return {"latest_productivity_date":latest,"next_productivity_date":next_day.isoformat(),"suggested_from":min(next_day,yesterday).isoformat(),"suggested_to":yesterday.isoformat(),"coverage":calendar,"expected_stores":required,"last_update":data.get("incremental_last",{})}
