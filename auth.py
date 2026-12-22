# -*- coding: utf-8 -*-
"""Usuarios, sesiónes y control de acceso de Control de Personal.

Roles:
- superadmin: puede crear o bloquear cuentas de administración.
- administrador: gestiona empleados, asistencia y accesos de empleados.
- empleado: marca asistencia desde su celular (su usuario es la cédula).

Reglas de seguridad:
- El PIN o la contraseña nunca se guarda en texto plano: se guarda una
  huella scrypt, que no se puede revertir.
- La sesión usa un token aleatorio; en la base solo se guarda su hash SHA-256.
- El PIN genérico de los empleados es 0000 y obliga a cambiarlo antes de marcar.
"""

import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import datetime, timedelta

SESSION_COOKIE = "asistencia_session"
SESSION_DAYS = 30
PIN_GENERICO = "0000"
DEFAULT_PASSWORD = "12345678"
MAX_INTENTOS = 5
ROLES = ("superadmin", "administrador", "empleado")
ROLES_ADMIN = ("superadmin", "administrador")
ROLE_LABELS = {
    "superadmin": "Administrador",
    "administrador": "Usuarios",
    "empleado": "Empleado",
}

_DB_PATH = None


def configure(db_path):
    """Indica la base de datos que usara este modulo (la misma de app.py)."""
    global _DB_PATH
    _DB_PATH = db_path


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _conn():
    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def username_key(value):
    """Normaliza el usuario: minusculas y solo letras y números.

    Permite escribir la cédula con o sin puntos (1.023.456.789 = 1023456789).
    """
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def hash_secret(secret):
    """Devuelve una huella scrypt con sal aleatoria (no reversible)."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(str(secret).encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + salt.hex() + "$" + dk.hex()


def verify_secret(secret, stored):
    """Compara un PIN o contraseña con la huella guardada."""
    try:
        algo, salt_hex, dk_hex = (stored or "").split("$")
        if algo != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
    except (ValueError, AttributeError):
        return False
    dk = hashlib.scrypt(str(secret).encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return hmac.compare_digest(dk, expected)


def init_schema():
    conn = _conn()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL,
        username_key TEXT NOT NULL UNIQUE,
        role TEXT NOT NULL,
        employee_id INTEGER UNIQUE REFERENCES employees(id) ON DELETE CASCADE,
        display_name TEXT,
        password_hash TEXT NOT NULL,
        must_change INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1,
        failed_attempts INTEGER NOT NULL DEFAULT 0,
        blocked INTEGER NOT NULL DEFAULT 0,
        last_login_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
    """)
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Usuarios
# ---------------------------------------------------------------------------

def public_user(row):
    if not row:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "role": row["role"],
        "role_label": ROLE_LABELS.get(row["role"], row["role"]),
        "employee_id": row["employee_id"],
        "must_change": bool(row["must_change"]),
        "is_active": bool(row["is_active"]),
        "blocked": bool(row["blocked"]),
        "last_login_at": row["last_login_at"],
    }


def get_user_by_id(user_id):
    conn = _conn()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return row


def create_admin(username, display_name, password, role):
    """Crea una cuenta de administración (superadmin o administrador)."""
    username = (username or "").strip()
    display_name = (display_name or "").strip() or username
    role = (role or "administrador").strip()
    password = str(password or "")
    if not password:
        password = DEFAULT_PASSWORD

    if not re.fullmatch(r"[A-Za-z0-9._-]{3,30}", username):
        raise ValueError("El usuario debe tener entre 3 y 30 caracteres (letras, números, punto o guion).")
    if role not in ROLES_ADMIN:
        raise ValueError("El rol debe ser Administrador o Usuarios.")
    if len(password) < 8:
        raise ValueError("La contraseña debe tener al menos 8 caracteres.")
    key = username_key(username)
    conn = _conn()
    if conn.execute("SELECT 1 FROM users WHERE username_key=?", (key,)).fetchone():
        conn.close()
        raise ValueError("Ese usuario ya existe.")
    now = _now()
    cur = conn.execute("""
        INSERT INTO users (username, username_key, role, display_name, password_hash,
                           must_change, is_active, blocked, created_at, updated_at)
        VALUES (?,?,?,?,?,0,1,0,?,?)
    """, (username, key, role, display_name, hash_secret(password), now, now))
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
    conn.close()
    return public_user(row)


