"""Centro Operativo V512: same per-store recommendation and totals as web V448.

Read-only presentation. The operation endpoint already selected authorized stores;
this helper never loads, rewrites or invents source records.
"""
from __future__ import annotations

import calendar
import math
from datetime import date, datetime
from zoneinfo import ZoneInfo
import unicodedata


def _norm(value):
    value = unicodedata.normalize("NFD", str(value or ""))
    return " ".join("".join(c for c in value if unicodedata.category(c) != "Mn").lower().split())


def _number(value):
    if value is None or value == "":
        return None
    try:
        value = float(str(value).replace(",", "").replace(" ", "").replace("%", ""))
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def _n(value):
    return _number(value) or 0


def _pick(value, fallback):
    value = _number(value)
    return fallback if value is None else value


def _ratio(value, total):
    return 100 * value / total if total > 0 else 0


def _score(*values):
    return sum(max(0, min(100, v)) for v in values) / 3


def period_workdays(period_type, period_value, start_date0=None, end_date0=None, coverage=None):
    start = None
    days = 1
    try:
        if start_date0 and end_date0:
            start = date.fromisoformat(start_date0)
            days = max(0, (date.fromisoformat(end_date0)-start).days+1)
        elif period_type == "week":
            y, w = period_value.split("-W")
            start = date.fromisocalendar(int(y), int(w), 1)
            days = 7
        elif period_type == "month":
            y, m = map(int, period_value.split("-"))
            start = date(y, m, 1)
            days = calendar.monthrange(y, m)[1]
        elif period_type == "year":
            start = date(int(period_value), 1, 1)
            days = 366 if calendar.isleap(start.year) else 365
        if start and coverage:
            days = max(0, min(days, (date.fromisoformat(coverage)-start).days+1))
    except (TypeError, ValueError):
        pass
    return days-days//7


