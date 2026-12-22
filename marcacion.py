# -*- coding: utf-8 -*-
"""Marcación por QR rotativo, ubicación y marcas del día.

Reglas:
- El QR cambia cada 15 segundos. El servidor acepta la ventana actual y la
  anterior (hasta 30 s) para tolerar el tiempo que tarda el escaneo.
- La sede (tabla work_centers) define el punto de referencia y el radio
  (150 m por omisión). Si la marca tiene GPS fuera del radio se guarda con
  alerta; si no hay GPS se guarda como "Sin ubicación".
- Las marcas del día siguen este orden:
  entrada -> salida_almuerzo -> regreso_almuerzo -> salida_final.
  Se puede omitir el almuerzo y pasar de entrada a salida_final.
"""

import hashlib
import hmac
import io
import math
import secrets
import sqlite3
import time
from datetime import datetime

QR_WINDOW_SECONDS = 15
QR_ACCEPT_WINDOWS = 2  # ventana actual y la anterior (máximo 30 s)
DEFAULT_RADIUS_M = 150
MARK_TYPES = ("entrada", "salida_almuerzo", "regreso_almuerzo", "salida_final")
MARK_LABELS = {
    "entrada": "Entrada",
    "salida_almuerzo": "Salida a almuerzo",
    "regreso_almuerzo": "Regreso de almuerzo",
    "salida_final": "Salida final",
}
SOURCE_LABELS = {"movil": "Portal móvil (QR)", "estacion": "Estación (cédula + PIN)"}
ALERT_SIN_UBICACION = "Sin ubicación"
ALERT_SIN_SEDE = "Sede sin coordenadas configuradas"

_DB_PATH = None


def configure(db_path):
    """Indica la base de datos que usará este módulo (la misma de app.py)."""
    global _DB_PATH
    _DB_PATH = db_path