def list_admin_users():
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM users WHERE role IN ('superadmin','administrador') ORDER BY role DESC, username"
    ).fetchall()
    conn.close()
    return [public_user(r) for r in rows]


def reset_admin_password(user_id, new_password=None):
    """Restablece la contrasena de cualquier cuenta de administracion.

    Si no se indica una nueva, usa la clave por defecto 12345678. Desbloquea
    la cuenta y cierra todas sus sesiones abiertas. Lo usa el superadmin.
    """
    new_password = str(new_password or "")
    if not new_password.strip():
        new_password = DEFAULT_PASSWORD
    if len(new_password) < 8:
        raise ValueError("La contraseña debe tener al menos 8 caracteres.")
    conn = _conn()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not row or row["role"] not in ROLES_ADMIN:
        conn.close()
        raise ValueError("Cuenta de administración no encontrada.")
    conn.execute(
        "UPDATE users SET password_hash=?, must_change=0, failed_attempts=0, blocked=0, updated_at=? WHERE id=?",
        (hash_secret(new_password), _now(), user_id),
    )
    conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return public_user(row)


def set_admin_blocked(user_id, blocked):
    """Bloquea o desbloquea una cuenta de administración."""
    conn = _conn()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not row or row["role"] not in ROLES_ADMIN:
        conn.close()
        raise ValueError("Cuenta de administración no encontrada.")
    conn.execute(
        "UPDATE users SET blocked=?, failed_attempts=CASE WHEN ?=0 THEN 0 ELSE failed_attempts END, updated_at=? WHERE id=?",
        (1 if blocked else 0, 1 if blocked else 0, _now(), user_id),
    )
    if blocked:
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    conn.close()
    return public_user(row)


# ---------------------------------------------------------------------------
# Accesos de empleados
# ---------------------------------------------------------------------------

def _employee(conn, employee_id):
    return conn.execute("SELECT * FROM employees WHERE id=?", (employee_id,)).fetchone()


def _access_status(u):
    if not u:
        return {"status": "sin", "label": "Sin acceso"}
    if not u["is_active"]:
        status, label = "inactivo", "Inactivo"
    elif u["blocked"]:
        status, label = "bloqueado", "Bloqueado"
    elif u["must_change"]:
        status, label = "pendiente", "Pendiente"
    else:
        status, label = "activo", "Activo"
    return {
        "status": status,
        "label": label,
        "username": u["username"],
        "last_login_at": u["last_login_at"],
    }


def create_employee_access(employee_id):
    """Crea el acceso de un empleado activo con el PIN genérico 0000."""
    conn = _conn()
    emp = _employee(conn, employee_id)
    if not emp:
        conn.close()
        raise ValueError("Empleado no encontrado.")
    if emp["status"] != "Activo":
        conn.close()
        raise ValueError("Solo se puede crear acceso a empleados activos.")
    if not (emp["id_number"] or "").strip():
        conn.close()
        raise ValueError("El empleado no tiene cédula registrada; agregala antes de crear el acceso.")
    if conn.execute("SELECT 1 FROM users WHERE employee_id=?", (employee_id,)).fetchone():
        conn.close()
        raise ValueError("Este empleado ya tiene acceso.")
    key = username_key(emp["id_number"])
    if conn.execute("SELECT 1 FROM users WHERE username_key=?", (key,)).fetchone():
        conn.close()
        raise ValueError("La cédula de este empleado ya está registrada como usuario de otra cuenta.")
    now = _now()
    conn.execute("""
        INSERT INTO users (username, username_key, role, employee_id, display_name, password_hash,
                           must_change, is_active, blocked, created_at, updated_at)
        VALUES (?,?, 'empleado', ?, ?, ?, 1, 1, 0, ?, ?)
    """, (emp["id_number"].strip(), key, employee_id, emp["full_name"], hash_secret(PIN_GENERICO), now, now))
    conn.commit()
    conn.close()