def build_center_summary(data, period_type, period_value, scope, today=None):
    """Port of unchanged V448 calculations; recommendations gated at 90%."""
    all_stores = [r for r in (data.get("stores") or []) if r.get("store")]
    selected = _norm(scope)
    names = {_norm(x if isinstance(x, str) else x.get("store") or x.get("name")) for x in data.get("project_stores", [])}
    names.discard("")
    if period_type == "month":
        try:
            y, m = map(int, period_value.split("-"))
            end = date(y, m, calendar.monthrange(y, m)[1]).isoformat()
            launches = data.get("project_store_launches") or []
            names = {_norm(r.get("store")) for r in launches if str(r.get("launch_date") or "") <= end}
            names.discard("")
            if not launches:
                names = ({_norm(r["store"]) for r in all_stores} if end >= "2026-11-15" else
                         {"vallejo", "ecatepec", "arco norte", "miravalle", "puebla sur"})
        except (ValueError, TypeError):
            pass
    stores = [r for r in all_stores if (not names or _norm(r["store"]) in names) and (not selected or selected == "compania" or _norm(r["store"]) == selected)]
    goal_rec_total = _n((data.get("metrics") or {}).get("meta_recorridos"))
    store_goal = goal_rec_total / len(all_stores) if all_stores else 0
    routes = {_norm(r.get("store")): r for r in data.get("score_by_store", []) if r.get("store")}
    people = {}
    for r in data.get("productivity", []):
        store, person, pieces = _norm(r.get("store")), _norm(r.get("employee_no") or r.get("name") or r.get("employee_name")), _n(r.get("pieces"))
        if store and person and pieces > 0:
            people.setdefault((store, person), pieces)
    daily_goal = _n((data.get("goals") or {}).get("productividad_diaria"))
    daily_goal = daily_goal if daily_goal > 0 else 784
    coverage = max((str(x) for x in data.get("available_dates", []) if len(str(x)) == 10), default=None)
    workdays = period_workdays(period_type, period_value, data.get("start_date"), data.get("end_date"), coverage)
    period_goal = daily_goal * workdays
    today = today or datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat()
    current_day = period_type == "day" and period_value == today
    rows = []
    for r in stores:
        st = _norm(r["store"])
        total = max(0, _pick(r.get("total_pzs"), _n(r.get("ingresos"))))
        location = max(0, _pick(r.get("total_para_ubicar"), total))
        ac, ub, rec = (_n(r.get(k)) for k in ("acondicionado", "ubicado", "recorridos"))
        pending_ac = max(0, _pick(r.get("pendiente_acondicionar"), total-ac))
        pending_ub = max(0, _pick(r.get("pendiente_ubicar"), location-ub))
        workload = pending_ac+pending_ub if current_day else total+location
        route = routes.get(st, {})
        route_goal = _pick(route.get("recorridos_goal"), store_goal)
        pct_ac = _pick(r.get("pct_acondicionado"), _ratio(ac, total))
        pct_ub = _pick(r.get("pct_ubicado"), _ratio(ub, location))
        pct_rec = _pick(route.get("recorridos_pct"), _ratio(rec, route_goal))
        observed = [pieces for (name, _), pieces in people.items() if name == st] if ac+ub > 0 else []
        collaborators, pieces = len(observed), sum(observed)
        productivity_goal = collaborators*period_goal
        productivity_pct = _ratio(pieces, productivity_goal) if productivity_goal > 0 else None
        required = math.ceil(workload/period_goal) if period_goal > 0 else None
        gap = required-collaborators if required is not None else None
        if required is None or productivity_pct is None or not collaborators:
            additional, diagnosis = (min(0, gap) if gap is not None else None), "Validar plantilla"
        elif productivity_pct < 90:
            additional, diagnosis = min(0, gap), "Baja productividad" if productivity_pct < 80 else "Optimizar productividad"
        else:
            additional, diagnosis = gap, "Evaluar refuerzo" if gap > 0 else "Capacidad suficiente"
        rows.append(dict(store=r["store"], score=_score(pct_ac, pct_ub, pct_rec), collaborators=collaborators,
                         additionalCollaborators=additional, theoreticalGap=gap, requiredCollaborators=required,
                         ingresosPieces=sum(max(0, _n(r.get(k))) for k in ("dev_pzs","muertos","cajas","probador")),
                         pendingUbicar=pending_ub, average=pieces/collaborators if collaborators else None,
                         productivityPct=productivity_pct, acondPieces=ac, ubicadoPieces=ub, recorridosPieces=rec,
                         acond=pct_ac, ubicado=pct_ub, recorridos=pct_rec, staffingDiagnosis=diagnosis,
                         totalPieces=total, locationBase=location, routeGoal=route_goal,
                         productivityPieces=pieces, productivityGoal=productivity_goal))
    rows.sort(key=lambda r: (-r["score"], _norm(r["store"])))
    if not rows:
        return rows, None
    sum_key = lambda k: sum(r[k] for r in rows)
    ac, ub, rec = (sum_key(k) for k in ("acondPieces","ubicadoPieces","recorridosPieces"))
    pa, pu, pr = _ratio(ac,sum_key("totalPieces")),_ratio(ub,sum_key("locationBase")),_ratio(rec,sum_key("routeGoal"))
    n, pieces, target = sum_key("collaborators"),sum_key("productivityPieces"),sum_key("productivityGoal")
    total = dict(store=f"Total ({len(rows)} {'tienda' if len(rows)==1 else 'tiendas'})", score=_score(pa,pu,pr),
                 collaborators=n, additionalCollaborators=(sum(max(0,r["additionalCollaborators"]) for r in rows)
                      if all(r["additionalCollaborators"] is not None for r in rows) else None),
                 ingresosPieces=sum_key("ingresosPieces"),pendingUbicar=sum_key("pendingUbicar"),
                 average=pieces/n if n else None, productivityPct=_ratio(pieces,target) if target>0 else None,
                 acondPieces=ac,ubicadoPieces=ub,recorridosPieces=rec,acond=pa,ubicado=pu,recorridos=pr,
                 staffingDiagnosis=f"{sum(r['staffingDiagnosis']=='Validar plantilla' for r in rows)} por validar")
    return rows, total
