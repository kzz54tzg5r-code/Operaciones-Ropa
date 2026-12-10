"""Periodos vigentes de reportes comerciales, zona horaria Ciudad de México."""
from datetime import datetime,date
from zoneinfo import ZoneInfo

WEEKLY={"lenceria_semanal","calcetas"}
def today():
    return datetime.now(ZoneInfo("America/Mexico_City")).date()
def month():
    return today().strftime("%Y-%m")
def resolve(report,start,end,latest=None,mode=""):
    now=today()
    default=not start and not end
    if default:
        if report=="disney":return f"{now.year}-01-01",f"{now.year}-12-31",""
        mode="semana" if report in WEEKLY else "mes"
        start=now.replace(day=1).isoformat()
        end=now.isoformat()
    elif not start or not end:
        raise ValueError("Selecciona ambas fechas")
    aa,bb=date.fromisoformat(start),date.fromisoformat(end)
    if mode not in ("","rango","mes","semana"):raise ValueError("Tipo de periodo inválido")
    if report=="disney":return start,end,""
    current_month=aa.year==now.year and aa.month==now.month and aa.day==1 and bb>=now
    current_week=mode=="semana" and bb.isocalendar()[:2]==now.isocalendar()[:2]
    if default or (mode=="mes" and current_month) or current_week:
        if current_week:aa=now.replace(day=1)
        bb=min(bb,now)
        if latest:
            last=date.fromisoformat(latest)
            if aa<=last<=bb and (mode!="semana" or last.isocalendar()[:2]==now.isocalendar()[:2]):bb=last
        start,end=aa.isoformat(),bb.isoformat()
    return start,end,mode