def validate_employee_username(conn, employee_id, id_number):
    """Revisa si el usuario de acceso debe seguir la cédula actual.

    Devuelve None si el empleado no tiene acceso o si el usuario ya coincide.
    Devuelve el cambio pendiente (sin aplicarlo) cuando la cédula cambió.
    Lanza ValueError si la nueva cédula dejaría la cuenta sin usuario o si
    pertenece a otra cuenta.
    """
    u = conn.execute("SELECT * FROM users WHERE employee_id=?", (employee_id,)).fetchone()
    if not u:
        return None
    raw = (id_number or "").strip()
    if not raw:
        raise ValueError(
            "No puedes dejar sin cédula a un empleado que ya tiene acceso. "
            "Corrige la cédula o desactiva el acceso primero."
        )
    key = username_key(raw)
    if not key:
        raise ValueError("La cédula no es válida como usuario de acceso.")
    if key == u["username_key"] and raw == u["username"]:
        return None
    other = conn.execute(
        "SELECT 1 FROM users WHERE username_key=? AND id<>?", (key, u["id"])
    ).fetchone()
    if other:
        raise ValueError(
            "Esa cédula ya está registrada como usuario de otra cuenta. "
            "Revisa el número antes de guardar."
        )
    return {
        "user_id": u["id"],
        "old_username": u["username"],
        "username": raw,
        "username_key": key,
    }


def apply_employee_username(conn, change):
    """Aplica en users el cambio preparado por validate_employee_username."""
    if not change:
        return
    conn.execute(
        "UPDATE users SET username=?, username_key=?, updated_at=? WHERE id=?",
        (change["username"], change["username_key"], _now(), change["user_id"]),
    )


def update_employee_username(conn, employee_id, id_number):
    """Sincroniza de una vez el usuario de acceso con la cédula del empleado."""
    change = validate_employee_username(conn, employee_id, id_number)
    apply_employee_username(conn, change)
    return change


def sync_employee_usernames():
    """Corrige al iniciar los accesos cuya cédula se editó después de crearse.

    Solo toca usuarios de empleados con cédula registrada. Si la cédula nueva
    choca con otra cuenta, omite el cambio para no romper accesos existentes.
    Devuelve la lista de correcciones aplicadas.
    """
    conn = _conn()
    rows = conn.execute("""
        SELECT u.id, u.username, u.username_key, e.id_number
        FROM users u JOIN employees e ON e.id = u.employee_id
        WHERE u.role = 'empleado'
    """).fetchall()
    changes = []
    for r in rows:
        raw = (r["id_number"] or "").strip()
        key = username_key(raw)
        if not raw or not key or key == r["username_key"]:
            continue
        if conn.execute(
            "SELECT 1 FROM users WHERE username_key=? AND id<>?", (key, r["id"])
        ).fetchone():
            continue
        conn.execute(
            "UPDATE users SET username=?, username_key=?, updated_at=? WHERE id=?",
            (raw, key, _now(), r["id"]),
        )
        changes.append({
            "user_id": r["id"],
            "old_username": r["username"],
            "new_username": raw,
        })
    conn.commit()
    conn.close()
    return changes


def employee_access_detail(employee_id):
    conn = _conn()
    u = conn.execute("SELECT * FROM users WHERE employee_id=?", (employee_id,)).fetchone()
    if not u:
        conn.close()
        return {"status": "sin", "label": "Sin acceso", "sessions": 0}
    sessions = conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE user_id=? AND expires_at>?", (u["id"], _now())
    ).fetchone()[0]
    conn.close()
    info = _access_status(u)
    info.update({
        "sessions": int(sessions or 0),
        "failed_attempts": int(u["failed_attempts"] or 0),
        "created_at": u["created_at"],
        "must_change": bool(u["must_change"]),
        "is_active": bool(u["is_active"]),
        "blocked": bool(u["blocked"]),
    })
    return info


