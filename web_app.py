
from __future__ import annotations
from io import BytesIO
from pathlib import Path
from typing import List
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlparse
import hashlib, hmac, json, math, os, secrets, sqlite3, unicodedata, shutil, socket, asyncio, subprocess, sys, io, threading, re, tempfile, gc, zipfile, gzip
from functools import wraps, lru_cache
from contextlib import contextmanager, nullcontext
from runtime_performance import SerialJobQueue, file_stamp, serialized
from xml.etree import ElementTree as ET

# Compatibilidad Windows para este equipo:
# platform.machine() se bloquea por WMI; fijamos arquitectura antes de importar pandas.
import platform
if os.name == "nt":
    platform.machine = lambda: "AMD64"

import pandas as pd
import numpy as np
from reportlab.lib.pagesizes import landscape, letter
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.enums import TA_CENTER
from reportlab.pdfgen import canvas as pdfcanvas
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError

# Persistencia compartida entre versiones locales.
# Puede sobreescribirse con OPERACIONES_ROPA_DATA en hosting.
if not os.environ.get("OPERACIONES_ROPA_DATA"):
    os.environ["OPERACIONES_ROPA_DATA"] = str(Path.home() / "OperacionesRopaData")

from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from commercial.storage import (
    load_manifest, load_snapshots, save_snapshot, save_pdf_upload,
    save_capacity_upload, save_sales_upload, resolve_entry_path, update_entry, save_manifest,
)
from commercial.config import CAPACITY_DIR, DATA_ROOT as COMMERCIAL_DATA_ROOT
from commercial.storage import _manifest_lock as _CAPACITY_SOURCE_LOCK
from commercial.parsers import extract_pdf_snapshot, read_capacity_file, read_sales_file

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"

PROJECT_STORES = (
    "Iztapalapa", "Vallejo", "Ecatepec", "Toluca", "Arco Norte",
    "Ixtapaluca", "Querétaro", "Centro", "Olivar", "León", "Puebla",
    "Puebla Sur", "Aguascalientes", "Veracruz", "Naucalpan", "Miravalle",
    "Atemajac",
)
PROJECT_STORE_SET = set(PROJECT_STORES)

DATA_ROOT = Path(os.environ.get("OPERACIONES_ROPA_DATA", ROOT / "data"))
DATA_ROOT.mkdir(parents=True, exist_ok=True)
DB = DATA_ROOT / "operaciones_ropa_users.sqlite3"
OPS_FILE = DATA_ROOT / "operaciones_ropa_operativo.json"
OPERATIONS_PARSER_VERSION = 41

# Cache de respuestas compactas para evitar recalcular el mismo reporte en cada clic.
_OPS_RESPONSE_CACHE = {}

SALES_PDF_FILE = DATA_ROOT / "ventas_pdf_procesadas.json"
LEGACY_DB = ROOT / "data" / "config" / "ps_operaciones.db"
STAGING_DIR = DATA_ROOT / "staging"
STAGING_DIR.mkdir(parents=True, exist_ok=True)
OPERATIONS_HISTORY_DIR = DATA_ROOT / "history" / "operations"
OPERATIONS_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
CHECKLIST_EVIDENCE_DIR = DATA_ROOT / "checklist_evidence"
CHECKLIST_EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
_RESOURCE_HEAVY_LOCK = threading.RLock()
_UPLOAD_JOB_LOCK = threading.RLock()
_ACTIVE_UPLOAD_JOBS: set[str] = set()
# Impide que dos solicitudes operativas consuman simultáneamente el disco de Render.
# El estado del job en SQLite mantiene el bloqueo durante su procesamiento.
_OPERATIONS_UPLOAD_INTAKE_LOCK = threading.Lock()
_OPERATIONS_UPLOAD_DISK_RESERVE = 64 * 1024 * 1024
_UPLOAD_QUEUE = SerialJobQueue(on_error=lambda job_id, exc: _fail_upload_job(job_id, exc))


def _submit_upload_job(job_id, target, args):
    return _UPLOAD_QUEUE.submit(job_id, target, args)

REPORT_TABS = {
    "operations.center": "Centro Ejecutivo",
    "operations.day": "Día",
    "operations.week": "Semanal",
    "operations.month": "Mensual",
    "operations.conversion": "Conversión",
    "operations.recovery": "Recuperación $",
    "operations.recovery_store": "Recuperación por Tienda",
    "operations.productivity": "Productividad",
    "operations.routes": "Recorridos",
    "operations.score": "Score",
    "operations.alerts": "Alertas",
    "commercial.macro": "Macro compañía",
    "commercial.accordion": "Acordeón comercial",
    "commercial.stores": "Tiendas",
    "commercial.sections": "Sección / Rubro",
    "commercial.areas": "Ubicación / Área",
    "commercial.more": "Más opciones",
    "commercial.lingerie_checklist": "Checklist lencería",
}


def _release_process_memory():
    """Devuelve al sistema páginas libres del asignador cuando está disponible."""
    gc.collect()
    if os.name != "posix":
        return
    try:
        import ctypes
        libc=ctypes.CDLL(None)
        trim=getattr(libc,"malloc_trim",None)
        if trim is not None:
            trim(0)
    except Exception:
        pass

def _cleanup_old_staging_files():
    """Elimina temporales desechables sin borrar cargas recuperables.

    Los ``operations_job_*.xlsx`` activos se conservan para poder retomar una
    carga después de un reinicio. En cambio, los temporales de publicación
    nunca son una fuente recuperable y pueden quedar ocupando cientos de MB si
    el proceso se interrumpe.
    """
    try:
        for pattern in (
            "legacy_*.xlsx","capacity_job_*","*.worker.json",
            "operations_source_*.tmp.xlsx","operations_publish_*.tmp.json",
        ):
            for _p in STAGING_DIR.glob(pattern):
                try:
                    _p.unlink(missing_ok=True)
                except Exception:
                    pass
        for pattern in ("operations_source_*.tmp.xlsx","operations_publish_*.tmp.json"):
            for _p in DATA_ROOT.glob(pattern):
                try:
                    _p.unlink(missing_ok=True)
                except Exception:
                    pass
        for _p in OPERATIONS_HISTORY_DIR.glob("*.json.gz.tmp"):
            try:
                _p.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass


def _cleanup_abandoned_initial_uploads() -> None:
    """Retira sólo temporales de Bonos abandonados de versiones anteriores.

    Los originales ya publicados y fuentes de trabajos activos no se tocan.
    Si no es posible leer el estado de los trabajos, se omite la limpieza.
    """
    if not DB.exists():
        return
    try:
        with sqlite3.connect(DB) as con:
            active={str(Path(row[0]).resolve()) for row in con.execute(
                "SELECT source_path FROM upload_jobs "
                "WHERE status IN ('queued','processing') AND source_path IS NOT NULL"
            ) if row[0]}
    except sqlite3.Error:
        return
    removed=0
    recovered=0
    cutoff=datetime.now().timestamp()-2*3600
    for pattern in ("bonus_initial_*.xlsx","bonus_initial_*.xls"):
        for path in STAGING_DIR.glob(pattern):
            try:
                stat=path.stat()
                if stat.st_mtime>cutoff or str(path.resolve()) in active:
                    continue
                recovered+=stat.st_size
                path.unlink()
                removed+=1
            except OSError:
                continue
    if removed:
        print(f"[STORAGE] Temporales de Bonos abandonados: {removed}; "
              f"espacio liberado: {recovered // (1024*1024)} MB",flush=True)


def _log_storage_inventory() -> None:
    """Sólo totales por carpeta, sin nombres de archivos ni datos de usuarios."""
    folders={
        "normalizados":DATA_ROOT/"capacity_normalized",
        "staging":STAGING_DIR,
        "fuentes_capacidades":COMMERCIAL_DATA_ROOT/"capacidades",
        "fuentes_bonos":COMMERCIAL_DATA_ROOT/"bonus_initial_capacity",
    }
    sizes={}
    for label,folder in folders.items():
        try:
            sizes[label]=round(sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())/(1024*1024),1)
        except OSError:
            sizes[label]=-1
    try:
        free=round(shutil.disk_usage(DATA_ROOT).free/(1024*1024),1)
    except OSError:
        free=-1
    print(f"[STORAGE] Desglose MB={sizes}; libre_MB={free}",flush=True)
    # Identificar únicamente categorías y tamaños, no datos de usuarios.
    try:
        children={}
        for child in DATA_ROOT.iterdir():
            if child.is_file():
                size=child.stat().st_size
                category=("operativo_vigente" if child==OPS_FILE else
                          "excel_operativo_vigente" if child.suffix.lower() in (".xlsx",".xls") else
                          "bd_principal" if child==DB else
                          "otros_archivos")
            elif child.is_dir():
                size=sum(p.stat().st_size for p in child.rglob("*") if p.is_file())
                category=("historial_operativo" if child==OPERATIONS_HISTORY_DIR.parent else
                          "comercial" if child==COMMERCIAL_DATA_ROOT else
                          "caches_capacidad" if child==CAPACITY_NORMALIZED_DIR else
                          "temporales" if child==STAGING_DIR else "otros_directorios")
            else:
                continue
            children[category]=children.get(category,0)+size
        items={k:round(v/(1024*1024),1) for k,v in sorted(children.items())}
        print(f"[STORAGE] Totales raíz MB={items}",flush=True)
        for folder,label in ((COMMERCIAL_DATA_ROOT,"comercial"),
                             (DATA_ROOT/"history","historial")):
            if folder.is_dir():
                breakdown={}
                for path in folder.iterdir():
                    if path.is_dir():
                        n=sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
                    elif path.is_file():
                        n=path.stat().st_size
                    else:
                        continue
                    # No emitir nombres de archivos, sólo categorías.
                    group=(path.name if path.is_dir() else "archivos_raiz")
                    breakdown[group]=breakdown.get(group,0)+n
                print(f"[STORAGE] Totales {label} MB="
                      f"{ {k:round(v/(1024*1024),1) for k,v in breakdown.items()} }",
                      flush=True)
    except Exception as exc:
        print(f"[STORAGE] Inventario general no disponible: {type(exc).__name__}",flush=True)


def _cleanup_current_operation_staging():
    """Recupera espacio de intentos anteriores sin tocar archivos publicados."""
    try:
        for _p in STAGING_DIR.glob("legacy_*.xlsx"):
            try:
                _p.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass

_cleanup_old_staging_files()


def _parse_operations_external(stage_path: Path, token: str) -> dict:
    """Procesa el Excel dentro del único proceso del plan Starter.

    Render suma la memoria del proceso web y de cualquier proceso hijo dentro
    del mismo límite de 512 MB. El analizador mensual ya trabaja por streaming,
    por lo que crear un segundo intérprete sólo duplicaba pandas/FastAPI y
    provocaba el reinicio observado durante la carga de 141 MB.
    """
    with _RESOURCE_HEAVY_LOCK:
        # La pantalla consulta /current antes de cargar y eso deja la base
        # anterior completa en RAM. Soltarla aquí evita sumar dos periodos
        # operativos durante el análisis del Excel nuevo.
        _clear_operations_caches(clear_meta_file=False)
        cache=globals().get("_CAPACITY_FRAME_CACHE")
        if isinstance(cache,dict):
            cache.update({"path":"","mtime":None,"frame":None})
        gc.collect()
        _release_process_memory()
        try:
            return parse_operations_excel(stage_path,persist=False)
        finally:
            _release_process_memory()


def migrate_packaged_data_to_shared():
    """Migra una sola vez los datos incluidos en la versión anterior al directorio compartido.

    Nunca sobreescribe información ya persistida en el directorio compartido.
    """
    packaged=ROOT / "data"
    try:
        if DATA_ROOT.resolve()==packaged.resolve():
            return
    except Exception:
        pass
    if not packaged.exists():
        return
    for filename in ("operaciones_ropa_users.sqlite3","operaciones_ropa_operativo.json","ventas_pdf_procesadas.json"):
        src=packaged/filename; dst=DATA_ROOT/filename
        if not src.exists() or dst.exists():
            continue
        if filename=="operaciones_ropa_operativo.json":
            try:
                seed=json.loads(src.read_text(encoding="utf-8"))
                if str(seed.get("source_file") or "").lower().startswith("_test"):
                    continue
            except Exception:
                pass
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(src,dst)
    src_commercial=packaged/"commercial"; dst_commercial=DATA_ROOT/"commercial"
    if src_commercial.exists():
        dst_commercial.mkdir(parents=True,exist_ok=True)
        for src in src_commercial.rglob("*"):
            if not src.is_file():
                continue
            rel=src.relative_to(src_commercial); dst=dst_commercial/rel
            if not dst.exists():
                dst.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(src,dst)

migrate_packaged_data_to_shared()

app = FastAPI(title="Operaciones Ropa", version="37.0")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ.get("OPERACIONES_ROPA_SESSION_SECRET", secrets.token_hex(32)),
    same_site="lax",
    https_only=os.environ.get("OPERACIONES_ROPA_HTTPS_ONLY", "0") == "1",
)

ROLES = ("superadmin", "admin", "director", "tienda", "colaborador_lenceria", "colaborador_operativo")

DEFAULT_GOALS = {
    "productividad_diaria": 784.0,
    "conversion": 80.0,
    "recuperacion": 80.0,
    "acondicionado_ingresos": 85.0,
    "ubicado_ingresos": 80.0,
    "recorridos_lunes": 5.0,
    "recorridos_martes": 5.0,
    "recorridos_miercoles": 5.0,
    "recorridos_jueves": 8.0,
    "recorridos_viernes": 8.0,
    "recorridos_sabado": 8.0,
    "recorridos_domingo": 8.0,
    "recorridos_semanales": 47.0,
}

GOAL_LABELS = {
    "productividad_diaria": "Productividad diaria",
    "conversion": "Conversión",
    "recuperacion": "Recuperación",
    "acondicionado_ingresos": "Acondicionado / Ingresos",
    "ubicado_ingresos": "Ubicado / Ingresos",
    "recorridos_lunes": "Recorridos · Lunes",
    "recorridos_martes": "Recorridos · Martes",
    "recorridos_miercoles": "Recorridos · Miércoles",
    "recorridos_jueves": "Recorridos · Jueves",
    "recorridos_viernes": "Recorridos · Viernes",
    "recorridos_sabado": "Recorridos · Sábado",
    "recorridos_domingo": "Recorridos · Domingo",
    "recorridos_semanales": "Recorridos semanales",
}

ROLE_LABELS = {
    "superadmin":"Super Administrador · Propietario",
    "admin":"Administrador",
    "director":"Director / Consulta",
    "tienda":"Tienda",
    "colaborador_lenceria":"Colaborador de Lencería",
    "colaborador_operativo":"Colaborador Operativo",
}

class UploadAdapter(BytesIO):
    def __init__(self, data: bytes, name: str):
        super().__init__(data); self.name = name
    def getvalue(self): return super().getvalue()


async def _save_upload_stream(upload: UploadFile, target: Path) -> int:
    """Copia el archivo por streaming; una falla nunca deja un XLSX parcial."""
    target.parent.mkdir(parents=True,exist_ok=True)
    await upload.seek(0)
    def copy_file():
        with target.open("wb") as destination:
            shutil.copyfileobj(upload.file,destination,length=1024*1024)
        return target.stat().st_size
    try:
        return await asyncio.to_thread(copy_file)
    except Exception as exc:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        if isinstance(exc, OSError) and exc.errno == 28:
            raise HTTPException(
                status_code=507,
                detail="Almacenamiento lleno en Render. La carga no se guardó y la versión publicada permanece intacta.",
            ) from exc
        raise


@serialized(_CAPACITY_SOURCE_LOCK)
def _save_capacity_source_path(source: Path, original_name: str, include_bonus_initial: bool = False) -> dict:
    """Registra una capacidad desde disco sin duplicar el Excel en memoria."""
    digest=hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            digest.update(chunk)
    digest_hex=digest.hexdigest()
    manifest=load_manifest()
    candidates=list(manifest.get("capacities",[]) or [])
    # Los cortes mensuales pueden reutilizar la misma fuente sin duplicar
    # otro Excel de ~56 MB. Las cargas comerciales mantienen su ámbito propio.
    if include_bonus_initial:
        candidates.extend(manifest.get("bonus_initial_capacity_entries",[]) or [])
    existing=next((
        item for item in candidates
        if item.get("sha256")==digest_hex and resolve_entry_path(item).is_file()
    ),None)
    if existing:return {**existing,"duplicate":True}

    safe_name=re.sub(r"[^A-Za-z0-9._-]+","_",Path(original_name).name).strip("._") or "capacidades.xlsx"
    target=CAPACITY_DIR/safe_name;target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        target=target.with_name(f"{target.stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}{target.suffix}")
    # En caso de volumen lleno, no dejar un XLSX incompleto ocupando espacio.
    try:
        shutil.copy2(source,target)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    entry={
        # commercial.storage.resolve_entry_path() ya antepone la raíz
        # .../commercial. Guardar la ruta respecto a esa raíz evita construir
        # .../commercial/commercial/capacidades/... en Render.
        "id":digest_hex[:16],"name":target.name,"path":str(target.relative_to(COMMERCIAL_DATA_ROOT)),
        "sha256":digest_hex,"size":source.stat().st_size,
        "uploaded_at":datetime.now().astimezone().isoformat(timespec="seconds"),
        "status":"Pendiente de validación",
    }
    manifest.setdefault("capacities",[]).append(entry);save_manifest(manifest)
    return {**entry,"duplicate":False}

@contextmanager
def db():
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()

def init_db():
    with db() as con:
        # Readers can keep consulting committed data while a job writes.
        # Keep SQLite's default FULL synchronization/durability.
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("""CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            store TEXT DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS system_state(
            id INTEGER PRIMARY KEY CHECK(id=1),
            status TEXT NOT NULL DEFAULT 'active',
            updated_at TEXT NOT NULL,
            updated_by TEXT DEFAULT ''
        )""")
        con.execute("INSERT OR IGNORE INTO system_state(id,status,updated_at,updated_by) VALUES(1,'active',?,?)", (datetime.now().isoformat(timespec='seconds'),'system'))
        con.execute("""CREATE TABLE IF NOT EXISTS goals(
            key TEXT PRIMARY KEY,
            value REAL NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT DEFAULT ''
        )""")

        con.execute("""CREATE TABLE IF NOT EXISTS stores(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            project INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS store_history(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            store_id INTEGER,
            action TEXT NOT NULL,
            old_name TEXT DEFAULT '',
            new_name TEXT DEFAULT '',
            old_active INTEGER,
            new_active INTEGER,
            old_project INTEGER,
            new_project INTEGER,
            changed_at TEXT NOT NULL,
            changed_by TEXT NOT NULL
        )""")

        con.execute("""CREATE TABLE IF NOT EXISTS model_checklist(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week TEXT NOT NULL,
            store TEXT NOT NULL,
            id_art TEXT NOT NULL,
            model TEXT DEFAULT '',
            section TEXT DEFAULT '',
            rubro TEXT DEFAULT '',
            en_ubicacion INTEGER,
            cenefa_correcta INTEGER,
            todas_tallas INTEGER,
            exhibido INTEGER,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            UNIQUE(week,store,id_art)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS model_checklist_expected(
            week TEXT NOT NULL,
            store TEXT NOT NULL,
            id_art TEXT NOT NULL,
            model TEXT DEFAULT '',
            section TEXT DEFAULT '',
            rubro TEXT DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY(week,store,id_art)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS model_evidence(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week TEXT NOT NULL,
            store TEXT NOT NULL,
            id_art TEXT NOT NULL,
            model TEXT DEFAULT '',
            section TEXT DEFAULT '',
            rubro TEXT DEFAULT '',
            file_path TEXT NOT NULL,
            original_name TEXT DEFAULT '',
            mime_type TEXT DEFAULT 'image/jpeg',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            uploaded_at TEXT NOT NULL,
            uploaded_by TEXT NOT NULL,
            UNIQUE(week,store,id_art)
        )""")

        con.execute("""CREATE TABLE IF NOT EXISTS lingerie_checklist(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week TEXT NOT NULL,
            store TEXT NOT NULL,
            family TEXT NOT NULL,
            rank INTEGER NOT NULL,
            id_art TEXT NOT NULL,
            model TEXT DEFAULT '',
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            UNIQUE(week,store,family,rank)
        )""")
        con.execute("""CREATE INDEX IF NOT EXISTS idx_lingerie_checklist_scope
            ON lingerie_checklist(week,store,family)""")

        con.execute("""CREATE TABLE IF NOT EXISTS upload_history(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            module TEXT NOT NULL,
            filename TEXT NOT NULL,
            uploaded_at TEXT NOT NULL,
            uploaded_by TEXT NOT NULL,
            period_detected TEXT DEFAULT '',
            valid_records INTEGER NOT NULL DEFAULT 0,
            rejected_records INTEGER NOT NULL DEFAULT 0,
            rejection_reason TEXT DEFAULT '',
            published INTEGER NOT NULL DEFAULT 0
        )""")

        con.execute("""CREATE TABLE IF NOT EXISTS upload_jobs(
            id TEXT PRIMARY KEY,
            module TEXT NOT NULL,
            filename TEXT NOT NULL,
            status TEXT NOT NULL,
            progress INTEGER NOT NULL DEFAULT 0,
            message TEXT DEFAULT '',
            error TEXT DEFAULT '',
            result_json TEXT DEFAULT '{}',
            source_path TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            started_at TEXT DEFAULT '',
            finished_at TEXT DEFAULT '',
            created_by TEXT NOT NULL,
            resume_count INTEGER NOT NULL DEFAULT 0
        )""")

        con.execute("""CREATE TABLE IF NOT EXISTS report_tab_visibility(
            tab_key TEXT PRIMARY KEY,
            visible INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL
        )""")

        con.execute("""CREATE TABLE IF NOT EXISTS goal_history(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL,
            old_value REAL NOT NULL,
            new_value REAL NOT NULL,
            changed_at TEXT NOT NULL,
            changed_by TEXT NOT NULL
        )""")
        now=datetime.now().isoformat(timespec='seconds')
        for tab_key in REPORT_TABS:
            con.execute(
                "INSERT OR IGNORE INTO report_tab_visibility(tab_key,visible,updated_at,updated_by) VALUES(?,?,?,?)",
                (tab_key,1,now,'system')
            )
        # Las cargas se guardan primero en el disco persistente. Si Render
        # reinicia la instancia, quedan en cola para retomarse al arrancar.
        con.execute(
            "UPDATE upload_jobs SET status='queued',progress=15,"
            "message='El servicio se reinició; la carga se retomará automáticamente.',error='',finished_at=NULL "
            "WHERE status IN ('processing','publishing')"
        )
        for key,value in DEFAULT_GOALS.items():
            con.execute("INSERT OR IGNORE INTO goals(key,value,updated_at,updated_by) VALUES(?,?,?,?)",
                        (key,float(value),now,'system'))
        for store_name in PROJECT_STORES:
            con.execute(
                "INSERT OR IGNORE INTO stores(name,active,created_at,updated_at,updated_by) VALUES(?,?,?,?,?)",
                (store_name,1,now,now,'system')
            )

def ensure_user_security_columns():
    """Migra la tabla users sin perder cuentas existentes."""
    with db() as con:
        cols={str(r["name"]) for r in con.execute("PRAGMA table_info(users)").fetchall()}
        if "must_change_password" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0")
        if "session_version" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1")
        if "updated_at" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN updated_at TEXT DEFAULT ''")

def ensure_upload_history_columns():
    with db() as con:
        cols={str(r["name"]) for r in con.execute("PRAGMA table_info(upload_history)").fetchall()}
        for name,definition in (
            ("job_id","TEXT DEFAULT ''"),
            ("archive_path","TEXT DEFAULT ''"),
            ("status","TEXT DEFAULT 'published'"),
            ("error","TEXT DEFAULT ''"),
        ):
            if name not in cols:
                con.execute(f"ALTER TABLE upload_history ADD COLUMN {name} {definition}")

def ensure_upload_job_columns(count_restarts: bool = True):
    """Evita ciclos infinitos si una carga pesada reinicia Render repetidamente."""
    with db() as con:
        cols={str(r["name"]) for r in con.execute("PRAGMA table_info(upload_jobs)").fetchall()}
        if "resume_count" not in cols:
            con.execute("ALTER TABLE upload_jobs ADD COLUMN resume_count INTEGER NOT NULL DEFAULT 0")
        # init_db convierte processing/publishing a queued con este mensaje. Contar
        # ese evento permite un reintento automático y después detiene el ciclo.
        if count_restarts:
            con.execute(
                "UPDATE upload_jobs SET resume_count=COALESCE(resume_count,0)+1 "
                "WHERE status='queued' AND message='El servicio se reinició; la carga se retomará automáticamente.'"
            )

init_db()
ensure_user_security_columns()
ensure_upload_history_columns()
ensure_upload_job_columns()

def _cleanup_operations_history_snapshots() -> int:
    """Sólo elimina snapshots antiguos de Muertos y Cambios.

    El historial de cargas permanece en SQLite como auditoría (fecha, usuario,
    registros), pero ya no ocupa espacio con copias completas de los datos.
    """
    recovered=0
    for path in OPERATIONS_HISTORY_DIR.glob("*.json.gz"):
        try:
            recovered+=path.stat().st_size
            path.unlink()
        except OSError:
            continue
    with db() as con:
        con.execute(
            "UPDATE upload_history SET archive_path='' "
            "WHERE module='Cambios y Muertos' AND COALESCE(archive_path,'')<>''"
        )
    if recovered:
        print(f"[OPS-STORAGE] snapshots históricos eliminados; liberados={recovered//(1024*1024)}MB",flush=True)
    return recovered


def _release_previous_operations_excel_for_upload(required_bytes: int) -> int:
    """Libera el Excel anterior sólo si la base procesada vigente existe.

    La información publicada en OPS_FILE sigue consultable durante el nuevo
    análisis. Evita borrar el único origen de datos ante un JSON ausente.
    """
    raw_file=DATA_ROOT/"cambios_muertos_actual.xlsx"
    if not raw_file.is_file() or not OPS_FILE.is_file():
        return 0
    try:
        # source_file suele estar después de los miles de registros; validar
        # el inicio del JSON por su lista de filas en vez de buscar esa llave al final.
        if OPS_FILE.stat().st_size < 1024:
            return 0
        with OPS_FILE.open("rb") as source:
            head=source.read(131072)
        if b'"rows"' not in head:
            return 0
        # Sólo liberar si hace falta espacio para recibir el nuevo archivo.
        free=shutil.disk_usage(STAGING_DIR).free
        if free >= required_bytes+_OPERATIONS_UPLOAD_DISK_RESERVE:
            return 0
        size=raw_file.stat().st_size
        raw_file.unlink()
        print(f"[OPS-STORAGE] Excel anterior reemplazable liberado={size//(1024*1024)}MB; JSON vigente preservado",flush=True)
        return size
    except OSError:
        return 0


def _cleanup_stale_upload_job_sources():
    """Libera staging huérfano sin tocar cargas que sí deben retomarse."""
    try:
        with db() as con:
            rows=con.execute("SELECT source_path,status FROM upload_jobs").fetchall()
        active={
            str(Path(str(r["source_path"] or "")))
            for r in rows
            if str(r["status"] or "") in ("queued","processing","publishing") and str(r["source_path"] or "")
        }
        removed=0
        removed_bytes=0
        for p in STAGING_DIR.glob("operations_job_*.xlsx"):
            try:
                if str(p) in active:
                    continue
                size=p.stat().st_size if p.exists() else 0
                p.unlink(missing_ok=True)
                removed+=1; removed_bytes+=size
            except Exception:
                pass
        if removed:
            free_now=shutil.disk_usage(DATA_ROOT).free
            print(
                f"[V301-DISK] staging huérfano eliminado={removed} "
                f"liberado={removed_bytes//(1024*1024)}MB libres={free_now//(1024*1024)}MB",
                flush=True,
            )
    except Exception as exc:
        print(f"[V301-DISK] limpieza staging omitida: {type(exc).__name__}: {exc}",flush=True)

_cleanup_stale_upload_job_sources()

def _create_upload_job(module: str, filename: str, source_path: Path, username: str) -> dict:
    job_id=secrets.token_hex(12)
    now=datetime.now().isoformat(timespec="seconds")
    with db() as con:
        con.execute(
            "INSERT INTO upload_jobs(id,module,filename,status,progress,message,source_path,created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
            (job_id,module,filename,"queued",10,"Archivo recibido; en espera de procesamiento.",str(source_path),now,username)
        )
    return _get_upload_job(job_id)

def _get_upload_job(job_id: str) -> dict:
    with db() as con:
        row=con.execute(
            "SELECT id,module,filename,status,progress,message,error,result_json,created_at,started_at,finished_at,created_by,resume_count FROM upload_jobs WHERE id=?",
            (job_id,)
        ).fetchone()
    if not row:
        raise HTTPException(404,"Carga no encontrada")
    result=dict(row)
    # Si Render interrumpió el worker DESPUÉS del commit atómico, el historial
    # publicado demuestra que sí terminó. Reconciliar sin volver a procesar
    # 200 MB ni bloquear al usuario con un job huérfano.
    if result["module"]=="operations" and result["status"]!="complete":
        with db() as con:
            published=con.execute(
                "SELECT filename,valid_records,rejected_records,period_detected "
                "FROM upload_history WHERE module='Cambios y Muertos' "
                "AND published=1 AND job_id=? ORDER BY id DESC LIMIT 1",
                (job_id,)
            ).fetchone()
        if published:
            recovered={
                "ok":True,"message":"Archivo publicado y confirmado en historial",
                "file":published["filename"],
                "rows":int(published["valid_records"] or 0),
                "rejected_records":int(published["rejected_records"] or 0),
                "period_detected":published["period_detected"] or "",
                "recovered":True,
            }
            _finish_upload_job(job_id,recovered)
            result.update(status="complete",progress=100,message=recovered["message"],
                          error="",result_json=json.dumps(recovered,ensure_ascii=False))
    try:result["result"]=json.loads(result.pop("result_json") or "{}")
    except Exception:result["result"]={};result.pop("result_json",None)
    return result

def _update_upload_job(job_id: str, **changes) -> None:
    allowed={"status","progress","message","error","result_json","started_at","finished_at","source_path"}
    clean={k:v for k,v in changes.items() if k in allowed}
    if not clean:return
    assignments=",".join(f"{key}=?" for key in clean)
    with db() as con:
        con.execute(f"UPDATE upload_jobs SET {assignments} WHERE id=?",(*clean.values(),job_id))

def _finish_upload_job(job_id: str, result: dict) -> None:
    _update_upload_job(
        job_id,status="complete",progress=100,message=str(result.get("message") or "Carga terminada correctamente"),
        error="",result_json=json.dumps(result,ensure_ascii=False,default=str),
        finished_at=datetime.now().isoformat(timespec="seconds")
    )

def _fail_upload_job(job_id: str, exc: Exception) -> None:
    _update_upload_job(
        job_id,status="error",progress=100,message="La nueva versión no se publicó; la anterior sigue activa.",
        error=f"{type(exc).__name__}: {exc}",finished_at=datetime.now().isoformat(timespec="seconds")
    )

def ensure_store_project_columns():
    """Agrega la selección Proyecto sin perder la configuración existente."""
    with db() as con:
        cols={str(r["name"]) for r in con.execute("PRAGMA table_info(stores)").fetchall()}
        if "project" not in cols:
            con.execute("ALTER TABLE stores ADD COLUMN project INTEGER NOT NULL DEFAULT 0")
        hcols={str(r["name"]) for r in con.execute("PRAGMA table_info(store_history)").fetchall()}
        if "old_project" not in hcols:
            con.execute("ALTER TABLE store_history ADD COLUMN old_project INTEGER")
        if "new_project" not in hcols:
            con.execute("ALTER TABLE store_history ADD COLUMN new_project INTEGER")

ensure_store_project_columns()


def get_goals():
    values = DEFAULT_GOALS.copy()
    with db() as con:
        rows = con.execute("SELECT key,value FROM goals").fetchall()
    for row in rows:
        values[str(row["key"])] = float(row["value"])
    return values

def get_goal_history(limit: int = 100):
    with db() as con:
        rows = con.execute(
            "SELECT id,key,old_value,new_value,changed_at,changed_by "
            "FROM goal_history ORDER BY id DESC LIMIT ?", (int(limit),)
        ).fetchall()
    return [dict(r) for r in rows]

def update_goals(values: dict, username: str):
    current = get_goals()
    changed=[]
    now=datetime.now().isoformat(timespec='seconds')
    with db() as con:
        for key, raw in values.items():
            if key not in DEFAULT_GOALS:
                continue
            try:
                new=float(raw)
            except Exception:
                raise HTTPException(400, f"Valor inválido para {key}")
            if new < 0:
                raise HTTPException(400, f"La meta {key} no puede ser negativa")
            old=float(current.get(key, DEFAULT_GOALS[key]))
            if abs(old-new) < 1e-9:
                continue
            con.execute(
                "INSERT INTO goal_history(key,old_value,new_value,changed_at,changed_by) VALUES(?,?,?,?,?)",
                (key,old,new,now,username)
            )
            con.execute(
                "INSERT INTO goals(key,value,updated_at,updated_by) VALUES(?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at,updated_by=excluded.updated_by",
                (key,new,now,username)
            )
            changed.append({"key":key,"old":old,"new":new})
    return changed


def get_project_stores(active_only: bool = True, project_only: bool = False):
    query="SELECT id,name,active,project,created_at,updated_at,updated_by FROM stores"
    clauses=[]
    params=[]
    if active_only:
        clauses.append("active=1")
    if project_only:
        clauses.append("project=1")
    if clauses:
        query+=" WHERE "+" AND ".join(clauses)
    query+=" ORDER BY name"
    with db() as con:
        rows=con.execute(query,params).fetchall()
    return [dict(r) for r in rows]

def store_names(active_only: bool = True):
    """Tiendas activas disponibles en el sistema."""
    return [str(r["name"]) for r in get_project_stores(active_only=active_only, project_only=False)]

def project_store_names(active_only: bool = True):
    """Tiendas seleccionadas explícitamente como Proyecto."""
    return [str(r["name"]) for r in get_project_stores(active_only=active_only, project_only=True)]

def project_store_launches():
    """Padrón histórico para reportes mensuales de Cambios y Muertos.
    La cohorte original conserva su fecha histórica; Puebla Sur inicia en agosto
    de 2026. El resto de tiendas se incorpora el 15/11/2026.
    El historial de cambios prevalece cuando registra una incorporación previa.
    """
    cutoff = "2026-11-15"
    # Cohorte histórica confirmada: estas cinco tiendas estaban en el proyecto
    # antes de noviembre. Todas las demás se incorporan a partir del 15/11/2026.
    early_stores = {"Vallejo", "Ecatepec", "Arco Norte", "Miravalle", "Puebla Sur"}
    try:
        with db() as con:
            store_rows = con.execute("SELECT name FROM stores").fetchall()
        launches = {str(r["name"]): cutoff for r in store_rows}
        for name in early_stores:
            launches[name] = "2000-01-01"
    except Exception as exc:
        print(f"[PROJECT-LAUNCHES] padrón no disponible: {type(exc).__name__}: {exc}", flush=True)
        launches = {name: cutoff for name in early_stores}
        for name in early_stores:
            launches[name] = "2000-01-01"
    return [{"store": name, "launch_date": stamp} for name, stamp in sorted(launches.items(), key=lambda x: x[0].casefold())]

def get_store_history(limit: int = 200):
    with db() as con:
        rows=con.execute(
            "SELECT id,store_id,action,old_name,new_name,old_active,new_active,old_project,new_project,changed_at,changed_by "
            "FROM store_history ORDER BY id DESC LIMIT ?",(int(limit),)
        ).fetchall()
    return [dict(r) for r in rows]

def save_store_change(actor: str, store_id: int|None, action: str, old_name="", new_name="", old_active=None, new_active=None, old_project=None, new_project=None):
    with db() as con:
        con.execute(
            "INSERT INTO store_history(store_id,action,old_name,new_name,old_active,new_active,old_project,new_project,changed_at,changed_by) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (store_id,action,old_name,new_name,old_active,new_active,old_project,new_project,datetime.now().isoformat(timespec="seconds"),actor)
        )

def _store_name_exists(name: str, exclude_id: int|None=None):
    key=login_key(name)
    with db() as con:
        rows=con.execute("SELECT id,name FROM stores").fetchall()
    return any(login_key(r["name"])==key and (exclude_id is None or int(r["id"])!=int(exclude_id)) for r in rows)


def user_count():
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM users").fetchone()[0]

def system_status():
    with db() as con:
        row=con.execute("SELECT status,updated_at,updated_by FROM system_state WHERE id=1").fetchone()
    return dict(row) if row else {"status":"active","updated_at":"","updated_by":""}

def set_system_status(status: str, username: str):
    with db() as con:
        con.execute("UPDATE system_state SET status=?,updated_at=?,updated_by=? WHERE id=1",
                    (status,datetime.now().isoformat(timespec='seconds'),username))

def hash_password(password: str, salt: str | None = None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 240000)
    return f"{salt}${digest.hex()}"

def verify_password(password: str, stored: str):
    stored=str(stored or "")
    if stored.startswith("$argon2"):
        try:
            PasswordHasher().verify(stored,password)
            return True
        except (VerifyMismatchError, InvalidHashError, Exception):
            return False
    try:
        salt, expected = stored.split("$",1)
        got = hash_password(password, salt).split("$",1)[1]
        return hmac.compare_digest(got, expected)
    except Exception:
        return False

def login_key(value: str):
    text=unicodedata.normalize("NFD",str(value or ""))
    text="".join(c for c in text if unicodedata.category(c)!="Mn")
    return " ".join(text.casefold().strip().split())

def migrate_legacy_owner():
    """Importa el propietario ya existente del proyecto anterior sin cambiar su contraseña."""
    if not LEGACY_DB.exists():
        return
    with db() as con:
        if con.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0:
            return
    try:
        old=sqlite3.connect(LEGACY_DB)
        old.row_factory=sqlite3.Row
        rows=old.execute(
            "SELECT nomina,nombre,correo,password_hash,role,permiso,activo FROM usuarios WHERE activo=1"
        ).fetchall()
        old.close()
    except Exception:
        return
    for r in rows:
        role_raw=str(r["role"] or "").upper()
        permiso=str(r["permiso"] or "").lower()
        if role_raw=="OWNER" or "propietario" in permiso:
            username=str(r["nombre"] or r["nomina"] or "Propietario").strip()
            pwd=str(r["password_hash"] or "")
            if not pwd:
                continue
            with db() as con:
                con.execute(
                    "INSERT OR IGNORE INTO users(username,password_hash,role,store,active,created_at) VALUES(?,?,?,?,?,?)",
                    (username,pwd,"superadmin","",1,datetime.now().isoformat(timespec="seconds"))
                )
            break

def find_login_user(username: str):
    key=login_key(username)
    with db() as con:
        rows=con.execute("SELECT * FROM users WHERE active=1").fetchall()
    for row in rows:
        if login_key(row["username"])==key:
            return row

    # También acepta nómina, nombre o correo del usuario heredado.
    if LEGACY_DB.exists():
        try:
            old=sqlite3.connect(LEGACY_DB)
            old.row_factory=sqlite3.Row
            legacy=old.execute(
                "SELECT nomina,nombre,correo,password_hash,role,permiso,activo FROM usuarios WHERE activo=1"
            ).fetchall()
            old.close()
            for r in legacy:
                aliases=[r["nomina"],r["nombre"],r["correo"]]
                if any(login_key(a)==key for a in aliases if a):
                    # Asegurar que exista en la tabla web.
                    role_raw=str(r["role"] or "").upper()
                    permiso=str(r["permiso"] or "").lower()
                    role="superadmin" if (role_raw=="OWNER" or "propietario" in permiso) else "admin"
                    uname=str(r["nombre"] or r["nomina"] or username).strip()
                    with db() as con:
                        con.execute(
                            "INSERT OR IGNORE INTO users(username,password_hash,role,store,active,created_at) VALUES(?,?,?,?,?,?)",
                            (uname,str(r["password_hash"] or ""),role,"",1,datetime.now().isoformat(timespec="seconds"))
                        )
                        return con.execute("SELECT * FROM users WHERE username=? AND active=1",(uname,)).fetchone()
        except Exception:
            pass
    return None


def _session_user_row(request: Request):
    uid=request.session.get("uid")
    if not uid:
        return None
    with db() as con:
        row=con.execute("SELECT * FROM users WHERE id=? AND active=1",(uid,)).fetchone()
    if not row:
        request.session.clear()
        return None
    expected=int(row["session_version"] or 1) if "session_version" in row.keys() else 1
    actual=int(request.session.get("sv") or 0)
    if actual!=expected:
        request.session.clear()
        return None
    return row

def current_user(request: Request):
    row=_session_user_row(request)
    if not row:
        return None
    real_role=str(row["role"] or "")
    view_role=str(request.session.get("view_role") or "")
    preview_roles=("admin","director","tienda","colaborador_lenceria","colaborador_operativo")
    if real_role!="superadmin" or view_role not in preview_roles:
        view_role=""
    effective_role=view_role or real_role
    effective_store=str(row["store"] or "")
    if real_role=="superadmin" and view_role in ("tienda","colaborador_lenceria","colaborador_operativo"):
        requested=str(request.session.get("view_store") or "").strip()
        active={login_key(x):x for x in store_names(True)}
        effective_store=active.get(login_key(requested),"")
        if not effective_store:
            effective_store=(store_names(True) or list(PROJECT_STORES) or [""])[0]
            request.session["view_store"]=effective_store
    return {
        "id":row["id"],"username":row["username"],"role":effective_role,"store":effective_store,
        "real_role":real_role,"view_role":view_role,
        "view_store":str(request.session.get("view_store") or "") if real_role=="superadmin" else "",
        "can_preview_roles":real_role=="superadmin",
        "must_change_password":bool(row["must_change_password"]) if "must_change_password" in row.keys() else False,
    }
def require_user(request: Request, roles=None):
    u = current_user(request)
    if not u: raise HTTPException(401, "Sesión requerida")
    state=system_status().get("status","active")
    if state in ("suspended","deleted") and u.get("real_role")!="superadmin":
        raise HTTPException(423, "Operaciones Ropa está suspendido por el propietario")
    if roles and u["role"] not in roles: raise HTTPException(403, "No autorizado")
    return u

def require_real_superadmin(request: Request):
    row=_session_user_row(request)
    if not row:
        raise HTTPException(401,"Sesión requerida")
    if str(row["role"] or "")!="superadmin":
        raise HTTPException(403,"No autorizado")
    return row

def effective_store(user, requested="Compañía"):
    if user["role"] in ("tienda","colaborador","colaborador_lenceria","colaborador_operativo"):
        return user.get("store") or ""
    return requested or "Compañía"

def _week_rows(week: str | None):
    snaps = list(load_snapshots().values())
    weeks = sorted({str(s.get("week") or "") for s in snaps if s.get("week")}, reverse=True)
    selected = week or (weeks[0] if weeks else "")
    rows = [s for s in snaps if str(s.get("week") or "") == selected] if selected else snaps
    return selected, weeks, rows

def _sum(rows,key): return float(sum(float(r.get(key) or 0) for r in rows))

def _section_group_web(value: str) -> str:
    key=normalize_col(value)
    if "dama" in key: return "Dama"
    if "caballero" in key: return "Caballero"
    if any(x in key for x in ("nina","niña","nino","niño","beba","bebe","bebé","infantil")): return "Infantil"
    return "Sin sección"

def _section_summary(rows):
    """Consolida participación a nivel compañía usando los porcentajes publicados por cada PDF.

    Inventario se calcula directamente con existencia. Piezas y utilidad se ponderan
    con el SUG7 total de cada fuente para obtener una sola participación compañía,
    evitando sumar porcentajes de tiendas entre sí.
    """
    acc={}
    total_company_vpd=sum(float(s.get("vpd") or 0) for s in rows)
    total_company_exist=sum(float(s.get("existence") or 0) for s in rows)

    # métricas absolutas desde las filas de sección ya normalizadas
    for snap in rows:
        for r in snap.get("sections",[]) or []:
            sec=str(r.get("Sección") or r.get("Sección detalle") or "Sin sección")
            if sec.lower().startswith("total"): continue
            d=acc.setdefault(sec,{"section":sec,"existence":0.0,"suggested":0.0,"capacity":0.0,"floor":0.0,"warehouse":0.0,
                                  "_pieces_num":0.0,"_utility_num":0.0,"_reported_weight":0.0})
            d["existence"]+=float(r.get("Existencia") or 0); d["suggested"]+=float(r.get("VPD") or 0)
            d["capacity"]+=float(r.get("Curva") or 0); d["floor"]+=float(r.get("Piso") or 0); d["warehouse"]+=float(r.get("Bodega") or 0)

    # participaciones reportadas por tienda; Infantil suma Niña/Niño/Beba/Bebé
    for snap in rows:
        weight=float(snap.get("vpd") or 0)
        grouped={}
        for r in ((snap.get("breakdowns") or {}).get("section") or []):
            sec=_section_group_web(r.get("label") or r.get("section") or "")
            g=grouped.setdefault(sec,{"pieces":0.0,"utility":0.0})
            g["pieces"]+=float(r.get("pieces_share") or 0)
            g["utility"]+=float(r.get("utility_share") or 0)
        for sec,shares in grouped.items():
            d=acc.setdefault(sec,{"section":sec,"existence":0.0,"suggested":0.0,"capacity":0.0,"floor":0.0,"warehouse":0.0,
                                  "_pieces_num":0.0,"_utility_num":0.0,"_reported_weight":0.0})
            if weight>0:
                d["_pieces_num"] += weight * shares["pieces"] / 100.0
                d["_utility_num"] += weight * shares["utility"] / 100.0
                d["_reported_weight"] += weight

    for d in acc.values():
        d["ddi"]=d["existence"]/d["suggested"] if d["suggested"] else 0
        d["occupancy"]=d["existence"]/d["capacity"]*100 if d["capacity"] else 0
        d["part_inventory"]=d["existence"]/total_company_exist*100 if total_company_exist else 0
        if total_company_vpd:
            d["part_pieces"]=d["_pieces_num"]/total_company_vpd*100 if d["_reported_weight"] else d["suggested"]/total_company_vpd*100
            d["utility"]=d["_utility_num"]/total_company_vpd*100 if d["_reported_weight"] else None
        else:
            d["part_pieces"],d["utility"]=0,None
        for k in ("_pieces_num","_utility_num","_reported_weight"): d.pop(k,None)
    order={"Dama":0,"Caballero":1,"Infantil":2,"Sin sección":9}
    return sorted(acc.values(),key=lambda x:(order.get(x["section"],8),x["section"]))

def _location_summary(rows):
    acc={}
    for snap in rows:
        for r in snap.get("locations",[]) or []:
            loc=str(r.get("Ubicación") or r.get("Ubicación detalle") or "Sin ubicación")
            if loc.lower().startswith("total"): continue
            d=acc.setdefault(loc,{"location":loc,"existence":0.0,"suggested":0.0,"capacity":0.0,"floor":0.0,"warehouse":0.0})
            d["existence"]+=float(r.get("Existencia") or 0); d["suggested"]+=float(r.get("VPD") or 0)
            d["capacity"]+=float(r.get("Curva") or 0); d["floor"]+=float(r.get("Piso") or 0); d["warehouse"]+=float(r.get("Bodega") or 0)
    for d in acc.values():
        d["ddi"]=d["existence"]/d["suggested"] if d["suggested"] else 0
        d["occupancy"]=d["existence"]/d["capacity"]*100 if d["capacity"] else 0
    return sorted(acc.values(),key=lambda x:-x["suggested"])

def _model_rows(rows, slow=False):
    """
    Ranking consolidado por modelo.

    - Lentos: usa exclusivamente el escenario real 'Baja rotación'.
    - Campeones: usa Sugerido/VPD como fuente principal y complementa candidatos
      con Utilidad/Baja rotación cuando un PDF no publicó tabla de Sugerido para
      Caballero o Infantil. Para evitar doble conteo entre escenarios se toma
      un único registro por tienda + ID_ART, conservando el VPD real disponible.
    """
    acc={}
    investment={}

    for snap in rows:
        for r in snap.get("model_rankings",[]) or []:
            if r.get("scenario")!="Inversión":
                continue
            ident=str(r.get("article_id") or "").strip()
            store=str(r.get("store") or snap.get("store") or "").strip()
            if ident:
                investment[(login_key(store),ident)]=max(
                    investment.get((login_key(store),ident),0.0),
                    float(r.get("investment") or 0)
                )

    # Candidatos por tienda/modelo para no sumar el mismo modelo varias veces
    # cuando aparece en distintas tablas del mismo PDF.
    store_model={}
    preferred={"Sugerido / VPD":3,"Utilidad":2,"Baja rotación":1}
    for snap in rows:
        snap_store=str(snap.get("store") or "")
        for r in snap.get("model_rankings",[]) or []:
            scenario=str(r.get("scenario") or "")
            if slow:
                if scenario!="Baja rotación":
                    continue
            else:
                if scenario not in preferred:
                    continue
            ident=str(r.get("article_id") or "").strip()
            if not ident:
                continue
            store=str(r.get("store") or snap_store).strip()
            key=(login_key(store),ident)
            candidate={
                "id_art":ident,
                "model":r.get("model") or ident,
                "brand":r.get("brand") or "",
                "section":_norm_section_name(r.get("world") or r.get("world_detail") or ""),
                "rubro":r.get("subcategory") or "",
                "suggested":float(r.get("vpd") or 0),
                "existence":float(r.get("existence") or (float(r.get("floor") or 0)+float(r.get("warehouse") or 0))),
                "floor":float(r.get("floor") or 0),
                "warehouse":float(r.get("warehouse") or 0),
                "utility":float(r.get("utility_share") or 0),
                "investment":investment.get(key,0.0),
                "_priority":preferred.get(scenario,1),
                "store":store,
            }
            current=store_model.get(key)
            if current is None:
                store_model[key]=candidate
            else:
                # Preferir la tabla Sugerido/VPD; si no, conservar el registro
                # que tenga mayor información real.
                score=(candidate["_priority"],candidate["suggested"],candidate["existence"])
                oldscore=(current["_priority"],current["suggested"],current["existence"])
                if score>oldscore:
                    store_model[key]=candidate

    for d0 in store_model.values():
        ident=d0["id_art"]
        d=acc.setdefault(ident,{
            "id_art":ident,"model":d0["model"],"brand":d0["brand"],
            "section":d0["section"],"rubro":d0["rubro"],
            "suggested":0.0,"existence":0.0,"floor":0.0,"warehouse":0.0,
            "investment":0.0,"utility":0.0,"stores":set()
        })
        d["suggested"]+=d0["suggested"]
        d["existence"]+=d0["existence"]
        d["floor"]+=d0["floor"]
        d["warehouse"]+=d0["warehouse"]
        d["investment"]+=d0["investment"]
        d["utility"]+=d0["utility"]
        if d0["store"]:
            d["stores"].add(d0["store"])

    vals=[]
    for ident,d in acc.items():
        d["ddi"]=d["existence"]/d["suggested"] if d["suggested"] else 0
        d["store_count"]=len(d.pop("stores"))
        vals.append(d)

    if slow:
        vals.sort(key=lambda x:(x["suggested"],-x["existence"],x["id_art"]))
        return vals[:20]

    vals.sort(key=lambda x:(-x["suggested"],-x["existence"],x["id_art"]))
    return vals[:50]

_OPS_DATA_CACHE={"stamp":None,"data":None}
_OPS_META_CACHE={"stamp":None,"data":None}
OPS_RECOVERY_CACHE_FILE = DATA_ROOT / "operaciones_recovery_fifo_cache.json"
OPS_META_CACHE_FILE = DATA_ROOT / "operaciones_meta_cache.json"
_OPS_COMPACTION_LOCK=threading.Lock()
_OPS_LEGACY_COMPACT_MIN_BYTES=32*1024*1024


def _compact_legacy_operations_file():
    """Elimina arreglos históricos redundantes sin cargar el JSON completo."""
    if not OPS_FILE.exists():
        return
    try:
        with OPS_FILE.open("rb") as stream:
            prefix=stream.read(8192)
        match=re.search(rb'"parser_version"\s*:\s*(\d+)',prefix)
        if match and int(match.group(1))>=OPERATIONS_PARSER_VERSION:
            return
        if OPS_FILE.stat().st_size < _OPS_LEGACY_COMPACT_MIN_BYTES:
            return
    except Exception:
        return

    with _OPS_COMPACTION_LOCK:
        try:
            with OPS_FILE.open("rb") as stream:
                prefix=stream.read(8192)
            match=re.search(rb'"parser_version"\s*:\s*(\d+)',prefix)
            if match and int(match.group(1))>=OPERATIONS_PARSER_VERSION:
                return

            import ijson
            from ijson.common import ObjectBuilder

            allowed={
                "parser_version","rows","recovery_fifo","uploaded_at","uploaded_by","source_file",
                "sheets_all","operational_sheet","operational_sheets","sheets_used","monthly_sheets",
                "op_columns","op_columns_by_sheet","missing_columns_by_sheet","weeks","commercial_weeks",
                "months","meta_index","errors","rejected_rows","data_issues","duplicate_rows_removed",
                "migration_at",
            }
            result={};current="";builder=None;depth=0
            with OPS_FILE.open("rb") as stream:
                for prefix,event,value in ijson.parse(stream,use_float=True):
                    if prefix=="" and event=="map_key":
                        current=str(value);builder=None;depth=0
                        continue
                    if current not in allowed:
                        continue
                    if prefix!=current and not prefix.startswith(current+"."):
                        continue
                    if builder is None:
                        builder=ObjectBuilder();builder.event(event,value)
                        if event in ("start_map","start_array"):
                            depth=1
                        else:
                            result[current]=builder.value;builder=None
                        continue
                    builder.event(event,value)
                    if event in ("start_map","start_array"):depth+=1
                    elif event in ("end_map","end_array"):
                        depth-=1
                        if depth==0:
                            result[current]=builder.value;builder=None

            result["parser_version"]=OPERATIONS_PARSER_VERSION
            if not isinstance(result.get("recovery_fifo"),list):
                raise ValueError("La base antigua no contiene FIFO precalculado; se conserva sin cambios")
            result["storage_compacted_at"]=datetime.now().isoformat(timespec="seconds")
            temp_path=OPS_FILE.with_suffix(".compact.tmp")
            temp_path.write_text(_safe_json_dump(result),encoding="utf-8")
            temp_path.replace(OPS_FILE)
            gc.collect()
            print("[V47] Base operativa compactada: se eliminaron arreglos diarios redundantes.")
        except Exception as exc:
            print(f"[V47] No se pudo compactar la base operativa: {type(exc).__name__}: {exc}")

def load_ops():
    # Nunca compactar/migrar aquí. Esta función también se usa desde peticiones
    # ligeras de la interfaz y reconstruir un JSON legado de cientos de MB en
    # ese momento puede duplicar la memoria y provocar que Render reinicie.
    # Los archivos nuevos se normalizan de forma atómica en el trabajo de carga.
    if not OPS_FILE.exists():
        _OPS_DATA_CACHE["stamp"]=None
        _OPS_DATA_CACHE["data"]={"rows":[],"uploaded_at":None}
        return _OPS_DATA_CACHE["data"]
    try:
        stamp=OPS_FILE.stat().st_mtime_ns
    except Exception:
        stamp=None
    if _OPS_DATA_CACHE.get("stamp")==stamp and isinstance(_OPS_DATA_CACHE.get("data"),dict):
        return _OPS_DATA_CACHE["data"]
    try:
        data=json.loads(OPS_FILE.read_text(encoding="utf-8"))
        # Actualiza en memoria la base publicada al 24/11 sin exigir nueva carga.
        # No se modifica ni se vuelve a escribir el Excel original.
        _apply_recorridos_rule(data.get("rows") or [])
        _OPS_DATA_CACHE["stamp"]=stamp
        _OPS_DATA_CACHE["data"]=data
        return data
    except Exception:
        return {"rows":[],"uploaded_at":None}

def _ops_source_stamp():
    try:
        return OPS_FILE.stat().st_mtime_ns if OPS_FILE.exists() else 0
    except Exception:
        return 0


def _build_operations_meta(data: dict, stamp: int=0):
    rows=list(data.get("rows",[]) or [])
    embedded=data.get("meta_index") if isinstance(data.get("meta_index"),dict) else {}

    dates=list(embedded.get("available_dates") or [])
    weeks=list(embedded.get("available_weeks") or data.get("weeks") or [])
    months=list(embedded.get("available_months") or data.get("months") or [])
    stores=list(embedded.get("stores") or [])
    areas=list(embedded.get("areas") or [])
    activities=list(embedded.get("activities") or [])

    # Compatibilidad con archivos ya publicados antes de V38: sólo se recorre
    # la base una vez para construir este índice liviano y después se reutiliza.
    if not dates:
        dates=sorted({str(r.get("date")) for r in rows if r.get("date")})
    if not weeks:
        weeks=sorted({
            f"{int(r.get('year_iso'))}-W{int(r.get('week_iso')):02d}"
            for r in rows if r.get("year_iso") and r.get("week_iso")
        })
    if not months:
        months=sorted({str(r.get("month") or str(r.get("date") or "")[:7]) for r in rows if r.get("month") or r.get("date")})
    if not stores:
        stores=sorted({str(r.get("store") or "").strip() for r in rows if str(r.get("store") or "").strip()})
    if not areas:
        areas=sorted({str(r.get("area") or "").strip() for r in rows if str(r.get("area") or "").strip()})
    if not activities:
        activities=sorted({str(r.get("activity") or "").strip() for r in rows if str(r.get("activity") or "").strip()})

    return {
        "source_stamp":stamp,
        "available":bool(rows or data.get("recovery_fifo") or data.get("commercial_daily")),
        "uploaded_at":data.get("uploaded_at"),
        "source_file":data.get("source_file","") or "",
        "operational_sheet":data.get("operational_sheet","") or "",
        "operational_sheets":data.get("operational_sheets",[]) or [],
        "monthly_sheets":data.get("monthly_sheets",[]) or [],
        "duplicate_rows_removed":int(data.get("duplicate_rows_removed") or 0),
        "available_dates":dates,
        "available_weeks":weeks,
        "available_months":months,
        "areas_available":areas,
        "activities_available":activities,
        "stores_detected":stores,
        "parser_version":int(data.get("parser_version") or 0),
        "valid_records":len(rows),
        "rejected_records":len(data.get("rejected_rows") or []),
    }


def load_operations_meta():
    stamp=_ops_source_stamp()
    if _OPS_META_CACHE.get("stamp")==stamp and isinstance(_OPS_META_CACHE.get("data"),dict):
        return _OPS_META_CACHE["data"]

    # Arranque rápido: leer primero el archivo de metadatos, que es pequeño.
    try:
        if OPS_META_CACHE_FILE.exists():
            cached=json.loads(OPS_META_CACHE_FILE.read_text(encoding="utf-8"))
            if int(cached.get("source_stamp") or 0)==int(stamp):
                _OPS_META_CACHE["stamp"]=stamp
                _OPS_META_CACHE["data"]=cached
                return cached
    except Exception:
        pass

    # Una base legada grande puede no tener todavía el índice liviano. No debe
    # cargarse ni compactarse dentro de /api/operations/meta: esa ruta se llama
    # al abrir la pantalla de carga y debe responder de inmediato. La próxima
    # carga en segundo plano publicará el índice completo sin perder el archivo
    # vigente mientras procesa.
    try:
        if OPS_FILE.exists() and OPS_FILE.stat().st_size >= _OPS_LEGACY_COMPACT_MIN_BYTES:
            meta={
                "source_stamp":stamp,
                "available":True,
                "uploaded_at":None,
                "source_file":"Base operativa vigente",
                "operational_sheet":"",
                "operational_sheets":[],
                "monthly_sheets":[],
                "duplicate_rows_removed":0,
                "available_dates":[],
                "available_weeks":[],
                "available_months":[],
                "areas_available":[],
                "activities_available":[],
                "stores_detected":[],
                "parser_version":0,
                "valid_records":0,
                "rejected_records":0,
                "metadata_pending":True,
            }
            _OPS_META_CACHE["stamp"]=stamp
            _OPS_META_CACHE["data"]=meta
            return meta
    except Exception:
        pass

    data=load_ops()
    meta=_build_operations_meta(data,stamp)
    _OPS_META_CACHE["stamp"]=stamp
    _OPS_META_CACHE["data"]=meta
    try:
        OPS_META_CACHE_FILE.write_text(_safe_json_dump(meta),encoding="utf-8")
    except Exception:
        pass
    return meta


def _clear_operations_caches(clear_meta_file: bool=False):
    _OPS_RESPONSE_CACHE.clear()
    _OPS_DATA_CACHE["stamp"]=None
    _OPS_DATA_CACHE["data"]=None
    _OPS_META_CACHE["stamp"]=None
    _OPS_META_CACHE["data"]=None
    if clear_meta_file:
        try: OPS_META_CACHE_FILE.unlink(missing_ok=True)
        except Exception: pass


def normalize_col(s):
    import unicodedata
    s=unicodedata.normalize("NFKD",str(s)).encode("ascii","ignore").decode().lower().strip()
    return " ".join(s.replace("_"," ").split())

def _excel_engine_candidates(path: Path):
    return ["calamine", "openpyxl"] if path.suffix.lower()==".xlsx" else ["calamine", "xlrd"]

def _read_excel_sheets_robust(path: Path):
    last=None
    for engine in _excel_engine_candidates(path):
        try:
            return pd.read_excel(path,sheet_name=None,engine=engine)
        except Exception as exc:
            last=exc
    raise ValueError(f"No fue posible abrir el Excel ({path.suffix}). Detalle: {last}")

def _detect_header(raw: pd.DataFrame) -> int:
    keys=("actividad","numero de piezas","número de piezas","piezas","tienda","fecha","nombre","recorridos")
    best=(0,-1)
    for i,row in raw.head(25).iterrows():
        vals=[normalize_col(v) for v in row.tolist() if str(v)!="nan"]
        score=sum(any(k in v for k in keys) for v in vals)
        if score>best[1]: best=(int(i),score)
    return best[0]


def _safe_date_iso(value):
    # En lectura XML las fechas de Excel llegan como seriales numéricos.
    try:
        numeric=float(value)
    except Exception:
        numeric=None
    if numeric is not None and math.isfinite(numeric) and 20000 <= numeric <= 100000:
        dt=pd.to_datetime(numeric,unit="D",origin="1899-12-30",errors="coerce")
    elif isinstance(value,str) and re.fullmatch(r"\s*\d{1,2}[/-]\d{1,2}[/-]\d{4}\s*",value):
        # En Excel mexicano 01/10/2026 significa primero de octubre.
        dt=pd.to_datetime(value,dayfirst=True,errors="coerce")
    else:
        dt=pd.to_datetime(value,errors="coerce")
    if pd.isna(dt) and value is not None:
        text=normalize_col(value)
        weekdays=("lunes","martes","miercoles","jueves","viernes","sabado","domingo")
        for wd in weekdays:
            text=re.sub(rf"^{wd},?\s*","",text)
        month_map={
            "enero":"01","febrero":"02","marzo":"03","abril":"04","mayo":"05","junio":"06",
            "julio":"07","agosto":"08","septiembre":"09","setiembre":"09","octubre":"10",
            "noviembre":"11","diciembre":"12"
        }
        m=re.search(r"\b(\d{1,2})\s+de\s+([a-z]+)\s+de\s+(\d{4})\b",text)
        if m and m.group(2) in month_map:
            dt=pd.to_datetime(f"{m.group(3)}-{month_map[m.group(2)]}-{int(m.group(1)):02d}",errors="coerce")
    if pd.isna(dt):
        return "", None, None, ""
    iso=dt.isocalendar()
    return dt.date().isoformat(), int(iso.week), int(iso.year), dt.strftime("%Y-%m")

def _detect_operational_sheets(names):
    """Todas las hojas operativas cuyo nombre normalizado inicia con Resultados [de] productividad."""
    out=[]
    for name in names:
        key=normalize_col(name)
        if key.startswith("resultados productividad") or key.startswith("resultados de productividad"):
            out.append(name)
    return out

def _detect_operational_sheet(names):
    # Compatibilidad con llamadas antiguas.
    sheets=_detect_operational_sheets(names)
    return sheets[0] if sheets else None

def _monthly_sheet_name(name):
    key=normalize_col(name)
    months=("enero","febrero","marzo","abril","mayo","junio","julio","agosto","septiembre","octubre","noviembre","diciembre")
    return any(m in key for m in months) and ("26" in key or "2026" in key)

def _normalize_store_value(value):
    text=str(value or "").strip()
    if text.lower() in ("nan","none"):
        return ""
    try:
        from commercial.parsers import canon_store
        return canon_store(text)
    except Exception:
        return text


def _clean_text(value):
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass
    text=" ".join(str(value).split()).strip()
    return "" if normalize_col(text) in ("nan","none") else text


def _clean_occurrence(value):
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass
    if isinstance(value,(int,np.integer)):
        return str(int(value))
    if isinstance(value,(float,np.floating)) and math.isfinite(float(value)) and float(value).is_integer():
        return str(int(value))
    text=str(value).strip()
    if normalize_col(text) in ("nan","none"):
        return ""
    if re.fullmatch(r"\d+\.0+",text):
        return text.split(".",1)[0]
    return text


# Nombres equivalentes inequívocos de las dos etapas, no coincidencias
# por fragmentos (p. ej. "reubicación de mesas").
_STAGE_EXACT_ALIASES = {
    "acondicionado": "Acondicionado", "acondicionar": "Acondicionado",
    "acondicionamiento": "Acondicionado", "habilitado": "Acondicionado",
    "habilitar": "Acondicionado", "habilitacion": "Acondicionado",
    "habilitacion de mercancia": "Acondicionado", "habilitacion de mercancias": "Acondicionado",
    "habilitacion de piezas": "Acondicionado",
    "ubicado": "Ubicado", "ubicar": "Ubicado", "ubicacion": "Ubicado",
    "ubicacion de mercancia": "Ubicado", "ubicacion de mercancias": "Ubicado",
    "ubicacion de piezas": "Ubicado",
}


def _activity_class(value):
    original=" ".join(str(value or "").split()).strip()
    n=normalize_col(original)
    if "recoleccion" in n and "muerto" in n:
        return "Recolección de muertos"
    if "mantenimiento" in n and "mesa" in n:
        return "Mantenimiento Mesas"
    if n in _STAGE_EXACT_ALIASES:
        return _STAGE_EXACT_ALIASES[n]
    if "acondicion" in n or "habilitad" in n or n.startswith("habilitar"):
        return "Acondicionado"
    if n=="ubicado" or n.startswith("ubicar") or " ubicado" in f" {n}":
        return "Ubicado"
    return original


def _reconcile_operational_stage(row):
    """Reconocer alias inequívocos en filas publicadas sin volver a cargar Excel.

    Mantener los importes de etapas ya reconocidos. Sólo completar registros
    sin etapa que tienen un nombre válido, no reclasificar otras actividades.
    Nunca convertir una entrada de mercancía en productividad de las etapas.
    """
    if any(float(row.get(k) or 0) != 0 for k in (
        "acondicionado", "ubicado", "recolectadas", "muertos", "cajas", "probador",
        "sistema_devoluciones", "sin_clasificar",
    )):
        return row
    names = {_STAGE_EXACT_ALIASES.get(normalize_col(row.get(k) or ""))
             for k in ("activity", "activity_original")}
    names.discard(None)
    if len(names) != 1:
        return row
    pieces = float(row.get("pieces") or 0)
    if not math.isfinite(pieces) or pieces == 0:
        return row
    stage = names.pop()
    fixed = dict(row)
    fixed["activity"] = stage
    fixed["acondicionado"] = pieces if stage == "Acondicionado" else 0.0
    fixed["ubicado"] = pieces if stage == "Ubicado" else 0.0
    fixed["productividad"] = pieces
    return fixed


def _stage_pieces(row):
    """La misma cantidad usada en las columnas Acondicionado y Ubicado."""
    return float(row.get("acondicionado") or 0) + float(row.get("ubicado") or 0)


def _is_floor_dead_collection(value):
    """Alias real de captura: Muertos de Piso de Venta es recolección de origen.

    Clasificado/Acondicionado/Ubicado NO son nuevos ingresos y no se agregan.
    """
    normalized=normalize_col(value)
    return ("muertos de piso" in normalized or "muertos piso" in normalized)


def _motive_class(value):
    original=" ".join(str(value or "").split()).strip()
    n=normalize_col(original)
    if "muerto" in n:
        return "Muertos"
    if "probador" in n or "aduana" in n:
        return "Probador"
    if "caja" in n:
        return "Cajas"
    if "sistema" in n or "devolucion" in n or re.search(r"(^|\s)dev($|\s)",n):
        return "Sistema/Devoluciones"
    return "Sin clasificar"


def _time_to_minutes(value):
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    if isinstance(value,datetime):
        return value.hour*60+value.minute+value.second/60
    if hasattr(value,"hour") and hasattr(value,"minute"):
        return value.hour*60+value.minute+getattr(value,"second",0)/60
    if isinstance(value,(float,int,np.floating,np.integer)) and 0 <= float(value) < 1:
        return float(value)*24*60
    text=str(value).strip()
    m=re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$",text)
    if not m:
        return None
    h,mi,se=int(m.group(1)),int(m.group(2)),int(m.group(3) or 0)
    if h>23 or mi>59 or se>59:
        return None
    return h*60+mi+se/60


def _duration_hours(start,end):
    a=_time_to_minutes(start); b=_time_to_minutes(end)
    if a is None or b is None:
        return None
    if b<a:
        b+=24*60
    hours=(b-a)/60
    return hours if 0 <= hours <= 24 else None



def _staff_lookup_from_template(path: Path, sheet_names):
    """Mapa de nómina y alias abreviados -> nombre completo usando la hoja Plantilla."""
    plantilla=next((s for s in sheet_names if normalize_col(s)=="plantilla"),None)
    by_nomina={}; by_store_alias={}
    if not plantilla:
        return {"by_nomina":by_nomina,"by_store_alias":by_store_alias}
    frame=None
    for engine in _excel_engine_candidates(path):
        try:
            frame=pd.read_excel(path,sheet_name=plantilla,engine=engine)
            break
        except Exception:
            pass
    if frame is None or frame.empty:
        return {"by_nomina":by_nomina,"by_store_alias":by_store_alias}
    frame.columns=[str(c).strip() for c in frame.columns]
    cols={normalize_col(c):c for c in frame.columns}
    c_store=cols.get("tienda"); c_name=cols.get("nombre"); c_nom=cols.get("nomina") or cols.get("nómina")
    if not c_name:
        return {"by_nomina":by_nomina,"by_store_alias":by_store_alias}
    for _,r in frame.iterrows():
        full=_clean_text(r.get(c_name)); store=_normalize_store_value(r.get(c_store)) if c_store else ""
        nom=_clean_occurrence(r.get(c_nom)) if c_nom else ""
        if not full: continue
        if nom: by_nomina[nom]=full
        nfull=normalize_col(full)
        tokens=[t for t in nfull.split() if len(t)>=3]
        aliases=set(tokens)
        if tokens:
            aliases.add(tokens[0])
            aliases.add(tokens[-1])
        # nombres compuestos frecuentes: 'del rosario', 'maria teresa', etc.
        for i in range(len(tokens)-1): aliases.add(tokens[i]+" "+tokens[i+1])
        for alias in aliases:
            by_store_alias.setdefault((normalize_col(store),alias),set()).add(full)
    return {"by_nomina":by_nomina,"by_store_alias":by_store_alias}


def _resolve_staff_name(raw_name, store, lookup):
    text=_clean_text(raw_name)
    if not text: return ""
    # Formato de Resultados productividad 2: "138550, Nombre Completo"
    cleaned=text.strip('"').strip()
    m=re.match(r"^\s*(\d+)\s*[,;\-]\s*(.+?)\s*$",cleaned)
    if m:
        nom=m.group(1); supplied=_clean_text(m.group(2))
        return lookup.get("by_nomina",{}).get(nom) or supplied
    if re.fullmatch(r"\d+",cleaned):
        return lookup.get("by_nomina",{}).get(cleaned) or cleaned
    key=normalize_col(cleaned); st=normalize_col(store)
    # Si ya parece nombre completo, conservarlo.
    if len(key.split())>=2:
        return cleaned
    candidates=[]
    for (kst,alias),names in lookup.get("by_store_alias",{}).items():
        if kst!=st: continue
        if alias==key or alias.startswith(key) or key.startswith(alias):
            candidates.extend(list(names))
    uniq=sorted(set(candidates))
    return uniq[0] if len(uniq)==1 else cleaned

# V459: desde 2026-11-23 los recorridos se detectan por D=Recorrido y
# F=Muertos de Piso de Venta, sin depender del 1 de la columna K.
_RECORRIDOS_BY_ACTIVITY_FROM = "2026-11-23"


def _apply_recorridos_rule(rows):
    """Conservar regla histórica hasta 22/11; desde 23/11 contar 1 por ocurrencia.

    Distintos motivos (G) pueden ocupar varias filas de un mismo recorrido.
    No se modifican cantidades, actividades ni otros indicadores.
    Idempotente: se ejecuta al importar y al consultar la base vigente.
    """
    seen = set()
    corrected = 0
    for idx, row in enumerate(rows):
        date = str(row.get("date") or "")[:10]
        if date < _RECORRIDOS_BY_ACTIVITY_FROM:
            continue
        table = normalize_col(row.get("table") or "")
        activity = normalize_col(row.get("activity_original") or row.get("activity") or "")
        qualifying = (table == "recorrido" and activity == "muertos de piso de venta")
        if qualifying:
            store = normalize_col(row.get("store") or "")
            occurrence = _clean_occurrence(row.get("occurrence"))
            if occurrence:
                event = (store, date, occurrence)
            else:
                # Sin Ocurrencia no fusionar filas no relacionadas:
                # utilizar marca de captura sólo si el Excel la conserva.
                capture = str(row.get("capture_timestamp") or "").strip()
                event = (store, date, capture) if capture else ("row", idx)
            new_value = 0.0 if event in seen else 1.0
            seen.add(event)
        else:
            new_value = 0.0
        if float(row.get("recorridos") or 0) != new_value:
            row["recorridos"] = new_value
            corrected += 1
    return corrected


def _dedupe_operational_rows(rows):
    """Elimina sólo filas completamente iguales a nivel operativo; occurrence por sí solo nunca deduplica piezas."""
    seen=set(); out=[]; removed=0
    for r in rows:
        key=(
            r.get("store",""),r.get("date",""),r.get("occurrence",""),
            normalize_col(r.get("activity_original",r.get("activity",""))),
            normalize_col(r.get("area","")),float(r.get("pieces") or 0),
            str(r.get("start_time") or ""),str(r.get("end_time") or ""),
            normalize_col(r.get("name","")),normalize_col(r.get("reason","")),
            normalize_col(r.get("table","")),float(r.get("recorridos") or 0),
        )
        if key in seen:
            removed+=1
            continue
        seen.add(key); out.append(r)
    return out,removed

def _read_operational_sheet(path: Path, sheet: str, staff_lookup=None):
    last_error=None
    df=None
    for engine in _excel_engine_candidates(path):
        try:
            df=pd.read_excel(path,sheet_name=sheet,engine=engine)
            break
        except Exception as exc:
            last_error=exc
    if df is None:
        raise ValueError(f"No se pudo abrir la hoja operativa '{sheet}': {last_error}")
    df.columns=[str(c).replace("\x00","").strip() for c in df.columns]

    normalized={normalize_col(c):c for c in df.columns}
    header_tokens=("fecha s","fecha","occurrence","ocurrencia","ocurrense","tienda","ubicacion","tabla","actividad realizada","area",
                   "numero de piezas","hora inicio","hora fin","nombre","nomina","motivo de ingreso","ingreso al area de acondicionado","recorridos")
    if sum(1 for t in header_tokens if normalize_col(t) in normalized) < 4:
        raw=None
        for engine in _excel_engine_candidates(path):
            try:
                raw=pd.read_excel(path,sheet_name=sheet,header=None,engine=engine)
                break
            except Exception:
                pass
        if raw is not None and not raw.empty:
            best_row=0; best_score=-1
            for i in range(min(25,len(raw))):
                vals=[normalize_col(v) for v in raw.iloc[i].tolist()]
                score=sum(any(tok==v or tok in v for tok in header_tokens) for v in vals if v)
                if score>best_score:
                    best_score=score; best_row=i
            if best_score>=4:
                headers=[]; seen={}
                for j,v in enumerate(raw.iloc[best_row].tolist()):
                    name=str(v).replace("\x00","").strip()
                    if not name or name.lower()=="nan": name=f"Columna {j+1}"
                    base=name; n=2
                    while name in seen:
                        name=f"{base} {n}"; n+=1
                    seen[name]=1; headers.append(name)
                df=raw.iloc[best_row+1:].copy(); df.columns=headers; df=df.dropna(how="all")

    rename={}
    for c in df.columns:
        cl=normalize_col(c)
        if cl in ("occurrence","ocurrencia","ocurrense"):
            rename[c]="Ocurrencia"
        elif cl in ("tienda","sucursal","ubicacion","ubicación"):
            rename[c]="Tienda"
        elif cl=="fecha":
            rename[c]="Fecha"
        elif cl in ("fecha s","fechas","fecha base"):
            rename[c]="Fecha s"
        elif cl=="tabla":
            rename[c]="Tabla"
        elif cl in ("actividad realizada","actividad"):
            rename[c]="Actividad Realizada"
        elif cl=="area":
            rename[c]="Área"
        elif cl in ("numero de piezas","piezas","pzas","cantidad"):
            rename[c]="Número de Piezas"
        elif cl in ("hora inicio","hora de inicio","inicio"):
            rename[c]="Hora Inicio"
        elif cl in ("hora fin","hora de fin","fin"):
            rename[c]="Hora Fin"
        elif cl in ("nombre","usuario","colaborador","nombre real","nombre colaborador","nomina") or cl.startswith("nomb"):
            if "Nombre" not in rename.values(): rename[c]="Nombre"
        elif cl in ("motivo de ingreso","motivo","ingreso al area de acondicionado","ingreso al area acondicionado"):
            rename[c]="Motivo de ingreso"
        elif cl in ("recorridos","recorrido","rec"):
            rename[c]="RECORRIDOS"
    df=df.rename(columns=rename)
    df=df.loc[:,~df.columns.duplicated()]

    original_columns=list(df.columns)
    required=["Fecha s","Fecha","Ocurrencia","Tienda","Tabla","Actividad Realizada","Área",
              "Número de Piezas","Hora Inicio","Hora Fin","Nombre","Motivo de ingreso","RECORRIDOS"]
    missing_columns=[c for c in required if c not in df.columns]
    for col in missing_columns: df[col]=np.nan

    rows=[]; rejected=[]; issues=[]
    for row_index,r in df.iterrows():
        act_original=_clean_text(r.get("Actividad Realizada"))
        activity=_activity_class(act_original)
        reason=_clean_text(r.get("Motivo de ingreso"))
        store=_normalize_store_value(r.get("Tienda"))
        occ=_clean_occurrence(r.get("Ocurrencia"))
        name=_resolve_staff_name(r.get("Nombre"),store,staff_lookup or {"by_nomina":{},"by_store_alias":{}})
        area=_clean_text(r.get("Área"))
        table=_clean_text(r.get("Tabla"))
        start_time=r.get("Hora Inicio"); end_time=r.get("Hora Fin")

        # Fecha principal: la columna Fecha de la captura; Fecha s es respaldo operativo.
        raw_date=r.get("Fecha")
        if raw_date is None or pd.isna(raw_date): raw_date=r.get("Fecha s")
        date_iso,week_iso,year_iso,month_key=_safe_date_iso(raw_date)

        pcs_raw=pd.to_numeric(r.get("Número de Piezas"),errors="coerce")
        has_identity=bool(act_original or reason or store or occ or name or table)
        if not has_identity: continue

        row_errors=[]
        if not store: row_errors.append("Tienda vacía")
        if not date_iso: row_errors.append("Fecha inválida")
        if pd.isna(pcs_raw): row_errors.append("Número de Piezas no numérico")
        if not act_original: row_errors.append("Actividad Realizada vacía")
        if row_errors:
            rejected.append({"sheet":sheet,"row":int(row_index)+2,"store":store,"occurrence":occ,
                             "activity":act_original,"reason":reason,"errors":row_errors})
            continue

        pcs=float(pcs_raw)
        if not math.isfinite(pcs):
            rejected.append({"sheet":sheet,"row":int(row_index)+2,"store":store,"occurrence":occ,
                             "activity":act_original,"reason":reason,"errors":["Número de Piezas no finito"]})
            continue

        is_recorrido_table="recorrido" in normalize_col(table)
        if not occ and date_iso < _RECORRIDOS_BY_ACTIVITY_FROM:
            issues.append({"sheet":sheet,"row":int(row_index)+2,"store":store,"activity":act_original,
                           "warning":"Ocurrencia vacía; la fila suma piezas pero no cuenta como recorrido."})

        is_recoleccion=(activity=="Recolección de muertos" or _is_floor_dead_collection(act_original))
        is_ingreso=(normalize_col(act_original)=="ingreso")
        is_operational_input=is_recoleccion or is_ingreso
        motive=_motive_class(reason) if is_operational_input else "No aplica"
        muertos=pcs if is_operational_input and motive=="Muertos" else 0.0
        probador=pcs if is_operational_input and motive=="Probador" else 0.0
        cajas=pcs if is_operational_input and motive=="Cajas" else 0.0
        sistema_devoluciones=pcs if is_operational_input and motive=="Sistema/Devoluciones" else 0.0
        sin_clasificar=pcs if is_operational_input and motive=="Sin clasificar" else 0.0
        recolectadas=pcs if is_operational_input else 0.0
        acondicionado=pcs if activity=="Acondicionado" else 0.0
        ubicado=pcs if activity=="Ubicado" else 0.0
        duration=_duration_hours(start_time,end_time)
        recorridos_raw=pd.to_numeric(r.get("RECORRIDOS"),errors="coerce")
        has_recorridos_column=("RECORRIDOS" in original_columns)
        recorrido_key=f"{store}|{date_iso}|{occ}" if is_recorrido_table and occ else ""
        recorrido_count=float(recorridos_raw) if not pd.isna(recorridos_raw) else 0.0

        rows.append({
            "sheet":sheet,"occurrence":occ,"store":store,"date":date_iso,
            "week_iso":week_iso,"year_iso":year_iso,"month":month_key,
            "table":table,"activity":activity,"activity_original":act_original,
            "area":area,"pieces":pcs,"name":name,"reason":reason,"motive_class":motive,
            "start_time":"" if pd.isna(start_time) else str(start_time),
            "end_time":"" if pd.isna(end_time) else str(end_time),
            "hours_used":duration,"is_recorrido_table":bool(is_recorrido_table),"recorrido_key":recorrido_key,
            "has_recorridos_column":bool(has_recorridos_column),
            "muertos":muertos,"probador":probador,"cajas":cajas,
            "sistema_devoluciones":sistema_devoluciones,"sin_clasificar":sin_clasificar,
            "recolectadas":recolectadas,"acondicionado":acondicionado,"ubicado":ubicado,
            "recorridos":recorrido_count,
            "productividad":recolectadas+acondicionado+ubicado
        })
    return rows, original_columns, rejected, issues, missing_columns

def _num_series(series):
    return pd.to_numeric(series,errors="coerce").fillna(0)

def _parse_monthly_commercial(path: Path, sheet: str):
    raw=None; last=None
    for engine in _excel_engine_candidates(path):
        try:
            raw=pd.read_excel(path,sheet_name=sheet,header=None,engine=engine)
            break
        except Exception as exc:
            last=exc
    if raw is None:
        raise ValueError(f"No se pudo abrir {sheet}: {last}")
    if raw.shape[1] < 29 or raw.shape[0] < 3:
        return [], []

    data=raw.iloc[2:].copy().dropna(how="all")
    if data.empty:
        return [], []

    def col(i):
        if i < data.shape[1]:
            return data.iloc[:,i]
        return pd.Series([np.nan]*len(data),index=data.index)

    id_art=col(1).astype(str).replace("nan","")
    modelo=col(4).astype(str).replace("nan","")
    color=col(7).astype(str).replace("nan","")
    categoria=col(19).astype(str).replace("nan","")
    subcat=col(20).astype(str).replace("nan","")
    tienda=col(25).apply(_normalize_store_value)
    precio_men=_num_series(col(24))
    vta_pzs=_num_series(col(26))
    dev_pzs=_num_series(col(27))
    vta_imp=_num_series(col(28))
    costo=precio_men*dev_pzs
    costo=np.where(costo>0,costo,vta_imp)

    monthly=[]
    for pos in range(len(data)):
        vp=float(vta_pzs.iloc[pos]); dp=float(dev_pzs.iloc[pos]); vi=float(vta_imp.iloc[pos]); co=float(costo[pos])
        if vp==0 and dp==0 and vi==0:
            continue
        monthly.append({
            "month_source":sheet,"id_art":str(id_art.iloc[pos]),"model":str(modelo.iloc[pos]),
            "color":str(color.iloc[pos]),"category":str(categoria.iloc[pos]),
            "subcategory":str(subcat.iloc[pos]),"store":str(tienda.iloc[pos]),
            "vta_pzs":vp,"dev_pzs":dp,"vta_imp":vi,"costo_dev":co,
            "sold_validated":min(vp,dp),
        })

    daily=[]
    for j in range(29,raw.shape[1],3):
        if j+2>=raw.shape[1]:
            continue
        fecha=pd.to_datetime(raw.iloc[0,j],errors="coerce",dayfirst=True)
        if pd.isna(fecha):
            continue
        vp=_num_series(col(j)); dp=_num_series(col(j+1)); vi=_num_series(col(j+2))
        co=precio_men*dp
        co=np.where(co>0,co,vi)
        iso=fecha.isocalendar()
        for pos in range(len(data)):
            a=float(vp.iloc[pos]); b=float(dp.iloc[pos]); c=float(vi.iloc[pos]); cost=float(co[pos])
            if a==0 and b==0 and c==0:
                continue
            daily.append({
                "month_source":sheet,"date":fecha.date().isoformat(),
                "week_iso":int(iso.week),"year_iso":int(iso.year),
                "id_art":str(id_art.iloc[pos]),"model":str(modelo.iloc[pos]),
                "category":str(categoria.iloc[pos]),"subcategory":str(subcat.iloc[pos]),
                "store":str(tienda.iloc[pos]),"vta_pzs":a,"dev_pzs":b,
                "vta_imp":c,"costo_dev":cost,"sold_validated":min(a,b),
            })
    return monthly,daily


def _xml_local_name(tag: str) -> str:
    return str(tag).rsplit("}",1)[-1]


def _xlsx_sheet_paths(archive: zipfile.ZipFile) -> dict[str,str]:
    """Relaciona el nombre visible de cada hoja con su XML dentro del XLSX."""
    import posixpath
    workbook=ET.fromstring(archive.read("xl/workbook.xml"))
    rels=ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets={
        str(rel.attrib.get("Id") or ""):str(rel.attrib.get("Target") or "")
        for rel in rels if _xml_local_name(rel.tag)=="Relationship"
    }
    result={}
    rel_attr="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    for node in workbook.iter():
        if _xml_local_name(node.tag)!="sheet":
            continue
        name=str(node.attrib.get("name") or "")
        target=targets.get(str(node.attrib.get(rel_attr) or ""),"")
        if not name or not target:
            continue
        if target.startswith("/"):
            member=target.lstrip("/")
        elif target.startswith("xl/"):
            member=target
        else:
            member=posixpath.normpath(posixpath.join("xl",target))
        result[name]=member
    return result


def _xlsx_shared_string_reader(archive: zipfile.ZipFile, con: sqlite3.Connection):
    """Guarda sharedStrings en SQLite y devuelve un lector con caché acotado."""
    con.execute("CREATE TABLE IF NOT EXISTS shared_strings(idx INTEGER PRIMARY KEY,value TEXT NOT NULL)")
    member="xl/sharedStrings.xml"
    if member in archive.namelist():
        batch=[]; index=0
        with archive.open(member) as stream:
            for _event,elem in ET.iterparse(stream,events=("end",)):
                if _xml_local_name(elem.tag)!="si":
                    continue
                value="".join(str(child.text or "") for child in elem.iter() if _xml_local_name(child.tag)=="t")
                batch.append((index,value));index+=1
                if len(batch)>=5000:
                    con.executemany("INSERT INTO shared_strings VALUES(?,?)",batch);batch.clear()
                elem.clear()
        if batch:
            con.executemany("INSERT INTO shared_strings VALUES(?,?)",batch)
        con.commit()

    # Los libros operativos contienen cientos de miles de textos compartidos.
    # Un caché grande vuelve a duplicarlos en RAM; SQLite ya es el caché
    # persistente y esta ventana pequeña conserva sólo los valores calientes.
    @lru_cache(maxsize=4096)
    def read(index: int) -> str:
        row=con.execute("SELECT value FROM shared_strings WHERE idx=?",(int(index),)).fetchone()
        return str(row[0]) if row else ""
    return read


def _xlsx_column_index(reference: str) -> int:
    value=0
    for char in str(reference or ""):
        if not char.isalpha():
            break
        value=value*26+(ord(char.upper())-64)
    return value-1


def _xlsx_cell_value(cell, shared_value):
    kind=str(cell.attrib.get("t") or "")
    raw=""
    if kind=="inlineStr":
        return "".join(str(node.text or "") for node in cell.iter() if _xml_local_name(node.tag)=="t")
    for node in cell:
        if _xml_local_name(node.tag)=="v":
            raw=str(node.text or "")
            break
    if kind=="s" and raw:
        try:return shared_value(int(raw))
        except Exception:return ""
    if kind=="b":
        return raw=="1"
    if not raw:
        return ""
    try:return float(raw)
    except Exception:return raw


@contextmanager
def _xlsx_stream_book(path: Path):
    """Abre un XLSX con memoria acotada y comparte strings entre sus hojas."""
    temp_fd,temp_name=tempfile.mkstemp(prefix="operaciones_xlsx_",suffix=".sqlite3")
    os.close(temp_fd)
    con=sqlite3.connect(temp_name)
    archive=None;shared_value=None
    try:
        con.executescript("""
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            PRAGMA temp_store=FILE;
            PRAGMA cache_size=-8000;
        """)
        archive=zipfile.ZipFile(path)
        sheet_paths=_xlsx_sheet_paths(archive)
        shared_value=_xlsx_shared_string_reader(archive,con)
        yield {
            "archive":archive,"con":con,"sheet_paths":sheet_paths,
            "shared_value":shared_value,
        }
    finally:
        try:
            if shared_value is not None:
                shared_value.cache_clear()
        except Exception:
            pass
        if archive is not None:
            archive.close()
        con.close()
        try:Path(temp_name).unlink(missing_ok=True)
        except Exception:pass
        _release_process_memory()


def _xlsx_stream_rows(book: dict, sheet: str):
    """Itera (número de fila, {índice de columna: valor}) sin DataFrame."""
    archive=book["archive"]
    member=book["sheet_paths"].get(sheet,"")
    if not member or member not in archive.namelist():
        raise ValueError(f"No se encontró la hoja '{sheet}' dentro del XLSX")
    shared_value=book["shared_value"]
    current={};row_number=0
    with archive.open(member) as stream:
        for _event,elem in ET.iterparse(stream,events=("end",)):
            tag=_xml_local_name(elem.tag)
            if tag=="c":
                column=_xlsx_column_index(elem.attrib.get("r", ""))
                if column>=0:
                    current[column]=_xlsx_cell_value(elem,shared_value)
                elem.clear()
            elif tag=="row":
                try:row_number=int(elem.attrib.get("r") or row_number+1)
                except Exception:row_number+=1
                yield row_number,current
                current={}
                elem.clear()


def _xlsx_best_header(book: dict, sheet: str, tokens, minimum: int=1):
    best=(0,-1,{})
    for row_number,values in _xlsx_stream_rows(book,sheet):
        if row_number>25:
            break
        normalized=[normalize_col(v) for _,v in sorted(values.items()) if _clean_text(v)]
        score=sum(any(token==value or token in value for token in tokens) for value in normalized)
        if score>best[1]:
            best=(row_number,score,dict(values))
    if best[1]<minimum:
        return 0,{}
    return best[0],best[2]


def _staff_lookup_from_template_stream(book: dict, sheet_names):
    """Lee Plantilla fila a fila; nunca materializa la hoja completa."""
    plantilla=next((s for s in sheet_names if normalize_col(s)=="plantilla"),None)
    by_nomina={};by_store_alias={}
    if not plantilla:
        return {"by_nomina":by_nomina,"by_store_alias":by_store_alias}
    header_row,header=_xlsx_best_header(book,plantilla,("tienda","nombre","nomina"),minimum=1)
    columns={normalize_col(value):index for index,value in header.items() if _clean_text(value)}
    c_store=columns.get("tienda");c_name=columns.get("nombre");c_nom=columns.get("nomina")
    if c_name is None:
        return {"by_nomina":by_nomina,"by_store_alias":by_store_alias}
    for row_number,values in _xlsx_stream_rows(book,plantilla):
        if row_number<=header_row:
            continue
        full=_clean_text(values.get(c_name))
        store=_normalize_store_value(values.get(c_store)) if c_store is not None else ""
        nom=_clean_occurrence(values.get(c_nom)) if c_nom is not None else ""
        if not full:
            continue
        if nom:by_nomina[nom]=full
        tokens=[token for token in normalize_col(full).split() if len(token)>=3]
        aliases=set(tokens)
        if tokens:
            aliases.add(tokens[0]);aliases.add(tokens[-1])
        for index in range(len(tokens)-1):
            aliases.add(tokens[index]+" "+tokens[index+1])
        for alias in aliases:
            by_store_alias.setdefault((normalize_col(store),alias),set()).add(full)
    return {"by_nomina":by_nomina,"by_store_alias":by_store_alias}


def _operational_canonical_header(value):
    key=normalize_col(value)
    if key in ("occurrence","ocurrencia","ocurrense"):return "Ocurrencia"
    if key in ("tienda","sucursal","ubicacion"):return "Tienda"
    if key=="fecha":return "Fecha"
    if key in ("fecha s","fechas","fecha base"):return "Fecha s"
    if key=="tabla":return "Tabla"
    if key in ("actividad realizada","actividad"):return "Actividad Realizada"
    if key=="area":return "Área"
    if key in ("numero de piezas","piezas","pzas","cantidad"):return "Número de Piezas"
    if key in ("hora inicio","hora de inicio","inicio"):return "Hora Inicio"
    if key in ("hora fin","hora de fin","fin"):return "Hora Fin"
    if key in ("nombre","usuario","colaborador","nombre real","nombre colaborador","nomina") or key.startswith("nomb"):
        return "Nombre"
    if key in ("motivo de ingreso","motivo","ingreso al area de acondicionado","ingreso al area acondicionado"):
        return "Motivo de ingreso"
    if key in ("recorridos","recorrido","rec"):return "RECORRIDOS"
    return ""


def _read_operational_sheet_stream(book: dict, sheet: str, staff_lookup=None):
    """Versión de bajo consumo del lector operativo para XLSX grandes."""
    header_tokens=("fecha s","fecha","occurrence","ocurrencia","ocurrense","tienda","ubicacion","tabla",
                   "actividad realizada","area","numero de piezas","hora inicio","hora fin","nombre","nomina",
                   "motivo de ingreso","ingreso al area de acondicionado","recorridos")
    header_row,header=_xlsx_best_header(book,sheet,header_tokens,minimum=4)
    if not header_row:
        raise ValueError(f"No se detectó un encabezado operativo válido en '{sheet}'")
    original_columns=[];seen_columns=set()
    for index,raw_header in sorted(header.items()):
        column_name=_operational_canonical_header(raw_header) or _clean_text(raw_header) or f"Columna {index+1}"
        if column_name not in seen_columns:
            original_columns.append(column_name);seen_columns.add(column_name)
    canonical={}
    for index,value in sorted(header.items()):
        name=_operational_canonical_header(value)
        if name and name not in canonical:
            canonical[name]=index
    required=["Fecha s","Fecha","Ocurrencia","Tienda","Tabla","Actividad Realizada","Área",
              "Número de Piezas","Hora Inicio","Hora Fin","Nombre","Motivo de ingreso","RECORRIDOS"]
    missing_columns=[name for name in required if name not in canonical]
    rows=[];rejected=[];issues=[]
    lookup=staff_lookup or {"by_nomina":{},"by_store_alias":{}}

    def value(values,name):
        index=canonical.get(name)
        return values.get(index) if index is not None else None

    for row_number,values in _xlsx_stream_rows(book,sheet):
        if row_number<=header_row:
            continue
        act_original=_clean_text(value(values,"Actividad Realizada"))
        activity=_activity_class(act_original)
        reason=_clean_text(value(values,"Motivo de ingreso"))
        store=_normalize_store_value(value(values,"Tienda"))
        occ=_clean_occurrence(value(values,"Ocurrencia"))
        name=_resolve_staff_name(value(values,"Nombre"),store,lookup)
        area=_clean_text(value(values,"Área"));table=_clean_text(value(values,"Tabla"))
        start_time=value(values,"Hora Inicio");end_time=value(values,"Hora Fin")
        raw_date=value(values,"Fecha")
        if raw_date is None or raw_date=="":raw_date=value(values,"Fecha s")
        date_iso,week_iso,year_iso,month_key=_safe_date_iso(raw_date)
        try:pcs_raw=float(value(values,"Número de Piezas"))
        except Exception:pcs_raw=float("nan")
        has_identity=bool(act_original or reason or store or occ or name or table)
        if not has_identity:
            continue
        row_errors=[]
        if not store:row_errors.append("Tienda vacía")
        if not date_iso:row_errors.append("Fecha inválida")
        if not math.isfinite(pcs_raw):row_errors.append("Número de Piezas no numérico")
        if not act_original:row_errors.append("Actividad Realizada vacía")
        if row_errors:
            rejected.append({"sheet":sheet,"row":int(row_number),"store":store,"occurrence":occ,
                             "activity":act_original,"reason":reason,"errors":row_errors})
            continue
        pcs=float(pcs_raw)
        is_recorrido_table="recorrido" in normalize_col(table)
        if not occ and date_iso < _RECORRIDOS_BY_ACTIVITY_FROM:
            issues.append({"sheet":sheet,"row":int(row_number),"store":store,"activity":act_original,
                           "warning":"Ocurrencia vacía; la fila suma piezas pero no cuenta como recorrido."})
        is_recoleccion=(activity=="Recolección de muertos" or _is_floor_dead_collection(act_original))
        is_ingreso=(normalize_col(act_original)=="ingreso")
        is_operational_input=is_recoleccion or is_ingreso
        motive=_motive_class(reason) if is_operational_input else "No aplica"
        muertos=pcs if is_operational_input and motive=="Muertos" else 0.0
        probador=pcs if is_operational_input and motive=="Probador" else 0.0
        cajas=pcs if is_operational_input and motive=="Cajas" else 0.0
        sistema_devoluciones=pcs if is_operational_input and motive=="Sistema/Devoluciones" else 0.0
        sin_clasificar=pcs if is_operational_input and motive=="Sin clasificar" else 0.0
        recolectadas=pcs if is_operational_input else 0.0
        acondicionado=pcs if activity=="Acondicionado" else 0.0
        ubicado=pcs if activity=="Ubicado" else 0.0
        duration=_duration_hours(start_time,end_time)
        try:recorrido_count=float(value(values,"RECORRIDOS") or 0)
        except Exception:recorrido_count=0.0
        recorrido_key=f"{store}|{date_iso}|{occ}" if is_recorrido_table and occ else ""
        rows.append({
            "sheet":sheet,"occurrence":occ,"store":store,"date":date_iso,
            "week_iso":week_iso,"year_iso":year_iso,"month":month_key,
            "table":table,"activity":activity,"activity_original":act_original,
            "area":area,"pieces":pcs,"name":name,"reason":reason,"motive_class":motive,
            "start_time":"" if start_time is None else str(start_time),
            "end_time":"" if end_time is None else str(end_time),
            "hours_used":duration,"is_recorrido_table":bool(is_recorrido_table),"recorrido_key":recorrido_key,
            "has_recorridos_column":bool("RECORRIDOS" in canonical),
            "muertos":muertos,"probador":probador,"cajas":cajas,
            "sistema_devoluciones":sistema_devoluciones,"sin_clasificar":sin_clasificar,
            "recolectadas":recolectadas,"acondicionado":acondicionado,"ubicado":ubicado,
            "recorridos":recorrido_count,"productividad":recolectadas+acondicionado+ubicado,
        })
    return rows,original_columns,rejected,issues,missing_columns


def _xlsx_monthly_rows(archive: zipfile.ZipFile, member: str, shared_value):
    """Lectura de filas XLSX con memoria acotada y eventos filtrados.

    Los archivos mensuales contienen millones de elementos XML. lxml envía
    únicamente eventos de cierre de fila (en C), en lugar de generar un evento
    Python por cada <v>, <c>, etc. Mantener alternativa stdlib en caso de
    no disponer de lxml; no cambiar los valores ni las columnas procesadas.
    """
    try:
        from lxml import etree as fast_etree
    except ImportError:
        fast_etree=None

    if fast_etree is not None:
        row_tag="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row"
        cell_tag="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c"
        with archive.open(member) as stream:
            for _event,row in fast_etree.iterparse(
                stream, events=("end",), tag=row_tag,
                resolve_entities=False, no_network=True
            ):
                current={}
                for cell in row.iterchildren(tag=cell_tag):
                    column=_xlsx_column_index(cell.attrib.get("r",""))
                    if column in (1,7,24,25,26,27,28) or column>=29:
                        current[column]=_xlsx_cell_value(cell,shared_value)
                yield current
                row.clear()
                parent=row.getparent()
                if parent is not None:
                    # Descartar filas previas, evitando retener el XML entero.
                    while row.getprevious() is not None:
                        del parent[0]
        return

    current={}
    with archive.open(member) as stream:
        for _event,elem in ET.iterparse(stream,events=("end",)):
            tag=_xml_local_name(elem.tag)
            if tag=="c":
                column=_xlsx_column_index(elem.attrib.get("r", ""))
                if column in (1,7,24,25,26,27,28) or column>=29:
                    current[column]=_xlsx_cell_value(elem,shared_value)
                elem.clear()
            elif tag=="row":
                yield current
                current={}
                elem.clear()


def _stream_monthly_recovery_fifo(path: Path, sheets: list[str], stream_book: dict|None=None):
    """Construye FIFO desde las hojas mensuales con memoria acotada.

    Los libros reales generan más de un millón de observaciones diarias. En vez
    de crear un diccionario Python por observación, se recorren en modo lectura
    y se agregan en una base SQLite temporal. Así el proceso web no rebasa la
    memoria del plan económico de Render.
    """
    if not sheets:
        return [], [], [], []
    if stream_book is None:
        # Compatibilidad con llamadas directas y archivos de prueba.
        with _xlsx_stream_book(path) as owned_book:
            return _stream_monthly_recovery_fifo(path,sheets,owned_book)

    con=stream_book["con"]
    weeks=set(); months=set(); errors=[]
    header_audit={}
    stream_book["recovery_header_audit"]=header_audit
    try:
        con.executescript("""
            DROP TABLE IF EXISTS daily;
            CREATE TABLE daily(
                store TEXT NOT NULL, year_iso INTEGER NOT NULL, week_iso INTEGER NOT NULL,
                id_art TEXT NOT NULL, color TEXT NOT NULL, date TEXT NOT NULL,
                dev REAL NOT NULL, sales REAL NOT NULL, sales_value REAL NOT NULL,
                return_cost REAL NOT NULL
            );
        """)
        archive=stream_book["archive"]
        sheet_paths=stream_book["sheet_paths"]
        shared_value=stream_book["shared_value"]
        for sheet in sheets:
            member=sheet_paths.get(sheet,"")
            if not member or member not in archive.namelist():
                errors.append(f"{sheet}: hoja no encontrada durante lectura optimizada")
                continue
            try:
                # Inspeccionar 18 filas de encabezados, sin materializar la
                # hoja completa. El Excel puede tener títulos, fechas con
                # nombres de días o filas separadoras antes de Ventas/DEV/Pesos.
                from itertools import chain
                from daily_sales_headers import (
                    locate_daily_headers, infer_dated_groups_without_labels,
                    detect_monthly_layout
                )
                row_iter=_xlsx_monthly_rows(archive,member,shared_value)
                header_rows=[dict(next(row_iter,{}) or {}) for _ in range(18)]
                layout=detect_monthly_layout(header_rows)
                store_col=layout["store_col"]
                monthly_dev_col=layout["monthly_dev_col"]
                first_daily_col=layout["first_daily_col"]
                date_columns,header_warnings,last_header_idx=locate_daily_headers(
                    header_rows,first_daily_index=first_daily_col
                )
                positional_fallback=False
                if not date_columns:
                    # Recuperación estrictamente condicionada: los grupos
                    # AD/AE/AF deben tener fecha real y se comprobará que el
                    # total DEV de AB coincida con AE antes de aceptar la hoja.
                    inferred, inferred_last=infer_dated_groups_without_labels(
                        header_rows,first_daily_index=first_daily_col
                    )
                    if inferred:
                        date_columns=inferred
                        last_header_idx=inferred_last
                        header_warnings=[]
                        positional_fallback=True
                # Regresar al iterador las filas de producto ya leídas:
                # no se pierde información por adelantar 6 filas.
                row_iter=chain(header_rows[last_header_idx+1:],row_iter)
                header_audit[sheet]={
                    "daily_dates":len(date_columns),
                    "first_date":min((c[1] for c in date_columns),default=""),
                    "last_date":max((c[1] for c in date_columns),default=""),
                    "warnings":list(header_warnings),
                    "date_header_row":last_header_idx,
                    "recognition_mode":"dates_and_monthly_reconciliation" if positional_fallback else "explicit_metrics",
                    "store_col":store_col,
                    "monthly_dev_col":monthly_dev_col,
                    "first_daily_col":first_daily_col,
                    "example_dates":repr([
                        header_rows[last_header_idx-1].get(k)
                        for k in (first_daily_col,first_daily_col+3,first_daily_col+6)
                    ])[:120],
                    "example_metrics":repr([
                        header_rows[last_header_idx].get(k)
                        for k in (first_daily_col,first_daily_col+1,first_daily_col+2)
                    ])[:120],
                }
                if header_warnings:
                    errors.extend(f"{sheet}: {issue}" for issue in header_warnings)
                    # No publicar meses con DEV desplazadas a ventas o pesos.
                    continue
                if not date_columns:
                    errors.append(f"{sheet}: no se detectaron columnas diarias válidas desde índice {first_daily_col}")
                    continue
                for _,date_iso,week_iso,year_iso,month_key in date_columns:
                    weeks.add(f"{year_iso}-W{week_iso:02d}")
                    if month_key:months.add(month_key)

                batch=[]
                monthly_dev_total=0.0
                daily_dev_total=0.0
                matched_items=0
                def cell(values,index,default=None):
                    return values.get(index,default)
                def number(value):
                    try:
                        result=float(value or 0)
                        return result if math.isfinite(result) else 0.0
                    except Exception:
                        return 0.0

                for values in row_iter:
                    values=dict(values or {})
                    store=_normalize_store_value(cell(values,store_col,""))
                    art=_clean_occurrence(cell(values,1,""))
                    if not store or not art:
                        continue
                    matched_items+=1
                    color=_clean_text(cell(values,7,""))
                    price=max(number(cell(values,24,0)),0.0)
                    monthly_dev_total+=max(number(cell(values,monthly_dev_col,0)),0.0)  # Total DEV mensual.
                    for index,date_iso,week_iso,year_iso,_month in date_columns:
                        sales=max(number(cell(values,index,0)),0.0)
                        dev=max(number(cell(values,index+1,0)),0.0)
                        daily_dev_total+=dev
                        sales_value=max(number(cell(values,index+2,0)),0.0)
                        if sales<=0 and dev<=0 and sales_value<=0:
                            continue
                        return_cost=price*dev if price>0 and dev>0 else sales_value
                        batch.append((store,year_iso,week_iso,art,color,date_iso,dev,sales,sales_value,max(return_cost,0.0)))
                        if len(batch)>=5000:
                            con.executemany("INSERT INTO daily VALUES(?,?,?,?,?,?,?,?,?,?)",batch)
                            batch.clear()
                if batch:
                    con.executemany("INSERT INTO daily VALUES(?,?,?,?,?,?,?,?,?,?)",batch)
                audit=header_audit[sheet]
                audit["total_monthly_dev"]=monthly_dev_total
                audit["total_daily_dev"]=daily_dev_total
                audit["difference"]=round(daily_dev_total-monthly_dev_total,4)
                audit["matched_items"]=matched_items
                if positional_fallback:
                    # Sin etiquetas perfectamente legibles, el esquema solo
                    # es fiable si el total mensual AB concilia con la suma
                    # DEV diaria de AE (y demás columnas de devolución).
                    tolerance=max(1.0, monthly_dev_total*0.01)
                    if matched_items==0 or abs(daily_dev_total-monthly_dev_total)>tolerance:
                        raise ValueError(
                            "Las fechas están presentes, pero no fue posible "
                            "conciliar DEV diarias con el total mensual. "
                            f"Total DEV={monthly_dev_total:,.0f}, "
                            f"DEV diarias={daily_dev_total:,.0f}; "
                            f"artículos válidos={matched_items}. "
                            "La base vigente se conserva."
                        )
                if monthly_dev_total>0 and abs(daily_dev_total-monthly_dev_total)>max(1.0,monthly_dev_total*0.01):
                    audit["warnings"].append(
                        f"DEV diarias ({daily_dev_total:,.0f}) no coinciden con total mensual ({monthly_dev_total:,.0f})"
                    )
                con.commit()
            except Exception as exc:
                errors.append(f"{sheet}: {type(exc).__name__}: {exc}")
        query="""
            SELECT store,year_iso,week_iso,id_art,color,date,
                   SUM(dev),SUM(sales),SUM(sales_value),SUM(return_cost)
            FROM daily
            GROUP BY store,year_iso,week_iso,id_art,color,date
            ORDER BY store,year_iso,week_iso,id_art,color,date
        """
        fifo=[]; current_key=None; group=[]
        def flush_group():
            if group:
                fifo.extend(_build_recovery_fifo_rows(group))
        for store,year_iso,week_iso,art,color,date,dev,sales,sales_value,return_cost in con.execute(query):
            key=(store,int(year_iso),int(week_iso),art,color)
            if current_key is not None and key!=current_key:
                flush_group();group.clear()
            current_key=key
            group.append({
                "store":store,"year_iso":int(year_iso),"week_iso":int(week_iso),
                "id_art":art,"color":color,"date":date,"dev_pzs":float(dev or 0),
                "vta_pzs":float(sales or 0),"vta_imp":float(sales_value or 0),
                "costo_dev":float(return_cost or 0),
            })
        flush_group()
        fifo.sort(key=lambda x:(x["date"],x["store"],x["id_art"],x.get("color","")))
        return fifo, sorted(weeks), sorted(months), errors
    finally:
        try:
            con.execute("DROP TABLE IF EXISTS daily")
            con.commit()
        except Exception:
            pass


def _json_default(value):
    try:
        import numpy as _np
        if isinstance(value,_np.integer): return int(value)
        if isinstance(value,_np.floating):
            v=float(value)
            return None if math.isnan(v) or math.isinf(v) else v
        if isinstance(value,_np.bool_): return bool(value)
    except Exception:
        pass
    if isinstance(value,(datetime,pd.Timestamp)): return value.isoformat()
    try:
        if pd.isna(value): return None
    except Exception:
        pass
    return str(value)

def _safe_json_dump(data):
    return json.dumps(data,ensure_ascii=False,default=_json_default,allow_nan=False)


def _write_json_stream(path: Path, data):
    """Escribe JSON por fragmentos para no crear una segunda copia en memoria."""
    with Path(path).open("w",encoding="utf-8") as stream:
        json.dump(data,stream,ensure_ascii=False,default=_json_default,allow_nan=False,separators=(",",":"))


def _read_json_stream(path: Path):
    """Reconstruye JSON grande sin cargar primero todo el texto del archivo."""
    try:
        import ijson
        with Path(path).open("rb") as stream:
            return next(ijson.items(stream,""))
    except (ImportError,StopIteration):
        with Path(path).open("r",encoding="utf-8") as stream:
            return json.load(stream)



def _build_recovery_fifo_rows(daily_rows):
    """Precalcula recuperación FIFO por lote de devolución.

    Cada fila de salida representa devoluciones ocurridas en una fecha concreta.
    Las ventas sólo consumen devoluciones del mismo SKU/tienda/semana ISO y
    nunca una devolución futura. La cola termina al cerrar la semana ISO.
    """
    grouped={}
    for r in daily_rows or []:
        try:
            store=str(r.get("store") or "")
            year=int(r.get("year_iso") or 0)
            week=int(r.get("week_iso") or 0)
            art=str(r.get("id_art") or "").strip()
            color=str(r.get("color") or "").strip()
            date=str(r.get("date") or "")
            if not store or not year or not week or not art or not date:
                continue
            key=(store,year,week,art,color)
            day=grouped.setdefault(key,{}).setdefault(date,{
                "dev":0.0,"sales":0.0,"sales_value":0.0,"return_cost":0.0
            })
            day["dev"]+=max(float(r.get("dev_pzs") or 0),0.0)
            day["sales"]+=max(float(r.get("vta_pzs") or 0),0.0)
            day["sales_value"]+=max(float(r.get("vta_imp") or 0),0.0)
            day["return_cost"]+=max(float(r.get("costo_dev") or 0),0.0)
        except Exception:
            continue

    out=[]
    for key,by_date in grouped.items():
        week_sales=sum(x["sales"] for x in by_date.values())
        week_sales_value=sum(x["sales_value"] for x in by_date.values())
        unit_price=(week_sales_value/week_sales) if week_sales>0 else 0.0
        if not math.isfinite(unit_price) or unit_price<0:
            unit_price=0.0

        queue=[]
        lots=[]
        for date in sorted(by_date):
            d=by_date[date]
            if d["dev"]>0:
                value=(unit_price*d["dev"]) if unit_price>0 else d["return_cost"]
                lot={
                    "date":date,
                    "store":key[0],
                    "year_iso":key[1],
                    "week_iso":key[2],
                    "id_art":key[3],
                    "color":key[4],
                    "dev_pzs":d["dev"],
                    "vta_pzs":week_sales,
                    "converted_pieces":0.0,
                    "return_value":max(value,0.0),
                }
                queue.append(lot)
                lots.append(lot)

            available=max(d["sales"],0.0)
            while available>1e-9 and queue:
                lot=queue[0]
                assign=min(available,lot["dev_pzs"]-lot["converted_pieces"])
                if assign<=1e-9:
                    queue.pop(0)
                    continue
                lot["converted_pieces"]+=assign
                available-=assign
                if lot["converted_pieces"]>=lot["dev_pzs"]-1e-9:
                    queue.pop(0)

        for lot in lots:
            dev=max(float(lot["dev_pzs"]),0.0)
            rec=min(max(float(lot["converted_pieces"]),0.0),dev)
            value=max(float(lot["return_value"]),0.0)
            recovery_unit=(value/dev) if dev>0 else 0.0
            rec_value=min(rec*recovery_unit,value) if value>0 else 0.0
            lot.update({
                "converted_pieces":rec,
                "conversion_pct":rec/dev*100 if dev else 0.0,
                "recovered_value":rec_value,
                "recovery_pct":rec_value/value*100 if value else 0.0,
                "pending_pieces":max(dev-rec,0.0),
                "pending_value":max(value-rec_value,0.0),
            })
            out.append(lot)

    out.sort(key=lambda x:(x["date"],x["store"],x["id_art"],x.get("color","")))
    return out


def _get_recovery_fifo_rows(data):
    """Obtiene FIFO precalculado. Compatible con archivos ya cargados en V33."""
    rows=data.get("recovery_fifo")
    if isinstance(rows,list):
        return rows

    try:
        stamp=OPS_FILE.stat().st_mtime_ns if OPS_FILE.exists() else 0
    except Exception:
        stamp=0

    # Cache persistente derivado: permite arrancar V34 sin volver a cargar el Excel.
    try:
        if OPS_RECOVERY_CACHE_FILE.exists():
            cached=json.loads(OPS_RECOVERY_CACHE_FILE.read_text(encoding="utf-8"))
            if cached.get("source_stamp")==stamp and isinstance(cached.get("rows"),list):
                return cached["rows"]
    except Exception:
        pass

    rows=_build_recovery_fifo_rows(data.get("commercial_daily",[]))
    try:
        OPS_RECOVERY_CACHE_FILE.write_text(
            _safe_json_dump({"source_stamp":stamp,"rows":rows}),
            encoding="utf-8"
        )
    except Exception:
        pass
    return rows


def parse_operations_excel(path: Path, persist: bool=True):
    path=Path(path)
    is_xlsx=path.suffix.lower()==".xlsx"
    context=_xlsx_stream_book(path) if is_xlsx else nullcontext(None)
    try:
        with context as stream_book:
            if stream_book is not None:
                names=list(stream_book["sheet_paths"])
            else:
                names=[];last=None
                for engine in _excel_engine_candidates(path):
                    try:
                        with pd.ExcelFile(path,engine=engine) as xls:
                            names=list(xls.sheet_names)
                        break
                    except Exception as exc:
                        last=exc
                if not names and last:
                    raise last

            operational_sheets=_detect_operational_sheets(names)
            monthly_sheets=[sheet for sheet in names if _monthly_sheet_name(sheet)]
            if not operational_sheets:
                raise ValueError(
                    "El Excel abrió correctamente, pero no se encontró ninguna hoja cuyo nombre comience con "
                    "'Resultados productividad' o 'Resultados de productividad'. Hojas detectadas: "+", ".join(names[:30])
                )

            staff_lookup=(
                _staff_lookup_from_template_stream(stream_book,names)
                if stream_book is not None else _staff_lookup_from_template(path,names)
            )
            rows=[];rejected_rows=[];data_issues=[];op_columns_by_sheet={};missing_by_sheet={};errors=[]
            for sheet in operational_sheets:
                try:
                    if stream_book is not None:
                        result=_read_operational_sheet_stream(stream_book,sheet,staff_lookup=staff_lookup)
                    else:
                        result=_read_operational_sheet(path,sheet,staff_lookup=staff_lookup)
                    r,cols,rej,issues,missing=result
                    rows.extend(r);rejected_rows.extend(rej);data_issues.extend(issues)
                    op_columns_by_sheet[sheet]=cols;missing_by_sheet[sheet]=missing
                    if "RECORRIDOS" in missing:
                        data_issues.append({"sheet":sheet,"warning":"La hoja no contiene columna RECORRIDOS. Sus recorridos quedan en 0 hasta que el archivo la incluya."})
                except Exception as exc:
                    errors.append(f"{sheet}: {type(exc).__name__}: {exc}")

            if not rows:
                raise ValueError(
                    "Se detectaron las hojas operativas, pero no contienen registros utilizables. "
                    f"Hojas: {', '.join(operational_sheets)}. Errores: {' | '.join(errors) if errors else 'sin detalle'}"
                )

            rows,duplicate_rows_removed=_dedupe_operational_rows(rows)
            _apply_recorridos_rule(rows)
            weeks=sorted({f"{int(row['year_iso'])}-W{int(row['week_iso']):02d}" for row in rows if row.get("year_iso") and row.get("week_iso")})
            recovery_fifo,daily_weeks,recovery_months,recovery_errors=_stream_monthly_recovery_fifo(
                path,monthly_sheets,stream_book=stream_book
            ) if is_xlsx else ([],[],[],["Las hojas mensuales optimizadas requieren un archivo .xlsx"] if monthly_sheets else [])
            errors.extend(recovery_errors)
            # Bloqueo de seguridad: nunca publicar un archivo con mes parcial por
            # fechas o métricas desplazadas. La base anterior queda intacta.
            header_audit=dict((stream_book or {}).get("recovery_header_audit") or {})
            # V381: el control de publicación no debe rechazar las siete hojas
            # únicamente porque un wrapper haya omitido el diccionario de
            # auditoría. Se cotejan las cabeceras DIRECTAMENTE con el XLSX
            # original para confirmar fechas y el orden de Ventas/DEV/$.
            # No se aceptan meses con errores de lectura ni importes inventados.
            if is_xlsx and monthly_sheets:
                from daily_sales_headers import locate_daily_headers, detect_monthly_layout
                archive=stream_book["archive"]
                paths=stream_book["sheet_paths"]
                read_shared=stream_book["shared_value"]
                for sheet in monthly_sheets:
                    if (header_audit.get(sheet) or {}).get("daily_dates"):
                        continue
                    member=paths.get(sheet,"")
                    if not member or member not in archive.namelist():
                        recovery_errors.append(f"{sheet}: hoja mensual no localizada en XLSX")
                        continue
                    peek=_xlsx_monthly_rows(archive,member,read_shared)
                    peek_rows=[dict(next(peek,{}) or {}) for _ in range(18)]
                    peek.close()
                    layout=detect_monthly_layout(peek_rows)
                    groups,issues,index=locate_daily_headers(
                        peek_rows,first_daily_index=layout["first_daily_col"]
                    )
                    header_audit[sheet]={
                        "daily_dates":len(groups),
                        **layout,
                        "first_date":min((g[1] for g in groups),default=""),
                        "last_date":max((g[1] for g in groups),default=""),
                        "date_header_row":index,
                        "warnings":issues,
                        "recognition_mode":"source_xlsx_verified",
                    }
                stream_book["recovery_header_audit"]=header_audit
            broken=[
                sheet for sheet in monthly_sheets
                if (sheet not in header_audit
                    or not header_audit[sheet].get("daily_dates")
                    or bool(header_audit[sheet].get("warnings"))
                    or any(str(msg).startswith(sheet+":")
                           for msg in recovery_errors))
            ]
            # Incluso con cabeceras válidas, una carga que perdió TODAS las
            # devoluciones no se puede publicar como recuperación en cero.
            if monthly_sheets and not recovery_fifo and not broken:
                raise ValueError(
                    "Se reconocieron las fechas y las tres columnas diarias "
                    "del Excel, pero no se generaron movimientos de recuperación. "
                    "La base vigente se conservó: revisa los totales DEV de AB "
                    "y las columnas AE/AH/AK."
                )
            if broken:
                # Mostrar el motivo real, no culpar a las 7 hojas por igual
                # sin saber si falla fecha, cabecera, orden o columna Z.
                details=[]
                for sheet in broken[:7]:
                    audit=header_audit.get(sheet) or {}
                    issue=(audit.get("warnings") or [])[:1]
                    if issue:
                        detail=issue[0]
                    else:
                        detail=next((msg for msg in recovery_errors if msg.startswith(sheet+":")), "")
                    if not detail:
                        detail=(
                            "No se identificaron fechas y métricas válidas; "
                            "revisa el resumen de encabezados detectados en la auditoría de la hoja."
                        )
                    details.append(f"{sheet}: {detail}")
                raise ValueError(
                    "No se publicaron datos incompletos. "
                    "Revisa las fechas y las etiquetas de venta/DEV en las hojas: "
                    +" | ".join(details)
                )
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"No fue posible abrir el Excel: {exc}")

    months=sorted({row.get("month") for row in rows if row.get("month")} | set(recovery_months))
    available_dates={str(row.get("date")) for row in rows if row.get("date")}
    available_dates.update(str(row.get("date")) for row in recovery_fifo if row.get("date"))
    meta_index={
        "available_dates":sorted(available_dates),
        "available_weeks":sorted(set(weeks)|set(daily_weeks)),
        "available_months":months,
        "stores":sorted({str(row.get("store") or "").strip() for row in rows if str(row.get("store") or "").strip()}),
        "areas":sorted({str(row.get("area") or "").strip() for row in rows if str(row.get("area") or "").strip()}),
        "activities":sorted({str(row.get("activity") or "").strip() for row in rows if str(row.get("activity") or "").strip()}),
    }
    # Exponer auditoría sin modificar filas ni fórmulas; visible en metadatos de la carga.
    recovery_header_audit=(stream_book or {}).get("recovery_header_audit",{})
    payload={
        "recovery_header_audit":recovery_header_audit,
        "parser_version":OPERATIONS_PARSER_VERSION,"rows":rows,"recovery_fifo":recovery_fifo,
        "uploaded_at":datetime.now().isoformat(timespec="seconds"),"source_file":path.name,
        "sheets_all":names,"operational_sheet":operational_sheets[0],"operational_sheets":operational_sheets,
        "sheets_used":operational_sheets+monthly_sheets,"monthly_sheets":monthly_sheets,
        "op_columns":op_columns_by_sheet.get(operational_sheets[0],[]),"op_columns_by_sheet":op_columns_by_sheet,
        "missing_columns_by_sheet":missing_by_sheet,"weeks":weeks,"commercial_weeks":daily_weeks,"months":months,
        "meta_index":meta_index,"errors":errors,"rejected_rows":rejected_rows,"data_issues":data_issues,
        "duplicate_rows_removed":duplicate_rows_removed,
    }
    if persist:
        _write_json_stream(OPS_FILE,payload)
        _clear_operations_caches(clear_meta_file=True)
        try:OPS_RECOVERY_CACHE_FILE.unlink(missing_ok=True)
        except Exception:pass
        try:
            meta=_build_operations_meta(payload,_ops_source_stamp())
            _write_json_stream(OPS_META_CACHE_FILE,meta)
            _OPS_META_CACHE["stamp"]=_ops_source_stamp();_OPS_META_CACHE["data"]=meta
        except Exception:
            pass
    return payload


@app.get("/health")
def health():
    return {"ok": True, "app": "Operaciones Ropa", "version": "V47"}


@app.get("/api/deploy-version")
def deploy_version():
    """Identificador público del commit que Railway tiene realmente en ejecución.

    No expone variables de entorno privadas, información de usuarios ni archivos.
    Permite comprobar que Netlify, Railway y GitHub comparten la versión.
    """
    return JSONResponse(
        {
            "provider": "railway",
            "sha": os.environ.get("RAILWAY_GIT_COMMIT_SHA", ""),
        },
        headers={"Cache-Control": "no-store, max-age=0"},
    )

@app.head("/")
def index_healthcheck():
    """Permite que la verificación predeterminada de Render responda 200."""
    return Response(status_code=200)

@app.get("/")
def index(): return FileResponse(WEB/"index.html")

@app.get("/api/bootstrap")
def bootstrap(request: Request):
    migrate_legacy_owner()
    visibility={key:True for key in REPORT_TABS}
    try:
        with db() as con:
            for row in con.execute("SELECT tab_key,visible FROM report_tab_visibility").fetchall():
                if row["tab_key"] in visibility:
                    visibility[row["tab_key"]]=bool(row["visible"])
    except Exception:
        pass
    return {"needs_owner":user_count()==0,"user":current_user(request),"roles":ROLE_LABELS,"system":system_status(),"tabs":visibility}

@app.post("/api/bootstrap-owner")
async def bootstrap_owner(request: Request):
    if user_count()!=0: raise HTTPException(409,"El propietario ya fue configurado")
    body=await request.json(); username=str(body.get("username") or "").strip(); password=str(body.get("password") or "")
    if len(username)<3 or len(password)<8: raise HTTPException(400,"Usuario mínimo 3 caracteres y contraseña mínimo 8")
    with db() as con:
        con.execute("INSERT INTO users(username,password_hash,role,store,created_at) VALUES(?,?,?,?,?)",
                    (username,hash_password(password),"superadmin","",datetime.now().isoformat(timespec="seconds")))
    return {"ok":True}


def _local_recovery_allowed(request: Request):
    host=(request.client.host if request.client else "") or ""
    return host in ("127.0.0.1","::1","localhost","testclient")

@app.post("/api/recovery/reset-local")
async def recovery_reset_local(request: Request):
    if not _local_recovery_allowed(request):
        raise HTTPException(403,"La recuperación directa sólo está disponible desde la computadora del sistema")
    body=await request.json()
    username=str(body.get("username") or "").strip()
    new_password=str(body.get("new_password") or "")
    confirm=str(body.get("confirm_password") or "")
    if len(new_password)<8:
        raise HTTPException(400,"La nueva contraseña debe tener al menos 8 caracteres")
    if new_password!=confirm:
        raise HTTPException(400,"Las contraseñas no coinciden")

    migrate_legacy_owner()
    row=find_login_user(username)
    if not row:
        raise HTTPException(404,"No se encontró ese usuario, correo o nómina")
    if row["role"]!="superadmin":
        raise HTTPException(403,"Esta recuperación local es sólo para el propietario del sistema")

    new_hash=hash_password(new_password)
    with db() as con:
        con.execute("UPDATE users SET password_hash=? WHERE id=?",(new_hash,row["id"]))
    return {"ok":True,"message":"Contraseña actualizada. Ya puedes iniciar sesión.","username":row["username"]}

@app.post("/api/login")
async def login(request: Request):
    body=await request.json()
    username=str(body.get("username") or "").strip()
    password=str(body.get("password") or "")
    row=find_login_user(username)
    if not row or not verify_password(password,row["password_hash"]):
        # V405: registrar intento sin contraseña; no revelar existencia de cuenta.
        try:
            from v405_user_access_history import record_event
            record_event(sys.modules[__name__],request,"login_failed",username=username,
                         user=dict(row) if row else None)
        except Exception:
            pass
        raise HTTPException(401,"Usuario o contraseña incorrectos")
    state=system_status().get("status","active")
    if state in ("suspended","deleted") and row["role"]!="superadmin":
        raise HTTPException(423,"Operaciones Ropa está suspendido por el propietario")
    sv=int(row["session_version"] or 1) if "session_version" in row.keys() else 1
    request.session["uid"]=row["id"]
    request.session["sv"]=sv
    request.session.pop("view_role",None)
    must=bool(row["must_change_password"]) if "must_change_password" in row.keys() else False
    try:
        from v405_user_access_history import record_event
        # El ingreso es real; las recargas posteriores no se cuentan dos veces.
        if record_event(sys.modules[__name__],request,"login_success",user=dict(row)):
            request.session["v408_audit_seen"]=True
    except Exception:
        pass
    return {
        "ok":True,
        "must_change_password":must,
        "user":current_user(request),
        "system":system_status()
    }

@app.post("/api/logout")
def logout(request: Request):
    row=_session_user_row(request)
    if row:
        try:
            from v405_user_access_history import record_event
            record_event(sys.modules[__name__],request,"logout",user=dict(row))
        except Exception:
            pass
    request.session.clear()
    return {"ok":True}

@app.post("/api/me/view-role")
async def set_view_role(request: Request):
    """Permite al propietario previsualizar roles y tienda sin alterar cuentas."""
    require_real_superadmin(request)
    body=await request.json()
    role=str(body.get("role") or "superadmin").strip().lower()
    allowed=("superadmin","admin","director","tienda","colaborador_lenceria","colaborador_operativo")
    if role not in allowed:
        raise HTTPException(400,"Vista de rol inválida")
    if role=="superadmin":
        request.session.pop("view_role",None)
        request.session.pop("view_store",None)
    else:
        request.session["view_role"]=role
        if role in ("tienda","colaborador_lenceria","colaborador_operativo"):
            requested=str(body.get("store") or request.session.get("view_store") or "").strip()
            active={login_key(x):x for x in store_names(True)}
            chosen=active.get(login_key(requested),"")
            if not chosen:
                chosen=(store_names(True) or list(PROJECT_STORES) or [""])[0]
            request.session["view_store"]=chosen
        else:
            request.session.pop("view_store",None)
    return {"ok":True,"user":current_user(request)}

@app.get("/api/settings/report-tabs")
def get_report_tabs(request: Request):
    require_user(request)
    with db() as con:
        stored={r["tab_key"]:bool(r["visible"]) for r in con.execute("SELECT tab_key,visible FROM report_tab_visibility").fetchall()}
    return {"tabs":[{"key":key,"label":label,"visible":stored.get(key,True)} for key,label in REPORT_TABS.items()]}

@app.put("/api/settings/report-tabs")
async def put_report_tabs(request: Request):
    actor=require_real_superadmin(request)
    body=await request.json()
    values=body.get("visibility") or {}
    if not isinstance(values,dict):
        raise HTTPException(400,"Configuración inválida")
    proposed={key:bool(values.get(key,True)) for key in REPORT_TABS}
    if not any(proposed[k] for k in REPORT_TABS if k.startswith("operations.")):
        raise HTTPException(400,"Debe quedar visible al menos una pestaña de Cambios y Muertos")
    if not any(proposed[k] for k in REPORT_TABS if k.startswith("commercial.")):
        raise HTTPException(400,"Debe quedar visible al menos una pestaña de Análisis Comercial")
    now=datetime.now().isoformat(timespec="seconds")
    with db() as con:
        for key in REPORT_TABS:
            if key not in values:
                continue
            con.execute(
                "INSERT INTO report_tab_visibility(tab_key,visible,updated_at,updated_by) VALUES(?,?,?,?) "
                "ON CONFLICT(tab_key) DO UPDATE SET visible=excluded.visible,updated_at=excluded.updated_at,updated_by=excluded.updated_by",
                (key,1 if bool(values[key]) else 0,now,str(actor["username"]))
            )
    return get_report_tabs(request)

@app.get("/api/users")
def users(request: Request):
    actor=require_user(request,("superadmin","admin"))
    with db() as con:
        if actor["role"]=="admin":
            rows=con.execute(
                "SELECT id,username,role,store,active,created_at FROM users WHERE role<>'superadmin' ORDER BY role,username"
            ).fetchall()
        else:
            rows=con.execute(
                "SELECT id,username,role,store,active,created_at FROM users ORDER BY role,username"
            ).fetchall()
    return [dict(r) for r in rows]

@app.post("/api/users")
async def create_user(request: Request):
    actor=require_user(request,("superadmin","admin"))
    body=await request.json()
    role=str(body.get("role") or "tienda")
    username=" ".join(str(body.get("username") or "").split()).strip()
    password=str(body.get("password") or "")
    store=str(body.get("store") or "").strip()
    if role not in ROLES:
        raise HTTPException(400,"Rol inválido")
    if role=="superadmin":
        raise HTTPException(403,"No se puede crear otro Super Administrador")
    if role in ("tienda","colaborador_lenceria","colaborador_operativo") and not store:
        raise HTTPException(400,"Selecciona la tienda")
    if len(username)<3 or len(password)<8:
        raise HTTPException(400,"Usuario mínimo 3 caracteres y contraseña mínimo 8")
    now=datetime.now().isoformat(timespec="seconds")
    try:
        with db() as con:
            con.execute(
                "INSERT INTO users(username,password_hash,role,store,active,created_at,must_change_password,session_version,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (username,hash_password(password),role,store,1,now,1,1,now)
            )
    except sqlite3.IntegrityError:
        raise HTTPException(409,"Ese usuario ya existe")
    return {"ok":True,"message":"Usuario creado correctamente","temporary_password":password}


def _target_user_for_actor(actor: dict, user_id: int):
    with db() as con:
        target=con.execute("SELECT * FROM users WHERE id=?",(user_id,)).fetchone()
    if not target:
        raise HTTPException(404,"Usuario no encontrado")
    if actor["role"]=="admin" and target["role"]=="superadmin":
        raise HTTPException(404,"Usuario no encontrado")
    return target

@app.put("/api/users/{user_id}")
async def update_user(user_id: int, request: Request):
    actor=require_user(request,("superadmin","admin"))
    target=_target_user_for_actor(actor,user_id)
    body=await request.json()
    username=" ".join(str(body.get("username",target["username"]) or "").split()).strip()
    role=str(body.get("role",target["role"]) or target["role"])
    store=str(body.get("store",target["store"]) or "").strip()
    active=1 if bool(body.get("active",bool(target["active"]))) else 0

    if target["role"]=="superadmin":
        raise HTTPException(403,"El Super Administrador no se edita desde esta pantalla")
    if role=="superadmin":
        raise HTTPException(403,"No se puede asignar el rol Super Administrador")
    if role in ("tienda","colaborador_lenceria","colaborador_operativo") and not store:
        raise HTTPException(400,"Selecciona la tienda")
    if len(username)<3:
        raise HTTPException(400,"Usuario mínimo 3 caracteres")
    try:
        with db() as con:
            con.execute(
                "UPDATE users SET username=?,role=?,store=?,active=?,updated_at=? WHERE id=?",
                (username,role,store,active,datetime.now().isoformat(timespec="seconds"),user_id)
            )
    except sqlite3.IntegrityError:
        raise HTTPException(409,"Ese usuario ya existe")
    return {"ok":True,"message":"Usuario actualizado correctamente"}

@app.post("/api/users/{user_id}/reset-password")
async def reset_user_password(user_id: int, request: Request):
    actor=require_user(request,("superadmin","admin"))
    target=_target_user_for_actor(actor,user_id)
    if target["role"]=="superadmin":
        raise HTTPException(403,"El Super Administrador usa “Cambiar mi contraseña”")
    body=await request.json()
    password=str(body.get("password") or "").strip()
    if not password:
        alphabet="ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%"
        password="".join(secrets.choice(alphabet) for _ in range(12))
    if len(password)<8:
        raise HTTPException(400,"La contraseña temporal debe tener al menos 8 caracteres")
    now=datetime.now().isoformat(timespec="seconds")
    with db() as con:
        con.execute(
            "UPDATE users SET password_hash=?,must_change_password=1,session_version=COALESCE(session_version,1)+1,updated_at=? WHERE id=?",
            (hash_password(password),now,user_id)
        )
    # Registrar reset sin incluir contraseña temporal en la bitácora.
    try:
        from v405_user_access_history import record_event
        record_event(sys.modules[__name__],request,"password_reset",user=dict(target))
    except Exception:
        pass
    return {
        "ok":True,
        "message":"Contraseña temporal generada. El usuario deberá cambiarla en el siguiente inicio.",
        "temporary_password":password
    }


@app.post("/api/me/change-password")
async def change_my_password(request: Request):
    actor=require_user(request)
    body=await request.json()
    current=str(body.get("current_password") or "")
    new=str(body.get("new_password") or "")
    confirm=str(body.get("confirm_password") or "")
    if len(new)<8:
        raise HTTPException(400,"La nueva contraseña debe tener al menos 8 caracteres")
    if new!=confirm:
        raise HTTPException(400,"Las contraseñas no coinciden")
    with db() as con:
        row=con.execute("SELECT * FROM users WHERE id=?",(actor["id"],)).fetchone()
    if not row or not verify_password(current,row["password_hash"]):
        raise HTTPException(401,"La contraseña actual no es correcta")
    now=datetime.now().isoformat(timespec="seconds")
    with db() as con:
        con.execute(
            "UPDATE users SET password_hash=?,must_change_password=0,session_version=COALESCE(session_version,1)+1,updated_at=? WHERE id=?",
            (hash_password(new),now,actor["id"])
        )
        row2=con.execute("SELECT session_version FROM users WHERE id=?",(actor["id"],)).fetchone()
    request.session["sv"]=int(row2["session_version"])
    try:
        from v405_user_access_history import record_event
        record_event(sys.modules[__name__],request,"password_reset",user=dict(row))
    except Exception:
        pass
    return {"ok":True,"message":"Contraseña actualizada correctamente"}

@app.post("/api/me/complete-temporary-password")
async def complete_temporary_password(request: Request):
    actor=require_user(request)
    body=await request.json()
    new=str(body.get("new_password") or "")
    confirm=str(body.get("confirm_password") or "")
    if len(new)<8:
        raise HTTPException(400,"La nueva contraseña debe tener al menos 8 caracteres")
    if new!=confirm:
        raise HTTPException(400,"Las contraseñas no coinciden")
    now=datetime.now().isoformat(timespec="seconds")
    with db() as con:
        con.execute(
            "UPDATE users SET password_hash=?,must_change_password=0,session_version=COALESCE(session_version,1)+1,updated_at=? WHERE id=?",
            (hash_password(new),now,actor["id"])
        )
        row=con.execute("SELECT session_version FROM users WHERE id=?",(actor["id"],)).fetchone()
    request.session["sv"]=int(row["session_version"])
    return {"ok":True,"message":"Nueva contraseña guardada"}

@app.post("/api/users/{user_id}/status")
async def set_user_status(user_id: int, request: Request):
    actor=require_user(request,("superadmin","admin"))
    target=_target_user_for_actor(actor,user_id)
    if int(target["id"])==int(actor["id"]):
        raise HTTPException(400,"No puedes desactivar tu propio usuario")
    if target["role"]=="superadmin":
        raise HTTPException(403,"No puedes desactivar al Super Administrador")
    body=await request.json()
    active=1 if bool(body.get("active")) else 0
    with db() as con:
        con.execute("UPDATE users SET active=?,session_version=COALESCE(session_version,1)+1,updated_at=? WHERE id=?",(active,datetime.now().isoformat(timespec="seconds"),user_id))
    return {"ok":True,"message":"Estado actualizado"}

@app.delete("/api/users/{user_id}")
def delete_user(user_id: int, request: Request):
    actor=require_user(request,("superadmin","admin"))
    with db() as con:
        target=con.execute("SELECT id,username,role FROM users WHERE id=?",(user_id,)).fetchone()
        if not target: raise HTTPException(404,"Usuario no encontrado")
        if int(target["id"])==int(actor["id"]): raise HTTPException(400,"No puedes eliminar tu propio usuario")
        if target["role"]=="superadmin":
            if actor["role"]=="admin": raise HTTPException(404,"Usuario no encontrado")
            raise HTTPException(403,"El propietario del sistema no se puede eliminar")
        con.execute("DELETE FROM users WHERE id=?",(user_id,))
    return {"ok":True,"deleted":target["username"]}

@app.get("/api/system/status")
def get_system_status(request: Request):
    require_user(request,("superadmin",))
    return system_status()

@app.post("/api/system/action")
async def system_action(request: Request):
    u=require_user(request,("superadmin",)); body=await request.json()
    password=str(body.get("password") or ""); action=str(body.get("action") or "").lower(); confirmation=str(body.get("confirmation") or "")
    with db() as con: row=con.execute("SELECT password_hash FROM users WHERE id=?",(u["id"],)).fetchone()
    if not row or not verify_password(password,row["password_hash"]): raise HTTPException(401,"Contraseña del propietario incorrecta")
    if action=="suspend":
        set_system_status("suspended",u["username"]); return {"ok":True,"status":"suspended"}
    if action=="activate":
        set_system_status("active",u["username"]); return {"ok":True,"status":"active"}
    if action=="delete":
        if confirmation!="ELIMINAR SISTEMA": raise HTTPException(400,"Escribe exactamente ELIMINAR SISTEMA")
        with db() as con: con.execute("DELETE FROM users WHERE role<>'superadmin'")
        set_system_status("deleted",u["username"])
        return {"ok":True,"status":"deleted","note":"Sistema bloqueado y usuarios no propietarios eliminados. El servicio del hosting debe eliminarse desde el proveedor para borrar la URL."}
    raise HTTPException(400,"Acción inválida")


def _norm_section_name(value: str):
    key=login_key(value)
    if "dama" in key:
        return "Dama"
    if "caballero" in key:
        return "Caballero"
    if any(x in key for x in ("infantil","nino","nina","bebe","beba")):
        return "Infantil"
    return str(value or "Sin sección").strip() or "Sin sección"

def _snapshot_metric_for_section(snapshot: dict, section: str="Todas"):
    """Métrica de una tienda para toda la tienda o una sección del PDF."""
    if not section or section=="Todas":
        cap=float(snapshot.get("curve") or 0)
        ex=float(snapshot.get("existence") or 0)
        sug=float(snapshot.get("vpd") or 0)
        return {
            "store":snapshot.get("store",""),"suggested":sug,"existence":ex,
            "floor":float(snapshot.get("floor") or 0),"warehouse":float(snapshot.get("warehouse") or 0),
            "capacity":cap,"ddi":ex/sug if sug else 0.0,
            "occupancy":ex/cap*100 if cap else None,"available":True
        }
    want=login_key(section)
    section_rows=(snapshot.get("breakdowns") or {}).get("section") or []
    matches=[r for r in section_rows if login_key(_norm_section_name(r.get("label") or r.get("section") or ""))==want]
    if not matches:
        return {
            "store":snapshot.get("store",""),"suggested":None,"existence":None,"floor":None,
            "warehouse":None,"capacity":None,"ddi":None,"occupancy":None,"available":False
        }
    cap=sum(float(r.get("curve") or 0) for r in matches)
    ex=sum(float(r.get("existence") or 0) for r in matches)
    sug=sum(float(r.get("vpd") or 0) for r in matches)
    floor=sum(float(r.get("floor") or 0) for r in matches)
    wh=sum(float(r.get("warehouse") or 0) for r in matches)
    return {
        "store":snapshot.get("store",""),"suggested":sug,"existence":ex,"floor":floor,"warehouse":wh,
        "capacity":cap,"ddi":ex/sug if sug else 0.0,"occupancy":ex/cap*100 if cap else None,"available":True
    }

def _scope_snapshot(snapshot: dict, section: str="Todas"):
    """Crea una vista del snapshot limitada a sección sin modificar el original."""
    if not section or section=="Todas":
        return snapshot
    metric=_snapshot_metric_for_section(snapshot,section)
    if not metric.get("available"):
        return None
    out=dict(snapshot)
    out.update({
        "curve":metric["capacity"],"existence":metric["existence"],"floor":metric["floor"],
        "warehouse":metric["warehouse"],"vpd":metric["suggested"],"ddi":metric["ddi"]
    })
    wanted=login_key(section)
    breakdowns={}
    for key, values in (snapshot.get("breakdowns") or {}).items():
        if not isinstance(values,list):
            breakdowns[key]=values
            continue
        if key=="section":
            breakdowns[key]=[r for r in values if login_key(_norm_section_name(r.get("label") or r.get("section") or ""))==wanted]
        elif key=="rubro":
            breakdowns[key]=[r for r in values if login_key(_norm_section_name(r.get("section") or r.get("section_detail") or ""))==wanted]
        else:
            breakdowns[key]=values
    out["breakdowns"]=breakdowns
    out["model_rankings"]=[
        r for r in (snapshot.get("model_rankings") or [])
        if login_key(_norm_section_name(r.get("world") or r.get("world_detail") or ""))==wanted
    ]
    return out

def _capacity_unique_model_sets():
    """Modelos únicos por tienda/sección/subcategoría usando el Excel estructural cacheado."""
    result={}
    try:
        frame=_latest_capacity_frame()
        if frame.empty:
            return result
        for (store,section,rubro), grp in frame.groupby(["Tienda","Sección","Subcategoría"],dropna=False):
            ids=set()
            for col in ("ID_ART","Modelo"):
                if col in grp.columns:
                    ids.update(str(x).strip() for x in grp[col].dropna().tolist() if str(x).strip() not in ("","nan","None"))
            result[(login_key(store),login_key(section),login_key(rubro))]=ids
    except Exception as exc:
        print(f"[V44] No se pudo construir catálogo único: {type(exc).__name__}: {exc}")
        return {}
    return result





CAPACITY_NORMALIZED_DIR = DATA_ROOT / "capacity_normalized"
CAPACITY_NORMALIZED_DIR.mkdir(parents=True, exist_ok=True)
CAPACITY_CACHE_SCHEMA = 53

_CAPACITY_STORE_ALIAS_BY_KEY={
    login_key("Guadalajara"):"Atemajac",
    login_key("Atemajac"):"Atemajac",
    login_key("Guadalajara Miravalle"):"Miravalle",
    login_key("Miravalle Guadalajara"):"Miravalle",
    login_key("Miravalle"):"Miravalle",
}

def _canonical_capacity_store_name(value: str) -> str:
    raw=str(value or "").strip()
    return _CAPACITY_STORE_ALIAS_BY_KEY.get(login_key(raw),raw)

def _canonical_capacity_store_key(value: str) -> str:
    return login_key(_canonical_capacity_store_name(value))

def _capacity_store_match_keys(value: str) -> set[str]:
    key=_canonical_capacity_store_key(value)
    if key==login_key("Atemajac"):
        return {login_key("Atemajac"),login_key("Guadalajara")}
    if key==login_key("Miravalle"):
        return {login_key("Miravalle"),login_key("Guadalajara Miravalle"),login_key("Miravalle Guadalajara")}
    return {key}

def _capacity_cache_path(entry_id: str) -> Path:
    safe=re.sub(r"[^0-9A-Za-z_-]+","_",str(entry_id or "capacity"))
    return CAPACITY_NORMALIZED_DIR / f"capacity_{safe}_v{CAPACITY_CACHE_SCHEMA}.pkl.gz"


def _save_compressed_capacity_cache(frame: pd.DataFrame, target: Path) -> None:
    """Guardar caches reconstruibles comprimidos, sin tocar fuentes ni históricos.

    Se escribe un temporal en el mismo disco, se verifica el CRC y sólo entonces
    se sustituye el destino. En caso de falta de espacio el cache previo sigue
    intacto y el temporal se limpia.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".pkl.gz", dir=str(target.parent)
    )
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        frame.to_pickle(temporary, compression={"method": "gzip", "compresslevel": 3})
        # Leer el flujo completo comprueba su integridad sin cargar otro DataFrame.
        with gzip.open(temporary, "rb") as stream:
            while stream.read(1024 * 1024):
                pass
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _migrate_existing_capacity_cache_files() -> None:
    """Reduce el espacio de los pickles viejos por streaming, sin usar RAM extra.

    Sólo afecta caches regenerables en capacity_normalized. Conserva cada
    .pkl hasta verificar SHA-256 del contenido descomprimido de su reemplazo
    y actualizar las referencias del manifiesto.
    """
    from commercial import storage as _commercial_storage
    migrated=0
    recovered=0
    for source in sorted(CAPACITY_NORMALIZED_DIR.glob("capacity_*.pkl")):
        with _RESOURCE_HEAVY_LOCK:
            temporary=None
            try:
                if not source.is_file():
                    continue
                with source.open("rb") as handle:
                    if handle.read(2)==b"\x1f\x8b":
                        # Un pickle ya comprimido, aunque tenga extensión vieja.
                        continue
                if shutil.disk_usage(CAPACITY_NORMALIZED_DIR).free < 8*1024*1024:
                    print("[STORAGE] Sin espacio para migrar caches; se conserva el original",flush=True)
                    break
                target=source.with_name(source.name+".gz")
                source_size=source.stat().st_size
                original_digest=hashlib.sha256()
                with source.open("rb") as stream:
                    for chunk in iter(lambda:stream.read(1024*1024),b""):
                        original_digest.update(chunk)

                def gzip_matches() -> bool:
                    if not target.is_file():
                        return False
                    verified=hashlib.sha256()
                    with gzip.open(target,"rb") as handle:
                        for part in iter(lambda:handle.read(1024*1024),b""):
                            verified.update(part)
                    return verified.digest()==original_digest.digest()

                if not gzip_matches():
                    fd,name=tempfile.mkstemp(
                        dir=str(source.parent),
                        prefix=target.name+".",suffix=".pkl.gz"
                    )
                    os.close(fd)
                    temporary=Path(name)
                    with source.open("rb") as raw, gzip.open(temporary,"wb",compresslevel=3) as compressed:
                        shutil.copyfileobj(raw,compressed,length=1024*1024)
                    verified=hashlib.sha256()
                    with gzip.open(temporary,"rb") as handle:
                        for chunk in iter(lambda:handle.read(1024*1024),b""):
                            verified.update(chunk)
                    if verified.digest()!=original_digest.digest():
                        raise ValueError("El cache comprimido no coincide con el original")
                    os.replace(temporary,target)

                old_ref=str(source.relative_to(DATA_ROOT))
                new_ref=str(target.relative_to(DATA_ROOT))
                with _commercial_storage._manifest_lock:
                    manifest=load_manifest()
                    changed=False
                    for category in ("capacities","bonus_initial_capacity_entries"):
                        for entry in manifest.get(category,[]) or []:
                            if str(entry.get("cache_file") or "")==old_ref:
                                entry["cache_file"]=new_ref
                                changed=True
                    if changed:
                        save_manifest(manifest)
                # La fuente Excel nunca se borra; sólo este pickle verificado.
                source.unlink()
                migrated+=1
                recovered+=max(0,source_size-target.stat().st_size)
            except Exception as exc:
                print(f"[STORAGE] Cache anterior conservado: {type(exc).__name__}: {exc}",flush=True)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
    print(f"[STORAGE] Caches migrados: {migrated}; ahorro_MB={recovered//(1024*1024)}",flush=True)
    _log_storage_inventory()


def _prepare_capacity_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Reduce el catálogo a una fracción de su memoria y precalcula ubicaciones.

    Los textos del Excel se repiten miles de veces. Como objetos Python ocupaban
    más de 300 MB; como categorías conservan el mismo valor con códigos compactos.
    La conversión se hace columna por columna para no duplicar el catálogo entero.
    """
    if not isinstance(frame,pd.DataFrame) or frame.empty:
        return frame
    # Canonicalizar tiendas incluso si el pickle ya estaba normalizado.
    # En el Excel, Atemajac llega como "Guadalajara" y Miravalle puede llegar
    # como "Guadalajara Miravalle". Esta normalización debe ocurrir antes del
    # early-return para no conservar aliases viejos en memoria.
    if "Tienda" in frame.columns:
        stores=frame["Tienda"].fillna("").astype(str).str.strip()
        canonical=stores.map(_canonical_capacity_store_name)
        frame["Tienda"]=canonical
        frame["_TiendaKey"]=pd.Categorical(canonical.map(login_key))
        del stores,canonical

    ready=(
        int(frame.attrs.get("capacity_cache_schema") or 0)==CAPACITY_CACHE_SCHEMA
        and "Área reporte" in frame.columns and "Pasillo operativo" in frame.columns
        and "_TiendaKey" in frame.columns and "_SeccionKey" in frame.columns
    )
    if ready:
        return frame

    date_columns={"Última entrada CEDIS a tienda"}
    numeric_columns={
        "Existencia piso","Existencia bodega","Existencia","Existencia CEDIS","Tránsito","VPD","DDI",
        "Venta pzas 7","Venta pzas 30","Venta pzas","Venta pzas año","Venta $ 7","Venta $ mes","Venta $",
        "Costo unitario","Precio unitario","Inversión","Utilidad %","Utilidad $",
        "Capacidad","Excedente","Pzas última entrada",
    }
    for column in list(frame.columns):
        if column in date_columns or column in numeric_columns:
            continue
        series=frame[column]
        if isinstance(series.dtype,pd.CategoricalDtype):
            continue
        if pd.api.types.is_object_dtype(series.dtype) or pd.api.types.is_string_dtype(series.dtype):
            clean=series.fillna("").astype(str).str.strip()
            frame[column]=pd.Categorical(clean)
            del clean

    # Estas dos clasificaciones eran la parte más costosa de cada consulta. Se
    # calculan una sola vez al cargar/migrar el archivo y también se categorizan.
    if "Área reporte" not in frame.columns:
        frame["Área reporte"]=pd.Categorical(_capacity_area_report_series(frame))
    if "Pasillo operativo" not in frame.columns:
        frame["Pasillo operativo"]=pd.Categorical(_operational_location_series(frame))

    frame["_TiendaKey"]=pd.Categorical(frame.get("Tienda",pd.Series("",index=frame.index)).astype(str).map(login_key))
    frame["_SeccionKey"]=pd.Categorical(frame.get("Sección",pd.Series("",index=frame.index)).astype(str).map(login_key))
    frame["_CatalogKey"]=pd.Categorical(frame.get("Tipo catálogo",pd.Series("",index=frame.index)).astype(str).map(login_key))
    frame.attrs["capacity_cache_schema"]=CAPACITY_CACHE_SCHEMA
    _release_process_memory()
    return frame

def _load_capacity_cache(entry: dict) -> pd.DataFrame:
    try:
        cache_rel=str(entry.get("cache_file") or "").strip()
        cache_path=(DATA_ROOT/cache_rel) if cache_rel else _capacity_cache_path(str(entry.get("id") or ""))
        if not cache_path.exists():
            compressed=_capacity_cache_path(str(entry.get("id") or ""))
            for candidate in (compressed,compressed.with_suffix("")):
                if candidate.exists():
                    cache_path=candidate
                    break
        if cache_path.exists() and cache_path.is_file():
            frame=pd.read_pickle(cache_path)
            if isinstance(frame,pd.DataFrame):
                old_schema=int(frame.attrs.get("capacity_cache_schema") or 0)
                if old_schema != CAPACITY_CACHE_SCHEMA:
                    # V49 necesita columnas que no existían en el pickle normalizado:
                    # venta anual, existencia CEDIS y estatus de catálogo. Volver al
                    # Excel fuente una sola vez evita fabricar ceros a partir del cache viejo.
                    return pd.DataFrame()
                frame=_prepare_capacity_frame(frame)
                target=_capacity_cache_path(str(entry.get("id") or ""))
                if old_schema!=CAPACITY_CACHE_SCHEMA or cache_path!=target:
                    try:
                        _save_compressed_capacity_cache(frame,target)
                        update_entry("capacities",str(entry.get("id") or ""),cache_file=str(target.relative_to(DATA_ROOT)))
                        # Se retira únicamente el cache .pkl luego de verificar
                        # la nueva versión; nunca el Excel ni el histórico.
                        if (cache_path.parent==CAPACITY_NORMALIZED_DIR
                                and cache_path!=target and cache_path.suffix==".pkl"):
                            cache_path.unlink(missing_ok=True)
                    except (OSError, ValueError) as exc:
                        # Si aún no hay espacio para migrar, el pickle válido
                        # anterior sigue disponible para los reportes.
                        print(f"[CAPACITY] Se conservó cache anterior: {type(exc).__name__}: {exc}",flush=True)
                return frame
    except Exception as exc:
        print(f"[V44] Cache capacidades no disponible: {type(exc).__name__}: {exc}")
    return pd.DataFrame()

_CAPACITY_FRAME_CACHE = {"path": "", "mtime": None, "frame": None}
_CAPACITY_ANALYTICS_LOCK=_RESOURCE_HEAVY_LOCK


def _serialized_capacity(func):
    """Evita picos por varias copias simultáneas del catálogo de 196 mil filas."""
    @wraps(func)
    def wrapped(*args,**kwargs):
        with _CAPACITY_ANALYTICS_LOCK:
            try:
                return func(*args,**kwargs)
            finally:
                _release_process_memory()
    return wrapped

def _latest_capacity_frame() -> pd.DataFrame:
    try:
        manifest=load_manifest()
        caps=[x for x in manifest.get("capacities",[]) if str(x.get("status") or "").lower()=="procesado"]
        if not caps:
            return pd.DataFrame()
        entry=sorted(caps,key=lambda x:str(x.get("uploaded_at") or x.get("created_at") or ""))[-1]
        path=resolve_entry_path(entry)
        mtime=path.stat().st_mtime if path.exists() else None
        cached=_CAPACITY_FRAME_CACHE.get("frame")
        if cached is not None and _CAPACITY_FRAME_CACHE.get("path")==str(path) and _CAPACITY_FRAME_CACHE.get("mtime")==mtime:
            return cached

        # V44: primero usa el catálogo normalizado persistente. Evita volver a leer
        # las ~196 mil filas del XLSX en cada reinicio/consulta.
        frame=_load_capacity_cache(entry)
        if frame.empty:
            frame=read_capacity_file(path)
            if isinstance(frame,pd.DataFrame) and not frame.empty:
                frame=_prepare_capacity_frame(frame)
                cache_path=_capacity_cache_path(str(entry.get("id") or ""))
                try:
                    _save_compressed_capacity_cache(frame,cache_path)
                    update_entry("capacities",str(entry.get("id") or ""),cache_file=str(cache_path.relative_to(DATA_ROOT)))
                except Exception as cache_exc:
                    print(f"[V44] No se pudo persistir cache capacidades: {cache_exc}")
        if isinstance(frame,pd.DataFrame):
            frame=_prepare_capacity_frame(frame)
            _CAPACITY_FRAME_CACHE.update({"path":str(path),"mtime":mtime,"frame":frame})
            return frame
        return pd.DataFrame()
    except Exception as exc:
        print(f"[V44] Error leyendo capacidad procesada: {type(exc).__name__}: {exc}")
        return pd.DataFrame()


def _scope_capacity(frame: pd.DataFrame, store: str="Compañía", section: str="Todas", catalog: str="Todos") -> pd.DataFrame:
    """Aplica filtros sin duplicar el catálogo completo en memoria."""
    if frame is None or frame.empty:
        return pd.DataFrame()
    mask=None
    if store and store!="Compañía" and "Tienda" in frame.columns:
        if "_TiendaKey" in frame.columns:
            current=frame["_TiendaKey"].astype(str).eq(login_key(store))
        else:
            current=frame["Tienda"].astype(str).map(login_key).eq(login_key(store))
        mask=current if mask is None else (mask & current)
    if section and section!="Todas" and "Sección" in frame.columns:
        if "_SeccionKey" in frame.columns:
            current=frame["_SeccionKey"].astype(str).eq(login_key(section))
        else:
            current=frame["Sección"].astype(str).map(login_key).eq(login_key(section))
        mask=current if mask is None else (mask & current)
    if catalog and catalog not in ("Todos","Todas","") and "Tipo catálogo" in frame.columns:
        if "_CatalogKey" in frame.columns:
            current=frame["_CatalogKey"].astype(str).eq(login_key(catalog))
        else:
            current=frame["Tipo catálogo"].astype(str).map(login_key).eq(login_key(catalog))
        mask=current if mask is None else (mask & current)
    # En Compañía/Todas devuelve la referencia original: los consumidores sólo
    # agrupan/leen este frame, por lo que una copia de 196 mil filas era innecesaria.
    return frame if mask is None else frame.loc[mask]

def _first_non_empty(series: pd.Series, fallback: str="") -> str:
    for value in series.fillna("").astype(str):
        value=value.strip()
        if value and value.lower() not in ("nan","none"):
            return value
    return fallback


def _combine_labels(values, limit: int=3) -> str:
    items=[]
    for value in values:
        text=str(value or "").strip()
        if not text or text.lower() in ("nan","none") or text in items:
            continue
        items.append(text)
    if not items:
        return ""
    if len(items)<=limit:
        return " / ".join(items)
    return " / ".join(items[:limit])+f" +{len(items)-limit}"


def _aggregate_capacity_models(frame: pd.DataFrame, store: str="Compañía", section: str="Todas", catalog: str="Todos") -> pd.DataFrame:
    work=_scope_capacity(frame,store,section,catalog)
    if work.empty:
        return pd.DataFrame()
    grouped=[]
    for id_art, g in work.groupby("ID_ART", dropna=False):
        ids=set(str(x).strip() for x in g["ID_ART"].dropna().tolist() if str(x).strip())
        grouped.append({
            "id_art": _first_non_empty(g.get("ID_ART", pd.Series(dtype=str)), str(id_art)),
            "model": _first_non_empty(g.get("Modelo", pd.Series(dtype=str)), str(id_art)),
            "brand": _first_non_empty(g.get("Marca", pd.Series(dtype=str)), "Sin marca"),
            "section": _first_non_empty(g.get("Sección", pd.Series(dtype=str)), "Sin sección"),
            "rubro": _first_non_empty(g.get("Subcategoría", pd.Series(dtype=str)), _first_non_empty(g.get("Categoría", pd.Series(dtype=str)), "Sin rubro")),
            "store": _combine_labels(g.get("Tienda", pd.Series(dtype=str))),
            "location": _combine_labels(g.get("Ubicación detalle", g.get("Pasillo", pd.Series(dtype=str)))),
            "area": _combine_labels(g.get("Ubicación", pd.Series(dtype=str))),
            "exhibition": _combine_labels(g.get("Exhibición", pd.Series(dtype=str))),
            "exhibition_locations": _combine_labels(g.loc[g.get("Exhibición",pd.Series(index=g.index,dtype=str)).fillna('').astype(str).str.strip()!='', g.columns[g.columns.get_loc('Ubicación detalle')] if 'Ubicación detalle' in g.columns else 'Pasillo']) if ('Ubicación detalle' in g.columns or 'Pasillo' in g.columns) else "",
            "existence": float(pd.to_numeric(g.get("Existencia",0),errors="coerce").fillna(0).sum()),
            "floor": float(pd.to_numeric(g.get("Existencia piso",0),errors="coerce").fillna(0).sum()),
            "warehouse": float(pd.to_numeric(g.get("Existencia bodega",0),errors="coerce").fillna(0).sum()),
            "suggested": float(pd.to_numeric(g.get("VPD",0),errors="coerce").fillna(0).sum()),
            "ddi": float(pd.to_numeric(g.get("DDI",0),errors="coerce").fillna(0).replace([np.inf,-np.inf], np.nan).mean()) if len(g) else 0,
            "capacity": float(pd.to_numeric(g.get("Capacidad",0),errors="coerce").fillna(0).sum()),
            "sales_pzas": float(pd.to_numeric(g.get("Venta pzas", g.get("Venta pzas 30",0)),errors="coerce").fillna(0).sum()),
            "sales_pzas_30": float(pd.to_numeric(g.get("Venta pzas 30",0),errors="coerce").fillna(0).sum()),
            "sales_value_7": float(pd.to_numeric(g.get("Venta $ 7", g.get("Venta $",0)),errors="coerce").fillna(0).sum()),
            "sales_value_month": float(pd.to_numeric(g.get("Venta $ mes", g.get("Venta $",0)),errors="coerce").fillna(0).sum()),
            "sales_value": float(pd.to_numeric(g.get("Venta $ 7", g.get("Venta $",0)),errors="coerce").fillna(0).sum()),
            "catalog": _first_non_empty(g.get("Tipo catálogo", pd.Series(dtype=str)), ""),
            "ultima_cedis": pd.to_datetime(g.get("Última entrada CEDIS a tienda", pd.Series(dtype='datetime64[ns]')),errors='coerce').max(),
            "pzas_ult_cedis": float(pd.to_numeric(g.get("Pzas última entrada",0),errors='coerce').fillna(0).sum()),
            "stores_count": int(g.get("Tienda", pd.Series(dtype=str)).astype(str).str.strip().replace({'nan':''}).ne('').sum()),
        })
    out=pd.DataFrame(grouped)
    out["ddi"] = pd.to_numeric(out["ddi"],errors="coerce").fillna(0.0)
    out["occupancy"] = out.apply(lambda r: (r["existence"] / r["capacity"] * 100) if r["capacity"] else None, axis=1)
    out["ultima_cedis_fmt"] = out["ultima_cedis"].dt.strftime("%Y-%m-%d").fillna("")
    return out


_CAPACITY_RECURRENCE_CACHE={}


def _capacity_previous_entries(period: str, limit: int=2) -> list[dict]:
    current=_capacity_source_entry(period)
    if not current:
        return []
    current_date=_capacity_report_date(current)
    by_week={}
    for entry in _capacity_processed_entries():
        if str(entry.get("id") or "")==str(current.get("id") or ""):
            continue
        report_date=_capacity_report_date(entry)
        if report_date>=current_date:
            continue
        iso=report_date.isocalendar(); key=f"{iso.year}-W{iso.week:02d}"
        previous=by_week.get(key)
        if previous is None or str(entry.get("uploaded_at") or "")>str(previous.get("uploaded_at") or ""):
            by_week[key]=entry
    return sorted(by_week.values(),key=lambda e:_capacity_report_date(e),reverse=True)[:limit]


def _capacity_low_suggested_ids(entry: dict, store: str, section: str, catalog: str) -> set[str]:
    key=(str(entry.get("id") or ""),login_key(store),login_key(section),login_key(catalog))
    cached=_CAPACITY_RECURRENCE_CACHE.get(key)
    if cached is not None:
        return set(cached)
    frame=_load_capacity_cache(entry)
    if frame.empty:
        path=resolve_entry_path(entry)
        frame=_prepare_capacity_frame(read_capacity_file(path))
    work=_capacity_scope_v45(frame,store,section,catalog)
    if work.empty or "ID_ART" not in work.columns:
        ids=set()
    else:
        article=work["ID_ART"].fillna("").astype(str).str.strip()
        suggested=pd.to_numeric(work.get("VPD",0),errors="coerce").fillna(0.0)
        totals=suggested.groupby(article).sum()
        ids={str(value) for value in totals[totals<=1.0].index if str(value) not in ("","nan","None")}
    if len(_CAPACITY_RECURRENCE_CACHE)>=48:
        _CAPACITY_RECURRENCE_CACHE.pop(next(iter(_CAPACITY_RECURRENCE_CACHE)))
    _CAPACITY_RECURRENCE_CACHE[key]=set(ids)
    del work,frame
    _release_process_memory()
    return ids


def _capacity_recurrence_counts(current_ids: set[str], period: str, store: str, section: str, catalog: str) -> dict[str,int]:
    active=set(current_ids); counts={value:0 for value in active}
    for entry in _capacity_previous_entries(period,2):
        previous=_capacity_low_suggested_ids(entry,store,section,catalog)
        active={value for value in active if value in previous}
        for value in active:
            counts[value]+=1
        if not active:
            break
    return counts


def _capacity_model_rows(store: str="Compañía", section: str="Todas", mode: str="80_20", period: str="", catalog: str="Todos"):
    """Reportes de modelos desde el catálogo de capacidades.

    V44: agregación vectorizada. La versión anterior recorría grupo por grupo los
    ~17 mil ID_ART del Excel (195k+ filas), lo que podía tardar varios minutos y
    disparar el timeout del navegador. Aquí primero se agregan columnas numéricas
    con groupby nativo de pandas y sólo se construyen etiquetas de ubicación/
    exhibición para los modelos que realmente se van a devolver.
    """
    frame=_capacity_frame_for_period(period)
    if frame is None or frame.empty:
        return []
    work=_capacity_scope_v45(frame,store,section,catalog)
    if work.empty or "ID_ART" not in work.columns:
        return []

    work["__id"] = work["ID_ART"].fillna("").astype(str).str.strip()
    work=work[~work["__id"].isin(["","nan","None"])]
    if work.empty:
        return []

    # Columnas numéricas: convertir una sola vez y agregar con rutinas vectorizadas.
    num_sources={
        "existence":"Existencia",
        "floor":"Existencia piso",
        "warehouse":"Existencia bodega",
        "suggested":"VPD",
        "capacity":"Capacidad",
        "sales_pzas_7":"Venta pzas 7",
        "sales_pzas_month":"Venta pzas",
        "sales_pzas_30":"Venta pzas 30",
        "sales_value_7":"Venta $ 7",
        "sales_value_month":"Venta $ mes",
        "pzas_ult_cedis":"Pzas última entrada",
    }
    num_frame=pd.DataFrame(index=work.index)
    num_frame["__id"]=work["__id"]
    num_frame["__store"]=work.get("Tienda",pd.Series("",index=work.index)).fillna("").astype(str).map(_canonical_capacity_store_key)
    for dest,src in num_sources.items():
        if src in work.columns:
            num_frame[dest]=pd.to_numeric(work[src],errors="coerce").fillna(0.0)
        else:
            num_frame[dest]=0.0

    # El archivo puede repetir el mismo ID_ART de una tienda por tener más de una
    # ubicación/exhibición. Existencia, sugerido y ventas son métricas del modelo,
    # no de cada ubicación; sumarlas duplicaba valores. Primero conservar el valor
    # de la tienda/modelo y sólo después sumar entre tiendas para Compañía.
    numeric_cols=[x for x in num_sources if x in num_frame.columns]
    per_store=num_frame.groupby(["__store","__id"],sort=False,observed=True)[numeric_cols].max()
    numeric=per_store.groupby(level="__id",sort=False).sum(numeric_only=True)

    # Existencia CEDIS es inventario central por modelo y suele repetirse en
    # varias filas/ubicaciones. Se conserva el máximo por ID_ART para evitar
    # duplicarlo al agregar una tienda o toda la compañía.
    if "Existencia CEDIS" in work.columns:
        cedis_src=pd.to_numeric(work["Existencia CEDIS"],errors="coerce").fillna(0.0)
        cedis=cedis_src.groupby(work["__id"]).max().rename("cedis")
        numeric=numeric.join(cedis,how="left")
    else:
        numeric["cedis"]=0.0
    numeric["cedis"]=pd.to_numeric(numeric["cedis"],errors="coerce").fillna(0.0)

    # DDI del archivo = Días de inventario SUG 7. No se suma; se conserva el
    # promedio de los registros que forman el modelo en el alcance seleccionado.
    if "DDI" in work.columns:
        ddi_tmp=pd.DataFrame({
            "__store":work.get("Tienda",pd.Series("",index=work.index)).fillna("").astype(str).map(_canonical_capacity_store_key),
            "__id":work["__id"],
            "ddi":pd.to_numeric(work["DDI"],errors="coerce").replace([np.inf,-np.inf],np.nan),
            "suggested":pd.to_numeric(work.get("VPD",0),errors="coerce").fillna(0.0),
        })
        ddi_store=ddi_tmp.groupby(["__store","__id"],sort=False,observed=True).agg({"ddi":"max","suggested":"max"}).reset_index()
        weighted=(ddi_store["ddi"].fillna(0)*ddi_store["suggested"]).groupby(ddi_store["__id"]).sum()
        weights=ddi_store["suggested"].groupby(ddi_store["__id"]).sum().replace(0,np.nan)
        fallback=ddi_store.groupby("__id",sort=False)["ddi"].mean()
        ddi=(weighted/weights).fillna(fallback).rename("ddi")
        numeric=numeric.join(ddi,how="left")
    else:
        numeric["ddi"]=0.0
    numeric["ddi"]=pd.to_numeric(numeric["ddi"],errors="coerce").fillna(0.0)

    # Metadatos estables (primer valor real) sin iterar 17 mil grupos en Python.
    meta_cols={
        "model":"Modelo",
        "brand":"Marca",
        "section":"Sección",
        "rubro":"Subcategoría",
        "catalog":"Tipo catálogo",
    }
    meta_parts=[]
    for dest,src in meta_cols.items():
        if src in work.columns:
            s=work[src].fillna("").astype(str).str.strip().replace({"nan":"","None":""})
            tmp=pd.DataFrame({"__id":work["__id"],dest:s.replace("",pd.NA)})
            meta_parts.append(tmp.groupby("__id",sort=False)[dest].first())
    if meta_parts:
        meta=pd.concat(meta_parts,axis=1)
        numeric=numeric.join(meta,how="left")
    for col,default in (("model",""),("brand","Sin marca"),("section","Sin sección"),("rubro","Sin rubro"),("catalog","")):
        if col not in numeric.columns:
            numeric[col]=default
        numeric[col]=numeric[col].fillna(default).astype(str)
    numeric.loc[numeric["model"].str.strip()=="","model"]=numeric.index[numeric["model"].str.strip()==""]

    if "Última entrada CEDIS a tienda" in work.columns:
        dates=pd.to_datetime(work["Última entrada CEDIS a tienda"],errors="coerce")
        numeric=numeric.join(dates.groupby(work["__id"]).max().rename("ultima_cedis"),how="left")
    else:
        numeric["ultima_cedis"]=pd.NaT
    numeric["ultima_cedis_fmt"]=pd.to_datetime(numeric["ultima_cedis"],errors="coerce").dt.strftime("%Y-%m-%d").fillna("")

    models=numeric.reset_index().rename(columns={"__id":"id_art"})
    is_month=bool(re.fullmatch(r"\d{4}-\d{2}", str(period or "")))
    metric="sales_value_month" if is_month else "sales_value_7"
    if metric not in models.columns or float(pd.to_numeric(models.get(metric,0),errors="coerce").fillna(0).sum())<=0:
        metric="sales_value_7" if "sales_value_7" in models.columns else "sales_value_month"
    models[metric]=pd.to_numeric(models.get(metric,0),errors="coerce").fillna(0.0)
    models["sales_value"]=models[metric]
    pmetric="sales_pzas_month" if is_month else "sales_pzas_7"
    if pmetric not in models.columns:
        pmetric="sales_pzas_30" if "sales_pzas_30" in models.columns else "sales_pzas_month"
    models["sales_pzas"]=pd.to_numeric(models.get(pmetric,0),errors="coerce").fillna(0.0)

    entry=_capacity_source_entry(period)
    report_date=pd.Timestamp(_capacity_report_date(entry)) if entry else pd.Timestamp.now().normalize()
    last_entry=pd.to_datetime(models.get("ultima_cedis",pd.NaT),errors="coerce")
    # Los modelos sin venta y sugerido bajo que acaban de entrar no son
    # realmente lentos todavía. Se separan durante sus primeros 30 días para
    # que la tienda revise exhibición/ubicación sin duplicarlos en ambas tablas.
    zero_eligible=(
        (pd.to_numeric(models.get("suggested",0),errors="coerce").fillna(0)<=1)
        & (pd.to_numeric(models.get("sales_pzas_30",0),errors="coerce").fillna(0)<=0)
        & last_entry.notna()
        & (last_entry>=report_date-pd.Timedelta(days=30))
        & (last_entry<=report_date)
    )

    mode=str(mode or "80_20").lower()
    if mode in ("80_20","8020","top","champions"):
        # El detalle 80/20 debe contener TODO el catálogo de modelos del alcance,
        # ordenado de mayor a menor venta. La columna % Acum. conserva el punto
        # de corte Pareto (80%) sin ocultar el 20% restante.
        selected=models.sort_values([metric,"sales_pzas","existence"],ascending=[False,False,False]).reset_index(drop=True)
        total=float(selected[metric].sum())
        selected["cum_share"]=(selected[metric].cumsum()/total*100) if total>0 else 0.0
    elif mode in ("slow","lentos"):
        selected=models[(pd.to_numeric(models["suggested"],errors="coerce").fillna(0)<=1) | (pd.to_numeric(models["sales_pzas_30"],errors="coerce").fillna(0)<=0)]
        selected=selected[~zero_eligible.reindex(selected.index,fill_value=False)]
        selected=selected.sort_values(["existence","suggested","sales_pzas_30"],ascending=[False,True,True]).head(50).copy()
        selected["cum_share"]=0.0
    elif mode in ("suggested_zero","sin_venta","sug0"):
        selected=models[zero_eligible]
        selected=selected.sort_values(["existence","sales_pzas_30"],ascending=[False,True]).head(80).copy()
        selected["cum_share"]=0.0
    else:
        return []

    if selected.empty:
        return []
    # En 80/20 se devuelven TODOS los modelos que integran el 80% de la venta.
    # Lentos y Sugerido 0 ya tienen sus propios límites operativos arriba.
    # Antes se cortaba a 150 y la tienda veía un 80/20 incompleto.
    if mode not in ("80_20","8020","top","champions"):
        selected=selected.copy()
    selected=selected.reset_index(drop=True)
    selected["rank"]=np.arange(1,len(selected)+1)
    selected["occupancy"]=np.where(pd.to_numeric(selected.get("capacity",0),errors="coerce").fillna(0)>0,
        pd.to_numeric(selected.get("existence",0),errors="coerce").fillna(0)/pd.to_numeric(selected.get("capacity",0),errors="coerce").replace(0,np.nan)*100,np.nan)
    if mode in ("slow","lentos","suggested_zero","sin_venta","sug0"):
        low_ids=set(selected.loc[pd.to_numeric(selected.get("suggested",0),errors="coerce").fillna(0)<=1,"id_art"].astype(str))
        recurrence=_capacity_recurrence_counts(low_ids,period,store,section,catalog)
        selected["recurrence_weeks"]=selected["id_art"].astype(str).map(recurrence).fillna(0).astype(int)
    else:
        selected["recurrence_weeks"]=0

    # Etiquetas de ubicación/exhibición sólo para el subconjunto devuelto.
    ids=set(selected["id_art"].astype(str))
    labels=work[work["__id"].isin(ids)].copy()
    label_map={}
    def compact_labels(src_col):
        if src_col not in labels.columns:
            return {}
        tmp=labels[["__id",src_col]].copy()
        tmp[src_col]=tmp[src_col].fillna("").astype(str).str.strip()
        tmp=tmp[~tmp[src_col].isin(["","nan","None"])].drop_duplicates()
        if tmp.empty:
            return {}
        return tmp.groupby("__id",sort=False)[src_col].agg(lambda s:_combine_labels(s,3)).to_dict()

    location_col=(
        "Pasillo operativo" if "Pasillo operativo" in labels.columns
        else ("Ubicación detalle" if "Ubicación detalle" in labels.columns else ("Pasillo" if "Pasillo" in labels.columns else ""))
    )

    location_map={}
    exhibition_map={}
    jeans_variant_map={}
    jeans_tokens=("FERGINO","SEVEN","SEVEN JEANS","SEVEN ELEVEN","SURPRISE")

    if location_col:
        exp_kind=labels.get("Exhibición",pd.Series("",index=labels.index)).fillna("").astype(str).str.strip()
        area_kind=labels.get("Área reporte",pd.Series("",index=labels.index)).fillna("").astype(str).map(login_key)
        exp_upper=exp_kind.map(login_key).str.upper()
        jeans_variant=(area_kind==login_key("Jeans")) & exp_upper.apply(lambda x:any(tok in x for tok in jeans_tokens))

        # Fergino/Seven/Sprise son ubicaciones dentro de Jeans, aunque el archivo
        # las traiga en la columna Exhibición. No deben mostrarse separadas.
        operational=labels[(exp_kind.isin(["","nan","None","—"])) | jeans_variant].copy()
        if not operational.empty:
            tmp=operational[["__id",location_col]].copy()
            tmp[location_col]=tmp[location_col].fillna("").astype(str).str.strip()
            tmp=tmp[~tmp[location_col].isin(["","nan","None","—"])].drop_duplicates()
            if not tmp.empty:
                location_map=tmp.groupby("__id",sort=False)[location_col].agg(lambda s:_combine_labels(s,3)).to_dict()

        if jeans_variant.any():
            jt=labels.loc[jeans_variant,["__id","Exhibición"]].copy()
            jt["Exhibición"]=jt["Exhibición"].fillna("").astype(str).str.strip()
            jeans_variant_map=jt.groupby("__id",sort=False)["Exhibición"].agg(lambda s:_combine_labels(s,3)).to_dict()

        # Sólo las exhibiciones reales permanecen en la columna Exhibición.
        if "Exhibición" in labels.columns:
            exp=labels.loc[~jeans_variant,["__id",location_col,"Exhibición"]].copy()
            exp["Exhibición"]=exp["Exhibición"].fillna("").astype(str).str.strip()
            exp[location_col]=exp[location_col].fillna("").astype(str).str.strip()
            exp=exp[
                ~exp["Exhibición"].isin(["","nan","None","—"])
                & ~exp[location_col].isin(["","nan","None","—"])
            ].drop_duplicates(["__id","Exhibición",location_col])

            def compact_exhibitions(group):
                kinds={}
                order=[]
                for row in group[[location_col,"Exhibición"]].itertuples(index=False,name=None):
                    raw_loc=str(row[0] or "").strip()
                    kind=str(row[1] or "").strip()
                    if not kind:
                        continue
                    if kind not in kinds:
                        kinds[kind]=[]
                        order.append(kind)
                    nums=re.findall(r"(?<!\d)(\d+[A-Za-z]?)(?!\d)",raw_loc)
                    for number in nums:
                        number=number.upper()
                        if number not in kinds[kind]:
                            kinds[kind].append(number)
                parts=[]
                for kind in order[:5]:
                    nums=kinds.get(kind,[])[:10]
                    parts.append(kind+(" "+", ".join(nums) if nums else ""))
                return " · ".join(parts)

            if not exp.empty:
                for rid,group in exp.groupby("__id",sort=False,observed=True):
                    exhibition_map[str(rid)]=compact_exhibitions(group)

        # Limpieza de ubicaciones redundantes: "Mesa 45 / Mesa" -> "Mesa 45".
        for rid,value in list(location_map.items()):
            items=[x.strip() for x in str(value or "").split(" / ") if x.strip()]
            specific=[]
            for item in items:
                k=login_key(item)
                if k in (login_key("Mesa"),login_key("Jeans")) and any(login_key(x)!=k and login_key(x).startswith(k) for x in items):
                    continue
                if k==login_key("Pasillo colgado") and any("colgad" in login_key(x) and login_key(x)!=k for x in items):
                    continue
                if item not in specific:
                    specific.append(item)
            location_map[rid]=" / ".join(specific[:3])

        # Adjuntar subtipo Jeans a la ubicación operativa, nunca a Exhibición.
        for rid,variant in jeans_variant_map.items():
            base=str(location_map.get(str(rid),"") or "").strip()
            var=str(variant or "").strip()
            if not var:
                continue
            if base and login_key(var) not in login_key(base):
                if login_key(base)==login_key("Jeans"):
                    location_map[str(rid)]="Jeans "+var
                else:
                    location_map[str(rid)]=base+" · "+var
            elif not base:
                location_map[str(rid)]="Jeans "+var

    # Si no hubo exhibiciones reales, conservar la columna vacía. No usar un
    # fallback crudo porque volvería a poner Fergino/Seven en Exhibición.
    store_map=compact_labels("Tienda")

    rows=[]
    for r in selected.itertuples(index=False):
        rid=str(r.id_art)
        base={
            "id_art":rid,
            "model":str(getattr(r,"model",rid) or rid),
            "brand":str(getattr(r,"brand","Sin marca") or "Sin marca"),
            "section":str(getattr(r,"section","Sin sección") or "Sin sección"),
            "rubro":str(getattr(r,"rubro","Sin rubro") or "Sin rubro"),
            "location":location_map.get(rid,""),
            "exhibition":exhibition_map.get(rid,""),
            "store":store_map.get(rid,store if store!="Compañía" else "Compañía"),
            "rank":int(getattr(r,"rank",0) or 0),
            "suggested":float(getattr(r,"suggested",0) or 0),
            "existence":float(getattr(r,"existence",0) or 0),
            "cedis":float(getattr(r,"cedis",0) or 0),
            "capacity":float(getattr(r,"capacity",0) or 0),
            "occupancy":None if pd.isna(getattr(r,"occupancy",np.nan)) else float(getattr(r,"occupancy",0) or 0),
            "sales_pzas_30":float(getattr(r,"sales_pzas_30",0) or 0),
            "sales_pzas":float(getattr(r,"sales_pzas",0) or 0),
            "sales_value":float(getattr(r,"sales_value",0) or 0),
            "floor":float(getattr(r,"floor",0) or 0),
            "warehouse":float(getattr(r,"warehouse",0) or 0),
            "ddi":float(getattr(r,"ddi",0) or 0),
            "ultima_cedis":str(getattr(r,"ultima_cedis_fmt","") or ""),
            "pzas_ult_cedis":float(getattr(r,"pzas_ult_cedis",0) or 0),
            "cum_share":float(getattr(r,"cum_share",0) or 0),
            "recurrence_weeks":int(getattr(r,"recurrence_weeks",0) or 0),
        }
        rows.append(base)
    return rows



def _capacity_8020_summary(store: str="Compañía", section: str="Todas", catalog: str="Todos", period: str="", group_by: str="section"):
    frame=_capacity_frame_for_period(period)
    work=_capacity_scope_v45(frame,store,section,catalog)
    if work.empty or "ID_ART" not in work.columns:
        return {"models_80":0,"models_20":0,"total_models":0,"rows":[]}
    pcol,vcol=_capacity_period_columns(period)
    work["__id"]=work["ID_ART"].fillna("").astype(str).str.strip()
    work=work[~work["__id"].isin(["","nan","None"])]
    if work.empty:return {"models_80":0,"models_20":0,"total_models":0,"rows":[]}
    # Área operativa corregida para V45.
    work["Área reporte"]=_capacity_area_report_series(work)
    # Agregación numérica a nivel modelo.
    agg=pd.DataFrame({"__id":work["__id"]})
    agg["__store"]=work.get("Tienda",pd.Series("",index=work.index)).fillna("").astype(str).map(_canonical_capacity_store_key)
    for dst,src in (("sales_pzas",pcol),("sales_value",vcol),("suggested","VPD"),("existence","Existencia"),("capacity","Capacidad")):
        agg[dst]=pd.to_numeric(work.get(src,0),errors="coerce").fillna(0.0)
    per_store=agg.groupby(["__store","__id"],sort=False,observed=True)[["sales_pzas","sales_value","suggested","existence","capacity"]].max()
    model=per_store.groupby(level="__id",sort=False).sum(numeric_only=True)

    ddi_tmp=pd.DataFrame({
        "__store":agg["__store"],"__id":work["__id"],
        "ddi":pd.to_numeric(work.get("DDI",0),errors="coerce").replace([np.inf,-np.inf],np.nan),
        "suggested":pd.to_numeric(work.get("VPD",0),errors="coerce").fillna(0.0),
    }).groupby(["__store","__id"],sort=False,observed=True).agg({"ddi":"max","suggested":"max"}).reset_index()
    weighted=(ddi_tmp["ddi"].fillna(0)*ddi_tmp["suggested"]).groupby(ddi_tmp["__id"]).sum()
    weights=ddi_tmp["suggested"].groupby(ddi_tmp["__id"]).sum().replace(0,np.nan)
    fallback=ddi_tmp.groupby("__id",sort=False)["ddi"].mean()
    model["ddi"]=(weighted/weights).fillna(fallback).fillna(0.0)
    model=model.sort_values(["sales_value","sales_pzas","existence"],ascending=[False,False,False]).reset_index()
    total=float(model["sales_value"].sum())
    model["cum_share"]=model["sales_value"].cumsum()/total*100 if total>0 else 0.0
    model["segment"]="20"
    if total>0:
        hit=np.flatnonzero(model["cum_share"].to_numpy()>=80.0)
        last=int(hit[0]) if len(hit) else len(model)-1
        model.loc[:last,"segment"]="80"
    else:
        model.loc[:min(len(model)-1,49),"segment"]="80"

    # Dimensiones a nivel modelo. Se elige el valor de mayor venta; si no hay venta,
    # el de mayor existencia para evitar duplicar un mismo ID_ART en varios pasillos/tiendas.
    dim=work[["__id","Sección","Área reporte","Tipo catálogo",vcol,"Existencia"]].copy()
    dim["__sale"]=pd.to_numeric(dim[vcol],errors="coerce").fillna(0.0)
    dim["__exist"]=pd.to_numeric(dim["Existencia"],errors="coerce").fillna(0.0)
    dim=dim.sort_values(["__id","__sale","__exist"],ascending=[True,False,False]).drop_duplicates("__id")
    dim=dim.set_index("__id")
    model=model.set_index("__id").join(dim[["Sección","Área reporte","Tipo catálogo"]],how="left").reset_index()

    group_key={"section":"Sección","area":"Área reporte","catalog":"Tipo catálogo","general":None}.get(str(group_by or "section").lower(),"Sección")
    total_scope=float(model["sales_value"].sum())
    groups=[("General",model)] if group_key is None else list(model.groupby(group_key,dropna=False,sort=False))
    rows=[]
    for label,g in groups:
        label=str(label or "Sin clasificar")
        ex=float(g["existence"].sum());cap=float(g["capacity"].sum());sug=float(g["suggested"].sum())
        weights=g["suggested"].replace(0,np.nan)
        ddi=float((g["ddi"]*g["suggested"]).sum()/sug) if sug else float(g["ddi"].mean() if len(g) else 0)
        sv=float(g["sales_value"].sum())
        rows.append({"label":label,"models_80":int((g["segment"]=="80").sum()),"models_20":int((g["segment"]=="20").sum()),
            "models":int(len(g)),"sales_pzas":float(g["sales_pzas"].sum()),"sales_value":sv,"suggested":sug,"ddi":ddi,
            "capacity":cap,"occupancy":ex/cap*100 if cap else None,"participation":sv/total_scope*100 if total_scope else 0.0})
    rows.sort(key=lambda r:-float(r.get("participation") or 0))
    return {"models_80":int((model["segment"]=="80").sum()),"models_20":int((model["segment"]=="20").sum()),"total_models":int(len(model)),"rows":rows,
        "sales_value":float(model["sales_value"].sum()),"sales_pzas":float(model["sales_pzas"].sum()),"group_by":group_by}


@app.get("/api/model-8020-summary")
@_serialized_capacity
def model_8020_summary(request: Request, week: str|None=None, store: str="Compañía", section: str="Todas", catalog: str="Todos", group_by: str="section"):
    u=require_user(request)
    store=effective_store(u,store)
    payload=_capacity_8020_summary(store,section,catalog,week or "",group_by)
    return {"week":week or "","store":store,"section":section,"catalog":catalog,**payload}


def parse_sales_pdf(path: str | Path, year: int | None=None, month: int | None=None) -> dict:
    path=Path(path)
    record={"file":path.name,"year":year,"month":month,"rows":0,"store":"","status":"Sin información útil"}
    try:
        text=""
        with pdfplumber.open(path) as pdf:
            pieces=[]
            for page in pdf.pages[:3]:
                pieces.append(page.extract_text() or "")
            text="\n".join(pieces)
        store=store_from_filename(path) or _store_from_pdf_text(text)
        record.update({"store":store,"status":"Procesado" if text.strip() else "PDF sin texto legible","rows":1 if text.strip() else 0})
    except Exception as exc:
        record.update({"status":f"Error: {type(exc).__name__}","error":str(exc)})
    return record


def save_sales_pdf_snapshot(entry_id: str, payload: dict):
    try:
        sales_dir=Path(os.environ.get("OPERACIONES_ROPA_DATA", str(Path.home()/"OperacionesRopaData")))/"commercial_data"/"sales_snapshots"
        sales_dir.mkdir(parents=True,exist_ok=True)
        target=sales_dir/f"{entry_id}.json"
        target.write_text(json.dumps(payload,ensure_ascii=False,default=str,indent=2),encoding='utf-8')
    except Exception as exc:
        print(f"[V41] No se pudo guardar snapshot de ventas {entry_id}: {exc}")

def _capacity_location_detail(store: str="Compañía", section: str="Todas", catalog: str="Todos", period: str=""):
    """Detalle de ubicación operativo, vectorizado y basado en Excel capacidades."""
    try:
        frame=_capacity_frame_for_period(period)
        if frame.empty:
            return []
        work=_capacity_scope_v45(frame, store, section, catalog, add_area=True)
        if work.empty:
            return []
        work["Grupo ubicación"]=work.get("Área reporte", _capacity_area_report_series(work)).fillna("").astype(str).str.strip()
        work["Pasillo real"]=work.get("Pasillo operativo",_operational_location_series(work)).fillna("").astype(str).str.strip()
        work=work[work["Pasillo real"].fillna("").astype(str).str.strip().ne("")]
        if work.empty:
            return []
        pcol,vcol=_capacity_period_columns(period)
        group_cols=["Grupo ubicación","Pasillo real"] if store!="Compañía" else ["Tienda","Grupo ubicación","Pasillo real"]
        tmp=work[group_cols].copy()
        tmp["ID_ART"]=work.get("ID_ART",pd.Series("",index=work.index)).fillna("").astype(str).str.strip()
        for dst,src in (("capacity","Capacidad"),("floor","Existencia piso"),("warehouse","Existencia bodega"),("existence","Existencia"),("suggested","VPD"),("sales_pzas",pcol),("sales_value",vcol)):
            tmp[dst]=pd.to_numeric(work.get(src,0),errors="coerce").fillna(0.0)
        ddi=pd.to_numeric(work.get("DDI",0),errors="coerce").fillna(0.0)
        tmp["ddi"]=ddi
        dedupe_keys=group_cols+["ID_ART"]
        tmp_valid=tmp[tmp["ID_ART"].ne("")].copy()
        if not tmp_valid.empty:
            per_model=tmp_valid.groupby(dedupe_keys,dropna=False,sort=False,observed=True).agg({
                "capacity":"max","floor":"max","warehouse":"max","existence":"max","suggested":"max",
                "sales_pzas":"max","sales_value":"max","ddi":"max",
            }).reset_index()
            per_model["ddi_weighted"]=per_model["ddi"]*per_model["suggested"]
            sums=per_model.groupby(group_cols,dropna=False,sort=False)[["capacity","floor","warehouse","existence","suggested","sales_pzas","sales_value","ddi_weighted"]].sum()
            ids=per_model.groupby(group_cols,dropna=False,sort=False)["ID_ART"].nunique().rename("ids")
            agg=sums.join(ids,how="left").fillna({"ids":0}).reset_index()
        else:
            agg=pd.DataFrame(columns=group_cols+["capacity","floor","warehouse","existence","suggested","sales_pzas","sales_value","ddi_weighted","ids"])
        agg["ddi"]=np.where(agg["suggested"]>0,agg["ddi_weighted"]/agg["suggested"],0.0)
        agg["occupancy"]=np.where(agg["capacity"]>0,agg["existence"]/agg["capacity"]*100,np.nan)
        result=[]
        for r in agg.to_dict("records"):
            if store=="Compañía":
                st=r.get("Tienda","")
            else:
                st=store
            result.append({"store":str(st),"group":str(r.get("Grupo ubicación") or ""),"location":str(r.get("Pasillo real") or ""),
                "ids":int(r.get("ids") or 0),"capacity":float(r.get("capacity") or 0),"floor":float(r.get("floor") or 0),
                "warehouse":float(r.get("warehouse") or 0),"existence":float(r.get("existence") or 0),"suggested":float(r.get("suggested") or 0),
                "ddi":float(r.get("ddi") or 0),"occupancy":None if pd.isna(r.get("occupancy")) else float(r.get("occupancy")),
                "sales_pzas":float(r.get("sales_pzas") or 0),"sales_value":float(r.get("sales_value") or 0),
                "section":section if section!="Todas" else "Todas","catalog":catalog,"source":"Excel capacidades"})
        order={"Colgado":1,"Doblado":2,"Jeans":3,"Lencería":4}
        result.sort(key=lambda x:(order.get(x["group"],99),-float(x.get("suggested") or 0),str(x.get("store") or ""),x["location"]))
        return result
    except Exception as exc:
        print(f"[V47] No se pudo construir detalle por ubicación: {type(exc).__name__}: {exc}")
        return []



def _capacity_processed_entries():
    manifest=load_manifest()
    return [x for x in manifest.get("capacities",[]) if str(x.get("status") or "").lower()=="procesado"]


def _capacity_source_entry(period: str=""):
    caps=_capacity_processed_entries()
    if not caps:return None
    if period:
        matching=[]
        for e in caps:
            d=_capacity_report_date(e)
            iso=d.isocalendar(); wk=f"{iso.year}-W{iso.week:02d}"; mo=f"{d.year:04d}-{d.month:02d}"
            if period in (wk,mo):matching.append(e)
        if matching:
            return sorted(matching,key=lambda x:(_capacity_report_date(x),str(x.get("uploaded_at") or "")))[-1]
    return sorted(caps,key=lambda x:str(x.get("uploaded_at") or x.get("created_at") or ""))[-1]


def _capacity_report_date(entry: dict | None):
    if not entry:return datetime.now().date()
    raw=" ".join(str(entry.get(k) or "") for k in ("report_date","name","uploaded_at"))
    m=re.search(r"(?<!\d)(\d{1,2})[._-](\d{1,2})[._-](\d{2,4})(?!\d)",raw)
    if m:
        d,mo,y=map(int,m.groups()); y=y+2000 if y<100 else y
        try:return datetime(y,mo,d).date()
        except Exception:pass
    m=re.search(r"(?<!\d)(20\d{2})[._-](\d{1,2})[._-](\d{1,2})(?!\d)",raw)
    if m:
        y,mo,d=map(int,m.groups())
        try:return datetime(y,mo,d).date()
        except Exception:pass
    try:return datetime.fromisoformat(str(entry.get("uploaded_at") or "").replace("Z","+00:00")).date()
    except Exception:return datetime.now().date()


def _capacity_period_options(requested: str=""):
    weeks=[];months=[]
    for e in _capacity_processed_entries():
        d=_capacity_report_date(e); iso=d.isocalendar()
        weeks.append(f"{iso.year}-W{iso.week:02d}");months.append(f"{d.year:04d}-{d.month:02d}")
    weeks=sorted(set(weeks),reverse=True);months=sorted(set(months),reverse=True)
    values=weeks+months
    if not values:
        d=datetime.now().date();iso=d.isocalendar();values=[f"{iso.year}-W{iso.week:02d}",f"{d.year:04d}-{d.month:02d}"]
    return values


_CAPACITY_COMPACT_CACHE_VERSION=5

def _capacity_compact_cache_path(entry: dict) -> Path:
    entry_id=str(entry.get("id") or "latest").strip() or "latest"
    base=_capacity_cache_path(entry_id)
    stem=base.name.removesuffix(".pkl.gz")
    return base.with_name(stem+f".commercial-v{_CAPACITY_COMPACT_CACHE_VERSION}.pkl.gz")

def _commercial_capacity_columns(frame: pd.DataFrame) -> list[str]:
    wanted=[
        "Tienda","ID_ART","Modelo","Marca","Sección","Subcategoría","Categoría",
        "Tipo catálogo","Estatus catálogo","Área reporte","Pasillo operativo",
        "Ubicación detalle","Pasillo","Exhibición","Última entrada CEDIS a tienda",
        "Pzas última entrada","Existencia CEDIS","Tránsito",
        "Existencia piso","Existencia bodega","Existencia","VPD","DDI","Capacidad",
        "Venta pzas 7","Venta pzas 30","Venta pzas","Venta pzas año",
        "Venta $ 7","Venta $ mes","Venta $","Utilidad %",
        "_TiendaKey","_SeccionKey","_CatalogKey",
    ]
    return [x for x in wanted if x in frame.columns]

def _load_capacity_compact_cache(entry: dict) -> pd.DataFrame:
    target=_capacity_compact_cache_path(entry)
    # Compatibilidad con .pkl anteriores: convertir sólo cuando se usan.
    for candidate in (target,target.with_suffix("")):
        try:
            if candidate.exists() and candidate.is_file():
                frame=pd.read_pickle(candidate)
                if isinstance(frame,pd.DataFrame) and int(frame.attrs.get("commercial_cache_version") or 0)==_CAPACITY_COMPACT_CACHE_VERSION:
                    if candidate!=target:
                        try:
                            _save_compressed_capacity_cache(frame,target)
                            candidate.unlink(missing_ok=True)
                        except Exception as exc:
                            print(f"[CAPACITY] Cache compacto antiguo conservado: {type(exc).__name__}: {exc}",flush=True)
                    return frame
        except Exception as exc:
            print(f"[V188] Cache comercial compacto no disponible: {type(exc).__name__}: {exc}",flush=True)

    # Construcción única: cargar el pickle normalizado, eliminar columnas no
    # utilizadas EN EL MISMO frame y persistir una versión mucho más pequeña.
    # Así no conviven una copia completa y otra compacta durante los groupby.
    frame=_load_capacity_cache(entry)
    if frame is None or frame.empty:
        # El schema puede cambiar después de corregir el parser. En ese caso el
        # pickle normalizado viejo se invalida y debemos reconstruirlo desde el
        # Excel ya cargado; antes se devolvía vacío y Comercial/Sell Through
        # quedaban en 0 hasta volver a subir manualmente el archivo.
        try:
            source_path=resolve_entry_path(entry)
            frame=read_capacity_file(source_path)
            if isinstance(frame,pd.DataFrame) and not frame.empty:
                frame=_prepare_capacity_frame(frame)
                normalized=_capacity_cache_path(str(entry.get("id") or ""))
                _save_compressed_capacity_cache(frame,normalized)
                update_entry(
                    "capacities",
                    str(entry.get("id") or ""),
                    cache_file=str(normalized.relative_to(DATA_ROOT))
                )
                print(
                    f"[V190] Cache capacidades reconstruido desde fuente: {source_path.name} filas={len(frame)}",
                    flush=True,
                )
        except Exception as exc:
            print(f"[V190] No se pudo reconstruir capacidades desde fuente: {type(exc).__name__}: {exc}",flush=True)
            frame=pd.DataFrame()
    if frame is None or frame.empty:
        return pd.DataFrame()
    keep=set(_commercial_capacity_columns(frame))
    drop=[x for x in frame.columns if x not in keep]
    if drop:
        frame.drop(columns=drop,inplace=True,errors="ignore")
    frame.attrs["commercial_cache_version"]=_CAPACITY_COMPACT_CACHE_VERSION
    try:
        _save_compressed_capacity_cache(frame,target)
    except Exception as exc:
        print(f"[V188] No se pudo persistir cache comercial compacto: {type(exc).__name__}: {exc}",flush=True)
    _release_process_memory()
    return frame

def _capacity_frame_for_period(period: str="") -> pd.DataFrame:
    entry=_capacity_source_entry(period)
    if not entry:return pd.DataFrame()
    try:
        path=resolve_entry_path(entry);mtime=path.stat().st_mtime if path.exists() else None
        cache_identity=str(_capacity_compact_cache_path(entry))
        cached=_CAPACITY_FRAME_CACHE.get("frame")
        if cached is not None and _CAPACITY_FRAME_CACHE.get("path")==cache_identity and _CAPACITY_FRAME_CACHE.get("mtime")==mtime:
            return cached

        frame=_load_capacity_compact_cache(entry)
        if isinstance(frame,pd.DataFrame) and not frame.empty:
            _CAPACITY_FRAME_CACHE.update({"path":cache_identity,"mtime":mtime,"frame":frame})
            return frame
    except Exception as exc:
        print(f"[V188] Error leyendo capacidad comercial por periodo: {type(exc).__name__}: {exc}",flush=True)
    return pd.DataFrame()

def _normalize_capacity_store_aliases(frame: pd.DataFrame) -> pd.DataFrame:
    """Corrige alias del Excel aun cuando el catálogo cacheado provenga de V45."""
    if frame is None or frame.empty or "Tienda" not in frame.columns:
        return frame
    out=frame
    if pd.api.types.is_categorical_dtype(out["Tienda"].dtype):
        out["Tienda"]=out["Tienda"].astype(str)
    keys=out["Tienda"].fillna("").astype(str).map(login_key)
    # En el Excel de capacidades: Guadalajara = Atemajac y Guadalajara Miravalle = Miravalle.
    out.loc[keys==login_key("Guadalajara"),"Tienda"]="Atemajac"
    out.loc[keys.isin([login_key("Guadalajara Miravalle"),login_key("Miravalle Guadalajara")]),"Tienda"]="Miravalle"
    return out


def _capacity_period_columns(period: str=""):
    monthly=bool(re.fullmatch(r"\d{4}-\d{2}",str(period or "")))
    return ("Venta pzas","Venta $ mes") if monthly else ("Venta pzas 7","Venta $ 7")


def _capacity_area_report_series(frame: pd.DataFrame) -> pd.Series:
    """Área comercial operativa.

    La clasificación se apoya primero en PASILLO/ubicación real y después en la
    familia del producto. Las exhibiciones no se convierten en pasillos, pero sí
    conservan el área de mercancía para que sus piezas/venta formen parte del macro.
    """
    if frame is None or frame.empty:
        return pd.Series(dtype=str)
    if "Área reporte" in frame.columns:
        return frame["Área reporte"]
    # Normalized low-memory columns can be Categorical without an empty category.
    # Convert labels before filling missing values; the classification is identical.
    sub=frame.get("Subcategoría",pd.Series("",index=frame.index)).astype("string").fillna("").str.upper()
    cat=frame.get("Categoría",pd.Series("",index=frame.index)).astype("string").fillna("").str.upper()
    aisle=frame.get("Pasillo",pd.Series("",index=frame.index)).astype("string").fillna("").str.upper()
    text=sub.str.cat(cat,sep=" ").str.cat(aisle,sep=" ")
    out=pd.Series("Doblado",index=frame.index,dtype="object")
    lenc=text.str.contains(r"LENCER|BRASIER|PANTIB|BOXER|BIKINI|INTERIOR",regex=True,na=False)
    jeans=text.str.contains(r"JEAN|MEZCLILLA|FERGINO|SURPRISE|SEVEN\s*ELEVEN|SEVEN ELEVEN",regex=True,na=False)
    colg=text.str.contains(r"R\.?\s*COLGAD[AO]|PASILLO\s*COLG|ROPA\s*COLG|RACK|CHAMARRA|ABRIGO|SACO|VESTIDO|BLUSA|CHALECO|ENSAMBLE|PONCHO|GABARDINA",regex=True,na=False)
    out.loc[colg]="Colgado"
    out.loc[jeans]="Jeans"
    out.loc[lenc]="Lencería"
    return out


def _operational_location_value(raw_value, area: str, store: str="") -> str:
    """Devuelve sólo una ubicación operativa válida.

    Reglas solicitadas:
    - Colgado: pasillos / R. COLGADA / ropa colgada.
    - Doblado: mesas operativas.
    - Jeans: Jeans, Jeans Mezclilla, Fergino, Surprise y Seven Eleven.
    - Lencería: ubicaciones de lencería.
    Cualquier otra etiqueta (cabecera, botadero, isla, rounder, pony, ofertas,
    exhibición, probador, etc.) se considera exhibición y no se publica como pasillo.
    """
    raw=str(raw_value or "").strip()
    if not raw or raw.lower() in ("nan","none"):
        return ""
    parts=[x.strip() for x in re.split(r"[,;/]+",raw) if x.strip()]
    exhibit_tokens=("CABECERA","BOTADERO","ISLA","ROUNDER","PONY","EXHIB","OFERTA","PROBADOR","PASTELERA","ARBOL","ÁRBOL","OUTLET")
    area_key=login_key(area)
    store_key=login_key(store)
    ixta_keywords=("CABALLEROS","CABALLERO","BLUSAS","BLUSA","VESTIDOS","VESTIDO","CHAMARRAS","CHAMARRA","ABRIGOS","ABRIGO","INFANTILES","INFANTIL","DAMA LICENCIA","INFANTILES LICENCIA","PALAZZOS","EJECUTIVA")
    for part in parts:
        key=login_key(part).upper()
        if any(tok in key for tok in exhibit_tokens):
            continue
        if area_key==login_key("Colgado"):
            if re.search(r"R\.?\s*COLGAD[AO]",key) or "PASILLO COLG" in key or "ROPA COLG" in key:
                return part
            if store_key==login_key("Ixtapaluca") and any(tok in key for tok in ixta_keywords):
                return part
        elif area_key==login_key("Doblado"):
            if "MESA" in key and not any(tok in key for tok in ("EXH","REDONDA","OFERTA")):
                return part
        elif area_key==login_key("Jeans"):
            if "BODEGA" in key:
                continue
            if any(tok in key for tok in ("JEANS","MEZCLILLA","FERGINO","SURPRISE","SEVEN ELEVEN","SEVEN JEANS")):
                return part
        elif area_key==login_key("Lencería"):
            if "LENCER" in key and not any(tok in key for tok in ("EXHIB","ARBOL","ÁRBOL")):
                return part
    return ""


def _operational_location_series(frame: pd.DataFrame) -> pd.Series:
    """Versión vectorizada: selecciona la primera ubicación operativa válida."""
    if frame is None or frame.empty:
        return pd.Series(dtype=str)
    if "Pasillo operativo" in frame.columns:
        return frame["Pasillo operativo"]
    areas=frame.get("Área reporte",_capacity_area_report_series(frame)).astype("string").fillna("")
    raw=frame.get("Pasillo",frame.get("Ubicación detalle",pd.Series("",index=frame.index))).astype("string").fillna("").str.strip()
    stores=frame.get("Tienda",pd.Series("",index=frame.index)).astype("string").fillna("")
    # Explota únicamente los componentes de ubicación. Es vectorizado y mucho más
    # rápido que recorrer ~196 mil filas con Python.
    parts=raw.str.split(r"[,;/]+",regex=True).explode().astype(str).str.strip()
    parts=parts[parts.ne("") & ~parts.str.lower().isin(["nan","none"])]
    if parts.empty:
        return pd.Series("",index=frame.index,dtype="object")
    pkey=parts.map(login_key).str.upper()
    area_exp=areas.reindex(parts.index).map(login_key)
    store_exp=stores.reindex(parts.index).map(login_key)
    exhibit=pkey.str.contains(r"CABECERA|BOTADERO|ISLA|ROUNDER|PONY|EXHIB|OFERTA|PROBADOR|PASTELERA|ARBOL|OUTLET",regex=True,na=False)
    colg=(area_exp==login_key("Colgado")) & (
        pkey.str.contains(r"R\.?\s*COLGAD[AO]|PASILLO\s*COLG|ROPA\s*COLG",regex=True,na=False)
    )
    ixta_kw=pkey.str.contains(r"CABALLEROS?|BLUSAS?|VESTIDOS?|CHAMARRAS?|ABRIGOS?|INFANTILES?|DAMA LICENCIA|INFANTILES LICENCIA|PALAZZOS|EJECUTIVA",regex=True,na=False)
    colg=colg | ((area_exp==login_key("Colgado")) & (store_exp==login_key("Ixtapaluca")) & ixta_kw)
    dobl=(area_exp==login_key("Doblado")) & pkey.str.contains(r"\bMESA\b",regex=True,na=False) & ~pkey.str.contains(r"EXH|REDONDA|OFERTA",regex=True,na=False)
    jeans=(area_exp==login_key("Jeans")) & pkey.str.contains(r"JEANS|MEZCLILLA|FERGINO|SURPRISE|SEVEN ELEVEN|SEVEN JEANS",regex=True,na=False) & ~pkey.str.contains(r"BODEGA",regex=True,na=False)
    lenc=(area_exp==login_key("Lencería")) & pkey.str.contains(r"LENCER",regex=True,na=False) & ~pkey.str.contains(r"EXHIB|ARBOL",regex=True,na=False)
    valid=(colg|dobl|jeans|lenc) & ~exhibit
    selected=parts[valid]
    if selected.empty:
        return pd.Series("",index=frame.index,dtype="object")
    first=selected.groupby(level=0,sort=False).first()
    return first.reindex(frame.index).fillna("").astype(str)


def _capacity_scope_v45(frame: pd.DataFrame, store: str="Compañía", section: str="Todas", catalog: str="Todos", add_area: bool=False) -> pd.DataFrame:
    """Filtra capacidades sin duplicar el catálogo completo en RAM.

    El frame normalizado ya trae Tienda canónica, _TiendaKey, _SeccionKey,
    _CatalogKey y Área reporte. En Compañía/Todas/Todos devolvemos el mismo
    frame; los filtros específicos sólo materializan el subconjunto requerido.
    """
    if frame is None or frame.empty:
        return pd.DataFrame()

    work=frame
    if store and store!="Compañía":
        wanted=_capacity_store_match_keys(store)
        store_keys=work["_TiendaKey"].astype(str) if "_TiendaKey" in work.columns else work["Tienda"].fillna("").astype(str).map(login_key)
        work=work[store_keys.isin(wanted)]

    if section and section!="Todas" and not work.empty:
        section_keys=work["_SeccionKey"].astype(str) if "_SeccionKey" in work.columns else work["Sección"].fillna("").astype(str).map(login_key)
        work=work[section_keys==login_key(section)]

    if catalog and catalog not in ("Todos","Todas","") and "Tipo catálogo" in work.columns and not work.empty:
        catalog_keys=work["_CatalogKey"].astype(str) if "_CatalogKey" in work.columns else work["Tipo catálogo"].fillna("").astype(str).map(login_key)
        work=work[catalog_keys==login_key(catalog)]

    if work.empty:
        return work

    if add_area and "Área reporte" not in work.columns:
        work=work.copy()
        work["Área reporte"]=pd.Categorical(_capacity_area_report_series(work))
    return work

def _ddi_weighted(g: pd.DataFrame) -> float:
    if g is None or g.empty:return 0.0
    ddi=pd.to_numeric(g.get("DDI",0),errors="coerce").fillna(0.0)
    sug=pd.to_numeric(g.get("VPD",0),errors="coerce").fillna(0.0)
    mask=(ddi>=0)&(sug>0)
    if mask.any() and float(sug[mask].sum())>0:
        return float((ddi[mask]*sug[mask]).sum()/sug[mask].sum())
    vals=ddi[ddi>0]
    return float(vals.mean()) if len(vals) else 0.0


def _capacity_model_basis_v188(g: pd.DataFrame, period: str="") -> pd.DataFrame:
    """Una fila por tienda + ID_ART, reutilizable por todos los KPIs del dashboard."""
    if g is None or g.empty or "ID_ART" not in g.columns:
        return pd.DataFrame()

    pcol,vcol=_capacity_period_columns(period)
    def col(name, fallback=None):
        return name if name in g.columns else fallback

    group_store="_TiendaKey" if "_TiendaKey" in g.columns else "Tienda"
    agg={}
    if "Tienda" in g.columns: agg["store"]=("Tienda","first")
    if "Sección" in g.columns: agg["section"]=("Sección","first")
    if "Área reporte" in g.columns: agg["area"]=("Área reporte","first")
    for dest,src in (
        ("existence","Existencia"),("floor","Existencia piso"),("warehouse","Existencia bodega"),
        ("suggested","VPD"),("capacity","Capacidad"),("sales_pzas",pcol),("sales_value",vcol),
        ("ddi","DDI"),("utility_pct","Utilidad %")
    ):
        if src in g.columns:
            agg[dest]=(src,"max")

    try:
        basis=g.groupby([group_store,"ID_ART"],sort=False,observed=True,dropna=False).agg(**agg).reset_index(drop=True)
    except Exception:
        # Respaldo para archivos antiguos sin categorías consistentes.
        slim=pd.DataFrame(index=g.index)
        slim["store_key"]=g.get("_TiendaKey",g.get("Tienda","")).astype(str)
        slim["id_art"]=g["ID_ART"].fillna("").astype(str).str.strip()
        slim["store"]=g.get("Tienda","").astype(str)
        slim["section"]=g.get("Sección","").astype(str)
        slim["area"]=g.get("Área reporte","").astype(str)
        for dest,src in (
            ("existence","Existencia"),("floor","Existencia piso"),("warehouse","Existencia bodega"),
            ("suggested","VPD"),("capacity","Capacidad"),("sales_pzas",pcol),("sales_value",vcol),
            ("ddi","DDI"),("utility_pct","Utilidad %")
        ):
            slim[dest]=pd.to_numeric(g[src],errors="coerce").fillna(0.0) if src in g.columns else 0.0
        basis=slim.groupby(["store_key","id_art"],sort=False,observed=True).agg(
            store=("store","first"),section=("section","first"),area=("area","first"),
            existence=("existence","max"),floor=("floor","max"),warehouse=("warehouse","max"),
            suggested=("suggested","max"),capacity=("capacity","max"),sales_pzas=("sales_pzas","max"),
            sales_value=("sales_value","max"),ddi=("ddi","max"),utility_pct=("utility_pct","max"),
        ).reset_index(drop=True)

    for name in ("existence","floor","warehouse","suggested","capacity","sales_pzas","sales_value","ddi","utility_pct"):
        if name not in basis.columns:
            basis[name]=0.0
        else:
            basis[name]=pd.to_numeric(basis[name],errors="coerce").replace([np.inf,-np.inf],np.nan).fillna(0.0)
    if "store" not in basis.columns:basis["store"]=""
    if "section" not in basis.columns:basis["section"]="Sin sección"
    if "area" not in basis.columns:basis["area"]=""
    basis["utility_value"]=basis["sales_value"]*basis["utility_pct"]/100.0
    return basis


def _capacity_cedis_total_v197(g: pd.DataFrame) -> float:
    """CEDIS central sin duplicar por tienda/ubicación.

    Existencia CEDIS se repite por ID_ART en distintas filas y tiendas. En Macro
    Compañía cada ID aporta una sola vez: máximo por ID y después suma.
    """
    if g is None or g.empty or "ID_ART" not in g.columns or "Existencia CEDIS" not in g.columns:
        return 0.0
    ids=g["ID_ART"].fillna("").astype(str).str.strip()
    values=pd.to_numeric(g["Existencia CEDIS"],errors="coerce").fillna(0.0)
    valid=~ids.isin(["","nan","None"])
    if not bool(valid.any()):
        return 0.0
    slim=pd.DataFrame({"id":ids.loc[valid],"cedis":values.loc[valid]})
    return float(slim.groupby("id",sort=False,observed=True)["cedis"].max().sum())


def _capacity_metrics_from_basis_v188(basis: pd.DataFrame) -> dict:
    if basis is None or basis.empty:
        return {"existence":0.0,"floor":0.0,"warehouse":0.0,"suggested":0.0,"capacity":0.0,"ddi":0.0,"occupancy":0.0,"sales_pzas":0.0,"sales_value":0.0,"utility_value":0.0}
    ex=float(basis["existence"].sum()); floor=float(basis["floor"].sum()); wh=float(basis["warehouse"].sum())
    sug=float(basis["suggested"].sum()); cap=float(basis["capacity"].sum())
    sp=float(basis["sales_pzas"].sum()); sv=float(basis["sales_value"].sum()); uv=float(basis["utility_value"].sum())
    if sug>0:
        ddi=float((basis["ddi"]*basis["suggested"]).sum()/sug)
    else:
        positive=basis.loc[basis["ddi"]>0,"ddi"]
        ddi=float(positive.mean()) if len(positive) else 0.0
    return {"existence":ex,"floor":floor,"warehouse":wh,"suggested":sug,"capacity":cap,
            "ddi":ddi,"occupancy":ex/cap*100 if cap else 0.0,
            "sales_pzas":sp,"sales_value":sv,"utility_value":uv}


def _capacity_metrics(g: pd.DataFrame, period: str="") -> dict:
    return _capacity_metrics_from_basis_v188(_capacity_model_basis_v188(g,period))


def _capacity_sections_from_basis_v188(basis: pd.DataFrame):
    if basis is None or basis.empty:return []
    total=_capacity_metrics_from_basis_v188(basis)
    rows=[];order={"Dama":0,"Caballero":1,"Infantil":2,"Sin sección":9}
    for name,g in basis.groupby("section",dropna=False,sort=False,observed=True):
        m=_capacity_metrics_from_basis_v188(g)
        label=str(name or "Sin sección")
        rows.append({"section":label,**m,
            "part_pieces":m["sales_pzas"]/total["sales_pzas"]*100 if total["sales_pzas"] else 0.0,
            "utility":m["utility_value"]/total["utility_value"]*100 if total["utility_value"] else 0.0,
            "part_inventory":m["existence"]/total["existence"]*100 if total["existence"] else 0.0})
    return sorted(rows,key=lambda r:(order.get(r["section"],8),r["section"]))


def _capacity_sections_v45(work: pd.DataFrame, period: str=""):
    return _capacity_sections_from_basis_v188(_capacity_model_basis_v188(work,period))


def _capacity_locations_from_basis_v188(basis: pd.DataFrame):
    if basis is None or basis.empty or "area" not in basis.columns:return []
    rows=[]
    for name,g in basis.groupby("area",dropna=False,sort=False,observed=True):
        label=str(name or "Sin ubicación")
        if not label or label in ("nan","None"):continue
        rows.append({"location":label,**_capacity_metrics_from_basis_v188(g)})
    return sorted(rows,key=lambda r:-float(r.get("suggested") or 0))


def _capacity_locations_v45(work: pd.DataFrame, period: str=""):
    return _capacity_locations_from_basis_v188(_capacity_model_basis_v188(work,period))


def _capacity_store_comparative_from_basis_v188(basis: pd.DataFrame, managed: list[str]):
    if basis is None or basis.empty:
        return [{"store":name,"available":False,"suggested":None,"existence":None,"floor":None,"warehouse":None,"capacity":None,"ddi":None,"occupancy":None} for name in managed]
    by_key={login_key(str(name)):g for name,g in basis.groupby(basis["store"].astype(str).map(login_key),sort=False)}
    rows=[]
    for name in managed:
        g=by_key.get(login_key(name))
        if g is None or g.empty:
            rows.append({"store":name,"available":False,"suggested":None,"existence":None,"floor":None,"warehouse":None,"capacity":None,"ddi":None,"occupancy":None})
        else:
            rows.append({"store":name,"available":True,**_capacity_metrics_from_basis_v188(g)})
    return rows


def _capacity_store_comparative_v45(frame: pd.DataFrame, managed: list[str], section: str, catalog: str, period: str):
    base=_capacity_scope_v45(frame,"Compañía",section,catalog)
    return _capacity_store_comparative_from_basis_v188(_capacity_model_basis_v188(base,period),managed)

def _capacity_rubros_v45(work: pd.DataFrame, section: str="Todas", period: str=""):
    if work is None or work.empty or "Subcategoría" not in work.columns or "ID_ART" not in work.columns:
        return []

    pcol,vcol=_capacity_period_columns(period)
    group_store="_TiendaKey" if "_TiendaKey" in work.columns else "Tienda"
    keys=[group_store,"ID_ART","Sección","Subcategoría"]
    agg={}
    for dest,src in (
        ("capacity","Capacidad"),("floor","Existencia piso"),("warehouse","Existencia bodega"),
        ("existence","Existencia"),("suggested","VPD"),("sales_pzas",pcol),("sales_value",vcol),
        ("ddi","DDI"),("utility_pct","Utilidad %")
    ):
        if src in work.columns:agg[dest]=(src,"max")
    if not agg:return []

    per_model=work.groupby(keys,sort=False,observed=True,dropna=False).agg(**agg).reset_index()
    # Eliminar subcategorías vacías después de agrupar, sin convertir el catálogo entero a object.
    rub_txt=per_model["Subcategoría"].astype(str).str.strip()
    per_model=per_model[~rub_txt.isin(["","nan","None"])].copy()
    if per_model.empty:return []

    for col in ("capacity","floor","warehouse","existence","suggested","sales_pzas","sales_value","ddi","utility_pct"):
        if col not in per_model.columns:per_model[col]=0.0
        else:per_model[col]=pd.to_numeric(per_model[col],errors="coerce").fillna(0.0)
    per_model["ddi_weighted"]=per_model["ddi"]*per_model["suggested"]
    per_model["utility_value"]=per_model["sales_value"]*per_model["utility_pct"]/100.0

    grouped=per_model.groupby(["Sección","Subcategoría"],sort=False,observed=True,dropna=False)
    aggdf=grouped.agg(
        models=("ID_ART","nunique"),capacity=("capacity","sum"),floor=("floor","sum"),
        warehouse=("warehouse","sum"),existence=("existence","sum"),suggested=("suggested","sum"),
        sales_pzas=("sales_pzas","sum"),sales_value=("sales_value","sum"),
        utility_value=("utility_value","sum"),ddi_weighted=("ddi_weighted","sum"),
    ).reset_index()
    aggdf["ddi"]=np.where(aggdf["suggested"]>0,aggdf["ddi_weighted"]/aggdf["suggested"],0.0)
    aggdf["occupancy"]=np.where(aggdf["capacity"]>0,aggdf["existence"]/aggdf["capacity"]*100,np.nan)

    rows=[]
    for r in aggdf.itertuples(index=False):
        rows.append({
            "store":"Compañía","section":str(getattr(r,"Sección") or "Sin sección"),
            "rubro":str(getattr(r,"Subcategoría") or "Sin subcategoría"),
            "models":int(r.models or 0),"capacity":float(r.capacity or 0),"floor":float(r.floor or 0),
            "warehouse":float(r.warehouse or 0),"existence":float(r.existence or 0),
            "suggested":float(r.suggested or 0),"ddi":float(r.ddi or 0),
            "sales_pzas":float(r.sales_pzas or 0),"sales_value":float(r.sales_value or 0),
            "utility_value":float(r.utility_value or 0),
            "occupancy":None if pd.isna(r.occupancy) else float(r.occupancy),
        })
    return sorted(rows,key=lambda r:(-float(r.get("sales_value") or 0),-float(r.get("suggested") or 0),str(r.get("section") or ""),str(r.get("rubro") or "")))

def _capacity_accordion_payload(store: str="Compañía", section: str="Todas", catalog: str="Todos", period: str="") -> dict:
    frame=_capacity_frame_for_period(period)
    work=_capacity_scope_v45(frame,store,section,catalog,add_area=True) if not frame.empty else pd.DataFrame()
    if work.empty:
        return {"general":_capacity_metrics(pd.DataFrame(),period),"sections":[],"brands":[],"rubros":[],"areas":[],"catalogs":[],"models_8020":0,"models_total":0}
    general=_capacity_metrics(work,period)
    sections=_capacity_sections_v45(work,period)
    rubros=_capacity_rubros_v45(work,section,period)[:8]
    areas=_capacity_locations_v45(work,period)
    pcol,vcol=_capacity_period_columns(period)
    brands=[]
    if "Marca" in work.columns:
        for name,g in work.groupby("Marca",dropna=False,sort=False):
            label=str(name or "Sin marca").strip() or "Sin marca"
            m=_capacity_metrics(g,period)
            brands.append({"brand":label,**m})
        brands=sorted(brands,key=lambda r:(-float(r.get("sales_value") or 0),-float(r.get("suggested") or 0)))[:8]
    catalogs=[]
    if "Tipo catálogo" in work.columns:
        for name,g in work.groupby("Tipo catálogo",dropna=False,sort=False):
            label=str(name or "Sin catálogo").strip() or "Sin catálogo"
            m=_capacity_metrics(g,period)
            catalogs.append({"catalog":label,**m})
        catalogs=sorted(catalogs,key=lambda r:-float(r.get("sales_value") or 0))
    summary=_capacity_8020_summary(store,section,catalog,period,"general")
    return {"general":general,"sections":sections,"brands":brands,"rubros":rubros,"areas":areas,"catalogs":catalogs,
            "models_8020":int(summary.get("models_80") or 0),"models_20":int(summary.get("models_20") or 0),"models_total":int(summary.get("total_models") or 0)}


@app.get("/api/commercial-accordion")
@_serialized_capacity
def commercial_accordion(request: Request, week: str|None=None, store: str="Compañía", section: str="Todas", catalog: str="Todos"):
    u=require_user(request)
    store=effective_store(u,store)
    return {"week":week or "","store":store,"section":section,"catalog":catalog,**_capacity_accordion_payload(store,section,catalog,week or "")}

@app.get("/api/commercial-bootstrap-v188")
def commercial_bootstrap_v188(request: Request, week: str|None=None):
    u=require_user(request)
    periods=_capacity_period_options(week or "")
    selected=week if week and week in periods else (periods[0] if periods else "")
    stores=store_names(True) or list(PROJECT_STORES)
    if u.get("role")=="tienda":
        stores=[str(u.get("store") or "").strip()]
    entry=_capacity_source_entry(selected) or {}
    return {
        "week":selected,"weeks":periods,"stores_available":[x for x in stores if x],
        "source_file":str(entry.get("name") or ""),"user":u,
    }


@app.get("/api/dashboard")
@_serialized_capacity
def dashboard(request: Request, week: str|None=None, store: str="Compañía", section: str="Todas", catalog: str="Todos"):
    u=require_user(request)
    store=effective_store(u,store)
    section=section if section in ("Todas","Dama","Caballero","Infantil") else "Todas"
    periods=_capacity_period_options(week or "")
    selected=week if week and week in periods else (periods[0] if periods else "")
    frame=_capacity_frame_for_period(selected)
    managed=store_names(True) or list(PROJECT_STORES)
    if u["role"]=="tienda":managed=[u.get("store") or ""]
    if frame.empty:
        return {"week":selected,"weeks":periods,"stores_available":managed,"processed_pdfs":0,"expected_pdfs":0,
            "data_source":"Excel de capacidades","source_file":"","kpis":_capacity_metrics_from_basis_v188(pd.DataFrame()),"stores":[],"sections":[],"locations":[],"champions":[],"slow":[],"user":u,"selected_store":store,"selected_section":section,"selected_catalog":catalog}

    # Un solo scope + un solo groupby a nivel modelo. Antes se reconstruía el
    # mismo catálogo varias veces para KPI, secciones y 17 tiendas y podía superar
    # los 512 MB del plan Starter.
    work=_capacity_scope_v45(frame,store,section,catalog)
    basis=_capacity_model_basis_v188(work,selected)
    k=_capacity_metrics_from_basis_v188(basis)

    # V197 · Macro Compañía incluye inventario CEDIS una sola vez por ID_ART.
    # Piso/Bodega y % Ocupación conservan la lectura física de tienda; sólo la
    # Existencia total macro agrega el inventario central.
    if store=="Compañía":
        cedis_total=_capacity_cedis_total_v197(work)
        k["existence_store"]=float(k.get("existence") or 0.0)
        k["cedis"]=cedis_total
        k["existence"]=k["existence_store"]+cedis_total
        k["inventory_total"]=k["existence"]

    # Las tarjetas por sección deben respetar tienda/catálogo, pero ignorar el
    # filtro superior de sección para poder mostrar el contexto completo.
    if section=="Todas":
        section_basis=basis
    else:
        section_work=_capacity_scope_v45(frame,store,"Todas",catalog)
        section_basis=_capacity_model_basis_v188(section_work,selected)
    sections=_capacity_sections_from_basis_v188(section_basis)
    if section!="Todas":sections=[r for r in sections if login_key(r["section"])==login_key(section)]

    # Comparativo de tiendas sólo necesita un basis de Compañía cuando el usuario
    # está en Compañía. En una tienda concreta se evita construirlo por completo.
    if store=="Compañía":
        company_basis=basis if section=="Todas" else _capacity_model_basis_v188(_capacity_scope_v45(frame,"Compañía",section,catalog),selected)
        stores=_capacity_store_comparative_from_basis_v188(company_basis,managed)
        available_keys={login_key(str(x)) for x in company_basis["store"].astype(str).unique().tolist()} if not company_basis.empty else set()
        available=[s for s in managed if login_key(s) in available_keys]
    else:
        stores=[]
        available=managed

    locations=_capacity_locations_from_basis_v188(basis)
    entry=_capacity_source_entry(selected) or {}
    payload={"week":selected,"weeks":periods,"stores_available":available,"processed_pdfs":1,"expected_pdfs":1,
      "data_source":"Excel de capacidades","source_file":entry.get("name",""),"kpis":k,"stores":stores,"sections":sections,"locations":locations,
      "champions":[],"slow":[],"user":u,"selected_store":store,"selected_section":section,"selected_catalog":catalog}
    del basis
    if section!="Todas":
        try:del section_basis
        except Exception:pass
    _release_process_memory()
    return payload


@app.get("/api/model-ranking")
@_serialized_capacity
def model_ranking(request: Request, week: str|None=None, store: str="Compañía", section: str="Todas", slow: bool=False, mode: str|None=None, catalog: str="Todos"):
    u=require_user(request)
    selected,weeks,rows=_week_rows(week)
    store=effective_store(u,store)
    report_mode=(mode or ("slow" if slow else "80_20"))
    capacity_rows=_capacity_model_rows(store,section,report_mode,week or "",catalog)
    if capacity_rows:
        return {"week":selected,"store":store,"section":section,"slow":slow,"mode":report_mode,"rows":capacity_rows}
    if store and store!="Compañía":
        rows=[r for r in rows if r.get("store")==store]
    scoped=[]
    for snap in rows:
        s=_scope_snapshot(snap,section)
        if s:
            scoped.append(s)
    return {
        "week":selected,"store":store,"section":section,"slow":slow,"mode":report_mode,
        "rows":_model_rows(scoped,slow)
    }



def _lingerie_actor_store(user: dict, requested: str="") -> str:
    role=str(user.get("role") or "")
    requested=str(requested or "").strip()
    if role=="colaborador_lenceria":
        assigned=str(user.get("store") or "").strip()
        if requested and login_key(requested)!=login_key(assigned):
            raise HTTPException(403,"Sólo puedes capturar Checklist Lencería de tu tienda")
        return assigned
    if role=="tienda":
        return str(user.get("store") or "").strip()
    if role in ("superadmin","admin","director"):
        if requested and requested!="Compañía":
            active={login_key(x):x for x in store_names(True)}
            store=active.get(login_key(requested),"")
            if not store:
                raise HTTPException(400,"Selecciona una tienda activa")
            return store
        return requested or "Compañía"
    raise HTTPException(403,"No autorizado")


LINGERIE_CHECKLIST_SUBCATEGORIES = (
    "BOXER/TRUSA",
    "BRASIERE",
    "BUSTIER",
    "FAJA",
    "PANTALETA/BOXER/BIKINI",
    "TOP",
)
LINGERIE_CHECKLIST_SUBCATEGORY_KEYS = {login_key(x) for x in LINGERIE_CHECKLIST_SUBCATEGORIES}

def _lingerie_actual_payload(period: str, store: str):
    periods=_capacity_period_options(period or "")
    selected=period if period and period in periods else (periods[0] if periods else "")
    if not selected:
        return selected,[],{}

    frame=_capacity_frame_for_period(selected)
    if frame is None or frame.empty:
        return selected,[],{}

    work=_capacity_scope_v45(frame,store,"Todas","Todos")
    if work is None or work.empty:
        return selected,[],{}

    if "Área reporte" in work.columns:
        area=work["Área reporte"].fillna("").astype(str).map(login_key)
        work=work[area==login_key("Lencería")]
    else:
        return selected,[],{}
    if work.empty:
        return selected,[],{}

    family_col="Subcategoría" if "Subcategoría" in work.columns else ("Categoría" if "Categoría" in work.columns else "")
    if not family_col or "ID_ART" not in work.columns:
        return selected,[],{}

    pcol,vcol=_capacity_period_columns(selected)
    slim=pd.DataFrame(index=work.index)
    slim["family"]=work[family_col].fillna("").astype(str).str.strip()
    slim["id_art"]=work["ID_ART"].fillna("").astype(str).str.strip()
    slim["model"]=work.get("Modelo",pd.Series("",index=work.index)).fillna("").astype(str).str.strip()
    slim["brand"]=work.get("Marca",pd.Series("",index=work.index)).fillna("").astype(str).str.strip()
    slim["sales_pzas"]=pd.to_numeric(work[pcol],errors="coerce").fillna(0.0) if pcol in work.columns else 0.0
    slim["sales_value"]=pd.to_numeric(work[vcol],errors="coerce").fillna(0.0) if vcol in work.columns else 0.0
    slim["suggested"]=pd.to_numeric(work["VPD"],errors="coerce").fillna(0.0) if "VPD" in work.columns else 0.0
    slim["existence"]=pd.to_numeric(work["Existencia"],errors="coerce").fillna(0.0) if "Existencia" in work.columns else 0.0
    slim=slim[
        ~slim["family"].isin(["","nan","None"])
        & ~slim["id_art"].isin(["","nan","None"])
    ]
    # Sólo las subcategorías palomeadas para el Checklist de Lencería.
    slim=slim[slim["family"].map(login_key).isin(LINGERIE_CHECKLIST_SUBCATEGORY_KEYS)]
    if slim.empty:
        return selected,[],{}

    # Un modelo puede repetirse por ubicación/exhibición. Para ranking real cada
    # ID_ART sólo participa una vez dentro de su familia.
    per_model=slim.groupby(["family","id_art"],sort=False,observed=True).agg(
        model=("model","first"),brand=("brand","first"),
        sales_pzas=("sales_pzas","max"),sales_value=("sales_value","max"),
        suggested=("suggested","max"),existence=("existence","max"),
    ).reset_index()

    detected={login_key(x):str(x) for x in per_model["family"].dropna().astype(str).unique().tolist()}
    families=[detected[login_key(x)] for x in LINGERIE_CHECKLIST_SUBCATEGORIES if login_key(x) in detected]
    actual={}
    for family,g in per_model.groupby("family",sort=False,observed=True):
        ranked=g.sort_values(["sales_pzas","sales_value","suggested","existence"],ascending=[False,False,False,False]).reset_index(drop=True)
        ranked["actual_rank"]=np.arange(1,len(ranked)+1)
        actual[str(family)]=[
            {
                "actual_rank":int(r.actual_rank),"id_art":str(r.id_art),
                "model":str(r.model or r.id_art),"brand":str(r.brand or ""),
                "sales_pzas":float(r.sales_pzas or 0),"sales_value":float(r.sales_value or 0),
                "suggested":float(r.suggested or 0),"existence":float(r.existence or 0),
            }
            for r in ranked.itertuples(index=False)
        ]
    return selected,families,actual


@app.get("/api/lingerie-checklist")
@_serialized_capacity
def lingerie_checklist_get(request: Request, week: str="", store: str=""):
    u=require_user(request,("superadmin","admin","director","tienda","colaborador_lenceria"))
    scope=_lingerie_actor_store(u,store)
    if scope=="Compañía":
        return {"week":week,"store":"Compañía","families":[],"captured":{},"actual":{},"summary":[],"editable":False}

    selected,families,actual=_lingerie_actual_payload(week,scope)
    with db() as con:
        rows=con.execute(
            "SELECT week,store,family,rank,id_art,model,updated_at,updated_by "
            "FROM lingerie_checklist WHERE week=? AND store=? ORDER BY family,rank",
            (selected,scope)
        ).fetchall()

    captured={}
    for row in rows:
        captured.setdefault(str(row["family"]),[]).append(dict(row))

    summary=[]
    for family in families:
        manual=captured.get(family,[])
        real=actual.get(family,[])
        real_by_id={login_key(x["id_art"]):x for x in real}
        real_by_model={}
        for x in real:
            mk=login_key(x.get("model") or "")
            if mk:
                real_by_model.setdefault(mk,[]).append(x)
        exact=0;top10=0;completed=0
        comparison=[]
        for rank in range(1,11):
            row=next((x for x in manual if int(x.get("rank") or 0)==rank),None)
            ident=str((row or {}).get("id_art") or "").strip()
            model=str((row or {}).get("model") or "").strip()
            resolved=real_by_id.get(login_key(ident)) if ident else None
            if resolved is None and model:
                matches=real_by_model.get(login_key(model),[])
                if len(matches)==1:
                    resolved=matches[0]
            if ident or model:
                completed+=1
            ar=int(resolved["actual_rank"]) if resolved else None
            if ar is not None and ar<=10:
                top10+=1
            if ar==rank:
                exact+=1
            comparison.append({
                "manual_rank":rank,
                "id_art":ident or (str(resolved.get("id_art") or "") if resolved else ""),
                "model":model or (str(resolved.get("model") or "") if resolved else ""),
                "actual_rank":ar,
                "status":"Coincide posición" if ar==rank else ("Está en Top 10" if ar is not None and ar<=10 else ("Fuera Top 10" if ar is not None else ("Pendiente" if not (ident or model) else "No encontrado"))),
            })
        summary.append({
            "family":family,"captured":completed,"top10_matches":top10,"exact_matches":exact,
            "top10_score":top10/10*100,"exact_score":exact/10*100,"comparison":comparison,
        })

    editable=u["role"] in ("superadmin","admin","colaborador_lenceria")
    return {
        "week":selected,"store":scope,"families":families,"captured":captured,
        "actual":actual,"summary":summary,"editable":editable,
        "metric":"Venta pzas del periodo","source":"Reporte de capacidades",
    }


@app.post("/api/lingerie-checklist")
async def lingerie_checklist_save(request: Request):
    u=require_user(request,("superadmin","admin","colaborador_lenceria"))
    body=await request.json()
    week=str(body.get("week") or "").strip()
    store=_lingerie_actor_store(u,str(body.get("store") or ""))
    family=str(body.get("family") or "").strip()
    items=list(body.get("items") or [])
    selected,families,actual=_lingerie_actual_payload(week,store)
    if not selected or not store or not family:
        raise HTTPException(400,"Selecciona periodo, tienda y familia")
    if family not in families:
        raise HTTPException(400,"La familia no existe en Lencería para el periodo seleccionado")

    clean=[]
    seen=set()
    real_rows=actual.get(family,[])
    by_id={login_key(x.get("id_art") or ""):x for x in real_rows}
    by_model={}
    for x in real_rows:
        mk=login_key(x.get("model") or "")
        if mk:
            by_model.setdefault(mk,[]).append(x)

    for pos,item in enumerate(items[:10],start=1):
        rank=int((item or {}).get("rank") or pos)
        if rank<1 or rank>10:
            continue
        ident=str((item or {}).get("id_art") or "").strip()
        model=str((item or {}).get("model") or "").strip()

        # Se puede capturar ID_ART o solamente Modelo. Cuando el modelo es único
        # dentro de la familia se resuelve automáticamente contra Capacidades.
        resolved=by_id.get(login_key(ident)) if ident else None
        if resolved is None and model:
            matches=by_model.get(login_key(model),[])
            if len(matches)==1:
                resolved=matches[0]
        if resolved:
            ident=str(resolved.get("id_art") or ident).strip()
            model=str(resolved.get("model") or model).strip()

        dedupe=login_key(ident) if ident else ("model:"+login_key(model) if model else "")
        if dedupe and dedupe in seen:
            raise HTTPException(400,f"El modelo {ident or model} está repetido en la familia")
        if dedupe:
            seen.add(dedupe)
        clean.append((rank,ident,model))

    by_rank={rank:(ident,model) for rank,ident,model in clean}
    now=datetime.now().isoformat(timespec="seconds")
    with db() as con:
        con.execute("DELETE FROM lingerie_checklist WHERE week=? AND store=? AND family=?",(selected,store,family))
        rows=[]
        for rank in range(1,11):
            ident,model=by_rank.get(rank,("",""))
            if not ident:
                continue
            rows.append((selected,store,family,rank,ident,model,now,u["username"]))
        con.executemany(
            "INSERT INTO lingerie_checklist(week,store,family,rank,id_art,model,updated_at,updated_by) VALUES(?,?,?,?,?,?,?,?)",
            rows
        )
    return {"ok":True,"message":"Top 10 de Lencería guardado","week":selected,"store":store,"family":family,"saved":len(rows)}

CHECKLIST_FIELDS=("en_ubicacion","cenefa_correcta","todas_tallas","exhibido")
CHECKLIST_LABELS={
    "en_ubicacion":"Está en ubicación",
    "cenefa_correcta":"Cenefa correcta",
    "todas_tallas":"Todas las tallas",
    "exhibido":"Exhibido",
}

def _check_value(value):
    if value is None or value=="":
        return None
    if isinstance(value,bool):
        return 1 if value else 0
    text=login_key(value)
    if text in ("si","sí","1","true","yes"):
        return 1
    if text in ("no","0","false"):
        return 0
    raise HTTPException(400,"La respuesta de checklist debe ser Sí o No")

@app.get("/api/model-checklist")
def model_checklist_get(request: Request, week: str, store: str):
    u=require_user(request)
    store=effective_store(u,store)
    if not store or store=="Compañía":
        return {"week":week,"store":"Compañía","rows":[],"editable":False}
    with db() as con:
        rows=con.execute(
            "SELECT c.week,c.store,c.id_art,c.model,c.section,c.rubro,c.en_ubicacion,c.cenefa_correcta,c.todas_tallas,c.exhibido,c.updated_at,c.updated_by,"
            "e.id AS evidence_id,e.uploaded_at AS evidence_uploaded_at,e.uploaded_by AS evidence_uploaded_by "
            "FROM model_checklist c LEFT JOIN model_evidence e ON e.week=c.week AND e.store=c.store AND e.id_art=c.id_art "
            "WHERE c.week=? AND c.store=? ORDER BY c.id_art",
            (week,store)
        ).fetchall()
    editable=(
        u["role"] in ("superadmin","admin")
        or (u["role"]=="tienda" and login_key(store)==login_key(u.get("store") or ""))
    )
    return {"week":week,"store":store,"rows":[dict(r) for r in rows],"editable":editable}

@app.post("/api/model-checklist")
async def model_checklist_save(request: Request):
    u=require_user(request,("superadmin","admin","tienda"))
    body=await request.json()
    week=str(body.get("week") or "").strip()
    store=str(body.get("store") or "").strip()
    id_art=str(body.get("id_art") or "").strip()
    if u["role"]=="tienda":
        assigned=str(u.get("store") or "")
        if store and login_key(store)!=login_key(assigned):
            raise HTTPException(403,"Sólo puedes modificar la tienda que tienes asignada")
        store=assigned
    elif u["role"] in ("superadmin","admin"):
        active={login_key(x) for x in store_names(True)}
        if login_key(store) not in active:
            raise HTTPException(400,"Selecciona una tienda activa del proyecto")
    if not week or not store or store=="Compañía" or not id_art:
        raise HTTPException(400,"Selecciona una tienda y un modelo")
    vals={f:_check_value(body.get(f)) for f in CHECKLIST_FIELDS}
    now=datetime.now().isoformat(timespec="seconds")
    with db() as con:
        con.execute(
            """INSERT INTO model_checklist(
                week,store,id_art,model,section,rubro,
                en_ubicacion,cenefa_correcta,todas_tallas,exhibido,updated_at,updated_by
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(week,store,id_art) DO UPDATE SET
                model=excluded.model,section=excluded.section,rubro=excluded.rubro,
                en_ubicacion=excluded.en_ubicacion,cenefa_correcta=excluded.cenefa_correcta,
                todas_tallas=excluded.todas_tallas,exhibido=excluded.exhibido,
                updated_at=excluded.updated_at,updated_by=excluded.updated_by""",
            (
                week,store,id_art,str(body.get("model") or ""),str(body.get("section") or ""),
                str(body.get("rubro") or ""),vals["en_ubicacion"],vals["cenefa_correcta"],
                vals["todas_tallas"],vals["exhibido"],now,u["username"]
            )
        )
    return {"ok":True,"message":"Checklist guardado","updated_at":now}


def _checklist_write_store(user: dict, requested: str) -> str:
    store=str(requested or "").strip()
    if user.get("role")=="tienda":
        assigned=str(user.get("store") or "").strip()
        if store and login_key(store)!=login_key(assigned):
            raise HTTPException(403,"Sólo puedes registrar evidencia de tu tienda")
        store=assigned
    elif user.get("role") in ("superadmin","admin"):
        active={login_key(x):x for x in store_names(True)}
        store=active.get(login_key(store),"")
        if not store:
            raise HTTPException(400,"Selecciona una tienda activa")
    else:
        raise HTTPException(403,"No autorizado")
    return store


@app.post("/api/model-checklist/scope")
async def model_checklist_scope(request: Request):
    """Guarda el universo mostrado para calcular cobertura real de evidencias."""
    u=require_user(request,("superadmin","admin","tienda"))
    body=await request.json()
    week=str(body.get("week") or "").strip()
    store=_checklist_write_store(u,str(body.get("store") or ""))
    models=list(body.get("models") or [])[:500]
    if not week:
        raise HTTPException(400,"Selecciona un periodo")
    clean=[];seen=set();now=datetime.now().isoformat(timespec="seconds")
    for model in models:
        ident=str((model or {}).get("id_art") or "").strip()
        if not ident or ident in seen:
            continue
        seen.add(ident)
        clean.append((week,store,ident,str(model.get("model") or ""),str(model.get("section") or ""),str(model.get("rubro") or ""),now))
    with db() as con:
        con.execute("DELETE FROM model_checklist_expected WHERE week=? AND store=?",(week,store))
        con.executemany("INSERT INTO model_checklist_expected(week,store,id_art,model,section,rubro,updated_at) VALUES(?,?,?,?,?,?,?)",clean)
    return {"ok":True,"week":week,"store":store,"models":len(clean)}


def _safe_path_component(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]+","_",str(value or "")).strip("_") or "item"


def _compress_evidence_image(source: Path, target: Path):
    from PIL import Image, ImageOps
    with Image.open(source) as raw:
        image=ImageOps.exif_transpose(raw)
        if image.mode not in ("RGB","L"):
            image=image.convert("RGB")
        elif image.mode=="L":
            image=image.convert("RGB")
        image.thumbnail((1600,1600),Image.Resampling.LANCZOS)
        target.parent.mkdir(parents=True,exist_ok=True)
        image.save(target,"JPEG",quality=82,optimize=True)


@app.post("/api/model-checklist/evidence")
async def upload_model_evidence(
    request: Request,
    file: UploadFile=File(...),
    week: str=Form(...),store: str=Form(...),id_art: str=Form(...),
    model: str=Form(""),section: str=Form(""),rubro: str=Form(""),
):
    u=require_user(request,("superadmin","admin","tienda"))
    week=str(week or "").strip();id_art=str(id_art or "").strip()
    store=_checklist_write_store(u,store)
    if not week or not id_art:
        raise HTTPException(400,"Falta periodo o ID_ART")
    suffix=Path(file.filename or "evidencia.jpg").suffix.lower()
    if suffix not in (".jpg",".jpeg",".png",".webp"):
        raise HTTPException(400,"La evidencia debe ser una foto JPG, PNG o WEBP")
    stage=STAGING_DIR/f"evidence_{secrets.token_hex(8)}{suffix}"
    target_dir=CHECKLIST_EVIDENCE_DIR/_safe_path_component(week)/_safe_path_component(store)
    target=target_dir/f"{_safe_path_component(id_art)}_{secrets.token_hex(5)}.jpg"
    old_path=None
    try:
        size=await _save_upload_stream(file,stage)
        if not size:
            raise HTTPException(400,"La foto está vacía")
        if size>15*1024*1024:
            raise HTTPException(400,"La foto supera 15 MB")
        try:
            await asyncio.to_thread(_compress_evidence_image,stage,target)
        except Exception:
            raise HTTPException(400,"No fue posible leer la foto. Usa una imagen JPG, PNG o WEBP válida")
        now=datetime.now().isoformat(timespec="seconds")
        with db() as con:
            previous=con.execute("SELECT file_path FROM model_evidence WHERE week=? AND store=? AND id_art=?",(week,store,id_art)).fetchone()
            old_path=str(previous["file_path"] or "") if previous else ""
            con.execute(
                """INSERT INTO model_checklist(week,store,id_art,model,section,rubro,updated_at,updated_by)
                VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(week,store,id_art) DO UPDATE SET
                model=excluded.model,section=excluded.section,rubro=excluded.rubro,updated_at=excluded.updated_at,updated_by=excluded.updated_by""",
                (week,store,id_art,model,section,rubro,now,u["username"])
            )
            con.execute(
                """INSERT INTO model_evidence(week,store,id_art,model,section,rubro,file_path,original_name,mime_type,size_bytes,uploaded_at,uploaded_by)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(week,store,id_art) DO UPDATE SET
                model=excluded.model,section=excluded.section,rubro=excluded.rubro,file_path=excluded.file_path,
                original_name=excluded.original_name,mime_type=excluded.mime_type,size_bytes=excluded.size_bytes,
                uploaded_at=excluded.uploaded_at,uploaded_by=excluded.uploaded_by""",
                (week,store,id_art,model,section,rubro,str(target.relative_to(DATA_ROOT)),file.filename or "evidencia.jpg","image/jpeg",target.stat().st_size,now,u["username"])
            )
            evidence=con.execute("SELECT id FROM model_evidence WHERE week=? AND store=? AND id_art=?",(week,store,id_art)).fetchone()
        if old_path and old_path!=str(target.relative_to(DATA_ROOT)):
            try:(DATA_ROOT/old_path).unlink(missing_ok=True)
            except Exception:pass
        return {"ok":True,"message":"Evidencia guardada","evidence_id":int(evidence["id"]),"uploaded_at":now}
    finally:
        stage.unlink(missing_ok=True)


@app.get("/api/model-checklist/evidence/{evidence_id}")
def get_model_evidence(request: Request,evidence_id: int):
    u=require_user(request)
    with db() as con:
        row=con.execute("SELECT * FROM model_evidence WHERE id=?",(int(evidence_id),)).fetchone()
    if not row:
        raise HTTPException(404,"Evidencia no encontrada")
    data=dict(row)
    if u["role"]=="tienda" and login_key(data.get("store"))!=login_key(u.get("store")):
        raise HTTPException(403,"No autorizado")
    path=DATA_ROOT/str(data.get("file_path") or "")
    if not path.exists():
        raise HTTPException(404,"La fotografía ya no está disponible")
    return FileResponse(path,media_type="image/jpeg",headers={"Content-Disposition":"inline"})

@app.get("/api/model-checklist/summary")
def model_checklist_summary(request: Request, week: str):
    u=require_user(request)
    # Resumen visible para niveles ejecutivos/administrativos.
    if u["role"]=="tienda":
        allowed=[str(u.get("store") or "")]
    else:
        allowed=store_names(True)
    with db() as con:
        rows=con.execute(
            "SELECT store,id_art,model,section,rubro,en_ubicacion,cenefa_correcta,todas_tallas,exhibido,updated_at "
            "FROM model_checklist WHERE week=?",(week,)
        ).fetchall()
        expected_rows=con.execute(
            "SELECT store,COUNT(*) AS total FROM model_checklist_expected WHERE week=? GROUP BY store",(week,)
        ).fetchall()
        evidence_rows=con.execute(
            "SELECT store,COUNT(*) AS total FROM model_evidence WHERE week=? GROUP BY store",(week,)
        ).fetchall()
    expected={str(r["store"]):int(r["total"] or 0) for r in expected_rows}
    evidences={str(r["store"]):int(r["total"] or 0) for r in evidence_rows}
    grouped={}
    for rr in rows:
        r=dict(rr)
        if r["store"] not in allowed:
            continue
        g=grouped.setdefault(r["store"],{"store":r["store"],"models":0,"criteria":{f:{"yes":0,"no":0,"answered":0,"missing":[]} for f in CHECKLIST_FIELDS}})
        g["models"]+=1
        for f in CHECKLIST_FIELDS:
            v=r.get(f)
            if v is None:
                continue
            g["criteria"][f]["answered"]+=1
            if int(v)==1:
                g["criteria"][f]["yes"]+=1
            else:
                g["criteria"][f]["no"]+=1
                g["criteria"][f]["missing"].append({
                    "id_art":r["id_art"],"model":r["model"],"section":r["section"],"rubro":r["rubro"]
                })
    out=[]
    for store in allowed:
        g=grouped.get(store,{"store":store,"models":0,"criteria":{f:{"yes":0,"no":0,"answered":0,"missing":[]} for f in CHECKLIST_FIELDS}})
        g["checklist_models"]=int(g.get("models") or 0)
        g["models"]=int(expected.get(store) or g.get("models") or 0)
        g["evidences"]=int(evidences.get(store) or 0)
        g["evidence_pct"]=g["evidences"]/g["models"]*100 if g["models"] else 0.0
        total_answered=0
        criteria_scores=[]
        for f,c in g["criteria"].items():
            c["pct"]=c["yes"]/c["answered"]*100 if c["answered"] else None
            c["label"]=CHECKLIST_LABELS[f]
            total_answered+=c["answered"]
            criteria_scores.append(float(c["pct"] or 0))
        # El porcentaje checklist es el promedio simple de los 4 criterios.
        # El Score final pondera por igual checklist y cobertura de evidencias.
        g["checklist_pct"]=sum(criteria_scores)/len(CHECKLIST_FIELDS) if CHECKLIST_FIELDS else 0.0
        g["score"]=(g["checklist_pct"]+g["evidence_pct"])/2
        g["score_answered"]=total_answered
        out.append(g)
    out.sort(key=lambda x:(-float(x.get("score") or 0),x.get("store") or ""))
    return {"week":week,"rows":out,"labels":CHECKLIST_LABELS}



@app.get("/api/export/checklist-summary")
def export_checklist_summary(request: Request, week: str):
    u=require_user(request)
    if u["role"] not in ("superadmin","admin","director"):
        raise HTTPException(403,"No autorizado")
    payload=model_checklist_summary(request,week)
    rows=payload.get("rows",[])
    bio=BytesIO(); c=pdfcanvas.Canvas(bio,pagesize=landscape(letter))
    width,height=landscape(letter); margin=28; y=height-32
    c.setFillColor(colors.HexColor("#173B73")); c.setFont("Helvetica-Bold",17)
    c.drawString(margin,y,"Operaciones Ropa · Resumen checklist de modelos lentos"); y-=22
    c.setFont("Helvetica",9); c.setFillColor(colors.black); c.drawString(margin,y,f"Periodo: {week or 'Sin periodo'}"); y-=22
    headers=["#","Tienda","Ubicación","Cenefa","Tallas","Exhibido","% checklist","% evidencias","Score"]
    widths=[.04,.17,.105,.105,.105,.105,.12,.12,.11]; total_w=width-margin*2
    xs=[margin]; acc=margin
    for frac in widths[:-1]: acc+=total_w*frac; xs.append(acc)
    def hdr():
        nonlocal y
        c.setFillColor(colors.HexColor("#173B73")); c.rect(margin,y-3,total_w,16,fill=1,stroke=0)
        c.setFillColor(colors.white); c.setFont("Helvetica-Bold",7)
        for i,h in enumerate(headers): c.drawString(xs[i]+2,y+1,h)
        y-=18
    hdr()
    for i,r in enumerate(rows,1):
        if y<42: c.showPage(); y=height-32; hdr()
        vals=[
            i,r.get("store",""),
            *(f'{float((r.get("criteria") or {}).get(f,{}).get("pct") or 0):.1f}%' for f in CHECKLIST_FIELDS),
            f'{float(r.get("checklist_pct") or 0):.1f}%',
            f'{float(r.get("evidence_pct") or 0):.1f}%',
            f'{float(r.get("score") or 0):.1f}%'
        ]
        if i%2==0:
            c.setFillColor(colors.HexColor("#F5F8FC")); c.rect(margin,y-3,total_w,14,fill=1,stroke=0)
        c.setFillColor(colors.black); c.setFont("Helvetica",7)
        for j,v in enumerate(vals): c.drawString(xs[j]+2,y,str(v)[:26])
        y-=14
    if not rows:
        c.setFont("Helvetica",9); c.drawString(margin,y,"Sin información disponible para el periodo seleccionado")
    c.save(); data=bio.getvalue()
    if not data.startswith(b"%PDF"): raise HTTPException(500,"No se generó un PDF válido")
    return Response(content=data,media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="checklist_{re.sub(r"[^0-9A-Za-z_-]+","_",week or "periodo")}.pdf"'})


@app.get("/api/export/checklist-evidence")
def export_checklist_evidence(request: Request, week: str):
    u=require_user(request,("superadmin","admin"))
    summary=model_checklist_summary(request,week)
    allowed=set(store_names(True))
    with db() as con:
        evidence=[dict(r) for r in con.execute(
            "SELECT * FROM model_evidence WHERE week=? ORDER BY store,id_art",(week,)
        ).fetchall() if str(r["store"] or "") in allowed]
    bio=BytesIO();c=pdfcanvas.Canvas(bio,pagesize=landscape(letter))
    width,height=landscape(letter);margin=30

    def page_header(title):
        c.setFillColor(colors.HexColor("#173B73"));c.setFont("Helvetica-Bold",16)
        c.drawString(margin,height-32,title)
        c.setFillColor(colors.black);c.setFont("Helvetica",8)
        c.drawRightString(width-margin,height-30,f"Periodo {week or 'Sin periodo'}")

    page_header("Operaciones Ropa · Evidencias por modelo")
    y=height-58
    c.setFont("Helvetica-Bold",9);c.drawString(margin,y,"Cobertura de evidencias por tienda");y-=18
    for row in summary.get("rows",[]):
        if y<45:
            c.showPage();page_header("Cobertura de evidencias por tienda");y=height-58
        if int(row.get("models") or 0)<=0 and int(row.get("evidences") or 0)<=0:
            continue
        c.setFillColor(colors.HexColor("#F3F7FC") if int(y)%2 else colors.white)
        c.rect(margin,y-4,width-margin*2,15,fill=1,stroke=0)
        c.setFillColor(colors.black);c.setFont("Helvetica",8)
        c.drawString(margin+5,y,str(row.get("store") or ""))
        c.drawString(margin+190,y,f"{int(row.get('evidences') or 0)} de {int(row.get('models') or 0)} modelos")
        c.setFont("Helvetica-Bold",8);c.drawString(margin+330,y,f"{float(row.get('evidence_pct') or 0):.1f}%")
        y-=16

    if evidence:
        c.showPage();page_header("Detalle fotográfico");y=height-58
    else:
        y-=15;c.setFont("Helvetica",9);c.drawString(margin,y,"Aún no hay fotografías cargadas para este periodo.")

    from reportlab.lib.utils import ImageReader
    for index,row in enumerate(evidence,1):
        if y<155:
            c.showPage();page_header("Detalle fotográfico");y=height-58
        path=DATA_ROOT/str(row.get("file_path") or "")
        if path.exists():
            try:c.drawImage(ImageReader(str(path)),margin,y-112,width=165,height=105,preserveAspectRatio=True,anchor='c',mask='auto')
            except Exception:pass
        tx=margin+180
        c.setFillColor(colors.HexColor("#173B73"));c.setFont("Helvetica-Bold",11)
        c.drawString(tx,y-8,f"{index}. {str(row.get('store') or '')[:30]}")
        c.setFillColor(colors.black);c.setFont("Helvetica-Bold",9)
        c.drawString(tx,y-28,f"ID_ART: {str(row.get('id_art') or '')[:45]}")
        c.setFont("Helvetica",9)
        c.drawString(tx,y-44,f"Modelo: {str(row.get('model') or '')[:62]}")
        c.drawString(tx,y-60,f"Sección / Rubro: {str(row.get('section') or '')[:24]} / {str(row.get('rubro') or '')[:40]}")
        c.drawString(tx,y-76,f"Subida por: {str(row.get('uploaded_by') or '')[:38]}")
        c.drawString(tx,y-92,f"Fecha: {str(row.get('uploaded_at') or '')[:19]}")
        c.setStrokeColor(colors.HexColor("#D8E0EB"));c.line(margin,y-120,width-margin,y-120)
        y-=130
    c.save();data=bio.getvalue()
    return Response(content=data,media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="evidencias_{_safe_path_component(week or "periodo")}.pdf"'})

_COMMERCIAL_DETAIL_RESULT_CACHE={}
_COMMERCIAL_DETAIL_RESULT_LOCK=threading.RLock()

@app.get("/api/commercial-detail")
@_serialized_capacity
def commercial_detail(request: Request, week: str|None=None, store: str="Compañía", section: str="Todas", catalog: str="Todos", mode: str="both"):
    u=require_user(request)
    store=effective_store(u,store)
    periods=_capacity_period_options(week or "")
    selected=week if week and week in periods else (periods[0] if periods else "")
    mode_key=str(mode or "both").strip().lower()
    if mode_key not in ("rubro","area","both"):
        mode_key="both"

    entry=_capacity_source_entry(selected) or {}
    stamp=str(entry.get("id") or entry.get("uploaded_at") or entry.get("name") or selected)
    cache_key=(stamp,store,section,catalog,mode_key)
    with _COMMERCIAL_DETAIL_RESULT_LOCK:
        cached=_COMMERCIAL_DETAIL_RESULT_CACHE.get(cache_key)
        if cached is not None:
            return cached

    frame=_capacity_frame_for_period(selected)
    if frame.empty:
        return {"week":selected,"store":store,"section":section,"rubros":[],"locations":[],"warnings":["Carga y procesa el Excel de capacidades para habilitar este reporte."]}

    rubros=[]
    locations=[]
    if mode_key in ("rubro","both"):
        work=_capacity_scope_v45(frame,store,section,catalog)
        rubros=_capacity_rubros_v45(work,section,selected)
        del work
        _release_process_memory()
    if mode_key in ("area","both"):
        locations=_capacity_location_detail(store,section,catalog,selected)
        _release_process_memory()

    payload={"week":selected,"store":store,"section":section,"catalog":catalog,"rubros":rubros,"locations":locations,"warnings":[]}
    with _COMMERCIAL_DETAIL_RESULT_LOCK:
        if len(_COMMERCIAL_DETAIL_RESULT_CACHE)>=32:
            _COMMERCIAL_DETAIL_RESULT_CACHE.pop(next(iter(_COMMERCIAL_DETAIL_RESULT_CACHE)))
        _COMMERCIAL_DETAIL_RESULT_CACHE[cache_key]=payload
    return payload


_OPERATIONS_REPARSE_LOCK=threading.Lock()

def _ensure_operations_parser_current():
    """Reprocesa el Excel persistente si la base JSON fue creada con un parser anterior."""
    current=load_ops()
    if current.get("incremental_productivity") or int(current.get("parser_version") or 0) >= OPERATIONS_PARSER_VERSION:
        return

    raw_file=DATA_ROOT/"cambios_muertos_actual.xlsx"
    if not raw_file.exists():
        return

    with _OPERATIONS_REPARSE_LOCK:
        current=load_ops()
        if current.get("incremental_productivity") or int(current.get("parser_version") or 0) >= OPERATIONS_PARSER_VERSION:
            return

        payload=parse_operations_excel(raw_file,persist=False)
        payload["parser_version"]=OPERATIONS_PARSER_VERSION
        payload["source_file"]=current.get("source_file") or raw_file.name
        payload["uploaded_by"]=current.get("uploaded_by") or "Migración automática V40"
        payload["uploaded_at"]=current.get("uploaded_at") or datetime.now().isoformat(timespec="seconds")
        payload["migration_at"]=datetime.now().isoformat(timespec="seconds")

        tmp=DATA_ROOT/"operations_v40_migration.tmp.json"
        _write_json_stream(tmp,payload)
        tmp.replace(OPS_FILE)
        _clear_operations_caches(clear_meta_file=True)
        try:
            OPS_RECOVERY_CACHE_FILE.unlink(missing_ok=True)
        except Exception:
            pass
        print("[V40] Base operativa reprocesada: hojas Resultados productividad consolidadas y recorridos deduplicados por occurrence.")


@app.get("/api/operations/meta")
def operations_meta(request: Request):
    """Metadatos ligeros de Cambios y Muertos. No recalcula reportes ni FIFO."""
    u=require_user(request)
    meta=dict(load_operations_meta())
    if u.get("role")=="tienda" and u.get("store"):
        stores=[u.get("store")]
    else:
        configured=store_names(True)
        detected=set(meta.get("stores_detected") or [])
        stores=[s for s in configured if (not detected or s in detected)]
        if not stores:
            stores=sorted(detected)
    meta["stores_available"]=stores
    meta["project_stores"]=project_store_names(True)
    return meta


@app.get("/api/operations")
def operations(
    request: Request,
    store: str="Compañía",
    period_type: str="all",
    period_value: str="",
    area: str="",
    activity: str="",
    start_date: str="",
    end_date: str="",
    compact: bool=False,
    project_only: bool=False,
):
    u=require_user(request)
    store=effective_store(u,store)

    # Rendimiento V38: los reportes NUNCA vuelven a abrir/reprocesar el Excel.
    # El Excel se interpreta exclusivamente al cargar o reemplazar el archivo y
    # desde aquí sólo se consulta la base persistente ya procesada.

    # Las vistas del navegador usan compact=true. Cacheamos por archivo + filtro.
    source_stamp=(_ops_source_stamp(), file_stamp(DB), file_stamp(str(DB)+"-wal"))
    cache_key=(source_stamp,store,period_type,period_value,area,activity,start_date,end_date,bool(compact),bool(project_only))
    if compact and cache_key in _OPS_RESPONSE_CACHE:
        return _OPS_RESPONSE_CACHE[cache_key]

    data=load_ops()
    op_all=list(data.get("rows",[]))
    # V41 conserva lotes FIFO compactos. Las filas diarias sólo se consultan
    # mientras una base antigua termina de compactarse.
    recovery_fifo=_get_recovery_fifo_rows(data)
    co_all=list(data.get("commercial_daily",[])) if not recovery_fifo else []
    period_rows=op_all+(recovery_fifo or co_all)

    # Catálogo de periodos reales detectados en el Excel.
    all_dates=sorted({
        str(r.get("date")) for r in period_rows
        if r.get("date")
    })
    all_weeks=sorted({
        f"{int(r.get('year_iso'))}-W{int(r.get('week_iso')):02d}"
        for r in period_rows
        if r.get("year_iso") and r.get("week_iso")
    })
    all_months=sorted({
        str(r.get("date"))[:7] for r in period_rows
        if r.get("date") and len(str(r.get("date")))>=7
    })
    all_years=sorted({
        str(r.get("date"))[:4] for r in period_rows
        if r.get("date") and len(str(r.get("date")))>=4 and str(r.get("date"))[:4].isdigit()
    })

    try:
        pending_meta=load_operations_meta()
        if pending_meta.get("metadata_pending"):
            fresh_meta=dict(pending_meta)
            fresh_meta.update({
                "available":bool(op_all or recovery_fifo or co_all),
                "available_dates":all_dates,
                "available_weeks":all_weeks,
                "available_months":all_months,
                "available_years":all_years,
                "areas_available":sorted({str(r.get("area") or "").strip() for r in op_all if str(r.get("area") or "").strip()}),
                "activities_available":sorted({str(r.get("activity") or "").strip() for r in op_all if str(r.get("activity") or "").strip()}),
                "stores_detected":sorted({str(r.get("store") or "").strip() for r in op_all if str(r.get("store") or "").strip()}),
                "valid_records":len(op_all),
                "parser_version":int(data.get("parser_version") or 0),
                "source_stamp":source_stamp,
            })
            fresh_meta.pop("metadata_pending",None)
            _OPS_META_CACHE["stamp"]=source_stamp
            _OPS_META_CACHE["data"]=fresh_meta
            try:
                OPS_META_CACHE_FILE.write_text(_safe_json_dump(fresh_meta),encoding="utf-8")
            except Exception:
                pass
    except Exception as exc:
        print(f"[OPS-META-INDEX] warning: {type(exc).__name__}: {exc}",flush=True)

    def in_period(r):
        if period_type=="all" or not period_value:
            return True
        date_txt=str(r.get("date") or "")
        if period_type=="day":
            return date_txt==period_value
        if period_type=="month":
            return date_txt.startswith(period_value)
        if period_type=="year":
            return date_txt.startswith(str(period_value)[:4])
        if period_type=="week":
            try:
                y,w=period_value.split("-W",1)
                return int(r.get("year_iso") or 0)==int(y) and int(r.get("week_iso") or 0)==int(w)
            except Exception:
                return False
        return True

    def in_date_range(r):
        d=str(r.get("date") or "")
        if start_date and (not d or d < start_date): return False
        if end_date and (not d or d > end_date): return False
        return True

    op=[_reconcile_operational_stage(r) for r in op_all if in_period(r) and in_date_range(r)]
    co=[r for r in co_all if in_period(r) and in_date_range(r)]

    if store and store!="Compañía":
        op=[r for r in op if r.get("store")==store]
        co=[r for r in co if r.get("store")==store]
    if area:
        wanted=normalize_col(area)
        op=[r for r in op if normalize_col(r.get("area",""))==wanted]
    if activity:
        wanted=normalize_col(activity)
        op=[r for r in op if normalize_col(r.get("activity",""))==wanted or normalize_col(r.get("activity_original",""))==wanted]

    allowed_stores=[u.get("store")] if u.get("role")=="tienda" and u.get("store") else store_names(True)
    # Alcance histórico mensual uniforme para todas las tablas y exportaciones.
    # Antes de noviembre 2026 sólo participan las cinco tiendas confirmadas.
    if period_type=="month" and period_value:
        try:
            month_end=(pd.Period(str(period_value),freq="M").end_time.date().isoformat())
            launch_map={str(x["store"]):str(x["launch_date"]) for x in project_store_launches()}
            monthly_allowed={name for name in allowed_stores if launch_map.get(name,"2026-11-15")<=month_end}
            allowed_stores=[name for name in allowed_stores if name in monthly_allowed]
            op=[r for r in op if r.get("store") in monthly_allowed]
            co=[r for r in co if r.get("store") in monthly_allowed]
            recovery_fifo=[r for r in recovery_fifo if r.get("store") in monthly_allowed]
        except Exception:
            pass
    if project_only:
        project_allowed=set(project_store_names(True))
        allowed_stores=[s for s in allowed_stores if s in project_allowed]
        op=[r for r in op if r.get("store") in project_allowed]
        co=[r for r in co if r.get("store") in project_allowed]
    if store and store!="Compañía":
        allowed_stores=[store] if (not project_only or store in set(project_store_names(True))) else []
        if project_only and store not in set(project_store_names(True)):
            op=[]; co=[]

    goals=get_goals()

    # Conversión / recuperación:
    # usar lotes FIFO precalculados para que Centro Ejecutivo abra rápido.
    conv_detail=[]
    for r in recovery_fifo:
        if not in_period(r) or not in_date_range(r):
            continue
        if store and store!="Compañía" and r.get("store")!=store:
            continue
        if u.get("role")=="tienda" and u.get("store") and r.get("store")!=u.get("store"):
            continue
        if project_only and r.get("store") not in set(project_store_names(True)):
            continue
        conv_detail.append(r)

    # Operación por tienda: los ingresos operativos son exclusivamente las piezas de Recolección de muertos.
    # Dev Pzs se conserva aparte para Conversión/Recuperación; nunca se vuelve a sumar como ingreso operativo.
    store_map={s:{
        "store":s,"dev_pzs":0.0,"muertos":0.0,"cajas":0.0,"probador":0.0,
        "sistema_devoluciones":0.0,"sin_clasificar":0.0,
        "recolectadas":0.0,"acondicionado":0.0,"ubicado":0.0,
        "recorridos":0.0,"records":0,"productividad_piezas":0.0
    } for s in allowed_stores if s}

    for r in op:
        s=r.get("store") or "Sin tienda"
        if s not in store_map:
            if store=="Compañía" and s:
                store_map[s]={"store":s,"dev_pzs":0.0,"muertos":0.0,"cajas":0.0,"probador":0.0,
                    "sistema_devoluciones":0.0,"sin_clasificar":0.0,"recolectadas":0.0,
                    "acondicionado":0.0,"ubicado":0.0,"recorridos":0.0,"records":0,"productividad_piezas":0.0}
            else:
                continue
        d=store_map[s]; d["records"]+=1
        for key in ("muertos","cajas","probador","sistema_devoluciones","sin_clasificar","recolectadas","acondicionado","ubicado"):
            d[key]+=float(r.get(key) or 0)
        # Datos publicados ANTES del arreglo: el parser antiguo no reconoció
        # «Muertos de Piso de Venta» como entrada. Reconstituir sólo esos
        # movimientos a partir de la fila original sin abrir/republicar el Excel
        # ni volver a contar una fila que ya fue procesada correctamente.
        old_floor_input=(
            _is_floor_dead_collection(r.get("activity_original") or r.get("activity"))
            and not any(float(r.get(key) or 0) for key in (
                "muertos","cajas","probador","sistema_devoluciones",
                "sin_clasificar","recolectadas"
            ))
        )
        if old_floor_input:
            motive_key={
                "Muertos":"muertos","Cajas":"cajas","Probador":"probador",
                "Sistema/Devoluciones":"sistema_devoluciones",
                "Sin clasificar":"sin_clasificar",
            }.get(_motive_class(r.get("reason")))
            if motive_key:
                pieces=float(r.get("pieces") or 0)
                d[motive_key]+=pieces
                d["recolectadas"]+=pieces
        d["recorridos"]+=float(r.get("recorridos") or 0)
        d["productividad_piezas"] += _stage_pieces(r)

    for r in conv_detail:
        s=r.get("store") or ""
        if s in store_map: store_map[s]["dev_pzs"]+=float(r.get("dev_pzs") or 0)

    project_set=set(project_store_names(True))
    stores=[]
    for d in store_map.values():
        d["ingresos"]=d["recolectadas"]
        d["pendiente_acondicionar"]=max(d["ingresos"]-d["acondicionado"],0)
        d["pendiente_ubicar"]=max(d["acondicionado"]-d["ubicado"],0)
        d["is_project"]=d["store"] in project_set
        d["pct_acondicionado"]=d["acondicionado"]/d["ingresos"]*100 if d["ingresos"] else 0.0
        d["pct_ubicado"]=d["ubicado"]/d["acondicionado"]*100 if d["acondicionado"] else 0.0
        d["pct_ubicado_acondicionado"]=d["pct_ubicado"]
        stores.append(d)
    stores.sort(key=lambda x:(-x["ingresos"],x["store"]))

    def sum_store(key):
        return float(sum(float(s.get(key) or 0) for s in stores))

    metrics={
        "dev_pzs":sum_store("dev_pzs"),
        "cambios":sum_store("dev_pzs"),
        "muertos":sum_store("muertos"),
        "cajas":sum_store("cajas"),
        "probador":sum_store("probador"),
        "sistema_devoluciones":sum_store("sistema_devoluciones"),
        "sin_clasificar":sum_store("sin_clasificar"),
        "recolectadas":sum_store("recolectadas"),
        "ingresos":sum_store("ingresos"),
        "acondicionado":sum_store("acondicionado"),
        "ubicado":sum_store("ubicado"),
        "recorridos":sum_store("recorridos"),
        "pendiente_acondicionar":sum_store("pendiente_acondicionar"),
        "pendiente_ubicar":sum_store("pendiente_ubicar"),
        "productividad_piezas":sum_store("productividad_piezas"),
    }
    metrics["pct_acondicionado"]=metrics["acondicionado"]/metrics["ingresos"]*100 if metrics["ingresos"] else 0.0
    metrics["pct_ubicado"]=metrics["ubicado"]/metrics["acondicionado"]*100 if metrics["acondicionado"] else 0.0
    metrics["pct_ubicado_acondicionado"]=metrics["pct_ubicado"]
    metrics["pct_procesado"]=(metrics["ingresos"]-metrics["pendiente_ubicar"])/metrics["ingresos"]*100 if metrics["ingresos"] else 0.0

    # Conversión / recuperación consolidadas.
    metrics["converted_pieces"]=sum(x["converted_pieces"] for x in conv_detail)
    metrics["conversion_pct"]=metrics["converted_pieces"]/metrics["dev_pzs"]*100 if metrics["dev_pzs"] else 0.0
    metrics["return_value"]=sum(x["return_value"] for x in conv_detail)
    metrics["recovered_value"]=sum(x["recovered_value"] for x in conv_detail)
    metrics["recovery_pct"]=metrics["recovered_value"]/metrics["return_value"]*100 if metrics["return_value"] else 0.0
    metrics["pending_recovery_pieces"]=max(metrics["dev_pzs"]-metrics["converted_pieces"],0)
    metrics["pending_recovery_value"]=max(metrics["return_value"]-metrics["recovered_value"],0)

    # Recorridos: suma explícita de la columna RECORRIDOS del Excel.
    # Meta semanal = configuración recorridos_semanales (47 por defecto).
    # Para día o semana parcial, sumar las metas diarias editables según fecha real.
    weekday_goal_keys={0:"recorridos_lunes",1:"recorridos_martes",2:"recorridos_miercoles",3:"recorridos_jueves",
                       4:"recorridos_viernes",5:"recorridos_sabado",6:"recorridos_domingo"}
    def daily_goal_for(ts):
        return float(goals.get(weekday_goal_keys[ts.weekday()],0) or 0)

    selected_dates=[]
    try:
        if period_type=="day" and period_value:
            selected_dates=[pd.Timestamp(period_value)]
        elif period_type=="week" and period_value:
            y,w=period_value.split("-W",1)
            week_start=pd.Timestamp.fromisocalendar(int(y),int(w),1)
            full=[week_start+pd.Timedelta(days=i) for i in range(7)]
            selected_dates=[d for d in full if (not start_date or d.date().isoformat()>=start_date) and (not end_date or d.date().isoformat()<=end_date)]
        elif period_type=="month" and period_value:
            per=pd.Period(period_value,freq="M")
            selected_dates=list(pd.date_range(per.start_time.normalize(),per.end_time.normalize(),freq="D"))
            selected_dates=[d for d in selected_dates if (not start_date or d.date().isoformat()>=start_date) and (not end_date or d.date().isoformat()<=end_date)]
        else:
            selected_dates=[pd.Timestamp(d) for d in sorted({r.get("date") for r in op if r.get("date")})]
    except Exception:
        selected_dates=[]

    full_week=(period_type=="week" and period_value and not start_date and not end_date)
    if full_week:
        meta_per_store=float(goals.get("recorridos_semanales",47) or 0)
    else:
        meta_per_store=sum(daily_goal_for(d) for d in selected_dates)
    metrics["meta_recorridos"]=meta_per_store*len([s for s in allowed_stores if s])
    metrics["pct_recorridos"]=metrics["recorridos"]/metrics["meta_recorridos"]*100 if metrics["meta_recorridos"] else 0.0
    metrics["faltante_recorridos"]=max(metrics["meta_recorridos"]-metrics["recorridos"],0)

    # Productividad por colaborador.
    people={}
    for r in op:
        # Usar exactamente las cantidades que integran Acondicionado y Ubicado.
        # No utilizar el texto de la actividad ni las piezas brutas.
        pieces = _stage_pieces(r)
        if not pieces or not math.isfinite(pieces):
            continue
        name=str(r.get("name") or "").strip()
        if not name or normalize_col(name) in ("nan","none","sin dato"):
            continue
        p=people.setdefault((name,r.get("store") or ""),{"name":name,"store":r.get("store") or "",
                          "pieces":0.0,"days":set(),"records":0})
        p["pieces"]+=pieces; p["records"]+=1
        if r.get("date"): p["days"].add(r.get("date"))
    productivity=[]
    for p in people.values():
        if p["pieces"] <= 0:
            continue
        workdays=max(len(p["days"]),1)
        target=float(goals.get("productividad_diaria",784))*workdays
        productivity.append({
            "name":p["name"],"store":p["store"],"pieces":p["pieces"],"days":workdays,
            "target":target,"daily":p["pieces"]/workdays if workdays else 0,
            "pct":p["pieces"]/target*100 if target else 0,
            "difference":p["pieces"]-target,"missing":max(target-p["pieces"],0)
        })
    productivity.sort(key=lambda x:(-x["pct"],-x["pieces"]))

    metrics["productivity_days"]=sum(x["days"] for x in productivity)
    metrics["productivity_daily"]=(
        sum(x["pieces"] for x in productivity)/metrics["productivity_days"]
        if metrics["productivity_days"] else 0.0
    )
    metrics["productivity_pct"]=metrics["productivity_daily"]/float(goals.get("productividad_diaria",784))*100 if goals.get("productividad_diaria") else 0.0

    # Score according to mature project V25.
    pending_control=(1-metrics["pendiente_ubicar"]/metrics["ingresos"])*100 if metrics["ingresos"] else 0.0
    score=(
        min(max(metrics["conversion_pct"],0),100)*0.40 +
        min(max(metrics["productivity_pct"],0),100)*0.40 +
        min(max(metrics["pct_recorridos"],0),100)*0.20
    )
    metrics["score_integral"]=max(0,min(score,100))

    # Recovery macro por tienda.
    recovery_by_store=[]
    for s in allowed_stores:
        det=[x for x in conv_detail if x["store"]==s]
        dev=sum(x["dev_pzs"] for x in det)
        conv=sum(x["converted_pieces"] for x in det)
        val=sum(x["return_value"] for x in det)
        rec=sum(x["recovered_value"] for x in det)
        recovery_by_store.append({
            "store":s,"is_project":s in project_set,"dev_pzs":dev,"converted_pieces":conv,
            "conversion_pct":conv/dev*100 if dev else 0.0,
            "return_value":val,"recovered_value":rec,
            "recovery_pct":rec/val*100 if val else 0.0,
            "pending_pieces":max(dev-conv,0),"pending_value":max(val-rec,0)
        })
    # Ranking ejecutivo: mayor % de conversión = posición 1.
    recovery_by_store.sort(key=lambda x:(-x["conversion_pct"],-x["recovery_pct"],x["store"]))

    # Score por tienda para lectura ejecutiva. Conserva ponderación 40/40/20.
    recovery_lookup={x["store"]:x for x in recovery_by_store}
    prod_lookup={}
    for p in productivity:
        d=prod_lookup.setdefault(p.get("store") or "",{"pieces":0.0,"days":0.0})
        d["pieces"]+=float(p.get("pieces") or 0); d["days"]+=float(p.get("days") or 0)
    score_by_store=[]
    for s in stores:
        st=s.get("store") or ""
        rr=recovery_lookup.get(st,{})
        pp=prod_lookup.get(st,{"pieces":0.0,"days":0.0})
        prod_daily=pp["pieces"]/pp["days"] if pp["days"] else 0.0
        prod_pct=prod_daily/float(goals.get("productividad_diaria",784))*100 if goals.get("productividad_diaria") else 0.0
        route_pct=float(s.get("recorridos") or 0)/meta_per_store*100 if meta_per_store else 0.0
        conv_pct=float(rr.get("conversion_pct") or 0)
        total=min(max(conv_pct,0),100)*0.40+min(max(prod_pct,0),100)*0.40+min(max(route_pct,0),100)*0.20
        score_by_store.append({
            "store":st,"is_project":bool(s.get("is_project")),"conversion_pct":conv_pct,
            "productivity_pct":prod_pct,"recorridos_pct":route_pct,"recorridos_goal":meta_per_store,
            "score":max(0,min(total,100))
        })
    score_by_store.sort(key=lambda x:(-x["score"],x["store"]))

    # Detalle por actividad solicitado: tienda + actividad + área.
    activity_map={}
    for r in op:
        key=(r.get("store") or "",r.get("activity") or r.get("activity_original") or "Sin actividad",r.get("area") or "Sin área")
        a=activity_map.setdefault(key,{"store":key[0],"activity":key[1],"area":key[2],"pieces":0.0,
                                   "occurrences":set(),"collaborators":set(),"hours_used":0.0,"valid_time_rows":0})
        a["pieces"]+=float(r.get("pieces") or 0)
        occ=str(r.get("occurrence") or "")
        if occ: a["occurrences"].add(occ)
        nm=str(r.get("name") or "").strip()
        if nm and normalize_col(nm) not in ("nan","none","sin dato"): a["collaborators"].add(nm)
        hv=r.get("hours_used")
        if hv is not None:
            try:
                a["hours_used"]+=float(hv); a["valid_time_rows"]+=1
            except Exception: pass
    activity_detail=[]
    for a in activity_map.values():
        activity_detail.append({"store":a["store"],"activity":a["activity"],"area":a["area"],"pieces":a["pieces"],
            "occurrences":len(a["occurrences"]),"collaborators":len(a["collaborators"]),
            "collaborator_names":sorted(a["collaborators"]),"hours_used":a["hours_used"] if a["valid_time_rows"] else None})
    activity_detail.sort(key=lambda x:(x["store"],x["activity"],x["area"]))


    # Recorridos y recolecciones por día/hora para detectar picos operativos.
    daily_peak={}; hourly_peak={}
    for r in op:
        date=str(r.get("date") or "")
        if date:
            d=daily_peak.setdefault(date,{"date":date,"recorridos":0.0,"muertos":0.0,"cajas":0.0,"probador":0.0,"recolectadas":0.0})
            d["recorridos"]+=float(r.get("recorridos") or 0)
            for k in ("muertos","cajas","probador","recolectadas"):
                d[k]+=float(r.get(k) or 0)
        if float(r.get("recolectadas") or 0)>0:
            mins=_time_to_minutes(r.get("start_time"))
            if mins is not None:
                hour=int(mins//60)%24
                h=hourly_peak.setdefault(hour,{"hour":hour,"muertos":0.0,"cajas":0.0,"probador":0.0,"recolectadas":0.0})
                for k in ("muertos","cajas","probador","recolectadas"):
                    h[k]+=float(r.get(k) or 0)
    daily_peaks=sorted(daily_peak.values(),key=lambda x:x["date"])
    hourly_peaks=[hourly_peak.get(h,{"hour":h,"muertos":0.0,"cajas":0.0,"probador":0.0,"recolectadas":0.0}) for h in range(24)]

    # Previous period deltas for weekly reports.
    previous={}
    if period_type=="week" and period_value:
        try:
            y,w=period_value.split("-W",1)
            start=pd.Timestamp.fromisocalendar(int(y),int(w),1)
            prev_start=start-pd.Timedelta(days=7)
            previous={"week":f"{prev_start.isocalendar().year}-W{prev_start.isocalendar().week:02d}"}
        except Exception:
            previous={}

    result = {
        "available":bool(data.get("rows") or recovery_fifo or data.get("commercial_daily")),
        "filtered_available":bool(op or conv_detail or co),
        "uploaded_at":data.get("uploaded_at"),
        "source_file":data.get("source_file",""),
        "operational_sheet":data.get("operational_sheet",""),
        "operational_sheets":data.get("operational_sheets",[data.get("operational_sheet","")]),
        "monthly_sheets":data.get("monthly_sheets",[]),
        "parse_errors":data.get("errors",[]),"rejected_rows":data.get("rejected_rows",[])[:200],
        "data_issues":data.get("data_issues",[])[:200],"duplicate_rows_removed":data.get("duplicate_rows_removed",0),
        "missing_columns_by_sheet":data.get("missing_columns_by_sheet",{}),
        "period_type":period_type,"period_value":period_value,"area":area,"activity":activity,"start_date":start_date,"end_date":end_date,
        "available_dates":all_dates,"available_weeks":all_weeks,"available_months":all_months,"available_years":all_years,
        "areas_available":sorted({str(r.get("area") or "") for r in op_all if str(r.get("area") or "").strip()}),
        "activities_available":sorted({str(r.get("activity") or "") for r in op_all if str(r.get("activity") or "").strip()}),
        "stores_available":allowed_stores,
        # En modo compacto no se envían las filas operativas crudas.
        # Esto reduce drásticamente el JSON y evita congelamientos del navegador.
        "rows":[] if compact else op[:20000],"metrics":metrics,"stores":stores,
        "productivity":productivity,
        "activity_detail":activity_detail[:1000],
        "recovery_by_store":recovery_by_store,
        "score_by_store":score_by_store,
        "daily_peaks":daily_peaks,"hourly_peaks":hourly_peaks,
        "conversion_detail":conv_detail[:200] if compact else conv_detail[:500],
        "goals":goals,"previous":previous,
        "project_stores":project_store_names(True),
        "project_store_launches":project_store_launches(),
    }
    if compact:
        # Mantener un número pequeño de variantes para no crecer indefinidamente.
        if len(_OPS_RESPONSE_CACHE) > 32:
            _OPS_RESPONSE_CACHE.clear()
        _OPS_RESPONSE_CACHE[cache_key]=result
    return result


def _operations_month_range_payload(request: Request, start_month: str, end_month: str, store: str="Compañía"):
    """Construye el resumen por mes y la matriz anual del periodo solicitado."""
    try:
        first=pd.Period(start_month,freq="M"); last=pd.Period(end_month,freq="M")
    except Exception:
        raise HTTPException(422,"Selecciona un periodo mensual válido.")
    if last<first:
        raise HTTPException(422,"El mes final debe ser igual o posterior al mes inicial.")
    if (last-first).n>35:
        raise HTTPException(422,"El reporte admite hasta 36 meses por consulta.")
    months=[str(p) for p in pd.period_range(first,last,freq="M")]
    month_data=[]
    for month in months:
        payload=operations(request,store=store,period_type="month",period_value=month,compact=True)
        stores={str(x.get("store")):x for x in payload.get("stores",[]) if x.get("store")}
        routes={str(x.get("store")):x for x in payload.get("score_by_store",[]) if x.get("store")}
        rows=[]
        for name,row in stores.items():
            route=routes.get(name,{})
            acond=float(row.get("pct_acondicionado") or 0)
            ubicado=float(row.get("pct_ubicado") or 0)
            recorrido=float(route.get("recorridos_pct") or 0)
            rows.append({"store":name,"acondicionado":acond,"ubicado":ubicado,
                         "recorrido":recorrido,"acond_pieces":float(row.get("acondicionado") or 0),
                         "ubicado_pieces":float(row.get("ubicado") or 0),
                         "ingresos":float(row.get("ingresos") or 0),
                         "ingresos_pieces":sum(max(0.0,float(row.get(k) or 0)) for k in ("dev_pzs","muertos","cajas","probador")),
                         "recorridos_pieces":float(row.get("recorridos") or 0),
                         "recorridos_goal":(float(payload.get("metrics",{}).get("meta_recorridos") or 0) / max(1,len(payload.get("stores") or [])))})
        # Conservar el payload compacto del mes para que el frontend pueda
        # dibujar la tabla completa del Resumen por tiendas, no sólo tres KPI.
        month_data.append({"month":month,"rows":rows,"report":{
            "stores":payload.get("stores",[]),
            "metrics":payload.get("metrics",{}),
            "productivity":payload.get("productivity",[]),
            "available_dates":payload.get("available_dates",[]),
            "score_by_store":payload.get("score_by_store",[]),
            "goals":payload.get("goals",{}),
            "project_stores":payload.get("project_stores",[]),
            "project_store_launches":payload.get("project_store_launches",[]),
        }})
    names=sorted({r["store"] for item in month_data for r in item["rows"]},key=str.casefold)
    matrix=[]
    for name in names:
        by_month={}
        totals={"ingresos":0.0,"ingresos_pieces":0.0,"acond_pieces":0.0,"ubicado_pieces":0.0,"recorridos_pieces":0.0,"recorridos_goal":0.0}
        for item in month_data:
            row=next((x for x in item["rows"] if x["store"]==name),None)
            if row:
                by_month[item["month"]]=row
                for key in totals: totals[key]+=row[key]
        acond=totals["acond_pieces"]/totals["ingresos"]*100 if totals["ingresos"] else 0.0
        ubicado=totals["ubicado_pieces"]/totals["acond_pieces"]*100 if totals["acond_pieces"] else 0.0
        recorrido=(totals["recorridos_pieces"]/totals["recorridos_goal"]*100) if totals["recorridos_goal"] else 0.0
        score=(min(100,max(0,acond))+min(100,max(0,ubicado))+min(100,max(0,recorrido)))/3
        matrix.append({"store":name,"months":by_month,"total_acondicionado":acond,
                       "total_ubicado":ubicado,"total_recorrido":recorrido,"score":score,
                       **totals})
    matrix.sort(key=lambda x:(-(x["acond_pieces"]+x["ubicado_pieces"]),x["store"].casefold()))
    for i,row in enumerate(matrix,1): row["rank"]=i
    return {"months":months,"stores":matrix,"month_data":month_data,"store":store}


@app.get("/api/operations/monthly-period")
def operations_monthly_period(request: Request, start_month: str, end_month: str, store: str="Compañía"):
    require_user(request)
    return _operations_month_range_payload(request,start_month,end_month,store)


@app.post("/api/operations/monthly-period.pdf")
async def download_operations_monthly_period_pdf(request: Request):
    require_user(request)
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import KeepTogether
    from xml.sax.saxutils import escape

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "No se recibieron los datos del reporte.")
    month_items = payload.get("months") if isinstance(payload, dict) else None
    weekly = isinstance(payload, dict) and payload.get("period_type") == "week"
    if not isinstance(month_items, list) or not month_items:
        raise HTTPException(422, "Primero consulta un periodo mensual.")
    if len(month_items) > 36:
        raise HTTPException(422, "El reporte admite hasta 36 meses.")
    output = BytesIO()
    page_size = landscape(A4)
    doc = SimpleDocTemplate(output, pagesize=page_size, rightMargin=14, leftMargin=14,
                            topMargin=18, bottomMargin=18, title="Resumen semanal por tiendas" if weekly else "Resumen mensual por tiendas")
    styles = getSampleStyleSheet()
    title_style = styles["Heading2"]
    title_style.fontName = "Helvetica-Bold"
    title_style.fontSize = 12
    title_style.leading = 14
    title_style.alignment = 1
    title_style.spaceBefore = 0
    title_style.spaceAfter = 0
    title_style.textColor = colors.HexColor("#173B73")
    small = styles["BodyText"].clone("MonthlyBody")
    small.alignment = 1
    small.fontName = "Helvetica"
    small.fontSize = 8
    small.leading = 9.5
    small.textColor = colors.HexColor("#173B70")
    total_style = small.clone("MonthlyTotal")
    total_style.fontName = "Helvetica-Bold"
    total_style.textColor = colors.HexColor("#123B73")
    head_style = styles["BodyText"].clone("MonthlyHeader")
    head_style.alignment = 1
    head_style.fontName = "Helvetica-Bold"
    head_style.fontSize = 7.4
    head_style.leading = 8.5
    head_style.textColor = colors.white
    income_head = head_style.clone("MonthlyIncomeHeader")
    income_head.textColor = colors.HexColor("#173B70")
    note_style = small.clone("MonthlyNote")
    note_style.fontSize = 7
    note_style.leading = 8.5
    note_style.alignment = 0
    note_style.textColor = colors.HexColor("#536B85")

    def number(value):
        if value is None:
            return "—"
        try:
            return f"{math.floor(float(value) + 0.5):,}"
        except (TypeError, ValueError, OverflowError):
            return "—"

    def pct_text(percentage, good=80, medium=60):
        try:
            v = float(percentage)
            tone = "#007348" if v >= good else ("#925700" if v >= medium else "#B9192D")
            return f'<font color="{tone}"><b>{v:.1f}%</b></font>'
        except (TypeError, ValueError):
            return '<font color="#617082">—</font>'

    # La plantilla requerida es un dato de cálculo, nunca una columna del PDF.
    def additional_value(row, legacy_additional=False):
        if "additionalCollaborators" in row:
            return row["additionalCollaborators"]
        if legacy_additional:
            return row.get("requiredCollaborators")
        required, collaborators = row.get("requiredCollaborators"), row.get("collaborators")
        if isinstance(required, (int, float)) and isinstance(collaborators, (int, float)):
            return required - collaborators
        return None

    def report_line(row, rank, style, legacy_additional=False):
        additional = additional_value(row, legacy_additional)
        additional_text = number(additional)
        if isinstance(additional, (int, float)) and additional > 0:
            additional_text = f'<font color="#007348"><b>+{additional_text}</b></font>'
        cells = [
            rank, f'<b>{escape(str(row.get("store") or ""))}</b>', pct_text(row.get("score")),
            number(row.get("collaborators")), additional_text,
            f'<b>{number(row.get("ingresosPieces"))}</b>',
            number(row.get("pendingUbicar")), number(row.get("average")),
            pct_text(row.get("productivityPct"), 100, 80),
        ]
        for key in ("acond", "ubicado", "recorridos"):
            cells.append(f'{number(row.get(key + "Pieces"))} · {pct_text(row.get(key))}')
        cells.append(escape(str(row.get("staffingDiagnosis") or "—")))
        return [Paragraph(cell, style) for cell in cells]

    headers = ["#", "Tienda", "Score %", "Colabs.<br/>con<br/>productividad",
               "Colabs.<br/>adicionales", "Total ingresado<br/>(pzas.)",
               "Pendiente<br/>por ubicar", "Pzas. prom.<br/>x<br/>Colaborador",
               "Productividad<br/>vs. meta (%)", "Acondicionado<br/>(pzas. · %)",
               "Ubicado<br/>(pzas. · %)", "Recorridos<br/>(núm. · %)", "Diagnóstico<br/>plantilla"]
    usable = page_size[0] - doc.leftMargin - doc.rightMargin - 24
    widths_ratio = [3, 10, 6, 8, 7, 7, 7, 7, 8, 11, 11, 10, 9]
    widths = [usable * x / sum(widths_ratio) for x in widths_ratio]
    month_names = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
                   "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre")
    story = []
    for index, item in enumerate(month_items):
        month_key = str(item.get("month") or "Mes sin nombre")
        year, sep, month_number = month_key.partition("-")
        if (sep and len(year) == 4 and year.isdigit() and len(month_number) == 2
                and month_number.isdigit() and 1 <= int(month_number) <= 12):
            month_key = f"{month_names[int(month_number) - 1]} {year[-2:]}"
        month = escape(month_key)
        rows = item.get("rows") if isinstance(item, dict) else []
        # Las versiones anteriores pueden enviar la brecha bajo un nombre antiguo.
        # La estructura visible es siempre idéntica, aun con una pestaña en caché.
        legacy_additional = "staffingThreshold" in item and item.get("staffingColumns") != 2
        month_headers = headers
        table_data = [[Paragraph(hd, income_head if i == 5 else head_style)
                       for i, hd in enumerate(month_headers)]]
        for rank, row in enumerate(rows or [], 1):
            table_data.append(report_line(row, str(rank), small, legacy_additional))
        total = item.get("total")
        has_total = bool(rows) and isinstance(total, dict)
        if has_total:
            total = dict(total)
            gaps = [additional_value(row, legacy_additional) for row in rows]
            total["additionalCollaborators"] = (sum(max(0, gap) for gap in gaps)
                if all(isinstance(gap, (int, float)) for gap in gaps) else None)
            table_data.append(report_line(total, "", total_style, legacy_additional))
        if not rows:
            table_data.append([Paragraph("Sin información disponible para esta semana." if weekly else "Sin tiendas disponibles para este mes.", small)] + [""] * (len(month_headers)-1))
        table = Table(table_data, colWidths=widths, repeatRows=1, splitByRow=0, hAlign="CENTER")
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#154A7F")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EEF4FB")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D7E0EA")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        if has_total:
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#DFEDFC")),
                ("LINEABOVE", (0, -1), (-1, -1), 1.1, colors.HexColor("#154A7F")),
                ("TOPPADDING", (0, -1), (-1, -1), 5),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 5),
            ]))
        # Mantener la paleta de la pantalla, después del estilo de totales.
        palette = []
        for col in range(len(month_headers)):
            tone = "#154A7F" if col % 2 == 0 else "#607890"
            if col == 5:
                tone = "#F4D35E"
            palette.append(("BACKGROUND", (col, 0), (col, 0), colors.HexColor(tone)))
        if rows:
            palette.append(("BACKGROUND", (5, 1), (5, -1), colors.HexColor("#FFF1B8")))
            if has_total:
                palette.append(("BACKGROUND", (5, -1), (5, -1), colors.HexColor("#F4D35E")))
        table.setStyle(TableStyle(palette))
        if not rows:
            table.setStyle(TableStyle([("SPAN", (0, 1), (-1, 1))]))
        income_total = total.get("ingresosPieces") if has_total else None
        income_title = f" · Total ingresado: {number(income_total)} pzas." if income_total is not None else ""
        heading = Paragraph(f"Resumen por tiendas · {month}{income_title}", title_style)
        # Medir y paginar cada bloque completo según el espacio restante.
        block = ([Spacer(1, 9)] if index else []) + [heading, Spacer(1, 5), table]
        if (has_total or weekly) and item.get("note"):
            block.extend([Spacer(1, 6), Paragraph(escape(str(item["note"])[:500]), note_style)])
        story.append(KeepTogether(block))
    doc.build(story)
    filename = f"Resumen_tiendas_{month_items[0].get('month','inicio')}_a_{month_items[-1].get('month','fin')}.pdf"
    if weekly:
        filename = "Resumen_semanal_por_tiendas.pdf"
    return Response(content=output.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/operations/annual-period.pdf")
def download_operations_annual_period_pdf(request: Request, start_month: str, end_month: str, store: str="Compañía"):
    require_user(request)
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.pdfbase.pdfmetrics import stringWidth
    payload = _operations_month_range_payload(request, start_month, end_month, store)
    months, rows = payload["months"], payload["stores"]
    output = BytesIO()
    # Una sola hoja horizontal. A3 como mínimo; ampliar el ancho si el
    # número de meses o el tamaño de las cifras lo requieren.
    base_width, base_height = landscape(A3)
    styles = getSampleStyleSheet()
    title = styles["Heading2"].clone("AnnualTitle")
    title.fontName = "Helvetica-Bold"
    title.fontSize = 14
    title.leading = 17
    title.textColor = colors.HexColor("#173B73")
    title.alignment = 1
    month_names = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
                   "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre")
    def month_label(m):
        return f"{month_names[int(m[5:7])-1]} {m[2:4]}"
    def count(v):
        return "—" if v is None else f"{math.floor(float(v)+0.5):,}"
    def percent(v):
        return "—" if v is None else f"{float(v):.1f}%"
    keys = ("ingresos_pieces", "acond_pieces", "ubicado_pieces", "recorridos_pieces")
    labels = ("Ingresos\n(pzas.)", "Acond.\n(pzas.)", "Ubicado\n(pzas.)", "Recorr.\n(#)")
    navy, slate = colors.HexColor("#154A7F"), colors.HexColor("#607890")
    yellow, pale = colors.HexColor("#F4D35E"), colors.HexColor("#FFF1B8")
    ink = colors.HexColor("#173B70")
    values = [count(row.get(key)) for row in rows for key in keys]
    values.extend(count(item.get(key)) for row in rows for item in row["months"].values() for key in keys)
    metric_min = max([38.0] + [stringWidth(v, "Helvetica-Bold", 8) + 8 for v in values])
    store_width = max([105.0] + [stringWidth(str(row["store"]), "Helvetica-Bold", 8) + 12 for row in rows])
    required_width = 24 + store_width + 48 + 4 * (len(months)+1) * metric_min + 52
    # Altura suficiente para todas las tiendas, los dos encabezados y la nota.
    page_size = (max(base_width, required_width), max(base_height, 180 + 20 * max(1, len(rows))))
    doc = SimpleDocTemplate(output, pagesize=page_size, leftMargin=20, rightMargin=20,
                            topMargin=22, bottomMargin=22, title="Reporte anual por periodo")
    story = []
    for offset, block in [(0, months)]:
        story.append(Paragraph(f"Reporte anual por periodo · {month_label(months[0])} a {month_label(months[-1])}", title))
        story.append(Paragraph("Todos los meses consultados · Totales del periodo completo", styles["Normal"]))
        story.append(Spacer(1, 8))
        top = ["#", "Tienda"]
        sub = ["", ""]
        for month in block:
            top.extend([month_label(month), "", "", ""])
            sub.extend(labels)
        top.extend(["Totales", "", "", "", "Score %"])
        sub.extend([*labels, ""])
        data = [top, sub]
        for row in rows:
            cells = [str(row["rank"]), str(row["store"])]
            for month in block:
                item = row["months"].get(month, {})
                cells.extend(count(item.get(key)) for key in keys)
            cells.extend(count(row.get(key)) for key in keys)
            cells.append(percent(row.get("score")))
            data.append(cells)
        if not rows:
            data.append(["", "Sin tiendas"] + [""]*(len(top)-2))
        usable = page_size[0] - doc.leftMargin - doc.rightMargin - 12
        metric_width = max(metric_min, min(68, (usable-24-store_width-48)/(4*(len(block)+1))))
        widths = [24,store_width]+[metric_width]*(4*(len(block)+1))+[48]
        table = Table(data, colWidths=widths, repeatRows=2, hAlign="CENTER")
        cmds = [
            ("BACKGROUND",(0,0),(-1,1),navy), ("TEXTCOLOR",(0,0),(-1,1),colors.white),
            ("FONTNAME",(0,0),(-1,1),"Helvetica-Bold"), ("FONTNAME",(0,2),(-1,-1),"Helvetica"),
            ("FONTSIZE",(0,0),(-1,-1),8), ("LEADING",(0,0),(-1,-1),10),
            ("ALIGN",(0,0),(-1,-1),"CENTER"), ("VALIGN",(0,0),(-1,-1),"MIDDLE"),
            ("TOPPADDING",(0,0),(-1,-1),5), ("BOTTOMPADDING",(0,0),(-1,-1),5),
            ("LEFTPADDING",(0,0),(-1,-1),2), ("RIGHTPADDING",(0,0),(-1,-1),2),
            ("ROWBACKGROUNDS",(0,2),(-1,-1),[colors.white,colors.HexColor("#EEF4FB")]),
            ("TEXTCOLOR",(0,2),(-1,-1),ink),
            ("LINEBELOW",(0,1),(-1,1),0.8,navy),
            ("GRID",(0,2),(-1,-1),0.2,colors.HexColor("#D7E0EA")),
            ("SPAN",(0,0),(0,1)), ("SPAN",(1,0),(1,1)), ("SPAN",(-1,0),(-1,1)),
            ("BACKGROUND",(1,2),(1,-1),colors.HexColor("#EDF4FB")),
            ("FONTNAME",(1,2),(1,-1),"Helvetica-Bold"), ("ALIGN",(1,2),(1,-1),"LEFT"),
            ("LINEAFTER",(1,0),(1,1),1.2,colors.HexColor("#DCE8F5")),
            ("LINEAFTER",(1,2),(1,-1),1.0,colors.HexColor("#7890A8")),
        ]
        for i in range(len(block)+1):
            col = 2 + 4*i
            is_total = i == len(block)
            tone = navy if is_total or (offset+i)%2==0 else slate
            cmds.extend([
                ("SPAN",(col,0),(col+3,0)), ("BACKGROUND",(col,0),(col+3,1),tone),
                ("BACKGROUND",(col,1),(col,1),yellow), ("TEXTCOLOR",(col,1),(col,1),ink),
                ("LINEAFTER",(col+3,0),(col+3,1),1.2,colors.HexColor("#DCE8F5")),
                ("LINEAFTER",(col+3,2),(col+3,-1),1.0,colors.HexColor("#7890A8")),
            ])
            if is_total:
                cmds.extend([("BACKGROUND",(col,2),(-1,-1),colors.HexColor("#F0F5FB")),
                             ("FONTNAME",(col,2),(-1,-1),"Helvetica-Bold")])
            cmds.extend([("BACKGROUND",(col,2),(col,-1),pale),
                         ("FONTNAME",(col,2),(col,-1),"Helvetica-Bold")])
        table.setStyle(TableStyle(cmds))
        story.append(table)
        story.append(Spacer(1,8))
        story.append(Paragraph("Ingresos = DEV + Muertos + Cajas + Probador. Ranking por piezas acondicionadas + ubicadas; — indica mes sin registro en la tienda.", styles["Normal"]))
    doc.build(story)
    filename = f"Reporte_anual_Cambios_Muertos_{months[0]}_a_{months[-1]}.pdf"
    return Response(content=output.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition":f'attachment; filename="{filename}"'})


@app.get("/api/operations/monthly-period.csv")
def download_operations_monthly_period(request: Request, start_month: str, end_month: str, store: str="Compañía"):
    require_user(request)
    payload=_operations_month_range_payload(request,start_month,end_month,store)
    months=payload["months"]
    header=["Ranking","Tienda"]
    for month in months:
        header.extend([f"{month} Ingresos pzas.",f"{month} Acondicionado pzas.",f"{month} Ubicado pzas.",f"{month} Recorridos #"])
    header.extend(["Total Ingresos pzas.","Total Acondicionado pzas.","Total Ubicado pzas.","Total Recorridos #","Score %"])
    lines=[",".join('"'+str(x).replace('"','""')+'"' for x in header)]
    for row in payload["stores"]:
        cells=[row["rank"],row["store"]]
        for month in months:
            item=row["months"].get(month,{})
            cells.extend([item.get("ingresos_pieces",""),item.get("acond_pieces",""),item.get("ubicado_pieces",""),item.get("recorridos_pieces","")])
        cells.extend([row["ingresos_pieces"],row["acond_pieces"],row["ubicado_pieces"],row["recorridos_pieces"],row["score"]])
        lines.append(",".join('"'+str(x).replace('"','""')+'"' for x in cells))
    body="\ufeff"+"\n".join(lines)
    filename=f"Reporte_anual_Cambios_Muertos_{months[0]}_{months[-1]}.csv"
    return Response(content=body,media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":f'attachment; filename="{filename}"'})



def _operations_export_sections(data: dict):
    """Exportar el mismo alcance autorizado que presentan las tablas web.

    Todas las tiendas activas participan en Cambios y Muertos, sin la antigua
    selección Proyecto. No altera el filtro individual ni los permisos del API.
    """
    stores=[dict(row) for row in (data.get("stores") or []) if isinstance(row,dict)]
    recovery=[dict(row) for row in (data.get("recovery_by_store") or []) if isinstance(row,dict)]
    return stores,recovery


def _report_export_payload(data: dict, report: str):
    metrics=data.get("metrics",{})
    stores,recovery=_operations_export_sections(data)
    productivity=data.get("productivity",[])

    avg_ticket=(float(metrics.get("return_value") or 0)/float(metrics.get("dev_pzs") or 0)) if float(metrics.get("dev_pzs") or 0) else 0.0
    summary=[
        ("Reporte", report),
        ("Periodo", data.get("period_value") or "Histórico"),
        ("Piezas ingresadas", metrics.get("ingresos",0)),
        ("Dev Pzs", metrics.get("dev_pzs",0)),
        ("Piezas recuperadas", metrics.get("converted_pieces",0)),
        ("Conversión %", metrics.get("conversion_pct",0)),
        ("Ticket promedio", avg_ticket),
        ("Valor devolución", metrics.get("return_value",0)),
        ("Venta recuperada estimada", metrics.get("recovered_value",0)),
        ("Recuperación %", metrics.get("recovery_pct",0)),
        ("Productividad %", metrics.get("productivity_pct",0)),
        ("Recorridos %", metrics.get("pct_recorridos",0)),
        ("Score Integral", metrics.get("score_integral",0)),
    ]
    return summary, stores, recovery, productivity


def _build_operations_pdf(data: dict, report: str, scope: str="Compañía") -> bytes:
    """PDF visual V40: replica jerarquía, colores, KPIs, tablas y gráficas del portal."""
    bio=BytesIO(); c=pdfcanvas.Canvas(bio,pagesize=landscape(letter))
    width,height=landscape(letter); M=26; BLUE="#173B73"; BLUE2="#246FE5"; PINK="#EC007C"; PURPLE="#7C3AED"; GREEN="#10B981"; ORANGE="#F59E0B"; BG="#F3F6FA"; LINE="#D7E0EA"; TXT="#102A56"
    y=height-M

    def safe(v):
        if v is None: return "—"
        if isinstance(v,float) and (math.isnan(v) or math.isinf(v)): return "—"
        return str(v)
    def n(v): return f"{float(v or 0):,.0f}"
    def pc(v): return f"{float(v or 0):.1f}%"
    def money(v): return f"${float(v or 0):,.0f}"
    def page_header(suffix=""):
        nonlocal y
        c.setFillColor(colors.HexColor(BG)); c.rect(0,0,width,height,fill=1,stroke=0)
        c.setFillColor(colors.HexColor(BLUE)); c.roundRect(M,height-92,width-2*M,62,12,fill=1,stroke=0)
        c.setFillColor(colors.white); c.setFont("Helvetica-Bold",18); c.drawString(M+18,height-58,"Cambios y Muertos")
        c.setFont("Helvetica",8.5); c.drawString(M+18,height-75,"Recuperación, conversión, recolección y seguimiento operativo")
        c.setFont("Helvetica-Bold",10); c.drawRightString(width-M-18,height-56,"Operaciones Ropa · Price Shoes")
        c.setFont("Helvetica",7.5); c.drawRightString(width-M-18,height-72,f"{report}{(' · '+suffix) if suffix else ''}")
        y=height-108
    def new_page(suffix=""):
        nonlocal y
        c.showPage(); page_header(suffix)
    def ensure(h):
        nonlocal y
        if y-h < 30: new_page()
    def section(title):
        nonlocal y
        ensure(24); c.setFillColor(colors.HexColor(TXT)); c.setFont("Helvetica-Bold",12); c.drawString(M,y,title); y-=18
    def kpis(items):
        nonlocal y
        cols=min(5,max(1,len(items))); gap=8; cardw=(width-2*M-gap*(cols-1))/cols; cardh=61
        rows=(len(items)+cols-1)//cols
        ensure(rows*(cardh+gap)+8)
        for idx,(label,value,sub,tone) in enumerate(items):
            r=idx//cols; col=idx%cols; x=M+col*(cardw+gap); yy=y-r*(cardh+gap)-cardh
            c.setFillColor(colors.white); c.setStrokeColor(colors.HexColor(LINE)); c.roundRect(x,yy,cardw,cardh,8,fill=1,stroke=1)
            c.setFillColor(colors.HexColor(tone)); c.roundRect(x,yy,4,cardh,2,fill=1,stroke=0)
            c.setFillColor(colors.HexColor("#5D6B82")); c.setFont("Helvetica-Bold",6.5); c.drawString(x+12,yy+44,label.upper()[:26])
            c.setFillColor(colors.HexColor(TXT)); c.setFont("Helvetica-Bold",16); c.drawString(x+12,yy+23,safe(value)[:18])
            c.setFillColor(colors.HexColor("#6B778C")); c.setFont("Helvetica",6.2); c.drawString(x+12,yy+9,safe(sub)[:38])
        y-=rows*(cardh+gap)+4
    def table(headers,rows,width_fracs=None,title=None,row_h=14,font=6.2,highlight_rows=None):
        nonlocal y
        highlighted=set(highlight_rows or [])
        if title: section(title)
        if not rows:
            ensure(26); c.setFillColor(colors.white); c.setStrokeColor(colors.HexColor(LINE)); c.roundRect(M,y-20,width-2*M,22,6,fill=1,stroke=1); c.setFillColor(colors.HexColor("#6B778C")); c.setFont("Helvetica",7); c.drawString(M+10,y-12,"Información no disponible"); y-=30; return
        if width_fracs is None: width_fracs=[1/len(headers)]*len(headers)
        total=width-2*M; xs=[M]
        acc=M
        for f in width_fracs[:-1]: acc+=total*f; xs.append(acc)
        def head():
            nonlocal y
            ensure(24); c.setFillColor(colors.HexColor(BLUE)); c.roundRect(M,y-14,total,18,4,fill=1,stroke=0); c.setFillColor(colors.white); c.setFont("Helvetica-Bold",font)
            for i,h in enumerate(headers): c.drawString(xs[i]+3,y-8,safe(h)[:25])
            y-=20
        head()
        for ridx,row in enumerate(rows):
            if y-row_h < 30: new_page(title or ""); head()
            is_highlighted=ridx in highlighted
            background=colors.HexColor("#DDEAFF") if is_highlighted else (colors.white if ridx%2==0 else colors.HexColor("#EEF4FB"))
            c.setFillColor(background); c.rect(M,y-row_h+2,total,row_h,fill=1,stroke=0)
            if is_highlighted:
                c.setFillColor(colors.HexColor(BLUE2)); c.rect(M,y-row_h+2,3,row_h,fill=1,stroke=0)
            for i,val in enumerate(row):
                emphasized=is_highlighted and i==1
                c.setFillColor(colors.HexColor(BLUE if emphasized else TXT))
                c.setFont("Helvetica-Bold" if emphasized else "Helvetica",font)
                c.drawString(xs[i]+3,y-8,safe(val)[:27])
            y-=row_h
        y-=7
    def horizontal_chart(title,rows,series):
        nonlocal y
        if not rows: return
        h=max(150,min(310,42+len(rows)*17)); ensure(h+24); section(title)
        x0=M+105; x1=width-M-18; maxv=max([float(r.get(key) or 0) for r in rows for key,_,_ in series]+[1]); chart_h=h-25
        for i,r in enumerate(rows):
            yy=y-8-i*17; c.setFillColor(colors.HexColor(TXT)); c.setFont("Helvetica",6.3); c.drawRightString(x0-7,yy,safe(r.get("store") or r.get("label") or r.get("date") or r.get("hour")))
            sh=6; base=yy-4
            for j,(key,color,label) in enumerate(series):
                v=float(r.get(key) or 0); bw=(x1-x0)*v/maxv
                c.setFillColor(colors.HexColor(color)); c.roundRect(x0,base-j*7,max(1,bw),5,2,fill=1,stroke=0)
                if bw>28: c.setFillColor(colors.white); c.setFont("Helvetica-Bold",5.5); c.drawRightString(x0+bw-2,base-j*7+1,n(v))
        ly=y+5
        xx=x0
        for _,color,label in series:
            c.setFillColor(colors.HexColor(color)); c.rect(xx,ly,8,5,fill=1,stroke=0); c.setFillColor(colors.HexColor(TXT)); c.setFont("Helvetica",6); c.drawString(xx+11,ly-1,label); xx+=95
        y-=h
    def mixed_chart(title,rows):
        nonlocal y
        if not rows: return
        # Gráfico compacto en los cortes semanal, mensual y anual: misma escala y ancho, menor altura.
        compact_period = str(data.get("period_type") or "").lower() in ("week", "weekly", "semana", "month", "monthly", "mes", "year", "yearly", "anio", "año", "annual", "anual")
        h = 180 if compact_period else 245
        ensure(h+24); section(title)
        vals=[float(r.get(k) or 0) for r in rows for k in ("recolectadas","acondicionado","ubicado")]; maxv=max(vals+[1]); x0=M+45; x1=width-M-15; base=y-h+38; top=y-18; plot_h=top-base; groupw=(x1-x0)/max(1,len(rows)); barw=min(12,groupw*.24)
        c.setStrokeColor(colors.HexColor(LINE));
        for q in range(5):
            gy=base+plot_h*q/4; c.line(x0,gy,x1,gy); c.setFillColor(colors.HexColor("#6B778C")); c.setFont("Helvetica",5.5); c.drawRightString(x0-5,gy-2,n(maxv*q/4))
        pts=[]
        for i,r in enumerate(rows):
            cx=x0+groupw*(i+.5); a=float(r.get("acondicionado") or 0); u=float(r.get("ubicado") or 0); inp=float(r.get("recolectadas") or 0)
            for v,off,col in ((a,-barw*.6,BLUE),(u,barw*.6,PINK)):
                bh=plot_h*v/maxv; c.setFillColor(colors.HexColor(col)); c.rect(cx+off-barw/2,base,barw,bh,fill=1,stroke=0); c.setFont("Helvetica-Bold",5.2); c.drawCentredString(cx+off,base+bh+3,n(v))
            py=base+plot_h*inp/maxv; pts.append((cx,py,inp)); c.setFillColor(colors.HexColor(BLUE2)); c.circle(cx,py,2.4,fill=1,stroke=0)
            c.setFillColor(colors.HexColor(TXT)); c.setFont("Helvetica",5.3); c.saveState(); c.translate(cx-2,base-8); c.rotate(35); c.drawString(0,0,safe(r.get("store"))[:13]); c.restoreState()
        if len(pts)>1:
            c.setStrokeColor(colors.HexColor(BLUE2)); c.setLineWidth(1.4)
            for a,b in zip(pts,pts[1:]): c.line(a[0],a[1],b[0],b[1])
        for cx,py,v in pts:
            c.setFillColor(colors.HexColor(BLUE2)); c.setFont("Helvetica-Bold",5.2); c.drawCentredString(cx,py+5,n(v))
        # legend
        lx=x0; c.setFont("Helvetica",6); c.setFillColor(colors.HexColor(BLUE)); c.rect(lx,y-3,8,6,fill=1,stroke=0); c.setFillColor(colors.HexColor(TXT)); c.drawString(lx+11,y-2,"Acondicionado")
        lx+=100; c.setFillColor(colors.HexColor(PINK)); c.rect(lx,y-3,8,6,fill=1,stroke=0); c.setFillColor(colors.HexColor(TXT)); c.drawString(lx+11,y-2,"Ubicado")
        lx+=70; c.setStrokeColor(colors.HexColor(BLUE2)); c.line(lx,y,lx+10,y); c.setFillColor(colors.HexColor(BLUE2)); c.circle(lx+5,y,2,fill=1,stroke=0); c.setFillColor(colors.HexColor(TXT)); c.drawString(lx+14,y-2,"Ingresos")
        y-=h

    page_header()
    mt=data.get("metrics",{}); stores,rec=_operations_export_sections(data); prod=data.get("productivity",[])
    period=data.get("period_value") or "Histórico"
    c.setFillColor(colors.HexColor("#6B778C")); c.setFont("Helvetica",7.2); c.drawString(M,y,f"Periodo: {period}   ·   Alcance: {scope}"); y-=14

    base_kpis=[
        ("Piezas recolectadas",n(mt.get("ingresos")),"Muertos + Cajas + Probador",BLUE2),
        ("Acondicionado",n(mt.get("acondicionado")),pc(mt.get("pct_acondicionado")),PURPLE),
        ("Ubicado",n(mt.get("ubicado")),pc(mt.get("pct_ubicado")),PINK),
        ("Conversión",pc(mt.get("conversion_pct")),f"{n(mt.get('converted_pieces'))} piezas",GREEN),
        ("Recorridos",n(mt.get("recorridos")),pc(mt.get("pct_recorridos")),ORANGE),
    ]
    if "Productividad" in report:
        base_kpis=[("Piezas procesadas",n(mt.get("productividad_piezas")),"Actividades productivas",BLUE2),("Productividad",n(mt.get("productivity_daily")),"Piezas / colaborador-día",ORANGE),("Cumplimiento",pc(mt.get("productivity_pct")),"Meta diaria configurada",GREEN)]
    elif "Recorridos" in report:
        base_kpis=[("Meta consolidada",n(mt.get("meta_recorridos")),"Meta proporcional al periodo",BLUE2),("Realizados",n(mt.get("recorridos")),"Columna RECORRIDOS del Excel",PURPLE),("Cumplimiento",pc(mt.get("pct_recorridos")),"Realizados / meta",GREEN),("Faltante",n(mt.get("faltante_recorridos")),"Meta - realizados",PINK)]
    kpis(base_kpis)

    ordered_rec=sorted(rec,key=lambda r:(-float(r.get("conversion_pct") or 0),str(r.get("store") or "")))
    ordered_stores=sorted(stores,key=lambda r:(-next((float(x.get("conversion_pct") or 0) for x in ordered_rec if x.get("store")==r.get("store")),0),str(r.get("store") or "")))
    if "Productividad" in report:
        top=prod[:3]; opp=sorted(prod,key=lambda x:(x.get("pct") or 0))[:3]
        horizontal_chart("Top 3 por cumplimiento",[{"label":x.get("name"),"pct":x.get("pct")} for x in top],[("pct",BLUE2,"Cumplimiento %")])
        rows=[[i+1,x.get("name"),x.get("store"),n(x.get("pieces")),n(x.get("days")),n(x.get("daily")),pc(x.get("pct")),n(x.get("missing"))] for i,x in enumerate(prod[:60])]
        table(["#","Colaborador","Tienda","Piezas","Días","Prod. diaria","Cumpl.","Faltante"],rows,[.05,.20,.14,.11,.07,.12,.12,.13],"Ranking completo")
    elif "Recorridos" in report:
        daily=data.get("daily_peaks",[])
        horizontal_chart("Recorridos por día",[{"label":r.get("date"),"recorridos":r.get("recorridos")} for r in daily],[("recorridos",BLUE2,"Recorridos")])
        horizontal_chart("Recolecciones por día",daily,[("muertos",PINK,"Muertos"),("cajas",PURPLE,"Cajas"),("probador",ORANGE,"Probador")])
        hourly=[dict(r,label=f"{int(r.get('hour') or 0):02d}:00") for r in data.get("hourly_peaks",[]) if float(r.get("recolectadas") or 0)>0]
        horizontal_chart("Recolecciones por hora",hourly,[("muertos",PINK,"Muertos"),("cajas",PURPLE,"Cajas"),("probador",ORANGE,"Probador")])
    else:
        rec_rows=[[i,f"{r.get('store')} (Proyecto)" if r.get("is_project") else r.get("store"),n(r.get("dev_pzs")),n(r.get("converted_pieces")),pc(r.get("conversion_pct")),money(r.get("return_value")),money(r.get("recovered_value")),pc(r.get("recovery_pct"))] for i,r in enumerate(ordered_rec,1)]
        project_recovery_rows=[i for i,r in enumerate(ordered_rec) if r.get("is_project")]
        table(["#","Tienda","Dev","Recup.","Conv.","Valor Dev.","Recup. $","Recup. %"],rec_rows,[.05,.16,.09,.09,.09,.15,.15,.12],"Recuperación por tienda · todas las tiendas",highlight_rows=project_recovery_rows)
        horizontal_chart("Devolución y recuperación",ordered_rec,[("dev_pzs",BLUE,"Dev Pzs"),("converted_pieces",PINK,"Recup. Pzs")])
        op_rows=[[i,r.get("store"),n(r.get("muertos")),n(r.get("probador")),n(r.get("cajas")),n(r.get("recolectadas")),n(r.get("recorridos")),n(r.get("acondicionado")),n(r.get("ubicado")),n(r.get("pendiente_acondicionar")),n(r.get("pendiente_ubicar"))] for i,r in enumerate(ordered_stores,1)]
        table(["#","Tienda","Muertos","Probador","Cajas","Ingresos","Rec.","Acond.","Ubicado","Pend.Acond","Pend.Ubicar"],op_rows,[.04,.14,.08,.08,.07,.09,.07,.09,.09,.11,.11],"Detalle operativo · tiendas del proyecto")
        mixed_chart(f"Ingreso vs Acondicionado vs Ubicado · {period}",ordered_stores)

    c.save(); data_pdf=bio.getvalue()
    if not data_pdf.startswith(b"%PDF"):
        raise RuntimeError("El generador no produjo un PDF válido")
    return data_pdf

@app.get("/api/export/operations")
def export_operations(
    request: Request,
    format: str="xlsx",
    report: str="Reporte",
    store: str="Compañía",
    period_type: str="all",
    period_value: str="",
    area: str="",
    activity: str="",
    start_date: str="",
    end_date: str="",
    project_only: bool=False,
):
    require_user(request)
    data=operations(request,store=store,period_type=period_type,period_value=period_value,area=area,activity=activity,start_date=start_date,end_date=end_date,compact=True,project_only=project_only)
    summary,stores,recovery,productivity=_report_export_payload(data,report)
    safe=re.sub(r"[^A-Za-z0-9_-]+","_",report).strip("_").lower() or "reporte"

    if format.lower()=="xlsx":
        bio=io.BytesIO()
        with pd.ExcelWriter(bio,engine="openpyxl") as writer:
            pd.DataFrame(summary,columns=["Indicador","Valor"]).to_excel(writer,sheet_name="Resumen",index=False)
            pd.DataFrame(stores).to_excel(writer,sheet_name="Detalle Operativo",index=False)
            pd.DataFrame(recovery).to_excel(writer,sheet_name="Conversion Recuperacion",index=False)
            pd.DataFrame(productivity).to_excel(writer,sheet_name="Productividad",index=False)
        bio.seek(0)
        headers={"Content-Disposition":f'attachment; filename="{safe}.xlsx"'}
        return Response(content=bio.getvalue(),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",headers=headers)

    if format.lower()=="pdf":
        try:
            pdf_bytes=_build_operations_pdf(data,report,scope=store)
            return Response(content=pdf_bytes,media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="{safe}.pdf"'})
        except Exception as exc:
            raise HTTPException(500,f"No fue posible generar PDF: {type(exc).__name__}: {exc}")

    raise HTTPException(400,"Formato no soportado")

@app.get("/api/goals")
def goals_get(request: Request):
    u=require_user(request)
    return {
        "values":get_goals(),
        "labels":GOAL_LABELS,
        "history":get_goal_history(100),
        "editable":u["role"] in ("superadmin","admin"),
    }

@app.post("/api/goals")
async def goals_save(request: Request):
    u=require_user(request,("superadmin","admin"))
    body=await request.json()
    values=body.get("values") if isinstance(body,dict) else None
    if not isinstance(values,dict):
        raise HTTPException(400,"Formato de metas inválido")
    changed=update_goals(values,u["username"])
    return {
        "ok":True,
        "changed":changed,
        "values":get_goals(),
        "history":get_goal_history(100),
    }



@app.get("/api/stores")
def stores_get(request: Request, include_inactive: bool=False):
    u=require_user(request)
    rows=get_project_stores(active_only=not include_inactive)
    if u["role"] not in ("superadmin","admin"):
        rows=[r for r in rows if r["active"]]
    return {
        "stores":rows,
        "history":get_store_history(200) if u["role"] in ("superadmin","admin") else [],
        "editable":u["role"] in ("superadmin","admin"),
    }

@app.post("/api/stores")
async def stores_create(request: Request):
    u=require_user(request,("superadmin","admin"))
    body=await request.json()
    name=" ".join(str(body.get("name") or "").split()).strip()
    if len(name)<2:
        raise HTTPException(400,"Escribe un nombre de tienda válido")
    if _store_name_exists(name):
        raise HTTPException(409,"La tienda ya existe")
    now=datetime.now().isoformat(timespec="seconds")
    with db() as con:
        cur=con.execute(
            "INSERT INTO stores(name,active,project,created_at,updated_at,updated_by) VALUES(?,?,?,?,?,?)",
            (name,1,0,now,now,u["username"])
        )
        sid=cur.lastrowid
    save_store_change(u["username"],sid,"create","",name,None,1,None,0)
    return {"ok":True,"message":"Tienda agregada correctamente","store_id":sid}


@app.post("/api/stores/batch")
async def stores_batch_update(request: Request):
    """Guarda Activa / Proyecto de varias tiendas en una sola transacción estable."""
    u=require_user(request,("superadmin","admin"))
    body=await request.json()
    items=body.get("items") or []
    if not isinstance(items,list) or not items:
        raise HTTPException(400,"No hay cambios de tiendas para guardar")

    now=datetime.now().isoformat(timespec="seconds")
    changed=0
    with db() as con:
        for item in items:
            try:
                store_id=int(item.get("id"))
            except Exception:
                continue
            old=con.execute("SELECT * FROM stores WHERE id=?",(store_id,)).fetchone()
            if not old:
                continue
            active=1 if bool(item.get("active",bool(old["active"]))) else 0
            project=1 if bool(item.get("project",bool(old["project"]))) else 0
            # Una tienda marcada como Proyecto debe permanecer activa para
            # poder aparecer y resaltarse en los reportes.
            if project:
                active=1
            if int(active)==int(old["active"]) and int(project)==int(old["project"]):
                continue

            con.execute(
                "UPDATE stores SET active=?,project=?,updated_at=?,updated_by=? WHERE id=?",
                (active,project,now,u["username"],store_id)
            )
            # Guardar historial dentro de la MISMA conexión.
            con.execute(
                """INSERT INTO store_history(
                    store_id,action,old_name,new_name,old_active,new_active,
                    old_project,new_project,changed_at,changed_by
                ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    store_id,"update",old["name"],old["name"],
                    int(old["active"]),int(active),
                    int(old["project"]),int(project),
                    now,u["username"]
                )
            )
            changed+=1

    _OPS_RESPONSE_CACHE.clear()
    return {
        "ok":True,
        "message":"Selección Activa / Proyecto guardada correctamente",
        "changed":changed,
        "project_stores":project_store_names(True)
    }


@app.put("/api/stores/{store_id}")
async def stores_update(store_id: int, request: Request):
    u=require_user(request,("superadmin","admin"))
    body=await request.json()
    with db() as con:
        old=con.execute("SELECT * FROM stores WHERE id=?",(store_id,)).fetchone()
    if not old:
        raise HTTPException(404,"Tienda no encontrada")
    name=" ".join(str(body.get("name",old["name"]) or "").split()).strip()
    active=1 if bool(body.get("active",bool(old["active"]))) else 0
    project=1 if bool(body.get("project",bool(old["project"]))) else 0
    if project:
        active=1
    if len(name)<2:
        raise HTTPException(400,"Escribe un nombre de tienda válido")
    if _store_name_exists(name,store_id):
        raise HTTPException(409,"Ya existe otra tienda con ese nombre")
    now=datetime.now().isoformat(timespec="seconds")
    with db() as con:
        con.execute(
            "UPDATE stores SET name=?,active=?,project=?,updated_at=?,updated_by=? WHERE id=?",
            (name,active,project,now,u["username"],store_id)
        )
        if name!=old["name"]:
            con.execute("UPDATE users SET store=? WHERE store=?",(name,old["name"]))
    if name!=old["name"] or int(active)!=int(old["active"]) or int(project)!=int(old["project"]):
        save_store_change(
            u["username"],store_id,"update",old["name"],name,int(old["active"]),int(active),int(old["project"]),int(project)
        )
    return {"ok":True,"message":"Tienda actualizada correctamente"}


@app.get("/api/share-info")
def share_info(request: Request):
    require_user(request,("superadmin","admin"))
    public_url=os.environ.get("OPERACIONES_ROPA_PUBLIC_URL","").strip()
    render_host=os.environ.get("RENDER_EXTERNAL_HOSTNAME","").strip()
    forwarded_host=str(request.headers.get("x-forwarded-host") or "").strip()
    forwarded_proto=str(request.headers.get("x-forwarded-proto") or "").strip()
    local_url=str(request.base_url).rstrip("/")
    if not public_url and render_host:
        public_url=f"https://{render_host}"
    elif not public_url and forwarded_host and forwarded_proto=="https":
        public_url=f"https://{forwarded_host}"
    parsed=urlparse(local_url)
    port=parsed.port or (443 if parsed.scheme=="https" else 80)
    try:
        sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8",80))
        lan_ip=sock.getsockname()[0]
        sock.close()
    except Exception:
        try:
            lan_ip=socket.gethostbyname(socket.gethostname())
        except Exception:
            lan_ip=""
    lan_url=f"http://{lan_ip}:{port}" if lan_ip else ""
    data=load_ops()
    best_url=public_url or lan_url or local_url
    return {
        "public_url":public_url,"local_url":local_url,"lan_url":lan_url,"best_url":best_url,
        "source_file":data.get("source_file",""),"updated_at":data.get("uploaded_at",""),
        "note":"La URL pública sólo existe cuando OPERACIONES_ROPA_PUBLIC_URL está configurada en el hosting."
    }

@app.get("/api/files")
def files_state(request: Request):
    require_user(request); return load_manifest()

@app.post("/api/upload/pdfs")
async def upload_pdfs(request: Request, files: List[UploadFile]=File(...), week: str=Form("")):
    require_user(request,("superadmin","admin")); results=[]
    for f in files:
        filename = f.filename or "reporte.pdf"
        data = await f.read()
        if not filename.lower().endswith(".pdf") or not data.startswith(b"%PDF"):
            results.append({"file": filename, "ok": False, "error": "Archivo PDF inválido"})
            continue
        adapter=UploadAdapter(data,filename); provisional_week=week or "pendiente"
        entry=save_pdf_upload(adapter,provisional_week); path=resolve_entry_path(entry)
        try:
            snap=extract_pdf_snapshot(path); final_week=snap.get("week") or week or provisional_week
            if week and week!=final_week: snap["week"]=week; final_week=week
            save_snapshot(entry["id"],snap); update_entry("pdfs",entry["id"],status=snap.get("status","Procesado"),
                store=snap.get("store",""),week=final_week,report_date=snap.get("report_date",""),pages=snap.get("pages",0),
                records=snap.get("models",0),parser_version=snap.get("parser_version",0))
            results.append({"file":filename,"ok":True,"store":snap.get("store"),"week":final_week,"status":snap.get("status","Procesado"),"duplicate":entry.get("duplicate",False)})
        except Exception as exc:
            update_entry("pdfs",entry["id"],status="Error",error=str(exc)); results.append({"file":filename,"ok":False,"error":str(exc)})
    return {"results":results}

def _process_capacity_entry(entry: dict, filename: str) -> dict:
    path=resolve_entry_path(entry)
    # Si el mismo archivo ya fue procesado, reutiliza el cache y responde de inmediato.
    if entry.get("duplicate") and str(entry.get("status") or "").lower()=="procesado":
        cached=_load_capacity_cache(entry)
        if not cached.empty:
            try:
                mtime=path.stat().st_mtime if path.exists() else None
                _CAPACITY_FRAME_CACHE.update({"path":str(path),"mtime":mtime,"frame":cached})
            except Exception:
                pass
            return {"ok":True,"file":filename,"rows":int(len(cached)),"stores":int(cached["Tienda"].nunique()) if "Tienda" in cached.columns else 0,"message":"Excel ya estaba procesado; se reutilizó el catálogo normalizado","cached":True}

    # Incluye todo el ciclo en el mismo candado que otras tareas pesadas.
    # En Render la carga de PDF, las consultas y el Excel comparten 512 MB.
    with _RESOURCE_HEAVY_LOCK:
        update_entry("capacities",entry["id"],status="Procesando",error="")
        try:
            # Libera el catálogo anterior antes de normalizar uno nuevo. En el plan
            # Starter evita sumar dos DataFrames completos durante la carga.
            _CAPACITY_FRAME_CACHE.update({"path":"","mtime":None,"frame":None})
            _CAPACITY_RECURRENCE_CACHE.clear()
            _clear_operations_caches(clear_meta_file=False)
            _release_process_memory()
            # IMPORTANTE: el XLSX real supera 195 mil registros. Se procesa fuera del
            # hilo principal para que Uvicorn y las demás pestañas sigan respondiendo.
            def parse_capacity():
                with _CAPACITY_ANALYTICS_LOCK:
                    return _prepare_capacity_frame(read_capacity_file(path))
            df=parse_capacity()
            if df.empty:
                raise ValueError("El Excel se abrió pero no se identificaron filas de capacidades/existencias")

            rows_count=int(len(df))
            stores=sorted(df["Tienda"].dropna().astype(str).unique().tolist()) if "Tienda" in df.columns else []
            store_count=len(stores)
            cache_path=_capacity_cache_path(entry["id"])
            _save_compressed_capacity_cache(df,cache_path)
            cache_rel=str(cache_path.relative_to(DATA_ROOT))
            mtime=path.stat().st_mtime if path.exists() else None
            report_date=_capacity_report_date({**entry,"name":filename})
            iso=report_date.isocalendar(); report_week=f"{iso.year}-W{iso.week:02d}"; report_month=f"{report_date.year:04d}-{report_date.month:02d}"
            update_entry("capacities",entry["id"],status="Procesado",rows=rows_count,stores=stores,cache_file=cache_rel,error="",report_date=report_date.isoformat(),week=report_week,month=report_month,data_source="Excel capacidades")
            # El pickle ya es la fuente rápida. No mantener otras ~196 mil filas
            # residentes justo al terminar la carga; se cargarán sólo si un reporte
            # las solicita después de que el parser haya liberado sus temporales.
            _CAPACITY_FRAME_CACHE.update({"path":str(path),"mtime":mtime,"frame":None})
            del df
            _release_process_memory()
            print(f"[CAPACITY] procesado {filename}: filas={rows_count} tiendas={store_count}",flush=True)
            return {"ok":True,"file":filename,"rows":rows_count,"stores":store_count,"message":"Excel procesado correctamente y catálogo optimizado para consultas rápidas","cached":False}
        except Exception as exc:
            update_entry("capacities",entry["id"],status="Error",error=str(exc))
            raise

@app.post("/api/upload/capacity")
async def upload_capacity(request: Request,file:UploadFile=File(...)):
    require_user(request,("superadmin","admin"))
    filename=file.filename or "capacidades.xlsx"
    suffix=Path(filename).suffix.lower()
    if suffix not in (".xlsx",".xls"):
        raise HTTPException(400,"Selecciona un archivo Excel .xlsx o .xls")
    stage_path=STAGING_DIR/f"capacity_{secrets.token_hex(8)}{suffix}"
    try:
        size=await _save_upload_stream(file,stage_path)
        if not size:
            raise HTTPException(400,"El archivo está vacío")
        entry=await asyncio.to_thread(_save_capacity_source_path,stage_path,filename)
    finally:
        try:stage_path.unlink(missing_ok=True)
        except Exception:pass
    try:
        return await asyncio.to_thread(_process_capacity_entry,entry,filename)
    except Exception as exc:
        raise HTTPException(400,str(exc))

def _run_capacity_job(job_id: str, entry: dict, filename: str) -> None:
    with _UPLOAD_JOB_LOCK:
        if job_id in _ACTIVE_UPLOAD_JOBS:
            return
        _ACTIVE_UPLOAD_JOBS.add(job_id)
    try:
        _update_upload_job(job_id,status="processing",progress=25,message="Procesando capacidades y existencias.",started_at=datetime.now().isoformat(timespec="seconds"))
        result=_process_capacity_entry(entry,filename)
        _finish_upload_job(job_id,result)
    except Exception as exc:
        _fail_upload_job(job_id,exc)
    finally:
        with _UPLOAD_JOB_LOCK:
            _ACTIVE_UPLOAD_JOBS.discard(job_id)

@app.post("/api/upload/jobs/capacity",status_code=202)
async def start_capacity_job(request: Request,file:UploadFile=File(...)):
    u=require_user(request,("superadmin","admin"))
    filename=file.filename or "capacidades.xlsx"
    suffix=Path(filename).suffix.lower()
    if suffix not in (".xlsx",".xls"):
        raise HTTPException(400,"Selecciona un archivo Excel .xlsx o .xls")
    stage_path=STAGING_DIR/f"capacity_job_{secrets.token_hex(8)}{suffix}"
    try:
        size=await _save_upload_stream(file,stage_path)
        if not size:raise HTTPException(400,"El archivo está vacío")
        entry=await asyncio.to_thread(_save_capacity_source_path,stage_path,filename)
    finally:
        stage_path.unlink(missing_ok=True)
    job=_create_upload_job("capacity",filename,resolve_entry_path(entry),u["username"])
    _submit_upload_job(job["id"],_run_capacity_job,(job["id"],entry,filename))
    return job

@app.post("/api/upload/sales-pdfs")
async def upload_sales_pdfs(
    request: Request,
    files: List[UploadFile] = File(...),
    year: int = Form(...),
    month: int = Form(...),
):
    require_user(request, ("superadmin","admin"))
    if year < 2020 or year > 2100 or month < 1 or month > 12:
        raise HTTPException(400, "Año o mes inválido")
    results = []
    for upload in files:
        source = (upload.filename or "ventas.pdf", await upload.read())
        part = await asyncio.to_thread(_process_sales_pdf_sources, [source], year, month)
        results.extend(part["results"])
    return {"results": results}


@serialized(_RESOURCE_HEAVY_LOCK)
def _process_sales_pdf_sources(sources, year, month):
    results = []
    for filename, data in sources:
        if not filename.lower().endswith(".pdf"):
            results.append({"file": filename, "ok": False, "error": "La venta mensual debe cargarse en PDF"})
            continue
        if not data.startswith(b"%PDF"):
            results.append({"file": filename, "ok": False, "error": "El archivo no parece ser un PDF válido"})
            continue
        entry = save_sales_upload(UploadAdapter(data, filename))
        path = resolve_entry_path(entry)
        try:
            summary = parse_sales_pdf(path, year, month)
            save_sales_pdf_snapshot(entry["id"], summary)
            update_entry(
                "sales", entry["id"], status=summary["status"], year=year, month=month,
                rows=summary["rows"], stores=summary["stores"], pages=summary["pages"],
                total_pieces=summary["total_pieces"], total_sales=summary["total_sales"],
            )
            results.append({"file": filename, "ok": True, "duplicate": entry.get("duplicate", False), **summary})
        except Exception as exc:
            update_entry("sales", entry["id"], status="Error", error=str(exc), year=year, month=month)
            results.append({"file": filename, "ok": False, "error": str(exc)})
    return {"results": results}

def _run_sales_pdf_job(job_id: str, source_path: Path) -> None:
    with _UPLOAD_JOB_LOCK:
        if job_id in _ACTIVE_UPLOAD_JOBS:
            return
        _ACTIVE_UPLOAD_JOBS.add(job_id)
    paths = []
    try:
        spec = json.loads(source_path.read_text(encoding="utf-8"))
        paths = [Path(item["path"]) for item in spec["files"]]
        _update_upload_job(job_id, status="processing", progress=25,
                           message="Procesando PDF de ventas. Puedes seguir consultando reportes.",
                           started_at=datetime.now().isoformat(timespec="seconds"))
        # Read one PDF at a time, after the HTTP request has returned 202.
        sources = ((item["name"], Path(item["path"]).read_bytes()) for item in spec["files"])
        with _RESOURCE_HEAVY_LOCK:
            result = _process_sales_pdf_sources(sources, spec["year"], spec["month"])
        result["message"] = "Procesamiento de PDF de ventas terminado."
        _finish_upload_job(job_id, result)
    except Exception as exc:
        _fail_upload_job(job_id, exc)
    finally:
        for path in paths + [source_path]:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        with _UPLOAD_JOB_LOCK:
            _ACTIVE_UPLOAD_JOBS.discard(job_id)


@app.post("/api/upload/jobs/sales-pdfs", status_code=202)
async def start_sales_pdf_job(request: Request, files: List[UploadFile] = File(...),
                              year: int = Form(...), month: int = Form(...)):
    actor = require_user(request, ("superadmin", "admin"))
    if not 2020 <= year <= 2100 or not 1 <= month <= 12:
        raise HTTPException(400, "Año o mes inválido")
    if not files:
        raise HTTPException(400, "Selecciona al menos un PDF")
    token = secrets.token_hex(12)
    source_path = STAGING_DIR / f"sales_pdf_job_{token}.json"
    spec = {"year": year, "month": month, "files": []}
    try:
        for index, upload in enumerate(files):
            name = upload.filename or "ventas.pdf"
            if not name.lower().endswith(".pdf"):
                raise HTTPException(400, "La venta mensual debe cargarse en PDF")
            path = STAGING_DIR / f"sales_pdf_job_{token}_{index}.pdf"
            spec["files"].append({"path": str(path), "name": name})
            size = await _save_upload_stream(upload, path)
            with path.open("rb") as stream:
                valid = stream.read(4) == b"%PDF"
            if not size or not valid:
                raise HTTPException(400, "El archivo no parece ser un PDF válido")
        source_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        job = _create_upload_job("sales_pdfs", ", ".join(item["name"] for item in spec["files"]),
                                 source_path, actor["username"])
    except BaseException:
        for item in spec["files"]:
            Path(item["path"]).unlink(missing_ok=True)
        source_path.unlink(missing_ok=True)
        raise
    _submit_upload_job(job["id"], _run_sales_pdf_job, (job["id"], source_path))
    return job


@app.post("/api/upload/sales")
async def upload_sales_legacy(request: Request):
    require_user(request, ("superadmin","admin"))
    raise HTTPException(400, "La carga de ventas cambió a PDF. Usa el módulo PDF · Ventas mensuales.")


@app.get("/api/upload/operations/current")
def upload_operations_current(request: Request):
    require_user(request,("superadmin","admin"))
    data=load_ops()
    from operations_incremental import coverage
    incremental=coverage(data,_normalize_store_value,project_store_names(True))
    if not data.get("source_file"):
        return {"available":False,"incremental":incremental}
    return {
        "available":True,
        "file":data.get("source_file",""),
        "uploaded_at":data.get("uploaded_at",""),
        "latest_data_date":incremental["latest_productivity_date"],
        "incremental":incremental,
        "uploaded_by":data.get("uploaded_by",""),
        "period":", ".join(data.get("months") or data.get("weeks") or []) or "Información no disponible",
        "operational_sheet":data.get("operational_sheet",""),
        "operational_sheets":data.get("operational_sheets",[data.get("operational_sheet","")]),
        "monthly_sheets":data.get("monthly_sheets",[]),
        "rows":len(data.get("rows") or []),
        "rejected_records":len(data.get("rejected_rows") or []),
        "duplicate_rows_removed":data.get("duplicate_rows_removed",0),
        "missing_columns_by_sheet":data.get("missing_columns_by_sheet",{}),
        "recovery_header_audit":data.get("recovery_header_audit",{}),
        "errors":data.get("errors",[]),
    }

@app.post("/api/upload/operations/preview")
async def upload_operations_preview(request: Request,file:UploadFile=File(...)):
    u=require_user(request,("superadmin","admin"))
    filename=file.filename or "archivo.xlsx"
    suffix=Path(filename).suffix.lower()
    if suffix != ".xlsx":
        raise HTTPException(400,"Carga un archivo Excel .xlsx")
    token=secrets.token_urlsafe(18)
    stage_path=STAGING_DIR/f"{token}{suffix}"
    size=await _save_upload_stream(file,stage_path)
    if not size:
        stage_path.unlink(missing_ok=True)
        raise HTTPException(400,"El archivo está vacío")
    try:
        payload=await asyncio.to_thread(_parse_operations_external,stage_path,token)
    except Exception as exc:
        stage_path.unlink(missing_ok=True)
        raise HTTPException(400,f"No fue posible validar el archivo: {type(exc).__name__}: {exc}")

    required=["Ocurrencia","Tienda","Tabla","Actividad Realizada","Número de Piezas","Motivo de ingreso"]
    missing_msgs=[]
    for sheet,cols in (payload.get("op_columns_by_sheet") or {}).items():
        detected=set(cols or [])
        missing=[c for c in required if c not in detected]
        if "Fecha" not in detected and "Fecha s" not in detected:
            missing.append("Fecha o Fecha s")
        if missing:
            missing_msgs.append(f"{sheet}: "+", ".join(missing))
    if missing_msgs:
        stage_path.unlink(missing_ok=True)
        raise HTTPException(400,"Faltan columnas requeridas por hoja: " + " | ".join(missing_msgs))

    errors=list(payload.get("errors") or [])
    preview_rows=(payload.get("rows") or [])[:12]
    valid=len(payload.get("rows") or [])
    rejected_rows=payload.get("rejected_rows") or []
    rejected=len(rejected_rows)
    period=", ".join(payload.get("months") or payload.get("weeks") or []) or "Información no disponible"
    meta={
        "token":token,"filename":filename,"suffix":suffix,"user":u["username"],
        "valid_records":valid,"rejected_records":rejected,"errors":errors,"rejected_rows":payload.get("rejected_rows",[])[:100],
        "period":period,"operational_sheet":payload.get("operational_sheet",""),
        "operational_sheets":payload.get("operational_sheets",[]),
        "monthly_sheets":payload.get("monthly_sheets",[]),
        "recovery_header_audit":payload.get("recovery_header_audit",{}),
        "duplicate_rows_removed":payload.get("duplicate_rows_removed",0),
        "data_issues":payload.get("data_issues",[])[:100],
        "missing_columns_by_sheet":payload.get("missing_columns_by_sheet",{}),
    }
    (STAGING_DIR/f"{token}.json").write_text(_safe_json_dump(meta),encoding="utf-8")
    await asyncio.to_thread(_write_json_stream,STAGING_DIR/f"{token}.payload.json",payload)
    return {
        "ok":True,"token":token,"file":filename,"period_detected":period,
        "operational_sheet":payload.get("operational_sheet",""),
        "operational_sheets":payload.get("operational_sheets",[]),
        "monthly_sheets":payload.get("monthly_sheets",[]),
        "recovery_header_audit":payload.get("recovery_header_audit",{}),
        "duplicate_rows_removed":payload.get("duplicate_rows_removed",0),
        "data_issues":payload.get("data_issues",[])[:100],
        "missing_columns_by_sheet":payload.get("missing_columns_by_sheet",{}),
        "valid_records":valid,"rejected_records":rejected,
        "rejection_reason":"; ".join(errors + [f"Fila {x.get('row')}: {', '.join(x.get('errors',[]))}" for x in (payload.get("rejected_rows") or [])[:10]]) if (errors or payload.get("rejected_rows")) else "",
        "preview":preview_rows,
        "message":"Archivo validado. Revisa la vista previa y confirma para publicar."
    }

@app.post("/api/upload/operations/publish")
async def upload_operations_publish(request: Request):
    u=require_user(request,("superadmin","admin"))
    raise HTTPException(409,"Utiliza Carga de productividad incremental; la publicación antigua podría borrar el histórico.")
    body=await request.json()
    token=str(body.get("token") or "")
    meta_file=STAGING_DIR/f"{token}.json"
    payload_file=STAGING_DIR/f"{token}.payload.json"
    if not meta_file.exists():
        raise HTTPException(404,"La vista previa expiró o no existe")
    meta=json.loads(meta_file.read_text(encoding="utf-8"))
    suffix=str(meta.get("suffix") or ".xlsx")
    stage_path=STAGING_DIR/f"{token}{suffix}"
    if not stage_path.exists():
        raise HTTPException(404,"El archivo temporal ya no existe")
    try:
        if not payload_file.exists():
            raise HTTPException(409,"La validación temporal ya no existe. Valida nuevamente el archivo.")
        payload=await asyncio.to_thread(_read_json_stream,payload_file)
        final_path=DATA_ROOT/f"cambios_muertos_actual{suffix}"
        tmp_ops=DATA_ROOT/"operations_publish.tmp.json"
        payload["source_file"]=meta.get("filename") or final_path.name
        payload["uploaded_by"]=u["username"]
        payload["uploaded_at"]=datetime.now(ZoneInfo("America/Mexico_City")).isoformat(timespec="seconds")
        await asyncio.to_thread(_write_json_stream,tmp_ops,payload)
        await asyncio.to_thread(shutil.copy2, stage_path, final_path)
        await asyncio.to_thread(tmp_ops.replace, OPS_FILE)
        with db() as con:
            con.execute(
                "INSERT INTO upload_history(module,filename,uploaded_at,uploaded_by,period_detected,valid_records,rejected_records,rejection_reason,published) VALUES(?,?,?,?,?,?,?,?,1)",
                ("Cambios y Muertos",meta.get("filename",""),payload["uploaded_at"],u["username"],
                 meta.get("period",""),len(payload.get("rows") or []),int(meta.get("rejected_records") or 0),
                 "; ".join(meta.get("errors") or []))
            )
        # Actualizar colaboradores del Excel publicado en el mismo momento;
        # errores del padrón no deben revertir el archivo ya publicado.
        sync_roster=globals().get("sync_operations_collaborators")
        if callable(sync_roster):
            try:sync_roster(payload=payload,force=True)
            except Exception as exc:
                print(f"[COLLAB-ROSTER] sync publication: {type(exc).__name__}: {exc}",flush=True)
        stage_path.unlink(missing_ok=True)
        meta_file.unlink(missing_ok=True)
        payload_file.unlink(missing_ok=True)
        return {
            "ok":True,"message":"Información publicada correctamente",
            "file":payload["source_file"],"uploaded_at":payload["uploaded_at"],"uploaded_by":u["username"],
            "period_detected":meta.get("period",""),"valid_records":len(payload.get("rows") or []),
            "rejected_records":int(meta.get("rejected_records") or 0)
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500,f"No fue posible publicar el Excel: {type(exc).__name__}: {exc}")

@app.get("/api/upload/operations/history")
def upload_operations_history(request: Request):
    require_user(request,("superadmin","admin"))
    with db() as con:
        rows=con.execute(
            "SELECT id,module,filename,uploaded_at,uploaded_by,period_detected,valid_records,rejected_records,rejection_reason,published,job_id,archive_path,status,error "
            "FROM upload_history WHERE module='Cambios y Muertos' ORDER BY id DESC LIMIT 50"
        ).fetchall()
    return [dict(r) for r in rows]

def _publish_operations_payload(stage_path: Path, filename: str, username: str, job_id: str="") -> dict:
    token=job_id or secrets.token_hex(8)
    payload=_parse_operations_external(stage_path,token)
    from operations_incremental import merge,stage_options
    mode,start,end=stage_options(stage_path)
    preserve_raw=not bool(payload.get("monthly_sheets"))
    previous=load_ops()
    if OPS_FILE.is_file() and not previous.get("source_file") and not previous.get("rows"):
        raise ValueError("No se pudo verificar la base anterior; no se publicará una carga parcial")
    payload=merge(previous,payload,_normalize_store_value,normalize_col,mode,start,end)
    del previous
    payload["source_file"]=filename
    payload["uploaded_by"]=username
    payload["uploaded_at"]=datetime.now(ZoneInfo("America/Mexico_City")).isoformat(timespec="seconds")

    tmp_ops=DATA_ROOT/f"operations_publish_{token}.tmp.json"
    final_raw=DATA_ROOT/"cambios_muertos_actual.xlsx"
    try:
        _write_json_stream(tmp_ops,payload)
        # Muertos y Cambios usa una sola base vigente; no generar
        # respaldos históricos comprimidos de cada actualización.

        # V301: stage_path ya está dentro del mismo disco persistente (/var/data).
        # Antes se hacía shutil.copy2(stage_path, tmp_raw), lo que exigía otros
        # ~175 MB libres y provocaba ENOSPC. Path.replace/os.replace es atómico
        # dentro del mismo filesystem: publica el nuevo Excel sin crear una
        # segunda copia completa y sustituye el archivo anterior de una vez.
        free_before=shutil.disk_usage(DATA_ROOT).free
        if not preserve_raw:os.replace(stage_path,final_raw)
        print(
            f"[V301-DISK] publicación atómica operaciones · "
            f"archivo={filename} · libres_antes={free_before//(1024*1024)}MB · "
            f"tamaño={(final_raw.stat().st_size if final_raw.exists() else 0)//(1024*1024)}MB",
            flush=True,
        )

        tmp_ops.replace(OPS_FILE)
        _clear_operations_caches(clear_meta_file=True)
        try:
            meta=_build_operations_meta(payload,_ops_source_stamp())
            OPS_META_CACHE_FILE.write_text(_safe_json_dump(meta),encoding="utf-8")
            _OPS_META_CACHE["stamp"]=_ops_source_stamp();_OPS_META_CACHE["data"]=meta
        except Exception:
            pass
        periods=payload.get("months") or payload.get("weeks") or []
        with db() as con:
            con.execute(
                "INSERT INTO upload_history(module,filename,uploaded_at,uploaded_by,period_detected,valid_records,rejected_records,rejection_reason,published,job_id,archive_path,status,error) "
                "VALUES(?,?,?,?,?,?,?,?,1,?,?,?,?)",
                ("Cambios y Muertos",filename,payload["uploaded_at"],username,", ".join(periods),
                 len(payload.get("rows") or []),len(payload.get("rejected_rows") or []),"; ".join(payload.get("errors") or []),
                 job_id,"","published","")
            )
        try:
            _cleanup_operations_history_snapshots()
        except Exception as exc:
            print(f"[OPS-STORAGE] no se completó limpieza histórica: {type(exc).__name__}: {exc}",flush=True)
        sync_roster=globals().get("sync_operations_collaborators")
        if callable(sync_roster):
            try:
                synced=sync_roster(payload=payload,force=True)
                print(f"[COLLAB-ROSTER] actualizados {synced} nombres desde Excel publicado",flush=True)
            except Exception as exc:
                print(f"[COLLAB-ROSTER] error de sincronización: {type(exc).__name__}: {exc}",flush=True)
        return {
            "ok":True,"message":"Productividad integrada sin borrar histórico",
            "incremental":payload.get("incremental_last",{}),
            "file":filename,"rows":len(payload.get("rows") or []),"sheets":payload.get("sheets_used",[]),
            "weeks":payload.get("weeks",[]),"months":payload.get("months",[]),
            "operational_sheet":payload.get("operational_sheet",""),"operational_sheets":payload.get("operational_sheets",[]),
            "monthly_sheets":payload.get("monthly_sheets",[]),"rejected_records":len(payload.get("rejected_rows") or []),
            "duplicate_rows_removed":payload.get("duplicate_rows_removed",0),"errors":payload.get("errors",[]),
            "missing_columns_by_sheet":payload.get("missing_columns_by_sheet",{}),"data_issues":payload.get("data_issues",[])[:100],
        }
    finally:
        for path in (tmp_ops,):
            try:path.unlink(missing_ok=True)
            except Exception:pass

def _run_operations_job(job_id: str, stage_path: Path, filename: str, username: str) -> None:
    with _UPLOAD_JOB_LOCK:
        if job_id in _ACTIVE_UPLOAD_JOBS:
            return
        _ACTIVE_UPLOAD_JOBS.add(job_id)
    try:
        _update_upload_job(job_id,status="processing",progress=25,message="Analizando hojas operativas. El archivo vigente sigue disponible.",started_at=datetime.now().isoformat(timespec="seconds"))
        result=_publish_operations_payload(stage_path,filename,username,job_id)
        _finish_upload_job(job_id,result)
    except Exception as exc:
        _fail_upload_job(job_id,exc)
    finally:
        try:stage_path.unlink(missing_ok=True)
        except Exception:pass
        with _UPLOAD_JOB_LOCK:
            _ACTIVE_UPLOAD_JOBS.discard(job_id)

def _resume_pending_upload_jobs() -> int:
    """Retoma cargas desde el disco persistente después de un reinicio."""
    ensure_upload_job_columns(count_restarts=False)
    with db() as con:
        pending=con.execute(
            "SELECT id,module,filename,source_path,created_by,resume_count,result_json FROM upload_jobs "
            "WHERE status='queued' ORDER BY created_at"
        ).fetchall()
    resumed=0
    manifest=load_manifest()
    capacity_entries=list(manifest.get("capacities") or [])
    bonus_initial_entries=list(manifest.get("bonus_initial_capacity_entries") or [])
    for row in pending:
        job=dict(row); source=Path(str(job.get("source_path") or ""))
        # Los despliegues legítimos de GitHub/Render también reinician trabajos.
        # Permitir recuperación limitada adicional sin convertirlo en un bucle infinito.
        max_restarts=4 if job["module"]=="operations" else 2
        if int(job.get("resume_count") or 0)>=max_restarts:
            _fail_upload_job(
                job["id"],
                RuntimeError("La carga se detuvo tras reinicios consecutivos para proteger el servicio. Presiona Procesar Excel para iniciar un intento limpio.")
            )
            print(f"[UPLOAD] ciclo de reinicios detenido para {job['module']} {job['id'][:8]}",flush=True)
            continue

        if job["module"]=="bonus_initial_capacity":
            try:
                meta=json.loads(str(job.get("result_json") or "{}"))
            except Exception:
                meta={}
            month=str(meta.get("month") or "")
            entry_id=str(meta.get("entry_id") or "")
            entry=next(
                (item for item in capacity_entries+bonus_initial_entries
                 if str(item.get("id") or "")==entry_id),
                None,
            )
            worker=globals().get("_run_bonus_initial_cut_job")
            valid_month=bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])",month))
            if not valid_month or not entry or not callable(worker):
                _fail_upload_job(job["id"],RuntimeError("No se pudo recuperar el mes o el archivo del corte inicial. Vuelve a seleccionar el Excel y el mes."))
                continue
            entry_source=resolve_entry_path(entry)
            if not entry_source.exists():
                _fail_upload_job(job["id"],FileNotFoundError("El Excel resguardado del corte inicial ya no existe"))
                continue
            target=worker
            args=(job["id"],entry,job["filename"],month,job["created_by"])
        else:
            if not source.exists():
                _fail_upload_job(job["id"],FileNotFoundError("El archivo temporal recuperable no existe"))
                continue
            if job["module"]=="operations":
                target=_run_operations_job
                args=(job["id"],source,job["filename"],job["created_by"])
            elif job["module"]=="sales_pdfs":
                target=_run_sales_pdf_job
                args=(job["id"],source)
            elif job["module"]=="capacity":
                entry=next((item for item in capacity_entries if resolve_entry_path(item)==source),None)
                if entry is None:
                    _fail_upload_job(job["id"],FileNotFoundError("No se encontró la versión de capacidades resguardada"))
                    continue
                target=_run_capacity_job
                args=(job["id"],entry,job["filename"])
            else:
                _fail_upload_job(job["id"],ValueError(f"Tipo de carga desconocido: {job['module']}"))
                continue
        if _submit_upload_job(job["id"],target,args):
            resumed+=1
    return resumed

@app.on_event("startup")
def resume_uploads_after_restart():
    # Sólo limpiar temporales abandonados después de que la BD esté lista.
    _cleanup_abandoned_initial_uploads()
    _log_storage_inventory()
    resumed=_resume_pending_upload_jobs()
    if resumed:
        print(f"[UPLOAD] {resumed} carga(s) retomada(s) después del reinicio",flush=True)
    threading.Thread(target=_migrate_existing_capacity_cache_files,
                     daemon=True,name="compress-capacity-caches").start()

@app.post("/api/upload/jobs/operations",status_code=202)
async def start_operations_job(request: Request,file:UploadFile=File(...),modo:str="auto",desde:str="",hasta:str=""):
    u=require_user(request,("superadmin","admin"))
    from operations_incremental import validate_mode
    try:modo,desde,hasta=validate_mode(modo,desde,hasta)
    except ValueError as exc:raise HTTPException(422,str(exc))
    filename=file.filename or "archivo.xlsx"
    if Path(filename).suffix.lower()!=".xlsx":
        raise HTTPException(400,"Carga un archivo Excel .xlsx")
    if not _OPERATIONS_UPLOAD_INTAKE_LOCK.acquire(blocking=False):
        raise HTTPException(409,"Ya se está recibiendo un Excel operativo. No vuelvas a cargarlo mientras termina.")
    stage_path=None
    try:
        # Render tiene 1 GB persistente: el segundo Excel de ~208 MB enviado
        # mientras el primero se procesaba causó ENOSPC. No crear otro staging.
        with db() as con:
            active=con.execute(
                "SELECT id,status FROM upload_jobs "
                "WHERE module='operations' AND status IN ('queued','processing','publishing') "
                "ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        if active:
            raise HTTPException(
                409,
                f"Ya existe una carga de Cambios y Muertos en proceso (ID {active['id']}, "
                f"estado {active['status']}). Consulta el resultado antes de subir otro Excel.",
            )
        # Reintentar una limpieza segura justo antes de reservar espacio.
        # Los archivos usados por trabajos pendientes o activos nunca se eliminan.
        # La antigua limpieza solo corría al iniciar el servidor, de modo que
        # un staging abandonado podía bloquear nuevas cargas indefinidamente.
        await asyncio.to_thread(_cleanup_stale_upload_job_sources)
        await asyncio.to_thread(_cleanup_operations_history_snapshots)
        expected_bytes=getattr(file,"size",None)
        required_bytes=(expected_bytes if isinstance(expected_bytes,int) and expected_bytes >= 0 else 0)
        # Conservar el Excel comercial original para auditoría y recuperación.
        free_bytes=shutil.disk_usage(STAGING_DIR).free
        if free_bytes <= _OPERATIONS_UPLOAD_DISK_RESERVE or (
            required_bytes and required_bytes > free_bytes - _OPERATIONS_UPLOAD_DISK_RESERVE
        ):
            free_mb=free_bytes // (1024*1024)
            needed_mb=max(0, (required_bytes + _OPERATIONS_UPLOAD_DISK_RESERVE - free_bytes + 1024*1024 - 1)//(1024*1024))
            raise HTTPException(
                507,
                f"Espacio insuficiente en Render: {free_mb} MB libres; "
                f"faltan al menos {needed_mb} MB para este Excel y la reserva de seguridad. "
                "No se modificaron los datos publicados ni los respaldos.",
            )
        suffix="" if modo=="auto" else f"__{modo}__{desde}__{hasta}"
        stage_path=STAGING_DIR/f"operations_job_{secrets.token_hex(10)}{suffix}.xlsx"
        size=await _save_upload_stream(file,stage_path)
        if not size:
            raise HTTPException(400,"El archivo está vacío")
        job=_create_upload_job("operations",filename,stage_path,u["username"])
        if not _submit_upload_job(job["id"],_run_operations_job,(job["id"],stage_path,filename,u["username"])):
            _fail_upload_job(job["id"],RuntimeError("No se pudo encolar la carga"))
            raise HTTPException(503,"El procesamiento no pudo comenzar. Intenta de nuevo.")
        # La ejecución en segundo plano elimina su staging al terminar.
        stage_path=None
        return job
    finally:
        if stage_path is not None:
            try:
                stage_path.unlink(missing_ok=True)
            except OSError:
                pass
        _OPERATIONS_UPLOAD_INTAKE_LOCK.release()

@app.get("/api/upload/jobs/operations/latest")
def latest_operations_upload(request: Request, filename: str=""):
    """Recupera la carga ya recibida cuando la respuesta POST se perdió (520).

    Sólo el propietario autenticado; no permite exponer trabajos de otro usuario
    ni tomar una carga antigua como si fuera recién enviada.
    """
    user=require_user(request,("superadmin","admin"))
    cutoff=(datetime.now()-timedelta(minutes=15)).isoformat(timespec="seconds")
    with db() as con:
        sql=("SELECT id FROM upload_jobs WHERE module='operations' AND "
             "created_by=? AND created_at>=?")
        params=[user["username"],cutoff]
        if filename:
            sql+=" AND filename=?"
            params.append(filename)
        sql+=" ORDER BY created_at DESC LIMIT 1"
        row=con.execute(sql,params).fetchone()
    if not row:
        raise HTTPException(404,"No existe una carga reciente con ese archivo")
    return _get_upload_job(str(row["id"]))


@app.get("/api/upload/jobs/{job_id}")
def upload_job_status(job_id: str,request: Request):
    require_user(request,("superadmin","admin"))
    return _get_upload_job(job_id)

@app.get("/api/upload/history/capacity")
def upload_capacity_history(request: Request):
    require_user(request,("superadmin","admin"))
    entries=[]
    for item in sorted(load_manifest().get("capacities",[]),key=lambda x:str(x.get("uploaded_at") or ""),reverse=True)[:50]:
        entries.append({k:item.get(k) for k in ("id","name","uploaded_at","status","rows","stores","report_date","week","month","size","error")})
    return entries

@app.get("/api/upload/history/capacity/{entry_id}/download")
def download_capacity_history(entry_id: str,request: Request):
    require_user(request,("superadmin","admin"))
    entry=next((x for x in load_manifest().get("capacities",[]) if str(x.get("id") or "")==entry_id),None)
    if not entry:raise HTTPException(404,"Versión histórica no encontrada")
    path=resolve_entry_path(entry)
    if not path.exists():raise HTTPException(404,"El archivo histórico ya no está en disco")
    return FileResponse(path,filename=str(entry.get("name") or path.name))

@app.get("/api/upload/history/operations/{history_id}/download")
def download_operations_history(history_id: int,request: Request):
    require_user(request,("superadmin","admin"))
    with db() as con:
        row=con.execute("SELECT filename,archive_path FROM upload_history WHERE id=? AND module='Cambios y Muertos'",(history_id,)).fetchone()
    if not row or not row["archive_path"]:raise HTTPException(404,"Versión histórica no disponible")
    path=DATA_ROOT/str(row["archive_path"])
    if not path.exists():raise HTTPException(404,"El respaldo ya no está en disco")
    return FileResponse(path,media_type="application/gzip",filename=f"{Path(row['filename']).stem}_datos.json.gz")

# Compatibilidad: la ruta antigua ahora valida y publica en una sola llamada.
@app.post("/api/upload/operations")
async def upload_operations_legacy(request: Request,file:UploadFile=File(...)):
    """Carga operativa restaurada al flujo que funcionaba antes de V21."""
    u=require_user(request,("superadmin","admin"))
    raise HTTPException(409,"Utiliza Carga de productividad incremental; la publicación antigua podría borrar el histórico.")
    filename=file.filename or "archivo.xlsx"
    suffix=Path(filename).suffix.lower()
    if suffix != ".xlsx":
        raise HTTPException(400,"Carga un archivo Excel .xlsx")
    # Recupera el espacio de cualquier intento interrumpido antes de crear el
    # staging de esta solicitud.
    _cleanup_current_operation_staging()
    token=secrets.token_hex(8)
    p=STAGING_DIR/f"legacy_{token}{suffix}"
    size=await _save_upload_stream(file,p)
    if not size:
        p.unlink(missing_ok=True)
        raise HTTPException(400,"El archivo está vacío")

    try:
        payload=await asyncio.to_thread(_parse_operations_external,p,token)
        payload["source_file"]=filename
        payload["uploaded_by"]=u["username"]
        payload["uploaded_at"]=datetime.now(ZoneInfo("America/Mexico_City")).isoformat(timespec="seconds")

        # Persistir metadatos y archivo fuente actual sin duplicar ~175 MB
        # en el disco persistente. El staging y DATA_ROOT comparten filesystem.
        final_path=DATA_ROOT/"cambios_muertos_actual.xlsx"
        await asyncio.to_thread(os.replace,p,final_path)
        await asyncio.to_thread(_write_json_stream,OPS_FILE,payload)
        _clear_operations_caches(clear_meta_file=True)
        try:
            meta=_build_operations_meta(payload,_ops_source_stamp())
            OPS_META_CACHE_FILE.write_text(_safe_json_dump(meta),encoding="utf-8")
            _OPS_META_CACHE["stamp"]=_ops_source_stamp(); _OPS_META_CACHE["data"]=meta
        except Exception:
            pass

        try:
            with db() as con:
                con.execute(
                    "INSERT INTO upload_history(module,filename,uploaded_at,uploaded_by,period_detected,valid_records,rejected_records,rejection_reason,published) VALUES(?,?,?,?,?,?,?,?,1)",
                    (
                        "Cambios y Muertos",
                        filename,
                        payload["uploaded_at"],
                        u["username"],
                        ", ".join(payload.get("months") or payload.get("weeks") or []),
                        len(payload.get("rows") or []),
                        len(payload.get("rejected_rows") or []),
                        "; ".join(payload.get("errors") or []),
                    )
                )
        except Exception:
            pass

        return {
            "ok":True,
            "message":"Excel de Cambios y Muertos cargado correctamente",
            "file":filename,
            "rows":len(payload.get("rows") or []),
            "sheets":payload.get("sheets_used",[]),
            "weeks":payload.get("weeks",[]),
            "months":payload.get("months",[]),
            "operational_sheet":payload.get("operational_sheet",""),
            "operational_sheets":payload.get("operational_sheets",[]),
            "monthly_sheets":payload.get("monthly_sheets",[]),
            "rejected_records":len(payload.get("rejected_rows") or []),
            "duplicate_rows_removed":payload.get("duplicate_rows_removed",0),
            "data_issues":payload.get("data_issues",[])[:100],
            "missing_columns_by_sheet":payload.get("missing_columns_by_sheet",{}),
            "errors":payload.get("errors",[]),
            "uploaded_by":u["username"],
            "uploaded_at":payload["uploaded_at"],
        }
    except Exception as exc:
        raise HTTPException(400,f"No fue posible cargar el Excel operativo: {type(exc).__name__}: {exc}")
    finally:
        # La carga no debe fallar sólo porque Windows/antivirus conserve
        # el archivo de staging bloqueado unos milisegundos.
        try:
            p.unlink(missing_ok=True)
        except PermissionError:
            try:
                import gc, time
                gc.collect()
                time.sleep(0.35)
                p.unlink(missing_ok=True)
            except (PermissionError, FileNotFoundError):
                # El staging sobrante puede limpiarse en el siguiente arranque.
                # Nunca sobrescribir una respuesta de carga exitosa con WinError 32.
                pass

app.mount("/static",StaticFiles(directory=WEB),name="static")
