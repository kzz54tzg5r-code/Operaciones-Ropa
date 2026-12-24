"""Pronóstico comercial combinado. No modifica ventas reales ni depende de metas."""
from datetime import date
from math import isfinite

WEIGHTS = ((7, .35), (14, .25), ("month", .20), ("history", .20))

def valid(value):
    return isinstance(value, (int,float)) and isfinite(value)

def window(values,first,last):
    if first<0 or last>len(values) or first>=last:return None
    sample=values[first:last]
    return sum(sample) if all(valid(v) for v in sample) else None

def ratio(a,b):
    return a/b if valid(a) and valid(b) and b>0 else None

def combined_forecast(real,old25,total25,old24,total24,day,month_days,current,prior):
    """Devuelve cierre y factores en multiplicadores de la venta pendiente de 2025.
    Si falta algún factor válido, redistribuye los pesos de los restantes.
    El cierre nunca es inferior a lo realmente vendido.
    """
    if not valid(real) or day<=0:return None,{}
    if day>=month_days:return real,{}
    if not all(valid(v) for v in (old25,total25)) or total25<=0 or total25<old25:return None,{}
    pending=total25-old25
    factors={}
    for length in (7,14):
        if day>=length:
            factor=ratio(window(current,day-length,day),window(prior,day-length,day))
            if factor is not None:factors[length]=max(0.0,factor)
    factor=ratio(real,old25)
    if factor is not None:factors["month"]=max(0.0,factor)
    shares=[v for v in (ratio(old24,total24),ratio(old25,total25)) if v is not None and 0<v<=1]
    if shares and pending>0:
        close=real/(sum(shares)/len(shares))
        factors["history"]=max(0.0,(close-real)/pending)
    weights=sum(w for key,w in WEIGHTS if key in factors)
    if not weights:return None,factors
    multiplier=sum(factors[k]*w for k,w in WEIGHTS if k in factors)/weights
    return real+pending*multiplier,factors

# Fechas comerciales fijas de México: se respeta su fecha, no el día de semana.
SPECIAL={(1,1),(1,6),(2,14),(4,30),(5,10),(12,24),(12,25),(12,31)}
def profile_weight(year,month,day,prior_year,values):
    """Mediana/mezcla sencilla de día calendario y día comparable de la semana.
    Para festivos fijos usa el mismo día. Sin observación real devuelve None.
    """
    wanted=date(year,month,day)
    same=values[day-1] if day<=len(values) and valid(values[day-1]) else None
    if (month,day) in SPECIAL:return max(0,same) if same is not None else None
    candidates=[(abs(i-day),i) for i,v in enumerate(values,1)
                if valid(v) and (month,i) not in SPECIAL and date(prior_year,month,i).weekday()==wanted.weekday()]
    weekday=values[min(candidates)[1]-1] if candidates else None
    parts=[max(0,v) for v in (same,weekday) if v is not None]
    return sum(parts)/len(parts) if parts else None

def daily_weights(year,month,day,month_days,history24,history25):
    """Combinación de perfiles relativos históricos; no se imputan series vacías."""
    profiles=[]
    for yr,series in ((year-2,history24),(year-1,history25)):
        total=window(series,0,len(series))
        if total is not None and total>0:profiles.append((yr,series,total))
    weights={}
    for dd in range(day+1,month_days+1):
        parts=[]
        for yr,series,total in profiles:
            v=profile_weight(year,month,dd,yr,series)
            if v is not None:parts.append(v/total)
        weights[dd]=sum(parts)/len(parts) if parts else None
    return weights

def allocate(remaining,weights):
    """La suma de los días coincide con el cierre, incluyendo el residuo numérico."""
    if not valid(remaining) or remaining<0:return {}
    if not weights:return {}
    if remaining==0:return {d:0.0 for d in weights}
    usable={d:w for d,w in weights.items() if valid(w) and w>0}
    total=sum(usable.values())
    if not total:return {}
    result={d:0.0 for d,w in weights.items() if w is not None}
    last=max(usable)
    allocated=0.0
    for d,w in usable.items():
        if d==last:continue
        result[d]=remaining*w/total;allocated+=result[d]
    result[last]=max(0.0,remaining-allocated)
    return result