def reset_employee_pin(employee_id):
    """Vuelve el PIN a 0000, obliga a cambiarlo y cierra las sesiónes abiertas."""
    conn = _conn()
    emp = _employee(conn, employee_id)
    u = conn.execute("SELECT * FROM users WHERE employee_id=?", (employee_id,)).fetchone()
    if not emp or not u:
        conn.close()
        raise ValueError("Este empleado no tiene acceso creado.")
    if emp["status"] != "Activo":
        conn.close()
        raise ValueError("El empleado está inactivo; reactivalo antes de restablecer el PIN.")
    conn.execute("""
        UPDATE users SET password_hash=?, must_change=1, failed_attempts=0, blocked=0, updated_at=?
        WHERE id=?
    """, (hash_secret(PIN_GENERICO), _now(), u["id"]))
    conn.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
    conn.commit()
    conn.close()


def unlock_employee(employee_id):
    conn = _conn()
    u = conn.execute("SELECT * FROM users WHERE employee_id=?", (employee_id,)).fetchone()
    if not u:
        conn.close()
        raise ValueError("Este empleado no tiene acceso creado.")
    conn.execute(
        "UPDATE users SET failed_attempts=0, blocked=0, updated_at=? WHERE id=?",
        (_now(), u["id"]),
    )
    conn.commit()
    conn.close()


def close_employee_sessions(employee_id):
    conn = _conn()
    u = conn.execute("SELECT * FROM users WHERE employee_id=?", (employee_id,)).fetchone()
    if not u:
        conn.close()
        raise ValueError("Este empleado no tiene acceso creado.")
    conn.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
    conn.commit()
    conn.close()


def set_access_active(employee_id, active):
    conn = _conn()
    u = conn.execute("SELECT * FROM users WHERE employee_id=?", (employee_id,)).fetchone()
    if u:
        conn.execute(
            "UPDATE users SET is_active=?, updated_at=? WHERE id=?",
            (1 if active else 0, _now(), u["id"]),
        )
        if not active:
            conn.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        conn.commit()
    conn.close()


def sync_employee_access(employee_id, active):
    """Acompana la baja/reactivacion del empleado con su acceso."""
    set_access_active(employee_id, active)


def access_summary():
    conn = _conn()
    rows = conn.execute("""
        SELECT u.* FROM users u JOIN employees e ON e.id=u.employee_id
        WHERE u.role='empleado'
    """).fetchall()
    counts = {"activo": 0, "pendiente": 0, "bloqueado": 0, "inactivo": 0}
    for r in rows:
        counts[_access_status(r)["status"]] += 1
    sin_acceso = conn.execute("""
        SELECT COUNT(*) FROM employees e
        WHERE e.status='Activo'
          AND NOT EXISTS (SELECT 1 FROM users u WHERE u.employee_id=e.id)
    """).fetchone()[0]
    total_activos = conn.execute("SELECT COUNT(*) FROM employees WHERE status='Activo'").fetchone()[0]
    conn.close()
    return {
        "activo": counts["activo"],
        "pendiente": counts["pendiente"],
        "bloqueado": counts["bloqueado"],
        "inactivo": counts["inactivo"],
        "sin_acceso": int(sin_acceso or 0),
        "total_activos": int(total_activos or 0),
    }


# ---------------------------------------------------------------------------
# Sesiónes
# ---------------------------------------------------------------------------

