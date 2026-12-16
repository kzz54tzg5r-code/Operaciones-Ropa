"""V272.2 · PDF Centro Operativo fiel a la vista consultada.

Objetivo:
- El PDF de Centro Operativo usa exactamente el mismo alcance/periodo que la vista.
- Replica las cuatro tarjetas (Ingresado/En proceso/En piso/Recorridos),
  el detalle con 15 columnas, las tablas por periodo y el gráfico.
- Elimina del PDF el gráfico heredado "Devolución y recuperación", ya retirado
  de la pantalla por V240.
- Día, semana y mes incluyen la tabla de recuperación por tienda.
- No altera cálculos, datos, filtros, roles, permisos ni exportación Excel.
"""
from __future__ import annotations

import io
import math
from pathlib import Path
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, landscape


def install(m):
    if getattr(m, "_V272_CENTER_PDF_PARITY", False):
        return

    previous_builder = m._build_operations_pdf

    def _num(value):
        try:
            out = float(value or 0)
            return out if math.isfinite(out) else 0.0
        except Exception:
            return 0.0

    def _is_center_report(report: str) -> bool:
        name = str(report or "").strip().lower()
        return (
            "centro ejecutivo" in name
            or "centro operativo" in name
            or "reporte semanal" in name
            or "reporte mensual" in name
            or "operación diaria" in name
            or "operacion diaria" in name
        )

    def _build_center_pdf(data: dict, report: str, scope: str = "Compañía") -> bytes:
        bio = io.BytesIO()
        c = pdfcanvas.Canvas(bio, pagesize=landscape(letter))
        W, H = landscape(letter)

        # Paleta de la interfaz actual.
        NAVY = "#173B73"
        BLUE = "#1769E8"
        BLUE_DARK = "#0B5597"
        PINK = "#EC007C"
        PURPLE = "#7C3AED"
        GREEN = "#10B981"
        GREEN_DARK = "#047857"
        ORANGE = "#F59E0B"
        ORANGE_DARK = "#C2410C"
        BG = "#F3F6FA"
        LINE = "#D8E0EB"
        TEXT = "#173B73"
        MUTED = "#667085"
        PROJECT = "#DDEAFF"  # Retenido para estilos legados, no para marcar tiendas
        M = 24
        y = H - M

        # La impresión refleja el mismo tope de 100% por tienda de las
        # tarjetas web; las filas del detalle conservan captura real.
        from v375_center_card_metrics import center_card_metrics
        # La vista presenta piezas efectivas capturadas en las tarjetas,
        # mientras las franjas de pendiente usan el tope por tienda.
        raw_mt = dict(data.get("metrics") or {})
        mt = dict(data.get("center_card_metrics") or (
            center_card_metrics(data) if data.get("stores") else raw_mt
        ))
        project_stores, recovery = m._operations_export_sections(data)
        report_name = str(report or "").lower()
        fallback_period = ("week" if "semanal" in report_name else
                           "day" if "diaria" in report_name or "día" in report_name else
                           "month" if "mensual" in report_name else "month")
        period_type = str(data.get("period_type") or fallback_period).lower()
        period_value = str(data.get("period_value") or "")
        mode_label = {
            "day": "Día",
            "week": "Semanal",
            "month": "Mensual",
            "year": "Anual",
        }.get(period_type, "Consulta")

        MONTHS = [
            "enero","febrero","marzo","abril","mayo","junio",
            "julio","agosto","septiembre","octubre","noviembre","diciembre"
        ]

        def period_label():
            if period_type == "month":
                try:
                    year, month = period_value.split("-")[:2]
                    return f"{MONTHS[int(month)-1]} {year}"
                except Exception:
                    return period_value or "Histórico"
            from v407_week_display import format_week_label
            return format_week_label(period_value) or "Histórico"

        def n(v):
            return f"{_num(v):,.0f}"

        def pc(v):
            return f"{_num(v):.1f}%"

        def money(v):
            # La unidad 'miles de pesos' está en la cabecera; en cada celda
            # mostrar sólo pesos expresados en miles, redondeados sin decimales.
            amount = _num(v) / 1000.0
            return f"${amount:,.0f}"

        def safe(v):
            if v is None:
                return "—"
            return str(v)

        def fit(text, max_chars):
            s = safe(text)
            return s if len(s) <= max_chars else s[:max(1, max_chars - 1)] + "…"

        def fitted_cell(value, width, base=8, font="Helvetica"):
            s=safe(value)
            size=base
            while size>=6.0 and c.stringWidth(s,font,size)>width-5:
                size-=.35
            if c.stringWidth(s,font,size)<=width-5:
                return s,size
            while s and c.stringWidth(s+"…",font,6.0)>width-5:
                s=s[:-1]
            return s+"…",6.0

        def set_fill(hex_color):
            c.setFillColor(colors.HexColor(hex_color))

        def set_stroke(hex_color):
            c.setStrokeColor(colors.HexColor(hex_color))

        def draw_header_cell(x, width, top_y, header_h, text, font_size=5.0, align="center"):
            """Encabezado compacto: usa 1-2 líneas para aprovechar alto, no ancho."""
            parts = [p.strip() for p in str(text or "").split("\n") if p.strip()]
            if not parts:
                parts = [""]
            c.setFont("Helvetica-Bold", font_size)
            line_gap = font_size + 1.2
            total_h = line_gap * len(parts)
            first_y = top_y - (header_h - total_h)/2 - font_size + 1.2
            for j, part in enumerate(parts):
                yy = first_y - j*line_gap
                if align == "left":
                    c.drawString(x + 3, yy, part)
                else:
                    c.drawCentredString(x + width/2, yy, part)

        def page_header(suffix=""):
            nonlocal y
            set_fill(BG)
            c.rect(0, 0, W, H, fill=1, stroke=0)
            set_fill("#265B98")
            c.roundRect(M, H - 88, W - 2*M, 58, 11, fill=1, stroke=0)

            c.setFillColor(colors.white)
            c.setFont("Helvetica-Bold", 17)
            c.drawString(M + 16, H - 55, "Cambios y Muertos")
            c.setFont("Helvetica", 7.6)
            c.drawString(M + 16, H - 71, "Recuperación, conversión, recolección y seguimiento operativo")

            # V403: letras de Price Shoes en blanco sobre azul sin recuadro.
            try:
                from v403_white_price_logo_pdf import draw_price_white
                draw_price_white(c, W-M-75, H-73, 62, 35)
            except Exception as exc:
                print(f"[PDF] Error logo blanco: {exc}", flush=True)
                c.setFillColor(colors.white)
                c.setFont("Helvetica-Bold", 9)
                c.drawRightString(W-M-15, H-57, "PRICE SHOES")

            c.setFillColor(colors.white)
            c.setFont("Helvetica-Bold", 8.4)
            c.drawRightString(W-M-83, H-53, "Operaciones Ropa")
            c.setFont("Helvetica", 6.8)
            title = f"Centro Operativo · {mode_label}"
            if suffix:
                title += f" · {suffix}"
            c.drawRightString(W-M-83, H-69, title)
            y = H - 102

        def new_page(suffix=""):
            c.showPage()
            page_header(suffix)

        def ensure(height_needed, suffix=""):
            nonlocal y
            if y - height_needed < 24:
                new_page(suffix)

        def section(title, size=12.0):
            nonlocal y
            ensure(18)
            set_fill(TEXT)
            c.setFont("Helvetica-Bold", size)
            c.drawString(M, y, title)
            y -= 18

        def meta_line():
            nonlocal y
            set_fill(MUTED)
            c.setFont("Helvetica", 9.0)
            left = f"Periodo: {period_label()}   ·   Tienda: {scope}"
            c.drawString(M, y, left)
            y -= 15

        def draw_card_icon(index, x, y, tone):
            """Íconos vectoriales equivalentes a la interfaz web.

            Se dibujan en ReportLab, por lo que no necesitan emojis, tipografías
            externas ni imágenes descargadas. (x, y) es la esquina inferior.
            """
            c.saveState()
            try:
                set_stroke(tone)
                c.setLineWidth(1.5)
                c.setLineCap(1)
                c.setLineJoin(1)
                if index == 0:
                    # Ingresado: caja isométrica.
                    p=c.beginPath()
                    p.moveTo(x+1,y+11);p.lineTo(x+9,y+15);p.lineTo(x+17,y+11)
                    p.lineTo(x+17,y+2);p.lineTo(x+9,y-2);p.lineTo(x+1,y+2)
                    p.close()
                    c.drawPath(p,stroke=1,fill=0)
                    c.line(x+1,y+11,x+9,y+7)
                    c.line(x+9,y+7,x+17,y+11)
                    c.line(x+9,y+7,x+9,y-2)
                elif index == 1:
                    # En proceso: círculos concéntricos.
                    c.circle(x+9,y+7,8,stroke=1,fill=0)
                    c.circle(x+9,y+7,3.4,stroke=1,fill=0)
                elif index == 2:
                    # En piso: fachada y exhibidor.
                    p=c.beginPath()
                    p.moveTo(x+1,y+10);p.lineTo(x+3,y+15);p.lineTo(x+15,y+15)
                    p.lineTo(x+17,y+10);p.close()
                    c.drawPath(p,stroke=1,fill=0)
                    c.line(x+2,y+10,x+16,y+10)
                    c.rect(x+3,y-1,12,11,stroke=1,fill=0)
                    c.rect(x+7,y-1,4,7,stroke=1,fill=0)
                else:
                    # Recorridos: barras verticales con línea de base.
                    c.line(x+1,y-1,x+17,y-1)
                    c.line(x+4,y,x+4,y+9)
                    c.line(x+9,y,x+9,y+15)
                    c.line(x+14,y,x+14,y+6)
            finally:
                c.restoreState()

        def card_row(items):
            """V406: misma jerarquía visual del Centro en web; posiciones sin choques."""
            nonlocal y
            gap = 8
            card_w = (W - 2*M - 3*gap) / 4
            card_h = 128
            ensure(card_h + 12)
            for idx, (label, desc, metric, val, percentage, pending, tone) in enumerate(items):
                x = M + idx*(card_w + gap)
                yy = y - card_h

                # Marco, acento, títulos. Descripciones ajustadas a ancho real.
                set_fill("#FFFFFF")
                set_stroke(LINE)
                c.roundRect(x, yy, card_w, card_h, 8, fill=1, stroke=1)
                set_fill(tone)
                c.roundRect(x, yy + card_h - 3.5, card_w, 3.5, 1.5, fill=1, stroke=0)
                # Mismo icono y color que el encabezado de cada tarjeta web.
                # Separado del texto para que nunca se encime al exportar.
                draw_card_icon(idx, x + 12, yy + 104, tone)
                set_fill(TEXT)
                c.setFont("Helvetica-Bold", 11.5)
                c.drawString(x + 35, yy + 109, label)
                set_fill(MUTED)
                desc_text,desc_size=fitted_cell(desc,card_w-22,7.8,"Helvetica")
                c.setFont("Helvetica",desc_size)
                c.drawString(x + 11, yy + 95, desc_text)

                # Misma área clara para el KPI que utiliza la aplicación.
                set_fill("#F2F7FE")
                c.roundRect(x + 8, yy + 49, card_w - 16, 44, 6, fill=1, stroke=0)
                set_fill(TEXT)
                c.setFont("Helvetica-Bold", 8.4)
                c.drawString(x + 15, yy + 78, metric)
                number,number_size=fitted_cell(val,card_w-31,19.8,"Helvetica-Bold")
                set_fill(TEXT if idx == 0 else tone)
                c.setFont("Helvetica-Bold",number_size)
                c.drawString(x + 15, yy + 56, number)

                # Porcentaje y barra, nunca dentro del KPI claro.
                if percentage:
                    set_fill(TEXT)
                    c.setFont("Helvetica-Bold", 9.6)
                    c.drawString(x + 13, yy + 35, percentage)
                    perc_width=c.stringWidth(percentage,"Helvetica-Bold",9.6)
                    set_fill(MUTED)
                    c.setFont("Helvetica", 7.2)
                    c.drawString(x + 18 + perc_width, yy + 35, "avance / meta")
                    set_fill("#E3EAF3")
                    c.roundRect(x + 12, yy + 25, card_w - 24, 5, 2, fill=1, stroke=0)
                    try:
                        fraction = max(0.0,min(100.0,float(percentage.replace("%",""))))/100.0
                    except (ValueError,TypeError):
                        fraction = 0.0
                    if fraction:
                        set_fill(tone)
                        c.roundRect(x + 12, yy + 25, (card_w - 24)*fraction, 5, 2, fill=1, stroke=0)
                if pending:
                    # Franja amarilla independiente, igual que la vista.
                    set_fill("#FFF0D7")
                    c.roundRect(x + 9, yy + 5, card_w - 18, 16, 4, fill=1, stroke=0)
                    set_fill(ORANGE_DARK)
                    text,size=fitted_cell(pending,card_w-27,8.1,"Helvetica-Bold")
                    c.setFont("Helvetica-Bold",size)
                    c.drawString(x + 14, yy + 10, text)
            y -= card_h + 11

        def draw_summary_matrix(show_opening=False):
            nonlocal y
            dev = _num(mt.get("dev_pzs"))
            muertos = _num(mt.get("muertos"))
            probador = _num(mt.get("probador"))
            cajas = _num(mt.get("cajas"))
            pending_prev = _num(mt.get("pendiente_anterior"))
            total_pzs = _num(mt.get("total_pzs") if mt.get("total_pzs") is not None else mt.get("ingresos"))
            acond = _num(mt.get("acondicionado"))
            ubicado = _num(mt.get("ubicado"))
            recorridos = _num(mt.get("recorridos"))
            meta_rec = _num(mt.get("meta_recorridos"))
            pct_rec = _num(mt.get("pct_recorridos")) if mt.get("pct_recorridos") is not None else (recorridos/meta_rec*100 if meta_rec else 0)
            pct_ac = _num(mt.get("pct_acondicionado")) if mt.get("pct_acondicionado") is not None else (acond/total_pzs*100 if total_pzs else 0)
            pct_ub = _num(mt.get("pct_ubicado")) if mt.get("pct_ubicado") is not None else (ubicado/total_pzs*100 if total_pzs else 0)
            pend_ac = _num(mt.get("pendiente_acondicionar")) if mt.get("pendiente_acondicionar") is not None else max(total_pzs-acond, 0)
            pend_ub = _num(mt.get("pendiente_ubicar")) if mt.get("pendiente_ubicar") is not None else max(total_pzs-ubicado, 0)
            total_op = dev + muertos + probador + cajas + (pending_prev if show_opening else 0)
            total_pending = pend_ac + pend_ub

            headers = ["Cat.", "Indicador", "Valor /\nPzs", "%", "Meta", "Total"]
            fracs = [.14, .27, .18, .10, .11, .20]
            total_w = W - 2*M
            xs = [M]
            acc = M
            for frac in fracs[:-1]:
                acc += total_w * frac
                xs.append(acc)

            groups = [
                {
                    "name": "OPERACIÓN\n(RECOLECCIÓN)",
                    "fill": "#ECFDF5",
                    "tone": GREEN_DARK,
                    "accent": "#35D17D",
                    "rows": [
                        ("DEV PZS", n(dev), "—", "—", n(dev), ""),
                        ("MUERTOS", n(muertos), "—", "—", n(muertos), ""),
                        ("PROBADOR", n(probador), "—", "—", n(probador), ""),
                        ("CAJAS", n(cajas), "—", "—", n(cajas), ""),
                    ] + ([
                        ("PENDIENTE ANTERIOR", n(pending_prev), "—", "—", n(pending_prev), "")
                    ] if show_opening else []) + [
                        ("TOTAL OPERACIÓN", n(total_op), "—", "—", n(total_op), "total_op"),
                    ],
                },
                {
                    "name": "PENDIENTES",
                    "fill": "#FFF2E8",
                    "tone": ORANGE_DARK,
                    "accent": "#FF8A1F",
                    "rows": [
                        ("PENDIENTE DE ACONDICIONAR", n(pend_ac), "—", "—", n(pend_ac), ""),
                        ("PENDIENTE DE UBICAR", n(pend_ub), "—", "—", n(pend_ub), ""),
                        ("TOTAL PENDIENTES", n(total_pending), "—", "—", n(total_pending), "total_pending"),
                    ],
                },
                {
                    "name": "",
                    "fill": "#EAF3FF",
                    "tone": "#0D4B91",
                    "accent": "#4097F5",
                    "rows": [
                        ("TOTAL GENERAL · TOTAL PZS", n(total_pzs), "—", "—", n(total_pzs), "general"),
                    ],
                },
                {
                    "name": "AVANCE %",
                    "fill": "#F3EAFF",
                    "tone": PURPLE,
                    "accent": "#8B5CF6",
                    "rows": [
                        ("RECORRIDOS REALIZADOS", n(recorridos), pc(pct_rec), n(meta_rec), "—", ""),
                        ("% ACONDICIONADO", f"{pc(pct_ac)}  {n(acond)} pzs", pc(pct_ac), "—", "—", ""),
                        ("% UBICADO", f"{pc(pct_ub)}  {n(ubicado)} pzs", pc(pct_ub), "—", "—", ""),
                    ],
                },
            ]

            row_h = 13.2
            head_h = 22
            total_rows = sum(len(g["rows"]) for g in groups)
            needed = head_h + total_rows*row_h + 8
            ensure(needed, "Resumen")

            # Header.
            set_fill(BLUE_DARK)
            c.roundRect(M, y-head_h+2, total_w, head_h, 5, fill=1, stroke=0)
            c.setFillColor(colors.white)
            for i, h in enumerate(headers):
                draw_header_cell(
                    xs[i],
                    total_w*fracs[i],
                    y,
                    head_h,
                    h,
                    font_size=5.7,
                    align="left" if i < 2 else "center",
                )
            y -= head_h

            for group in groups:
                gh = len(group["rows"]) * row_h
                cat_x = xs[0]
                cat_w = total_w*fracs[0]
                cat_y = y - gh + 2
                if group["name"]:
                    set_fill(group["fill"])
                    c.roundRect(cat_x, cat_y, cat_w, gh, 6, fill=1, stroke=0)
                    set_fill(group["accent"])
                    c.roundRect(cat_x, cat_y, 5, gh, 2, fill=1, stroke=0)
                    set_fill(group["tone"])
                    parts = group["name"].split("\n")
                    c.setFont("Helvetica-Bold", 7.5)
                    base = cat_y + gh/2 + (5 if len(parts)>1 else 0)
                    for j, part in enumerate(parts):
                        c.drawCentredString(cat_x + cat_w/2 + 2, base - j*9, part)

                for ridx, row in enumerate(group["rows"]):
                    label, value, pctv, meta, totalv, cls = row
                    yy = y - row_h + 2
                    if cls == "total_op":
                        set_fill("#E9FAF3")
                    elif cls == "total_pending":
                        set_fill("#FFF0DF")
                    elif cls == "general":
                        set_fill("#DCEBFF")
                    else:
                        set_fill(colors.white.hexval() if hasattr(colors.white, "hexval") else "#FFFFFF")
                    c.rect(xs[1], yy, total_w*(1-fracs[0]), row_h, fill=1, stroke=0)
                    set_stroke("#DBE6F2")
                    c.line(xs[1], yy, M+total_w, yy)

                    vals = [label, value, pctv, meta, totalv]
                    for j, val in enumerate(vals, start=1):
                        set_fill(TEXT if cls not in ("total_op","total_pending","general") else group["tone"])
                        c.setFont("Helvetica-Bold" if (j == 1 or cls) else "Helvetica", 5.8 if j != 1 else 6.0)
                        col_w = total_w*fracs[j]
                        if j >= 2:
                            c.drawCentredString(xs[j] + col_w/2, yy + 4.1, fit(val, 24))
                        else:
                            c.drawString(xs[j] + 5, yy + 4.1, fit(val, 31))
                    y -= row_h
            y -= 7

        def draw_store_indicators_table():
            """V452: sustituir Recuperación por tienda por el resumen aprobado.

            Igual que en Centro Operativo, el conteo se hace por colaborador
            único con piezas positivas, separando tiendas con captura digital
            de registros del reporte operativo para no duplicar la producción.
            """
            nonlocal y
            import unicodedata
            from collections import defaultdict

            def key(value):
                text = unicodedata.normalize("NFKD", str(value or ""))
                return " ".join(text.encode("ascii","ignore").decode().casefold().split())

            # El reporte ya aplicó los permisos y filtros de tienda y periodo.
            current_stores = list(project_stores or [])
            if not current_stores:
                return
            allowed = {key(r.get("store")) for r in current_stores}
            people = {}
            # La meta diaria se toma de la configuración activa del proyecto;
            # para periodos largos se suma por colaborador-día.
            try:
                daily_goal = _num(m.get_goals().get("productividad_diaria")) or 784.0
            except Exception:
                daily_goal = 784.0

            for item in (data.get("productivity") or []):
                if not isinstance(item, dict):
                    continue
                st = key(item.get("store"))
                nm = key(item.get("employee_no") or item.get("name") or item.get("employee_name"))
                pieces = _num(item.get("pieces"))
                if st not in allowed or not nm or pieces <= 0:
                    continue
                # La respuesta operativa ya contiene un registro consolidado
                # por colaborador y tienda.
                days = max(1,int(_num(item.get("days"))))
                target = _num(item.get("target")) or daily_goal*days
                people[(st,nm)] = {
                    "store":st, "pieces":pieces, "days":days,
                    "target":target, "origin":"operativo"
                }

            # Aplicar el mismo criterio que la tabla web V448: si una tienda
            # tiene capturas digitales, reemplazar la fuente operativa de esa
            # tienda en vez de sumar ambas fuentes.
            try:
                from v400_missing_productivity_center_pdf import bounds
                start, end = bounds(period_type, period_value)
                with m.db() as con:
                    names = [r.get("store") for r in current_stores if r.get("store")]
                    marks = ",".join("?" for _ in names)
                    captures = con.execute(
                        "SELECT store,employee_no,employee_name,date,pieces,muertos,cajas,probador "
                        "FROM cm_productivity_capture "
                        "WHERE status='finished' AND date>=? AND date<=? "
                        f"AND store IN ({marks})",
                        (start.isoformat(),end.isoformat(),*names)
                    ).fetchall() if names else []
                digital = {}
                for entry in captures:
                    entry = dict(entry)
                    st = key(entry.get("store"))
                    nm = key(entry.get("employee_no") or entry.get("employee_name"))
                    if st not in allowed or not nm:
                        continue
                    pieces = _num(entry.get("pieces"))
                    if pieces <= 0:
                        pieces = sum(_num(entry.get(t)) for t in ("muertos","cajas","probador"))
                    if pieces <= 0:
                        continue
                    pk = (st,nm)
                    d = digital.setdefault(pk,{"pieces":0.0,"dates":set()})
                    d["pieces"] += pieces
                    if entry.get("date"):
                        d["dates"].add(str(entry["date"])[:10])
                digital_stores = {st for st,_ in digital}
                for pk in list(people):
                    if pk[0] in digital_stores:
                        del people[pk]
                for (st,nm),item in digital.items():
                    days = max(1,len(item["dates"]))
                    people[(st,nm)] = {
                        "store":st, "pieces":item["pieces"],"days":days,
                        "target":daily_goal*days,"origin":"digital"
                    }
            except Exception as exc:
                # No bloquear una descarga PDF porque el origen digital
                # todavía no esté creado o se esté actualizando.
                print("[V452-PDF] Productividad digital no disponible: "
                      f"{type(exc).__name__}: {exc}", flush=True)

            totals = defaultdict(lambda: {"people":0,"pieces":0.0,"target":0.0})
            for person in people.values():
                st = person["store"]
                totals[st]["people"] += 1
                totals[st]["pieces"] += person["pieces"]
                totals[st]["target"] += person["target"]

            route_lookup = {
                key(item.get("store")): _num(item.get("recorridos_pct"))
                for item in (data.get("score_by_store") or [])
                if isinstance(item,dict) and item.get("store")
            }
            all_stores = [item for item in (data.get("stores") or []) if isinstance(item,dict)]
            total_target = _num((data.get("metrics") or {}).get("meta_recorridos"))
            route_target = total_target/len(all_stores) if all_stores else 0.0

            result_rows = []
            for item in current_stores:
                st = key(item.get("store"))
                total = _num(item.get("total_pzs") if item.get("total_pzs") is not None
                             else item.get("ingresos"))
                ac = (_num(item.get("pct_acondicionado"))
                      if item.get("pct_acondicionado") is not None
                      else (100*_num(item.get("acondicionado"))/total if total else 0.0))
                ub = (_num(item.get("pct_ubicado"))
                      if item.get("pct_ubicado") is not None
                      else (100*_num(item.get("ubicado"))/total if total else 0.0))
                route = route_lookup.get(
                    st, 100*_num(item.get("recorridos"))/route_target if route_target else 0.0
                )
                score = sum(min(100.0,max(0.0,z)) for z in (ac,ub,route))/3.0
                prod = totals[st]
                count = prod["people"]
                average = prod["pieces"]/count if count else None
                pct_productivity = (100.0*prod["pieces"]/prod["target"]
                                    if prod["target"] > 0 else None)
                result_rows.append(
                    (str(item.get("store") or ""),count,average,pct_productivity,
                     ac,ub,route,score)
                )

            # Mantener ranking por Score, igual que en el resumen de pantalla.
            result_rows.sort(key=lambda r: (-r[7],key(r[0])))
            headers = [
                "#","Tienda","Score %","Colabs. con\nproductividad",
                "Pzas prom.\nx Colaborador","% Productividad\nvs Meta",
                "% Acond.","% Ubicado","% Recorridos"
            ]
            fracs = [.045,.155,.11,.115,.12,.12,.11,.115,.11]
            total_w = W - 2*M
            widths = [total_w*f for f in fracs]
            xs=[M]
            for width in widths[:-1]:
                xs.append(xs[-1]+width)
            head_h=30.0
            row_h=14.0

            def colors_for_percent(number):
                if number >= 80:
                    return "#D9F4E8","#007348"
                if number >= 60:
                    return "#FFF0D5","#925700"
                return "#FFE0E5","#B9192D"

            def head():
                nonlocal y
                set_fill(BLUE_DARK)
                c.roundRect(M,y-head_h+2,total_w,head_h,4,fill=1,stroke=0)
                c.setFillColor(colors.white)
                for i, label in enumerate(headers):
                    draw_header_cell(xs[i],widths[i],y,head_h,label,
                                     font_size=6.8,
                                     align="left" if i == 1 else "center")
                y -= head_h

            # Mantener el encabezado unido a las primeras filas. Nunca dejar
            # un título huérfano ni crear una página por una tabla vacía.
            ensure(18 + 18 + head_h + min(2,len(result_rows))*row_h + 5,
                   "Resumen por tiendas")
            section("Resumen por tiendas · indicadores %",size=14)
            set_fill(MUTED)
            c.setFont("Helvetica",7.5)
            c.drawString(M,y,"Colaboradores con captura, productividad promedio y porcentajes del periodo")
            y -= 17
            head()
            for idx,(store,count,average,prod_pct,ac,ub,route,score) in enumerate(result_rows,1):
                if y-row_h < 25:
                    new_page("Resumen por tiendas")
                    head()
                set_fill("#FFFFFF" if idx%2 else "#EAF2FC")
                c.rect(M,y-row_h+2,total_w,row_h,fill=1,stroke=0)
                values = [
                    f"#{idx}",store,pc(score),str(count),
                    n(average) if average is not None else "—",
                    pc(prod_pct) if prod_pct is not None else "—",
                    pc(ac),pc(ub),pc(route)
                ]
                for col,val in enumerate(values):
                    if col in (3,4):
                        bg,fg="#DEEBFF",TEXT
                    elif col == 2:
                        bg,fg=colors_for_percent(score)
                    elif col == 5:
                        if prod_pct is None:
                            bg,fg="#EEF1F5",MUTED
                        elif prod_pct >= 100:
                            bg,fg="#D9F4E8","#007348"
                        elif prod_pct >= 80:
                            bg,fg="#FFF0D5","#925700"
                        else:
                            bg,fg="#FFE0E5","#B9192D"
                    elif col >= 6:
                        bg,fg=colors_for_percent((ac,ub,route)[col-6])
                    else:
                        bg,fg=None,TEXT
                    if bg:
                        set_fill(bg)
                        c.roundRect(xs[col]+2,y-row_h+3,widths[col]-4,row_h-3,
                                    3,fill=1,stroke=0)
                    set_fill(fg)
                    font="Helvetica-Bold" if col in (0,1,2,3,4,5) else "Helvetica"
                    txt,size=fitted_cell(val,widths[col]-4,7.8,font)
                    c.setFont(font,size)
                    if col==1:
                        c.drawString(xs[col]+5,y-9.5,txt)
                    else:
                        c.drawCentredString(xs[col]+widths[col]/2,y-9.5,txt)
                y -= row_h
            y -= 5
            if y>50:
                set_fill(MUTED)
                c.setFont("Helvetica",6.6)
                c.drawString(
                    M,y,
                    "Prod. prom. = piezas / colaboradores. % Prod. vs Meta = piezas / "
                    "meta acumulada por colaborador-día. Score operativo: indicadores topados a 100%."
                )
                y -= 11

        def draw_operational_detail():
            nonlocal y
            rows = list(project_stores or [])
            if not rows:
                return
            # Score específico de esta tabla: promedio simple de
            # habilitado, ubicado y recorridos, cada uno topado a 100%.
            # Se usa el porcentaje de recorridos calculado por el backend
            # con la meta real del periodo y tienda.
            # Usar la misma fuente de meta/recorridos por tienda que el
            # reporte web. Normalizar la clave para evitar fallos por espacios
            # o diferencias de mayúsculas en el nombre de la tienda.
            route_lookup={
                str(item.get("store") or "").strip().casefold(): _num(item.get("recorridos_pct"))
                for item in (data.get("score_by_store") or [])
                if isinstance(item,dict)
            }
            route_goals = {
                str(item.get("store") or "").strip().casefold(): _num(item.get("recorridos_goal"))
                for item in (data.get("score_by_store") or []) if isinstance(item,dict)
            }
            all_stores=[item for item in (data.get("stores") or []) if isinstance(item,dict)]
            total_target=_num((data.get("metrics") or {}).get("meta_recorridos"))
            per_store_target=total_target/len(all_stores) if all_stores else 0

            def pct_parts(r):
                total=_num(r.get("total_pzs") if r.get("total_pzs") is not None else r.get("ingresos"))
                # Los porcentajes mostrados por el reporte usan Total Pzs.
                habilitado=(_num(r.get("pct_acondicionado")) if r.get("pct_acondicionado") is not None
                            else (_num(r.get("acondicionado"))/total*100 if total else 0))
                ubicado=(_num(r.get("pct_ubicado")) if r.get("pct_ubicado") is not None
                         else (_num(r.get("ubicado"))/total*100 if total else 0))
                key=str(r.get("store") or "").strip().casefold()
                recorridos=route_lookup.get(
                    key,
                    _num(r.get("recorridos"))/per_store_target*100 if per_store_target else 0
                )
                bounded=[min(100,max(0,value)) for value in (habilitado,ubicado,recorridos)]
                return habilitado,ubicado,recorridos,sum(bounded)/3

            rows.sort(key=lambda r: (-pct_parts(r)[3],str(r.get("store") or "").casefold()))
            is_aggregate=period_type in ("week", "month", "year")
            headers = [
                "Rank.", "Tienda", "Dev\npzs", "Muertos", "Probador", "Cajas",
                "Total\npzs", "Recorr.\nrealiz.", "Acondi-\ncionado",
                "Ubicado", "Acond.", "Ubicar", "%\nRecorridos",
                "%\nAcond.", "%\nUbicado", "Score\n%"
            ]
            fracs = [.038,.112,.051,.053,.054,.049,.064,.068,.072,.058,.080,.071,.060,.057,.057,.066]
            if not is_aggregate:
                headers.insert(6,"Pend.\nant.")
                fracs.insert(6,.058)
            total_w = W - 2*M
            # Normaliza fracciones para ocupar el ancho exacto de la página.
            norm = sum(fracs)
            widths = [total_w*x/norm for x in fracs]
            xs = [M]
            for width in widths[:-1]:
                xs.append(xs[-1]+width)
            row_h = 19.4
            group_h = 17
            label_h = 33
            head_h = group_h + label_h
            # Límites de Recolección, Actividad y Porcentajes.
            group_breaks = [headers.index(name) for name in ("Dev\npzs", "Recorr.\nrealiz.", "Acond.", "%\nRecorridos", "Score\n%")]
            def group_guides(y_bottom,y_top):
                c.saveState()
                c.setStrokeColor(colors.HexColor("#E53935"))
                c.setLineWidth(1.0)
                c.setDash(2, 2)
                for col in group_breaks:
                    c.line(xs[col], y_bottom, xs[col], y_top)
                c.restoreState()

            def head():
                nonlocal y
                set_fill(BLUE_DARK)
                c.roundRect(M, y-head_h+2, total_w, head_h, 4, fill=1, stroke=0)
                # Nivel superior: grupos alineados exactamente con sus columnas.
                c.setFillColor(colors.white)
                c.setFont("Helvetica-Bold", 8.5)
                for name,first,last in (("Recolección","Dev\npzs","Total\npzs"),
                    ("Actividad","Recorr.\nrealiz.","Ubicado"),
                    ("Pendientes","Acond.","Ubicar"),
                    ("% x Indicador","%\nRecorridos","%\nUbicado"),
                    ("Score","Score\n%","Score\n%")):
                    start=headers.index(first); end=headers.index(last)
                    cx=(xs[start]+xs[end]+widths[end])/2
                    c.drawCentredString(cx,y-12,name)
                for i, h in enumerate(headers):
                    draw_header_cell(xs[i], widths[i], y-group_h, label_h, h,
                                     font_size=6.3,
                                     align="left" if i == 1 else "center")
                group_guides(y-head_h+2,y+2)
                y -= head_h

            # Reservar título + cabecera + primeras filas ANTES de escribir
            # el título. Evita títulos huérfanos al final de la hoja anterior.
            ensure(18 + head_h + min(len(rows),2)*row_h + 10, "Detalle operativo")
            section(f"Detalle operativo · {period_label()}")
            head()
            summed = {key: sum(_num(r.get(key)) for r in rows) for key in (
                "dev_pzs","muertos","probador","cajas","pendiente_anterior",
                "recorridos","acondicionado","ubicado","pendiente_acondicionar","pendiente_ubicar")}
            summed["store"] = f"Total ({len(rows)} tiendas)"
            summed["total_pzs"] = sum(_num(r.get("total_pzs", r.get("ingresos"))) for r in rows)
            summed["total_para_ubicar"] = sum(_num(r.get("total_para_ubicar", r.get("total_pzs",r.get("ingresos")))) for r in rows)
            summed_goal = sum(route_goals.get(str(r.get("store") or "").strip().casefold(), per_store_target) for r in rows)
            total_pa = 100*summed["acondicionado"]/summed["total_pzs"] if summed["total_pzs"] else 0
            total_pu = 100*summed["ubicado"]/summed["total_para_ubicar"] if summed["total_para_ubicar"] else 0
            total_pr = 100*summed["recorridos"]/summed_goal if summed_goal else 0
            total_score = sum(min(100,max(0,v)) for v in (total_pa,total_pu,total_pr))/3
            for idx,r in enumerate(rows+[summed], start=1):
                is_total = r is summed
                if y-row_h < 26:
                    new_page("Detalle operativo")
                    head()
                total = r.get("total_pzs") if r.get("total_pzs") is not None else r.get("ingresos")
                total_num=_num(total)
                pa,pu,pr,score_pct=(total_pa,total_pu,total_pr,total_score) if is_total else pct_parts(r)
                # V406: bandas claras y azul suave por renglón, también para Proyecto.
                set_fill("#DCEAFB" if is_total else ("#FFFFFF" if idx%2 else "#E4EFFD"))
                c.rect(M, y-row_h+2, total_w, row_h, fill=1, stroke=0)
                # Únicamente Score lleva fondo gris más oscuro.
                set_fill("#DCEAFB" if is_total else "#D3D8DF")
                ci=headers.index("Score\n%")
                c.rect(xs[ci],y-row_h+2,widths[ci],row_h,fill=1,stroke=0)
                values = [
                    "" if is_total else f"#{idx}", r.get("store"), n(r.get("dev_pzs")),
                    n(r.get("muertos")), n(r.get("probador")), n(r.get("cajas")),
                    n(total), n(r.get("recorridos")), n(r.get("acondicionado")),
                    n(r.get("ubicado")),
                    n(r.get("pendiente_acondicionar")), n(r.get("pendiente_ubicar")),
                    pc(pr), pc(pa), pc(pu),
                    pc(score_pct)
                ]
                if not is_aggregate:
                    values.insert(6,n(r.get("pendiente_anterior")))
                pct_columns={headers.index("%\nRecorridos"),
                             headers.index("%\nAcond."),
                             headers.index("%\nUbicado"),
                             headers.index("Score\n%")}
                bold_columns=pct_columns|{0,1,headers.index("Total\npzs")}
                for i,val in enumerate(values):
                    tone = TEXT
                    if i in pct_columns:
                        val_num = _num(str(val).rstrip("%"))
                        tone = GREEN_DARK if val_num >= 80 else ("#AD7100" if val_num >= 60 else "#DC2626")
                    elif i not in (0,1) and _num(val)==0:
                        tone = "#DC2626"
                    set_fill(tone)
                    font="Helvetica-Bold" if is_total or i in bold_columns else "Helvetica"
                    text_value,size=fitted_cell(val,widths[i],7.6,font)
                    c.setFont(font,size)
                    if i==1:
                        c.drawString(xs[i]+2.5, y-13.3, text_value)
                    else:
                        c.drawCentredString(xs[i]+widths[i]/2, y-13.3, text_value)
                group_guides(y-row_h+2,y+2)
                y -= row_h
            y -= 17  # Dejar aire entre última fila y título/gráfico.

        def draw_combo_chart():
            nonlocal y, W, H
            rows = list(data.get("stores") or project_stores or [])
            rows = [r for r in rows if _num(r.get("total_pzs") if r.get("total_pzs") is not None else r.get("ingresos")) or _num(r.get("acondicionado")) or _num(r.get("ubicado"))]
            if not rows:
                return

            # Misma lectura visual que la gráfica del portal: tiendas por ingresos descendentes.
            rows.sort(key=lambda r: (-_num(r.get("total_pzs") if r.get("total_pzs") is not None else r.get("ingresos")), str(r.get("store") or "")))

            # V435: gráfica independiente con página horizontal 16:9, para que las
            # 17 tiendas queden legibles y no se compriman en carta horizontal.
            # Las páginas de tarjetas y tablas conservan su tamaño original.
            count = len(rows)
            aggregate_chart = period_type in ("week", "month", "year")
            if aggregate_chart:
                c.showPage()
                W, H = 1152, 648  # 16:9; sólo la página del gráfico.
                c.setPageSize((W, H))
                page_header("Gráfico operativo")
                chart_h = 382
            else:
                if y < 246:
                    new_page("Gráfico operativo")
                chart_h = max(184, min(456, y - 62))
            section(f"Ingreso vs Acondicionado vs Ubicado · {scope} · {period_label()}")

            available_w = W - 2*M - 52
            desired_w = max(300, min(available_w, 62*count + 95))
            x0 = M + 40 + max(0, (available_w - desired_w)/2)
            x1 = x0 + desired_w
            base = y - chart_h + (66 if aggregate_chart else 24)
            top = y - 14
            plot_h = max(60, top - base)
            plot_w = x1 - x0
            maxv = max([_num(r.get(k)) for r in rows for k in ("total_pzs","ingresos","acondicionado","ubicado")] + [1])
            group_w = plot_w/max(1,count)
            bar_w = max(8, min(18, group_w*.24))

            # Fondo sutil para que el gráfico se lea como un bloque y no como
            # una zona vacía del PDF.
            set_fill("#FFFFFF")
            set_stroke(LINE)
            c.roundRect(x0-34, base-19, plot_w+46, plot_h+48, 7, fill=1, stroke=1)

            # Rejilla y eje Y.
            set_stroke(LINE)
            c.setLineWidth(.55)
            for q in range(5):
                gy = base + plot_h*q/4
                c.line(x0, gy, x1, gy)
                set_fill(MUTED)
                c.setFont("Helvetica", 7.3)
                c.drawRightString(x0-6, gy-1.5, n(maxv*q/4))

            points = []
            numeric_labels = []  # (x, baseline, texto, color, prioridad)
            for i, r in enumerate(rows):
                cx = x0 + group_w*(i+.5)
                acond = _num(r.get("acondicionado"))
                ubic = _num(r.get("ubicado"))
                ingreso = _num(r.get("total_pzs") if r.get("total_pzs") is not None else r.get("ingresos"))
                ih = plot_h*ingreso/maxv
                ah = plot_h*acond/maxv
                # PDF V408: el gráfico mixto comparte escalas con la app.
                # Azul=Ingresos barra; Marino=Acondicionado barra; Rosa=Ubicado línea.
                set_fill(BLUE)
                c.roundRect(cx-bar_w-2, base, bar_w, max(0.01,ih), 1.5, fill=1, stroke=0)
                set_fill(NAVY)
                c.roundRect(cx+2, base, bar_w, max(0.01,ah), 1.5, fill=1, stroke=0)
                label_fs = 8.2 if count <= 6 else 7.0
                value_fs = 7.7 if count <= 6 else 6.9
                if ingreso > 0:
                    numeric_labels.append((cx-bar_w/2-2, base+ih+9, n(ingreso), BLUE, 1))
                if acond > 0:
                    numeric_labels.append((cx+bar_w/2+2, base+ah+9, n(acond), NAVY, 2))
                py = base + plot_h*ubic/maxv
                points.append((cx, py, ubic))
                if ubic > 0:
                    numeric_labels.append((cx, py+15, n(ubic), PINK, 0))

                # En 16:9 los nombres giran levemente como en el portal, así
                # se leen todas las tiendas sin chocar entre etiquetas.
                set_fill(TEXT)
                c.setFont("Helvetica-Bold", label_fs)
                if aggregate_chart and count > 10:
                    c.saveState()
                    c.translate(cx,base-15)
                    c.rotate(36)
                    c.drawRightString(0,0,fit(r.get("store"),16))
                    c.restoreState()
                else:
                    c.drawCentredString(cx, base-11, fit(r.get("store"), 14))

            if len(points) > 1:
                set_stroke(PINK)
                c.setLineWidth(2.2)
                for a,b in zip(points, points[1:]):
                    c.line(a[0],a[1],b[0],b[1])
            for px,py,_ in points:
                set_fill(PINK)
                c.circle(px,py,3.1,fill=1,stroke=0)
                set_stroke("#FFFFFF")
                c.setLineWidth(.65)
                c.circle(px,py,3.1,fill=0,stroke=1)

            # V406: ubicar etiquetas de línea y barras SIN colisiones entre ellas.
            # Dibujar la línea antes y los números al final permite reservar un
            # área limpia alrededor de cada importe, incluso si las series se cruzan.
            occupied = []
            numeric_labels.sort(key=lambda item: (item[4],-item[1]))
            for desired_x,desired_y,number,tone,priority in numeric_labels:
                fs = 7.3 if count<=6 else 6.5
                width = c.stringWidth(number,"Helvetica-Bold",fs)
                baseline_min = base+7
                baseline_max = top-3
                placement = None
                for vy in (0,12,-12,23,-23,34,-34,45,-45):
                    for hx in (0,-13,13,-25,25,-36,36):
                        xx=max(x0+width/2,min(x1-width/2,desired_x+hx))
                        yy=max(baseline_min,min(baseline_max,desired_y+vy))
                        bounds=(xx-width/2-3,yy-3,xx+width/2+3,yy+fs+3)
                        overlaps=any(
                            bounds[0]<b[2]+2 and bounds[2]>b[0]-2 and
                            bounds[1]<b[3]+2 and bounds[3]>b[1]-2
                            for b in occupied
                        )
                        if not overlaps:
                            placement=(xx,yy,bounds)
                            break
                    if placement:break
                if placement is None:
                    # Si todo el gráfico está lleno, priorizar el número de
                    # Ubicado (línea); no escribir texto encima de otro valor.
                    if priority:
                        continue
                    xx=max(x0+width/2,min(x1-width/2,desired_x))
                    yy=max(baseline_min,min(baseline_max,desired_y))
                    placement=(xx,yy,(xx-width/2-3,yy-3,xx+width/2+3,yy+fs+3))
                xx,yy,bounds=placement
                occupied.append(bounds)
                set_fill("#FFFFFF")
                c.roundRect(bounds[0],bounds[1],bounds[2]-bounds[0],
                            bounds[3]-bounds[1],2,fill=1,stroke=0)
                set_fill(tone)
                c.setFont("Helvetica-Bold",fs)
                c.drawCentredString(xx,yy,number)

            # Leyenda compacta sobre el gráfico.
            ly = top + 8
            legend_x = x0
            set_fill(BLUE); c.rect(legend_x,ly,7,5,fill=1,stroke=0)
            set_fill(TEXT); c.setFont("Helvetica",8.0); c.drawString(legend_x+10,ly-1,"Ingresos")
            legend_x += 78
            set_fill(NAVY); c.rect(legend_x,ly,7,5,fill=1,stroke=0)
            set_fill(TEXT); c.drawString(legend_x+10,ly-1,"Acondicionado")
            legend_x += 110
            set_stroke(PINK); c.line(legend_x,ly+2,legend_x+15,ly+2)
            set_fill(PINK); c.circle(legend_x+7.5,ly+2,2.4,fill=1,stroke=0)
            set_fill(TEXT); c.drawString(legend_x+20,ly-1,"Ubicado")

            y -= chart_h + 7

        # ---------- Construcción ----------
        page_header()
        meta_line()

        dev = _num(mt.get("dev_pzs"))
        muertos = _num(mt.get("muertos"))
        probador = _num(mt.get("probador"))
        cajas = _num(mt.get("cajas"))
        total_pzs = _num(mt.get("total_pzs") if mt.get("total_pzs") is not None else mt.get("ingresos"))
        acond = _num(raw_mt.get("acondicionado", mt.get("acondicionado")))
        ubicado = _num(raw_mt.get("ubicado", mt.get("ubicado")))
        recorridos = _num(mt.get("recorridos"))
        meta_rec = _num(mt.get("meta_recorridos"))
        pending_prev = _num(mt.get("pendiente_anterior"))
        show_opening = period_type == "day" or "diaria" in str(report or "").lower()
        total_operation = dev + muertos + probador + cajas + (pending_prev if show_opening else 0)
        pend_acond = _num(mt.get("pendiente_acondicionar")) if mt.get("pendiente_acondicionar") is not None else max(total_pzs-acond,0)
        pend_ub = _num(mt.get("pendiente_ubicar")) if mt.get("pendiente_ubicar") is not None else max(total_pzs-ubicado,0)
        total_pending = pend_acond + pend_ub
        pct_ac = acond/total_pzs*100 if total_pzs else 0
        pct_ub = ubicado/total_pzs*100 if total_pzs else 0
        pct_rec = _num(mt.get("pct_recorridos")) if mt.get("pct_recorridos") is not None else (recorridos/meta_rec*100 if meta_rec else 0)

        card_row([
            ("Ingresado", "Mercancía ingresada en el periodo", "Ingresos",
             n(total_pzs), None, None, "#00999F"),
            ("En proceso", "Acondicionamiento de mercancía", "Acondicionado",
             n(acond), pc(pct_ac), f"{n(pend_acond)} pzas por acondicionar", PURPLE),
            ("En piso", "Mercancía ubicada", "Ubicado",
             n(ubicado), pc(pct_ub), f"{n(pend_ub)} pzas por ubicar", BLUE),
            ("Recorridos", "Realizados frente a la meta", "Recorridos",
             f"{n(recorridos)} / {n(meta_rec)}", pc(pct_rec), None, ORANGE),
        ])

        # V452: el resumen aprobado de indicadores reemplaza a la tabla
        # Recuperación por tienda en los PDFs Día, Semana, Mes y Año.
        # Es el mismo orden de columnas de Centro Operativo web.
        draw_store_indicators_table()
        # Detalle operativo tiene su propio encabezado y control de salto;
        # no dejar un segundo título aislado al final de la hoja anterior.
        draw_operational_detail()
        # V436: no incluir gráficas en el PDF; conservar las tablas y tarjetas.
        # V447: comunicar espacio utilizable al anexo de colaboradores en
        # cualquiera de los cuatro periodos, sin crear páginas artificiales.
        # La coordenada corresponde a la última fila del Detalle operativo.
        c.setSubject(f"OR-DETAIL-LAST-Y={max(0,y):.1f}")

        c.save()
        pdf = bio.getvalue()
        if not pdf.startswith(b"%PDF"):
            raise RuntimeError("El generador V272 no produjo un PDF válido")
        return pdf

    def builder(data: dict, report: str, scope: str = "Compañía") -> bytes:
        if _is_center_report(report):
            return _build_center_pdf(data, report, scope)
        return previous_builder(data, report, scope)

    m._build_operations_pdf = builder
    m._V272_CENTER_PDF_PARITY = True
    print("[V272] PDF Centro Operativo alineado 1:1; encabezados compactos de 2 líneas y gráfico operativo compacto.", flush=True)