def _conn():
    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_schema():
    """Crea las tablas de sede, marcas y el secreto que firma el QR."""
    conn = _conn()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS schema_meta (
        key TEXT PRIMARY KEY,
        value TEXT
    );
    CREATE TABLE IF NOT EXISTS work_centers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        latitude REAL,
        longitude REAL,
        radius_m INTEGER NOT NULL DEFAULT 150,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS attendance_marks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
        work_date TEXT NOT NULL,
        mark_type TEXT NOT NULL,
        marked_at TEXT NOT NULL,
        source TEXT NOT NULL,
        latitude REAL,
        longitude REAL,
        accuracy_m REAL,
        distance_m REAL,
        alert TEXT,
        qr_window INTEGER,
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_marks_emp_date
        ON attendance_marks(employee_id, work_date);
    CREATE INDEX IF NOT EXISTS idx_marks_alert
        ON attendance_marks(alert);
    """)
    # El secreto se genera una sola vez por base y nunca se expone en la API.
    conn.execute(
        "INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('qr_secret', ?)",
        (secrets.token_hex(32),),
    )
    if not conn.execute("SELECT 1 FROM work_centers LIMIT 1").fetchone():
        now = _now()
        conn.execute(
            """INSERT INTO work_centers (name, latitude, longitude, radius_m, is_active, created_at, updated_at)
               VALUES (?,?,?,?,1,?,?)""",
            ("Estación El Granjero", None, None, DEFAULT_RADIUS_M, now, now),
        )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Sedes (puntos de referencia para el GPS)
# ---------------------------------------------------------------------------

def _center_dict(row):
    return dict(row) if row else None


def list_work_centers(include_inactive=True):
    """Devuelve las sedes; las activas primero y luego por id."""
    conn = _conn()
    if include_inactive:
        rows = conn.execute(
            "SELECT * FROM work_centers ORDER BY is_active DESC, id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM work_centers WHERE is_active=1 ORDER BY id"
        ).fetchall()
    conn.close()
    return [_center_dict(r) for r in rows]


def get_work_center():
    """Sede principal: la primera activa (o la primera si no hay activas)."""
    conn = _conn()
    row = conn.execute(
        "SELECT * FROM work_centers WHERE is_active=1 ORDER BY id LIMIT 1"
    ).fetchone()
    if not row:
        row = conn.execute(
            "SELECT * FROM work_centers ORDER BY is_active DESC, id LIMIT 1"
        ).fetchone()
    conn.close()
    return _center_dict(row)


def _validate_center(name, latitude, longitude, radius_m):
    """Valida y normaliza los datos de una sede."""
    name = (name or "").strip() or "Estación El Granjero"

    def _coord(value, label, low, high):
        if value in (None, ""):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"La {label} debe ser un número.")
        if not (low <= number <= high):
            raise ValueError(f"La {label} está fuera de rango.")
        return number

    lat = _coord(latitude, "latitud", -90, 90)
    lng = _coord(longitude, "longitud", -180, 180)
    if (lat is None) != (lng is None):
        raise ValueError("Debes indicar latitud y longitud juntas.")
    try:
        radius = int(float(radius_m or DEFAULT_RADIUS_M))
    except (TypeError, ValueError):
        raise ValueError("El radio debe ser un número entero de metros.")
    if not (10 <= radius <= 5000):
        raise ValueError("El radio debe estar entre 10 y 5000 metros.")
    return name, lat, lng, radius


def create_work_center(name, latitude, longitude, radius_m):
    """Crea una sede nueva y activa."""
    name, lat, lng, radius = _validate_center(name, latitude, longitude, radius_m)
    conn = _conn()
    now = _now()
    cur = conn.execute(
        """INSERT INTO work_centers (name, latitude, longitude, radius_m, is_active, created_at, updated_at)
           VALUES (?,?,?,?,1,?,?)""",
        (name, lat, lng, radius, now, now),
    )
    center_id = cur.lastrowid
    conn.commit()
    saved = conn.execute("SELECT * FROM work_centers WHERE id=?", (center_id,)).fetchone()
    conn.close()
    return _center_dict(saved)


def update_work_center(name, latitude, longitude, radius_m, center_id=None):
    """Guarda los datos de una sede.

    Si se indica center_id actualiza esa sede; si no, mantiene el comportamiento
    anterior: actualiza la primera sede activa o crea una si no existe ninguna.
    """
    name, lat, lng, radius = _validate_center(name, latitude, longitude, radius_m)
    conn = _conn()
    if center_id is not None:
        row = conn.execute("SELECT id FROM work_centers WHERE id=?", (center_id,)).fetchone()
        if not row:
            conn.close()
            raise ValueError("Sede no encontrada.")
    else:
        row = conn.execute(
            "SELECT id FROM work_centers ORDER BY is_active DESC, id LIMIT 1"
        ).fetchone()
    now = _now()
    if row:
        conn.execute(
            """UPDATE work_centers SET name=?, latitude=?, longitude=?, radius_m=?, updated_at=?
               WHERE id=?""",
            (name, lat, lng, radius, now, row["id"]),
        )
        saved_id = row["id"]
    else:
        cur = conn.execute(
            """INSERT INTO work_centers (name, latitude, longitude, radius_m, is_active, created_at, updated_at)
               VALUES (?,?,?,?,1,?,?)""",
            (name, lat, lng, radius, now, now),
        )
        saved_id = cur.lastrowid
    conn.commit()
    saved = conn.execute("SELECT * FROM work_centers WHERE id=?", (saved_id,)).fetchone()
    conn.close()
    return _center_dict(saved)


def set_work_center_active(center_id, active):
    """Activa o desactiva una sede. Nunca deja cero sedes activas."""
    conn = _conn()
    row = conn.execute("SELECT * FROM work_centers WHERE id=?", (center_id,)).fetchone()
    if not row:
        conn.close()
        raise ValueError("Sede no encontrada.")
    active = bool(active)
    if not active and row["is_active"]:
        others = conn.execute(
            "SELECT COUNT(*) FROM work_centers WHERE is_active=1 AND id<>?", (center_id,)
        ).fetchone()[0]
        if others == 0:
            conn.close()
            raise ValueError("Debe quedar al menos una sede activa.")
    conn.execute(
        "UPDATE work_centers SET is_active=?, updated_at=? WHERE id=?",
        (1 if active else 0, _now(), center_id),
    )
    conn.commit()
    saved = conn.execute("SELECT * FROM work_centers WHERE id=?", (center_id,)).fetchone()
    conn.close()
    return _center_dict(saved)


# ---------------------------------------------------------------------------
# QR rotativo
# ---------------------------------------------------------------------------

def _secret():
    conn = _conn()
    row = conn.execute("SELECT value FROM schema_meta WHERE key='qr_secret'").fetchone()
    if not row:
        conn.execute(
            "INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('qr_secret', ?)",
            (secrets.token_hex(32),),
        )
        conn.commit()
        row = conn.execute("SELECT value FROM schema_meta WHERE key='qr_secret'").fetchone()
    conn.close()
    return bytes.fromhex(row["value"])


def current_window(now=None):
    moment = time.time() if now is None else now
    return int(moment // QR_WINDOW_SECONDS)


def seconds_left(now=None):
    moment = time.time() if now is None else now
    return QR_WINDOW_SECONDS - int(moment % QR_WINDOW_SECONDS)


def qr_payload(bucket):
    """Texto que se codifica en el QR de una ventana de tiempo."""
    signature = hmac.new(
        _secret(), f"qr:{bucket}".encode("utf-8"), hashlib.sha256
    ).hexdigest()[:20]
    return f"CHQR1.{bucket}.{signature}"


def manual_code(bucket):
    """Código de 6 dígitos para escribir a mano si la cámara no funciona."""
    digest = hmac.new(
        _secret(), f"code:{bucket}".encode("utf-8"), hashlib.sha256
    ).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 1000000:06d}"


def verify_code(value, now=None):
    """Valida un QR o código manual. Devuelve (ventana, None) o (None, error)."""
    raw = (value or "").strip()
    if not raw:
        return None, "Escanea el QR de la estación o escribe el código de 6 dígitos."
    current = current_window(now)
    accepted = (current, current - 1)  # ventana actual y la anterior
    if raw.isdigit() and len(raw) == 6:
        for bucket in accepted:
            if hmac.compare_digest(raw, manual_code(bucket)):
                return bucket, None
        return None, "El código venció. Escribe el código que aparece ahora en la estación."
    parts = raw.split(".")
    if len(parts) == 3 and parts[0] == "CHQR1" and parts[1].isdigit():
        bucket = int(parts[1])
        if bucket not in accepted:
            return None, "El código QR venció. Escanea el código actual de la estación."
        expected = qr_payload(bucket).split(".")[2]
        if hmac.compare_digest(parts[2].lower(), expected):
            return bucket, None
    return None, "Código QR no válido."


def qr_svg(payload):
    """Genera el QR como SVG (sin imágenes externas ni CDN)."""
    import qrcode
    import qrcode.image.svg

    image = qrcode.make(
        payload,
        image_factory=qrcode.image.svg.SvgPathImage,
        box_size=10,
        border=2,
    )
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue().decode("utf-8")


def kiosk_state(now=None):
    """Datos que muestra la estación: QR, código manual y segundos restantes."""
    moment = time.time() if now is None else now
    bucket = current_window(moment)
    payload = qr_payload(bucket)
    return {
        "window": bucket,
        "payload": payload,
        "manual_code": manual_code(bucket),
        "seconds_left": seconds_left(moment),
        "window_seconds": QR_WINDOW_SECONDS,
        "accept_seconds": QR_WINDOW_SECONDS * QR_ACCEPT_WINDOWS,
        "svg": qr_svg(payload),
    }


# ---------------------------------------------------------------------------
# Ubicación
# ---------------------------------------------------------------------------

def haversine_m(lat1, lon1, lat2, lon2):
    """Distancia en metros entre dos coordenadas (fórmula de Haversine)."""
    radio = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radio * math.asin(min(1.0, math.sqrt(a)))


def evaluate_location(latitude, longitude):
    """Normaliza el GPS y decide si genera alerta.

    Devuelve (lat, lng, distancia_m, alerta). La marca se guarda igual
    aunque no haya GPS o esté fuera del perímetro.
    """
    try:
        lat = float(latitude) if latitude not in (None, "") else None
        lng = float(longitude) if longitude not in (None, "") else None
    except (TypeError, ValueError):
        lat = lng = None
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None, None, None, ALERT_SIN_UBICACION
    # Con varias sedes activas se usa la más cercana con coordenadas definidas.
    centers = [
        c for c in list_work_centers(include_inactive=False)
        if c["latitude"] is not None and c["longitude"] is not None
    ]
    if not centers:
        return lat, lng, None, ALERT_SIN_SEDE
    distance_raw = None
    nearest = None
    for center in centers:
        d = haversine_m(lat, lng, float(center["latitude"]), float(center["longitude"]))
        if distance_raw is None or d < distance_raw:
            distance_raw = d
            nearest = center
    distance = round(distance_raw, 1)
    if distance > float(nearest["radius_m"] or DEFAULT_RADIUS_M):
        return lat, lng, distance, f"Fuera del perímetro ({int(round(distance))} m)"
    return lat, lng, distance, None


# ---------------------------------------------------------------------------
# Marcas del día
# ---------------------------------------------------------------------------

def _mark_dict(row):
    return dict(row) if row else None


def marks_for_day(employee_id, work_date):
    conn = _conn()
    rows = conn.execute(
        """SELECT * FROM attendance_marks
           WHERE employee_id=? AND work_date=?
           ORDER BY marked_at, id""",
        (employee_id, work_date),
    ).fetchall()
    conn.close()
    return [_mark_dict(r) for r in rows]


def _position_is_driver(position):
    """True para cargos de conductor (sin importar mayusculas ni tildes)."""
    text = (position or "").lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u")):
        text = text.replace(a, b)
    return "conductor" in text


def _employee_is_driver(employee_id):
    """True si la ficha del empleado tiene cargo de conductor (planta o prueba)."""
    conn = _conn()
    row = conn.execute("SELECT position FROM employees WHERE id=?", (employee_id,)).fetchone()
    conn.close()
    if not row:
        return False
    return _position_is_driver(row["position"])


def allowed_next_types(marks, driver=False):
    """Tipos de marca permitidos según las marcas que ya existen hoy.

    Los conductores solo registran una vez el inicio de la jornada; no tienen
    salida ni almuerzo.
    """
    done = {m["mark_type"] for m in marks}
    if driver:
        return [] if "entrada" in done else ["entrada"]
    if "salida_final" in done:
        return []
    if "entrada" not in done:
        return ["entrada"]
    if "salida_almuerzo" not in done:
        # Se puede omitir el almuerzo y registrar directamente la salida final.
        return ["salida_almuerzo", "salida_final"]
    if "regreso_almuerzo" not in done:
        return ["regreso_almuerzo"]
    return ["salida_final"]


def _mark_label(mark_type, driver=False):
    if driver and mark_type == "entrada":
        return "Inicio de jornada"
    return MARK_LABELS.get(mark_type, mark_type)


def marks_status(employee_id, work_date=None):
    """Estado de las marcas del día para el portal y la estación."""
    work_date = work_date or datetime.now().strftime("%Y-%m-%d")
    marks = marks_for_day(employee_id, work_date)
    driver = _employee_is_driver(employee_id)
    allowed = allowed_next_types(marks, driver=driver)
    for mark in marks:
        mark["label"] = _mark_label(mark["mark_type"], driver)
        mark["source_label"] = SOURCE_LABELS.get(mark["source"], mark["source"])
    return {
        "work_date": work_date,
        "marks": marks,
        "allowed_next": allowed,
        "allowed_labels": [_mark_label(t, driver) for t in allowed],
        "next_type": allowed[0] if allowed else None,
        "finished": not allowed,
        "driver": driver,
    }


def register_mark(employee_id, mark_type, source, latitude=None, longitude=None,
                  accuracy_m=None, qr_window=None, now=None):
    """Guarda una marca validando el orden del día y la ubicación."""
    if mark_type not in MARK_TYPES:
        raise ValueError("Tipo de marca no válido.")
    if source not in SOURCE_LABELS:
        raise ValueError("Origen de marca no válido.")
    moment = now or datetime.now()
    work_date = moment.strftime("%Y-%m-%d")
    marked_at = moment.strftime("%Y-%m-%d %H:%M:%S")

    conn = _conn()
    conn.execute("BEGIN IMMEDIATE")
    rows = conn.execute(
        """SELECT * FROM attendance_marks
           WHERE employee_id=? AND work_date=?
           ORDER BY marked_at, id""",
        (employee_id, work_date),
    ).fetchall()
    marks = [_mark_dict(r) for r in rows]
    driver = _employee_is_driver(employee_id)
    allowed = allowed_next_types(marks, driver=driver)
    if mark_type not in allowed:
        conn.rollback()
        conn.close()
        done = {m["mark_type"] for m in marks}
        if driver:
            if "entrada" in done:
                raise ValueError("Ya registraste tu inicio de jornada de hoy.")
            raise ValueError("Los conductores solo registran el inicio de la jornada.")
        if "salida_final" in done:
            raise ValueError("Ya registraste tu salida final de hoy.")
        if not marks:
            raise ValueError("Primero debes registrar tu entrada.")
        labels = ", ".join(MARK_LABELS[t] for t in allowed) or "ninguna"
        raise ValueError(f"No puedes registrar esa marca ahora. Marcas permitidas: {labels}.")

    lat, lng, distance, alert = evaluate_location(latitude, longitude)
    try:
        accuracy = float(accuracy_m) if accuracy_m not in (None, "") else None
    except (TypeError, ValueError):
        accuracy = None
    cur = conn.execute(
        """INSERT INTO attendance_marks
           (employee_id, work_date, mark_type, marked_at, source, latitude, longitude,
            accuracy_m, distance_m, alert, qr_window, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (employee_id, work_date, mark_type, marked_at, source, lat, lng,
         accuracy, distance, alert, qr_window, _now()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM attendance_marks WHERE id=?", (cur.lastrowid,)).fetchone()
    conn.close()
    result = _mark_dict(row)
    result["label"] = _mark_label(mark_type, driver)
    result["source_label"] = SOURCE_LABELS.get(source, source)
    return result


def list_marks_for_date(work_date):
    """Todas las marcas de un día con el nombre del empleado (para el admin)."""
    conn = _conn()
    rows = conn.execute(
        """SELECT m.*, e.full_name, e.code, e.position
           FROM attendance_marks m JOIN employees e ON e.id=m.employee_id
           WHERE m.work_date=?
           ORDER BY m.marked_at, e.full_name""",
        (work_date,),
    ).fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        position = d.pop("position", "")
        driver = _position_is_driver(position)
        d["label"] = _mark_label(d["mark_type"], driver)
        d["source_label"] = SOURCE_LABELS.get(d["source"], d["source"])
        result.append(d)
    return result


def list_alerts(limit=50):
    """Marcas con alerta (sin ubicación o fuera del perímetro), recientes."""
    try:
        limit = max(1, min(500, int(limit)))
    except (TypeError, ValueError):
        limit = 50
    conn = _conn()
    rows = conn.execute(
        """SELECT m.*, e.full_name, e.code, e.position
           FROM attendance_marks m JOIN employees e ON e.id=m.employee_id
           WHERE m.alert IS NOT NULL AND TRIM(m.alert) <> ''
           ORDER BY m.marked_at DESC, m.id DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        position = d.pop("position", "")
        d["label"] = _mark_label(d["mark_type"], _position_is_driver(position))
        d["source_label"] = SOURCE_LABELS.get(d["source"], d["source"])
        result.append(d)
    return result