def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def build_cookie(token, secure=False, clear=False):
    if clear:
        parts = [f"{SESSION_COOKIE}=", "Path=/", "HttpOnly", "SameSite=Lax", "Max-Age=0"]
    else:
        parts = [f"{SESSION_COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Lax",
                 f"Max-Age={SESSION_DAYS * 86400}"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def token_from_cookie(header):
    if not header:
        return None
    for part in header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == SESSION_COOKIE and value:
            return value.strip()
    return None


def create_session(user_id):
    token = secrets.token_urlsafe(32)
    now = datetime.now()
    conn = _conn()
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, created_at, last_seen_at, expires_at) VALUES (?,?,?,?,?)",
        (_token_hash(token), user_id, now.strftime("%Y-%m-%d %H:%M:%S"),
         now.strftime("%Y-%m-%d %H:%M:%S"),
         (now + timedelta(days=SESSION_DAYS)).strftime("%Y-%m-%d %H:%M:%S")),
    )
    conn.commit()
    conn.close()
    return token


def get_session(token):
    """Devuelve el usuario de la sesión y renueva el vencimiento (30 dias)."""
    if not token:
        return None
    th = _token_hash(token)
    conn = _conn()
    row = conn.execute("""
        SELECT u.*, s.expires_at AS session_expires
        FROM sessions s JOIN users u ON u.id=s.user_id
        WHERE s.token_hash=?
    """, (th,)).fetchone()
    if not row:
        conn.close()
        return None
    now = datetime.now()
    current = now.strftime("%Y-%m-%d %H:%M:%S")
    if row["session_expires"] <= current or not row["is_active"] or row["blocked"]:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (th,))
        conn.commit()
        conn.close()
        return None
    expires = (now + timedelta(days=SESSION_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("UPDATE sessions SET last_seen_at=?, expires_at=? WHERE token_hash=?", (current, expires, th))
    conn.commit()
    conn.close()
    return row


def delete_session(token):
    if not token:
        return
    conn = _conn()
    conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
    conn.commit()
    conn.close()


def delete_user_sessions(user_id, keep_token=None):
    """Cierra las sesiones del usuario; opcionalmente conserva la actual."""
    conn = _conn()
    if keep_token:
        conn.execute(
            "DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
            (user_id, _token_hash(keep_token)),
        )
    else:
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Inicio de sesión y cambio de PIN
# ---------------------------------------------------------------------------

def _register_failed_attempt(user_id, current_attempts):
    attempts = int(current_attempts or 0) + 1
    blocked = 1 if attempts >= MAX_INTENTOS else 0
    conn = _conn()
    conn.execute(
        "UPDATE users SET failed_attempts=?, blocked=?, updated_at=? WHERE id=?",
        (attempts, blocked, _now(), user_id),
    )
    conn.commit()
    conn.close()
    return attempts, blocked


def authenticate(username, password):
    """Valida usuario y contraseña.

    Devuelve (fila_usuario, None) si es correcto o (None, (mensaje, estado)).
    """
    key = username_key(username)
    if not key or not password:
        return None, ("Escribe tu usuario y contraseña.", 400)
    conn = _conn()
    row = conn.execute("SELECT * FROM users WHERE username_key=?", (key,)).fetchone()
    conn.close()
    if not row:
        return None, ("Usuario o contraseña incorrectos.", 401)
    if not row["is_active"]:
        return None, ("El acceso está desactivado. Contacta a la administración.", 403)
    if row["blocked"]:
        return None, ("La cuenta está bloqueada. Pide a la administración que la desbloquee.", 403)
    if not verify_secret(password, row["password_hash"]):
        attempts, blocked = _register_failed_attempt(row["id"], row["failed_attempts"])
        if blocked:
            return None, ("Cuenta bloqueada por 5 intentos fallidos. Pide a la administración que la desbloquee.", 403)
        return None, (f"Usuario o contraseña incorrectos. Intentos restantes: {MAX_INTENTOS - attempts}.", 401)
    conn = _conn()
    now = _now()
    conn.execute("UPDATE users SET failed_attempts=0, last_login_at=?, updated_at=? WHERE id=?",
                 (now, now, row["id"]))
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
    conn.close()
    return row, None


def change_password(user_row, current_password, new_password):
    """Cambia la contraseña de una cuenta de administración.

    Exige la contraseña actual y una nueva de mínimo 8 caracteres.
    El handler conserva la sesión actual y cierra las demás.
    """
    if not verify_secret(current_password, user_row["password_hash"]):
        raise ValueError("La contraseña actual no es correcta.")
    new_password = str(new_password or "")
    if len(new_password) < 8:
        raise ValueError("La nueva contraseña debe tener al menos 8 caracteres.")
    if new_password == str(current_password or ""):
        raise ValueError("La nueva contraseña debe ser diferente a la actual.")
    conn = _conn()
    conn.execute(
        "UPDATE users SET password_hash=?, must_change=0, updated_at=? WHERE id=?",
        (hash_secret(new_password), _now(), user_row["id"]),
    )
    conn.commit()
    conn.close()


def _normalize_employee_pin(new_pin):
    new_pin = str(new_pin or "").strip()
    if not re.fullmatch(r"\d{4}", new_pin):
        raise ValueError("El PIN debe tener exactamente 4 números.")
    if new_pin == PIN_GENERICO or len(set(new_pin)) == 1:
        raise ValueError("Elige un PIN diferente a 0000 y que no repita el mismo dígito.")
    return new_pin


def _check_pin_not_personal(emp, new_pin):
    if not emp:
        return
    ced = re.sub(r"\D", "", emp["id_number"] or "")
    if new_pin == ced or (len(ced) >= 4 and new_pin == ced[-4:]):
        raise ValueError("El PIN no puede ser tu cédula.")
    hire_year = (emp["hire_date"] or "")[:4]
    if hire_year and new_pin == hire_year:
        raise ValueError("El PIN no puede ser tu año de nacimiento o de ingreso.")


def set_employee_pin(employee_id, pin):
    """Asigna un PIN personal desde administración para empleados sin celular.

    El empleado queda listo para marcar en la estación fija con cédula + PIN,
    sin tener que cambiar el PIN genérico desde el portal móvil.
    """
    conn = _conn()
    emp = _employee(conn, employee_id)
    u = conn.execute("SELECT * FROM users WHERE employee_id=?", (employee_id,)).fetchone()
    if not emp or not u:
        conn.close()
        raise ValueError("Este empleado no tiene acceso creado.")
    if emp["status"] != "Activo":
        conn.close()
        raise ValueError("El empleado está inactivo; reactivalo antes de asignar el PIN.")
    if not u["is_active"]:
        conn.close()
        raise ValueError("El acceso está desactivado; actívalo antes de asignar el PIN.")
    new_pin = _normalize_employee_pin(pin)
    _check_pin_not_personal(emp, new_pin)
    conn.execute("""
        UPDATE users SET password_hash=?, must_change=0, failed_attempts=0, blocked=0, updated_at=?
        WHERE id=?
    """, (hash_secret(new_pin), _now(), u["id"]))
    conn.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
    conn.commit()
    conn.close()


def change_employee_pin(user_row, current_pin, new_pin):
    """Cambia el PIN de un empleado y exige reglas minimas de dificultad."""
    new_pin = _normalize_employee_pin(new_pin)
    if not verify_secret(current_pin, user_row["password_hash"]):
        attempts, blocked = _register_failed_attempt(user_row["id"], user_row["failed_attempts"])
        if blocked:
            raise ValueError("Cuenta bloqueada por 5 intentos fallidos. Pide a la administración que la desbloquee.")
        raise ValueError(f"El PIN actual no es correcto. Intentos restantes: {MAX_INTENTOS - attempts}.")
    conn = _conn()
    emp = conn.execute("SELECT * FROM employees WHERE id=?", (user_row["employee_id"],)).fetchone()
    _check_pin_not_personal(emp, new_pin)
    conn.execute("""
        UPDATE users SET password_hash=?, must_change=0, failed_attempts=0, updated_at=?
        WHERE id=?
    """, (hash_secret(new_pin), _now(), user_row["id"]))
    conn.commit()
    conn.close()
