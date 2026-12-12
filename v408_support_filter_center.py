"""V408 · Excluir apoyos del listado de colaboradores sin productividad.

Lee la clasificación del Excel operativo original en el disco persistente.
No altera piezas, productividad, ranking, padrón ni otros indicadores.
La misma exclusión alimenta la pantalla, Excel y el anexo PDF mediante V400.
"""
from __future__ import annotations

from pathlib import Path
import re
import threading
import unicodedata


_CACHE = {"stamp": None, "keys": set()}
_LOCK = threading.RLock()


def _norm(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    return " ".join(text.encode("ascii", "ignore").decode().casefold().split())


def _clean(m, value):
    try:
        return str(m._clean_text(value) or "").strip()
    except Exception:
        return " ".join(str(value or "").split()).strip()


def _support_header(value):
    h = _norm(value)
    if not h:
        return False
    if "apoyo" in h:
        return True
    return (
        h == "tipo" or h.startswith("tipo ")
        or "clasificacion" in h
        or "puesto" in h
        or h == "rol" or h.startswith("rol ")
        or "equipo" in h
        or h == "personal" or h.startswith("tipo de personal")
        or "categoria" in h
        or h == "cargo" or h.startswith("cargo ")
        or "funcion" in h
    )


def _is_support_value(value, header):
    v = _norm(value)
    if not v or v in ("no", "no apoyo", "sin apoyo", "no es apoyo", "no aplica", "false", "0"):
        return False
    if re.search(r"(^| )apoyo($| )", v):
        return True
    if "apoyo" in _norm(header):
        return v in ("si", "s", "x", "1", "true", "verdadero", "yes")
    return False


def _column(header, exact, prefixes=()):
    for index, raw in header.items():
        key = _norm(raw)
        if key in exact:
            return index
    for index, raw in header.items():
        key = _norm(raw)
        if any(key.startswith(prefix) for prefix in prefixes):
            return index
    return None


def _clean_name(m, raw):
    value = _clean(m, raw)
    match = re.match(r"^\s*\d+\s*[,;|/-]\s*(.+?)\s*$", value)
    if match:
        return match.group(1).strip()
    if re.fullmatch(r"\d+", value):
        return ""
    return value


def _scan_sheet(m, book, sheet, support_keys, support_nominas, people_by_nomina):
    tokens = (
        "tienda", "nombre", "colaborador", "nomina", "tipo",
        "clasificacion", "puesto", "rol", "equipo", "personal",
        "categoria", "apoyo", "cargo", "funcion",
    )
    try:
        header_row, header = m._xlsx_best_header(book, sheet, tokens, minimum=2)
    except Exception:
        return
    if not header_row or not header:
        return

    name_index = _column(
        header,
        {"nombre", "nombre completo", "nombre real", "nombre colaborador",
         "nombre del colaborador", "colaborador", "empleado", "employee name"},
        ("nombre ",),
    )
    store_index = _column(
        header,
        {"tienda", "sucursal", "ubicacion", "tienda asignada", "ubicacion de trabajo"},
    )
    nomina_index = _column(
        header,
        {"nomina", "no nomina", "numero de nomina", "num nomina",
         "numero empleado", "no empleado", "id empleado", "employee id"},
    )
    identity_indexes = {x for x in (name_index, store_index, nomina_index) if x is not None}
    support_indexes = [
        (index, _norm(raw))
        for index, raw in header.items()
        if index not in identity_indexes and _support_header(raw)
    ]

    # Si el nombre trae explícitamente el texto Apoyo, también se conserva
    # la marca sin confundirla con actividad o motivo de ingreso.
    for row_number, values in m._xlsx_stream_rows(book, sheet):
        if row_number <= header_row:
            continue
        raw_name = values.get(name_index) if name_index is not None else None
        name = _clean_name(m, raw_name)
        raw_store = values.get(store_index) if store_index is not None else None
        store = m._normalize_store_value(raw_store) if raw_store not in (None, "") else ""
        nomina = _clean(m, values.get(nomina_index)) if nomina_index is not None else ""

        if nomina and name:
            people_by_nomina.setdefault(nomina, set()).add((store, name))

        marked = any(_is_support_value(values.get(index), header_name)
                     for index, header_name in support_indexes)
        if name and re.search(r"(^| )apoyo($| )", _norm(raw_name)):
            marked = True
        if not marked:
            continue

        if name:
            support_keys.add((store, _norm(name)))
        elif nomina:
            support_nominas.add(nomina)


def install(m):
    if getattr(m, "_V408_SUPPORT_FILTER", False):
        return

    def get_support_collaborator_keys():
        root = Path(getattr(m, "DATA_ROOT", "."))
        source = root / "cambios_muertos_actual.xlsx"
        try:
            stat = source.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
        except Exception:
            return set()

        with _LOCK:
            if _CACHE["stamp"] == stamp:
                return set(_CACHE["keys"])

            support_keys = set()
            support_nominas = set()
            people_by_nomina = {}
            try:
                stream_factory = getattr(m, "_xlsx_stream_book", None)
                if not callable(stream_factory):
                    return set()
                with stream_factory(source) as book:
                    sheet_names = list((book or {}).get("sheet_paths", {}).keys())
                    if not sheet_names:
                        return set()

                    plantilla = next(
                        (name for name in sheet_names if _norm(name) == "plantilla"),
                        None,
                    )
                    operational = list(m._detect_operational_sheets(sheet_names) or [])
                    scan_sheets = []
                    if plantilla:
                        scan_sheets.append(plantilla)
                    scan_sheets.extend(name for name in operational if name not in scan_sheets)

                    for sheet in scan_sheets:
                        _scan_sheet(
                            m, book, sheet, support_keys,
                            support_nominas, people_by_nomina,
                        )

                for nomina in support_nominas:
                    for store, name in people_by_nomina.get(nomina, set()):
                        support_keys.add((store, _norm(name)))

                _CACHE["stamp"] = stamp
                _CACHE["keys"] = set(support_keys)
                print(
                    f"[V408] Clasificación Apoyo leída del Excel operativo: "
                    f"{len(support_keys)} colaborador(es) excluible(s).",
                    flush=True,
                )
                return set(support_keys)
            except Exception as exc:
                print(
                    f"[V408] No se pudo leer clasificación Apoyo del Excel: "
                    f"{type(exc).__name__}: {exc}",
                    flush=True,
                )
                return set()

    m._get_support_collaborator_keys = get_support_collaborator_keys
    m._V408_SUPPORT_FILTER = True
    print("[V408] Exclusión de Apoyo conectada al listado de colaboradores sin productividad y al PDF.", flush=True)
