"""V375 · Centro Operativo: tope 100% aplicado ANTES de agregar por tienda.

Conserva registros operativos, cantidad capturada y métricas crudas; sólo
produce un resumen independiente para las cuatro tarjetas y su matriz.
"""
from __future__ import annotations
import math


def _quantity(value):
    try:
        result = float(value or 0)
        return max(0.0, result) if math.isfinite(result) else 0.0
    except (ValueError, TypeError, OverflowError):
        return 0.0


def center_card_metrics(data):
    """Piezas computables = min(piezas registradas en actividad, ingresos de tienda).

    El consolidado suma los topes individuales, NO min(sum(actividad), sum(ingresos)).
    Así el exceso de unas tiendas no compensa el pendiente de otras.
    """
    source = data.get("metrics") or {}
    stores = data.get("stores") or []
    if not isinstance(source, dict):
        source = {}
    if not isinstance(stores, list):
        stores = []
    summary = dict(source)
    if not stores:
        for field in ("acondicionado", "ubicado", "pct_acondicionado",
                      "pct_ubicado", "pendiente_acondicionar", "pendiente_ubicar",
                      "acondicionado_registrado", "ubicado_registrado"):
            summary[field] = 0.0
        return summary

    incoming = location_base = conditioned = located = pending_condition = pending_location = 0.0
    conditioned_recorded = located_recorded = 0.0
    for row in stores:
        if not isinstance(row, dict):
            continue
        amount = _quantity(row.get("total_pzs", row.get("ingresos", 0)))
        actual_ac = _quantity(row.get("acondicionado"))
        actual_ub = _quantity(row.get("ubicado"))
        ac = min(actual_ac, amount)
        to_locate = _quantity(row.get("total_para_ubicar", amount))
        ub = min(actual_ub, to_locate)
        conditioned_recorded += actual_ac
        located_recorded += actual_ub
        incoming += amount
        location_base += to_locate
        conditioned += ac
        located += ub
        pending_condition += max(amount - ac, 0.0)
        pending_location += max(to_locate - ub, 0.0)

    summary["total_pzs"] = incoming
    summary["ingresos"] = incoming
    summary["acondicionado"] = conditioned
    summary["ubicado"] = located
    # Actividad capturada: debe poder cotejarse con la suma de las filas.
    # El avance y pendiente conservan el tope anterior por tienda.
    summary["acondicionado_registrado"] = conditioned_recorded
    summary["ubicado_registrado"] = located_recorded
    summary["pendiente_acondicionar"] = pending_condition
    summary["pendiente_ubicar"] = pending_location
    summary["pct_acondicionado"] = conditioned / incoming * 100.0 if incoming else 0.0
    summary["total_para_ubicar"] = location_base
    summary["pct_ubicado"] = located / location_base * 100.0 if location_base else 0.0
    summary["pct_procesado"] = summary["pct_ubicado"]
    return summary
