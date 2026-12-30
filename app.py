# -*- coding: utf-8 -*-
"""Programa de control de personal y horario - Huevos El Granjero."""
import base64
import csv
import io
import json
import mimetypes
import os
import re
import sqlite3
import struct
import threading
import time
import unicodedata
import zipfile
import zlib
from datetime import datetime, date, timedelta

import openpyxl

import auth
import marcacion

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("ASISTENCIA_DB") or os.path.join(BASE_DIR, "control_horario.db")
STATIC_DIR = os.path.join(BASE_DIR, "static")
auth.configure(DB_PATH)
marcacion.configure(DB_PATH)

OLD_ABSENCE_NAME = "Permiso con goce"
NEW_ABSENCE_NAME = "Remunerado"

OLD_JUSTIFIED_NAME = "Falta justificada"

ABSENCE_TYPES = [
    ("Ninguna", "No", "Asistencia normal.", 0),
    (NEW_ABSENCE_NAME, "No",
     "SE PAGA SOLO EL MINIMO ($58.363,50/dia), sin auxilio ni bono: descuento $26.636,50/dia. Incluye Falta justificada.", 1),
    ("Permiso no remunerado", "No",
     "SE DESCUENTA EL DIA COMPLETO segun el grupo: planta $85.000 (sueldo minimo + auxilio + bono); en periodo de prueba el valor del dia del cargo ($70.000 auxiliar / $80.000 conductor).", 0),
    ("Falta injustificada", "No",
     "SANCION: se descuenta el dia completo segun el grupo. En planta se suma 1 dominical por semana (lunes a domingo) con al menos una sancion.", 1),
    ("Vacaciones", "Si",
     "SE PAGA AL MINIMO ($58.363,50/dia), sin auxilio ni bono. Derecho legal: 15 dias habiles al ano (art. 186 CST).", 1),
    ("Incapacidad", "Si",
     "Se paga 2/3 del salario, nunca menos del minimo (art. 227 CST, CC C-543/2007), sin auxilio ni bono.", 1),
    ("Retardo", "Si", "SE DESCUENTA POR HORAS: desde la entrada programada (07:00 si no se indica otra).", 0),
    ("Salida anticipada", "Si", "SE DESCUENTA POR HORAS: faltan para completar las 12 h de la jornada.", 0),
    ("Descanso / Festivo", "No",
     "Sin asistencia no descuenta. Si se trabaja, genera pago adicional: planta $52.527; prueba 1 dia del cargo.", 0),
    ("Descanso autorizado", "No",
     "Dia pagado como normal: el personal descansa. No descuenta ni genera falta.", 0),
    ("Suspension", "No",
     "SANCION: se descuenta el dia completo segun el grupo. En planta se suma 1 dominical por semana (lunes a domingo) con al menos una sancion.", 1),
]

# Sanciones: cada dia registrado cuesta un dia completo. En planta se suma
# exactamente 1 dominical por semana (lunes a domingo) con al menos una sancion.
SANCTION_TYPES = {"Falta injustificada", "Suspension"}
# Tipos en que el dia se paga al minimo, pero no genera auxilio ni bono.
MINIMUM_ONLY_TYPES = {NEW_ABSENCE_NAME, "Vacaciones", "Incapacidad"}
# Tipos que no generan sueldo, auxilio ni bono.
UNPAID_TYPES = {"Permiso no remunerado"} | SANCTION_TYPES
# Novedades de dia completo que reemplazan el inicio de jornada de un conductor
# (Descanso / Festivo queda fuera: un conductor puede trabajar un festivo).
FULL_DAY_ABSENCE_TYPES = MINIMUM_ONLY_TYPES | UNPAID_TYPES

# Novedades que deben tener soporte para poder validarse en nomina.
DOCUMENT_REQUIRED_TYPES = {t[0] for t in ABSENCE_TYPES if t[3]}

# Jornada laboral unica vigente: todos trabajan 12 horas.
WORKDAY_HOURS = 12.0

# Salario minimo 2026 (SMMLV $1.750.905 / 30 dias) y entrada general.
MIN_MONTHLY_SALARY = 1750905.0
MIN_DAILY_SALARY = round(MIN_MONTHLY_SALARY / 30.0, 2)
DEFAULT_ENTRY_TIME = "07:00"
# Minutos de gracia: entrar despues de este margen genera Retardo (minutos exactos).
LATE_GRACE_MINUTES = 15
INCAPACITY_RATE = 2.0 / 3.0

# Auxilio de transporte y bono no prestacional del personal de planta.
TRANSPORT_MONTHLY = 249095.00
TRANSPORT_DAILY = round(TRANSPORT_MONTHLY / 30.0, 2)
BONUS_MONTHLY = 550000.00
BONUS_DAILY = round(BONUS_MONTHLY / 30.0, 2)
PLANT_DAILY_TOTAL = round(MIN_DAILY_SALARY + TRANSPORT_DAILY + BONUS_DAILY, 2)

# Aportes legales del empleado: 4% salud + 4% pension sobre el IBC (solo minimo).
HEALTH_RATE = 0.04
PENSION_RATE = 0.04
IBC_MONTHLY = MIN_MONTHLY_SALARY
HEALTH_MONTHLY = round(IBC_MONTHLY * HEALTH_RATE, 2)
PENSION_MONTHLY = round(IBC_MONTHLY * PENSION_RATE, 2)
HEALTH_DAILY = round(HEALTH_MONTHLY / 30.0, 2)
PENSION_DAILY = round(PENSION_MONTHLY / 30.0, 2)

# Pago por dia domingo/festivo trabajado.
FESTIVE_BONUS_PLANT = 52527.00
# Sancion: 1 dominical adicional por cada semana con al menos una sancion.
SANCTION_EXTRA_DAYS = 1

# Montos fijos del bono por cumplimiento (puestos 1 a 5). Se pagan en la
# segunda quincena del mes, cuando ya se puede calcular el ranking completo.
BONUS_POSITION_AMOUNTS = {1: 170000.0, 2: 130000.0, 3: 90000.0, 4: 70000.0, 5: 40000.0}

# Festivos de Colombia (Ley 51 de 1983, Ley Emiliani y Ley 2578 de 2026) de
# 2026 a 2040. Se calculan por año: los fijos quedan en su fecha, los de Ley
# Emiliani se trasladan al lunes siguiente y los de Semana Santa dependen del
# Domingo de Resurrección. La Ley 2578 de 2026 agregó el 9 de julio (Nuestra
# Señora del Rosario de Chiquinquirá), también trasladable al lunes siguiente.
# El administrador puede cargarlos y agregar o quitar fechas.
HOLIDAY_YEAR_START = 2026
HOLIDAY_YEAR_END = 2040


def easter_sunday(year):
    """Domingo de Resurrección (algoritmo gregoriano anónimo de Butcher)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def following_monday(day):
    """Lunes siguiente (o el mismo día si ya es lunes), Ley Emiliani."""
    return day + timedelta(days=(7 - day.weekday()) % 7)


def colombia_holidays(start_year=HOLIDAY_YEAR_START, end_year=HOLIDAY_YEAR_END):
    """Lista cronológica de (AAAA-MM-DD, nombre) de festivos de Colombia."""
    result = []
    for year in range(start_year, end_year + 1):
        easter = easter_sunday(year)
        entries = [
            (date(year, 1, 1), "Año Nuevo"),
            (following_monday(date(year, 1, 6)), "Reyes Magos"),
            (following_monday(date(year, 3, 19)), "San José"),
            (easter - timedelta(days=3), "Jueves Santo"),
            (easter - timedelta(days=2), "Viernes Santo"),
            (date(year, 5, 1), "Día del Trabajo"),
            (easter + timedelta(days=43), "Ascensión del Señor"),
            (easter + timedelta(days=64), "Corpus Christi"),
            (easter + timedelta(days=71), "Sagrado Corazón"),
            (following_monday(date(year, 6, 29)), "San Pedro y San Pablo"),
            (following_monday(date(year, 7, 9)), "Nuestra Señora del Rosario de Chiquinquirá"),
            (date(year, 7, 20), "Independencia de Colombia"),
            (date(year, 8, 7), "Batalla de Boyacá"),
            (following_monday(date(year, 8, 15)), "Asunción de la Virgen"),
            (following_monday(date(year, 10, 12)), "Día de la Raza"),
            (following_monday(date(year, 11, 1)), "Todos los Santos"),
            (following_monday(date(year, 11, 11)), "Independencia de Cartagena"),
            (date(year, 12, 8), "Inmaculada Concepción"),
            (date(year, 12, 25), "Navidad"),
        ]
        for day, name in entries:
            result.append((day.isoformat(), name))
    # Si dos celebraciones caen el mismo lunes (p. ej. Sagrado Corazón y San
    # Pedro y San Pablo en 2030 y 2038), se unen en una sola fecha.
    merged = {}
    for ds, name in result:
        merged[ds] = f"{merged[ds]} / {name}" if ds in merged else name
    return sorted(merged.items())


COLOMBIA_HOLIDAYS = colombia_holidays()

# Descuentos manuales por motivo (pestaña "Descuentos"). Los préstamos ya no
# son un descuento manual: se registran en el módulo de préstamos con cuotas.
LOAN_REASON = "Préstamos"
DISCOUNT_REASONS = ["Rotura", "Compra de huevo", "Vales", "Otro"]
DISCOUNT_REASON_KEYS = {r.lower(): r for r in DISCOUNT_REASONS}
# Razon social que se imprime en el formato de préstamo.
LOAN_COMPANY_NAME = "INVERSIONES AVICOLA EL GRANJERO SAS"
LOAN_FREQUENCIES = {"quincenal": "Quincenal", "mensual": "Mensual"}

# Etiquetas legibles para la pestana Historial.
HISTORY_ENTITY_LABELS = {
    "employee": "Empleados", "attendance": "Asistencia y novedades", "permission": "Permisos",
    "discount": "Descuentos", "loan": "Préstamos", "weekly_payment": "Pago semanal (anterior)",
    "probation_payment": "Pago prueba (por días)", "bonus": "Bonos",
    "bonus_position": "Puestos de bono", "period": "Cierre de quincena",
    "payroll_values": "Valores de nómina", "holiday": "Festivos",
    "work_center": "Sedes de marcación", "user": "Cuentas de administración",
    "access": "Accesos de empleados", "auth": "Sesiones", "mark": "Marcaciones",
    "arrival": "Llegadas y puntualidad", "history": "Historial", "system": "Sistema",
}
HISTORY_ACTION_LABELS = {
    "create": "Creó", "update": "Editó", "delete": "Eliminó", "deactivate": "Dio de baja",
    "reactivate": "Reincorporó", "promotion_to_plant": "Pasó a planta",
    "sync_username": "Sincronizó usuario de acceso",
    "settlement_debt": "Registró saldo a liquidación", "pay": "Registró pago",
    "payment": "Registró pago", "payment_close": "Descontó cuota al cerrar quincena",
    "cancel": "Anuló", "range": "Registró permiso", "day": "Registró permiso",
    "skipped": "Omitió días no laborales", "close": "Cerró quincena",
    "festive_work": "Registró domingo/festivo trabajado",
    "festive_update": "Editó domingo/festivo trabajado",
    "festive_delete": "Eliminó domingo/festivo trabajado",
    "batch_save": "Guardó registros", "clear_auto_absences": "Quitó faltas automáticas",
    "auto_absence": "Generó faltas automáticas", "rest_day_all": "Marcó descanso",
    "load_co": "Cargó festivos de Colombia", "auto": "Asignó automáticamente",
    "apply_employees": "Aplicó valores a empleados", "login": "Inició sesión",
    "logout": "Cerró sesión", "change_password": "Cambió contraseña",
    "change_pin": "Cambió PIN", "reset_pin": "Restableció PIN", "set_pin": "Asignó PIN",
    "unlock": "Desbloqueó cuenta", "close_sessions": "Cerró sesiones",
    "activate": "Activó", "create_admin": "Creó cuenta de administración",
    "block_admin": "Bloqueó cuenta", "unblock_admin": "Desbloqueó cuenta",
    "reset_password": "Restableció contraseña", "edit": "Editó registro del historial",
}

# Grupos de nomina.
GROUP_PLANT = "planta"
GROUP_PROBATION = "prueba"
PROBATION_GROUPS = {GROUP_PLANT, GROUP_PROBATION}

# Sueldos de referencia por jornada (los mismos que usa "Asignar salarios automaticos").
SALARY_8H = MIN_DAILY_SALARY
TRANSPORT_8H = TRANSPORT_MONTHLY
SALARY_12H = MIN_DAILY_SALARY
TRANSPORT_12H = TRANSPORT_MONTHLY

# Cargos en periodo de prueba: se pagan por dia laborado, sin auxilio, sin bono
# y sin aportes. El pase a planta ahora es manual (boton en la pestana de prueba).
PROBATION_ROLES = {
    "Auxiliar de bodega en periodo de prueba": {
        "normal": "Auxiliar de Bodega", "daily": 70000.0,
        "value_key": "probation_aux_daily",
        "transport": 0.0, "ask_hours": False
    },
    "Conductor en periodo de prueba": {
        "normal": "Conductor", "daily": 80000.0,
        "value_key": "probation_driver_daily",
        "transport": 0.0, "ask_hours": False
    },
    # Personal antiguo de bodega que se sigue pagando por dia en la pestana de
    # periodo de prueba. La tarifa es editable por ano en Valores de nomina
    # (valor base 2026: $85.000 por dia).
    "Aux. Bodega Antiguo": {
        "normal": "Auxiliar de Bodega", "daily": 85000.0,
        "value_key": "probation_legacy_daily",
        "transport": 0.0, "ask_hours": False
    },
}
BASE_POSITIONS = ["Auxiliar de Bodega", "Conductor", "Asistente Administrativo"] + list(PROBATION_ROLES)


def now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def fmt_date_dmy(iso):
    """Fecha ISO (AAAA-MM-DD) como dd/mm/aaaa para mensajes al usuario."""
    try:
        return date.fromisoformat(str(iso)[:10]).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return str(iso or "")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


PAYROLL_VALUES_YEAR_MIN = 2026
PAYROLL_VALUES_YEAR_MAX = 2040


def year_from_dateish(value, default=None):
    """Ano (int) de una fecha ISO, del mes AAAA-MM o el actual si no llega."""
    if value not in (None, ""):
        try:
            return int(str(value)[:4])
        except (TypeError, ValueError):
            pass
    return default or date.today().year


def _row_value(row, key, default=None):
    """Valor de una columna sqlite3.Row sin fallar si la columna no existe."""
    if row is None:
        return default
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return default if value is None else value


def probation_rate_for(position, year=None):
    """Tarifa diaria del cargo en periodo de prueba para el ano indicado."""
    cfg = probation_info(position)
    if not cfg:
        return None
    key = cfg.get("value_key")
    if key:
        pv = payroll_values(year)
        return float(pv.get(key, cfg["daily"]))
    return float(cfg["daily"])


def probation_employee_daily(emp, work_date=None):
    """Tarifa diaria de un empleado en periodo de prueba (o antes de su pase).

    Si la ficha conserva promotion_from_daily (empleado que paso a planta), se
    usa esa tarifa historica para sus dias de prueba. Si sigue en prueba, se usa
    la tarifa configurada del ano de la fecha (o la de su ficha como respaldo).
    """
    try:
        promo_daily = float(emp["promotion_from_daily"] or 0)
    except (KeyError, IndexError, TypeError):
        promo_daily = 0.0
    try:
        promo_date = emp["promotion_date"]
    except (KeyError, IndexError):
        promo_date = None
    if promo_daily and promo_date:
        return promo_daily
    rate = probation_rate_for(emp["position"] if "position" in emp.keys() else "", work_date)
    if rate:
        return rate
    try:
        return float(emp["daily_salary"] or 0)
    except (KeyError, IndexError, TypeError):
        return 0.0


def payroll_values(year=None, conn=None):
    """Valores vigentes de nomina para un ano (o el ano actual).

    Si el ano pedido no esta configurado en `payroll_values`, se usan los del
    ultimo ano anterior configurado; si la tabla no existe o esta vacia, los
    valores base de 2026 definidos en este archivo.
    """
    req_year = year_from_dateish(year)
    own = conn is None
    row = None
    try:
        if own:
            conn = get_conn()
        row = conn.execute("SELECT * FROM payroll_values WHERE year=?", (req_year,)).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM payroll_values WHERE year<? ORDER BY year DESC LIMIT 1",
                (req_year,),
            ).fetchone()
        if row is None:
            row = conn.execute("SELECT * FROM payroll_values ORDER BY year ASC LIMIT 1").fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        if own and conn is not None:
            conn.close()
    default_prob_aux = PROBATION_ROLES["Auxiliar de bodega en periodo de prueba"]["daily"]
    default_prob_driver = PROBATION_ROLES["Conductor en periodo de prueba"]["daily"]
    default_prob_legacy = PROBATION_ROLES["Aux. Bodega Antiguo"]["daily"]
    if row is not None:
        source_year = int(row["year"])
        min_monthly = float(row["min_monthly_salary"])
        transport_monthly = float(row["transport_monthly"])
        bonus_monthly = float(row["bonus_monthly"])
        festive = float(row["festive_bonus_plant"])
        probation_aux = float(_row_value(row, "probation_aux_daily", default_prob_aux))
        probation_driver = float(_row_value(row, "probation_driver_daily", default_prob_driver))
        probation_legacy = float(_row_value(row, "probation_legacy_daily", default_prob_legacy))
    else:
        source_year = 2026
        min_monthly, transport_monthly = MIN_MONTHLY_SALARY, TRANSPORT_MONTHLY
        bonus_monthly, festive = BONUS_MONTHLY, FESTIVE_BONUS_PLANT
        probation_aux, probation_driver = default_prob_aux, default_prob_driver
        probation_legacy = default_prob_legacy
    min_daily = round(min_monthly / 30.0, 2)
    transport_daily = round(transport_monthly / 30.0, 2)
    bonus_daily = round(bonus_monthly / 30.0, 2)
    health_monthly = round(min_monthly * HEALTH_RATE, 2)
    pension_monthly = round(min_monthly * PENSION_RATE, 2)
    return {
        "year": req_year,
        "source_year": source_year,
        "configured": source_year == req_year,
        "min_monthly_salary": min_monthly,
        "min_daily_salary": min_daily,
        "transport_monthly": transport_monthly,
        "transport_daily": transport_daily,
        "bonus_monthly": bonus_monthly,
        "bonus_daily": bonus_daily,
        "festive_bonus_plant": festive,
        "plant_daily_total": round(min_daily + transport_daily + bonus_daily, 2),
        "health_monthly": health_monthly,
        "pension_monthly": pension_monthly,
        "health_daily": round(health_monthly / 30.0, 2),
        "pension_daily": round(pension_monthly / 30.0, 2),
        "probation_aux_daily": probation_aux,
        "probation_driver_daily": probation_driver,
        "probation_legacy_daily": probation_legacy,
    }


def init_db():
    conn = get_conn()
    c = conn.cursor()
    c.execute("""
    CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE,
        full_name TEXT NOT NULL,
        position TEXT,
        hire_date TEXT,
        daily_salary REAL NOT NULL DEFAULT 0,
        workday_hours REAL NOT NULL DEFAULT 12,
        rest_day TEXT,
        status TEXT NOT NULL DEFAULT 'Activo',
        termination_date TEXT,
        termination_reason TEXT,
        id_number TEXT,
        phone TEXT,
        emergency_contact TEXT,
        emergency_phone TEXT,
        notes TEXT,
        transport_allowance REAL NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS absence_types (
        name TEXT PRIMARY KEY,
        discounts TEXT NOT NULL,
        notes TEXT,
        requires_document INTEGER DEFAULT 0
    )
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS attendance (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        work_date TEXT NOT NULL,
        entry_time TEXT,
        exit_time TEXT,
        meal_hours REAL DEFAULT 1,
        workday_hours REAL,
        worked_hours REAL DEFAULT 0,
        non_worked_hours REAL DEFAULT 0,
        absence_type TEXT DEFAULT 'Ninguna',
        discounts TEXT DEFAULT 'No',
        discounted_hours REAL DEFAULT 0,
        discounted_days REAL DEFAULT 0,
        discounted_amount REAL NOT NULL DEFAULT 0,
        attachment_path TEXT,
        observation TEXT,
        scheduled_entry TEXT,
        alert TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(employee_id, work_date),
        FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS bonuses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        bonus_date TEXT NOT NULL,
        concept TEXT,
        amount REAL NOT NULL DEFAULT 0,
        authorized_by TEXT,
        observation TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS arrival_compliance (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        record_date TEXT NOT NULL,
        expected_time TEXT,
        actual_time TEXT,
        minutes_late INTEGER DEFAULT 0,
        on_time INTEGER DEFAULT 0,
        bonus_amount REAL DEFAULT 0,
        tolerance_minutes INTEGER DEFAULT 0,
        notes TEXT,
        status TEXT DEFAULT 'no_cumple',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(employee_id, record_date),
        FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS bonus_positions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        period TEXT NOT NULL,
        position INTEGER NOT NULL,
        amount REAL NOT NULL DEFAULT 0,
        notes TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS discounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        work_date TEXT NOT NULL,
        reason TEXT NOT NULL,
        custom_reason TEXT,
        amount REAL NOT NULL DEFAULT 0,
        notes TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        entity_type TEXT NOT NULL,
        entity_id INTEGER,
        action TEXT NOT NULL,
        details TEXT,
        created_at TEXT NOT NULL
    )
    """)
    try:
        c.execute("ALTER TABLE absence_types ADD COLUMN requires_document INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    # Auditoría por usuario: las filas antiguas quedan con user_id NULL.
    try:
        c.execute("ALTER TABLE history ADD COLUMN user_id INTEGER")
    except sqlite3.OperationalError:
        pass
    # Renombre del tipo "Permiso con goce" a "Remunerado" (migra datos existentes).
    if c.execute("SELECT 1 FROM absence_types WHERE name=?", (OLD_ABSENCE_NAME,)).fetchone():
        if c.execute("SELECT 1 FROM absence_types WHERE name=?", (NEW_ABSENCE_NAME,)).fetchone():
            c.execute("DELETE FROM absence_types WHERE name=?", (OLD_ABSENCE_NAME,))
        else:
            c.execute("UPDATE absence_types SET name=? WHERE name=?",
                      (NEW_ABSENCE_NAME, OLD_ABSENCE_NAME))
    c.execute("UPDATE attendance SET absence_type=? WHERE absence_type=?",
              (NEW_ABSENCE_NAME, OLD_ABSENCE_NAME))
    for old_text, new_text in (
        ("Permiso con goce", "Remunerado"),
        ("permiso con goce", "remunerado"),
        ("permisos con goce", "remunerados"),
    ):
        c.execute("UPDATE history SET details=REPLACE(details, ?, ?) WHERE details LIKE ?",
                  (old_text, new_text, f"%{old_text}%"))
    try:
        c.execute("ALTER TABLE arrival_compliance ADD COLUMN status TEXT DEFAULT 'no_cumple'")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE attendance ADD COLUMN scheduled_entry TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        c.execute("ALTER TABLE employees ADD COLUMN pay_group TEXT DEFAULT 'planta'")
    except sqlite3.OperationalError:
        pass
    # Hora de entrada programada por empleado y origen automatico de la novedad.
    for ddl in (
        "ALTER TABLE employees ADD COLUMN entry_time TEXT DEFAULT '07:00'",
        "ALTER TABLE employees ADD COLUMN exit_time TEXT",
        "ALTER TABLE employees ADD COLUMN work_days TEXT DEFAULT 'L-S'",
        "ALTER TABLE employees ADD COLUMN meal_minutes INTEGER DEFAULT 60",
        "ALTER TABLE employees ADD COLUMN bonus_monthly REAL DEFAULT 550000",
        # Seguridad social: texto libre opcional para la ficha y el PDF de nomina.
        "ALTER TABLE employees ADD COLUMN eps TEXT",
        "ALTER TABLE employees ADD COLUMN pension_fund TEXT",
        "ALTER TABLE attendance ADD COLUMN origin TEXT",
        # Auditoria de la ultima edicion manual: usuario y fecha/hora.
        "ALTER TABLE attendance ADD COLUMN updated_by INTEGER",
        "ALTER TABLE attendance ADD COLUMN manual_edited_at TEXT",
    ):
        try:
            c.execute(ddl)
        except sqlite3.OperationalError:
            pass
    # v0.16.0: fecha efectiva del pase a planta y datos del cargo anterior.
    # La nómina prorratea la quincena entre prueba y planta con estas columnas.
    for ddl in (
        "ALTER TABLE employees ADD COLUMN promotion_date TEXT",
        "ALTER TABLE employees ADD COLUMN promotion_from_position TEXT",
        "ALTER TABLE employees ADD COLUMN promotion_from_daily REAL",
        "ALTER TABLE employees ADD COLUMN promotion_notes TEXT",
    ):
        try:
            c.execute(ddl)
        except sqlite3.OperationalError:
            pass
    try:
        c.execute("ALTER TABLE attendance ADD COLUMN festive_bonus REAL NOT NULL DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    c.execute("""CREATE TABLE IF NOT EXISTS weekly_payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        week_start TEXT NOT NULL,
        amount REAL NOT NULL DEFAULT 0,
        details TEXT,
        paid_at TEXT NOT NULL,
        UNIQUE(employee_id, week_start),
        FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )""")
    try:
        c.execute("ALTER TABLE weekly_payments ADD COLUMN migrated INTEGER NOT NULL DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    # Pagos individuales de periodo de prueba: se registran los dias
    # seleccionados en el calendario (uno o varios por empleado). Un dia solo
    # se puede pagar una vez (UNIQUE employee_id, work_date).
    c.execute("""CREATE TABLE IF NOT EXISTS probation_payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        payment_date TEXT NOT NULL,
        days_count INTEGER NOT NULL DEFAULT 0,
        daily_rate REAL NOT NULL DEFAULT 0,
        gross_amount REAL NOT NULL DEFAULT 0,
        discount_amount REAL NOT NULL DEFAULT 0,
        amount REAL NOT NULL DEFAULT 0,
        notes TEXT,
        legacy_weekly_id INTEGER,
        created_by INTEGER,
        created_at TEXT NOT NULL,
        FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_probation_payments_emp
        ON probation_payments(employee_id, payment_date)""")
    c.execute("""CREATE TABLE IF NOT EXISTS probation_payment_days (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        payment_id INTEGER NOT NULL,
        employee_id INTEGER NOT NULL,
        work_date TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'normal',
        daily_rate REAL NOT NULL DEFAULT 0,
        discount_amount REAL NOT NULL DEFAULT 0,
        amount REAL NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        UNIQUE(employee_id, work_date),
        FOREIGN KEY(payment_id) REFERENCES probation_payments(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_probation_payment_days_pago
        ON probation_payment_days(payment_id)""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_probation_payment_days_emp
        ON probation_payment_days(employee_id, work_date)""")
    for ddl in (
        "ALTER TABLE history ADD COLUMN original_details TEXT",
        "ALTER TABLE history ADD COLUMN edited_by INTEGER",
        "ALTER TABLE history ADD COLUMN edited_at TEXT",
    ):
        try:
            c.execute(ddl)
        except sqlite3.OperationalError:
            pass
    c.execute("""CREATE TABLE IF NOT EXISTS schema_meta (
        key TEXT PRIMARY KEY,
        value TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS holidays (
        holiday_date TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""")
    # Fechas en las que el administrador quito o corrigio una falta automatica:
    # el vigilante no la vuelve a generar para ese empleado y dia.
    c.execute("""CREATE TABLE IF NOT EXISTS auto_absence_skips (
        employee_id INTEGER NOT NULL,
        work_date TEXT NOT NULL,
        reason TEXT,
        created_by INTEGER,
        created_at TEXT NOT NULL,
        PRIMARY KEY (employee_id, work_date)
    )""")
    # Historial de vinculaciones: cada ingreso o reincorporacion abre un periodo.
    # La nomina y los reportes usan estas fechas para incluir o excluir al
    # empleado y para prorratear la quincena de ingreso, retiro o reingreso.
    c.execute("""CREATE TABLE IF NOT EXISTS employment_periods (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        start_date TEXT NOT NULL,
        end_date TEXT,
        end_reason TEXT,
        kind TEXT NOT NULL DEFAULT 'ingreso',
        notes TEXT,
        created_by INTEGER,
        created_at TEXT NOT NULL,
        FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_employment_periods_emp
        ON employment_periods(employee_id, start_date)""")
    # Prestamos: una fila por prestamo y una por cuota programada. La cuota se
    # descuenta en la nomina de su periodo (AAAA-MM-Q1/Q2), se puede pagar
    # manualmente o se marca pagada automaticamente al cerrar la quincena.
    c.execute("""CREATE TABLE IF NOT EXISTS loans (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        concept TEXT,
        request_date TEXT,
        approval_date TEXT,
        start_date TEXT,
        disbursed_amount REAL NOT NULL DEFAULT 0,
        frequency TEXT NOT NULL DEFAULT 'quincenal',
        installments_count INTEGER NOT NULL DEFAULT 1,
        installment_amount REAL NOT NULL DEFAULT 0,
        first_payment_date TEXT,
        notes TEXT,
        attachment_path TEXT,
        status TEXT NOT NULL DEFAULT 'activo',
        settled_amount REAL NOT NULL DEFAULT 0,
        settled_at TEXT,
        closed_at TEXT,
        created_by INTEGER,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_loans_employee
        ON loans(employee_id, status)""")
    c.execute("""CREATE TABLE IF NOT EXISTS loan_installments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        loan_id INTEGER NOT NULL,
        number INTEGER NOT NULL,
        period TEXT NOT NULL,
        due_date TEXT,
        amount REAL NOT NULL DEFAULT 0,
        paid_amount REAL NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'pendiente',
        payment_origin TEXT,
        paid_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(loan_id, number),
        FOREIGN KEY(loan_id) REFERENCES loans(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_loan_installments_period
        ON loan_installments(period, status)""")
    c.execute("""CREATE TABLE IF NOT EXISTS loan_payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        loan_id INTEGER NOT NULL,
        installment_id INTEGER,
        payment_date TEXT NOT NULL,
        amount REAL NOT NULL DEFAULT 0,
        payment_type TEXT NOT NULL DEFAULT 'cuota',
        period TEXT,
        method TEXT,
        notes TEXT,
        attachment_path TEXT,
        created_by INTEGER,
        created_at TEXT NOT NULL,
        FOREIGN KEY(loan_id) REFERENCES loans(id) ON DELETE CASCADE,
        FOREIGN KEY(installment_id) REFERENCES loan_installments(id) ON DELETE SET NULL
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_loan_payments_loan
        ON loan_payments(loan_id, payment_date)""")
    for ddl in (
        "ALTER TABLE loans ADD COLUMN settled_amount REAL NOT NULL DEFAULT 0",
        "ALTER TABLE loans ADD COLUMN settled_at TEXT",
        "ALTER TABLE loans ADD COLUMN closed_at TEXT",
        "ALTER TABLE loan_installments ADD COLUMN payment_origin TEXT",
    ):
        try:
            c.execute(ddl)
        except sqlite3.OperationalError:
            pass
    # Valores de nomina por ano (SMMLV, auxilio, bono, festivo de planta y
    # tarifas diarias de periodo de prueba). 2026 se siembra con los valores base;
    # los demas anos se configuran en la app.
    c.execute("""CREATE TABLE IF NOT EXISTS payroll_values (
        year INTEGER PRIMARY KEY,
        min_monthly_salary REAL NOT NULL,
        transport_monthly REAL NOT NULL,
        bonus_monthly REAL NOT NULL,
        festive_bonus_plant REAL NOT NULL,
        probation_aux_daily REAL NOT NULL DEFAULT 70000,
        probation_driver_daily REAL NOT NULL DEFAULT 80000,
        probation_legacy_daily REAL NOT NULL DEFAULT 85000,
        updated_by INTEGER,
        updated_at TEXT
    )""")
    for ddl in (
        "ALTER TABLE payroll_values ADD COLUMN probation_aux_daily REAL NOT NULL DEFAULT 70000",
        "ALTER TABLE payroll_values ADD COLUMN probation_driver_daily REAL NOT NULL DEFAULT 80000",
        "ALTER TABLE payroll_values ADD COLUMN probation_legacy_daily REAL NOT NULL DEFAULT 85000",
    ):
        try:
            c.execute(ddl)
        except sqlite3.OperationalError:
            pass
    default_prob_aux = PROBATION_ROLES["Auxiliar de bodega en periodo de prueba"]["daily"]
    default_prob_driver = PROBATION_ROLES["Conductor en periodo de prueba"]["daily"]
    default_prob_legacy = PROBATION_ROLES["Aux. Bodega Antiguo"]["daily"]
    c.execute("""UPDATE payroll_values SET probation_aux_daily=? WHERE probation_aux_daily IS NULL OR probation_aux_daily<=0""",
              (default_prob_aux,))
    c.execute("""UPDATE payroll_values SET probation_driver_daily=? WHERE probation_driver_daily IS NULL OR probation_driver_daily<=0""",
              (default_prob_driver,))
    c.execute("""UPDATE payroll_values SET probation_legacy_daily=? WHERE probation_legacy_daily IS NULL OR probation_legacy_daily<=0""",
              (default_prob_legacy,))
    c.execute("""INSERT OR IGNORE INTO payroll_values
        (year, min_monthly_salary, transport_monthly, bonus_monthly, festive_bonus_plant,
         probation_aux_daily, probation_driver_daily, probation_legacy_daily, updated_at)
        VALUES (2026,?,?,?,?,?,?,?,?)""",
              (MIN_MONTHLY_SALARY, TRANSPORT_MONTHLY, BONUS_MONTHLY, FESTIVE_BONUS_PLANT,
               default_prob_aux, default_prob_driver, default_prob_legacy, now_iso()))

    # v0.14.0+: Falta justificada se unifica con Remunerado.
    c.execute("UPDATE attendance SET absence_type=?, updated_at=? WHERE absence_type=?",
              (NEW_ABSENCE_NAME, now_iso(), OLD_JUSTIFIED_NAME))
    c.execute("DELETE FROM absence_types WHERE name=?", (OLD_JUSTIFIED_NAME,))
    for old_text, new_text in (
        ("Falta justificada", "Remunerado"),
        ("falta justificada", "remunerado"),
        ("permiso con goce", "remunerado"),
    ):
        c.execute("UPDATE history SET details=REPLACE(details, ?, ?) WHERE details LIKE ?",
                  (old_text, new_text, f"%{old_text}%"))
    for name, disc, notes, needs_doc in ABSENCE_TYPES:
        c.execute("""INSERT INTO absence_types (name, discounts, notes, requires_document) VALUES (?,?,?,?)
            ON CONFLICT(name) DO UPDATE SET discounts=excluded.discounts, notes=excluded.notes,
            requires_document=excluded.requires_document""",
                  (name, disc, notes, needs_doc))

    # v0.14.0: grupo de nomina. El cargo define el valor por defecto; se respeta
    # un grupo ya asignado manualmente.
    c.execute("UPDATE employees SET pay_group=? WHERE pay_group IS NULL OR TRIM(pay_group)=''",
              (GROUP_PLANT,))
    for r in c.execute("SELECT id, position, pay_group FROM employees").fetchall():
        expected = group_for_position(r["position"])
        if r["pay_group"] not in PROBATION_GROUPS:
            c.execute("UPDATE employees SET pay_group=? WHERE id=?", (expected, r["id"]))

    if not c.execute("SELECT 1 FROM schema_meta WHERE key='v0.14.0_payroll'").fetchone():
        # Keiber, Saul y Ricardo quedan en periodo de prueba segun instruccion.
        # El cargo tambien se ajusta para que el grupo se derive del cargo.
        c.execute("""UPDATE employees SET pay_group=?, position=?, daily_salary=?, transport_allowance=?,
            workday_hours=?, updated_at=? WHERE id IN (3,25,27)""",
                  (GROUP_PROBATION, "Auxiliar de bodega en periodo de prueba",
                   70000.0, 0.0, WORKDAY_HOURS, now_iso()))
        # El resto del personal de planta gana minimo + auxilio + bono no prestacional.
        c.execute("""UPDATE employees SET pay_group=?, daily_salary=?, transport_allowance=?,
            workday_hours=?, updated_at=? WHERE pay_group=? AND id NOT IN (3,25,27)""",
                  (GROUP_PLANT, MIN_DAILY_SALARY, TRANSPORT_MONTHLY, WORKDAY_HOURS, now_iso(), GROUP_PLANT))
        c.execute("INSERT INTO schema_meta (key, value) VALUES ('v0.14.0_payroll', ?)", (now_iso(),))

    # Todos descansan el domingo; el campo ya no se muestra en el formulario.
    c.execute("""UPDATE employees SET rest_day='Domingo'
        WHERE rest_day IS NULL OR TRIM(rest_day)='' OR rest_day <> 'Domingo'""")
    # Migracion de vinculaciones: cada empleado existente sin periodos recibe
    # su ingreso (y su retiro si esta Inactivo). Los cambios posteriores los
    # hacen la baja y la reincorporacion.
    for emp in c.execute("SELECT * FROM employees").fetchall():
        has_period = c.execute(
            "SELECT 1 FROM employment_periods WHERE employee_id=? LIMIT 1",
            (emp["id"],),
        ).fetchone()
        if has_period:
            continue
        start_d = _valid_iso_or(emp["hire_date"]) or _valid_iso_or(
            str(emp["created_at"] or "")[:10]
        ) or date.today().isoformat()
        active = (emp["status"] or "Activo") == "Activo"
        end_d = None if active else (
            _valid_iso_or(emp["termination_date"])
            or _valid_iso_or(str(emp["updated_at"] or "")[:10])
            or date.today().isoformat()
        )
        if end_d and end_d < start_d:
            end_d = start_d
        c.execute("""INSERT INTO employment_periods
            (employee_id, start_date, end_date, end_reason, kind, notes, created_at)
            VALUES (?,?,?,?,?,?,?)""",
            (emp["id"], start_d, end_d,
             None if active else (emp["termination_reason"] or "Baja"),
             "ingreso", "Migrado automáticamente", now_iso()))
    try:
        migrate_legacy_weekly_payments(conn)
    except Exception as exc:  # no bloquear el arranque por datos antiguos
        print(f"No se pudieron migrar los pagos semanales anteriores: {exc}")
    conn.commit()
    conn.close()
    auth.init_schema()
    marcacion.init_schema()
    # Si la cédula de un empleado se editó después de crear su acceso, el
    # usuario de login quedó con el número viejo. Se corrige al iniciar.
    for change in auth.sync_employee_usernames():
        log_history(
            "user", change["user_id"], "sync_username",
            f"Usuario de acceso corregido: {change['old_username']} -> {change['new_username']}",
        )


# Usuario de la petición en curso, para guardar quién hizo cada cambio en history.
_request_ctx = threading.local()


def set_actor(user):
    _request_ctx.user_id = user["id"] if user else None


def current_actor_id():
    return getattr(_request_ctx, "user_id", None)


def log_history(entity_type, entity_id, action, details):
    conn = get_conn()
    conn.execute(
        "INSERT INTO history (entity_type, entity_id, action, details, user_id, created_at) VALUES (?,?,?,?,?,?)",
        (entity_type, entity_id, action, details, current_actor_id(), now_iso()),
    )
    conn.commit()
    conn.close()


def apply_mark_to_attendance(employee_id, work_date):
    """Lleva las marcas del día a la tabla attendance que usa la nómina.

    Conserva el tipo de novedad y los descuentos que haya fijado el
    administrador; solo actualiza horas, tiempos y la alerta de marcación.
    """
    conn = get_conn()
    emp = conn.execute("SELECT * FROM employees WHERE id=?", (employee_id,)).fetchone()
    if not emp:
        conn.close()
        return
    marks = marcacion.marks_for_day(employee_id, work_date)

    def _mark_time(mark_type):
        found = next((m for m in marks if m["mark_type"] == mark_type), None)
        return found["marked_at"][11:16] if found else None

    entry = _mark_time("entrada")
    exit_t = _mark_time("salida_final")
    lunch_out = _mark_time("salida_almuerzo")
    lunch_in = _mark_time("regreso_almuerzo")
    existing = conn.execute(
        "SELECT * FROM attendance WHERE employee_id=? AND work_date=?", (employee_id, work_date)
    ).fetchone()
    default_meal = (
        float(existing["meal_hours"]) if existing and existing["meal_hours"] is not None
        else employee_meal_hours(emp)
    )
    wh = employee_workday(emp)
    driver = is_driver_employee(emp)
    meal = default_meal
    if not driver and lunch_out and lunch_in:
        start = to_minutes(lunch_out)
        end = to_minutes(lunch_in)
        if start is not None and end is not None and end >= start:
            meal = round((end - start) / 60.0, 4)
    driver_started = bool(entry) if driver else False
    driver_auto_clear = bool(
        driver and driver_started and existing
        and existing["absence_type"] == "Falta injustificada"
        and existing["origin"] == "Automática"
    )
    if driver:
        # Conductores: se guarda la hora de inicio (cuenta para cumplimiento).
        # El almuerzo y la salida final quedan solo como marcas informativas:
        # no afectan horas trabajadas ni descuentos.
        exit_t = None
        worked = 0.0
        non_worked = 0.0
        origin = "Inicio de jornada" if driver_started else (existing["origin"] if existing else None)
    else:
        worked = calc_worked(entry, exit_t, meal)
        non_worked = round(max(0.0, wh - worked), 4) if (entry or exit_t) else 0.0
        origin = existing["origin"] if existing else None
    alerts = []
    for mark in marks:
        if mark["alert"] and mark["alert"] not in alerts:
            alerts.append(mark["alert"])
    alert_text = ("Marcación: " + " | ".join(alerts)) if alerts else ""
    now = now_iso()
    clear_auto = bool(
        not driver and entry is not None and existing
        and existing["absence_type"] == "Falta injustificada"
        and existing["origin"] == "Automática"
    )
    if existing:
        if driver_auto_clear:
            conn.execute(
                """UPDATE attendance SET entry_time=?, exit_time=?, meal_hours=?, workday_hours=?,
                   worked_hours=?, non_worked_hours=?, absence_type='Ninguna', discounts='No',
                   discounted_hours=0, discounted_days=0, discounted_amount=0,
                   alert=?, origin=?, updated_at=? WHERE id=?""",
                (entry, exit_t, meal, wh, worked, non_worked, alert_text, origin, now, existing["id"]),
            )
        elif driver:
            conn.execute(
                """UPDATE attendance SET entry_time=?, exit_time=?, meal_hours=?, workday_hours=?,
                   worked_hours=?, non_worked_hours=?, alert=?, origin=?, updated_at=? WHERE id=?""",
                (entry, exit_t, meal, wh, worked, non_worked, alert_text, origin, now, existing["id"]),
            )
        elif clear_auto:
            # La marca de entrada reemplaza la falta automatica: pasa a normal
            # dentro de la tolerancia o a Retardo si quedo por fuera del margen.
            scheduled = existing["scheduled_entry"] or employee_entry(emp)
            new_absence = auto_absence("Falta injustificada", entry, scheduled, existing["origin"])
            new_origin = "Automática" if new_absence == "Retardo" else None
            if absence_discounts(new_absence) == "Si":
                daily = float(employee_hourly_daily(emp, work_date) or 0)
                fixed_amount = employee_daily_package(emp, work_date)
                d_hours, d_days, d_amount = attendance_money_effect(
                    new_absence, entry, exit_t, meal, scheduled, daily, wh, fixed_amount=fixed_amount
                )
            else:
                d_hours, d_days, d_amount = 0.0, 0.0, 0.0
            d_amount = attendance_fixed_discount(new_absence, emp, work_date) or d_amount
            conn.execute(
                """UPDATE attendance SET entry_time=?, exit_time=?, meal_hours=?, workday_hours=?,
                   worked_hours=?, non_worked_hours=?, absence_type=?, discounts=?,
                   discounted_hours=?, discounted_days=?, discounted_amount=?, origin=?,
                   alert=?, updated_at=? WHERE id=?""",
                (entry, exit_t, meal, wh, worked, non_worked, new_absence, absence_discounts(new_absence),
                 d_hours, d_days, d_amount, new_origin, alert_text, now, existing["id"]),
            )
        else:
            conn.execute(
                """UPDATE attendance SET entry_time=?, exit_time=?, meal_hours=?, workday_hours=?,
                   worked_hours=?, non_worked_hours=?, alert=?, updated_at=? WHERE id=?""",
                (entry, exit_t, meal, wh, worked, non_worked, alert_text, now, existing["id"]),
            )
    else:
        conn.execute(
            """INSERT INTO attendance (employee_id, work_date, entry_time, exit_time, meal_hours,
               workday_hours, worked_hours, non_worked_hours, absence_type, discounts, discounted_hours,
               discounted_days, discounted_amount, festive_bonus, attachment_path, observation,
               scheduled_entry, alert, origin, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,'Ninguna','No',0,0,0,0,NULL,?,NULL,?,?,?,?)""",
            (employee_id, work_date, entry, exit_t, meal, wh, worked, non_worked,
             "Marcación desde estación o portal", alert_text, origin, now, now),
        )
    conn.commit()
    conn.close()


def row_to_dict(row):
    return {k: row[k] for k in row.keys()} if row else None


def fetch_editor_info(conn, rows):
    """Quien hizo la ultima edicion manual de cada fila de asistencia.

    Usa updated_by + manual_edited_at guardados en la fila. Si el registro es
    antiguo y no tiene usuario, intenta recuperarlo del historial (history)
    buscando la ultima accion manual sobre attendance. Devuelve
    {attendance_id: {"updated_by_name": ..., "edited_at": ...}}.
    """
    info = {}
    ids = []
    user_ids = set()
    for r in rows:
        try:
            aid = r["id"]
        except (KeyError, IndexError, TypeError):
            continue
        if aid is None:
            continue
        ids.append(aid)
        try:
            ub = r["updated_by"]
        except (KeyError, IndexError):
            ub = None
        if ub:
            user_ids.add(ub)
    if not ids:
        return info
    users = {}
    if user_ids:
        marks = ",".join("?" for _ in user_ids)
        for u in conn.execute(
            f"SELECT id, username, display_name FROM users WHERE id IN ({marks})",
            list(user_ids),
        ).fetchall():
            users[u["id"]] = u["display_name"] or u["username"] or ""
    missing = []
    for r in rows:
        try:
            aid = r["id"]
        except (KeyError, IndexError, TypeError):
            continue
        if aid is None:
            continue
        keys = r.keys() if hasattr(r, "keys") else []
        ub = r["updated_by"] if "updated_by" in keys else None
        manual_at = r["manual_edited_at"] if "manual_edited_at" in keys else None
        updated_at = r["updated_at"] if "updated_at" in keys else ""
        if ub:
            info[aid] = {
                "updated_by_name": users.get(ub) or f"Usuario {ub}",
                "edited_at": manual_at or updated_at or "",
            }
        elif manual_at:
            info[aid] = {"updated_by_name": "", "edited_at": manual_at}
        else:
            missing.append(aid)
    if missing:
        marks = ",".join("?" for _ in missing)
        hist = conn.execute(
            f"""SELECT h.entity_id, h.created_at, u.display_name, u.username
                FROM history h LEFT JOIN users u ON u.id=h.user_id
                WHERE h.entity_type='attendance' AND h.entity_id IN ({marks})
                  AND h.user_id IS NOT NULL
                  AND h.action='update'
                ORDER BY h.created_at ASC, h.id ASC""",
            missing,
        ).fetchall()
        for h in hist:
            name = h["display_name"] or h["username"] or ""
            if name:
                info[h["entity_id"]] = {
                    "updated_by_name": name,
                    "edited_at": h["created_at"] or "",
                }
    return info


def absence_discounts(name):
    conn = get_conn()
    row = conn.execute("SELECT discounts FROM absence_types WHERE name=?", (name,)).fetchone()
    conn.close()
    return row["discounts"] if row else "No"


def period_bounds(month, period):
    """Rango de fechas de una quincena o del mes completo."""
    import calendar
    y, m = (int(x) for x in month.split("-"))
    last = calendar.monthrange(y, m)[1]
    if period == "q1":
        return f"{month}-01", f"{month}-15"
    if period == "q2":
        return f"{month}-16", f"{month}-{last:02d}"
    return f"{month}-01", f"{month}-{last:02d}"


def _valid_iso_or(value):
    """Devuelve AAAA-MM-DD válido o None (sin lanzar error)."""
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except (TypeError, ValueError):
        return None


def _month_add(month, delta):
    y, m = (int(x) for x in str(month)[:7].split("-"))
    total = y * 12 + (m - 1) + int(delta)
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def payroll_period_keys(month, period):
    """Claves de quincena que abarca un periodo de nómina (AAAA-MM-Qn)."""
    if period in ("q1", "q2"):
        return [f"{month}-{period.upper()}"]
    return [f"{month}-Q1", f"{month}-Q2"]


def loan_period_from_date(value):
    """Quincena en la que cae una fecha: día 1-15 => Q1; 16-fin => Q2."""
    ds = _valid_iso_or(value)
    if not ds:
        raise ValueError("Fecha de primera cuota inválida")
    return f"{ds[:7]}-{'Q1' if int(ds[8:10]) <= 15 else 'Q2'}"


def next_loan_period_key(period_key, frequency):
    """Siguiente periodo de cobro según la frecuencia del préstamo."""
    key = str(period_key or "")
    if len(key) != 10 or key[4] != "-" or key[7] != "-" or key[8] != "Q" or key[-1] not in ("1", "2"):
        raise ValueError("Periodo de préstamo inválido")
    month = key[:7]
    q = key[-1]
    if frequency == "mensual":
        return f"{_month_add(month, 1)}-Q{q}"
    if q == "1":
        return f"{month}-Q2"
    return f"{_month_add(month, 1)}-Q1"


def loan_period_due_date(period_key):
    """Fecha de referencia de una cuota: 15 para Q1 y último día para Q2."""
    import calendar
    y, m = (int(x) for x in period_key[:7].split("-"))
    if period_key.endswith("Q1"):
        return f"{y:04d}-{m:02d}-15"
    return f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def period_key_label(period_key):
    """Etiqueta legible de una clave AAAA-MM-Q1/Q2."""
    key = str(period_key or "")
    if len(key) < 8:
        return key
    return f"{'1.ª' if key.endswith('Q1') else '2.ª'} quincena {key[:7]}"


def load_employment_periods(conn):
    """Mapa employee_id -> lista de vinculaciones ordenadas por inicio."""
    result = {}
    rows = conn.execute(
        "SELECT * FROM employment_periods ORDER BY employee_id, start_date, id"
    ).fetchall()
    for r in rows:
        result.setdefault(r["employee_id"], []).append(dict(r))
    return result


def employee_periods(emp, periods_map):
    """Vinculaciones del empleado; si faltara el dato, se infiere de su ficha."""
    eid = emp["id"] if not isinstance(emp, dict) else emp.get("id")
    periods = list((periods_map or {}).get(eid) or [])
    if periods:
        return periods
    if isinstance(emp, dict):
        start = _valid_iso_or(emp.get("hire_date")) or _valid_iso_or(
            str(emp.get("created_at") or "")[:10]
        ) or date.today().isoformat()
        status = emp.get("status") or "Activo"
        end = None if status == "Activo" else (
            _valid_iso_or(emp.get("termination_date"))
            or _valid_iso_or(str(emp.get("updated_at") or "")[:10])
            or date.today().isoformat()
        )
        reason = None if status == "Activo" else (emp.get("termination_reason") or "Baja")
    else:
        start = _valid_iso_or(emp["hire_date"]) or _valid_iso_or(
            str(emp["created_at"] or "")[:10]
        ) or date.today().isoformat()
        status = emp["status"] or "Activo"
        end = None if status == "Activo" else (
            _valid_iso_or(emp["termination_date"])
            or _valid_iso_or(str(emp["updated_at"] or "")[:10])
            or date.today().isoformat()
        )
        reason = None if status == "Activo" else (emp["termination_reason"] or "Baja")
    return [{
        "employee_id": eid, "start_date": start, "end_date": end,
        "end_reason": reason, "kind": "ingreso",
    }]


def _merge_date_intervals(intervals):
    """Une intervalos [inicio, fin] (date) contiguos o superpuestos."""
    cleaned = sorted((a, b) for a, b in intervals if a and b and a <= b)
    merged = []
    for a, b in cleaned:
        if merged and a <= merged[-1][1] + timedelta(days=1):
            if b > merged[-1][1]:
                merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def employment_coverage(periods, start_iso, end_iso):
    """Cobertura laboral dentro de [start_iso, end_iso].

    Devuelve (dias_calendario, cobertura_completa, intervalos_unidos). La
    cobertura completa significa que la vinculación cubre todos los días del
    periodo, aunque el mes tenga 28 días (la quincena/mes se liquidan a 15/30).
    """
    pstart = date.fromisoformat(str(start_iso)[:10])
    pend = date.fromisoformat(str(end_iso)[:10])
    clipped = []
    for p in periods or []:
        try:
            a = date.fromisoformat(str(p.get("start_date") or "")[:10])
        except ValueError:
            continue
        end_raw = p.get("end_date")
        try:
            b = date.fromisoformat(str(end_raw)[:10]) if end_raw else pend
        except ValueError:
            b = pend
        a = max(a, pstart)
        b = min(b, pend)
        if a <= b:
            clipped.append((a, b))
    merged = _merge_date_intervals(clipped)
    days = sum((b - a).days + 1 for a, b in merged)
    full = bool(merged and len(merged) == 1 and merged[0][0] == pstart and merged[0][1] == pend)
    return days, full, merged


def is_employed_on(periods, work_date):
    """True si la fecha está dentro de alguna vinculación laboral."""
    ds = _valid_iso_or(work_date)
    if not ds:
        return False
    for p in periods or []:
        start = _valid_iso_or(p.get("start_date"))
        end = _valid_iso_or(p.get("end_date"))
        if start and start <= ds and (not end or ds <= end):
            return True
    return False


def plant_sanction_breakdown(conn, emp, start, end, periods):
    """Sanciones del periodo y dominicales semanales (regla 1 por semana).

    Solo planta. Cuenta las faltas injustificadas y suspensiones activas de la
    semana lunes-domingo que cae dentro del periodo. El dominical se cobra en la
    quincena donde cae el domingo, aunque la sanción sea de días anteriores
    (incluso de la quincena previa). Si el domingo no está dentro de la
    vinculación (retiro o reingreso), no se cobra.
    """
    start_d = date.fromisoformat(start)
    end_d = date.fromisoformat(end)
    lookback = (start_d - timedelta(days=6)).isoformat()
    rows = conn.execute(
        """SELECT work_date FROM attendance
           WHERE employee_id=? AND work_date BETWEEN ? AND ?
             AND absence_type IN ('Falta injustificada', 'Suspension')""",
        (emp["id"], lookback, end),
    ).fetchall()
    sanction_dates = set()
    for r in rows:
        ds = r["work_date"]
        if not is_employed_on(periods, ds):
            continue
        if group_for_employee_on_date(emp, ds) != GROUP_PLANT:
            continue
        sanction_dates.add(ds)
    period_dates = sorted(d for d in sanction_dates if start <= d <= end)
    weeks = []
    cursor = start_d
    while cursor <= end_d:
        if cursor.weekday() == 6:  # domingo
            sunday = cursor.isoformat()
            monday = (cursor - timedelta(days=6)).isoformat()
            if (is_employed_on(periods, sunday)
                    and group_for_employee_on_date(emp, sunday) == GROUP_PLANT):
                week_sanctions = sorted(d for d in sanction_dates if monday <= d <= sunday)
                if week_sanctions:
                    weeks.append({
                        "sunday": sunday, "monday": monday,
                        "sanctions": week_sanctions,
                    })
        cursor += timedelta(days=1)
    dominical_dates = [w["sunday"] for w in weeks]
    sanction_money = round(
        sum(employee_daily_package(emp, d) for d in period_dates)
        + sum(employee_daily_package(emp, d) for d in dominical_dates), 2
    )
    return {
        "period_dates": period_dates,
        "weeks": weeks,
        "dominical_dates": dominical_dates,
        "extra_days": len(dominical_dates),
        "unpaid_days": len(period_dates) + len(dominical_dates),
        "sanction_money": sanction_money,
    }


def loan_remaining_balance(conn, loan_id):
    """Saldo pendiente del préstamo (incluye cuotas trasladadas a liquidación)."""
    row = conn.execute(
        """SELECT COALESCE(SUM(amount - paid_amount), 0) AS saldo
           FROM loan_installments
           WHERE loan_id=? AND status IN ('pendiente', 'parcial', 'liquidacion')""",
        (loan_id,),
    ).fetchone()
    return round(float(row["saldo"] or 0), 2)


def sync_loan_status(conn, loan_id):
    """Actualiza activo/pagado según las cuotas. No toca anulado ni liquidación."""
    loan = conn.execute("SELECT * FROM loans WHERE id=?", (loan_id,)).fetchone()
    if not loan or loan["status"] in ("anulado", "liquidacion"):
        return loan["status"] if loan else None
    remaining = loan_remaining_balance(conn, loan_id)
    if remaining <= 0.009:
        conn.execute(
            """UPDATE loans SET status='pagado', closed_at=COALESCE(closed_at, ?),
               updated_at=? WHERE id=?""",
            (now_iso(), now_iso(), loan_id),
        )
        return "pagado"
    conn.execute(
        """UPDATE loans SET status='activo', closed_at=NULL, updated_at=? WHERE id=?""",
        (now_iso(), loan_id),
    )
    return "activo"


def build_loan_schedule(total, installment_amount, count, first_payment_date, frequency):
    """Genera la lista de cuotas (numero, periodo, fecha, valor).

    La última cuota se ajusta para que la suma sea exactamente el monto
    desembolsado. La frecuencia mensual mantiene la quincena (Q1/Q2) de la
    primera fecha y avanza un mes; la quincenal avanza media mes.
    """
    if frequency not in LOAN_FREQUENCIES:
        raise ValueError("Forma de pago inválida: usa quincenal o mensual")
    try:
        total = round(float(total), 2)
        cuota = round(float(installment_amount), 2)
        count = int(count)
    except (TypeError, ValueError):
        raise ValueError("Monto, valor de cuota y número de cuotas inválidos")
    if total <= 0:
        raise ValueError("El monto del préstamo debe ser mayor a cero")
    if count < 1 or count > 120:
        raise ValueError("El número de cuotas debe estar entre 1 y 120")
    if cuota <= 0:
        raise ValueError("El valor de la cuota debe ser mayor a cero")
    if total > round(cuota * count, 2) + 0.01:
        raise ValueError(
            "El valor de la cuota y el número de cuotas no cubren el monto del préstamo"
        )
    if count > 1 and total <= round(cuota * (count - 1), 2):
        raise ValueError(
            "El valor de la cuota es demasiado alto para el número de cuotas indicado"
        )
    key = loan_period_from_date(first_payment_date)
    schedule = []
    accumulated = 0.0
    for number in range(1, count + 1):
        if number == count:
            amount = round(total - accumulated, 2)
        else:
            amount = cuota
        if amount <= 0:
            raise ValueError("La programación de cuotas genera una cuota inválida")
        schedule.append({
            "number": number, "period": key,
            "due_date": loan_period_due_date(key), "amount": round(amount, 2),
        })
        accumulated = round(accumulated + amount, 2)
        key = next_loan_period_key(key, frequency)
    return schedule


def create_loan_installments(conn, loan_id, schedule):
    """Inserta las cuotas programadas de un préstamo."""
    now = now_iso()
    for inst in schedule:
        conn.execute(
            """INSERT INTO loan_installments
               (loan_id, number, period, due_date, amount, paid_amount, status,
                created_at, updated_at)
               VALUES (?,?,?,?,?,0,'pendiente',?,?)""",
            (loan_id, inst["number"], inst["period"], inst["due_date"],
             inst["amount"], now, now),
        )


def apply_loan_payment(conn, loan, amount, payment_date=None, payment_type="cuota",
                       method=None, notes=None, attachment_path=None):
    """Aplica un pago manual o extraordinario a las cuotas más antiguas.

    Devuelve el detalle aplicado por cuota. El saldo nunca queda negativo.
    """
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        raise ValueError("Monto de pago inválido")
    if amount <= 0:
        raise ValueError("El monto del pago debe ser mayor a cero")
    balance = loan_remaining_balance(conn, loan["id"])
    if amount > balance + 0.01:
        raise ValueError(f"El pago supera el saldo pendiente ({money_co(balance)})")
    payment_date = _valid_iso_or(payment_date) or date.today().isoformat()
    notes = (notes or "").strip()
    method = (method or "").strip() or None
    attachment_path = (attachment_path or "").strip() or None
    installments = conn.execute(
        """SELECT * FROM loan_installments
           WHERE loan_id=? AND status IN ('pendiente', 'parcial')
           ORDER BY number""",
        (loan["id"],),
    ).fetchall()
    remaining = amount
    applied_total = 0.0
    applied = []
    now = now_iso()
    actor = current_actor_id()
    for inst in installments:
        if remaining <= 0.009:
            break
        due = round(float(inst["amount"]) - float(inst["paid_amount"] or 0), 2)
        if due <= 0:
            continue
        use = round(min(due, remaining), 2)
        new_paid = round(float(inst["paid_amount"] or 0) + use, 2)
        fully = new_paid >= float(inst["amount"]) - 0.009
        conn.execute(
            """UPDATE loan_installments SET paid_amount=?, status=?,
               payment_origin=?, paid_at=?, updated_at=? WHERE id=?""",
            (float(inst["amount"]) if fully else new_paid,
             "pagada" if fully else "parcial",
             payment_type, now, now, inst["id"]),
        )
        conn.execute(
            """INSERT INTO loan_payments
               (loan_id, installment_id, payment_date, amount, payment_type, period,
                method, notes, attachment_path, created_by, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (loan["id"], inst["id"], payment_date, use, payment_type,
             inst["period"], method, notes, attachment_path, actor, now),
        )
        remaining = round(remaining - use, 2)
        applied_total = round(applied_total + use, 2)
        applied.append({"installment_id": inst["id"], "number": inst["number"],
                        "period": inst["period"], "amount": use})
    if remaining > 0.01:
        raise ValueError("No se pudo aplicar el pago completo al préstamo")
    sync_loan_status(conn, loan["id"])
    return applied


def pay_installment_from_payroll(conn, loan, inst):
    """Marca una cuota como pagada por descuento de nómina (cierre de quincena)."""
    due = round(float(inst["amount"]) - float(inst["paid_amount"] or 0), 2)
    if due <= 0.009:
        return 0.0
    now = now_iso()
    conn.execute(
        """UPDATE loan_installments SET paid_amount=amount, status='pagada',
           payment_origin='Cierre de quincena', paid_at=?, updated_at=? WHERE id=?""",
        (now, now, inst["id"]),
    )
    conn.execute(
        """INSERT INTO loan_payments
           (loan_id, installment_id, payment_date, amount, payment_type, period,
            method, notes, created_by, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (loan["id"], inst["id"], date.today().isoformat(), due, "nomina",
         inst["period"], "Nómina", "Descontada automáticamente al cerrar la quincena",
         current_actor_id(), now),
    )
    return due


def loan_payroll_deduction(conn, employee_id, period_keys):
    """Cuota de préstamos que corresponde descontar en la nómina del periodo.

    Incluye:
      - cuotas activas pendientes/parciales del periodo (aún no descontadas), y
      - cuotas ya descontadas por nómina en el periodo (para que el recibo y
        los reportes sigan mostrando el descuento después del cierre).
    No incluye cuotas pagadas manualmente ni saldos trasladados a liquidación.
    """
    if not period_keys:
        return 0.0, []
    marks = ",".join("?" for _ in period_keys)
    rows = conn.execute(
        f"""SELECT i.*, l.concept, l.status AS loan_status, l.frequency
            FROM loan_installments i JOIN loans l ON l.id=i.loan_id
            WHERE l.employee_id=? AND l.status<>'anulado' AND i.period IN ({marks})
            ORDER BY i.period, i.number""",
        [employee_id] + list(period_keys),
    ).fetchall()
    total = 0.0
    detail = []
    for inst in rows:
        nomina_row = conn.execute(
            """SELECT COALESCE(SUM(amount),0) AS pagado FROM loan_payments
               WHERE installment_id=? AND payment_type='nomina'""",
            (inst["id"],),
        ).fetchone()
        nomina_paid = round(float(nomina_row["pagado"] or 0), 2)
        pending = 0.0
        if inst["loan_status"] == "activo" and inst["status"] in ("pendiente", "parcial"):
            pending = round(float(inst["amount"]) - float(inst["paid_amount"] or 0), 2)
        amount = round(nomina_paid + pending, 2)
        if amount > 0:
            total = round(total + amount, 2)
            detail.append({
                "loan_id": inst["loan_id"], "concept": inst["concept"],
                "period": inst["period"], "number": inst["number"], "amount": amount,
            })
    return total, detail


def to_minutes(t):
    if not t:
        return None
    parts = t.strip().split(":")
    if len(parts) < 2:
        return None
    try:
        h = int(parts[0]); m = int(parts[1])
    except ValueError:
        return None
    return h * 60 + m


def calc_worked(entry, exit_t, meal):
    a = to_minutes(entry)
    b = to_minutes(exit_t)
    if a is None or b is None:
        return 0.0
    if b < a:
        b += 24 * 60
    meal_min = int(round((meal or 0) * 60))
    mins = b - a - meal_min
    if mins < 0:
        mins = 0
    return round(mins / 60.0, 4)


DRIVER_POSITION_KEY = "conductor"


def is_driver_position(position):
    """True para los cargos de conductor (planta o periodo de prueba)."""
    return DRIVER_POSITION_KEY in norm_text(position)


def is_driver_employee(emp):
    """True si la ficha corresponde a un conductor."""
    try:
        return is_driver_position(emp["position"])
    except (KeyError, IndexError, TypeError):
        return False


def employee_daily_package(emp, work_date=None):
    """Valor diario que se deja de pagar por permiso no remunerado o sancion.

    Planta: sueldo minimo + auxilio + bono del empleado, con los valores del
    ano de la fecha (por omision el ano actual). Periodo de prueba: la tarifa
    diaria del cargo ($70.000 u $80.000), nunca los de planta.
    """
    pv = payroll_values(work_date)
    if emp is None:
        return pv["plant_daily_total"]
    grp = group_for_employee_on_date(emp, work_date)
    if grp == GROUP_PROBATION:
        return round(probation_employee_daily(emp, work_date), 2)
    bonus = round(emp_bonus_monthly(emp, work_date) / 30.0, 2)
    return round(pv["min_daily_salary"] + pv["transport_daily"] + bonus, 2)


def attendance_fixed_discount(absence, emp=None, work_date=None):
    """Descuento fijo guardado por dia, segun el grupo/cargo del empleado."""
    if absence in UNPAID_TYPES:
        return employee_daily_package(emp, work_date)
    return 0.0


def employee_hourly_daily(emp, work_date=None):
    """Salario diario base para descuentos por hora segun grupo y fecha.

    En planta es el sueldo diario minimo del ano de la fecha. Un empleado
    promovido conserva en promotion_from_daily la tarifa de su periodo de
    prueba: las fechas anteriores al pase se descuentan con esa tarifa y las
    posteriores con el minimo de planta del ano.
    """
    pv = payroll_values(work_date)
    if emp is None:
        return pv["min_daily_salary"]
    if group_for_employee_on_date(emp, work_date) == GROUP_PROBATION:
        return probation_employee_daily(emp, work_date)
    return pv["min_daily_salary"]


def festive_bonus_for_row(conn, eid, absence, entry, exit_t, work_date=None):
    """Pago adicional cuando se labora un domingo/festivo."""
    if absence != "Descanso / Festivo" or not (entry or exit_t):
        return 0.0
    emp = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
    if not emp:
        return 0.0
    return festive_pay_for(emp, work_date=work_date)


def employee_entry(emp):
    """Hora de entrada programada del empleado (07:00 si no tiene una)."""
    try:
        t = emp["entry_time"]
    except (KeyError, IndexError, TypeError):
        t = None
    return t if to_minutes(t) is not None else DEFAULT_ENTRY_TIME


def employee_meal_minutes(emp):
    """Tiempo de comida individual configurado en la ficha (0 a 240 min)."""
    try:
        value = emp["meal_minutes"]
    except (KeyError, IndexError, TypeError):
        value = None
    if value in (None, ""):
        return 60
    try:
        value = int(round(float(value)))
    except (TypeError, ValueError):
        return 60
    return max(0, min(240, value))


def employee_meal_hours(emp):
    """Tiempo de comida individual en horas, como se guarda en attendance."""
    return round(employee_meal_minutes(emp) / 60.0, 4)


def auto_absence(absence, entry, scheduled, origin=None):
    """Retardo automatico: entra despues de los 15 min de gracia y no hay novedad.

    Un Retardo generado automaticamente se vuelve a evaluar al cambiar la entrada.
    Una Falta injustificada automatica se quita cuando el administrador o el
    superadministrador registra la hora de llegada: pasa a normal o a Retardo
    segun corresponda y se recalculan los descuentos.
    """
    if origin == "Automática" and absence == "Retardo":
        absence = "Ninguna"
    if origin == "Automática" and absence == "Falta injustificada" and entry:
        absence = "Ninguna"
    if absence != "Ninguna" or not entry:
        return absence
    actual = to_minutes(entry)
    plan = to_minutes(scheduled)
    if actual is None or plan is None:
        return absence
    return "Retardo" if actual - plan > LATE_GRACE_MINUTES else absence


ABSENCE_AFTER_MINUTES = 180


def generate_unjustified_absences(conn, work_date, now):
    """Crea Falta injustificada automatica para quien no marco ni tiene novedad.

    Lunes a sabado. Para el dia de hoy solo genera cuando han pasado 3 horas desde
    la entrada programada de cada empleado. Los dias anteriores se revisan completos.
    """
    today = now.strftime("%Y-%m-%d")
    if work_date > today or date.fromisoformat(work_date).weekday() == 6:
        return 0
    # En dia festivo no se genera falta automatica (sin modal: simplemente no aplica).
    if holiday_name(work_date, conn):
        return 0
    now_min = now.hour * 60 + now.minute
    created = 0
    for emp in conn.execute("SELECT * FROM employees WHERE status='Activo'").fetchall():
        if emp["hire_date"] and str(emp["hire_date"]) > work_date:
            continue
        if not is_working_day(emp, work_date, conn):
            continue
        if conn.execute("SELECT 1 FROM auto_absence_skips WHERE employee_id=? AND work_date=?",
                        (emp["id"], work_date)).fetchone():
            continue
        if work_date == today and now_min < to_minutes(employee_entry(emp)) + ABSENCE_AFTER_MINUTES:
            continue
        if conn.execute("SELECT 1 FROM attendance_marks WHERE employee_id=? AND work_date=? LIMIT 1",
                        (emp["id"], work_date)).fetchone():
            continue
        row = conn.execute("SELECT * FROM attendance WHERE employee_id=? AND work_date=?",
                           (emp["id"], work_date)).fetchone()
        if row and (row["entry_time"] or row["exit_time"] or row["origin"] == "Inicio de jornada"
                    or (row["absence_type"] or "Ninguna") != "Ninguna"):
            continue
        obs = "Generada automáticamente: sin marcación ni novedad 3 h después de la entrada."
        amount = attendance_fixed_discount("Falta injustificada", emp, work_date)
        wh = employee_workday(emp)
        if row:
            conn.execute("""UPDATE attendance SET absence_type='Falta injustificada', discounts='No',
                discounted_hours=0, discounted_days=0, discounted_amount=?, observation=?, origin='Automática',
                updated_at=? WHERE id=?""", (amount, obs, now_iso(), row["id"]))
        else:
            conn.execute("""INSERT INTO attendance (employee_id, work_date, workday_hours, worked_hours,
                non_worked_hours, meal_hours, absence_type, discounts, discounted_hours, discounted_days,
                discounted_amount, festive_bonus, observation, alert, origin, scheduled_entry,
                created_at, updated_at)
                VALUES (?,?,?,0,?,0,'Falta injustificada','No',0,0,?,0,?,'','Automática',?,?,?)""",
                         (emp["id"], work_date, wh, wh, amount, obs, employee_entry(emp), now_iso(), now_iso()))
        created += 1
    return created


def start_absence_watcher():
    """Revisa cada 5 minutos si ya hay faltas automaticas que generar hoy."""
    def loop():
        while True:
            try:
                conn = get_conn()
                try:
                    now = datetime.now()
                    created = generate_unjustified_absences(conn, now.strftime("%Y-%m-%d"), now)
                    conn.commit()
                finally:
                    conn.close()
                if created:
                    log_history("attendance", None, "auto_absence", f"Faltas automaticas generadas: {created}")
            except Exception as exc:
                print(f"Revision de faltas automaticas fallo: {exc}")
            time.sleep(300)
    threading.Thread(target=loop, daemon=True).start()


def norm_time(value):
    return str(value)[:5] if value else None


def emp_bonus_monthly(emp, year=None, conn=None):
    """Bono no prestacional mensual del empleado para el ano indicado.

    Si la ficha tiene bono 0, no le aplica bono (se conserva la excepcion).
    Si tiene un valor positivo o nulo, recibe el bono configurado para el ano
    de la fecha; asi los cambios de ano no alteran meses de anos anteriores.
    """
    try:
        value = emp["bonus_monthly"]
    except (KeyError, IndexError, TypeError):
        value = None
    if value is not None and float(value) == 0:
        return 0.0
    return float(payroll_values(year, conn)["bonus_monthly"])


def holiday_name(work_date, conn=None):
    """Nombre del festivo de una fecha (AAAA-MM-DD), o None si no es festivo."""
    if not work_date:
        return None
    own = conn is None
    if own:
        conn = get_conn()
    try:
        row = conn.execute(
            "SELECT name FROM holidays WHERE holiday_date=?",
            (str(work_date)[:10],),
        ).fetchone()
        return row["name"] if row else None
    except sqlite3.OperationalError:
        return None
    finally:
        if own:
            conn.close()


def is_holiday(work_date, conn=None):
    """True si la fecha esta registrada como festivo no laborado."""
    return bool(holiday_name(work_date, conn))


def is_working_day(emp, work_date, conn=None):
    """Dias laborales: L-V o L-S, sin domingos ni festivos registrados."""
    wd = date.fromisoformat(str(work_date)).weekday()
    if wd == 6:
        return False
    if holiday_name(work_date, conn):
        return False
    try:
        days = emp["work_days"] or "L-S"
    except (KeyError, IndexError, TypeError):
        days = "L-S"
    return wd < 5 if days == "L-V" else True


def schedule_fields(body, existing=None):
    """Salida programada (opcional), dias laborales y comida por defecto del empleado."""
    exit_t = body.get("exit_time", existing["exit_time"] if existing else None)
    if exit_t in (None, ""):
        exit_t = None
    else:
        exit_t = time_field(exit_t, None)
    days = body.get("work_days", existing["work_days"] if existing else "L-S") or "L-S"
    if days not in ("L-V", "L-S"):
        raise ValueError("Los dias laborales deben ser L-V o L-S")
    meal = body.get("meal_minutes", existing["meal_minutes"] if existing else 60)
    try:
        meal = int(meal if meal not in (None, "") else 60)
    except (TypeError, ValueError):
        raise ValueError("La comida debe ser un numero de minutos")
    if meal < 0 or meal > 240:
        raise ValueError("La comida debe estar entre 0 y 240 minutos")
    return exit_t, days, meal


def require_time_rights(actor):
    """Solo el Administrador (rol superadmin) registra o corrige horas de entrada y salida."""
    if not actor or actor["role"] != "superadmin":
        raise ValueError("Solo el Administrador puede registrar o corregir las horas de entrada y salida.")


def optional_text_field(body, key, label, default=None, max_len=80):
    """Texto libre opcional de la ficha del empleado (limpia espacios y limita longitud)."""
    value = body.get(key, default)
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > max_len:
        raise ValueError(f"{label} no puede superar {max_len} caracteres")
    return text


def money_field(body, key, default):
    """Valor monetario editable desde la ficha; si no llega, usa el valor por defecto."""
    value = body.get(key)
    if value in (None, ""):
        return round(float(default), 2)
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Valor no valido en {key}")
    if amount < 0:
        raise ValueError(f"{key} no puede ser negativo")
    return round(amount, 2)


def time_field(value, default=DEFAULT_ENTRY_TIME):
    """Hora HH:MM validada."""
    if value in (None, ""):
        return default
    if to_minutes(str(value)) is None:
        raise ValueError("Hora de entrada no valida (use HH:MM)")
    return str(value)[:5]


def attendance_money_effect(absence, entry, exit_t, meal, scheduled, daily_salary,
                            workday_hours=None, fixed_amount=None):
    """Horas, dias y pesos que se descuentan segun el tipo de novedad."""
    wh = float(workday_hours or WORKDAY_HOURS)
    hourly = (float(daily_salary or 0) / wh) if wh else 0.0
    expected = scheduled or DEFAULT_ENTRY_TIME
    if absence == "Retardo":
        actual = to_minutes(entry)
        plan = to_minutes(expected)
        hours = round(max(0, (actual - plan) / 60.0), 4) if (actual is not None and plan is not None) else 0.0
        return hours, round(hours / wh, 4), round(hours * hourly, 2)
    if absence == "Salida anticipada":
        worked = calc_worked(entry or expected, exit_t, meal)
        hours = round(max(0.0, wh - worked), 4)
        return hours, round(hours / wh, 4), round(hours * hourly, 2)
    if absence == "Suspension":
        amount = fixed_amount if fixed_amount is not None else 85000.0
        return wh, 1.0, round(float(amount), 2)
    return 0.0, 0.0, 0.0


def norm_text(value):
    return (value or "").strip().lower()


def probation_info(position):
    """Devuelve la configuracion del cargo en prueba, o None."""
    key = norm_text(position)
    for name, cfg in PROBATION_ROLES.items():
        if norm_text(name) == key:
            return cfg
    return None


def salary_for_hours(hours, year=None):
    h = float(hours or WORKDAY_HOURS)
    pv = payroll_values(year)
    if h == 8 or h == 12:
        return pv["min_daily_salary"], pv["transport_monthly"]
    raise ValueError("La jornada debe ser 8 o 12 horas")


def group_for_position(position):
    """El cargo define el grupo por defecto; el campo pay_group puede override."""
    return GROUP_PROBATION if probation_info(position) else GROUP_PLANT


def pay_for_position(position, hours=None, year=None):
    """Jornada, sueldo diario y auxilio mensual segun el cargo elegido.

    ``hours`` permite crear personal de planta con jornada de 8 o 12 horas.
    ``year`` elige los valores de nomina del ano (por omision, el actual).
    En periodo de prueba la tarifa diaria la fija el cargo; la jornada solo
    cambia la base para calcular retardos y horas no trabajadas.
    """
    cfg = probation_info(position)
    if cfg:
        h = float(hours or WORKDAY_HOURS)
        return h, probation_rate_for(position, year), cfg["transport"]
    h = float(hours or WORKDAY_HOURS)
    daily, transport = salary_for_hours(h, year)
    return h, daily, transport


def employee_workday(emp):
    """Horas de jornada de un empleado (8 o 12), con 12 como respaldo."""
    try:
        h = float(emp["workday_hours"] or WORKDAY_HOURS)
    except (TypeError, KeyError, IndexError):
        h = WORKDAY_HOURS
    return h if h in (8.0, 12.0) else WORKDAY_HOURS


def normalize_workday(value, default=WORKDAY_HOURS):
    """Valida y normaliza la jornada a 8 o 12 horas."""
    try:
        h = float(value if value not in (None, "") else default)
    except (TypeError, ValueError):
        h = float(default)
    if h not in (8.0, 12.0):
        raise ValueError("La jornada debe ser 8 o 12 horas")
    return h


def group_for_employee_on_date(emp, work_date):
    """Grupo de nómina que aplica a una fecha concreta.

    Si el empleado tiene ``promotion_date``, los días anteriores al pase se
    liquidan como periodo de prueba y los días desde el pase como planta.
    """
    promo = None
    try:
        promo = emp["promotion_date"]
    except (KeyError, IndexError):
        promo = None
    if promo and work_date and str(work_date) < str(promo):
        return GROUP_PROBATION
    try:
        grp = emp["pay_group"]
    except (KeyError, IndexError):
        grp = None
    return grp or group_for_position(emp["position"])


def festive_pay_for(emp, group=None, work_date=None):
    """Pago adicional por laborar domingo/festivo (planta: valor del ano)."""
    grp = group or (emp["pay_group"] if "pay_group" in emp.keys() else group_for_position(emp["position"]))
    if grp == GROUP_PROBATION:
        return round(probation_employee_daily(emp, work_date), 2)
    return payroll_values(work_date)["festive_bonus_plant"]


def _probation_worked(att):
    """True si la fila de asistencia representa un dia efectivamente trabajado."""
    if not att:
        return False
    try:
        worked_hours = float(att["worked_hours"] or 0)
    except (TypeError, ValueError):
        worked_hours = 0.0
    try:
        origin = att["origin"] or ""
    except (KeyError, IndexError):
        origin = ""
    return bool(att["entry_time"] or att["exit_time"] or worked_hours > 0
                or origin == "Inicio de jornada")


def probation_payable_days(conn, emp, start_iso, end_iso):
    """Dias pagables de un empleado de periodo de prueba entre dos fechas.

    Mismas reglas que la nomina de periodo de prueba:
      - Dia normal trabajado (Ninguna / Retardo / Salida anticipada) de lunes a
        sabado: 1 dia del cargo.
      - Descanso autorizado de lunes a sabado: 1 dia del cargo.
      - Domingo o festivo trabajado (Descanso / Festivo con trabajo): 1 dia
        adicional del cargo.
    Solo cuentan fechas dentro de la vinculacion y en las que el empleado
    pertenece a periodo de prueba (antes de un pase a planta). Los descuentos
    manuales del dia se restan del dia. Los descuentos antiguos con motivo
    Prestamos siguen en la tabla discounts y tambien se restan; los prestamos
    nuevos viven en las tablas de prestamos y no generan filas en discounts.
    """
    if not start_iso or not end_iso or start_iso > end_iso:
        return []
    periods_map = load_employment_periods(conn)
    periods = employee_periods(emp, periods_map)
    discount_map = {}
    for d in conn.execute(
        """SELECT work_date, reason, amount FROM discounts
           WHERE employee_id=? AND work_date BETWEEN ? AND ?""",
        (emp["id"], start_iso, end_iso),
    ).fetchall():
        ds = str(d["work_date"])[:10]
        discount_map[ds] = round(discount_map.get(ds, 0.0) + float(d["amount"] or 0), 2)
    rows = conn.execute(
        """SELECT * FROM attendance
           WHERE employee_id=? AND work_date BETWEEN ? AND ?
           ORDER BY work_date""",
        (emp["id"], start_iso, end_iso),
    ).fetchall()
    out = []
    for att in rows:
        ds = str(att["work_date"])[:10]
        if not is_employed_on(periods, ds):
            continue
        if group_for_employee_on_date(emp, ds) != GROUP_PROBATION:
            continue
        atype = att["absence_type"] or "Ninguna"
        wd = date.fromisoformat(ds).weekday()
        worked = _probation_worked(att)
        kind = None
        if atype == "Descanso / Festivo" and worked:
            kind = "festivo"
        elif atype in ("Ninguna", "Retardo", "Salida anticipada") and worked and wd < 6:
            kind = "normal"
        elif atype == "Descanso autorizado" and wd < 6:
            kind = "normal"
        if not kind:
            continue
        daily = round(float(probation_employee_daily(emp, ds) or 0), 2)
        disc = round(float(discount_map.get(ds, 0.0) or 0), 2)
        out.append({
            "date": ds, "weekday": wd, "kind": kind,
            "daily": daily, "discount": disc,
            "amount": round(max(0.0, daily - disc), 2),
            "entry": att["entry_time"], "exit": att["exit_time"],
            "worked_hours": float(att["worked_hours"] or 0),
            "absence_type": atype,
            "origin": att["origin"] if "origin" in att.keys() else None,
        })
    return out


def probation_payment_days_for_range(conn, employee_id, start_iso, end_iso):
    """Mapa fecha -> datos del pago individual que ya cubrio ese dia."""
    rows = conn.execute(
        """SELECT d.work_date, d.payment_id, d.kind, d.amount, d.discount_amount,
                  p.payment_date, p.created_at
           FROM probation_payment_days d
           JOIN probation_payments p ON p.id=d.payment_id
           WHERE d.employee_id=? AND d.work_date BETWEEN ? AND ?
           ORDER BY d.work_date""",
        (employee_id, start_iso, end_iso),
    ).fetchall()
    return {
        str(r["work_date"])[:10]: {
            "payment_id": r["payment_id"], "kind": r["kind"],
            "amount": float(r["amount"] or 0),
            "discount_amount": float(r["discount_amount"] or 0),
            "payment_date": r["payment_date"],
            "created_at": r["created_at"],
        }
        for r in rows
    }


def migrate_legacy_weekly_payments(conn):
    """Pasa los pagos semanales antiguos al pago individual por dias.

    Por cada fila de weekly_payments crea un probation_payment y marca como
    pagados solo los dias que cubria ese pago (los dias con marca de reloj o
    trabajo, segun details["days"]). El pago semanal antiguo no contaba como
    pagado un Descanso autorizado sin marca; por eso no se marcan dias de mas.
    El monto pagado se conserva y se reparte entre los dias marcados.
    Es idempotente: usa weekly_payments.migrated.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(weekly_payments)").fetchall()}
    if "migrated" not in cols:
        return 0
    rows = conn.execute(
        "SELECT * FROM weekly_payments WHERE COALESCE(migrated,0)=0 ORDER BY id"
    ).fetchall()
    migrated = 0
    for w in rows:
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (w["employee_id"],)).fetchone()
        if not emp:
            conn.execute("UPDATE weekly_payments SET migrated=1 WHERE id=?", (w["id"],))
            continue
        try:
            d0 = date.fromisoformat(str(w["week_start"])[:10])
        except ValueError:
            conn.execute("UPDATE weekly_payments SET migrated=1 WHERE id=?", (w["id"],))
            continue
        d1 = d0 + timedelta(days=6)
        try:
            details = json.loads(w["details"] or "{}") or {}
        except (TypeError, ValueError):
            details = {}
        payable = probation_payable_days(conn, emp, d0.isoformat(), d1.isoformat())
        already = probation_payment_days_for_range(conn, emp["id"], d0.isoformat(), d1.isoformat())
        payable = [p for p in payable if p["date"] not in already]
        # El pago semanal viejo solo contaba dias con entrada/salida u horas
        # trabajadas. Se prefiere esos dias y se completa con el resto solo si
        # el pago antiguo cubrio mas dias que los que tienen marca de reloj.
        clock_dates = {
            str(r["work_date"])[:10]
            for r in conn.execute(
                """SELECT work_date FROM attendance
                   WHERE employee_id=? AND work_date BETWEEN ? AND ?
                     AND (entry_time IS NOT NULL OR exit_time IS NOT NULL
                          OR COALESCE(worked_hours,0) > 0)""",
                (emp["id"], d0.isoformat(), d1.isoformat()),
            ).fetchall()
        }
        daily = round(float(details.get("daily") or 0), 2)
        if daily <= 0:
            daily = round(float(probation_employee_daily(emp, d0.isoformat()) or 0), 2)
        legacy_amount = round(float(w["amount"] or 0), 2)
        try:
            legacy_days = int(details.get("days") or 0)
        except (TypeError, ValueError):
            legacy_days = 0
        if legacy_days <= 0 and daily > 0:
            legacy_days = int(round(legacy_amount / daily))
        if legacy_days > 0:
            preferred = [p for p in payable if p["date"] in clock_dates]
            rest = [p for p in payable if p["date"] not in clock_dates]
            chosen = sorted((preferred + rest)[:legacy_days], key=lambda p: p["date"])
        else:
            chosen = list(payable)
        # Se reparte el monto realmente pagado entre los dias elegidos para que
        # la suma de los dias coincida con el pago antiguo (sin descuentos
        # posteriores al pago que distorsionen el historial).
        amounts = []
        remaining = legacy_amount
        for idx, p in enumerate(chosen):
            if idx == len(chosen) - 1:
                amt = round(max(0.0, remaining), 2)
            else:
                amt = round(min(float(p["daily"]), max(0.0, remaining)), 2)
            amounts.append(amt)
            remaining = round(remaining - amt, 2)
        gross = round(sum(float(p["daily"]) for p in chosen), 2)
        discount = round(max(0.0, gross - legacy_amount), 2)
        paid_date = str(w["paid_at"] or "")[:10]
        if not _valid_iso_or(paid_date):
            paid_date = now_iso()[:10]
        days_count = len(chosen) if chosen else legacy_days
        cur = conn.execute(
            """INSERT INTO probation_payments
               (employee_id, payment_date, days_count, daily_rate, gross_amount,
                discount_amount, amount, notes, legacy_weekly_id, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (emp["id"], paid_date, days_count,
             daily, gross, discount, legacy_amount,
             f"Pago semanal anterior migrado ({d0.isoformat()} a {d1.isoformat()})",
             w["id"], w["paid_at"] or now_iso()),
        )
        pid = cur.lastrowid
        for p, amt in zip(chosen, amounts):
            day_discount = round(max(0.0, float(p["daily"]) - amt), 2)
            conn.execute(
                """INSERT OR IGNORE INTO probation_payment_days
                   (payment_id, employee_id, work_date, kind, daily_rate,
                    discount_amount, amount, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (pid, emp["id"], p["date"], p["kind"], p["daily"],
                 day_discount, amt, now_iso()),
            )
        conn.execute("UPDATE weekly_payments SET migrated=1 WHERE id=?", (w["id"],))
        migrated += 1
    return migrated


def salary_table(year=None):
    """Valores de la calculadora: sueldos, auxilio, bono y aportes del ano."""
    rows = []
    pv = payroll_values(year)
    min_monthly = pv["min_monthly_salary"]
    transport_monthly = pv["transport_monthly"]
    bonus_monthly = pv["bonus_monthly"]
    plant_month = round(min_monthly + transport_monthly + bonus_monthly, 2)

    def plant_row(hours):
        daily = pv["min_daily_salary"]
        return {
            "key": f"planta_{hours}", "label": f"Personal de planta · jornada {hours} h",
            "hours": f"{hours} h", "hours_num": hours,
            "hourly": round(daily / hours, 2),
            "daily": daily, "quarter": round(daily * 15, 2),
            "monthly": min_monthly,
            "transport_daily": pv["transport_daily"], "transport_quarter": round(transport_monthly / 2.0, 2),
            "transport_monthly": transport_monthly,
            "bonus_daily": pv["bonus_daily"], "bonus_quarter": round(bonus_monthly / 2.0, 2),
            "bonus_monthly": bonus_monthly,
            "health_daily": pv["health_daily"], "pension_daily": pv["pension_daily"],
            "gross_daily": pv["plant_daily_total"],
            "quarter_total": round(plant_month / 2.0, 2), "month_total": plant_month,
            "net_daily": round(pv["plant_daily_total"] - pv["health_daily"] - pv["pension_daily"], 2),
            "net_monthly": round(plant_month - pv["health_monthly"] - pv["pension_monthly"], 2),
            "year": pv["year"], "source_year": pv["source_year"],
        }

    rows.append(plant_row(12))
    rows.append(plant_row(8))
    for name, cfg in PROBATION_ROLES.items():
        daily = probation_rate_for(name, year) or cfg["daily"]
        rows.append({
            "key": "probation:" + name, "label": name, "hours": "12 h", "hours_num": 12,
            "hourly": round(daily / 12.0, 2),
            "daily": daily, "quarter": round(daily * 15, 2), "monthly": round(daily * 30, 2),
            "transport_daily": 0.0, "transport_quarter": 0.0, "transport_monthly": 0.0,
            "bonus_daily": 0.0, "bonus_quarter": 0.0, "bonus_monthly": 0.0,
            "health_daily": 0.0, "pension_daily": 0.0,
            "gross_daily": daily,
            "quarter_total": round(daily * 15, 2), "month_total": round(daily * 30, 2),
            "net_daily": daily, "net_monthly": round(daily * 30, 2),
        })
    return rows


def worked_days_since(conn, employee_id, hire_date):
    """Dias laborados reales: fechas con entrada/salida desde el ingreso."""
    if not hire_date:
        return 0
    row = conn.execute("""
        SELECT COUNT(DISTINCT work_date) AS n FROM attendance
        WHERE employee_id=? AND work_date>=?
          AND absence_type <> 'Descanso / Festivo'
          AND (entry_time IS NOT NULL OR exit_time IS NOT NULL)
    """, (employee_id, hire_date)).fetchone()
    return int(row["n"] or 0)


from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class Handler(BaseHTTPRequestHandler):
    server_version = "ControlHorario/1.0"

    # ---- autenticacion y permisos ----
    def current_session(self):
        token = auth.token_from_cookie(self.headers.get("Cookie"))
        if not token:
            set_actor(None)
            return None, None
        user = auth.get_session(token)
        set_actor(user)
        return token, user

    def require_auth(self, roles=None, allow_must_change=False):
        """Devuelve el usuario con sesion valida o responde 401/403 y devuelve None."""
        _, user = self.current_session()
        if not user:
            self.json_response({"error": "Sesión no iniciada. Inicia sesión para continuar."}, 401)
            return None
        if user["must_change"] and not allow_must_change:
            self.json_response({"error": "Debes cambiar tu PIN antes de continuar."}, 403)
            return None
        if roles and user["role"] not in roles:
            self.json_response({"error": "No tienes permiso para esta acción."}, 403)
            return None
        return user

    def require_admin(self):
        return self.require_auth(auth.ROLES_ADMIN)

    def _cookie_secure(self):
        return (os.environ.get("ASISTENCIA_COOKIE_SECURE") == "1"
                or self.headers.get("X-Forwarded-Proto", "").lower() == "https")

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        try:
            if (path.startswith("/api/")
                    and path not in ("/api/health", "/api/auth/me")
                    and not path.startswith("/api/employee/")):
                if not self.require_admin():
                    return
            if path == "/" or path == "/index.html":
                self.serve_static("index.html")
            elif path in ("/empleado", "/empleado/"):
                self.serve_static("empleado.html")
            elif path in ("/estacion", "/estacion/"):
                self.serve_static("estacion.html")
            elif path.startswith("/static/"):
                self.serve_static(path[len("/static/"):])
            elif path == "/api/employee/status":
                user = self.require_auth(roles=("empleado",), allow_must_change=True)
                if user:
                    self.employee_status(user)
            elif path == "/api/marks":
                work_date = qs.get("date", [datetime.now().strftime("%Y-%m-%d")])[0]
                self.json_response(marcacion.list_marks_for_date(work_date))
            elif path == "/api/marks/alerts":
                limit = qs.get("limit", ["50"])[0]
                self.json_response(marcacion.list_alerts(limit))
            elif path == "/api/work-center":
                self.json_response(marcacion.get_work_center())
            elif path == "/api/work-centers":
                self.json_response(marcacion.list_work_centers())
            elif path == "/api/kiosk/qr":
                self.json_response(marcacion.kiosk_state())
            elif path == "/api/file":
                self.serve_attachment(qs.get("path", [""])[0])
            elif path == "/api/health":
                self.json_response({"ok": True, "time": now_iso()})
            elif path == "/api/auth/me":
                _, user = self.current_session()
                if not user:
                    self.json_response({"error": "Sesión no iniciada"}, 401)
                else:
                    self.json_response({"user": auth.public_user(user)})
            elif path == "/api/access/summary":
                self.json_response(auth.access_summary())
            elif path == "/api/admin-users":
                self.list_admin_users()
            elif path.startswith("/api/employees/") and path.endswith("/access"):
                self.get_employee_access(int(path.split("/")[3]))
            elif path == "/api/absence-types":
                conn = get_conn()
                rows = conn.execute("SELECT * FROM absence_types ORDER BY name").fetchall()
                conn.close()
                self.json_response([row_to_dict(r) for r in rows])
            elif path == "/api/holidays":
                year = qs.get("year", [None])[0]
                conn = get_conn()
                sql = "SELECT holiday_date AS date, name FROM holidays"
                params = []
                if year:
                    sql += " WHERE substr(holiday_date,1,4)=?"
                    params.append(str(year))
                sql += " ORDER BY holiday_date"
                rows = conn.execute(sql, params).fetchall()
                conn.close()
                self.json_response([row_to_dict(r) for r in rows])
            elif path == "/api/employees":
                status = qs.get("status", ["all"])[0]
                search = qs.get("search", [""])[0].strip().lower()
                cargo = qs.get("cargo", [""])[0].strip()
                group = qs.get("group", [""])[0].strip()
                conn = get_conn()
                sql = "SELECT * FROM employees"
                params = []
                clauses = []
                if status in ("Activo", "Inactivo"):
                    clauses.append("status=?")
                    params.append(status)
                if search:
                    digits = re.sub(r"\D", "", search)
                    code_extra = ""
                    extra_params = []
                    if digits:
                        code_extra = " OR REPLACE(LOWER(code), '.', '') LIKE ?"
                        extra_params.append(f"%{digits}%")
                    clauses.append(
                        f"(LOWER(full_name) LIKE ? OR LOWER(code) LIKE ?{code_extra})"
                    )
                    params += [f"%{search}%", f"%{search}%"] + extra_params
                if cargo:
                    clauses.append("position=?")
                    params.append(cargo)
                if group in PROBATION_GROUPS:
                    clauses.append("pay_group=?")
                    params.append(group)
                if clauses:
                    sql += " WHERE " + " AND ".join(clauses)
                sql += " ORDER BY full_name"
                rows = conn.execute(sql, params).fetchall()
                access_by_emp = {}
                try:
                    for u in conn.execute(
                        "SELECT employee_id, username, must_change, is_active, blocked, last_login_at "
                        "FROM users WHERE employee_id IS NOT NULL"
                    ).fetchall():
                        access_by_emp[u["employee_id"]] = auth._access_status(u)
                except sqlite3.OperationalError:
                    access_by_emp = {}
                result = []
                for r in rows:
                    d = row_to_dict(r)
                    d["pay_group"] = d.get("pay_group") or group_for_position(r["position"])
                    d["is_probation"] = d["pay_group"] == GROUP_PROBATION
                    cfg = probation_info(r["position"])
                    if cfg:
                        d["probation_normal"] = cfg["normal"]
                        d["probation_daily"] = probation_rate_for(
                            r["position"], year_from_dateish(r["hire_date"], date.today().year)
                        )
                    d["access"] = access_by_emp.get(r["id"], {"status": "sin", "label": "Sin acceso"})
                    result.append(d)
                conn.close()
                self.json_response(result)
            elif path == "/api/salary-table":
                self.json_response(salary_table())
            elif path == "/api/payroll-values":
                self.list_payroll_values()
            elif path == "/api/positions":
                conn = get_conn()
                db_positions = [r["position"] for r in conn.execute(
                    "SELECT DISTINCT position FROM employees WHERE position IS NOT NULL AND position <> ''"
                ).fetchall()]
                conn.close()
                seen = set()
                positions = []
                for p in BASE_POSITIONS + db_positions:
                    key = norm_text(p)
                    if key and key not in seen:
                        seen.add(key)
                        positions.append(p)
                positions.sort(key=lambda x: (x not in BASE_POSITIONS, norm_text(x)))
                self.json_response(positions)
            elif path.startswith("/api/employees/") and path.endswith("/history"):
                eid = int(path.split("/")[3])
                conn = get_conn()
                rows = conn.execute("SELECT * FROM history WHERE entity_type='employee' AND entity_id=? ORDER BY id DESC", (eid,)).fetchall()
                conn.close()
                self.json_response([row_to_dict(r) for r in rows])
            elif path == "/api/attendance":
                emp_id = qs.get("employee_id", [None])[0]
                d = qs.get("date", [None])[0]
                month = qs.get("month", [None])[0]
                start = qs.get("start", [None])[0]
                end = qs.get("end", [None])[0]
                only_nov = qs.get("only_novelties", ["0"])[0] == "1"
                conn = get_conn()
                sql = """SELECT a.*, e.full_name, e.code, e.position, e.workday_hours
                         FROM attendance a JOIN employees e ON e.id=a.employee_id"""
                clauses = []
                params = []
                if emp_id:
                    clauses.append("a.employee_id=?")
                    params.append(int(emp_id))
                if d:
                    clauses.append("a.work_date=?")
                    params.append(d)
                if month:
                    clauses.append("substr(a.work_date,1,7)=?")
                    params.append(month)
                if start:
                    clauses.append("a.work_date>=?")
                    params.append(start)
                if end:
                    clauses.append("a.work_date<=?")
                    params.append(end)
                if only_nov:
                    clauses.append("a.absence_type<>'Ninguna'")
                if clauses:
                    sql += " WHERE " + " AND ".join(clauses)
                sql += " ORDER BY a.work_date, e.full_name"
                rows = conn.execute(sql, params).fetchall()
                editor_info = fetch_editor_info(conn, rows)
                result = [row_to_dict(r) for r in rows]
                for r in result:
                    ed = editor_info.get(r.get("id")) or {}
                    r["updated_by_name"] = ed.get("updated_by_name", "")
                    r["edited_at"] = ed.get("edited_at", "")
                if d:
                    # Hora de la primera marca del dia (para ordenar registrados).
                    first_marks = {}
                    for m in conn.execute(
                        """SELECT employee_id, MIN(marked_at) AS first_mark
                           FROM attendance_marks WHERE work_date=? GROUP BY employee_id""",
                        (d,),
                    ).fetchall():
                        first_marks[m["employee_id"]] = m["first_mark"]
                    for r in result:
                        r["mark_start_time"] = first_marks.get(r["employee_id"])
                conn.close()
                self.json_response(result)
            elif path == "/api/arrival":
                d = qs.get("date", [None])[0]
                conn = get_conn()
                sql = "SELECT a.*, e.full_name, e.code FROM arrival_compliance a JOIN employees e ON e.id=a.employee_id"
                params = []
                if d:
                    sql += " WHERE a.record_date=?"
                    params.append(d)
                sql += " ORDER BY e.full_name"
                rows = conn.execute(sql, params).fetchall()
                scheduled = {}
                if d:
                    for r in conn.execute("""SELECT employee_id, scheduled_entry FROM attendance
                        WHERE work_date=? AND scheduled_entry IS NOT NULL""", (d,)).fetchall():
                        scheduled[r["employee_id"]] = r["scheduled_entry"]
                conn.close()
                result = [row_to_dict(r) for r in rows]
                for r in result:
                    r["scheduled_entry"] = scheduled.get(r["employee_id"])
                self.json_response(result)
            elif path == "/api/compliance-summary":
                month = qs.get("month", [datetime.now().strftime("%Y-%m")])[0]
                tol_raw = qs.get("tolerance", [None])[0]
                try:
                    tol = int(tol_raw) if tol_raw not in (None, "") else DEFAULT_ARRIVAL_TOLERANCE
                except (TypeError, ValueError):
                    tol = DEFAULT_ARRIVAL_TOLERANCE
                self.json_response(build_compliance_summary(month, tol))
            elif path == "/api/punctuality-ranking":
                month = qs.get("month", [datetime.now().strftime("%Y-%m")])[0]
                limit = qs.get("limit", [None])[0]
                self.json_response(build_punctuality_ranking(month, int(limit) if limit else None))
            elif path == "/api/bonus-positions":
                period = qs.get("period", [None])[0]
                conn = get_conn()
                sql = "SELECT bp.*, e.full_name FROM bonus_positions bp JOIN employees e ON e.id=bp.employee_id"
                params = []
                if period:
                    sql += " WHERE bp.period=?"
                    params.append(period)
                sql += " ORDER BY bp.position"
                rows = conn.execute(sql, params).fetchall()
                conn.close()
                self.json_response([row_to_dict(r) for r in rows])
            elif path == "/api/probation/payments":
                self.list_probation_payments(qs)
            elif path == "/api/probation/payable-days":
                self.get_probation_payable_days(qs)
            elif path == "/api/bonuses":
                month = qs.get("month", [None])[0]
                emp_id = qs.get("employee_id", [None])[0]
                conn = get_conn()
                sql = """SELECT b.*, e.full_name, e.code FROM bonuses b
                         JOIN employees e ON e.id=b.employee_id"""
                clauses = []
                params = []
                if month:
                    clauses.append("substr(b.bonus_date,1,7)=?")
                    params.append(month)
                if emp_id:
                    clauses.append("b.employee_id=?")
                    params.append(int(emp_id))
                if clauses:
                    sql += " WHERE " + " AND ".join(clauses)
                sql += " ORDER BY b.bonus_date, e.full_name"
                rows = conn.execute(sql, params).fetchall()
                conn.close()
                self.json_response([row_to_dict(r) for r in rows])
            elif path == "/api/payslip":
                self.payslip_html(qs)
            elif path == "/api/summary":
                month = qs.get("month", [datetime.now().strftime("%Y-%m")])[0]
                period = qs.get("period", ["all"])[0]
                pay_rest = qs.get("pay_rest_day", ["0"])[0] == "1"
                group = qs.get("group", [GROUP_PLANT])[0]
                data = build_summary(month, period, pay_rest, group)
                self.json_response(data)
            elif path == "/api/novelties":
                month = qs.get("month", [datetime.now().strftime("%Y-%m")])[0]
                period = qs.get("period", ["all"])[0]
                include_none = qs.get("include_none", ["0"])[0] == "1"
                emp_id = qs.get("employee_id", [None])[0]
                self.json_response(build_novelties(month, period, include_none,
                                                   int(emp_id) if emp_id else None))
            elif path == "/api/export/summary.csv":
                month = qs.get("month", [datetime.now().strftime("%Y-%m")])[0]
                period = qs.get("period", ["all"])[0]
                pay_rest = qs.get("pay_rest_day", ["0"])[0] == "1"
                group = qs.get("group", [GROUP_PLANT])[0]
                self.export_summary_csv(month, period, pay_rest, group)
            elif path == "/api/export/summary.xlsx":
                month = qs.get("month", [datetime.now().strftime("%Y-%m")])[0]
                period = qs.get("period", ["all"])[0]
                pay_rest = qs.get("pay_rest_day", ["0"])[0] == "1"
                group = qs.get("group", [GROUP_PLANT])[0]
                self.export_summary_xlsx(month, period, pay_rest, group)
            elif path == "/api/export/summary.pdf":
                month = qs.get("month", [datetime.now().strftime("%Y-%m")])[0]
                period = qs.get("period", ["all"])[0]
                pay_rest = qs.get("pay_rest_day", ["0"])[0] == "1"
                group = qs.get("group", [GROUP_PLANT])[0]
                self.export_summary_pdf(month, period, pay_rest, group)
            elif path == "/api/export/zip":
                month = qs.get("month", [datetime.now().strftime("%Y-%m")])[0]
                period = qs.get("period", ["all"])[0]
                pay_rest = qs.get("pay_rest_day", ["0"])[0] == "1"
                group = qs.get("group", [GROUP_PLANT])[0]
                self.export_zip(month, period, pay_rest, group)
            elif path == "/api/export/attendance.csv":
                month = qs.get("month", [datetime.now().strftime("%Y-%m")])[0]
                self.export_attendance_csv(month)
            elif path == "/api/history":
                self.list_history(qs)
            elif path == "/api/history/options":
                self.history_options()
            elif path == "/api/discounts":
                self.json_response(self.list_discounts(qs))
            elif path == "/api/festive-works":
                self.list_festive_works(qs)
            elif path == "/api/retired":
                self.list_retired(qs)
            elif path == "/api/loans":
                self.json_response(self.list_loans(qs))
            elif re.match(r"^/api/loans/\d+/pdf$", path):
                self.loan_pdf(int(path.split("/")[3]), inline=qs.get("inline", ["0"])[0] == "1")
            elif re.match(r"^/api/loans/\d+$", path):
                loan_id = int(path.split("/")[3])
                conn = get_conn()
                try:
                    payload = self._get_loan_payload(conn, loan_id)
                except ValueError as e:
                    conn.close()
                    self.json_response({"error": str(e)}, 404)
                    return
                conn.close()
                self.json_response(payload)
            elif re.match(r"^/api/employees/\d+/settlement-preview$", path):
                self.employee_settlement_preview(int(path.split("/")[3]))
            else:
                self.json_response({"error": "Not found"}, 404)
        except ValueError as e:
            self.json_response({"error": str(e)}, 400)
        except Exception as e:
            self.json_response({"error": str(e)}, 500)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = parse_body(self)
        try:
            if path == "/api/auth/login":
                self.auth_login(body)
                return
            if path == "/api/auth/logout":
                self.auth_logout()
                return
            if path == "/api/auth/change-pin":
                user = self.require_auth(allow_must_change=True)
                if not user:
                    return
                self.auth_change_pin(user, body)
                return
            if path == "/api/auth/change-password":
                token, user = self.current_session()
                if not user:
                    self.json_response({"error": "Sesión no iniciada. Inicia sesión para continuar."}, 401)
                    return
                if user["role"] not in auth.ROLES_ADMIN:
                    self.json_response({"error": "Solo las cuentas de administración cambian contraseña aquí."}, 403)
                    return
                self.auth_change_password(user, token, body)
                return
            if path == "/api/employee/login":
                self.employee_login(body)
                return
            if path == "/api/employee/mark":
                user = self.require_auth(roles=("empleado",))
                if not user:
                    return
                self.employee_mark(user, body)
                return
            if not self.require_admin():
                return
            if path == "/api/work-center":
                self.save_work_center(body)
            elif path == "/api/work-centers":
                self.create_work_center(body)
            elif path.startswith("/api/work-centers/") and path.endswith("/activate"):
                self.set_work_center_active(int(path.split("/")[3]), True)
            elif path.startswith("/api/work-centers/") and path.endswith("/deactivate"):
                self.set_work_center_active(int(path.split("/")[3]), False)
            elif path == "/api/kiosk/mark":
                self.kiosk_mark(body)
            elif path == "/api/admin-users":
                self.create_admin_user(body)
            elif path.startswith("/api/admin-users/") and path.endswith("/block"):
                self.set_admin_blocked(int(path.split("/")[3]), True)
            elif path.startswith("/api/admin-users/") and path.endswith("/unblock"):
                self.set_admin_blocked(int(path.split("/")[3]), False)
            elif path.startswith("/api/admin-users/") and path.endswith("/reset-password"):
                self.reset_admin_password(int(path.split("/")[3]), body)
            elif path.startswith("/api/employees/") and "/access" in path:
                self.employee_access_action(path, body)
            elif path == "/api/employees":
                self.create_employee(body)
            elif path == "/api/employees/probation-promote":
                # Compatibilidad: ahora el pase a planta es manual, sin exigir 20 dias.
                self.promote_to_plant(body)
            elif path == "/api/employees/promote-to-planta":
                self.promote_to_plant(body)
            elif path == "/api/probation/payments":
                self.create_probation_payment(body)
            elif path == "/api/probation/pay":
                raise ValueError("El pago semanal en grupo fue reemplazado por el pago individual por dias. "
                                 "Selecciona empleado y dias en la pestana de periodo de prueba.")
            elif path == "/api/festive-work":
                self.save_festive_work(body)
            elif path == "/api/payroll-values":
                self.save_payroll_values(body)
            elif path == "/api/payroll-values/apply":
                self.apply_payroll_values(body)
            elif path == "/api/holidays":
                self.create_holiday(body)
            elif path == "/api/holidays/load-co":
                self.load_colombia_holidays(body)
            elif path.startswith("/api/employees/") and path.endswith("/deactivate"):
                eid = int(path.split("/")[3])
                self.deactivate_employee(eid, body)
            elif path.startswith("/api/employees/") and path.endswith("/activate"):
                eid = int(path.split("/")[3])
                self.activate_employee(eid, body)
            elif path == "/api/loans":
                self.create_loan(body)
            elif re.match(r"^/api/loans/\d+/payments$", path):
                self.register_loan_payment(int(path.split("/")[3]), body)
            elif re.match(r"^/api/loans/\d+/cancel$", path):
                self.cancel_loan(int(path.split("/")[3]), body)
            elif path == "/api/attendance/batch":
                self.save_attendance_batch(body)
            elif path == "/api/attendance/rest-day-all":
                self.rest_day_all_route(body)
            elif path == "/api/attendance/auto-absences/clear":
                self.clear_auto_absences(body)
            elif path == "/api/arrival/batch":
                self.save_arrival_batch(body)
            elif path == "/api/permissions/range":
                self.save_permission_range(body)
            elif path == "/api/upload":
                self.upload_file(body)
            elif path == "/api/close-period":
                self.close_period(body)
            elif path == "/api/bonus-positions/auto":
                self.auto_bonus_positions(body)
            elif path == "/api/bonus-positions":
                self.create_bonus_position(body)
            elif path == "/api/bonuses":
                self.create_bonus(body)
            elif path == "/api/discounts":
                self.create_discount(body)
            else:
                self.json_response({"error": "Not found"}, 404)
        except ValueError as e:
            self.json_response({"error": str(e)}, 400)
        except Exception as e:
            self.json_response({"error": str(e)}, 500)

    def do_PUT(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = parse_body(self)
        try:
            if not self.require_admin():
                return
            if path.startswith("/api/employees/"):
                eid = int(path.split("/")[3])
                self.update_employee(eid, body)
            elif path.startswith("/api/work-centers/"):
                cid = int(path.split("/")[3])
                self.save_work_center(body, center_id=cid)
            elif path.startswith("/api/attendance/"):
                aid = int(path.split("/")[3])
                self.update_attendance(aid, body)
            elif path.startswith("/api/discounts/"):
                self.update_discount(int(path.split("/")[3]), body)
            elif re.match(r"^/api/loans/\d+$", path):
                self.update_loan(int(path.split("/")[3]), body)
            elif re.match(r"^/api/festive-works/\d+$", path):
                self.update_festive_work(int(path.split("/")[3]), body)
            elif re.match(r"^/api/history/\d+$", path):
                self.update_history(int(path.split("/")[3]), body)
            else:
                self.json_response({"error": "Not found"}, 404)
        except ValueError as e:
            self.json_response({"error": str(e)}, 400)
        except Exception as e:
            self.json_response({"error": str(e)}, 500)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if not self.require_admin():
                return
            if path.startswith("/api/bonuses/"):
                bid = int(path.split("/")[3])
                conn = get_conn()
                conn.execute("DELETE FROM bonuses WHERE id=?", (bid,))
                conn.commit()
                conn.close()
                log_history("bonus", bid, "delete", "Bono eliminado")
                self.json_response({"ok": True})
            elif path.startswith("/api/employees/"):
                eid = int(path.split("/")[3])
                self.delete_employee(eid)
            elif path.startswith("/api/attendance/"):
                aid = int(path.split("/")[3])
                conn = get_conn()
                row = conn.execute(
                    """SELECT a.employee_id, a.work_date, a.absence_type, a.origin, e.full_name
                       FROM attendance a LEFT JOIN employees e ON e.id=a.employee_id
                       WHERE a.id=?""",
                    (aid,)
                ).fetchone()
                if not row:
                    conn.close()
                    raise ValueError("Registro no encontrado")
                conn.execute("DELETE FROM attendance WHERE id=?", (aid,))
                # La llegada del día se elimina con la asistencia para que el
                # resumen de cumplimiento no quede con datos huérfanos.
                conn.execute(
                    "DELETE FROM arrival_compliance WHERE employee_id=? AND record_date=?",
                    (row["employee_id"], row["work_date"])
                )
                # Un registro borrado a mano no debe ser recreado por el vigilante
                # de faltas automaticas para el mismo empleado y dia.
                conn.execute(
                    """INSERT INTO auto_absence_skips (employee_id, work_date, reason, created_by, created_at)
                       VALUES (?,?,?,?,?)
                       ON CONFLICT(employee_id, work_date) DO UPDATE SET
                         reason=excluded.reason, created_by=excluded.created_by, created_at=excluded.created_at""",
                    (row["employee_id"], row["work_date"], "Registro eliminado manualmente",
                     current_actor_id(), now_iso())
                )
                conn.commit()
                conn.close()
                log_history("attendance", aid, "delete",
                            f"{row['full_name'] or ('Empleado #' + str(row['employee_id']))} | "
                            f"{row['work_date']} | Novedad eliminada: {row['absence_type']}")
                self.json_response({"ok": True})
            elif path.startswith("/api/holidays/"):
                self.delete_holiday(path.split("/")[3])
            elif path.startswith("/api/bonus-positions/"):
                bid = int(path.split("/")[3])
                conn = get_conn()
                conn.execute("DELETE FROM bonus_positions WHERE id=?", (bid,))
                conn.commit()
                conn.close()
                self.json_response({"ok": True})
            elif path.startswith("/api/discounts/"):
                self.delete_discount(int(path.split("/")[3]))
            elif re.match(r"^/api/loans/\d+$", path):
                self.delete_loan(int(path.split("/")[3]))
            elif re.match(r"^/api/festive-works/\d+$", path):
                self.delete_festive_work(int(path.split("/")[3]))
            elif re.match(r"^/api/probation/payments/\d+$", path):
                self.delete_probation_payment(int(path.rstrip("/").split("/")[-1]))
            else:
                self.json_response({"error": "Not found"}, 404)
        except ValueError as e:
            self.json_response({"error": str(e)}, 400)
        except Exception as e:
            self.json_response({"error": str(e)}, 500)

    def json_response(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in getattr(self, "_extra_headers", []):
            self.send_header(name, value)
        self._extra_headers = []
        self.end_headers()
        self.wfile.write(body)

    def serve_static(self, rel):
        rel = rel.lstrip("/").replace("..", "")
        fpath = os.path.join(STATIC_DIR, rel)
        if not os.path.isfile(fpath):
            self.json_response({"error": "Not found"}, 404)
            return
        ext = os.path.splitext(fpath)[1].lower()
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".png": "image/png",
            ".ico": "image/x-icon",
        }.get(ext, "application/octet-stream")
        with open(fpath, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        # Sin caché: tras desplegar, el navegador debe cargar el HTML/JS/CSS nuevos.
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def serve_attachment(self, rel):
        """Sirve un comprobante solo si está dentro de 'comprobantes de nomina'."""
        base = os.path.dirname(BASE_DIR)
        root = os.path.realpath(os.path.join(base, "comprobantes de nomina"))
        clean = (rel or "").replace("\\", "/").lstrip("/")
        if not clean or ".." in clean.split("/"):
            self.json_response({"error": "Ruta no permitida"}, 404)
            return
        fpath = os.path.realpath(os.path.join(base, clean))
        if (not fpath.startswith(root + os.sep)) or not os.path.isfile(fpath):
            self.json_response({"error": "Archivo no encontrado"}, 404)
            return
        ctype = mimetypes.guess_type(fpath)[0] or "application/octet-stream"
        with open(fpath, "rb") as f:
            data = f.read()
        fname = os.path.basename(fpath).replace('"', "")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Disposition", f'inline; filename="{fname}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # ---- autenticacion ----
    def auth_login(self, body):
        user, error = auth.authenticate(body.get("username"), body.get("password"))
        if error:
            message, status = error
            self.json_response({"error": message}, status)
            return
        token = auth.create_session(user["id"])
        self._extra_headers = [("Set-Cookie", auth.build_cookie(token, self._cookie_secure()))]
        set_actor(user)
        log_history("auth", user["id"], "login", f"Inicio de sesión: {user['username']}")
        self.json_response({"ok": True, "user": auth.public_user(user)})

    def auth_logout(self):
        token, user = self.current_session()
        if token:
            auth.delete_session(token)
        if user:
            log_history("auth", user["id"], "logout", f"Cierre de sesión: {user['username']}")
        set_actor(None)
        self._extra_headers = [("Set-Cookie", auth.build_cookie("", self._cookie_secure(), clear=True))]
        self.json_response({"ok": True})

    def auth_change_password(self, user, token, body):
        try:
            auth.change_password(user, body.get("current_password"), body.get("new_password"))
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        # Cierra las demás sesiones abiertas y conserva la actual.
        auth.delete_user_sessions(user["id"], keep_token=token)
        log_history("user", user["id"], "change_password",
                    f"Contraseña actualizada por {user['username']}")
        self.json_response({"ok": True})

    # ---- portal movil del empleado ----
    def employee_login(self, body):
        user, error = auth.authenticate(body.get("username"), body.get("pin"))
        if error:
            message, status = error
            self.json_response({"error": message}, status)
            return
        if user["role"] != "empleado":
            self.json_response({"error": "Ingresa con tu cédula y PIN de empleado."}, 403)
            return
        conn = get_conn()
        emp = conn.execute("SELECT status FROM employees WHERE id=?", (user["employee_id"],)).fetchone()
        conn.close()
        if not emp or emp["status"] != "Activo":
            self.json_response({"error": "El empleado está inactivo. Contacta a la administración."}, 403)
            return
        token = auth.create_session(user["id"])
        self._extra_headers = [("Set-Cookie", auth.build_cookie(token, self._cookie_secure()))]
        set_actor(user)
        log_history("auth", user["id"], "login",
                    f"Inicio de sesión de empleado: {user['username']}")
        self.json_response({
            "ok": True,
            "user": auth.public_user(user),
            "status": marcacion.marks_status(user["employee_id"]),
        })

    def employee_status(self, user):
        self.json_response({
            "user": auth.public_user(user),
            "status": marcacion.marks_status(user["employee_id"]),
        })

    def employee_mark(self, user, body):
        if not user["employee_id"]:
            self.json_response({"error": "Este usuario no está enlazado a un empleado."}, 400)
            return
        guard_conn = get_conn()
        if self.holiday_guard([datetime.now().strftime("%Y-%m-%d")], body, guard_conn):
            guard_conn.close()
            return
        guard_conn.close()
        bucket, error = marcacion.verify_code(body.get("token"))
        if error:
            self.json_response({"error": error}, 400)
            return
        try:
            mark = marcacion.register_mark(
                user["employee_id"], body.get("mark_type"), "movil",
                body.get("latitude"), body.get("longitude"), body.get("accuracy"),
                qr_window=bucket,
            )
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        apply_mark_to_attendance(user["employee_id"], mark["work_date"])
        detail = f"{mark['label']} desde portal móvil"
        if mark["alert"]:
            detail += f" | {mark['alert']}"
        log_history("mark", mark["id"], "create", detail)
        self.json_response({
            "ok": True,
            "mark": mark,
            "status": marcacion.marks_status(user["employee_id"], mark["work_date"]),
        })

    # ---- estacion fija (QR + respaldo por cedula y PIN) ----
    def save_work_center(self, body, center_id=None):
        try:
            center = marcacion.update_work_center(
                body.get("name"), body.get("latitude"), body.get("longitude"),
                body.get("radius_m"), center_id=center_id
            )
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        log_history("work_center", center["id"], "update",
                    f"Sede {center['name']}: radio {center['radius_m']} m")
        self.json_response({"ok": True, "work_center": center})

    def create_work_center(self, body):
        try:
            center = marcacion.create_work_center(
                body.get("name"), body.get("latitude"), body.get("longitude"),
                body.get("radius_m")
            )
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        log_history("work_center", center["id"], "create",
                    f"Sede {center['name']}: radio {center['radius_m']} m")
        self.json_response({"ok": True, "work_center": center}, 201)

    def set_work_center_active(self, center_id, active):
        try:
            center = marcacion.set_work_center_active(center_id, active)
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        log_history("work_center", center["id"], "update",
                    f"Sede {center['name']} {'activada' if active else 'desactivada'}")
        self.json_response({"ok": True, "work_center": center})

    def kiosk_mark(self, body):
        """Respaldo de la estación: el empleado escribe cédula y PIN en el PC."""
        user, error = auth.authenticate(body.get("username"), body.get("pin"))
        if error:
            message, status = error
            self.json_response({"error": message}, status)
            return
        if user["role"] != "empleado" or not user["employee_id"]:
            self.json_response({"error": "Ingresa con la cédula y el PIN de un empleado."}, 403)
            return
        if user["must_change"]:
            self.json_response({
                "error": "Primero el empleado debe cambiar el PIN 0000 desde su celular en el portal del empleado."
            }, 403)
            return
        conn = get_conn()
        emp = conn.execute(
            "SELECT full_name, status FROM employees WHERE id=?", (user["employee_id"],)
        ).fetchone()
        if not emp or emp["status"] != "Activo":
            conn.close()
            self.json_response({"error": "El empleado está inactivo. Contacta a la administración."}, 403)
            return
        if self.holiday_guard([datetime.now().strftime("%Y-%m-%d")], body, conn):
            conn.close()
            return
        conn.close()
        status = marcacion.marks_status(user["employee_id"])
        mark_type = body.get("mark_type") or status["next_type"]
        if not mark_type:
            msg = ("El conductor ya completó sus marcas de hoy."
                   if status.get("driver") else "El empleado ya completó sus marcas de hoy.")
            self.json_response({"error": msg}, 400)
            return
        try:
            mark = marcacion.register_mark(user["employee_id"], mark_type, "estacion")
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        apply_mark_to_attendance(user["employee_id"], mark["work_date"])
        log_history("mark", mark["id"], "create",
                    f"{mark['label']} de {emp['full_name']} desde estación (cédula + PIN) | {mark['alert']}")
        self.json_response({
            "ok": True,
            "employee": emp["full_name"],
            "mark": mark,
            "status": marcacion.marks_status(user["employee_id"], mark["work_date"]),
        })

    def auth_change_pin(self, user, body):
        if user["role"] != "empleado":
            self.json_response({"error": "Solo los empleados cambian su PIN desde aquí."}, 400)
            return
        try:
            auth.change_employee_pin(user, body.get("current_pin"), body.get("new_pin"))
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        log_history("access", user["employee_id"] or user["id"], "change_pin", "PIN personal actualizado")
        self.json_response({"ok": True})

    # ---- accesos de empleados ----
    def get_employee_access(self, eid):
        conn = get_conn()
        emp = conn.execute("SELECT id FROM employees WHERE id=?", (eid,)).fetchone()
        conn.close()
        if not emp:
            self.json_response({"error": "Empleado no encontrado."}, 404)
            return
        self.json_response(auth.employee_access_detail(eid))

    def employee_access_action(self, path, body=None):
        body = body or {}
        parts = path.strip("/").split("/")
        try:
            eid = int(parts[2])
        except (IndexError, ValueError):
            self.json_response({"error": "Empleado no válido."}, 400)
            return
        action = parts[4] if len(parts) > 4 else "create"
        conn = get_conn()
        emp = conn.execute("SELECT id, full_name FROM employees WHERE id=?", (eid,)).fetchone()
        conn.close()
        if not emp:
            self.json_response({"error": "Empleado no encontrado."}, 404)
            return
        try:
            if action == "create":
                auth.create_employee_access(eid)
                log_history("access", eid, "create", f"Acceso creado con PIN genérico 0000 para {emp['full_name']}")
            elif action == "reset":
                auth.reset_employee_pin(eid)
                log_history("access", eid, "reset_pin", "PIN restablecido a 0000; sesiones cerradas")
            elif action == "set-pin":
                auth.set_employee_pin(eid, body.get("pin"))
                log_history("access", eid, "set_pin",
                            f"PIN personal asignado por administración para {emp['full_name']} (sin cambio obligatorio)")
            elif action == "unlock":
                auth.unlock_employee(eid)
                log_history("access", eid, "unlock", "Cuenta desbloqueada")
            elif action == "close-sessions":
                auth.close_employee_sessions(eid)
                log_history("access", eid, "close_sessions", "Sesiones cerradas por la administración")
            elif action == "deactivate":
                auth.set_access_active(eid, False)
                log_history("access", eid, "deactivate", "Acceso desactivado")
            elif action == "activate":
                auth.set_access_active(eid, True)
                log_history("access", eid, "activate", "Acceso activado")
            else:
                self.json_response({"error": "Acción no válida."}, 404)
                return
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        self.json_response({"ok": True, "access": auth.employee_access_detail(eid)})

    # ---- cuentas de administracion (solo superadmin) ----
    def list_admin_users(self):
        if not self.require_auth(("superadmin",)):
            return
        self.json_response(auth.list_admin_users())

    def create_admin_user(self, body):
        actor = self.require_auth(("superadmin",))
        if not actor:
            return
        try:
            new_user = auth.create_admin(
                body.get("username"), body.get("display_name"), body.get("password"), body.get("role")
            )
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        log_history("user", new_user["id"], "create_admin",
                    f"Cuenta creada: {new_user['username']} ({new_user['role']})")
        self.json_response({"ok": True, "user": new_user}, 201)

    def set_admin_blocked(self, user_id, blocked):
        actor = self.require_auth(("superadmin",))
        if not actor:
            return
        if actor["id"] == user_id and blocked:
            self.json_response({"error": "No puedes bloquear tu propia cuenta."}, 400)
            return
        try:
            target = auth.set_admin_blocked(user_id, blocked)
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        log_history("user", user_id, "block_admin" if blocked else "unblock_admin",
                    f"Cuenta {'bloqueada' if blocked else 'desbloqueada'}: {target['username']}")
        self.json_response({"ok": True, "user": target})

    def reset_admin_password(self, user_id, body):
        actor = self.require_auth(("superadmin",))
        if not actor:
            return
        try:
            target = auth.reset_admin_password(user_id, body.get("password"))
        except ValueError as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        log_history("user", user_id, "reset_password",
                    f"Contraseña restablecida: {target['username']}")
        self.json_response({"ok": True, "user": target})

    # ---- valores de nomina por ano ----
    def list_payroll_values(self):
        conn = get_conn()
        try:
            rows = conn.execute("""
                SELECT pv.*, u.display_name AS updated_by_name, u.username AS updated_by_username
                FROM payroll_values pv LEFT JOIN users u ON u.id = pv.updated_by
                ORDER BY pv.year
            """).fetchall()
            today_year = date.today().year
            current = payroll_values(today_year, conn)
            values = []
            for r in rows:
                item = payroll_values(int(r["year"]), conn)
                item["updated_at"] = r["updated_at"]
                item["updated_by_name"] = r["updated_by_name"] or ""
                values.append(item)
        finally:
            conn.close()
        _, user = self.current_session()
        self.json_response({
            "current_year": today_year,
            "current": current,
            "values": values,
            "year_min": PAYROLL_VALUES_YEAR_MIN,
            "year_max": PAYROLL_VALUES_YEAR_MAX,
            "can_edit": bool(user and user["role"] in auth.ROLES_ADMIN),
        })

    def save_payroll_values(self, body):
        actor = self.require_auth(auth.ROLES_ADMIN)
        if not actor:
            return
        try:
            year = int(body.get("year") or 0)
        except (TypeError, ValueError):
            raise ValueError("Ano no valido")
        if year < PAYROLL_VALUES_YEAR_MIN or year > PAYROLL_VALUES_YEAR_MAX:
            raise ValueError(
                f"El ano debe estar entre {PAYROLL_VALUES_YEAR_MIN} y {PAYROLL_VALUES_YEAR_MAX}"
            )
        def amount(key, label, allow_zero=True):
            if body.get(key) in (None, ""):
                raise ValueError(f"{label} es obligatorio")
            value = money_field(body, key, 0)
            if not allow_zero and value <= 0:
                raise ValueError(f"{label} debe ser mayor que cero")
            return value
        min_monthly = amount("min_monthly_salary", "El salario minimo mensual", allow_zero=False)
        transport_monthly = amount("transport_monthly", "El auxilio de transporte")
        bonus_monthly = amount("bonus_monthly", "El bono no prestacional")
        festive_bonus = amount("festive_bonus_plant", "El pago festivo de planta")
        probation_aux = amount("probation_aux_daily", "La tarifa diaria del auxiliar en periodo de prueba", allow_zero=False)
        probation_driver = amount("probation_driver_daily", "La tarifa diaria del conductor en periodo de prueba", allow_zero=False)
        probation_legacy = amount("probation_legacy_daily", "La tarifa diaria de Aux. Bodega Antiguo", allow_zero=False)
        conn = get_conn()
        try:
            existed = conn.execute("SELECT 1 FROM payroll_values WHERE year=?", (year,)).fetchone()
            now = now_iso()
            conn.execute("""
                INSERT INTO payroll_values
                    (year, min_monthly_salary, transport_monthly, bonus_monthly, festive_bonus_plant,
                     probation_aux_daily, probation_driver_daily, probation_legacy_daily, updated_by, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(year) DO UPDATE SET
                    min_monthly_salary=excluded.min_monthly_salary,
                    transport_monthly=excluded.transport_monthly,
                    bonus_monthly=excluded.bonus_monthly,
                    festive_bonus_plant=excluded.festive_bonus_plant,
                    probation_aux_daily=excluded.probation_aux_daily,
                    probation_driver_daily=excluded.probation_driver_daily,
                    probation_legacy_daily=excluded.probation_legacy_daily,
                    updated_by=excluded.updated_by,
                    updated_at=excluded.updated_at
            """, (year, min_monthly, transport_monthly, bonus_monthly, festive_bonus,
                  probation_aux, probation_driver, probation_legacy, actor["id"], now))
            conn.commit()
            result = payroll_values(year, conn)
        finally:
            conn.close()
        log_history("payroll_values", year, "update" if existed else "create",
                    f"Valores de nomina {year}: SMMLV ${min_monthly:,.2f}/mes, auxilio ${transport_monthly:,.2f}/mes, "
                    f"bono ${bonus_monthly:,.2f}/mes, festivo planta ${festive_bonus:,.2f}, "
                    f"auxiliar prueba ${probation_aux:,.2f}/dia, conductor prueba ${probation_driver:,.2f}/dia, "
                    f"Aux. Bodega Antiguo ${probation_legacy:,.2f}/dia")
        self.json_response({"ok": True, "created": not existed, "values": result})

    def apply_payroll_values(self, body):
        actor = self.require_auth(auth.ROLES_ADMIN)
        if not actor:
            return
        try:
            year = int(body.get("year") or 0)
        except (TypeError, ValueError):
            raise ValueError("Ano no valido")
        if year < PAYROLL_VALUES_YEAR_MIN or year > PAYROLL_VALUES_YEAR_MAX:
            raise ValueError(
                f"El ano debe estar entre {PAYROLL_VALUES_YEAR_MIN} y {PAYROLL_VALUES_YEAR_MAX}"
            )
        preview = bool(body.get("preview"))
        conn = get_conn()
        updated = 0
        try:
            cfg = conn.execute("SELECT * FROM payroll_values WHERE year=?", (year,)).fetchone()
            if not cfg:
                raise ValueError(f"El ano {year} no tiene valores configurados. Guardalos primero.")
            pv = payroll_values(year, conn)
            emp_rows = conn.execute("""
                SELECT id, code, full_name, position, pay_group, workday_hours, daily_salary,
                       transport_allowance, bonus_monthly
                FROM employees WHERE status='Activo' AND pay_group IN (?,?)
                ORDER BY full_name
            """, (GROUP_PLANT, GROUP_PROBATION)).fetchall()
            changes = []
            for e in emp_rows:
                grp = e["pay_group"] or group_for_position(e["position"])
                old_daily = round(float(e["daily_salary"] or 0), 2)
                old_transport = round(float(e["transport_allowance"] or 0), 2)
                old_bonus = (float(e["bonus_monthly"])
                             if e["bonus_monthly"] is not None else None)
                if grp == GROUP_PROBATION:
                    new_daily = probation_rate_for(e["position"], year) or old_daily
                    new_transport = old_transport
                    new_bonus = old_bonus
                    bonus_rule = "No aplica en periodo de prueba"
                    changed = abs(old_daily - new_daily) > 0.005
                else:
                    new_daily = pv["min_daily_salary"]
                    new_transport = pv["transport_monthly"]
                    if old_bonus is not None and round(old_bonus, 2) == 0:
                        new_bonus = 0.0
                        bonus_rule = "Conserva bono 0"
                    else:
                        new_bonus = pv["bonus_monthly"]
                        bonus_rule = "Bono del ano" if old_bonus is not None else "Toma el bono del ano"
                    changed = (
                        abs(old_daily - new_daily) > 0.005
                        or abs(old_transport - new_transport) > 0.005
                        or (old_bonus is None and new_bonus != 0)
                        or (old_bonus is not None and abs(old_bonus - new_bonus) > 0.005)
                    )
                changes.append({
                    "employee_id": e["id"], "code": e["code"] or "",
                    "full_name": e["full_name"], "position": e["position"] or "",
                    "group": grp,
                    "workday_hours": float(e["workday_hours"] or WORKDAY_HOURS),
                    "old_daily_salary": old_daily, "new_daily_salary": new_daily,
                    "old_transport_allowance": old_transport, "new_transport_allowance": new_transport,
                    "old_bonus_monthly": old_bonus, "new_bonus_monthly": new_bonus,
                    "bonus_rule": bonus_rule, "changed": changed,
                })
            pending = sum(1 for c in changes if c["changed"])
            if not preview:
                now = now_iso()
                for c in changes:
                    if not c["changed"]:
                        continue
                    if c["group"] == GROUP_PROBATION:
                        conn.execute("""UPDATE employees SET daily_salary=?, updated_at=? WHERE id=?""",
                                     (c["new_daily_salary"], now, c["employee_id"]))
                    else:
                        conn.execute("""UPDATE employees SET daily_salary=?, transport_allowance=?,
                            bonus_monthly=?, updated_at=? WHERE id=?""",
                                     (c["new_daily_salary"], c["new_transport_allowance"],
                                      c["new_bonus_monthly"], now, c["employee_id"]))
                    updated += 1
                conn.commit()
        finally:
            conn.close()
        if preview:
            self.json_response({
                "ok": True, "preview": True, "year": year, "values": pv,
                "employees": changes, "count": len(changes), "pending": pending,
            })
            return
        log_history("payroll_values", year, "apply_employees",
                    f"Valores {year} aplicados a {updated} empleado(s) activo(s) de planta y periodo de prueba "
                    f"(de {len(changes)}; bono 0 conservado). Planta: sueldo diario {pv['min_daily_salary']}, "
                    f"auxilio {pv['transport_monthly']}, bono {pv['bonus_monthly']}; "
                    f"prueba: auxiliar {pv['probation_aux_daily']}/dia, conductor {pv['probation_driver_daily']}/dia, "
                    f"Aux. Bodega Antiguo {pv['probation_legacy_daily']}/dia")
        self.json_response({
            "ok": True, "preview": False, "year": year, "updated": updated,
            "total": len(changes), "pending": pending, "values": pv,
        })

    def clear_auto_absences(self, body):
        """Quita las faltas injustificadas automaticas de un dia (p. ej. si la
        estacion QR no estuvo disponible). No toca marcas ni otros registros y
        evita que el vigilante las vuelva a generar para esas fechas."""
        work_date = str(body.get("work_date") or "").strip() or datetime.now().strftime("%Y-%m-%d")
        date.fromisoformat(work_date)
        conn = get_conn()
        rows = []
        try:
            rows = conn.execute("""
                SELECT a.id, a.employee_id, e.full_name
                FROM attendance a JOIN employees e ON e.id=a.employee_id
                WHERE a.work_date=? AND a.absence_type='Falta injustificada'
                  AND COALESCE(a.origin,'')='Automática'
                  AND a.entry_time IS NULL AND a.exit_time IS NULL
                ORDER BY e.full_name
            """, (work_date,)).fetchall()
            now = now_iso()
            actor = current_actor_id()
            for r in rows:
                conn.execute("DELETE FROM attendance WHERE id=?", (r["id"],))
                conn.execute("""
                    INSERT INTO auto_absence_skips (employee_id, work_date, reason, created_by, created_at)
                    VALUES (?,?,?,?,?)
                    ON CONFLICT(employee_id, work_date) DO UPDATE SET
                      reason=excluded.reason, created_by=excluded.created_by, created_at=excluded.created_at
                """, (r["employee_id"], work_date, "Falta automática retirada por el administrador",
                      actor, now))
            conn.commit()
        finally:
            conn.close()
        names = [r["full_name"] for r in rows]
        if names:
            detail = ", ".join(names[:12]) + ("..." if len(names) > 12 else "")
            log_history("attendance", None, "clear_auto_absences",
                        f"{work_date}: {len(names)} falta(s) automática(s) retirada(s): {detail}")
        self.json_response({"ok": True, "work_date": work_date, "removed": len(names),
                            "employees": names})

    # ---- employees ----
    def create_employee(self, body):
        name = (body.get("full_name") or "").strip()
        if not name:
            raise ValueError("El nombre es obligatorio")
        position = (body.get("position") or "").strip()
        if not position:
            raise ValueError("Selecciona el cargo")
        # El cargo fija el sueldo; la jornada puede ser 8 o 12 horas.
        hours = normalize_workday(body.get("workday_hours"))
        hire_year = year_from_dateish(body.get("hire_date"), date.today().year)
        hours, daily, transport = pay_for_position(position, hours, hire_year)
        daily = money_field(body, "daily_salary", daily)
        transport = money_field(body, "transport_allowance", transport)
        entry_time = time_field(body.get("entry_time"))
        exit_time, work_days, meal_minutes = schedule_fields(body)
        bonus_monthly = money_field(body, "bonus_monthly", payroll_values(hire_year)["bonus_monthly"])
        eps = optional_text_field(body, "eps", "La EPS")
        pension_fund = optional_text_field(body, "pension_fund", "El fondo de pensiones")
        conn = get_conn()
        cur = conn.execute("""
            INSERT INTO employees (code, full_name, position, pay_group, hire_date, daily_salary,
            workday_hours, rest_day, status, id_number, phone, emergency_contact, emergency_phone,
            notes, transport_allowance, entry_time, exit_time, work_days, meal_minutes, bonus_monthly,
            eps, pension_fund, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            body.get("code"), name, position, group_for_position(position), body.get("hire_date"),
            daily, hours, "Domingo", "Activo", body.get("id_number"), body.get("phone"),
            body.get("emergency_contact"), body.get("emergency_phone"), body.get("notes"),
            transport, entry_time, exit_time, work_days, meal_minutes, bonus_monthly,
            eps, pension_fund, now_iso(), now_iso()
        ))
        eid = cur.lastrowid
        period_start = _valid_iso_or(body.get("hire_date")) or date.today().isoformat()
        now = now_iso()
        conn.execute(
            """INSERT INTO employment_periods
               (employee_id, start_date, end_date, kind, notes, created_by, created_at)
               VALUES (?,?,NULL,'ingreso',?,?,?)""",
            (eid, period_start, "Vinculación inicial", current_actor_id(), now),
        )
        conn.commit()
        conn.close()
        extra = f" | {position}: ${daily:,.2f}/dia"
        if transport:
            extra += f" + auxilio ${transport:,.2f}/mes"
        log_history("employee", eid, "create", f"Empleado creado: {name}{extra}")
        self.json_response({"id": eid, "ok": True, "daily_salary": daily,
                            "transport_allowance": transport, "workday_hours": hours}, 201)

    def update_employee(self, eid, body):
        conn = get_conn()
        existing = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not existing:
            conn.close()
            raise ValueError("Empleado no encontrado")
        position = (body.get("position", existing["position"]) or "").strip()
        if not position:
            raise ValueError("Selecciona el cargo")
        # La jornada se puede corregir en cualquier momento (8 o 12 horas).
        requested_hours = body.get("workday_hours")
        if requested_hours in (None, ""):
            requested_hours = existing["workday_hours"] if norm_text(position) == norm_text(existing["position"]) else WORKDAY_HOURS
        hours = normalize_workday(requested_hours)
        current_year = date.today().year
        if probation_info(position):
            _, default_daily, default_transport = pay_for_position(position, hours, current_year)
        else:
            default_daily, default_transport = salary_for_hours(hours, current_year)
        # Sueldo, auxilio y hora de entrada se pueden editar libremente desde la ficha.
        daily = money_field(body, "daily_salary", default_daily)
        transport = money_field(body, "transport_allowance", default_transport)
        entry_time = time_field(body.get("entry_time", existing["entry_time"]), existing["entry_time"] or DEFAULT_ENTRY_TIME)
        exit_time, work_days, meal_minutes = schedule_fields(body, existing)
        default_bonus = (existing["bonus_monthly"] if existing["bonus_monthly"] is not None
                         else payroll_values(current_year)["bonus_monthly"])
        bonus_monthly = money_field(body, "bonus_monthly", default_bonus)
        eps = optional_text_field(body, "eps", "La EPS", existing["eps"])
        pension_fund = optional_text_field(body, "pension_fund", "El fondo de pensiones", existing["pension_fund"])
        salary_note = ""
        if (norm_text(position) != norm_text(existing["position"])
                or float(existing["workday_hours"] or WORKDAY_HOURS) != hours):
            salary_note = f" | cargo {position}, jornada {hours:g} h: ${daily:,.2f}/dia"
        # La fecha de pase a planta se puede corregir desde la ficha del empleado.
        promo_date = body.get("promotion_date", existing["promotion_date"])
        if promo_date in ("", None):
            promo_date = None
        if promo_date:
            date.fromisoformat(str(promo_date))
        if probation_info(position):
            promo_date = None
        new_id_number = body.get("id_number", existing["id_number"])
        try:
            username_change = auth.validate_employee_username(conn, eid, new_id_number)
        except ValueError:
            conn.close()
            raise
        code_final = body.get("code", existing["code"])
        name_final = body.get("full_name", existing["full_name"])
        hire_final = body.get("hire_date", existing["hire_date"])
        phone_final = body.get("phone", existing["phone"])
        em_contact_final = body.get("emergency_contact", existing["emergency_contact"])
        em_phone_final = body.get("emergency_phone", existing["emergency_phone"])
        notes_final = body.get("notes", existing["notes"])
        conn.execute("""
            UPDATE employees SET code=?, full_name=?, position=?, pay_group=?, hire_date=?,
            daily_salary=?, workday_hours=?, rest_day=?, id_number=?, phone=?,
            emergency_contact=?, emergency_phone=?, notes=?, transport_allowance=?,
            promotion_date=?, entry_time=?, exit_time=?, work_days=?, meal_minutes=?, bonus_monthly=?,
            eps=?, pension_fund=?, updated_at=?
            WHERE id=?
        """, (
            code_final,
            name_final,
            position,
            group_for_position(position),
            hire_final,
            daily, hours,
            "Domingo",
            new_id_number,
            phone_final,
            em_contact_final,
            em_phone_final,
            notes_final,
            transport,
            promo_date, entry_time, exit_time, work_days, meal_minutes, bonus_monthly,
            eps, pension_fund, now_iso(), eid
        ))
        auth.apply_employee_username(conn, username_change)
        # La fecha de ingreso editable es la del primer periodo cuando aun no
        # hay reincorporaciones; con historial de reingresos no se reescribe.
        new_hire = _valid_iso_or(body.get("hire_date", existing["hire_date"]))
        if new_hire:
            periods = conn.execute(
                "SELECT id FROM employment_periods WHERE employee_id=? ORDER BY start_date, id",
                (eid,),
            ).fetchall()
            if len(periods) == 1:
                conn.execute("UPDATE employment_periods SET start_date=? WHERE id=?",
                             (new_hire, periods[0]["id"]))
        conn.commit()
        conn.close()

        def _hist_txt(v):
            return str(v).strip() if v not in (None, "") else "—"

        def _hist_money(v):
            try:
                return f"${float(v or 0):,.2f}"
            except (TypeError, ValueError):
                return str(v or "—")

        changes = []

        def _hist_change(label, old, new, fmt=None):
            o = fmt(old) if fmt else _hist_txt(old)
            n = fmt(new) if fmt else _hist_txt(new)
            if o != n:
                changes.append(f"{label}: {o} -> {n}")

        _hist_change("Codigo", existing["code"], code_final)
        _hist_change("Nombre", existing["full_name"], name_final)
        _hist_change("Cargo", existing["position"], position)
        _hist_change("Grupo", existing["pay_group"], group_for_position(position))
        _hist_change("Fecha de ingreso", existing["hire_date"], hire_final)
        _hist_change("Cedula", existing["id_number"], new_id_number)
        _hist_change("Telefono", existing["phone"], phone_final)
        _hist_change("Contacto de emergencia", existing["emergency_contact"], em_contact_final)
        _hist_change("Telefono de emergencia", existing["emergency_phone"], em_phone_final)
        _hist_change("Observaciones", existing["notes"], notes_final)
        _hist_change("Sueldo diario", existing["daily_salary"], daily, _hist_money)
        _hist_change("Auxilio de transporte", existing["transport_allowance"], transport, _hist_money)
        _hist_change("Bono mensual", existing["bonus_monthly"], bonus_monthly, _hist_money)
        _hist_change("Jornada", existing["workday_hours"], hours, lambda v: f"{float(v or 0):g} h")
        _hist_change("Hora de entrada", existing["entry_time"], entry_time)
        _hist_change("Hora de salida", existing["exit_time"], exit_time)
        _hist_change("Dias laborales", existing["work_days"], work_days)
        _hist_change("Tiempo de comida", existing["meal_minutes"], meal_minutes,
                     lambda v: f"{int(float(v or 0))} min")
        _hist_change("EPS", existing["eps"], eps)
        _hist_change("Fondo de pensiones", existing["pension_fund"], pension_fund)
        _hist_change("Fecha de pase a planta", existing["promotion_date"], promo_date)
        detail = f"{name_final} | Datos de empleado actualizados"
        if changes:
            detail += " | " + " | ".join(changes)
        else:
            detail += " | Sin cambios en los campos editables"
        log_history("employee", eid, "update", detail)
        if username_change:
            log_history(
                "employee", eid, "sync_username",
                "Usuario de acceso actualizado: "
                f"{username_change['old_username']} -> {username_change['username']}",
            )
        self.json_response({"ok": True, "daily_salary": daily,
                            "transport_allowance": transport, "workday_hours": hours})

    def promote_to_plant(self, body):
        """Pase manual de periodo de prueba a nomina de planta.

        La fecha es editable: puede ser anterior o posterior al día en que se
        registra la novedad. La nómina prorratea la quincena usando esa fecha.
        """
        eid = int(body.get("employee_id") or body.get("id") or 0)
        conn = get_conn()
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            conn.close()
            raise ValueError("Empleado no encontrado")
        group = emp["pay_group"] or group_for_position(emp["position"])
        if group != GROUP_PROBATION:
            conn.close()
            raise ValueError("El empleado ya pertenece a la nomina de planta")
        cfg = probation_info(emp["position"])
        position = cfg["normal"] if cfg else (emp["position"] or "Auxiliar de Bodega")
        old = emp["position"]
        old_daily = float(emp["daily_salary"] or 0)
        promo_date = body.get("promotion_date") or datetime.now().strftime("%Y-%m-%d")
        promo_date = str(promo_date)[:10]
        date.fromisoformat(promo_date)
        pv = payroll_values(promo_date)
        new_daily = pv["min_daily_salary"]
        new_transport = pv["transport_monthly"]
        # Si el empleado tenia bono 0 (excepcion), se conserva; si no, toma el del ano.
        stored_bonus = float(emp["bonus_monthly"]) if emp["bonus_monthly"] is not None else None
        new_bonus = 0.0 if stored_bonus == 0 else pv["bonus_monthly"]
        extra_note = (body.get("notes") or "").strip()
        note = (f"Pase a planta efectivo {promo_date} (registrado {now_iso()[:10]}): "
                f"{old} -> {position}; minimo ${new_daily:,.2f}/dia + "
                f"auxilio ${new_transport:,.2f}/mes + bono no prestacional "
                f"${new_bonus:,.2f}/mes.")
        if extra_note:
            note += f" {extra_note}"
        notes = ((emp["notes"] or "") + " " + note).strip()
        hours = employee_workday(emp)
        conn.execute("""UPDATE employees SET pay_group=?, position=?, daily_salary=?,
            transport_allowance=?, workday_hours=?, promotion_date=?,
            promotion_from_position=?, promotion_from_daily=?, promotion_notes=?,
            notes=?, bonus_monthly=?, updated_at=? WHERE id=?""",
            (GROUP_PLANT, position, new_daily, new_transport,
             hours, promo_date, old, old_daily, extra_note, notes, new_bonus, now_iso(), eid))
        conn.commit()
        conn.close()
        log_history("employee", eid, "promotion_to_plant",
                    f"{old} -> {position} | efectivo {promo_date} | grupo planta | "
                    f"sueldo {new_daily} | auxilio {new_transport} | "
                    f"bono {new_bonus} | tarifa prueba anterior {old_daily}")
        self.json_response({"ok": True, "position": position, "pay_group": GROUP_PLANT,
                            "daily_salary": new_daily,
                            "transport_allowance": new_transport,
                            "bonus_monthly": new_bonus,
                            "promotion_date": promo_date, "workday_hours": hours})

    # ---- pagos individuales de periodo de prueba ----
    def get_probation_payable_days(self, qs):
        """Dias pagables del mes para un empleado de prueba (calendario)."""
        emp_id = int(qs.get("employee_id", ["0"])[0] or 0)
        month = (qs.get("month", [""])[0] or "").strip()[:7]
        if not re.match(r"^\d{4}-\d{2}$", month):
            month = date.today().strftime("%Y-%m")
        conn = get_conn()
        try:
            emp = conn.execute("SELECT * FROM employees WHERE id=?", (emp_id,)).fetchone()
            if not emp:
                raise ValueError("Empleado no encontrado")
            start, end = period_bounds(month, "all")
            payable = probation_payable_days(conn, emp, start, end)
            paid_map = probation_payment_days_for_range(conn, emp_id, start, end)
            days = []
            pending_count = 0
            pending_amount = 0.0
            pending_gross = 0.0
            pending_discount = 0.0
            paid_count = 0
            paid_amount = 0.0
            for p in payable:
                paid = paid_map.get(p["date"])
                item = dict(p)
                item["status"] = "pagado" if paid else "pendiente"
                item["payment_id"] = paid.get("payment_id") if paid else None
                item["paid_payment_date"] = paid.get("payment_date") if paid else None
                item["paid_amount"] = paid.get("amount") if paid else None
                if paid:
                    paid_count += 1
                    paid_amount += float(paid.get("amount") or 0)
                else:
                    pending_count += 1
                    pending_amount += float(p["amount"] or 0)
                    pending_gross += float(p["daily"] or 0)
                    pending_discount += float(p["discount"] or 0)
                days.append(item)
            daily_rate = round(float(probation_employee_daily(emp, start) or 0), 2)
            self.json_response({
                "employee": {
                    "id": emp["id"], "full_name": emp["full_name"], "code": emp["code"],
                    "position": emp["position"], "status": emp["status"],
                    "pay_group": emp["pay_group"], "promotion_date": emp["promotion_date"],
                    "daily_rate": daily_rate,
                },
                "month": month, "start": start, "end": end,
                "days": days,
                "totals": {
                    "pending_count": pending_count,
                    "pending_gross": round(pending_gross, 2),
                    "pending_discount": round(pending_discount, 2),
                    "pending_amount": round(pending_amount, 2),
                    "paid_count": paid_count,
                    "paid_amount": round(paid_amount, 2),
                },
            })
        finally:
            conn.close()

    def _probation_payment_payload(self, conn, row):
        pay = row_to_dict(row)
        pay["amount"] = round(float(pay.get("amount") or 0), 2)
        pay["gross_amount"] = round(float(pay.get("gross_amount") or 0), 2)
        pay["discount_amount"] = round(float(pay.get("discount_amount") or 0), 2)
        pay["daily_rate"] = round(float(pay.get("daily_rate") or 0), 2)
        days = conn.execute(
            """SELECT work_date, kind, daily_rate, discount_amount, amount
               FROM probation_payment_days WHERE payment_id=? ORDER BY work_date""",
            (pay["id"],),
        ).fetchall()
        pay["days"] = [{
            "date": d["work_date"], "kind": d["kind"],
            "daily_rate": round(float(d["daily_rate"] or 0), 2),
            "discount_amount": round(float(d["discount_amount"] or 0), 2),
            "amount": round(float(d["amount"] or 0), 2),
        } for d in days]
        pay["dates"] = [d["work_date"] for d in days]
        pay["legacy"] = bool(pay.get("legacy_weekly_id"))
        pay["days_count"] = int(pay.get("days_count") or len(days))
        return pay

    def list_probation_payments(self, qs):
        month = (qs.get("month", [""])[0] or "").strip()[:7]
        emp_id = qs.get("employee_id", [None])[0]
        conn = get_conn()
        sql = """SELECT p.*, e.full_name, e.code, e.position
                 FROM probation_payments p JOIN employees e ON e.id=p.employee_id"""
        clauses = []
        params = []
        if month:
            clauses.append(
                """(EXISTS (SELECT 1 FROM probation_payment_days d
                            WHERE d.payment_id=p.id AND substr(d.work_date,1,7)=?)
                    OR (NOT EXISTS (SELECT 1 FROM probation_payment_days d WHERE d.payment_id=p.id)
                        AND substr(p.payment_date,1,7)=?))"""
            )
            params.extend([month, month])
        if emp_id:
            clauses.append("p.employee_id=?")
            params.append(int(emp_id))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY p.payment_date DESC, p.id DESC"
        rows = conn.execute(sql, params).fetchall()
        result = [self._probation_payment_payload(conn, r) for r in rows]
        conn.close()
        self.json_response(result)

    def create_probation_payment(self, body):
        """Registra un pago individual con los dias seleccionados del calendario."""
        emp_id = int(body.get("employee_id") or 0)
        raw_dates = body.get("dates") or []
        if isinstance(raw_dates, str):
            raw_dates = [x.strip() for x in raw_dates.split(",") if x.strip()]
        dates = []
        for ds in raw_dates:
            ds = str(ds or "").strip()[:10]
            if not _valid_iso_or(ds):
                raise ValueError(f"Fecha invalida en la seleccion: {ds or '(vacia)'}")
            if ds not in dates:
                dates.append(ds)
        if not dates:
            raise ValueError("Selecciona al menos un dia en el calendario")
        dates.sort()
        notes = (body.get("notes") or "").strip()[:300]
        payment_date = _valid_iso_or(body.get("payment_date")) or date.today().isoformat()
        conn = get_conn()
        try:
            emp = conn.execute("SELECT * FROM employees WHERE id=?", (emp_id,)).fetchone()
            if not emp:
                raise ValueError("Empleado no encontrado")
            start, end = dates[0], dates[-1]
            payable = {p["date"]: p for p in probation_payable_days(conn, emp, start, end)}
            paid_map = probation_payment_days_for_range(conn, emp_id, start, end)
            selected = []
            for ds in dates:
                if ds not in payable:
                    raise ValueError(
                        f"El dia {fmt_date_dmy(ds)} no es un dia pagable de periodo de prueba "
                        f"para {emp['full_name']} (no tiene asistencia trabajada valida)."
                    )
                if ds in paid_map:
                    raise ValueError(
                        f"El dia {fmt_date_dmy(ds)} ya fue pagado en el pago "
                        f"#{paid_map[ds]['payment_id']} ({paid_map[ds]['payment_date']})."
                    )
                selected.append(payable[ds])
            gross = round(sum(float(p["daily"] or 0) for p in selected), 2)
            discount = round(sum(float(p["discount"] or 0) for p in selected), 2)
            amount = round(sum(float(p["amount"] or 0) for p in selected), 2)
            daily_rate = round(gross / len(selected), 2) if selected else 0.0
            now = now_iso()
            cur = conn.execute(
                """INSERT INTO probation_payments
                   (employee_id, payment_date, days_count, daily_rate, gross_amount,
                    discount_amount, amount, notes, created_by, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (emp_id, payment_date, len(selected), daily_rate, gross, discount,
                 amount, notes, current_actor_id(), now),
            )
            pid = cur.lastrowid
            for p in selected:
                conn.execute(
                    """INSERT INTO probation_payment_days
                       (payment_id, employee_id, work_date, kind, daily_rate,
                        discount_amount, amount, created_at)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (pid, emp_id, p["date"], p["kind"], p["daily"],
                     p["discount"], p["amount"], now),
                )
            conn.commit()
            row = conn.execute(
                """SELECT p.*, e.full_name, e.code, e.position
                   FROM probation_payments p JOIN employees e ON e.id=p.employee_id
                   WHERE p.id=?""", (pid,)
            ).fetchone()
            payload = self._probation_payment_payload(conn, row)
        finally:
            conn.close()
        labels = ", ".join(
            f"{fmt_date_dmy(p['date'])}{' (festivo)' if p['kind'] == 'festivo' else ''}"
            for p in selected
        )
        log_history(
            "probation_payment", pid, "pay",
            f"{emp['full_name']} | Pago individual de {len(selected)} dia(s): {labels} | "
            f"Dias ${gross:,.2f} - descuentos ${discount:,.2f} = ${amount:,.2f} | "
            f"Tarifa ${daily_rate:,.2f}/dia | Fecha de pago {payment_date}"
            + (f" | Nota: {notes}" if notes else ""),
        )
        self.json_response({"ok": True, "id": pid, "payment": payload}, 201)

    def delete_probation_payment(self, pid):
        conn = get_conn()
        try:
            row = conn.execute(
                """SELECT p.*, e.full_name FROM probation_payments p
                   JOIN employees e ON e.id=p.employee_id WHERE p.id=?""", (pid,)
            ).fetchone()
            if not row:
                raise ValueError("Pago no encontrado")
            day_rows = conn.execute(
                "SELECT work_date, kind, amount FROM probation_payment_days WHERE payment_id=? ORDER BY work_date",
                (pid,),
            ).fetchall()
            conn.execute("DELETE FROM probation_payment_days WHERE payment_id=?", (pid,))
            conn.execute("DELETE FROM probation_payments WHERE id=?", (pid,))
            conn.commit()
        finally:
            conn.close()
        dates_txt = ", ".join(fmt_date_dmy(d["work_date"]) for d in day_rows) or "sin dias"
        log_history(
            "probation_payment", pid, "cancel",
            f"{row['full_name']} | Pago anulado: {len(day_rows)} dia(s) ({dates_txt}) | "
            f"${float(row['amount'] or 0):,.2f} | Los dias quedan disponibles para volver a pagar",
        )
        self.json_response({"ok": True, "released_days": len(day_rows)})

    # ---- historial ----
    def _history_employee_map(self, conn, rows):
        """Nombres de empleado relacionados con cada fila del historial."""
        by_type = {}
        for r in rows:
            eid = r["entity_id"]
            if eid is None:
                continue
            by_type.setdefault(r["entity_type"], set()).add(eid)
        maps = {}

        def fetch(sql, ids):
            if not ids:
                return {}
            marks = ",".join("?" for _ in ids)
            return {r["id"]: r["name"] for r in conn.execute(sql.format(marks=marks), list(ids)).fetchall()}

        def single(table):
            return f"""SELECT x.id, e.full_name AS name FROM {table} x
                       JOIN employees e ON e.id=x.employee_id WHERE x.id IN ({{marks}})"""

        ids = by_type.get("employee", set()) | by_type.get("access", set())
        if ids:
            m = fetch("SELECT id, full_name AS name FROM employees WHERE id IN ({marks})", ids)
            maps["employee"] = maps["access"] = m
        for et in ("attendance", "permission"):
            if by_type.get(et):
                maps[et] = fetch(single("attendance"), by_type[et])
        if by_type.get("discount"):
            maps["discount"] = fetch(single("discounts"), by_type["discount"])
        if by_type.get("loan"):
            maps["loan"] = fetch(single("loans"), by_type["loan"])
        if by_type.get("probation_payment"):
            maps["probation_payment"] = fetch(single("probation_payments"), by_type["probation_payment"])
        if by_type.get("weekly_payment"):
            maps["weekly_payment"] = fetch(single("weekly_payments"), by_type["weekly_payment"])
        if by_type.get("bonus"):
            maps["bonus"] = fetch(single("bonuses"), by_type["bonus"])
        if by_type.get("bonus_position"):
            maps["bonus_position"] = fetch(single("bonus_positions"), by_type["bonus_position"])
        return maps

    def list_history(self, qs):
        try:
            limit = max(1, min(5000, int(qs.get("limit", ["100"])[0] or 100)))
        except (TypeError, ValueError):
            limit = 100
        entity = (qs.get("entity_type", [""])[0] or "").strip()
        action = (qs.get("action", [""])[0] or "").strip()
        q = (qs.get("q", [""])[0] or "").strip()
        date_from = _valid_iso_or(qs.get("date_from", [""])[0])
        date_to = _valid_iso_or(qs.get("date_to", [""])[0])
        clauses = ["1=1"]
        params = []
        if entity:
            clauses.append("h.entity_type=?")
            params.append(entity)
        if action:
            clauses.append("h.action=?")
            params.append(action)
        if date_from:
            clauses.append("substr(h.created_at,1,10) >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("substr(h.created_at,1,10) <= ?")
            params.append(date_to)
        if q:
            like = f"%{q.lower()}%"
            clauses.append(
                "(lower(COALESCE(h.details,'')) LIKE ? OR lower(COALESCE(h.action,'')) LIKE ? "
                "OR lower(COALESCE(h.entity_type,'')) LIKE ? OR lower(COALESCE(u.display_name,'')) LIKE ? "
                "OR lower(COALESCE(u.username,'')) LIKE ?)"
            )
            params.extend([like] * 5)
        sql = f"""SELECT h.*, u.username AS user_username, u.display_name AS user_name,
                         eu.username AS editor_username, eu.display_name AS editor_name
                  FROM history h LEFT JOIN users u ON u.id=h.user_id
                  LEFT JOIN users eu ON eu.id=h.edited_by
                  WHERE {' AND '.join(clauses)}
                  ORDER BY h.id DESC LIMIT ?"""
        params.append(limit)
        conn = get_conn()
        rows = conn.execute(sql, params).fetchall()
        emp_map = self._history_employee_map(conn, rows)
        conn.close()
        result = []
        for r in rows:
            d = row_to_dict(r)
            d["entity_label"] = HISTORY_ENTITY_LABELS.get(
                d.get("entity_type"), (d.get("entity_type") or "Sistema").capitalize())
            d["action_label"] = HISTORY_ACTION_LABELS.get(
                d.get("action"), (d.get("action") or "").replace("_", " ").capitalize())
            det = str(d.get("details") or "")
            d["details_parts"] = [p.strip() for p in det.split(" | ") if p.strip()] or [det or "(sin detalle)"]
            d["was_edited"] = bool(d.get("edited_at"))
            d["editor_name"] = d.get("editor_name") or d.get("editor_username") or ""
            d["employee_name"] = (emp_map.get(d.get("entity_type")) or {}).get(d.get("entity_id")) or ""
            result.append(d)
        self.json_response(result)

    def history_options(self):
        conn = get_conn()
        ent = conn.execute(
            "SELECT entity_type AS value, COUNT(*) AS n FROM history GROUP BY entity_type ORDER BY n DESC"
        ).fetchall()
        act = conn.execute(
            "SELECT action AS value, COUNT(*) AS n FROM history GROUP BY action ORDER BY n DESC"
        ).fetchall()
        conn.close()
        self.json_response({
            "entities": [{
                "value": r["value"],
                "label": HISTORY_ENTITY_LABELS.get(r["value"], (r["value"] or "").capitalize()),
                "count": r["n"],
            } for r in ent if r["value"]],
            "actions": [{
                "value": r["value"],
                "label": HISTORY_ACTION_LABELS.get(r["value"], (r["value"] or "").replace("_", " ").capitalize()),
                "count": r["n"],
            } for r in act if r["value"]],
        })

    def update_history(self, hid, body):
        """Edita el detalle de un registro del historial conservando el original."""
        new_details = (body.get("details") or "").strip()
        if not new_details:
            raise ValueError("El detalle del historial no puede quedar vacio")
        if len(new_details) > 2000:
            raise ValueError("El detalle es demasiado largo (maximo 2000 caracteres)")
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM history WHERE id=?", (hid,)).fetchone()
            if not row:
                raise ValueError("Registro del historial no encontrado")
            old = row["details"] or ""
            if new_details == old:
                self.json_response({"ok": True, "id": hid, "unchanged": True})
                return
            conn.execute(
                """UPDATE history SET original_details=COALESCE(original_details, details),
                   details=?, edited_by=?, edited_at=? WHERE id=?""",
                (new_details, current_actor_id(), now_iso(), hid),
            )
            conn.commit()
        finally:
            conn.close()
        log_history(
            "history", hid, "edit",
            f"Registro del historial #{hid} editado | Antes: {old[:600]} | Despues: {new_details[:600]}",
        )
        self.json_response({"ok": True, "id": hid})

    # ---- festivos de Colombia ----
    def holiday_guard(self, dates, body, conn):
        """Pide confirmacion si alguna fecha es festivo no laborado.

        Devuelve True cuando ya respondio al cliente con la advertencia; en ese
        caso quien llama debe terminar (cerrando su conexion). Con
        confirm_holiday=true la accion continua.
        """
        if body.get("confirm_holiday"):
            return False
        found = []
        for ds in sorted(set(str(x)[:10] for x in dates if x)):
            name = holiday_name(ds, conn)
            if name:
                found.append({"date": ds, "name": name})
        if not found:
            return False
        if len(found) == 1:
            msg = (f"El {fmt_date_dmy(found[0]['date'])} es día festivo no laborado "
                   f"({found[0]['name']}). ¿Quiere realizar la acción?")
        else:
            labels = ", ".join(f"{fmt_date_dmy(h['date'])} ({h['name']})" for h in found)
            msg = f"Los días {labels} son festivos no laborados. ¿Quiere realizar la acción?"
        self.json_response({
            "needs_holiday_confirm": True,
            "holidays": found,
            "message": msg,
        })
        return True

    def _holiday_conflicts(self, conn, dates):
        """Filas de Vacaciones o falta automatica que caen en los festivos."""
        conflicts = []
        for ds in sorted(set(str(x)[:10] for x in dates if x)):
            rows = conn.execute("""
                SELECT a.id, a.employee_id, a.work_date, a.absence_type, e.full_name
                FROM attendance a JOIN employees e ON e.id=a.employee_id
                WHERE a.work_date=?
                  AND (a.absence_type='Vacaciones'
                       OR (a.absence_type='Falta injustificada' AND a.origin='Automática'))
                ORDER BY e.full_name
            """, (ds,)).fetchall()
            for r in rows:
                conflicts.append({
                    "id": r["id"], "employee_id": r["employee_id"],
                    "full_name": r["full_name"], "date": r["work_date"],
                    "type": r["absence_type"],
                })
        return conflicts

    def _remove_holiday_conflicts(self, conn, dates):
        """Quita vacaciones y faltas automaticas de los festivos (tras confirmar)."""
        removed = 0
        removed_info = []
        for ds in sorted(set(str(x)[:10] for x in dates if x)):
            rows = conn.execute("""
                SELECT a.id, a.employee_id, a.absence_type, e.full_name
                FROM attendance a JOIN employees e ON e.id=a.employee_id
                WHERE a.work_date=?
                  AND (a.absence_type='Vacaciones'
                       OR (a.absence_type='Falta injustificada' AND a.origin='Automática'))
            """, (ds,)).fetchall()
            for r in rows:
                conn.execute("DELETE FROM attendance WHERE id=?", (r["id"],))
                conn.execute(
                    "DELETE FROM arrival_compliance WHERE employee_id=? AND record_date=?",
                    (r["employee_id"], ds),
                )
                removed += 1
                removed_info.append({
                    "full_name": r["full_name"], "date": ds, "type": r["absence_type"],
                })
        return removed, removed_info

    def _holiday_conflict_response(self, conflicts):
        shown = conflicts[:8]
        names = ", ".join(
            f"{c['full_name']} ({c['type']} {fmt_date_dmy(c['date'])})" for c in shown
        )
        if len(conflicts) > len(shown):
            names += f" y {len(conflicts) - len(shown)} más"
        msg = (f"Hay {len(conflicts)} registro(s) de vacaciones o falta automática en la fecha "
               f"del festivo: {names}. Si continúa, esas filas se quitarán de ese día y no se "
               "contarán como vacaciones ni como novedad. ¿Continuar?")
        self.json_response({
            "needs_conflict_confirm": True,
            "conflicts": conflicts,
            "message": msg,
        })

    def create_holiday(self, body):
        ds = str(body.get("date") or body.get("holiday_date") or "").strip()
        if not ds:
            raise ValueError("Fecha requerida")
        try:
            date.fromisoformat(ds)
        except ValueError:
            raise ValueError("La fecha del festivo no es válida (usa AAAA-MM-DD).")
        name = str(body.get("name") or "Festivo").strip()[:80] or "Festivo"
        conn = get_conn()
        try:
            conflicts = self._holiday_conflicts(conn, [ds])
            if conflicts and not body.get("confirm_conflict"):
                self._holiday_conflict_response(conflicts)
                return
            exists = conn.execute(
                "SELECT 1 FROM holidays WHERE holiday_date=?", (ds,)
            ).fetchone()
            if exists:
                conn.execute("UPDATE holidays SET name=? WHERE holiday_date=?", (name, ds))
            else:
                conn.execute(
                    "INSERT INTO holidays (holiday_date, name, created_at) VALUES (?,?,?)",
                    (ds, name, now_iso()),
                )
            removed, removed_info = (0, [])
            if conflicts:
                removed, removed_info = self._remove_holiday_conflicts(conn, [ds])
            conn.commit()
        finally:
            conn.close()
        detail = f"Festivo {ds} ({name})"
        if removed:
            detail += f"; {removed} fila(s) de vacaciones/falta automática eliminadas"
        log_history("holiday", None, "create", detail)
        self.json_response({
            "ok": True, "created": not exists, "date": ds, "name": name,
            "removed": removed, "removed_rows": removed_info,
        })

    def load_colombia_holidays(self, body):
        raw_years = body.get("years")
        entries = list(COLOMBIA_HOLIDAYS)
        if raw_years:
            try:
                if isinstance(raw_years, (str, int)):
                    raw_years = [raw_years]
                years = {str(y) for y in raw_years}
            except TypeError:
                raise ValueError("Años de festivos no válidos.")
            entries = [(ds, name) for ds, name in COLOMBIA_HOLIDAYS if ds[:4] in years]
        if not entries:
            raise ValueError("No hay festivos de Colombia para los años indicados.")
        dates = [ds for ds, _ in entries]
        conn = get_conn()
        try:
            conflicts = self._holiday_conflicts(conn, dates)
            if conflicts and not body.get("confirm_conflict"):
                self._holiday_conflict_response(conflicts)
                return
            added = 0
            for ds, name in entries:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO holidays (holiday_date, name, created_at) VALUES (?,?,?)",
                    (ds, name, now_iso()),
                )
                if cur.rowcount:
                    added += 1
            removed, removed_info = (0, [])
            if conflicts:
                removed, removed_info = self._remove_holiday_conflicts(conn, dates)
            conn.commit()
        finally:
            conn.close()
        detail = f"Festivos de Colombia cargados: {added} nuevos"
        if removed:
            detail += f"; {removed} fila(s) de vacaciones/falta automática eliminadas"
        log_history("holiday", None, "load_co", detail)
        self.json_response({
            "ok": True, "added": added, "total": len(entries),
            "year_start": min(ds[:4] for ds, _ in entries),
            "year_end": max(ds[:4] for ds, _ in entries),
            "removed": removed, "removed_rows": removed_info,
        })

    def delete_holiday(self, ds):
        ds = str(ds or "").strip()
        try:
            date.fromisoformat(ds)
        except ValueError:
            raise ValueError("Fecha de festivo no válida.")
        conn = get_conn()
        row = conn.execute("SELECT name FROM holidays WHERE holiday_date=?", (ds,)).fetchone()
        if not row:
            conn.close()
            raise ValueError("Ese día no está registrado como festivo.")
        conn.execute("DELETE FROM holidays WHERE holiday_date=?", (ds,))
        conn.commit()
        conn.close()
        log_history("holiday", None, "delete", f"Festivo eliminado: {ds} ({row['name']})")
        self.json_response({"ok": True})

    @staticmethod
    def _is_festive_work_row(row):
        if not row or (row["absence_type"] or "Ninguna") != "Descanso / Festivo":
            return False
        return bool(
            float(row["festive_bonus"] or 0) > 0
            or float(row["worked_hours"] or 0) > 0
            or row["entry_time"] or row["exit_time"]
        )

    def save_festive_work(self, body):
        """Registra un domingo/festivo trabajado y su pago adicional.

        No sobrescribe una asistencia existente que no sea ya un festivo
        trabajado: en ese caso pide corregirla desde Asistencia/Novedades.
        """
        eid = int(body.get("employee_id") or 0)
        work_date = _valid_iso_or(body.get("date") or body.get("work_date"))
        if not work_date:
            raise ValueError("Fecha requerida")
        d = date.fromisoformat(work_date)
        conn = get_conn()
        if self.holiday_guard([work_date], body, conn):
            conn.close()
            return
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            conn.close()
            raise ValueError("Empleado no encontrado")
        if (emp["status"] or "Activo") != "Activo":
            conn.close()
            raise ValueError("Solo se pueden registrar festivos trabajados de empleados activos.")
        if d.weekday() != 6 and not holiday_name(work_date, conn):
            conn.close()
            raise ValueError("La fecha debe ser un domingo o un festivo registrado.")
        group = group_for_employee_on_date(emp, work_date)
        bonus = festive_pay_for(emp, group, work_date)
        entry = body.get("entry_time") or "07:00"
        exit_t = body.get("exit_time") or "19:00"
        meal = employee_meal_hours(emp)
        worked = calc_worked(entry, exit_t, meal)
        if worked <= 0:
            conn.close()
            raise ValueError("Las horas de entrada y salida no generan tiempo trabajado.")
        existing = conn.execute("""SELECT * FROM attendance WHERE employee_id=? AND work_date=?""",
                                (eid, work_date)).fetchone()
        if existing and not self._is_festive_work_row(existing):
            conn.close()
            raise ValueError(
                "Ya existe un registro de asistencia para ese empleado en esa fecha. "
                "Edítalo desde Asistencia o Novedades para no sobrescribirlo."
            )
        obs = (body.get("observation") or "Domingo/festivo trabajado").strip()
        now = now_iso()
        actor_id = current_actor_id()
        wh = employee_workday(emp)
        non_worked = round(max(0.0, wh - worked), 4)
        if existing:
            conn.execute("""UPDATE attendance SET absence_type='Descanso / Festivo',
                entry_time=?, exit_time=?, meal_hours=?, workday_hours=?, worked_hours=?,
                non_worked_hours=?, festive_bonus=?, observation=?, origin=?,
                discounts='No', discounted_hours=0, discounted_days=0, discounted_amount=0,
                updated_by=?, manual_edited_at=?, updated_at=? WHERE id=?""",
                (entry, exit_t, meal, wh, worked, non_worked, bonus, obs,
                 "Domingo/Festivo trabajado", actor_id, now, now, existing["id"]))
            att_id = existing["id"]
        else:
            cur = conn.execute("""INSERT INTO attendance (employee_id, work_date, entry_time, exit_time,
                meal_hours, workday_hours, worked_hours, non_worked_hours, absence_type, discounts,
                discounted_hours, discounted_days, discounted_amount, festive_bonus, observation,
                origin, updated_by, manual_edited_at, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,0,0,0,?,?,?,?,?,?,?)""",
                (eid, work_date, entry, exit_t, meal, wh, worked, non_worked,
                 "Descanso / Festivo", "No", bonus, obs, "Domingo/Festivo trabajado",
                 actor_id, now, now, now))
            att_id = cur.lastrowid
        conn.commit()
        conn.close()
        log_history("attendance", att_id, "festive_work",
                    f"{work_date} trabajado | {emp['full_name']} | grupo {group} | pago adicional {bonus}")
        self.json_response({"ok": True, "id": att_id, "date": work_date, "bonus": bonus, "group": group})

    def list_festive_works(self, qs):
        month = qs.get("month", [None])[0]
        employee_id = qs.get("employee_id", [None])[0]
        conn = get_conn()
        sql = """SELECT a.*, e.full_name, e.code, e.position, e.pay_group
                 FROM attendance a JOIN employees e ON e.id=a.employee_id
                 WHERE a.absence_type='Descanso / Festivo'"""
        params = []
        if month:
            sql += " AND substr(a.work_date,1,7)=?"
            params.append(month)
        if employee_id:
            sql += " AND a.employee_id=?"
            params.append(int(employee_id))
        sql += " ORDER BY a.work_date DESC, e.full_name"
        rows = conn.execute(sql, params).fetchall()
        editor_info = fetch_editor_info(conn, rows)
        result = []
        for r in rows:
            if not self._is_festive_work_row(r):
                continue
            d = row_to_dict(r)
            ed = editor_info.get(r["id"]) or {}
            d["updated_by_name"] = ed.get("updated_by_name", "")
            d["edited_at"] = ed.get("edited_at", "")
            d["group"] = group_for_employee_on_date(r, r["work_date"])
            result.append(d)
        conn.close()
        self.json_response(result)

    def update_festive_work(self, att_id, body):
        """Edita un domingo/festivo trabajado y recalcula su pago adicional."""
        conn = get_conn()
        row = conn.execute("SELECT * FROM attendance WHERE id=?", (att_id,)).fetchone()
        if not row or not self._is_festive_work_row(row):
            conn.close()
            raise ValueError("Registro de domingo/festivo trabajado no encontrado")
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (row["employee_id"],)).fetchone()
        if not emp:
            conn.close()
            raise ValueError("Empleado no encontrado")
        work_date = _valid_iso_or(body.get("date") or body.get("work_date") or row["work_date"])
        if not work_date:
            conn.close()
            raise ValueError("Fecha requerida")
        d = date.fromisoformat(work_date)
        if d.weekday() != 6 and not holiday_name(work_date, conn):
            conn.close()
            raise ValueError("La fecha debe ser un domingo o un festivo registrado.")
        if work_date != row["work_date"]:
            other = conn.execute(
                "SELECT id FROM attendance WHERE employee_id=? AND work_date=? AND id<>?",
                (row["employee_id"], work_date, att_id),
            ).fetchone()
            if other:
                conn.close()
                raise ValueError(
                    "Ya existe un registro de asistencia para ese empleado en esa fecha."
                )
        entry = body.get("entry_time") or row["entry_time"] or "07:00"
        exit_t = body.get("exit_time") or row["exit_time"] or "19:00"
        meal = employee_meal_hours(emp)
        worked = calc_worked(entry, exit_t, meal)
        if worked <= 0:
            conn.close()
            raise ValueError("Las horas de entrada y salida no generan tiempo trabajado.")
        group = group_for_employee_on_date(emp, work_date)
        bonus = festive_pay_for(emp, group, work_date)
        obs = (body.get("observation", row["observation"])
               or "Domingo/festivo trabajado").strip() or "Domingo/festivo trabajado"
        wh = employee_workday(emp)
        non_worked = round(max(0.0, wh - worked), 4)
        now = now_iso()
        conn.execute(
            """UPDATE attendance SET work_date=?, entry_time=?, exit_time=?, meal_hours=?,
               workday_hours=?, worked_hours=?, non_worked_hours=?, festive_bonus=?,
               observation=?, updated_by=?, manual_edited_at=?, updated_at=? WHERE id=?""",
            (work_date, entry, exit_t, meal, wh, worked, non_worked, bonus, obs,
             current_actor_id(), now, now, att_id),
        )
        if work_date != row["work_date"]:
            conn.execute(
                "DELETE FROM arrival_compliance WHERE employee_id=? AND record_date=?",
                (row["employee_id"], row["work_date"]),
            )
        conn.execute(
            "DELETE FROM auto_absence_skips WHERE employee_id=? AND work_date=?",
            (row["employee_id"], work_date),
        )
        conn.commit()
        conn.close()
        log_history(
            "attendance", att_id, "festive_update",
            f"{emp['full_name']} | {work_date} | {entry}-{exit_t} | pago adicional {bonus} | {obs}",
        )
        self.json_response({"ok": True, "id": att_id, "date": work_date,
                            "bonus": bonus, "group": group})

    def delete_festive_work(self, att_id):
        """Elimina un domingo/festivo trabajado del historial de adicionales."""
        conn = get_conn()
        row = conn.execute(
            """SELECT a.*, e.full_name FROM attendance a JOIN employees e ON e.id=a.employee_id
               WHERE a.id=?""", (att_id,)
        ).fetchone()
        if not row or not self._is_festive_work_row(row):
            conn.close()
            raise ValueError("Registro de domingo/festivo trabajado no encontrado")
        conn.execute("DELETE FROM attendance WHERE id=?", (att_id,))
        conn.execute(
            "DELETE FROM arrival_compliance WHERE employee_id=? AND record_date=?",
            (row["employee_id"], row["work_date"]),
        )
        conn.execute(
            """INSERT INTO auto_absence_skips (employee_id, work_date, reason, created_by, created_at)
               VALUES (?,?,?,?,?)
               ON CONFLICT(employee_id, work_date) DO UPDATE SET
                 reason=excluded.reason, created_by=excluded.created_by, created_at=excluded.created_at""",
            (row["employee_id"], row["work_date"], "Domingo/festivo trabajado eliminado",
             current_actor_id(), now_iso()),
        )
        conn.commit()
        conn.close()
        log_history(
            "attendance", att_id, "festive_delete",
            f"{row['full_name']} | {row['work_date']} | pago adicional {row['festive_bonus']} eliminado",
        )
        self.json_response({"ok": True})

    def deactivate_employee(self, eid, body):
        conn = get_conn()
        existing = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not existing:
            conn.close()
            self.json_response({"error": "Empleado no encontrado"}, 404)
            return
        term_date = str(body.get("termination_date") or datetime.now().strftime("%Y-%m-%d")).strip()
        try:
            datetime.strptime(term_date, "%Y-%m-%d")
        except ValueError:
            conn.close()
            self.json_response({"error": "La fecha de baja no es válida (usa AAAA-MM-DD)."}, 400)
            return
        if term_date > datetime.now().strftime("%Y-%m-%d"):
            conn.close()
            self.json_response({"error": "La fecha de baja no puede ser futura."}, 400)
            return
        reason = str(body.get("reason") or "Baja").strip()[:200] or "Baja"
        if (existing["status"] or "Activo") != "Activo":
            conn.close()
            self.json_response({"error": "El empleado ya está inactivo."}, 400)
            return
        # Cerrar la vinculación abierta. Si por datos antiguos no existe, se
        # crea el periodo completo para no perder el historial.
        open_periods = conn.execute(
            """SELECT * FROM employment_periods
               WHERE employee_id=? AND end_date IS NULL ORDER BY start_date, id""",
            (eid,),
        ).fetchall()
        if open_periods:
            for p in open_periods:
                if str(p["start_date"]) > term_date:
                    conn.close()
                    self.json_response({
                        "error": "La fecha de baja no puede ser anterior al inicio de la vinculación actual."
                    }, 400)
                    return
            conn.execute(
                """UPDATE employment_periods SET end_date=?, end_reason=?
                   WHERE employee_id=? AND end_date IS NULL""",
                (term_date, reason, eid),
            )
        else:
            p_start = _valid_iso_or(existing["hire_date"]) or _valid_iso_or(
                str(existing["created_at"] or "")[:10]
            ) or term_date
            if p_start > term_date:
                p_start = term_date
            conn.execute(
                """INSERT INTO employment_periods
                   (employee_id, start_date, end_date, end_reason, kind, notes, created_by, created_at)
                   VALUES (?,?,?,?,'ingreso',?,?,?)""",
                (eid, p_start, term_date, reason, "Cierre al dar de baja",
                 current_actor_id(), now_iso()),
            )
        # Préstamos activos: se detiene el cobro por nómina y el saldo queda
        # registrado para descontarlo en la liquidación del retiro.
        loan_rows = conn.execute(
            "SELECT * FROM loans WHERE employee_id=? AND status='activo'", (eid,)
        ).fetchall()
        settlement_loans = []
        for loan in loan_rows:
            balance = loan_remaining_balance(conn, loan["id"])
            if balance > 0.009:
                conn.execute(
                    """UPDATE loan_installments SET status='liquidacion',
                       payment_origin='Liquidación', updated_at=?
                       WHERE loan_id=? AND status IN ('pendiente', 'parcial')""",
                    (now_iso(), loan["id"]),
                )
                conn.execute(
                    """UPDATE loans SET status='liquidacion', settled_amount=?,
                       settled_at=?, updated_at=? WHERE id=?""",
                    (balance, now_iso(), now_iso(), loan["id"]),
                )
                settlement_loans.append({
                    "id": loan["id"], "concept": loan["concept"] or "Préstamo",
                    "balance": balance,
                })
            else:
                sync_loan_status(conn, loan["id"])
        total_settlement = round(sum(x["balance"] for x in settlement_loans), 2)
        conn.execute("UPDATE employees SET status='Inactivo', termination_date=?, termination_reason=?, updated_at=? WHERE id=?",
                     (term_date, reason, now_iso(), eid))
        conn.commit()
        conn.close()
        auth.sync_employee_access(eid, False)
        log_history("employee", eid, "deactivate",
                    f"{existing['full_name']} | Baja: {reason} | Fecha de retiro: {term_date} | "
                    f"Queda en Retirados y se excluye de la nomina posterior")
        if settlement_loans:
            detail = " | ".join(
                f"prestamo #{x['id']} ({x['concept']}): ${x['balance']:,.2f}"
                for x in settlement_loans
            )
            log_history(
                "employee", eid, "settlement_debt",
                f"{existing['full_name']} | Saldo de prestamos trasladado a liquidacion por retiro: "
                f"${total_settlement:,.2f} | {detail}",
            )
        self.json_response({
            "ok": True, "termination_date": term_date,
            "settlement_loans": settlement_loans,
            "settlement_total": total_settlement,
        })

    def activate_employee(self, eid, body=None):
        body = body or {}
        conn = get_conn()
        existing = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not existing:
            conn.close()
            self.json_response({"error": "Empleado no encontrado"}, 404)
            return
        if (existing["status"] or "Activo") == "Activo":
            conn.close()
            self.json_response({"error": "El empleado ya está activo."}, 400)
            return
        reentry_date = str(
            body.get("reentry_date") or body.get("date") or date.today().isoformat()
        )[:10]
        try:
            date.fromisoformat(reentry_date)
        except ValueError:
            conn.close()
            self.json_response({"error": "La fecha de reingreso no es válida (usa AAAA-MM-DD)."}, 400)
            return
        if reentry_date > date.today().isoformat():
            conn.close()
            self.json_response({"error": "La fecha de reingreso no puede ser futura."}, 400)
            return
        last = conn.execute(
            """SELECT * FROM employment_periods WHERE employee_id=?
               ORDER BY COALESCE(end_date, start_date) DESC, id DESC LIMIT 1""",
            (eid,),
        ).fetchone()
        if last and last["end_date"] and reentry_date <= str(last["end_date"]):
            conn.close()
            self.json_response({
                "error": f"La fecha de reingreso debe ser posterior a la última baja ({last['end_date']})."
            }, 400)
            return
        now = now_iso()
        conn.execute(
            """UPDATE employees SET status='Activo', termination_date=NULL,
               termination_reason=NULL, updated_at=? WHERE id=?""",
            (now, eid),
        )
        conn.execute(
            """INSERT INTO employment_periods
               (employee_id, start_date, end_date, kind, notes, created_by, created_at)
               VALUES (?,?,NULL,'reincorporacion',?,?,?)""",
            (eid, reentry_date, body.get("notes") or "Reincorporación",
             current_actor_id(), now),
        )
        conn.commit()
        conn.close()
        auth.sync_employee_access(eid, True)
        log_history("employee", eid, "reactivate",
                    f"{existing['full_name']} | Reincorporacion con fecha de reingreso {reentry_date} | "
                    f"Se conserva la misma ficha y se crea nueva vinculacion | Inicia sin deuda de prestamos anteriores")
        self.json_response({"ok": True, "reentry_date": reentry_date})

    def delete_employee(self, eid):
        """Elimina un empleado solo si no tiene historial de nómina.

        Si ya tiene asistencia, pagos, bonos o puestos, se debe usar la baja
        (Inactivo) para conservar la trazabilidad.
        """
        conn = get_conn()
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            conn.close()
            raise ValueError("Empleado no encontrado")
        checks = {
            "asistencias": "SELECT COUNT(*) AS n FROM attendance WHERE employee_id=?",
            "pagos semanales": "SELECT COUNT(*) AS n FROM weekly_payments WHERE employee_id=?",
            "bonos": "SELECT COUNT(*) AS n FROM bonuses WHERE employee_id=?",
            "puestos de bono": "SELECT COUNT(*) AS n FROM bonus_positions WHERE employee_id=?",
        }
        used = []
        for label, sql in checks.items():
            n = int(conn.execute(sql, (eid,)).fetchone()["n"] or 0)
            if n:
                used.append(f"{n} {label}")
        if used:
            conn.close()
            raise ValueError(
                "No se puede eliminar: el empleado tiene " + ", ".join(used) +
                ". Usa la baja (Inactivo) para conservar el historial."
            )
        name = emp["full_name"]
        conn.execute("DELETE FROM employees WHERE id=?", (eid,))
        conn.commit()
        conn.close()
        log_history("employee", eid, "delete", f"Empleado eliminado sin historial: {name}")
        self.json_response({"ok": True})

    # ---- attendance ----
    def payslip_html(self, qs):
        eid = int((qs.get("employee_id") or ["0"])[0] or 0)
        month = (qs.get("month") or [""])[0]
        period = (qs.get("period") or ["all"])[0]
        if not eid or not month:
            raise ValueError("Empleado y mes requeridos")
        if period not in ("q1", "q2", "all"):
            raise ValueError("Periodo no valido")
        conn = get_conn()
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        conn.close()
        if not emp:
            raise ValueError("Empleado no encontrado")
        summary = build_summary(month, period, False, None)
        row = next((r for r in summary["rows"] if r["employee_id"] == eid), None)
        if row is None:
            raise ValueError("Ese empleado no tiene movimientos en el periodo elegido")
        start, end = period_bounds(month, period)
        data = payslip_document(emp, row, month, period, start, end).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def rest_day_all_route(self, body):
        """Marca descanso a quien no tiene marca ni novedad ese dia (sin descuento)."""
        work_date = body.get("work_date")
        if not work_date:
            raise ValueError("Fecha requerida")
        date.fromisoformat(str(work_date))
        dry_run = bool(body.get("dry_run"))
        conn = get_conn()
        if not dry_run and self.holiday_guard([work_date], body, conn):
            conn.close()
            return
        marked = 0
        skipped = 0
        try:
            for emp in conn.execute("SELECT * FROM employees WHERE status='Activo'").fetchall():
                if emp["hire_date"] and str(emp["hire_date"]) > str(work_date):
                    continue
                row = conn.execute("SELECT * FROM attendance WHERE employee_id=? AND work_date=?",
                                   (emp["id"], work_date)).fetchone()
                has_marks = conn.execute("SELECT 1 FROM attendance_marks WHERE employee_id=? AND work_date=? LIMIT 1",
                                         (emp["id"], work_date)).fetchone()
                empty = not has_marks and (row is None or (
                    not row["entry_time"] and not row["exit_time"] and (row["absence_type"] or "Ninguna") == "Ninguna"))
                if not empty:
                    skipped += 1
                    continue
                marked += 1
                if dry_run:
                    continue
                now = now_iso()
                actor_id = current_actor_id()
                if row:
                    conn.execute("""UPDATE attendance SET absence_type='Descanso autorizado', discounts='No',
                        discounted_hours=0, discounted_days=0, discounted_amount=0, festive_bonus=0,
                        origin=NULL, updated_by=?, manual_edited_at=?, updated_at=? WHERE id=?""",
                                 (actor_id, now, now, row["id"]))
                else:
                    wh = employee_workday(emp)
                    conn.execute("""INSERT INTO attendance (employee_id, work_date, workday_hours, worked_hours,
                        non_worked_hours, meal_hours, absence_type, discounts, discounted_hours, discounted_days,
                        discounted_amount, festive_bonus, observation, alert, origin, scheduled_entry,
                        updated_by, manual_edited_at, created_at, updated_at)
                        VALUES (?,?,?,0,0,0,'Descanso autorizado','No',0,0,0,0,'','',NULL,?,?,?,?,?)""",
                                 (emp["id"], work_date, wh, employee_entry(emp), actor_id, now, now, now))
            if not dry_run:
                conn.commit()
        finally:
            conn.close()
        if not dry_run:
            log_history("attendance", None, "rest_day_all",
                        f"Descanso para todos el {work_date}: {marked} marcados, {skipped} sin cambios")
        self.json_response({"ok": True, "marked": marked, "skipped": skipped, "dry_run": dry_run})

    def save_attendance_batch(self, body):
        work_date = body.get("work_date")
        if not work_date:
            raise ValueError("Fecha requerida")
        records = body.get("records", [])
        guard_conn = get_conn()
        if self.holiday_guard([work_date], body, guard_conn):
            guard_conn.close()
            return
        guard_conn.close()
        conn = get_conn()
        actor = self.current_session()[1]
        actor_id = actor["id"] if actor else current_actor_id()
        times_changed = False
        for rec in records:
            eid_check = int(rec.get("employee_id"))
            emp_check = conn.execute("SELECT position FROM employees WHERE id=?", (eid_check,)).fetchone()
            if is_driver_employee(emp_check):
                # El inicio de jornada del conductor no es una hora editable.
                continue
            old = conn.execute("SELECT entry_time, exit_time FROM attendance WHERE employee_id=? AND work_date=?",
                               (eid_check, work_date)).fetchone()
            old_entry = old["entry_time"] if old else None
            old_exit = old["exit_time"] if old else None
            if norm_time(rec.get("entry_time")) != norm_time(old_entry) or norm_time(rec.get("exit_time")) != norm_time(old_exit):
                times_changed = True
        conn.close()
        if times_changed:
            require_time_rights(actor)
        conn = get_conn()
        saved = 0
        saved_rows = []
        for rec in records:
            eid = int(rec.get("employee_id"))
            entry = rec.get("entry_time") or None
            exit_t = rec.get("exit_time") or None
            absence = rec.get("absence_type") or "Ninguna"
            obs = rec.get("observation") or ""
            attachment_path = rec.get("attachment_path") or None
            emp_row = conn.execute(
                "SELECT * FROM employees WHERE id=?", (eid,)
            ).fetchone()
            # Si la fila no trae tiempo de comida, se usa el individual de la ficha.
            if rec.get("meal_hours") in (None, ""):
                meal = employee_meal_hours(emp_row)
            else:
                meal = float(rec.get("meal_hours") or 0)
            wh = employee_workday(emp_row) if emp_row else WORKDAY_HOURS
            scheduled = rec.get("scheduled_entry") or (employee_entry(emp_row) if emp_row else DEFAULT_ENTRY_TIME)
            existing = conn.execute("SELECT id, origin, absence_type, entry_time FROM attendance WHERE employee_id=? AND work_date=?",
                                    (eid, work_date)).fetchone()
            driver = is_driver_employee(emp_row)
            if driver:
                # Conductores: solo interesa si iniciaron la jornada; sin horas.
                if "start_only" in rec:
                    start_only = bool(rec.get("start_only"))
                else:
                    start_only = bool(entry or exit_t or (existing and existing["origin"] == "Inicio de jornada"))
                # Una falta injustificada automatica se reemplaza cuando el
                # conductor marca el inicio; otras novedades de dia completo
                # (permiso, sancion, vacaciones...) tienen prioridad sobre el inicio.
                auto_clear = bool(
                    start_only and existing
                    and existing["absence_type"] == "Falta injustificada"
                    and existing["origin"] == "Automática"
                    and absence == "Falta injustificada"
                )
                if absence in FULL_DAY_ABSENCE_TYPES and not auto_clear:
                    start_only = False
                if auto_clear:
                    absence = "Ninguna"
                exit_t = None
                entry = None
                if start_only:
                    # Se conserva la hora de inicio (marca o registro previo).
                    if existing and existing["entry_time"]:
                        entry = existing["entry_time"]
                    else:
                        m = conn.execute(
                            """SELECT MIN(marked_at) AS first_mark FROM attendance_marks
                               WHERE employee_id=? AND work_date=? AND mark_type='entrada'""",
                            (eid, work_date),
                        ).fetchone()
                        if m and m["first_mark"]:
                            entry = str(m["first_mark"])[11:16]
                worked = 0.0
                non_worked = 0.0
                origin = "Inicio de jornada" if start_only else None
                has_data = bool(start_only or obs or absence != "Ninguna" or attachment_path)
                if not has_data and not existing:
                    continue
            else:
                origin = existing["origin"] if existing else None
                worked = calc_worked(entry, exit_t, meal)
                non_worked = round(max(0.0, wh - worked), 4) if (entry or exit_t or absence != "Ninguna") else 0.0
                sent_absence = absence
                absence = auto_absence(absence, entry, scheduled, origin)
                origin = "Automática" if absence == "Retardo" and (sent_absence == "Ninguna" or origin == "Automática") else None
                has_data = bool(entry or exit_t or obs or absence != "Ninguna" or attachment_path or scheduled)
                if not has_data:
                    continue
            daily = float(employee_hourly_daily(emp_row, work_date) or 0) if emp_row else 0.0
            fixed_amount = (employee_daily_package(emp_row, work_date) if emp_row
                            else payroll_values(work_date)["plant_daily_total"])
            disc = absence_discounts(absence)
            if disc == "Si":
                discounted_hours, discounted_days, discounted_amount = attendance_money_effect(
                    absence, entry, exit_t, meal, scheduled, daily, wh, fixed_amount=fixed_amount
                )
            else:
                discounted_hours = 0.0
                discounted_days = 0.0
                discounted_amount = 0.0
            # Sanciones/no remunerados: valor del dia segun el grupo del empleado;
            # el dia extra por bloque se suma al generar el resumen.
            discounted_amount = attendance_fixed_discount(absence, emp_row, work_date) or discounted_amount
            festive_bonus = festive_bonus_for_row(
                conn, eid, absence, entry or (origin == "Inicio de jornada"), exit_t, work_date
            )
            existing = conn.execute("SELECT id FROM attendance WHERE employee_id=? AND work_date=?", (eid, work_date)).fetchone()
            now = now_iso()
            if existing:
                conn.execute("""
                    UPDATE attendance SET entry_time=?, exit_time=?, meal_hours=?, workday_hours=?, worked_hours=?,
                    non_worked_hours=?, absence_type=?, discounts=?, discounted_hours=?, discounted_days=?,
                    discounted_amount=?, festive_bonus=?, attachment_path=?, observation=?,
                    scheduled_entry=COALESCE(?, scheduled_entry), origin=?,
                    alert=?, updated_by=?, manual_edited_at=?, updated_at=? WHERE id=?
                """, (entry, exit_t, meal, wh, worked, non_worked, absence, disc, discounted_hours, discounted_days, discounted_amount, festive_bonus, attachment_path, obs, scheduled, origin, "", actor_id, now, now, existing["id"]))
                att_id = existing["id"]
            else:
                cur = conn.execute("""
                    INSERT INTO attendance (employee_id, work_date, entry_time, exit_time, meal_hours, workday_hours,
                    worked_hours, non_worked_hours, absence_type, discounts, discounted_hours, discounted_days,
                    discounted_amount, festive_bonus, attachment_path, observation, scheduled_entry, alert,
                    origin, updated_by, manual_edited_at, created_at, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (eid, work_date, entry, exit_t, meal, wh, worked, non_worked, absence, disc, discounted_hours, discounted_days, discounted_amount, festive_bonus, attachment_path, obs, scheduled, "", origin, actor_id, now, now, now))
                att_id = cur.lastrowid
            saved += 1
            saved_row = conn.execute("SELECT * FROM attendance WHERE id=?", (att_id,)).fetchone()
            saved_rows.append(row_to_dict(saved_row))
        conn.commit()
        conn.close()
        log_history("attendance", None, "batch_save", f"{saved} registros guardados para {work_date}")
        self.json_response({"ok": True, "saved": saved, "rows": saved_rows})

    def update_attendance(self, aid, body):
        conn = get_conn()
        existing = conn.execute("SELECT * FROM attendance WHERE id=?", (aid,)).fetchone()
        if not existing:
            conn.close()
            raise ValueError("Registro no encontrado")
        eid = existing["employee_id"]
        emp_row = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        driver = is_driver_employee(emp_row)
        entry = body.get("entry_time", existing["entry_time"])
        exit_t = body.get("exit_time", existing["exit_time"])
        if (not driver and
                (norm_time(entry) != norm_time(existing["entry_time"])
                 or norm_time(exit_t) != norm_time(existing["exit_time"]))):
            conn.close()
            require_time_rights(self.current_session()[1])
            conn = get_conn()
        meal = float(body.get("meal_hours", existing["meal_hours"]) or 0)
        absence = body.get("absence_type", existing["absence_type"])
        obs = body.get("observation", existing["observation"])
        attachment_path = body.get("attachment_path", existing["attachment_path"])
        scheduled = body.get("scheduled_entry", existing["scheduled_entry"])
        work_date = body.get("work_date", existing["work_date"])
        if not work_date:
            conn.close()
            raise ValueError("Fecha requerida")
        date.fromisoformat(str(work_date))
        if self.holiday_guard([work_date], body, conn):
            conn.close()
            return
        wh = employee_workday(emp_row) if emp_row else WORKDAY_HOURS
        daily = float(employee_hourly_daily(emp_row, work_date) or 0) if emp_row else 0.0
        if not scheduled:
            scheduled = employee_entry(emp_row) if emp_row else DEFAULT_ENTRY_TIME
        if driver:
            # Los conductores solo tienen inicio de jornada: sin horas.
            if "start_only" in body:
                started = bool(body.get("start_only"))
            else:
                started = bool(existing["origin"] == "Inicio de jornada"
                               or existing["entry_time"] or existing["exit_time"])
            auto_clear = bool(
                started and existing["absence_type"] == "Falta injustificada"
                and existing["origin"] == "Automática"
                and absence == "Falta injustificada"
            )
            if absence in FULL_DAY_ABSENCE_TYPES and not auto_clear:
                started = False
            if auto_clear:
                absence = "Ninguna"
            # Se conserva la hora de inicio; almuerzo y salida son informativos.
            entry = (existing["entry_time"] or None) if started else None
            if started and not entry:
                # Registros antiguos de conductor sin hora en attendance: se
                # recupera la primera marca de entrada del dia si existe.
                m = conn.execute(
                    """SELECT MIN(marked_at) AS first_mark FROM attendance_marks
                       WHERE employee_id=? AND work_date=? AND mark_type='entrada'""",
                    (eid, work_date),
                ).fetchone()
                if m and m["first_mark"]:
                    entry = str(m["first_mark"])[11:16]
            exit_t = None
            worked = 0.0
            non_worked = 0.0
            origin = "Inicio de jornada" if started else None
        else:
            sent_absence = absence
            absence = auto_absence(absence, entry, scheduled, existing["origin"])
            origin = "Automática" if absence == "Retardo" and (sent_absence == "Ninguna" or existing["origin"] == "Automática") else None
            worked = calc_worked(entry, exit_t, meal)
            non_worked = round(max(0.0, wh - worked), 4)
        disc = absence_discounts(absence)
        fixed_amount = (employee_daily_package(emp_row, work_date) if emp_row
                        else payroll_values(work_date)["plant_daily_total"])
        if disc == "Si":
            discounted_hours, discounted_days, discounted_amount = attendance_money_effect(
                absence, entry, exit_t, meal, scheduled, daily, wh, fixed_amount=fixed_amount
            )
        else:
            discounted_hours = 0.0
            discounted_days = 0.0
            discounted_amount = 0.0
        # En retardos/salidas anticipadas el usuario puede escribir manualmente
        # las horas a descontar (por tolerancia o autorización).
        manual_hours = body.get("discount_hours")
        if (not driver and absence in ("Retardo", "Salida anticipada")
                and manual_hours not in (None, "")):
            try:
                dh = float(manual_hours)
            except (TypeError, ValueError):
                dh = 0.0
            dh = max(0.0, min(wh, dh))
            discounted_hours = round(dh, 4)
            discounted_days = round(dh / wh, 4) if wh else 0.0
            discounted_amount = round(dh * (daily / wh), 2) if wh else 0.0
        discounted_amount = attendance_fixed_discount(absence, emp_row, work_date) or discounted_amount
        festive_bonus = festive_bonus_for_row(
            conn, eid, absence, entry or (origin == "Inicio de jornada"), exit_t, work_date
        )
        old_date = existing["work_date"]
        now = now_iso()
        conn.execute("""
            UPDATE attendance SET work_date=?, entry_time=?, exit_time=?, meal_hours=?, workday_hours=?, worked_hours=?,
            non_worked_hours=?, absence_type=?, discounts=?, discounted_hours=?, discounted_days=?,
            discounted_amount=?, festive_bonus=?, attachment_path=?, observation=?, scheduled_entry=?,
            origin=?, updated_by=?, manual_edited_at=?, updated_at=? WHERE id=?
        """, (work_date, entry, exit_t, meal, wh, worked, non_worked, absence, disc, discounted_hours, discounted_days, discounted_amount, festive_bonus, attachment_path, obs, scheduled, origin, current_actor_id(), now, now, aid))
        # Si cambió la fecha, mover también el registro de llegada del día.
        if str(work_date) != str(old_date):
            conn.execute("""UPDATE arrival_compliance SET record_date=?, updated_at=?
                WHERE employee_id=? AND record_date=?""",
                         (work_date, now_iso(), eid, old_date))
        # Si se corrigio manualmente una falta automatica, el vigilante no debe
        # volver a imponerla en el mismo dia.
        if (existing["absence_type"] == "Falta injustificada"
                and (existing["origin"] or "") == "Automática"
                and absence != "Falta injustificada"):
            conn.execute(
                """INSERT INTO auto_absence_skips (employee_id, work_date, reason, created_by, created_at)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(employee_id, work_date) DO UPDATE SET
                     reason=excluded.reason, created_by=excluded.created_by, created_at=excluded.created_at""",
                (eid, work_date, "Falta automática corregida manualmente", current_actor_id(), now_iso())
            )
        conn.commit()
        conn.close()
        emp_name = emp_row["full_name"] if emp_row else f"Empleado #{eid}"

        def _att_txt(v):
            return str(v).strip() if v not in (None, "") else "—"

        att_changes = []
        if str(work_date) != str(old_date):
            att_changes.append(f"Fecha: {old_date} -> {work_date}")
        if (existing["absence_type"] or "Ninguna") != (absence or "Ninguna"):
            att_changes.append(f"Tipo: {existing['absence_type'] or 'Ninguna'} -> {absence or 'Ninguna'}")
        if _att_txt(existing["entry_time"]) != _att_txt(entry):
            att_changes.append(f"Entrada: {_att_txt(existing['entry_time'])} -> {_att_txt(entry)}")
        if _att_txt(existing["exit_time"]) != _att_txt(exit_t):
            att_changes.append(f"Salida: {_att_txt(existing['exit_time'])} -> {_att_txt(exit_t)}")
        if float(existing["meal_hours"] or 0) != float(meal or 0):
            att_changes.append(f"Comida: {float(existing['meal_hours'] or 0):g} h -> {float(meal or 0):g} h")
        if _att_txt(existing["scheduled_entry"]) != _att_txt(scheduled):
            att_changes.append(f"Hora programada: {_att_txt(existing['scheduled_entry'])} -> {_att_txt(scheduled)}")
        if _att_txt(existing["observation"]) != _att_txt(obs):
            att_changes.append(f"Observacion: {_att_txt(existing['observation'])} -> {_att_txt(obs)}")
        old_att = existing["attachment_path"] or ""
        new_att = attachment_path or ""
        if old_att != new_att:
            att_changes.append(
                f"Anexo: {'si' if old_att else 'no'} -> "
                + (f"si ({os.path.basename(new_att)})" if new_att else "no")
            )
        if abs(float(existing["discounted_hours"] or 0) - float(discounted_hours or 0)) > 0.0001:
            att_changes.append(
                f"Horas descontadas: {float(existing['discounted_hours'] or 0):g} -> {float(discounted_hours or 0):g}"
            )
        att_detail = f"{emp_name} | Novedad del {work_date} | " + (
            " | ".join(att_changes) if att_changes else "Sin cambios"
        )
        log_history("attendance", aid, "update", att_detail)
        self.json_response({"ok": True, "id": aid, "work_date": work_date})

    # ---- arrival ----
    def save_arrival_batch(self, body):
        record_date = body.get("record_date")
        if not record_date:
            raise ValueError("Fecha requerida")
        tolerance = int(body.get("tolerance_minutes") or 0)
        bonus_amount = float(body.get("bonus_amount") or 0)
        records = body.get("records", [])
        conn = get_conn()
        saved = 0
        for rec in records:
            eid = int(rec.get("employee_id"))
            expected = rec.get("expected_time") or None
            actual = rec.get("actual_time") or None
            notes = rec.get("notes") or ""
            mins_late = 0
            if expected and actual:
                a = to_minutes(expected)
                b = to_minutes(actual)
                if a is not None and b is not None:
                    mins_late = b - a
                    if mins_late < 0:
                        mins_late = 0
            if mins_late <= tolerance:
                status = "cumple"
            elif mins_late <= tolerance * 2:
                status = "medio"
            else:
                status = "no_cumple"
            on_time = 1 if status == "cumple" else 0
            if status == "cumple":
                ba = bonus_amount
            elif status == "medio":
                ba = round(bonus_amount / 2.0, 2)
            else:
                ba = 0.0
            existing = conn.execute("SELECT id FROM arrival_compliance WHERE employee_id=? AND record_date=?", (eid, record_date)).fetchone()
            if existing:
                conn.execute("""UPDATE arrival_compliance SET expected_time=?, actual_time=?, minutes_late=?,
                    on_time=?, bonus_amount=?, tolerance_minutes=?, notes=?, status=?, updated_at=? WHERE id=?""",
                    (expected, actual, mins_late, on_time, ba, tolerance, notes, status, now_iso(), existing["id"]))
            else:
                conn.execute("""INSERT INTO arrival_compliance (employee_id, record_date, expected_time, actual_time,
                    minutes_late, on_time, bonus_amount, tolerance_minutes, notes, status, created_at, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (eid, record_date, expected, actual, mins_late, on_time, ba, tolerance, notes, status, now_iso(), now_iso()))
            saved += 1
        conn.commit()
        conn.close()
        log_history("arrival", None, "batch_save", f"{saved} registros de llegada para {record_date}")
        self.json_response({"ok": True, "saved": saved})

    # ---- permissions range ----
    def save_permission_range(self, body):
        eid = int(body.get("employee_id"))
        absence = body.get("absence_type") or "Permiso no remunerado"
        attachment = body.get("attachment_path")
        notes = body.get("notes") or ""
        # Hora autorizada de entrada (permiso para llegar tarde).
        expected = body.get("expected_time") or None
        # Horas de retardo/salida anticipada que se descuentan (manual).
        try:
            discount_hours = float(body.get("discount_hours") or 0)
        except (TypeError, ValueError):
            discount_hours = 0.0
        discount_hours = max(0.0, discount_hours)
        timed = absence in ("Retardo", "Salida anticipada")
        if not timed:
            discount_hours = 0.0
        # Dias elegidos en el calendario (pueden ser no consecutivos) o rango.
        raw_dates = body.get("dates")
        if raw_dates:
            if not isinstance(raw_dates, (list, tuple)):
                raise ValueError("Los dias seleccionados no son validos")
            requested = []
            for value in raw_dates:
                ds = str(value or "").strip()
                if not ds:
                    continue
                date.fromisoformat(ds)
                requested.append(ds)
            requested = sorted(set(requested))
            if not requested:
                raise ValueError("Selecciona al menos un dia")
        else:
            start = body.get("start_date")
            end = body.get("end_date")
            if not start or not end:
                raise ValueError("Fechas requeridas")
            d0 = date.fromisoformat(start)
            d1 = date.fromisoformat(end)
            if d1 < d0:
                raise ValueError("Fecha fin anterior a inicio")
            requested = []
            cur = d0
            while cur <= d1:
                requested.append(cur.isoformat())
                cur = cur + timedelta(days=1)
        conn = get_conn()
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            conn.close()
            raise ValueError("Empleado no encontrado")
        if self.holiday_guard(requested, body, conn):
            conn.close()
            return
        wh = employee_workday(emp)
        discount_hours = min(discount_hours, wh)
        disc_hours = round(discount_hours, 4)
        disc_days = round(discount_hours / wh, 4) if wh else 0.0
        day_disc_hours = disc_hours if timed else 0.0
        day_disc_days = disc_days if timed else 0.0
        saved = 0
        saved_dates = []
        saved_amounts = {}
        skipped = []
        for ds in requested:
            if emp["hire_date"] and ds < str(emp["hire_date"]):
                skipped.append(ds)
                continue
            # Un permiso o sancion no se descuenta en dia de descanso ni en festivo.
            if not is_working_day(emp, ds, conn):
                skipped.append(ds)
                continue
            if timed and wh:
                day_daily = employee_hourly_daily(emp, ds)
                day_disc_amount = round(disc_hours * (day_daily / wh), 2)
            else:
                day_disc_amount = 0.0
            amt = attendance_fixed_discount(absence, emp, ds)
            has_effect = "Si" if (amt > 0 or day_disc_amount > 0 or absence_discounts(absence) == "Si") else "No"
            saved_amount = amt or day_disc_amount
            existing = conn.execute("SELECT id, origin FROM attendance WHERE employee_id=? AND work_date=?", (eid, ds)).fetchone()
            if existing:
                # Si la novedad reemplaza una falta/retardo automatico, se quita
                # la marca de automatico. En conductores, una novedad de dia
                # completo reemplaza el inicio de jornada.
                extra_sql = ""
                if is_driver_employee(emp) and absence in FULL_DAY_ABSENCE_TYPES:
                    extra_sql = (", entry_time=NULL, exit_time=NULL, worked_hours=0,"
                                 " non_worked_hours=0, origin=NULL")
                elif existing["origin"] == "Automática":
                    extra_sql = ", origin=NULL"
                now = now_iso()
                actor_id = current_actor_id()
                conn.execute(f"""UPDATE attendance SET absence_type=?, discounts=?, discounted_hours=?,
                    discounted_days=?, discounted_amount=?,
                    festive_bonus=0, attachment_path=?, observation=?,
                    scheduled_entry=COALESCE(?, scheduled_entry){extra_sql},
                    updated_by=?, manual_edited_at=?, updated_at=? WHERE id=?""",
                             (absence, has_effect, day_disc_hours, day_disc_days, saved_amount,
                              attachment, notes, expected, actor_id, now, now, existing["id"]))
            else:
                now = now_iso()
                conn.execute("""INSERT INTO attendance (employee_id, work_date, absence_type, discounts,
                    discounted_hours, discounted_days, discounted_amount, festive_bonus, attachment_path,
                    observation, scheduled_entry, updated_by, manual_edited_at, created_at, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                             (eid, ds, absence, has_effect, day_disc_hours, day_disc_days,
                              saved_amount, 0.0, attachment, notes,
                              expected, current_actor_id(), now, now, now))
            # Si ya se registró la llegada, se recalcula con la entrada programada.
            if expected:
                arr = conn.execute("""SELECT id, actual_time, tolerance_minutes FROM arrival_compliance
                    WHERE employee_id=? AND record_date=?""", (eid, ds)).fetchone()
                if arr and arr["actual_time"]:
                    a = to_minutes(expected)
                    b = to_minutes(arr["actual_time"])
                    mins = max(0, b - a) if (a is not None and b is not None) else 0
                    tol = int(arr["tolerance_minutes"] or 0)
                    st = "cumple" if mins <= tol else ("medio" if mins <= tol * 2 else "no_cumple")
                    conn.execute("""UPDATE arrival_compliance SET expected_time=?, minutes_late=?, status=?,
                        on_time=?, notes=?, updated_at=? WHERE id=?""",
                                 (expected, mins, st, 1 if st == "cumple" else 0,
                                  notes, now_iso(), arr["id"]))
            saved += 1
            saved_dates.append(ds)
            saved_amounts[ds] = saved_amount
        conn.commit()
        conn.close()
        extra = f" con entrada programada {expected}" if expected else ""
        if timed and disc_hours > 0:
            extra += f"; {disc_hours:g} h descontadas"
        # Una entrada de historial por cada dia guardado: si son 30 dias o 30
        # permisos del mismo dia, el historial muestra todos.
        for ds in saved_dates:
            day_extra = extra
            if saved_amounts.get(ds):
                label = "descuento por horas" if timed else "descuento del dia"
                day_extra += f"; {label} (${saved_amounts[ds]:,.2f})"
            log_history("permission", eid, "day", f"Permiso {absence} {ds}{day_extra}")
        if skipped:
            log_history("permission", eid, "skipped",
                        f"Permiso {absence}: {len(skipped)} dia(s) no laboral(es) omitido(s): {', '.join(skipped)}")
        self.json_response({"ok": True, "saved": saved, "skipped": skipped, "dates": saved_dates})

    # ---- upload ----
    def upload_file(self, body):
        name = body.get("filename") or "comprobante"
        data_b64 = body.get("data")
        if not data_b64:
            raise ValueError("Archivo requerido")
        if "," in data_b64:
            data_b64 = data_b64.split(",", 1)[1]
        raw = base64.b64decode(data_b64)
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)
        folder = os.path.join(os.path.dirname(BASE_DIR), "comprobantes de nomina")
        sub = body.get("subfolder")
        if sub:
            folder = os.path.join(folder, re.sub(r"[^A-Za-z0-9._-]", "_", sub))
        os.makedirs(folder, exist_ok=True)
        fpath = os.path.join(folder, safe)
        with open(fpath, "wb") as f:
            f.write(raw)
        rel = os.path.relpath(fpath, os.path.dirname(BASE_DIR))
        self.json_response({"ok": True, "path": rel.replace("\\", "/")})

    # ---- close period ----
    def close_period(self, body):
        month = body.get("month")
        period = body.get("period", "all")
        if period == "q1":
            start = f"{month}-01"; end = f"{month}-15"
        elif period == "q2":
            import calendar
            y, m = month.split("-")
            last = calendar.monthrange(int(y), int(m))[1]
            start = f"{month}-16"; end = f"{month}-{last:02d}"
        else:
            import calendar
            y, m = month.split("-")
            last = calendar.monthrange(int(y), int(m))[1]
            start = f"{month}-01"; end = f"{month}-{last:02d}"
        conn = get_conn()
        rows = conn.execute("""SELECT e.*, a.id AS attendance_id, a.work_date
            FROM attendance a JOIN employees e ON e.id = a.employee_id
            WHERE a.work_date BETWEEN ? AND ?
            AND a.absence_type=? AND (a.attachment_path IS NULL OR a.attachment_path='')""",
            (start, end, NEW_ABSENCE_NAME)).fetchall()
        count = 0
        reclassified_dates = []
        for r in rows:
            if not is_working_day(r, r["work_date"]):
                continue
            amount = employee_daily_package(r, r["work_date"])
            if is_driver_employee(r):
                # En conductores el permiso no remunerado reemplaza el inicio.
                conn.execute("""UPDATE attendance SET absence_type='Permiso no remunerado', discounts='Si',
                    discounted_amount=?, entry_time=NULL, exit_time=NULL, worked_hours=0,
                    non_worked_hours=0, origin=NULL, updated_at=? WHERE id=?""",
                    (amount, now_iso(), r["attendance_id"]))
            else:
                conn.execute("""UPDATE attendance SET absence_type='Permiso no remunerado', discounts='Si',
                    discounted_amount=?, origin=CASE WHEN origin='Automática' THEN NULL ELSE origin END,
                    updated_at=? WHERE id=?""",
                    (amount, now_iso(), r["attendance_id"]))
            count += 1
            reclassified_dates.append((r["attendance_id"], r["work_date"], r["full_name"], amount))
        # Préstamos: al cerrar la quincena se marcan como pagadas por nómina
        # las cuotas del periodo de los préstamos activos de empleados activos.
        period_keys_for_close = payroll_period_keys(month, period)
        marks_p = ",".join("?" for _ in period_keys_for_close)
        loan_insts = conn.execute(
            f"""SELECT i.*, l.employee_id AS loan_employee_id,
                       e.full_name AS employee_name
                FROM loan_installments i
                JOIN loans l ON l.id=i.loan_id
                JOIN employees e ON e.id=l.employee_id
                WHERE l.status='activo' AND e.status='Activo'
                  AND i.period IN ({marks_p})
                  AND i.status IN ('pendiente', 'parcial')
                ORDER BY l.id, i.number""",
            period_keys_for_close,
        ).fetchall()
        paid_loans = {}
        loan_total_paid = 0.0
        for inst in loan_insts:
            loan_row = conn.execute(
                "SELECT * FROM loans WHERE id=?", (inst["loan_id"],)
            ).fetchone()
            amt = pay_installment_from_payroll(conn, loan_row, inst)
            if amt > 0:
                loan_total_paid = round(loan_total_paid + amt, 2)
                info = paid_loans.setdefault(
                    inst["loan_id"], {"employee": inst["employee_name"], "amount": 0.0}
                )
                info["amount"] = round(info["amount"] + amt, 2)
        for lid in paid_loans:
            sync_loan_status(conn, lid)
        conn.commit()
        conn.close()
        for _aid, wd, name, amount in reclassified_dates:
            log_history("permission", None, "close",
                        f"{wd} | {name}: Remunerado sin soporte -> Permiso no remunerado (${amount:,.2f})")
        for lid, info in paid_loans.items():
            log_history("loan", lid, "payment_close",
                        f"{info['employee']} | Cuota(s) descontada(s) al cerrar "
                        f"{month} ({period}): ${info['amount']:,.2f}")
        log_history("period", None, "close", f"Cierre {period} {month}: {count} novedades {NEW_ABSENCE_NAME} sin soporte reclasificadas")
        self.json_response({
            "ok": True, "reclassified": count,
            "loan_installments_paid": len(loan_insts),
            "loan_total_paid": loan_total_paid,
            "loans": [
                {"loan_id": k, "employee": v["employee"], "amount": v["amount"]}
                for k, v in paid_loans.items()
            ],
        })

    # ---- bonus positions ----
    def create_bonus_position(self, body):
        eid = int(body.get("employee_id"))
        period = body.get("period")
        if not period:
            raise ValueError("Periodo requerido")
        position = int(body.get("position"))
        if position not in BONUS_POSITION_AMOUNTS:
            raise ValueError("Puesto invalido: debe estar entre 1 y 5")
        amount = float(body.get("amount") or BONUS_POSITION_AMOUNTS[position])
        notes = body.get("notes") or ""
        conn = get_conn()
        # Un empleado no puede ocupar dos puestos en el mismo mes.
        other = conn.execute("""SELECT id, position FROM bonus_positions
            WHERE period=? AND employee_id=? AND position<>?""",
            (period, eid, position)).fetchone()
        if other:
            conn.close()
            raise ValueError(
                f"El empleado ya tiene el puesto {other['position']} en {period}. "
                "Elimina esa asignacion antes de cambiarlo."
            )
        # Un puesto solo puede tener un empleado: se actualiza si ya existe.
        existing = conn.execute("SELECT id FROM bonus_positions WHERE period=? AND position=?",
                                (period, position)).fetchone()
        if existing:
            conn.execute("""UPDATE bonus_positions SET employee_id=?, amount=?, notes=?, created_at=?
                WHERE id=?""", (eid, amount, notes, now_iso(), existing["id"]))
            bid = existing["id"]
            action = "update"
        else:
            cur = conn.execute("""INSERT INTO bonus_positions
                (employee_id, period, position, amount, notes, created_at)
                VALUES (?,?,?,?,?,?)""", (eid, period, position, amount, notes, now_iso()))
            bid = cur.lastrowid
            action = "create"
        conn.commit()
        conn.close()
        log_history("bonus_position", bid, action,
                    f"Puesto {position} asignado a empleado {eid} ({period})")
        self.json_response({"id": bid, "ok": True, "action": action}, 201)

    def auto_bonus_positions(self, body):
        """Postula automaticamente a los 5 primeros del ranking de puntualidad."""
        period = body.get("period") or datetime.now().strftime("%Y-%m")
        replace = body.get("replace", True)
        if isinstance(replace, str):
            replace = replace.strip().lower() not in ("0", "false", "no")
        ranking = build_punctuality_ranking(period, 5)
        if not ranking:
            raise ValueError("No hay llegadas registradas en ese mes")
        conn = get_conn()
        if replace:
            conn.execute("DELETE FROM bonus_positions WHERE period=?", (period,))
        assigned = []
        for row in ranking:
            pos = int(row["rank"])
            if pos not in BONUS_POSITION_AMOUNTS:
                continue
            exists = conn.execute("SELECT id FROM bonus_positions WHERE period=? AND position=?",
                                  (period, pos)).fetchone()
            if exists:
                continue
            amount = BONUS_POSITION_AMOUNTS[pos]
            notes = (f"Automatico: {row['cumple']}/{row['total']} llegadas a tiempo "
                     f"({row['compliance_pct']}%)")
            conn.execute("""INSERT INTO bonus_positions
                (employee_id, period, position, amount, notes, created_at)
                VALUES (?,?,?,?,?,?)""",
                (row["employee_id"], period, pos, amount, notes, now_iso()))
            assigned.append({
                "position": pos, "employee_id": row["employee_id"],
                "employee": row["employee"], "amount": amount,
            })
        conn.commit()
        conn.close()
        log_history("bonus_position", None, "auto",
                    f"Top {len(assigned)} postulado(s) para {period}")
        self.json_response({"ok": True, "period": period, "assigned": assigned})

    # ---- bonuses ----
    def create_bonus(self, body):
        eid = int(body.get("employee_id"))
        amount = float(body.get("amount") or 0)
        if amount < 0:
            raise ValueError("Monto invalido")
        bdate = body.get("bonus_date") or datetime.now().strftime("%Y-%m-%d")
        conn = get_conn()
        cur = conn.execute("""
            INSERT INTO bonuses (employee_id, bonus_date, concept, amount, authorized_by, observation, created_at)
            VALUES (?,?,?,?,?,?,?)
        """, (eid, bdate, body.get("concept"), amount, body.get("authorized_by"), body.get("observation"), now_iso()))
        conn.commit()
        bid = cur.lastrowid
        conn.close()
        log_history("bonus", bid, "create", f"Bono ${amount} para empleado {eid}")
        self.json_response({"id": bid, "ok": True}, 201)

    # ---- discounts ----
    def list_discounts(self, qs):
        month = qs.get("month", [None])[0]
        emp_id = qs.get("employee_id", [None])[0]
        conn = get_conn()
        sql = """SELECT d.*, e.full_name AS full_name, e.code, e.position, e.pay_group, e.status
                 FROM discounts d JOIN employees e ON e.id=d.employee_id"""
        clauses = []
        params = []
        if month:
            clauses.append("substr(d.work_date, 1, 7) = ?")
            params.append(month)
        if emp_id:
            clauses.append("d.employee_id = ?")
            params.append(int(emp_id))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY d.work_date DESC, e.full_name"
        rows = conn.execute(sql, params).fetchall()
        result = []
        for r in rows:
            d = row_to_dict(r)
            d["amount"] = float(d.get("amount") or 0)
            d["custom_reason"] = (d.get("custom_reason") or "").strip() or None
            result.append(d)
        conn.close()
        return result

    def create_discount(self, body):
        eid = int(body.get("employee_id") or 0)
        conn = get_conn()
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            conn.close()
            raise ValueError("Empleado no encontrado")
        work_date = str(body.get("work_date") or datetime.now().strftime("%Y-%m-%d"))[:10]
        date.fromisoformat(work_date)
        reason_key = norm_text(body.get("reason"))
        if reason_key == norm_text(LOAN_REASON):
            conn.close()
            raise ValueError("Los préstamos se registran en el módulo de préstamos, no como descuento manual.")
        reason = DISCOUNT_REASON_KEYS.get(reason_key, norm_text(body.get("reason")) or "")
        custom = (body.get("custom_reason") or "").strip()
        if not reason or reason not in DISCOUNT_REASONS:
            raise ValueError("Motivo de descuento invalido")
        if reason == "Otro" and not custom:
            raise ValueError("Especifica el motivo del descuento para el motivo 'Otro'")
        try:
            amount = float(body.get("amount") or 0)
        except (TypeError, ValueError):
            amount = 0.0
        amount = round(max(0.0, amount), 2)
        if amount <= 0:
            raise ValueError("El monto del descuento debe ser mayor a cero")
        notes = (body.get("notes") or "").strip()
        cur = conn.execute("""
            INSERT INTO discounts (employee_id, work_date, reason, custom_reason, amount, notes, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (eid, work_date, reason, custom or None, amount, notes, now_iso(), now_iso()))
        disc_id = cur.lastrowid
        conn.commit()
        conn.close()
        log_history("discount", disc_id, "create",
                    f"{work_date} | {emp['full_name']} | {reason}" + (f" ({custom})" if custom else "") + f" | ${amount:,.2f}")
        self.json_response({"id": disc_id, "ok": True}, 201)

    def delete_discount(self, did):
        conn = get_conn()
        row = conn.execute(
            """SELECT d.*, e.full_name, e.code FROM discounts d JOIN employees e ON e.id=d.employee_id
               WHERE d.id=?""", (did,)).fetchone()
        conn.execute("DELETE FROM discounts WHERE id=?", (did,))
        conn.commit()
        conn.close()
        if row:
            log_history("discount", did, "delete",
                        f"{row['work_date']} | {row['full_name']} | {row['reason']} | ${float(row['amount'] or 0):,.2f}")
        self.json_response({"ok": True})

    def update_discount(self, did, body):
        """Edita un descuento manual y guarda el antes/después en historial."""
        conn = get_conn()
        row = conn.execute(
            """SELECT d.*, e.full_name, e.code FROM discounts d JOIN employees e ON e.id=d.employee_id
               WHERE d.id=?""", (did,)).fetchone()
        if not row:
            conn.close()
            raise ValueError("Descuento no encontrado")
        work_date = str(body.get("work_date") or row["work_date"])[:10]
        date.fromisoformat(work_date)
        reason_key = norm_text(body.get("reason", row["reason"]))
        if reason_key == norm_text(LOAN_REASON):
            conn.close()
            raise ValueError("Los préstamos se administran desde el módulo de préstamos.")
        reason = DISCOUNT_REASON_KEYS.get(reason_key, norm_text(reason_key))
        if not reason or reason not in DISCOUNT_REASONS:
            conn.close()
            raise ValueError("Motivo de descuento invalido")
        custom = (body.get("custom_reason", row["custom_reason"]) or "").strip()
        custom = custom or None
        if reason == "Otro" and not custom:
            conn.close()
            raise ValueError("Especifica el motivo del descuento para el motivo 'Otro'")
        try:
            amount = float(body.get("amount", row["amount"]) or 0)
        except (TypeError, ValueError):
            amount = 0.0
        amount = round(max(0.0, amount), 2)
        if amount <= 0:
            conn.close()
            raise ValueError("El monto del descuento debe ser mayor a cero")
        notes = (body.get("notes", row["notes"]) or "").strip()
        conn.execute(
            """UPDATE discounts SET work_date=?, reason=?, custom_reason=?, amount=?,
               notes=?, updated_at=? WHERE id=?""",
            (work_date, reason, custom, amount, notes, now_iso(), did),
        )
        conn.commit()
        conn.close()
        log_history(
            "discount", did, "update",
            f"Antes: {row['work_date']} | {row['reason']} | ${float(row['amount'] or 0):,.2f} | {row['notes'] or ''} "
            f"=> Después: {work_date} | {reason} | ${amount:,.2f} | {notes}",
        )
        self.json_response({"ok": True, "id": did})

    # ---- prestamos ----
    def _loan_payload(self, conn, loan_row):
        loan = row_to_dict(loan_row)
        loan["disbursed_amount"] = float(loan.get("disbursed_amount") or 0)
        loan["installment_amount"] = float(loan.get("installment_amount") or 0)
        loan["settled_amount"] = float(loan.get("settled_amount") or 0)
        loan["frequency_label"] = LOAN_FREQUENCIES.get(loan.get("frequency"), loan.get("frequency") or "")
        insts = conn.execute(
            "SELECT * FROM loan_installments WHERE loan_id=? ORDER BY number", (loan["id"],)
        ).fetchall()
        installments = []
        paid_total = 0.0
        for r in insts:
            d = row_to_dict(r)
            d["amount"] = float(d.get("amount") or 0)
            d["paid_amount"] = float(d.get("paid_amount") or 0)
            paid_total += d["paid_amount"]
            installments.append(d)
        pays = conn.execute(
            """SELECT lp.*, i.number AS installment_number
               FROM loan_payments lp LEFT JOIN loan_installments i ON i.id=lp.installment_id
               WHERE lp.loan_id=? ORDER BY lp.payment_date DESC, lp.id DESC""",
            (loan["id"],),
        ).fetchall()
        payments = []
        for r in pays:
            d = row_to_dict(r)
            d["amount"] = float(d.get("amount") or 0)
            payments.append(d)
        loan["installments"] = installments
        loan["payments"] = payments
        loan["paid_total"] = round(paid_total, 2)
        if loan.get("status") == "liquidacion":
            loan["balance"] = round(float(loan.get("settled_amount") or 0), 2)
        else:
            loan["balance"] = round(sum(
                i["amount"] - i["paid_amount"] for i in installments
                if i.get("status") in ("pendiente", "parcial", "liquidacion")
            ), 2)
        loan["next_installment"] = next(
            (i for i in installments if i.get("status") in ("pendiente", "parcial")), None
        )
        return loan

    def _get_loan_payload(self, conn, loan_id):
        row = conn.execute(
            """SELECT l.*, e.full_name, e.code, e.position, e.id_number, e.pay_group
               FROM loans l JOIN employees e ON e.id=l.employee_id WHERE l.id=?""",
            (loan_id,),
        ).fetchone()
        if not row:
            raise ValueError("Préstamo no encontrado")
        return self._loan_payload(conn, row)

    def list_loans(self, qs):
        employee_id = qs.get("employee_id", [None])[0]
        status = qs.get("status", [None])[0]
        month = qs.get("month", [None])[0]
        conn = get_conn()
        sql = """SELECT l.*, e.full_name, e.code, e.position, e.id_number, e.pay_group
                 FROM loans l JOIN employees e ON e.id=l.employee_id"""
        clauses = []
        params = []
        if employee_id:
            clauses.append("l.employee_id=?")
            params.append(int(employee_id))
        if status:
            clauses.append("l.status=?")
            params.append(status)
        if month:
            clauses.append("""EXISTS (SELECT 1 FROM loan_installments i WHERE i.loan_id=l.id
                              AND i.period LIKE ?)""")
            params.append(f"{month}-%")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY CASE l.status WHEN 'activo' THEN 0 WHEN 'liquidacion' THEN 1 ELSE 2 END, l.id DESC"
        rows = conn.execute(sql, params).fetchall()
        result = [self._loan_payload(conn, r) for r in rows]
        conn.close()
        return result

    def create_loan(self, body):
        eid = int(body.get("employee_id") or 0)
        conn = get_conn()
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            conn.close()
            raise ValueError("Empleado no encontrado")
        if (emp["status"] or "Activo") != "Activo":
            conn.close()
            raise ValueError("No se pueden crear préstamos para un empleado inactivo.")
        concept = (body.get("concept") or "Préstamo").strip()[:120] or "Préstamo"
        request_date = _valid_iso_or(body.get("request_date")) or date.today().isoformat()
        approval_date = _valid_iso_or(body.get("approval_date"))
        start_date = _valid_iso_or(body.get("start_date")) or date.today().isoformat()
        first_payment_date = _valid_iso_or(body.get("first_payment_date")) or start_date
        disbursed = body.get("disbursed_amount", body.get("amount"))
        cuota = body.get("installment_amount", body.get("cuota"))
        count = body.get("installments_count", body.get("installments", body.get("count")))
        frequency = (body.get("frequency") or "quincenal").strip().lower()
        notes = (body.get("notes") or "").strip()
        attachment_path = (body.get("attachment_path") or "").strip() or None
        schedule = build_loan_schedule(disbursed, cuota, count, first_payment_date, frequency)
        total = round(float(disbursed), 2)
        cuota_val = round(float(cuota), 2)
        now = now_iso()
        cur = conn.execute(
            """INSERT INTO loans
               (employee_id, concept, request_date, approval_date, start_date,
                disbursed_amount, frequency, installments_count, installment_amount,
                first_payment_date, notes, attachment_path, status, created_by,
                created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'activo',?,?,?)""",
            (eid, concept, request_date, approval_date, start_date, total, frequency,
             len(schedule), cuota_val, first_payment_date, notes, attachment_path,
             current_actor_id(), now, now),
        )
        loan_id = cur.lastrowid
        create_loan_installments(conn, loan_id, schedule)
        conn.commit()
        conn.close()
        log_history(
            "loan", loan_id, "create",
            f"{emp['full_name']} | {concept} | ${total:,.2f} | {LOAN_FREQUENCIES[frequency]} | "
            f"{len(schedule)} cuota(s) de ${cuota_val:,.2f} | primera {first_payment_date}",
        )
        self.json_response({"ok": True, "id": loan_id, "schedule": schedule}, 201)

    def update_loan(self, loan_id, body):
        conn = get_conn()
        existing = conn.execute(
            """SELECT l.*, e.full_name, e.code, e.id_number, e.position, e.pay_group, e.status AS emp_status
               FROM loans l JOIN employees e ON e.id=l.employee_id WHERE l.id=?""",
            (loan_id,),
        ).fetchone()
        if not existing:
            conn.close()
            raise ValueError("Préstamo no encontrado")
        if existing["status"] != "activo":
            conn.close()
            raise ValueError("Solo se pueden editar préstamos activos.")
        payment_count = conn.execute(
            "SELECT COUNT(*) AS n FROM loan_payments WHERE loan_id=?", (loan_id,)
        ).fetchone()["n"]
        concept = (body.get("concept", existing["concept"]) or "Préstamo").strip()[:120] or "Préstamo"
        notes = (body.get("notes", existing["notes"]) or "").strip()
        attachment_path = (body.get("attachment_path", existing["attachment_path"]) or "").strip() or None
        request_date = _valid_iso_or(body.get("request_date", existing["request_date"])) or existing["request_date"] or date.today().isoformat()
        approval_date = _valid_iso_or(body.get("approval_date", existing["approval_date"])) if body.get("approval_date", existing["approval_date"]) else None
        start_date = _valid_iso_or(body.get("start_date", existing["start_date"])) or existing["start_date"] or date.today().isoformat()
        first_payment_date = _valid_iso_or(body.get("first_payment_date", existing["first_payment_date"])) or existing["first_payment_date"] or start_date
        financial_keys = ("disbursed_amount", "amount", "installment_amount", "cuota",
                          "installments_count", "installments", "count", "frequency")
        wants_reschedule = any(k in body for k in financial_keys)
        if wants_reschedule and payment_count:
            raise ValueError("No se puede reprogramar un préstamo que ya tiene pagos. Anúlalo y registra uno nuevo si es necesario.")
        if wants_reschedule:
            disbursed = body.get("disbursed_amount", body.get("amount", existing["disbursed_amount"]))
            cuota = body.get("installment_amount", body.get("cuota", existing["installment_amount"]))
            count = body.get("installments_count", body.get("installments", body.get("count", existing["installments_count"])))
            frequency = (body.get("frequency") or existing["frequency"] or "quincenal").strip().lower()
            schedule = build_loan_schedule(disbursed, cuota, count, first_payment_date, frequency)
            total = round(float(disbursed), 2)
            cuota_val = round(float(cuota), 2)
        else:
            disbursed = existing["disbursed_amount"]
            cuota_val = existing["installment_amount"]
            count = existing["installments_count"]
            frequency = existing["frequency"]
            total = float(existing["disbursed_amount"] or 0)
            schedule = None
        conn.execute(
            """UPDATE loans SET concept=?, request_date=?, approval_date=?, start_date=?,
               disbursed_amount=?, frequency=?, installments_count=?, installment_amount=?,
               first_payment_date=?, notes=?, attachment_path=?, updated_at=? WHERE id=?""",
            (concept, request_date, approval_date, start_date, total, frequency, int(count),
             cuota_val, first_payment_date, notes, attachment_path, now_iso(), loan_id),
        )
        if schedule is not None:
            conn.execute("DELETE FROM loan_installments WHERE loan_id=?", (loan_id,))
            create_loan_installments(conn, loan_id, schedule)
        conn.commit()
        conn.close()
        log_history(
            "loan", loan_id, "update",
            f"Antes: {existing['concept']} | ${float(existing['disbursed_amount'] or 0):,.2f} | "
            f"{existing['frequency']} | {existing['installments_count']} cuota(s) => "
            f"Después: {concept} | ${total:,.2f} | {frequency} | {int(count)} cuota(s)",
        )
        self.json_response({"ok": True, "id": loan_id})

    def register_loan_payment(self, loan_id, body):
        conn = get_conn()
        loan = conn.execute(
            """SELECT l.*, e.full_name FROM loans l JOIN employees e ON e.id=l.employee_id WHERE l.id=?""",
            (loan_id,),
        ).fetchone()
        if not loan:
            conn.close()
            raise ValueError("Préstamo no encontrado")
        if loan["status"] != "activo":
            conn.close()
            raise ValueError("Solo se pueden registrar pagos a préstamos activos.")
        amount = body.get("amount")
        payment_type = (body.get("payment_type") or "cuota").strip().lower()
        if payment_type not in ("cuota", "extraordinario"):
            payment_type = "extraordinario"
        payment_date = _valid_iso_or(body.get("payment_date")) or date.today().isoformat()
        method = (body.get("method") or "").strip() or None
        notes = (body.get("notes") or "").strip()
        attachment_path = (body.get("attachment_path") or "").strip() or None
        try:
            applied = apply_loan_payment(
                conn, loan, amount, payment_date=payment_date, payment_type=payment_type,
                method=method, notes=notes, attachment_path=attachment_path,
            )
        except ValueError:
            conn.close()
            raise
        conn.commit()
        conn.close()
        applied_total = round(sum(x["amount"] for x in applied), 2)
        log_history(
            "loan", loan_id, "payment",
            f"{loan['full_name']} | {'Abono extraordinario' if payment_type == 'extraordinario' else 'Pago manual'} "
            f"${applied_total:,.2f} | aplicado a cuota(s) {', '.join(str(x['number']) for x in applied)} | {notes}",
        )
        self.json_response({"ok": True, "applied": applied, "amount": applied_total})

    def cancel_loan(self, loan_id, body):
        conn = get_conn()
        loan = conn.execute(
            "SELECT l.*, e.full_name FROM loans l JOIN employees e ON e.id=l.employee_id WHERE l.id=?",
            (loan_id,),
        ).fetchone()
        if not loan:
            conn.close()
            raise ValueError("Préstamo no encontrado")
        if loan["status"] != "activo":
            conn.close()
            raise ValueError("Solo se pueden anular préstamos activos.")
        balance = loan_remaining_balance(conn, loan_id)
        reason = (body.get("reason") or "").strip()[:200]
        now = now_iso()
        conn.execute(
            """UPDATE loan_installments SET status='anulada', updated_at=?
               WHERE loan_id=? AND status IN ('pendiente', 'parcial')""",
            (now, loan_id),
        )
        conn.execute(
            "UPDATE loans SET status='anulado', closed_at=?, updated_at=? WHERE id=?",
            (now, now, loan_id),
        )
        conn.commit()
        conn.close()
        log_history("loan", loan_id, "cancel",
                    f"{loan['full_name']} | Préstamo anulado | saldo condonado/cancelado ${balance:,.2f} {('| ' + reason) if reason else ''}")
        self.json_response({"ok": True, "cancelled_balance": balance})

    def delete_loan(self, loan_id):
        conn = get_conn()
        loan = conn.execute(
            "SELECT l.*, e.full_name FROM loans l JOIN employees e ON e.id=l.employee_id WHERE l.id=?",
            (loan_id,),
        ).fetchone()
        if not loan:
            conn.close()
            raise ValueError("Préstamo no encontrado")
        payments = conn.execute(
            "SELECT COUNT(*) AS n FROM loan_payments WHERE loan_id=?", (loan_id,)
        ).fetchone()["n"]
        if payments:
            conn.close()
            raise ValueError("El préstamo tiene pagos registrados; usa Anular para conservar el historial.")
        conn.execute("DELETE FROM loans WHERE id=?", (loan_id,))
        conn.commit()
        conn.close()
        log_history("loan", loan_id, "delete",
                    f"{loan['full_name']} | Préstamo eliminado sin pagos | ${float(loan['disbursed_amount'] or 0):,.2f}")
        self.json_response({"ok": True})

    def loan_pdf(self, loan_id, inline=False):
        conn = get_conn()
        payload = self._get_loan_payload(conn, loan_id)
        conn.close()
        pdf_bytes = build_loan_pdf(payload)
        name_part = unicodedata.normalize("NFKD", str(payload.get("full_name") or "empleado"))
        name_part = "".join(ch for ch in name_part if not unicodedata.combining(ch))
        name_part = re.sub(r"[^A-Za-z0-9._-]+", "_", name_part)
        name_part = re.sub(r"_+", "_", name_part).strip("._-")[:30] or "empleado"
        filename = f"prestamo_{loan_id}_{name_part}.pdf"
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header(
            "Content-Disposition",
            f'{"inline" if inline else "attachment"}; filename="{filename}"',
        )
        self.send_header("Content-Length", str(len(pdf_bytes)))
        self.end_headers()
        self.wfile.write(pdf_bytes)

    def employee_settlement_preview(self, eid):
        conn = get_conn()
        emp = conn.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            conn.close()
            self.json_response({"error": "Empleado no encontrado"}, 404)
            return
        loans = []
        for loan in conn.execute(
            "SELECT * FROM loans WHERE employee_id=? AND status='activo' ORDER BY id", (eid,)
        ).fetchall():
            balance = loan_remaining_balance(conn, loan["id"])
            if balance > 0.009:
                loans.append({
                    "id": loan["id"], "concept": loan["concept"] or "Préstamo",
                    "balance": balance, "installment_amount": float(loan["installment_amount"] or 0),
                    "frequency": loan["frequency"],
                })
        conn.close()
        self.json_response({
            "employee_id": eid, "full_name": emp["full_name"],
            "loans": loans, "total": round(sum(x["balance"] for x in loans), 2),
        })

    def list_retired(self, qs):
        search = (qs.get("search", [""])[0] or "").strip().lower()
        conn = get_conn()
        rows = conn.execute(
            "SELECT * FROM employees WHERE status='Inactivo' ORDER BY termination_date DESC, full_name"
        ).fetchall()
        periods_map = load_employment_periods(conn)
        result = []
        for emp in rows:
            if search:
                hay = f"{emp['full_name'] or ''} {emp['code'] or ''} {emp['id_number'] or ''}".lower()
                if search not in hay:
                    continue
            periods = employee_periods(emp, periods_map)
            closed = [p for p in periods if p.get("end_date")]
            last = max(closed, key=lambda p: (p["end_date"], p["id"])) if closed else None
            loans = []
            for loan in conn.execute(
                "SELECT * FROM loans WHERE employee_id=? AND status='liquidacion' ORDER BY id", (emp["id"],)
            ).fetchall():
                loans.append({
                    "id": loan["id"], "concept": loan["concept"] or "Préstamo",
                    "settled_amount": float(loan["settled_amount"] or 0),
                    "settled_at": loan["settled_at"],
                })
            d = row_to_dict(emp)
            d["periods"] = periods
            d["last_start"] = last["start_date"] if last else emp["hire_date"]
            d["last_end"] = last["end_date"] if last else emp["termination_date"]
            d["last_end_reason"] = (last or {}).get("end_reason") or emp["termination_reason"]
            d["settlement_loans"] = loans
            d["settlement_total"] = round(sum(x["settled_amount"] for x in loans), 2)
            result.append(d)
        conn.close()
        self.json_response(result)

    # ---- exports ----
    def export_summary_csv(self, month, period, pay_rest, group=GROUP_PLANT):
        data = build_summary(month, period, pay_rest, group)
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition",
                         f'attachment; filename="nomina_{group}_{month}_{period}.csv"')
        self.end_headers()
        buf = io.StringIO()
        w = csv.writer(buf)
        headers = [
            "N", "Empleado", "Grupo", "Cargo", "Estado", "Dias laborados", "Dias base",
            "Dias descontados", "Dias a pagar",
            "Dias programados (debia laborar)", "Dias no laborados pagados",
            "Dias sin registro", "Dias ausencia (sin dominical)", "Dominicales semanales",
            "Horas trabajadas", "Descanso/festivo", "Vacaciones", "Remunerado", "Incapacidad",
            "Permiso NO remunerado dias", "Permiso NO remunerado horas",
            "Falta injustificada dias", "Sancion dias registrados", "Semanas con dominical",
            "Dias extra sancion", "Dominical/festivo trabajado", "Horas descontadas",
            "Descuento dia $", "Descuento auxilio $", "Descuento bono $", "Salud 4% $",
            "Pension 4% $", "Descuento bruto $", "Sueldo base $", "Auxilio transporte $",
            "Bono contractual $", "Bono manual $", "Pago dominical $",
            "Descuento prestamos $", "Neto $",
        ]
        w.writerow(headers)
        keys = [
            "n", "employee", "group", "position", "status", "days_worked", "dias_base",
            "dias_descontados", "dias_pagados",
            "dias_programados", "dias_no_laborados_pagados", "dias_sin_registro",
            "dias_ausencia", "dominical_extra_dias",
            "worked_hours", "rest_days", "vacation_days", "paid_leave_days", "incapacity_days",
            "unpaid_leave_days", "unpaid_leave_hours", "unjustified_absence_days",
            "suspension_days", "sanction_weeks", "sanction_extra_days", "festive_days",
            "discounted_hours", "discount_day", "discount_transport", "discount_bonus",
            "health_discount", "pension_discount", "discount_money", "base_salary",
            "transport_total", "contractual_bonus", "manual_bonus", "festive_bonus",
            "loan_discount", "net",
        ]
        for r in data["rows"]:
            w.writerow([r.get(k) for k in keys])
        w.writerow([])
        t = data["totals"]
        w.writerow(["TOTALES", "", group, "", "", t["days_worked"], t["dias_base"],
                    t["dias_descontados"], t["dias_pagados"],
                    t["dias_programados"], t["dias_no_laborados_pagados"], t["dias_sin_registro"],
                    t["dias_ausencia"], t["dominical_extra_dias"], t["worked_hours"],
                    t["rest_days"], t["vacation_days"], t["paid_leave_days"], t["incapacity_days"],
                    t["unpaid_leave_days"], t["unpaid_leave_hours"], t["unjustified_absence_days"],
                    t["suspension_days"], t["sanction_weeks"], t["sanction_extra_days"],
                    t["festive_days"], t["discounted_hours"], t["discount_day"],
                    t["discount_transport"], t["discount_bonus"], t["health_discount"],
                    t["pension_discount"], t["discount_money"], t["base_salary"],
                    t["transport_total"], t["contractual_bonus"], t["manual_bonus"],
                    t["festive_bonus"], t["loan_discount"], t["net"]])
        self.wfile.write(("\ufeff" + buf.getvalue()).encode("utf-8"))

    def export_attendance_csv(self, month):
        conn = get_conn()
        rows = conn.execute("""
            SELECT a.work_date, e.code, e.full_name, a.entry_time, a.exit_time, a.meal_hours,
            a.worked_hours, a.non_worked_hours
            FROM attendance a JOIN employees e ON e.id=a.employee_id
            WHERE substr(a.work_date,1,7)=? ORDER BY a.work_date, e.full_name
        """, (month,)).fetchall()
        conn.close()
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="asistencia_{month}.csv"')
        self.end_headers()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Fecha", "Codigo", "Empleado", "Entrada", "Salida", "Comida (min)",
                    "Horas trabajadas", "Horas no laboradas"])
        for r in rows:
            values = [round((r[k] or 0) * 60) if k == "meal_hours" else r[k] for k in r.keys()]
            w.writerow(values)
        self.wfile.write(("\ufeff" + buf.getvalue()).encode("utf-8"))

    def export_summary_xlsx(self, month, period, pay_rest, group=GROUP_PLANT):
        data = build_summary(month, period, pay_rest, group)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Resumen"
        from openpyxl.styles import Font, PatternFill, Alignment
        from openpyxl.utils import get_column_letter

        logo_path = os.path.join(STATIC_DIR, "logo.png")
        if os.path.isfile(logo_path):
            try:
                from openpyxl.drawing.image import Image as XLImage
                img = XLImage(logo_path)
                ratio = (float(img.width) / float(img.height)) if img.height else 0.62
                img.height = 48
                img.width = max(1, int(48 * ratio))
                ws.add_image(img, "A1")
            except Exception:
                pass

        title = "HUEVOS EL GRANJERO"
        subtitle = ("Nomina - Personal de planta" if group == GROUP_PLANT
                    else "Nomina - Periodo de prueba")
        ws["D1"] = title
        ws["D1"].font = Font(bold=True, size=14, color="3B0210")
        ws["D2"] = subtitle
        ws["D2"].font = Font(bold=True, size=10, color="2E8B46")
        ws["D3"] = f"Periodo: {data['start']} a {data['end']} | Mes: {month} | Periodo: {period}"
        ws["D3"].font = Font(size=9, color="7A6A6E")

        headers = [
            "N", "Empleado", "Cargo", "Estado", "Dias lab.", "Dias base", "Dias descont.",
            "Dias a pagar", "Dias programados (debia laborar)", "Dias no laborados pagados",
            "Dias sin registro", "Dias ausencia (sin dominical)", "Dominicales semanales",
            "H. trabajadas",
            "Descanso", "Vacaciones", "Remunerado", "Incapacidad", "No remunerado (dias)",
            "No remunerado (h)", "Falta (dias)", "Sancion dias", "Semanas dominical",
            "Dias extra sancion", "Dom. trabajado", "H. descontar", "Desc. dia $",
            "Desc. auxilio $", "Desc. bono $", "Salud 4% $", "Pension 4% $",
            "Descuento bruto $", "Sueldo base $", "Aux. transp. $", "Bono contrato $",
            "Bono manual $", "Pago dominical $", "Desc. prestamos $", "Neto $",
        ]
        keys = [
            "n", "employee", "position", "status", "days_worked", "dias_base",
            "dias_descontados", "dias_pagados",
            "dias_programados", "dias_no_laborados_pagados", "dias_sin_registro",
            "dias_ausencia", "dominical_extra_dias",
            "worked_hours",
            "rest_days", "vacation_days", "paid_leave_days", "incapacity_days",
            "unpaid_leave_days", "unpaid_leave_hours", "unjustified_absence_days",
            "suspension_days", "sanction_weeks", "sanction_extra_days", "festive_days",
            "discounted_hours", "discount_day", "discount_transport", "discount_bonus",
            "health_discount", "pension_discount", "discount_money", "base_salary",
            "transport_total", "contractual_bonus", "manual_bonus", "festive_bonus",
            "loan_discount", "net",
        ]
        header_row = 5
        for i, hname in enumerate(headers, start=1):
            cell = ws.cell(row=header_row, column=i, value=hname)
            cell.font = Font(bold=True, color="3B0210")
            cell.fill = PatternFill("solid", fgColor="F4E8D4")
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        row_idx = header_row + 1
        for r in data["rows"]:
            for i, key in enumerate(keys, start=1):
                ws.cell(row=row_idx, column=i, value=r.get(key))
            row_idx += 1

        t = data["totals"]
        total_vals = ["", "TOTALES", "", "", t["days_worked"], t["dias_base"],
                      t["dias_descontados"], t["dias_pagados"],
                      t["dias_programados"], t["dias_no_laborados_pagados"], t["dias_sin_registro"],
                      t["dias_ausencia"], t["dominical_extra_dias"],
                      t["worked_hours"],
                      t["rest_days"], t["vacation_days"], t["paid_leave_days"], t["incapacity_days"],
                      t["unpaid_leave_days"], t["unpaid_leave_hours"], t["unjustified_absence_days"],
                      t["suspension_days"], t["sanction_weeks"], t["sanction_extra_days"],
                      t["festive_days"], t["discounted_hours"], t["discount_day"],
                      t["discount_transport"], t["discount_bonus"], t["health_discount"],
                      t["pension_discount"], t["discount_money"], t["base_salary"],
                      t["transport_total"], t["contractual_bonus"], t["manual_bonus"],
                      t["festive_bonus"], t["loan_discount"], t["net"]]
        for i, val in enumerate(total_vals, start=1):
            cell = ws.cell(row=row_idx, column=i, value=val)
            cell.font = Font(bold=True, color="3B0210")
            cell.fill = PatternFill("solid", fgColor="F4E8D4")

        for row in ws.iter_rows(min_row=header_row + 1, max_row=ws.max_row):
            for c in row:
                if isinstance(c.value, (int, float)):
                    c.number_format = '#,##0.00'

        widths = [5, 32, 26, 11, 10, 10, 11, 11, 16, 14, 12, 14, 13, 13, 10, 11, 12, 11, 14,
                  14, 11, 11, 12, 13, 13, 12, 13, 15, 14, 12, 12, 15, 15, 14, 15, 14, 15, 14, 15]
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A6"

        ws2 = wb.create_sheet("Novedades")
        ws2.append(["Fecha", "Empleado", "Entrada", "Salida", "Comida (h)", "H. trabajadas",
                    "H. no laboradas", "Tipo ausencia", "H. descontadas", "Dias descontados",
                    "Descuento $", "Pago festivo $", "Comprobante", "Observacion"])
        conn = get_conn()
        start, end = data["start"], data["end"]
        group_clause = " AND e.pay_group=?" if group in PROBATION_GROUPS else ""
        group_params = [group] if group in PROBATION_GROUPS else []
        atts = conn.execute("""SELECT a.work_date, e.full_name, a.entry_time, a.exit_time, a.meal_hours,
            a.worked_hours, a.non_worked_hours, a.absence_type, a.discounted_hours, a.discounted_days,
            a.discounted_amount, a.festive_bonus, a.attachment_path, a.observation
            FROM attendance a JOIN employees e ON e.id=a.employee_id
            WHERE a.work_date BETWEEN ? AND ?""" + group_clause +
            " ORDER BY a.work_date, e.full_name", [start, end] + group_params).fetchall()
        for a in atts:
            ws2.append([a["work_date"], a["full_name"], a["entry_time"], a["exit_time"], a["meal_hours"],
                        a["worked_hours"], a["non_worked_hours"], a["absence_type"], a["discounted_hours"],
                        a["discounted_days"], a["discounted_amount"], a["festive_bonus"],
                        a["attachment_path"], a["observation"]])
        conn.close()

        ws3 = wb.create_sheet("Bonos")
        ws3.append(["Fecha", "Empleado", "Concepto", "Monto", "Autorizo", "Observacion"])
        conn = get_conn()
        bs = conn.execute("""SELECT b.bonus_date, e.full_name, b.concept, b.amount, b.authorized_by, b.observation
            FROM bonuses b JOIN employees e ON e.id=b.employee_id
            WHERE b.bonus_date BETWEEN ? AND ? ORDER BY b.bonus_date, e.full_name""", (start, end)).fetchall()
        for b in bs:
            ws3.append([b["bonus_date"], b["full_name"], b["concept"], b["amount"],
                        b["authorized_by"], b["observation"]])
        conn.close()

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.send_header("Content-Disposition", f'attachment; filename="nomina_{group}_{month}_{period}.xlsx"')
        self.send_header("Content-Length", str(len(buf.getvalue())))
        self.end_headers()
        self.wfile.write(buf.getvalue())

    def export_summary_pdf(self, month, period, pay_rest, group=GROUP_PLANT):
        data = build_summary(month, period, pay_rest, group)
        pdf_bytes = build_pdf_report(data)
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Disposition", f'attachment; filename="nomina_{group}_{month}_{period}.pdf"')
        self.send_header("Content-Length", str(len(pdf_bytes)))
        self.end_headers()
        self.wfile.write(pdf_bytes)

    def export_zip(self, month, period, pay_rest, group=GROUP_PLANT):
        data = build_summary(month, period, pay_rest, group)
        xlsx_buf = io.BytesIO()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Resumen"
        logo_path = os.path.join(STATIC_DIR, "logo.png")
        if os.path.isfile(logo_path):
            try:
                from openpyxl.drawing.image import Image as XLImage
                img = XLImage(logo_path)
                ratio = (float(img.width) / float(img.height)) if img.height else 0.62
                img.height = 44
                img.width = max(1, int(44 * ratio))
                ws.add_image(img, "A1")
            except Exception:
                pass
        ws["D1"] = "HUEVOS EL GRANJERO"
        ws["D1"].font = openpyxl.styles.Font(bold=True, size=13, color="3B0210")
        subtitle = "Nomina - Planta" if group == GROUP_PLANT else "Nomina - Periodo de prueba"
        ws["D2"] = f"{subtitle} - {month} ({period})"
        ws["D2"].font = openpyxl.styles.Font(bold=True, size=10, color="2E8B46")
        headers = ["N", "Empleado", "Dias base", "Dias descontados", "Dias a pagar",
                   "H. trabajadas", "Desc. dia $",
                   "Desc. auxilio $", "Desc. bono $", "Salud $", "Pension $",
                   "Descuento bruto $", "Sueldo base $", "Aux. transp. $", "Bono $",
                   "Pago dom. $", "Desc. prestamos $", "Neto $"]
        keys = ["n", "employee", "dias_base", "dias_descontados", "dias_pagados",
                "worked_hours", "discount_day",
                "discount_transport", "discount_bonus", "health_discount", "pension_discount",
                "discount_money", "base_salary", "transport_total", "bonus_total",
                "festive_bonus", "loan_discount", "net"]
        for i, hname in enumerate(headers, start=1):
            cell = ws.cell(row=5, column=i, value=hname)
            cell.font = openpyxl.styles.Font(bold=True, color="3B0210")
            cell.fill = openpyxl.styles.PatternFill("solid", fgColor="F4E8D4")
        row_idx = 6
        for r in data["rows"]:
            for i, key in enumerate(keys, start=1):
                ws.cell(row=row_idx, column=i, value=r.get(key))
            row_idx += 1
        t = data["totals"]
        total_vals = ["", "TOTALES", t["dias_base"], t["dias_descontados"], t["dias_pagados"],
                      t["worked_hours"], t["discount_day"],
                      t["discount_transport"], t["discount_bonus"], t["health_discount"],
                      t["pension_discount"], t["discount_money"], t["base_salary"],
                      t["transport_total"], t["bonus_total"], t["festive_bonus"],
                      t["loan_discount"], t["net"]]
        for i, val in enumerate(total_vals, start=1):
            cell = ws.cell(row=row_idx, column=i, value=val)
            cell.font = openpyxl.styles.Font(bold=True, color="3B0210")
            cell.fill = openpyxl.styles.PatternFill("solid", fgColor="F4E8D4")
        wb.save(xlsx_buf)
        xlsx_buf.seek(0)
        pdf_bytes = build_pdf_report(data)
        conn = get_conn()
        group_clause = " AND e.pay_group=?" if group in PROBATION_GROUPS else ""
        group_params = [group] if group in PROBATION_GROUPS else []
        atts = conn.execute("""SELECT a.attachment_path, a.work_date, a.absence_type,
            a.observation, e.full_name, e.code
            FROM attendance a JOIN employees e ON e.id=a.employee_id
            WHERE a.work_date BETWEEN ? AND ?
              AND a.attachment_path IS NOT NULL AND TRIM(a.attachment_path) <> ''
            """ + group_clause + " ORDER BY e.full_name, a.work_date, a.absence_type",
            [data["start"], data["end"]] + group_params).fetchall()
        row_emp_ids = [r["employee_id"] for r in data["rows"] if r.get("employee_id")]
        loan_payloads = []
        if row_emp_ids:
            marks_e = ",".join("?" for _ in row_emp_ids)
            loan_rows = conn.execute(
                f"""SELECT l.*, e.full_name, e.code, e.position, e.id_number, e.pay_group
                    FROM loans l JOIN employees e ON e.id=l.employee_id
                    WHERE l.employee_id IN ({marks_e}) AND l.status <> 'anulado'
                    ORDER BY e.full_name, l.id""",
                row_emp_ids,
            ).fetchall()
            for lr in loan_rows:
                loan_payloads.append(self._loan_payload(conn, lr))
        conn.close()

        def safe_part(value, max_len):
            text = unicodedata.normalize("NFKD", str(value or ""))
            text = "".join(ch for ch in text if not unicodedata.combining(ch))
            text = re.sub(r"[^A-Za-z0-9._-]+", "_", text)
            text = re.sub(r"_+", "_", text).strip("._-")
            return (text[:max_len] or "sin_dato")

        groups = {}
        for a in atts:
            key = (a["attachment_path"] or "").strip().replace("\\", "/")
            if not key:
                continue
            g = groups.setdefault(key, {
                "employees": set(), "codes": set(), "types": set(),
                "dates": set(), "observations": set(),
            })
            g["employees"].add(a["full_name"] or "")
            g["codes"].add(a["code"] or "")
            g["types"].add(a["absence_type"] or "Ninguna")
            if a["work_date"]:
                g["dates"].add(a["work_date"])
            if a["observation"]:
                g["observations"].add(a["observation"])

        zip_buf = io.BytesIO()
        used_names = set()
        manifest_rows = []
        base = os.path.dirname(BASE_DIR)
        root = os.path.realpath(os.path.join(base, "comprobantes de nomina"))
        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"nomina_{group}_{month}_{period}.xlsx", xlsx_buf.getvalue())
            zf.writestr(f"nomina_{group}_{month}_{period}.pdf", pdf_bytes)
            for ap in sorted(groups):
                g = groups[ap]
                dates = sorted(x for x in g["dates"] if x)
                if len(dates) == 1:
                    date_label = dates[0]
                elif dates:
                    date_label = f"{dates[0]}_a_{dates[-1]}"
                else:
                    date_label = "sin_fecha"
                employees = sorted(x for x in g["employees"] if x)
                employee_label = employees[0] if len(employees) == 1 else "Varios empleados"
                types = sorted(x for x in g["types"] if x)
                type_label = types[0] if len(types) == 1 else "Varios tipos"
                code_label = ", ".join(sorted(x for x in g["codes"] if x))
                ext = os.path.splitext(ap)[1].lower()
                ext = re.sub(r"[^a-z0-9.]", "", ext)
                if not ext or ext == ".":
                    ext = ".bin"
                stem = "{}_{}_{}".format(
                    safe_part(date_label, 24),
                    safe_part(employee_label if employees else "Sin_empleado", 40),
                    safe_part(type_label, 30),
                )
                candidate = stem + ext
                n = 2
                while candidate.lower() in used_names:
                    candidate = f"{stem}_{n}{ext}"
                    n += 1
                used_names.add(candidate.lower())

                fpath = os.path.realpath(os.path.join(base, ap))
                allowed = fpath.startswith(root + os.sep)
                included = False
                if allowed and os.path.isfile(fpath):
                    zf.write(fpath, f"comprobantes/{candidate}")
                    included = True
                    estado = "Incluido"
                elif not allowed:
                    estado = "Ruta no permitida"
                else:
                    estado = "Archivo no encontrado"
                manifest_rows.append([
                    candidate if included else f"{candidate} ({estado})",
                    date_label.replace("_", " "),
                    employee_label,
                    code_label,
                    type_label,
                    " | ".join(sorted(g["observations"])),
                    ap,
                    estado,
                ])
            idx = io.StringIO()
            w = csv.writer(idx)
            w.writerow(["Archivo en ZIP", "Fecha(s)", "Empleado", "Código",
                        "Novedad", "Observación", "Ruta original", "Estado"])
            for row in manifest_rows:
                w.writerow(row)
            zf.writestr("comprobantes/INDICE_comprobantes.csv", "\ufeff" + idx.getvalue())
            zf.writestr("comprobantes/LEEME.txt",
                        "Cada archivo se llama fecha_empleado_novedad.ext. "
                        "El indice CSV relaciona cada soporte con el empleado, "
                        "la novedad, las fechas y la observacion.")
            # Préstamos: formato, pagos realizados y soportes firmados (foto/PDF).
            loan_index_rows = []
            for lp in loan_payloads:
                emp_folder = f"prestamos/{int(lp['id']):04d}_{safe_part(lp.get('full_name'), 30)}"
                zf.writestr(
                    f"{emp_folder}/formato_prestamo_{int(lp['id'])}.pdf",
                    build_loan_pdf(lp),
                )
                pbuf = io.StringIO()
                pw = csv.writer(pbuf)
                pw.writerow(["Fecha pago", "Cuota", "Periodo", "Tipo", "Monto",
                             "Metodo", "Notas", "Soporte"])
                for p in sorted(lp.get("payments") or [],
                                key=lambda x: (x.get("payment_date") or "", x.get("id") or 0)):
                    pw.writerow([
                        p.get("payment_date"), p.get("installment_number"),
                        p.get("period"), p.get("payment_type"), p.get("amount"),
                        p.get("method") or "", p.get("notes") or "",
                        p.get("attachment_path") or "",
                    ])
                zf.writestr(f"{emp_folder}/pagos_realizados.csv", "\ufeff" + pbuf.getvalue())
                support_refs = [("soporte_firmado_prestamo", lp.get("attachment_path"))]
                for p in lp.get("payments") or []:
                    support_refs.append((f"soporte_pago_{int(p['id'])}", p.get("attachment_path")))
                support_files = []
                for label, rel in support_refs:
                    rel = (rel or "").strip().replace("\\", "/")
                    if not rel:
                        continue
                    fpath = os.path.realpath(os.path.join(base, rel))
                    if fpath.startswith(root + os.sep) and os.path.isfile(fpath):
                        ext = os.path.splitext(fpath)[1].lower()
                        if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext or ""):
                            ext = ".bin"
                        arc = f"{emp_folder}/{label}{ext}"
                        zf.write(fpath, arc)
                        support_files.append(arc)
                loan_index_rows.append([
                    int(lp["id"]), lp.get("full_name") or "", lp.get("id_number") or "",
                    lp.get("concept") or "", lp.get("status") or "",
                    lp.get("disbursed_amount") or 0, lp.get("installment_amount") or 0,
                    lp.get("installments_count") or 0, lp.get("frequency_label") or "",
                    lp.get("balance") or 0, lp.get("paid_total") or 0,
                    f"{emp_folder}/formato_prestamo_{int(lp['id'])}.pdf",
                    f"{emp_folder}/pagos_realizados.csv",
                    "; ".join(support_files),
                ])
            lidx = io.StringIO()
            lw = csv.writer(lidx)
            lw.writerow(["Prestamo", "Empleado", "Identificacion", "Concepto", "Estado",
                         "Monto desembolsado", "Valor cuota", "No. cuotas", "Frecuencia",
                         "Saldo pendiente", "Total pagado", "Formato", "Pagos", "Soportes"])
            for row in loan_index_rows:
                lw.writerow(row)
            zf.writestr("prestamos/INDICE_prestamos.csv", "\ufeff" + lidx.getvalue())
        zip_buf.seek(0)
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="nomina_{group}_{month}_{period}.zip"')
        self.send_header("Content-Length", str(len(zip_buf.getvalue())))
        self.end_headers()
        self.wfile.write(zip_buf.getvalue())

    def log_message(self, format, *args):
        pass


DEFAULT_ARRIVAL_TOLERANCE = 15


def build_compliance_summary(month, tolerance=DEFAULT_ARRIVAL_TOLERANCE):
    """Cumplimiento mensual por empleado con base en asistencia y marcas reales.

    Criterio (igual que la llegada): cumple si llega hasta la tolerancia,
    medio si llega hasta el doble y no cumple si supera ese tiempo.
    Una novedad sin entrada NO cuenta como cumple: se informa en novedades y
    en el detalle diario. Domingos, festivos y descansos no trabajados no
    afectan el porcentaje. En conductores la hora de inicio de jornada cuenta.
    """
    import calendar
    if not month or len(str(month)) != 7:
        raise ValueError("Mes inválido")
    y, m = (int(x) for x in month.split("-"))
    last = calendar.monthrange(y, m)[1]
    start, end = f"{month}-01", f"{month}-{last:02d}"
    try:
        tolerance = max(0, int(tolerance))
    except (TypeError, ValueError):
        tolerance = DEFAULT_ARRIVAL_TOLERANCE
    today = datetime.now().strftime("%Y-%m-%d")
    conn = get_conn()
    emps = conn.execute(
        "SELECT * FROM employees WHERE status='Activo' ORDER BY full_name"
    ).fetchall()
    att_rows = conn.execute("""
        SELECT a.* FROM attendance a JOIN employees e ON e.id=a.employee_id
        WHERE e.status='Activo' AND a.work_date BETWEEN ? AND ?
    """, (start, end)).fetchall()
    mark_rows = conn.execute("""
        SELECT employee_id, work_date, mark_type, MIN(marked_at) AS marked_at
        FROM attendance_marks
        WHERE work_date BETWEEN ? AND ?
        GROUP BY employee_id, work_date, mark_type
    """, (start, end)).fetchall()
    ac_rows = conn.execute("""
        SELECT ac.* FROM arrival_compliance ac JOIN employees e ON e.id=ac.employee_id
        WHERE e.status='Activo' AND ac.record_date BETWEEN ? AND ?
    """, (start, end)).fetchall()
    att_map = {(r["employee_id"], r["work_date"]): r for r in att_rows}
    ac_map = {(r["employee_id"], r["record_date"]): r for r in ac_rows}
    mark_map = {}
    for r in mark_rows:
        mark_map[(r["employee_id"], r["work_date"], r["mark_type"])] = r["marked_at"]
    result = []
    try:
        for emp in emps:
            eid = emp["id"]
            driver = is_driver_employee(emp)
            counts = {"cumple": 0, "medio": 0, "no_cumple": 0, "novedad": 0,
                      "sin_registro": 0, "descanso": 0}
            novelty_count = 0
            novel_types = {}
            days = []
            hired = str(emp["hire_date"]) if emp["hire_date"] else ""
            for day_num in range(1, last + 1):
                ds = f"{month}-{day_num:02d}"
                if hired and ds < hired:
                    continue
                a = att_map.get((eid, ds))
                ac = ac_map.get((eid, ds))
                entry_mark = mark_map.get((eid, ds, "entrada"))
                mark_time = str(entry_mark)[11:16] if entry_mark else None
                absence = ((a["absence_type"] if a else None) or "Ninguna")
                origin = ((a["origin"] if a else None) or "")
                full_day_leave = absence in FULL_DAY_ABSENCE_TYPES
                actual = None
                if a is not None and a["entry_time"]:
                    actual = str(a["entry_time"])[:5]
                if not actual and mark_time and not full_day_leave:
                    actual = mark_time
                if not actual and ac is not None and ac["actual_time"] and not full_day_leave:
                    actual = str(ac["actual_time"])[:5]
                expected = None
                if a is not None and a["scheduled_entry"]:
                    expected = str(a["scheduled_entry"])[:5]
                if not expected and ac is not None and ac["expected_time"]:
                    expected = str(ac["expected_time"])[:5]
                if not expected:
                    expected = employee_entry(emp)
                working = is_working_day(emp, ds, conn)
                started_no_time = bool(
                    driver and absence == "Ninguna"
                    and origin == "Inicio de jornada" and not actual
                )
                mins = None
                if full_day_leave:
                    # Una novedad de dia completo prevalece sobre marcas previas:
                    # nunca debe contarse como llegada a tiempo.
                    status = "novedad"
                elif actual:
                    mins = 0
                    p = to_minutes(expected)
                    q = to_minutes(actual)
                    if p is not None and q is not None:
                        mins = max(0, q - p)
                    if mins <= tolerance:
                        status = "cumple"
                    elif mins <= tolerance * 2:
                        status = "medio"
                    else:
                        status = "no_cumple"
                elif started_no_time:
                    status = "cumple"
                    mins = 0
                elif absence != "Ninguna":
                    status = "novedad"
                elif not working:
                    status = "descanso"
                elif ds > today:
                    status = "futuro"
                elif ds == today:
                    status = "pendiente"
                else:
                    status = "sin_registro"
                counts[status] = counts.get(status, 0) + 1
                if absence != "Ninguna":
                    novelty_count += 1
                    novel_types[absence] = novel_types.get(absence, 0) + 1
                if status not in ("futuro", "descanso"):
                    days.append({
                        "date": ds,
                        "status": status,
                        "expected": expected,
                        "actual": actual,
                        "minutes_late": mins,
                        "absence": absence,
                        "origin": origin,
                        "worked_hours": round(float(a["worked_hours"] or 0), 2) if a is not None else 0,
                        "driver": driver,
                    })
            total = counts["cumple"] + counts["medio"] + counts["no_cumple"]
            pct = round((counts["cumple"] / total) * 100.0, 1) if total else 0.0
            result.append({
                "employee_id": eid,
                "full_name": emp["full_name"],
                "position": emp["position"],
                "cumple": counts["cumple"],
                "medio": counts["medio"],
                "no_cumple": counts["no_cumple"],
                "total": total,
                "novedades": novelty_count,
                "sin_registro": counts["sin_registro"],
                "rest_days": counts["descanso"],
                "novelty_types": novel_types,
                "compliance_pct": pct,
                "days": days,
            })
    finally:
        conn.close()
    return result


def build_punctuality_ranking(month, limit=None):
    """Ranking mensual de puntualidad a partir de arrival_compliance.

    Solo cuenta dias con llegada registrada. Puntaje: cumple = 1, medio = 0,5.
    Se ordena por dias 'cumple', luego por porcentaje de cumplimiento, luego por
    menor promedio de minutos tarde y finalmente por nombre. Es la base del
    bono por cumplimiento de los puestos 1 a 5.
    """
    conn = get_conn()
    rows = conn.execute("""
        SELECT e.id, e.full_name, e.code, e.position, e.pay_group,
               COUNT(a.id) AS total,
               SUM(CASE WHEN a.status='cumple' THEN 1 ELSE 0 END) AS cumple,
               SUM(CASE WHEN a.status='medio' THEN 1 ELSE 0 END) AS medio,
               SUM(CASE WHEN a.status='no_cumple' THEN 1 ELSE 0 END) AS no_cumple,
               COALESCE(SUM(a.minutes_late), 0) AS minutes_late_total,
               COALESCE(MAX(a.minutes_late), 0) AS minutes_late_max
        FROM employees e
        JOIN arrival_compliance a
          ON a.employee_id=e.id AND substr(a.record_date,1,7)=?
        WHERE e.status='Activo'
        GROUP BY e.id
        HAVING COUNT(a.id) > 0
    """, (month,)).fetchall()
    conn.close()
    result = []
    for r in rows:
        total = int(r["total"] or 0)
        cumple = int(r["cumple"] or 0)
        medio = int(r["medio"] or 0)
        no_cumple = int(r["no_cumple"] or 0)
        points = cumple + 0.5 * medio
        pct = round((points / total) * 100.0, 1) if total else 0.0
        avg_late = round(float(r["minutes_late_total"] or 0) / total, 1) if total else 0.0
        result.append({
            "employee_id": r["id"],
            "code": r["code"],
            "employee": r["full_name"],
            "position": r["position"],
            "pay_group": r["pay_group"],
            "total": total,
            "cumple": cumple,
            "medio": medio,
            "no_cumple": no_cumple,
            "points": points,
            "compliance_pct": pct,
            "avg_minutes_late": avg_late,
            "max_minutes_late": int(r["minutes_late_max"] or 0),
        })
    result.sort(key=lambda x: (
        -x["cumple"], -x["compliance_pct"], x["avg_minutes_late"],
        x["employee"].lower()
    ))
    for i, r in enumerate(result, start=1):
        r["rank"] = i
    if limit:
        result = result[:int(limit)]
    return result


def build_summary(month, period, pay_rest, group=GROUP_PLANT):
    """Resumen de nomina por grupo (planta / periodo de prueba)."""
    def date_range_for_period(month, period):
        import calendar
        y, m = (int(x) for x in month.split("-"))
        last = calendar.monthrange(y, m)[1]
        if period == "q1":
            return f"{month}-01", f"{month}-15"
        if period == "q2":
            return f"{month}-16", f"{month}-{last:02d}"
        return f"{month}-01", f"{month}-{last:02d}"

    start, end = date_range_for_period(month, period)
    pv = payroll_values(month)
    min_daily = pv["min_daily_salary"]
    transport_monthly = pv["transport_monthly"]
    transport_daily = pv["transport_daily"]
    health_daily = pv["health_daily"]
    pension_daily = pv["pension_daily"]
    conn = get_conn()
    emp_sql = "SELECT * FROM employees"
    emp_params = []
    emp_clauses = []
    if group in PROBATION_GROUPS:
        if group == GROUP_PROBATION:
            # Incluye a quienes siguen en prueba y a quienes pasaron a planta
            # dentro del periodo: sus días anteriores al pase se pagan como prueba.
            emp_clauses.append(
                "(pay_group=? OR (promotion_date IS NOT NULL "
                "AND promotion_date > ? AND promotion_date <= ?))"
            )
            emp_params += [GROUP_PROBATION, start, end]
        else:
            emp_clauses.append("pay_group=?")
            emp_params.append(group)
    if emp_clauses:
        emp_sql += " WHERE " + " AND ".join(emp_clauses)
    emp_sql += " ORDER BY full_name"
    employees = conn.execute(emp_sql, emp_params).fetchall()
    periods_map = load_employment_periods(conn)
    period_keys = payroll_period_keys(month, period)
    att_rows = conn.execute("SELECT * FROM attendance WHERE work_date BETWEEN ? AND ?",
                            (start, end)).fetchall()
    by_emp = {}
    for a in att_rows:
        by_emp.setdefault(a["employee_id"], []).append(a)
    bonus_rows = conn.execute("""
        SELECT employee_id, COALESCE(SUM(amount),0) AS total FROM bonuses
        WHERE bonus_date BETWEEN ? AND ? GROUP BY employee_id
    """, (start, end)).fetchall()
    bonus_map = {b["employee_id"]: b["total"] for b in bonus_rows}

    numeric_keys = [
        "days_worked", "payable_days", "worked_hours", "rest_days", "vacation_days", "paid_leave_days",
        "incapacity_days", "unpaid_leave_days", "unpaid_leave_hours",
        "unjustified_absence_days", "unjustified_absence_hours", "justified_absence_days",
        "suspension_days", "suspension_blocks", "sanction_extra_days", "other_hours",
        "discounted_hours", "discounted_days", "discount_money", "discount_day",
        "discount_transport", "discount_bonus", "health_discount", "pension_discount",
        "festive_days", "festive_bonus", "contractual_bonus", "manual_bonus",
        "transport_discount", "transport_total", "base_salary", "bonus_total", "net",
        "dias_base", "dias_descontados", "dias_pagados", "loan_discount",
        "dias_programados", "dias_laborados", "dias_no_laborados_pagados",
        "dias_sin_registro", "dias_ausencia", "dominical_extra_dias",
        "descanso_autorizado_days",
        "sanction_weeks", "manual_discount", "hour_discount", "transport_gross",
        "contractual_bonus_gross", "total_devengado", "total_deducciones",
    ]
    totals = {k: 0 for k in numeric_keys}
    totals["discount_days_total"] = 0
    rows = []

    for emp in employees:
        eid = emp["id"]
        periods = employee_periods(emp, periods_map)
        atts = [a for a in by_emp.get(eid, [])
                if is_employed_on(periods, a["work_date"])]
        covered_days, _full_coverage, merged_cov = employment_coverage(periods, start, end)
        if covered_days <= 0:
            continue
        if emp["status"] != "Activo" and not atts:
            continue
        # El grupo de la liquidación manda: una persona promovida aparece en la
        # nómina de prueba (días anteriores al pase) y en la de planta (días
        # posteriores), aunque su ficha actual ya diga "planta".
        grp = group if group in PROBATION_GROUPS else (emp["pay_group"] or group_for_position(emp["position"]))
        promo = emp["promotion_date"]
        period_start_d = date.fromisoformat(start)
        period_end_d = date.fromisoformat(end)
        period_billed_days = 30.0 if period == "all" else 15.0
        plant_days = 0.0
        if grp == GROUP_PLANT:
            eff_start = period_start_d
            if promo:
                eff_start = max(eff_start, date.fromisoformat(str(promo)))
            if eff_start > period_end_d:
                continue
            # Días de planta cubiertos por la vinculación dentro de
            # [eff_start, fin]. Si cubre todo el rango, la quincena o el mes se
            # liquidan a 15/30; si hubo ingreso, retiro, reingreso o pase a
            # planta a mitad del periodo, se paga proporcional a los días.
            plant_cov = []
            for a_d, b_d in merged_cov:
                ca = max(a_d, eff_start)
                cb = min(b_d, period_end_d)
                if ca <= cb:
                    plant_cov.append((ca, cb))
            plant_covered = sum((b_d - a_d).days + 1 for a_d, b_d in plant_cov)
            if plant_covered <= 0:
                continue
            covers_full = bool(
                plant_cov and len(plant_cov) == 1
                and plant_cov[0][0] == eff_start
                and plant_cov[0][1] == period_end_d
            )
            if covers_full and eff_start == period_start_d:
                plant_days = period_billed_days
            else:
                plant_days = min(period_billed_days, float(plant_covered))
            atts = [a for a in atts if a["work_date"] >= eff_start.isoformat()]
            daily = min_daily
            base_daily = min_daily
        else:
            prob_end = period_end_d
            if promo:
                prob_end = min(prob_end, date.fromisoformat(str(promo)) - timedelta(days=1))
            if prob_end < period_start_d:
                continue
            atts = [a for a in atts if a["work_date"] <= prob_end.isoformat()]
            daily = round(probation_employee_daily(emp, start), 2)
            base_daily = daily
        emp_wh = employee_workday(emp)

        days_worked = 0
        payable_days = 0
        worked_hours = 0.0
        rest_days = 0
        vacation_days = 0
        remunerado_days = 0
        incapacity_days = 0
        unpaid_leave_days = 0
        unpaid_leave_hours = 0.0
        unjustified_days = 0
        unjustified_hours = 0.0
        discounted_hours = 0.0
        discounted_days = 0.0
        timed_hours = 0.0
        sanction_dates = []
        festive_days = 0
        festive_amount = 0.0
        descanso_autorizado_days = 0

        for a in atts:
            worked = float(a["worked_hours"] or 0)
            # Los conductores no tienen horas: su inicio de jornada cuenta como dia trabajado,
            # salvo que la fila tenga una novedad de dia completo (permiso, sancion, etc.).
            has_clock_times = bool(a["entry_time"] or a["exit_time"])
            driver_started = a["origin"] == "Inicio de jornada"
            has_times = bool(has_clock_times or driver_started)
            atype = a["absence_type"] or "Ninguna"
            disc_hours = float(a["discounted_hours"] or 0)
            disc_days = float(a["discounted_days"] or 0)
            # Los domingos/festivos trabajados se pagan como adicional (festive_days);
            # no cuentan como dias laborados de la base para que el puente de dias cruce.
            is_festive_work = (atype == "Descanso / Festivo" and (worked > 0 or has_times))
            if (worked > 0 or has_clock_times
                    or (driver_started and atype not in FULL_DAY_ABSENCE_TYPES)) and not is_festive_work:
                days_worked += 1
            worked_hours += worked
            discounted_hours += disc_hours
            discounted_days += disc_days
            if atype in ("Retardo", "Salida anticipada"):
                timed_hours += disc_hours

            if is_festive_work:
                festive_days += 1
                festive_amount += float(a["festive_bonus"] or festive_pay_for(emp, grp, a["work_date"]))
            elif atype in ("Ninguna", "Retardo", "Salida anticipada") and (worked > 0 or has_times):
                wd = date.fromisoformat(a["work_date"]).weekday()
                if grp == GROUP_PROBATION:
                    if wd < 6:  # lunes a sabado
                        payable_days += 1
                else:
                    payable_days += 1
            elif atype == "Descanso autorizado":
                if grp != GROUP_PROBATION or date.fromisoformat(a["work_date"]).weekday() < 6:
                    payable_days += 1
                    descanso_autorizado_days += 1
            elif atype == "Descanso / Festivo":
                rest_days += 1
            elif atype == "Vacaciones":
                # Un festivo dentro de vacaciones se comporta como descanso:
                # no descuenta dias de vacaciones ni genera novedad.
                if holiday_name(a["work_date"], conn):
                    rest_days += 1
                else:
                    vacation_days += 1
            elif atype == NEW_ABSENCE_NAME:
                remunerado_days += 1
            elif atype == "Incapacidad":
                incapacity_days += 1
            elif atype == "Permiso no remunerado":
                # Sin horas de reloj es dia completo, aunque el conductor haya
                # marcado inicio de jornada (la novedad tiene prioridad).
                if worked == 0 and not has_clock_times:
                    unpaid_leave_days += 1
                else:
                    unpaid_leave_hours += disc_hours
            elif atype in SANCTION_TYPES:
                if worked == 0 and not has_clock_times:
                    if atype == "Falta injustificada":
                        unjustified_days += 1
                else:
                    if atype == "Falta injustificada":
                        unjustified_hours += disc_hours
                sanction_dates.append(a["work_date"])

        sanction_dates = sorted(set(sanction_dates))
        sanction_blocks = 0
        sanction_extra_days = 0
        plant_sanction_dates = []
        if grp == GROUP_PLANT:
            # Regla vigente: 1 día completo por cada Falta injustificada o
            # Suspensión + 1 dominical por cada semana (lunes a domingo) con al
            # menos una sanción, cobrado en la quincena del domingo y solo si
            # ese domingo está dentro de la vinculación. Solo aplica a planta.
            sb = plant_sanction_breakdown(conn, emp, start, end, periods)
            plant_sanction_dates = list(sb["period_dates"])
            sanction_blocks = len(sb["weeks"])
            sanction_extra_days = int(sb["extra_days"])
            sanction_dates = plant_sanction_dates
            sanction_total_days = len(plant_sanction_dates) + sanction_extra_days
            unpaid_days = unpaid_leave_days + sanction_total_days
        else:
            sanction_total_days = 0
            unpaid_days = unpaid_leave_days
        minimum_only_days = remunerado_days + vacation_days + incapacity_days
        non_bonus_days = unpaid_days + minimum_only_days
        hourly_rate = (base_daily / emp_wh) if emp_wh else 0.0
        hour_discount = round(timed_hours * hourly_rate, 2)

        # Dias que debia laborar (programados): dias laborables de su jornada (L-V o L-S)
        # dentro de la vinculacion y del grupo, sin domingos ni festivos. Los dias
        # programados que no tienen ningun registro de asistencia se reportan como
        # "dias sin registro" (faltan marcas o novedad).
        dias_programados = 0
        sin_registro_crudo = 0
        att_dates = {a["work_date"] for a in atts}
        cov_start_d = eff_start if grp == GROUP_PLANT else period_start_d
        cov_end_d = period_end_d if grp == GROUP_PLANT else prob_end
        for a_d, b_d in merged_cov:
            ca = max(a_d, cov_start_d)
            cb = min(b_d, cov_end_d)
            if ca > cb:
                continue
            cur_d = ca
            while cur_d <= cb:
                ds = cur_d.isoformat()
                if is_working_day(emp, ds, conn):
                    dias_programados += 1
                    if ds not in att_dates:
                        sin_registro_crudo += 1
                cur_d += timedelta(days=1)

        # Descuentos manuales registrados desde la pestaña "Descuentos".
        # Los préstamos nuevos se calculan desde el módulo de préstamos con las
        # cuotas del periodo. Los descuentos antiguos con motivo "Préstamos"
        # siguen en la tabla discounts (no se migraron a cuotas porque no se
        # conoce el monto total del préstamo) y deben seguir descontándose.
        manual_discount = 0.0
        legacy_loan_discount = 0.0
        for d in conn.execute(
            """SELECT reason, amount FROM discounts
               WHERE employee_id=? AND work_date BETWEEN ? AND ?""",
            (eid, start, end),
        ).fetchall():
            amount = float(d["amount"] or 0)
            if norm_text(d["reason"]) == norm_text(LOAN_REASON):
                legacy_loan_discount += amount
                continue
            manual_discount += amount
        manual_discount = round(manual_discount, 2)
        legacy_loan_discount = round(legacy_loan_discount, 2)
        loan_discount, loan_details = loan_payroll_deduction(conn, eid, period_keys)
        if legacy_loan_discount > 0:
            loan_discount = round(loan_discount + legacy_loan_discount, 2)
            loan_details.append({
                "loan_id": None, "concept": "Préstamo (descuento anterior)",
                "period": period, "number": None, "amount": legacy_loan_discount,
            })

        if grp == GROUP_PLANT:
            billed_days = plant_days
            discount_day = round(unpaid_days * min_daily, 2)
            transport_discount = round(non_bonus_days * transport_daily, 2)
            emp_bonus = emp_bonus_monthly(emp, month)
            bonus_discount = round(non_bonus_days * round(emp_bonus / 30.0, 2), 2)
            discount_money = round(discount_day + transport_discount + bonus_discount + hour_discount + manual_discount, 2)
            base_salary = round(plant_days * min_daily, 2)
            # Auxilio y bono se prorratean por los dias efectivamente facturados
            # como planta (30 dias = mes completo; 15 = quincena). Se guarda el
            # bruto para que el PDF permita verificar: devengos - deducciones = neto.
            transport_gross = round(transport_monthly * (plant_days / 30.0), 2)
            bonus_gross = round(emp_bonus * (plant_days / 30.0), 2)
            transport_total = round(transport_gross - transport_discount, 2)
            contractual_bonus = round(bonus_gross - bonus_discount, 2)
            manual_bonus = round(float(bonus_map.get(eid, 0) or 0), 2)
            # Salud/pension se descuentan sobre todos los dias facturados de la quincena,
            # incluso los no pagados, para que el neto baje exactamente el dia completo.
            ibc_days = plant_days
            health_discount = round(ibc_days * health_daily, 2)
            pension_discount = round(ibc_days * pension_daily, 2)
            total_devengado = round(
                base_salary + transport_gross + bonus_gross + manual_bonus + festive_amount, 2
            )
            total_deducciones = round(
                discount_day + transport_discount + bonus_discount + health_discount
                + pension_discount + hour_discount + manual_discount + loan_discount, 2
            )
            net = round(total_devengado - total_deducciones, 2)
            dias_base = round(plant_days, 2)
            dias_descontados = round(unpaid_days, 2)
            dias_pagados = round(max(0.0, plant_days - unpaid_days), 2)
            payable_days = dias_pagados
            dias_ausencia = round(unpaid_leave_days + len(plant_sanction_dates), 2)
            dominical_extra_dias = int(sanction_extra_days)
            capacidad = max(0.0, plant_days - days_worked - dias_ausencia)
            dias_sin_registro = round(min(float(sin_registro_crudo), capacidad), 2)
            dias_no_laborados_pagados = round(
                max(0.0, plant_days - days_worked - dias_ausencia - dias_sin_registro), 2
            )
        else:
            billed_days = float(payable_days)
            discount_day = 0.0
            transport_discount = 0.0
            bonus_discount = 0.0
            discount_money = round(hour_discount + manual_discount, 2)
            base_salary = round(payable_days * daily, 2)
            transport_gross = 0.0
            bonus_gross = 0.0
            transport_total = 0.0
            contractual_bonus = 0.0
            manual_bonus = round(float(bonus_map.get(eid, 0) or 0), 2)
            health_discount = 0.0
            pension_discount = 0.0
            total_devengado = round(base_salary + manual_bonus + festive_amount, 2)
            total_deducciones = round(hour_discount + manual_discount + loan_discount, 2)
            net = round(total_devengado - total_deducciones, 2)
            dias_base = round(float(payable_days), 2)
            dias_descontados = 0.0
            dias_pagados = round(float(payable_days), 2)
            dias_ausencia = 0.0
            dominical_extra_dias = 0
            dias_sin_registro = round(float(sin_registro_crudo), 2)
            dias_no_laborados_pagados = round(
                max(0.0, float(dias_base) - float(days_worked)), 2
            )

        dias_laborados = days_worked
        bonus_total = round(contractual_bonus + manual_bonus, 2)
        suspension_days = (len(plant_sanction_dates) + sanction_extra_days) if grp == GROUP_PLANT else 0
        other_hours = max(0.0, discounted_hours - unpaid_leave_hours - unjustified_hours)

        row = {
            "n": None, "employee_id": eid, "code": emp["code"],
            "employee": emp["full_name"], "status": emp["status"],
            "group": grp, "pay_group": grp, "position": emp["position"],
            "days_worked": days_worked, "payable_days": payable_days,
            "dias_base": dias_base, "dias_descontados": dias_descontados,
            "dias_pagados": dias_pagados, "loan_discount": loan_discount,
            "dias_programados": round(float(dias_programados), 2),
            "dias_laborados": round(float(dias_laborados), 2),
            "dias_no_laborados_pagados": dias_no_laborados_pagados,
            "dias_sin_registro": dias_sin_registro,
            "dias_ausencia": dias_ausencia,
            "dominical_extra_dias": round(float(dominical_extra_dias), 2),
            "descanso_autorizado_days": round(float(descanso_autorizado_days), 2),
            "loan_details": loan_details, "sanction_weeks": sanction_blocks,
            "worked_hours": round(worked_hours, 2),
            "rest_days": rest_days, "vacation_days": vacation_days,
            "paid_leave_days": remunerado_days, "incapacity_days": incapacity_days,
            "unpaid_leave_days": unpaid_leave_days,
            "unpaid_leave_hours": round(unpaid_leave_hours, 2),
            "unjustified_absence_days": unjustified_days,
            "unjustified_absence_hours": round(unjustified_hours, 2),
            "justified_absence_days": 0,
            "suspension_days": suspension_days, "suspension_blocks": sanction_blocks,
            "sanction_extra_days": sanction_extra_days,
            "other_hours": round(other_hours, 2),
            "discounted_hours": round(discounted_hours, 2),
            "discounted_days": round(discounted_days + sanction_extra_days +
                                     minimum_only_days + unpaid_leave_days, 2),
            "hourly_rate": round(base_daily / emp_wh if emp_wh else 0, 2),
            "discount_money": discount_money, "discount_day": discount_day,
            "discount_transport": transport_discount, "discount_bonus": bonus_discount,
            "health_discount": health_discount, "pension_discount": pension_discount,
            "festive_days": festive_days, "festive_bonus": round(festive_amount, 2),
            "contractual_bonus": contractual_bonus, "manual_bonus": manual_bonus,
            "bonus_total": bonus_total, "transport_discount": transport_discount,
            "transport_total": transport_total, "transport_gross": transport_gross,
            "contractual_bonus_gross": bonus_gross,
            "base_salary": base_salary, "net": net,
            "hour_discount": hour_discount, "manual_discount": manual_discount,
            "total_devengado": total_devengado, "total_deducciones": total_deducciones,
            "daily_salary": daily,
            "eps": emp["eps"], "pension_fund": emp["pension_fund"],
        }
        rows.append(row)
        for k in numeric_keys:
            totals[k] += row.get(k, 0)
        totals["discount_days_total"] += unpaid_days + minimum_only_days

    for i, r in enumerate(rows, start=1):
        r["n"] = i
    for k in totals:
        if isinstance(totals[k], float):
            totals[k] = round(totals[k], 2)

    conn.close()
    return {
        "month": month, "period": period, "group": group,
        "start": start, "end": end, "pay_rest_day": pay_rest,
        "rules": {
            "min_daily_salary": min_daily,
            "transport_daily": transport_daily,
            "bonus_daily": pv["bonus_daily"],
            "plant_daily_total": pv["plant_daily_total"],
            "health_daily": health_daily,
            "pension_daily": pension_daily,
            "festive_bonus_plant": pv["festive_bonus_plant"],
            "probation_aux_daily": pv["probation_aux_daily"],
            "probation_driver_daily": pv["probation_driver_daily"],
            "payroll_values_year": pv["source_year"],
            "default_entry_time": DEFAULT_ENTRY_TIME,
            "incapacity_rate": round(INCAPACITY_RATE, 4),
            "remunerado": "Se paga solo el minimo; descuento $26.636,50/dia (auxilio + bono).",
            "vacaciones": "Minimo $58.363,50/dia, sin auxilio ni bono.",
            "incapacidad": "2/3 del salario con piso minimo, sin auxilio ni bono.",
            "sancion": "Solo planta: 1 día completo por cada Falta injustificada o Suspensión + 1 dominical por semana (lunes a domingo) con al menos una sanción, máximo 1 por semana. El dominical se cobra en la quincena donde cae el domingo y solo si el domingo está dentro de la vinculación.",
            "bono": "No prestacional: no suma para IBC, salud ni pension.",
            "dias": "Días laborados = días con trabajo registrado (sin domingos/festivos trabajados, que se pagan como adicional). Días programados = días laborables de su jornada (L-V o L-S) sin domingos ni festivos dentro de la vinculación. Días base = días de la quincena dentro de la vinculación (15 o prorrateado). Puente: Días base = Días laborados + Días no laborados pagados + Días de ausencia + Días sin registro. Días descontados = Días de ausencia (permiso no remunerado + faltas/suspensiones) + dominicales semanales. Días a pagar = Días base - Días descontados.",
        },
        "rows": rows, "totals": totals,
    }


def build_novelties(month, period, include_none=False, employee_id=None):
    """Detalle y resumen de novedades de una quincena o del mes completo."""
    start, end = period_bounds(month, period)
    conn = get_conn()
    req_rows = conn.execute(
        "SELECT name, COALESCE(requires_document,0) AS needs FROM absence_types"
    ).fetchall()
    requires = {r["name"]: bool(r["needs"]) for r in req_rows}
    if not requires:
        requires = {name: True for name in DOCUMENT_REQUIRED_TYPES}
    att_sql = """SELECT a.*, e.full_name, e.code, e.position, e.status, e.pay_group,
        e.daily_salary, e.workday_hours, e.promotion_date, e.promotion_from_daily, e.bonus_monthly
        FROM attendance a JOIN employees e ON e.id=a.employee_id
        WHERE a.work_date BETWEEN ? AND ?"""
    att_params = [start, end]
    emp_sql = ("SELECT id, code, full_name, position, status, pay_group, daily_salary, "
               "workday_hours, promotion_date, promotion_from_daily, bonus_monthly, "
               "termination_date, termination_reason FROM employees")
    emp_params = []
    if employee_id:
        att_sql += " AND a.employee_id=?"
        att_params.append(employee_id)
        emp_sql += " WHERE id=?"
        emp_params.append(employee_id)
    att_rows = conn.execute(att_sql + " ORDER BY a.work_date, e.full_name", att_params).fetchall()
    emp_rows = conn.execute(emp_sql + " ORDER BY full_name", emp_params).fetchall()
    holiday_rows = conn.execute(
        "SELECT holiday_date FROM holidays WHERE holiday_date BETWEEN ? AND ?",
        (start, end),
    ).fetchall()
    holiday_set = {r["holiday_date"] for r in holiday_rows}
    editor_info = fetch_editor_info(conn, att_rows)
    periods_map = load_employment_periods(conn)
    emp_full_map = {r["id"]: r for r in conn.execute("SELECT * FROM employees").fetchall()}
    emp_periods_map = {
        eid_: employee_periods(emp_row, periods_map)
        for eid_, emp_row in emp_full_map.items()
    }

    def blank_stats(e):
        return {
            "employee_id": e["id"], "code": e["code"], "full_name": e["full_name"],
            "position": e["position"], "status": e["status"],
            "pay_group": e["pay_group"] or group_for_position(e["position"]),
            "novelties": 0, "with_document": 0, "missing_document": 0, "discount_money": 0.0,
            "discounted_hours": 0.0, "discounted_days": 0.0,
            "counts": {}, "sanction_dates": [],
        }

    emp_stats = {e["id"]: blank_stats(e) for e in emp_rows}
    details = []
    by_type = {}
    totals = {
        "novelty_records": 0, "with_document": 0, "missing_document": 0,
        "discount_money": 0.0, "discounted_hours": 0.0, "discounted_days": 0.0,
        "suspension_extra_days": 0, "suspension_days_total": 0, "sanction_money": 0.0,
    }

    def novelty_discount_money(a, grp):
        atype = a["absence_type"] or "Ninguna"
        disc_hours = float(a["discounted_hours"] or 0)
        disc_days = float(a["discounted_days"] or 0)
        daily = round(employee_hourly_daily(a, a["work_date"]), 2)
        wh = employee_workday(a)
        # Los conductores no tienen horas: su inicio de jornada cuenta como asistencia
        # solo si no hay una novedad de dia completo; estas se descuentan completas.
        no_time = (float(a["worked_hours"] or 0) == 0
                   and not (a["entry_time"] or a["exit_time"]))
        pkg = employee_daily_package(a, a["work_date"])
        pv = payroll_values(a["work_date"])
        hourly = daily / wh if wh else 0.0
        if atype in SANCTION_TYPES:
            if grp != GROUP_PLANT:
                return 0.0
            if not no_time:
                return round(disc_hours * hourly + disc_days * pkg, 2)
            return round(pkg, 2)
        if atype == "Permiso no remunerado":
            return round(pkg, 2) if no_time else round(disc_hours * hourly, 2)
        if atype == NEW_ABSENCE_NAME or atype in MINIMUM_ONLY_TYPES:
            if grp == GROUP_PROBATION:
                return 0.0
            day_disc = max(disc_days, 1.0 if no_time else 0.0)
            bonus_daily = round(emp_bonus_monthly(a, a["work_date"]) / 30.0, 2)
            return round(day_disc * (pv["transport_daily"] + bonus_daily), 2)
        if atype in ("Retardo", "Salida anticipada"):
            return round(disc_hours * hourly, 2)
        return round(float(a["discounted_amount"] or 0), 2)

    for a in att_rows:
        atype = a["absence_type"] or "Ninguna"
        # Solo cuentan registros ocurridos dentro de una vinculación laboral
        # (excluye datos posteriores al retiro o anteriores al reingreso).
        if not is_employed_on(emp_periods_map.get(a["employee_id"]) or [], a["work_date"]):
            continue
        # Festivo dentro de vacaciones: se comporta como descanso y no es novedad.
        if atype == "Vacaciones" and a["work_date"] in holiday_set:
            continue
        is_novelty = atype != "Ninguna"
        if not is_novelty and not include_none:
            continue
        grp = group_for_employee_on_date(a, a["work_date"])
        path = a["attachment_path"] or ""
        has_doc = bool(path.strip())
        needs_doc = is_novelty and requires.get(atype, False)
        if not is_novelty:
            status, status_key = "Sin novedad", "neutral"
        elif needs_doc and not has_doc:
            status, status_key = "Falta anexo", "inactive"
        elif needs_doc and has_doc:
            status, status_key = "Con anexo", "active"
        else:
            status, status_key = "Registrado", "gold"
        disc_money = novelty_discount_money(a, grp) if is_novelty else 0.0
        ed = editor_info.get(a["id"]) or {}
        details.append({
            "id": a["id"], "employee_id": a["employee_id"], "date": a["work_date"],
            "updated_by_name": ed.get("updated_by_name", ""),
            "edited_at": ed.get("edited_at", ""),
            "full_name": a["full_name"], "code": a["code"], "position": a["position"],
            "pay_group": grp,
            "festive_bonus": a["festive_bonus"],
            "employment_status": a["status"], "type": atype, "origin": a["origin"] or "",
            "entry": a["entry_time"],
            "exit": a["exit_time"], "scheduled_entry": a["scheduled_entry"],
            "meal_hours": a["meal_hours"], "worked_hours": a["worked_hours"],
            "discounted_hours": a["discounted_hours"], "discounted_days": a["discounted_days"],
            "discount_money": disc_money, "attachment_path": path,
            "attachment_name": os.path.basename(path.replace("\\", "/")) if path else "",
            "has_document": has_doc, "requires_document": needs_doc,
            "status": status, "status_key": status_key, "observation": a["observation"] or "",
        })
        if not is_novelty:
            continue
        by_type[atype] = by_type.get(atype, 0) + 1
        totals["novelty_records"] += 1
        totals["discount_money"] += disc_money
        totals["discounted_hours"] += float(a["discounted_hours"] or 0)
        totals["discounted_days"] += float(a["discounted_days"] or 0)
        if has_doc:
            totals["with_document"] += 1
        if needs_doc and not has_doc:
            totals["missing_document"] += 1
        s = emp_stats.setdefault(a["employee_id"], {
            "employee_id": a["employee_id"], "code": a["code"],
            "full_name": a["full_name"], "position": a["position"],
            "status": a["status"], "pay_group": grp,
            "novelties": 0, "with_document": 0,
            "missing_document": 0, "discount_money": 0.0,
            "discounted_hours": 0.0, "discounted_days": 0.0,
            "counts": {}, "sanction_dates": [],
        })
        s["novelties"] += 1
        s["counts"][atype] = s["counts"].get(atype, 0) + 1
        s["with_document"] += 1 if has_doc else 0
        s["missing_document"] += 1 if needs_doc and not has_doc else 0
        s["discount_money"] += disc_money
        s["discounted_hours"] += float(a["discounted_hours"] or 0)
        s["discounted_days"] += float(a["discounted_days"] or 0)
        if atype in SANCTION_TYPES and a["work_date"]:
            s["sanction_dates"].append(a["work_date"])

    # Renuncias y bajas: se muestran como novedad en la quincena de la fecha de
    # retiro de cada vinculación cerrada. El historial permite que un empleado
    # reincorporado conserve sus bajas anteriores sin duplicarse.
    for eid_e, e_full in emp_full_map.items():
        for p in emp_periods_map.get(eid_e) or []:
            tdate = p.get("end_date")
            if not tdate or tdate < start or tdate > end:
                continue
            if employee_id and eid_e != employee_id:
                continue
            reason = (p.get("end_reason") or e_full["termination_reason"] or "Baja").strip()
            low = reason.lower()
            ttype = "Renuncia" if ("renuncia" in low or "retiro" in low or "voluntari" in low) else "Baja"
            grp = group_for_employee_on_date(e_full, tdate)
            details.append({
                "id": None, "employee_id": eid_e, "date": tdate,
                "updated_by_name": "", "edited_at": "",
                "full_name": e_full["full_name"], "code": e_full["code"],
                "position": e_full["position"],
                "pay_group": grp, "festive_bonus": 0.0,
                "employment_status": e_full["status"], "type": ttype,
                "entry": None, "exit": None, "scheduled_entry": None,
                "meal_hours": None, "worked_hours": None,
                "discounted_hours": 0.0, "discounted_days": 0.0,
                "discount_money": 0.0, "attachment_path": "",
                "attachment_name": "", "has_document": False, "requires_document": False,
                "status": "Registrado", "status_key": "gold",
                "observation": f"Motivo: {reason}",
            })
            by_type[ttype] = by_type.get(ttype, 0) + 1
            totals["novelty_records"] += 1
            s = emp_stats.setdefault(eid_e, {
                "employee_id": eid_e, "code": e_full["code"],
                "full_name": e_full["full_name"], "position": e_full["position"],
                "status": e_full["status"], "pay_group": grp,
                "novelties": 0, "with_document": 0,
                "missing_document": 0, "discount_money": 0.0,
                "discounted_hours": 0.0, "discounted_days": 0.0,
                "counts": {}, "sanction_dates": [],
            })
            s["novelties"] += 1
            s["counts"][ttype] = s["counts"].get(ttype, 0) + 1

    details.sort(key=lambda r: (r.get("date") or "", r.get("full_name") or "", r.get("type") or ""))

    by_employee = []
    listed_ids = set()
    all_emp_rows = []
    for e in emp_rows:
        all_emp_rows.append(e)
        listed_ids.add(e["id"])
    for eid_e in emp_stats:
        if eid_e in listed_ids:
            continue
        full = emp_full_map.get(eid_e)
        if full and (not employee_id or eid_e == employee_id):
            all_emp_rows.append(full)
            listed_ids.add(eid_e)
    for e in all_emp_rows:
        s = emp_stats.get(e["id"])
        covered_days, _full_cov, _merged = employment_coverage(
            emp_periods_map.get(e["id"]) or [], start, end
        )
        if not s:
            if e["status"] != "Activo" or covered_days <= 0:
                continue
            s = blank_stats(e)
            s["pay_group"] = group_for_employee_on_date(e, end)
        elif s["novelties"] == 0 and (e["status"] != "Activo" or covered_days <= 0):
            continue
        s.pop("sanction_dates", None)
        emp_full = emp_full_map.get(e["id"]) or e
        periods = emp_periods_map.get(e["id"]) or []
        # Sanciones y dominical semanal: solo planta, con la misma regla de la
        # nómina (1 dominical por semana con al menos una sanción, cobrado en la
        # quincena del domingo si el domingo está dentro de la vinculación).
        sb = plant_sanction_breakdown(conn, emp_full, start, end, periods)
        dates = list(sb["period_dates"])
        extra = int(sb["extra_days"])
        s["sanction_dates"] = dates
        s["sanction_days_registered"] = len(dates)
        s["suspension_days_registered"] = len(dates)
        s["sanction_extra_days"] = extra
        s["suspension_extra_days"] = extra
        s["sanction_weeks"] = len(sb["weeks"])
        s["sanction_money"] = round(float(sb["sanction_money"]), 2)
        s["suspension_days_total"] = len(dates) + extra
        s["validation"] = ("Falta anexo" if s["missing_document"] else
                           "Con novedades" if s["novelties"] else "Sin novedad")
        s["discounted_hours"] = round(float(s.get("discounted_hours") or 0), 2)
        s["discounted_days"] = round(float(s.get("discounted_days") or 0), 2)
        by_employee.append(s)
        totals["suspension_extra_days"] += extra

    by_employee.sort(key=lambda x: (x.get("full_name") or ""))
    totals["suspension_days_total"] = sum(x["suspension_days_total"] for x in by_employee)
    totals["sanction_money"] = round(sum(x["sanction_money"] for x in by_employee), 2)
    for k in list(totals):
        if isinstance(totals[k], float):
            totals[k] = round(totals[k], 2)
    conn.close()

    return {
        "month": month, "period": period, "start": start, "end": end,
        "employee_id": employee_id, "include_none": include_none,
        "requires_document": sorted(DOCUMENT_REQUIRED_TYPES),
        "by_type": by_type, "by_employee": by_employee, "details": details,
        "totals": totals,
    }


def load_png_rgb(path):
    """Decodifica un PNG de 8 bits (RGB o RGBA, sin entrelazado) usando solo la libreria estandar."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    idat = b""
    w = h = bitdepth = colortype = interlace = None
    while pos + 8 <= len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            w, h, bitdepth, colortype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk)
        elif typ == b"IDAT":
            idat += chunk
        elif typ == b"IEND":
            break
        pos += 12 + ln
    if not w or not h or bitdepth != 8 or colortype not in (2, 6) or interlace != 0:
        return None
    ch = 3 if colortype == 2 else 4
    try:
        raw = zlib.decompress(idat)
    except zlib.error:
        return None
    stride = w * ch
    out = bytearray(stride * h)
    prev = bytearray(stride)
    i = 0
    for row in range(h):
        f = raw[i]
        i += 1
        line = bytearray(raw[i:i + stride])
        i += stride
        if f == 1:
            for x in range(ch, stride):
                line[x] = (line[x] + line[x - ch]) & 255
        elif f == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 255
        elif f == 3:
            for x in range(stride):
                a = line[x - ch] if x >= ch else 0
                line[x] = (line[x] + ((a + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(stride):
                a = line[x - ch] if x >= ch else 0
                b = prev[x]
                c = prev[x - ch] if x >= ch else 0
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[x] = (line[x] + pr) & 255
        out[row * stride:(row + 1) * stride] = line
        prev = line
    rgb = bytearray(w * h * 3)
    alpha = bytearray([255]) * (w * h)
    if ch == 3:
        rgb[:] = out
    else:
        for p in range(w * h):
            rgb[p * 3:p * 3 + 3] = out[p * 4:p * 4 + 3]
            alpha[p] = out[p * 4 + 3]
    return w, h, bytes(rgb), bytes(alpha)


def pdf_wrap_two_lines(value, max_chars=25, max_lines=2):
    """Ajusta un texto a maximo dos lineas para las columnas angostas del PDF."""
    text = " ".join(str(value or "").split())
    if not text:
        return ["-"]
    words = text.split()
    lines = []
    i = 0
    while i < len(words) and len(lines) < max_lines:
        cur = words[i]
        i += 1
        while i < len(words) and len(cur) + 1 + len(words[i]) <= max_chars:
            cur += " " + words[i]
            i += 1
        lines.append(cur)
    if i < len(words):
        last = lines[-1]
        if len(last) > max_chars - 3:
            last = last[:max_chars - 3].rstrip()
        lines[-1] = last + "..."
    else:
        lines = [ln if len(ln) <= max_chars else ln[:max_chars - 3].rstrip() + "..." for ln in lines]
    return lines


def build_pdf_report(data):
    W, H = 842, 595
    margin = 40
    logo = None
    try:
        logo = load_png_rgb(os.path.join(STATIC_DIR, "logo.png"))
    except Exception:
        logo = None
    pages = []
    current = []
    y = [H - margin]

    def sanitize(s):
        s = str(s)
        s = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        try:
            s.encode("latin-1")
        except UnicodeEncodeError:
            s = s.encode("latin-1", "replace").decode("latin-1")
        return s

    def new_page():
        nonlocal current
        if current:
            pages.append(current)
        current = []
        y[0] = H - margin

    def text(x, yy, s, size=8, bold=False):
        font = "/F2" if bold else "/F1"
        current.append(f"BT {font} {size} Tf {x} {yy} Td ({sanitize(s)}) Tj ET")

    def hline(x1, yy, x2):
        current.append(f"0.23 0.01 0.06 RG {x1} {yy} m {x2} {yy} l S")

    def need(n):
        if y[0] - n < margin:
            new_page()

    def money(v):
        return f"{float(v or 0):,.2f}"

    def num(v):
        return f"{float(v or 0):,.2f}"

    group = data.get("group", GROUP_PLANT)
    subtitle = ("Nomina - Personal de planta" if group == GROUP_PLANT
                else "Nomina - Periodo de prueba")
    title_x = margin + (46 if logo else 0)
    text(title_x, H - margin - 6, "HUEVOS EL GRANJERO", 16, True)
    text(title_x, H - margin - 24, subtitle, 11, True)
    y[0] = H - margin - 58
    text(margin, y[0],
         f"Periodo: {data['start']} a {data['end']} | Mes: {data['month']} | Periodo: {data['period']}",
         8.5, True)
    y[0] -= 13
    text(margin, y[0],
         "Devengos = Sueldo + Auxilio + Bono contractual + Bono adicional + Festivo. "
         "Deducciones = Desc. dia + Desc. auxilio + Desc. bono + Salud + Pension + Retardos + Otros + Prestamos.",
         6.8)
    y[0] -= 10
    text(margin, y[0],
         "Neto = Devengos - Deducciones.  Dias a pagar = Dias base - Dias descontados.  "
         "D.Lab = dias laborados (sin domingos/festivos trabajados; ver anexo de dias).  "
         "Sancion solo planta: 1 dia por falta/suspension + 1 dominical por semana.",
         6.8)
    y[0] -= 16

    cols = [
        ("Empleado", 78, "employee"),
        ("D.Lab", 24, "days_worked"),
        ("D.Base", 26, "dias_base"),
        ("D.Desc", 26, "dias_descontados"),
        ("D.Pagar", 28, "dias_pagados"),
        ("Sueldo", 43, "base_salary"),
        ("Auxilio", 43, "transport_gross"),
        ("Bono", 44, "contractual_bonus_gross"),
        ("Bono Ad.", 42, "manual_bonus"),
        ("Festivo", 42, "festive_bonus"),
        ("Desc.Dia", 42, "discount_day"),
        ("Desc.Aux", 40, "discount_transport"),
        ("Desc.Bono", 40, "discount_bonus"),
        ("Salud", 40, "health_discount"),
        ("Pension", 40, "pension_discount"),
        ("Retardos", 40, "hour_discount"),
        ("Otros", 40, "manual_discount"),
        ("Prestamo", 40, "loan_discount"),
        ("Neto", 44, "net"),
    ]
    total_w = sum(w for _, w, _ in cols)

    def draw_header():
        x = margin
        for name, w, _ in cols:
            text(x + 1.5, y[0], name, 5.4, True)
            x += w
        hline(margin, y[0] - 4, margin + total_w)
        y[0] -= 14

    draw_header()
    for r in data["rows"]:
        if y[0] - 20 < margin + 26:
            new_page()
            y[0] -= 4
            draw_header()
        emp_lines = pdf_wrap_two_lines(r.get("employee") or "-", 19, 2)
        row_h = 18 if len(emp_lines) > 1 else 12
        y0 = y[0]
        x = margin
        for name, w, key in cols:
            if key == "employee":
                text(x + 1.5, y0, emp_lines[0], 5.8, True)
                if len(emp_lines) > 1:
                    text(x + 1.5, y0 - 7, emp_lines[1], 5.8, True)
            elif key in ("days_worked", "dias_base", "dias_descontados", "dias_pagados"):
                val = r.get(key, 0)
                if isinstance(val, float):
                    txt = f"{val:g}"
                else:
                    txt = str(val)
                text(x + 1.5, y0, txt, 6.2)
            else:
                text(x + 1.5, y0, money(r.get(key)), 6.2)
            x += w
        y[0] -= row_h

    need(36)
    y[0] -= 2
    hline(margin, y[0] + 9, margin + total_w)
    x = margin
    t = data["totals"]
    for name, w, key in cols:
        if key == "employee":
            val = "TOTALES"
        elif key in ("days_worked", "dias_base", "dias_descontados", "dias_pagados"):
            val = f"{float(t.get(key, 0) or 0):,.2f}"
        else:
            val = money(t.get(key))
        text(x + 1.5, y[0], val, 6.0, True)
        x += w
    y[0] -= 16
    text(margin, y[0], "Detalle completo en el archivo Excel adjunto (nomina_*.xlsx).", 7.5)
    y[0] -= 14
    text(margin, y[0],
         "Dias: Laborados = dias con trabajo en la quincena. Base = dias de la quincena dentro de la vinculacion "
         "(15 o prorrateado). Descont. = ausencias + dominical semanal. A pagar = Base - Descont.",
         7.2, True)
    y[0] -= 10
    text(margin, y[0],
         "El anexo de la pagina siguiente reconcilia: Base = Laborados + No laborados pagados + Ausencias + Sin registro.",
         7.2)

    # ---- Anexo: reconciliacion de dias (debia laborar vs. laboro) ----
    new_page()
    text(margin, y[0], "HUEVOS EL GRANJERO", 12, True)
    y[0] -= 15
    text(margin, y[0], "Anexo de dias: debia laborar vs. laborados", 10, True)
    y[0] -= 12
    text(margin, y[0],
         "Dias base = Dias laborados + Dias no laborados pagados + Ausencias + Dias sin registro.   "
         "Dias descontados = Ausencias + Dominical semanal.   Dias a pagar = Dias base - Dias descontados.",
         6.5)
    y[0] -= 8.5
    text(margin, y[0],
         "Debia laborar = dias laborables de su jornada (L-V o L-S) sin domingos ni festivos dentro de la vinculacion. "
         "Laborados = dias con trabajo (sin domingos/festivos trabajados, que se pagan como Festivo).",
         6.5)
    y[0] -= 8.5
    text(margin, y[0],
         "No lab. pag. = descanso, descanso autorizado, vacaciones, remunerado, incapacidad y dias no programados.  "
         "Ausencias = permiso no remunerado + falta injustificada/suspension (sin el dominical semanal).",
         6.5)
    y[0] -= 8.5
    text(margin, y[0],
         "Sin registro = dias laborables programados sin marca ni novedad (revisar antes de cerrar la quincena). "
         "Fest. trab. = domingos/festivos trabajados (pago adicional, no cuentan en los dias base).",
         6.5)
    y[0] -= 15

    day_cols = [
        ("Empleado", 132, "employee"),
        ("Debia lab.", 54, "dias_programados"),
        ("Laborados", 54, "days_worked"),
        ("No lab. pag.", 56, "dias_no_laborados_pagados"),
        ("Sin registro", 54, "dias_sin_registro"),
        ("Ausencias", 52, "dias_ausencia"),
        ("Dominical sem.", 56, "dominical_extra_dias"),
        ("Dias base", 50, "dias_base"),
        ("Dias desc.", 52, "dias_descontados"),
        ("Dias pagar", 52, "dias_pagados"),
        ("Fest. trab.", 50, "festive_days"),
    ]
    day_total_w = sum(w for _, w, _ in day_cols)

    def draw_day_cols(yy, bold=False, size=6.2):
        xx = margin
        for label, w, _ in day_cols:
            text(xx + 1.5, yy, label, 5.6 if not bold else 5.8, True)
            xx += w

    def day_txt(v):
        if v is None:
            return "0"
        try:
            f = float(v)
        except (TypeError, ValueError):
            return str(v)
        return f"{f:g}" if abs(f - round(f)) > 0.004 else str(int(round(f)))

    draw_day_cols(y[0])
    hline(margin, y[0] - 4, margin + day_total_w)
    y[0] -= 13
    for r in data["rows"]:
        if y[0] - 16 < margin + 20:
            new_page()
            y[0] -= 2
            draw_day_cols(y[0])
            hline(margin, y[0] - 4, margin + day_total_w)
            y[0] -= 13
        emp_lines = pdf_wrap_two_lines(r.get("employee") or "-", 34, 2)
        row_h = 16 if len(emp_lines) > 1 else 11
        y0 = y[0]
        x = margin
        for label, w, key in day_cols:
            if key == "employee":
                text(x + 1.5, y0, emp_lines[0], 6.0, True)
                if len(emp_lines) > 1:
                    text(x + 1.5, y0 - 7, emp_lines[1], 6.0, True)
            else:
                text(x + 1.5, y0, day_txt(r.get(key)), 6.2)
            x += w
        y[0] -= row_h

    if y[0] - 20 < margin + 16:
        new_page()
        draw_day_cols(y[0])
        hline(margin, y[0] - 4, margin + day_total_w)
        y[0] -= 13
    y[0] -= 2
    hline(margin, y[0] + 8, margin + day_total_w)
    x = margin
    for label, w, key in day_cols:
        if key == "employee":
            val = "TOTALES"
        else:
            val = f"{float(t.get(key, 0) or 0):,.2f}"
        text(x + 1.5, y[0], val, 5.9, True)
        x += w
    y[0] -= 14
    text(margin, y[0],
         "Nota: si 'Sin registro' es mayor que cero, hay dias laborables programados sin marca ni novedad; "
         "corrijalos en Asistencia o Novedades antes de cerrar la quincena.", 6.6)

    if current:
        pages.append(current)

    obj_num = 1
    catalog_num = obj_num; obj_num += 1
    pages_num = obj_num; obj_num += 1
    font1_num = obj_num; obj_num += 1
    font2_num = obj_num; obj_num += 1
    page_nums = []
    content_nums = []
    for pg in pages:
        content_nums.append(obj_num); obj_num += 1
        page_nums.append(obj_num); obj_num += 1

    objs = {}
    objs[catalog_num] = f"<< /Type /Catalog /Pages {pages_num} 0 R >>"
    kids = " ".join(f"{p} 0 R" for p in page_nums)
    objs[pages_num] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_nums)} >>"
    objs[font1_num] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    objs[font2_num] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"

    xobj = ""
    if logo:
        lw, lh, lrgb, lalpha = logo
        img_num = obj_num; obj_num += 1
        smask_num = obj_num; obj_num += 1
        rgbz = zlib.compress(lrgb, 9)
        az = zlib.compress(lalpha, 9)
        objs[img_num] = ((f"<< /Type /XObject /Subtype /Image /Width {lw} /Height {lh} "
                          f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode "
                          f"/SMask {smask_num} 0 R /Length {len(rgbz)} >>\nstream\n").encode("latin-1")
                         + rgbz + b"\nendstream")
        objs[smask_num] = ((f"<< /Type /XObject /Subtype /Image /Width {lw} /Height {lh} "
                            f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode "
                            f"/Length {len(az)} >>\nstream\n").encode("latin-1")
                           + az + b"\nendstream")
        xobj = f"/XObject << /Logo {img_num} 0 R >> "
        if pages:
            pages[0].insert(0, f"q 32 0 0 52 {margin} {H - margin - 52} cm /Logo Do Q")

    for idx, pg in enumerate(pages):
        pg.append(f"BT /F1 7 Tf {margin} 20 Td (Huevos El Granjero - Documento interno) Tj ET")
        pg.append(f"BT /F1 7 Tf {W - margin - 70} 20 Td (Pagina {idx + 1} de {len(pages)}) Tj ET")
        content = "\n".join(pg)
        cn = content_nums[idx]
        pn = page_nums[idx]
        content_bytes = content.encode("latin-1", "replace")
        objs[cn] = f"<< /Length {len(content_bytes)} >>\nstream\n{content}\nendstream"
        objs[pn] = (f"<< /Type /Page /Parent {pages_num} 0 R /MediaBox [0 0 {W} {H}] "
                    f"/Resources << /Font << /F1 {font1_num} 0 R /F2 {font2_num} 0 R >> {xobj}>> "
                    f"/Contents {cn} 0 R >>")

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0] * obj_num
    for i in range(1, obj_num):
        offsets[i] = out.tell()
        out.write(f"{i} 0 obj\n".encode("latin-1"))
        value = objs[i]
        if isinstance(value, bytes):
            out.write(value)
        else:
            out.write(value.encode("latin-1", "replace"))
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {obj_num}\n".encode("latin-1"))
    out.write(b"0000000000 65535 f \n")
    for i in range(1, obj_num):
        out.write(f"{offsets[i]:010d} 00000 n \n".encode("latin-1"))
    out.write(f"trailer\n<< /Size {obj_num} /Root {catalog_num} 0 R >>\n".encode("latin-1"))
    out.write(f"startxref\n{xref_pos}\n".encode("latin-1"))
    out.write(b"%%EOF\n")
    return out.getvalue()


def build_loan_pdf(loan):
    """Formato de préstamo en PDF (INVERSIONES AVICOLA EL GRANJERO SAS).

    Incluye condiciones del préstamo, plan de cuotas, pagos/abonos realizados
    y espacios de firma. Se usa en la descarga individual y en el ZIP de nómina.
    """
    W, H = 595, 842
    margin = 42
    pages = []
    current = []
    y = [H - margin]

    def sanitize(s):
        s = str(s)
        s = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        try:
            s.encode("latin-1")
        except UnicodeEncodeError:
            s = s.encode("latin-1", "replace").decode("latin-1")
        return s

    def new_page():
        nonlocal current
        if current:
            pages.append(current)
        current = []
        y[0] = H - margin

    def need(n):
        if y[0] - n < 46:
            new_page()

    def text(x, yy, s, size=9, bold=False):
        font = "/F2" if bold else "/F1"
        current.append(f"BT {font} {size} Tf {x} {yy} Td ({sanitize(s)}) Tj ET")

    def hline(x1, yy, x2, width=0.8):
        current.append(f"{width} w {x1} {yy} m {x2} {yy} l S")

    def money(v):
        s = f"{float(v or 0):,.2f}"
        return "$" + s.replace(",", "X").replace(".", ",").replace("X", ".")

    def wrap(s, max_chars=92):
        words = str(s or "").split()
        lines, cur = [], ""
        for w in words:
            if len(cur) + (1 if cur else 0) + len(w) > max_chars:
                if cur:
                    lines.append(cur)
                cur = w
            else:
                cur = (cur + " " + w).strip()
        if cur:
            lines.append(cur)
        return lines or [""]

    def cell_line(xs, widths, values, yy, size=7.5, bold=False):
        for xx, w, val in zip(xs, widths, values):
            text(xx, yy, val, size, bold)

    status_labels = {
        "activo": "Activo", "pagado": "Pagado", "liquidacion": "Liquidación",
        "anulado": "Anulado",
    }
    inst_status = {
        "pendiente": "Pendiente", "parcial": "Parcial", "pagada": "Pagada",
        "liquidacion": "Liquidación", "anulada": "Anulada",
    }
    origin_labels = {
        "cuota": "Pago manual", "extraordinario": "Abono extraordinario",
        "nomina": "Nómina / cierre", "Cierre de quincena": "Cierre de quincena",
        "Liquidación": "Liquidación", "parcial": "Parcial",
    }

    # Encabezado
    text(margin, y[0], LOAN_COMPANY_NAME, 14, True)
    y[0] -= 15
    text(margin, y[0], f"NIT {COMPANY['nit']}  ·  {COMPANY['address']}  ·  Tel. {COMPANY['phone']}", 8.5)
    y[0] -= 20
    text(margin, y[0], "FORMATO PARA PRÉSTAMOS AUTORIZADOS", 11, True)
    y[0] -= 8
    hline(margin, y[0], W - margin, 1.2)
    y[0] -= 18

    left_x, right_x = margin, margin + 262
    info_left = [
        ("NOMBRE EMPLEADO:", loan.get("full_name") or "-"),
        ("NO. IDENTIFICACIÓN:", loan.get("id_number") or loan.get("code") or "-"),
        ("CARGO:", loan.get("position") or "-"),
        ("CONCEPTO:", loan.get("concept") or "Préstamo"),
        ("FECHA SOLICITUD:", loan.get("request_date") or "-"),
        ("FECHA INICIO:", loan.get("start_date") or "-"),
    ]
    info_right = [
        ("FECHA APROBACIÓN:", loan.get("approval_date") or "-"),
        ("FORMA DE PAGO:", loan.get("frequency_label") or loan.get("frequency") or "-"),
        ("NO. CUOTAS:", str(loan.get("installments_count") or 0)),
        ("VALOR DESEMBOLSO:", money(loan.get("disbursed_amount"))),
        ("VALOR CUOTA:", money(loan.get("installment_amount"))),
        ("PRIMERA CUOTA:", loan.get("first_payment_date") or "-"),
    ]
    for i in range(6):
        text(left_x, y[0], info_left[i][0], 7.5, True)
        text(left_x + 96, y[0], str(info_left[i][1]), 8)
        text(right_x, y[0], info_right[i][0], 7.5, True)
        text(right_x + 96, y[0], str(info_right[i][1]), 8)
        y[0] -= 14
    text(left_x, y[0], "SALDO PENDIENTE:", 7.5, True)
    text(left_x + 96, y[0], money(loan.get("balance")), 8)
    text(right_x, y[0], "ESTADO:", 7.5, True)
    text(right_x + 96, y[0], status_labels.get(loan.get("status"), loan.get("status") or "-"), 8)
    y[0] -= 14
    if loan.get("notes"):
        text(left_x, y[0], "OBSERVACIÓN:", 7.5, True)
        obs_lines = wrap(loan.get("notes"), 86)
        first = True
        for ln in obs_lines[:6]:
            text(left_x + 96 if first else left_x + 96, y[0], ln, 8)
            first = False
            y[0] -= 11
    y[0] -= 8

    # Plan de cuotas
    text(margin, y[0], "PLAN DE CUOTAS", 9.5, True)
    y[0] -= 12
    cuota_cols = [
        ("No.", 24), ("Periodo", 78), ("Fecha", 62), ("Valor cuota", 68),
        ("Pagado", 68), ("Saldo", 68), ("Estado", 68), ("Origen pago", 75),
    ]
    xs = [margin]
    for _, w in cuota_cols:
        xs.append(xs[-1] + w)
    total_w = xs[-1] - margin
    need(30)
    cell_line(xs, [w for _, w in cuota_cols], [n for n, _ in cuota_cols], y[0], 7.2, True)
    y[0] -= 4
    hline(margin, y[0], margin + total_w, 0.6)
    y[0] -= 11
    for inst in loan.get("installments") or []:
        need(14)
        val = float(inst.get("amount") or 0)
        paid = float(inst.get("paid_amount") or 0)
        vals = [
            str(inst.get("number")),
            period_key_label(inst.get("period")),
            str(inst.get("due_date") or "-"),
            money(val), money(paid), money(max(0.0, val - paid)),
            inst_status.get(inst.get("status"), inst.get("status") or ""),
            origin_labels.get(inst.get("payment_origin"), inst.get("payment_origin") or ""),
        ]
        cell_line(xs, [w for _, w in cuota_cols], vals, y[0], 7.2)
        y[0] -= 11
    need(16)
    hline(margin, y[0] + 4, margin + total_w, 0.6)
    total_amount = sum(float(i.get("amount") or 0) for i in loan.get("installments") or [])
    total_paid = sum(float(i.get("paid_amount") or 0) for i in loan.get("installments") or [])
    totals_line = [
        "TOTALES", "", "",
        money(total_amount), money(total_paid), money(max(0.0, total_amount - total_paid)),
        "", "",
    ]
    cell_line(xs, [w for _, w in cuota_cols], totals_line, y[0], 7.2, True)
    y[0] -= 18

    # Pagos y abonos
    text(margin, y[0], "PAGOS Y ABONOS REALIZADOS", 9.5, True)
    y[0] -= 12
    pago_cols = [
        ("Fecha", 58), ("Cuota", 32), ("Periodo", 70), ("Tipo", 72),
        ("Monto", 68), ("Método", 72), ("Notas", 139),
    ]
    pxs = [margin]
    for _, w in pago_cols:
        pxs.append(pxs[-1] + w)
    need(26)
    cell_line(pxs, [w for _, w in pago_cols], [n for n, _ in pago_cols], y[0], 7.2, True)
    y[0] -= 4
    hline(margin, y[0], margin + total_w, 0.6)
    y[0] -= 11
    payments = sorted(
        loan.get("payments") or [],
        key=lambda p: (p.get("payment_date") or "", p.get("id") or 0),
    )
    if not payments:
        text(margin, y[0], "Sin pagos registrados.", 7.8)
        y[0] -= 12
    for p in payments:
        need(14)
        tipo = p.get("payment_type") or ""
        tipo_label = {"cuota": "Cuota", "nomina": "Nómina", "extraordinario": "Extraordinario"}.get(
            tipo, tipo
        )
        vals = [
            str(p.get("payment_date") or "-"),
            str(p.get("installment_number") or "-"),
            period_key_label(p.get("period") or ""),
            tipo_label, money(p.get("amount")),
            str(p.get("method") or ""), str(p.get("notes") or ""),
        ]
        cell_line(pxs, [w for _, w in pago_cols], vals, y[0], 7.2)
        y[0] -= 11
    need(16)
    hline(margin, y[0] + 4, margin + total_w, 0.6)
    cell_line(pxs, [w for _, w in pago_cols],
              ["TOTAL PAGADO", "", "", "", money(sum(float(p.get("amount") or 0) for p in payments)),
               "", ""], y[0], 7.2, True)
    y[0] -= 18

    # Nota legal / autorización
    nota = (
        "NOTA: Autorizo a INVERSIONES AVICOLA EL GRANJERO SAS a descontar de mis salarios "
        "la suma de arriba acordada en responsabilidad por préstamo otorgado por la empresa, "
        "sin intereses sobre mis salarios. Así mismo autorizo expresamente al Empleador para "
        "que retenga y cobre de mi liquidación final de prestaciones sociales, salarios e "
        "indemnizaciones los saldos que esté adeudando, si llegase a finalizar mi contrato de "
        "trabajo antes de completar el pago total de dicho descuento."
    )
    need(60)
    for ln in wrap(nota, 104):
        text(margin, y[0], ln, 7.8)
        y[0] -= 10.5
    y[0] -= 24

    # Firmas
    need(110)
    sign_y = y[0]
    hline(margin, sign_y, margin + 190, 0.6)
    text(margin, sign_y - 11, "AUTORIZADO POR", 7.5, True)
    text(margin, sign_y - 21, "FABIO ALEJANDRO LEON GUTIERREZ", 8)
    hline(margin + 300, sign_y, margin + 490, 0.6)
    text(margin + 300, sign_y - 11, "RESPONSABLE DESCUENTO", 7.5, True)
    text(margin + 300, sign_y - 21, "TALENTO HUMANO / DPTO. NÓMINA", 8)
    if loan.get("approval_date"):
        text(margin + 300, sign_y - 32, f"Fecha aprobación: {loan.get('approval_date')}", 7.5)
    y[0] = sign_y - 78
    need(48)
    hline(margin, y[0], margin + 230, 0.6)
    text(margin, y[0] - 11, "FIRMA DEL EMPLEADO", 7.5, True)
    text(margin, y[0] - 21, f"C.C. {loan.get('id_number') or '________________'}", 8)
    if loan.get("attachment_path"):
        text(margin, y[0] - 32, "Soporte firmado: incluido en el expediente digital del préstamo.", 7.2)
    else:
        text(margin, y[0] - 32, "Soporte firmado (foto/PDF): ______________________________", 7.2)
    text(margin + 300, y[0] - 11, "FECHA: ____ / ____ / ________", 7.5)
    y[0] -= 56

    if current:
        pages.append(current)
    if not pages:
        pages = [[]]

    obj_num = 1
    catalog_num = obj_num; obj_num += 1
    pages_num = obj_num; obj_num += 1
    font1_num = obj_num; obj_num += 1
    font2_num = obj_num; obj_num += 1
    page_nums = []
    content_nums = []
    for _pg in pages:
        content_nums.append(obj_num); obj_num += 1
        page_nums.append(obj_num); obj_num += 1
    objs = {}
    objs[catalog_num] = f"<< /Type /Catalog /Pages {pages_num} 0 R >>"
    kids = " ".join(f"{p} 0 R" for p in page_nums)
    objs[pages_num] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_nums)} >>"
    objs[font1_num] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    objs[font2_num] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"
    for idx, pg in enumerate(pages):
        pg.append(
            f"BT /F1 7 Tf {margin} 20 Td ({sanitize(LOAN_COMPANY_NAME)} - Documento interno) Tj ET"
        )
        pg.append(
            f"BT /F1 7 Tf {W - margin - 70} 20 Td (Pagina {idx + 1} de {len(pages)}) Tj ET"
        )
        content = "\n".join(pg)
        cn = content_nums[idx]
        pn = page_nums[idx]
        content_bytes = content.encode("latin-1", "replace")
        objs[cn] = f"<< /Length {len(content_bytes)} >>\nstream\n{content}\nendstream"
        objs[pn] = (
            f"<< /Type /Page /Parent {pages_num} 0 R /MediaBox [0 0 {W} {H}] "
            f"/Resources << /Font << /F1 {font1_num} 0 R /F2 {font2_num} 0 R >> >> "
            f"/Contents {cn} 0 R >>"
        )
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0] * obj_num
    for i in range(1, obj_num):
        offsets[i] = out.tell()
        out.write(f"{i} 0 obj\n".encode("latin-1"))
        value = objs[i]
        out.write(value.encode("latin-1", "replace"))
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {obj_num}\n".encode("latin-1"))
    out.write(b"0000000000 65535 f \n")
    for i in range(1, obj_num):
        out.write(f"{offsets[i]:010d} 00000 n \n".encode("latin-1"))
    out.write(f"trailer\n<< /Size {obj_num} /Root {catalog_num} 0 R >>\n".encode("latin-1"))
    out.write(f"startxref\n{xref_pos}\n".encode("latin-1"))
    out.write(b"%%EOF\n")
    return out.getvalue()


COMPANY = {
    "name": "Huevos El Granjero",
    "nit": "901.072.765-2",
    "address": "Cra. 8g No 162-37",
    "phone": "301 396 2817",
}


def money_co(value):
    """Formato colombiano: $1.204.963,80."""
    s = f"{float(value or 0):,.2f}"
    return "$" + s.replace(",", "X").replace(".", ",").replace("X", ".")


def payslip_document(emp, row, month, period, start, end):
    """Desprendible de pago en HTML (se imprime como PDF desde el navegador)."""
    from html import escape as h
    labels = {"q1": "1.ª quincena (1 al 15)", "q2": "2.ª quincena (16 a fin de mes)", "all": "Mes completo"}
    prob = row.get("group") == GROUP_PROBATION
    cedula = emp["id_number"] or "-"
    group_label = "Periodo de prueba" if prob else "Planta"
    head = f"""
    <div class="head">
      <img src="/static/logo.png" class="logo" alt="Logo">
      <div class="co">
        <img src="/static/Slogan.png" class="slogan" alt="Huevos El Granjero">
        <div class="legal">{h(COMPANY['name'])} · NIT {h(COMPANY['nit'])}</div>
        <div class="legal">{h(COMPANY['address'])} · Tel. {h(COMPANY['phone'])}</div>
      </div>
    </div>
    <h1>Desprendible de pago</h1>
    <table class="info">
      <tr><th>Empleado</th><td>{h(emp['full_name'])}</td><th>Cédula</th><td>{h(cedula)}</td></tr>
      <tr><th>Cargo</th><td>{h(emp['position'] or '-')}</td><th>Grupo</th><td>{group_label}</td></tr>
      <tr><th>Fecha de ingreso</th><td>{h(emp['hire_date'] or '-')}</td><th>Jornada</th><td>{emp['workday_hours']:g} h</td></tr>
      <tr><th>Periodo liquidado</th><td colspan="3">{labels.get(period, period)} · del {start} al {end}</td></tr>
    </table>"""
    days = int(row["payable_days"]) if row else 0
    if prob:
        prog = float(row.get("dias_programados", 0) or 0) if row else 0.0
        lab = float(row.get("dias_laborados", days) or 0) if row else 0.0
        sin_reg = float(row.get("dias_sin_registro", 0) or 0) if row else 0.0
        body = f"""
    <p class="dias">Días que debía laborar: <b>{prog:g}</b> · Días laborados: <b>{lab:g}</b> · Días sin registro: <b>{sin_reg:g}</b></p>
    <table class="items">
      <tr><th>Concepto</th><th class="num">Valor</th></tr>
      <tr><td>Días laborados en el periodo</td><td class="num">{days}</td></tr>
    </table>"""
    else:
        r = row
        devengos = [
            ("Sueldo básico", r["base_salary"]),
            ("Auxilio de transporte", r.get("transport_gross", r["transport_total"])),
            ("Bono no prestacional", r.get("contractual_bonus_gross", r["contractual_bonus"])),
            ("Bono adicional", r["manual_bonus"]),
            ("Domingos y festivos trabajados", r["festive_bonus"]),
        ]
        hour = r.get(
            "hour_discount",
            r["discount_money"] - r["discount_day"] - r["discount_transport"]
            - r["discount_bonus"] - r["manual_discount"],
        )
        descuentos = [
            ("Salud (4%)", r["health_discount"]),
            ("Pensión (4%)", r["pension_discount"]),
            ("Sueldo de días no pagados (faltas, permisos y sanciones)", r["discount_day"]),
            ("Auxilio de transporte de días no pagados", r["discount_transport"]),
            ("Bono de días no pagados", r["discount_bonus"]),
            ("Retardos y salidas anticipadas", hour),
            ("Otros descuentos (vales, rotura u otros)", r["manual_discount"]),
            ("Préstamos (cuotas del periodo)", r.get("loan_discount", 0)),
        ]
        total_dev = sum(v for _, v in devengos)
        total_desc = sum(v for _, v in descuentos)
        filas_dev = "".join(f"<tr><td>{h(k)}</td><td class='num'>{money_co(v)}</td></tr>" for k, v in devengos)
        filas_desc = "".join(f"<tr><td>{h(k)}</td><td class='num'>{money_co(v)}</td></tr>" for k, v in descuentos)
        dias_line = (
            f"Días que debía laborar: <b>{r.get('dias_programados', 0):g}</b> · "
            f"Días laborados: <b>{r.get('days_worked', 0)}</b> · "
            f"Días no laborados pagados: <b>{r.get('dias_no_laborados_pagados', 0):g}</b> · "
            f"Días sin registro: <b>{r.get('dias_sin_registro', 0):g}</b> · "
            f"Días base: <b>{r.get('dias_base', days):g}</b> · "
            f"Días descontados: <b>{r.get('dias_descontados', 0):g}</b> · "
            f"Días a pagar: <b>{r.get('dias_pagados', days):g}</b> · "
            f"Faltas injustificadas: <b>{r['unjustified_absence_days']}</b> · "
            f"Dominicales semanales por sanción: <b>{r['sanction_extra_days']}</b>"
        )
        body = f"""
    <p class="dias">{dias_line}</p>
    <table class="items">
      <tr><th colspan="2">Devengados</th></tr>{filas_dev}
      <tr class="total"><td>Total devengado</td><td class="num">{money_co(total_dev)}</td></tr>
    </table>
    <table class="items">
      <tr><th colspan="2">Deducciones</th></tr>{filas_desc}
      <tr class="total"><td>Total deducciones</td><td class="num">{money_co(total_desc)}</td></tr>
    </table>
    <table class="items neto"><tr><td>Neto a pagar</td><td class="num">{money_co(r['net'])}</td></tr></table>"""
    firma = """
    <div class="firma"><div>______________________________<br>Firma del trabajador</div>
    <div>Fecha: ____ / ____ / ________</div></div>"""
    estilo = """
    <style>
      body { font-family: Arial, Helvetica, sans-serif; color:#222; margin:24px; font-size:13px; }
      .head { display:flex; align-items:center; gap:16px; border-bottom:3px solid #3B0210; padding-bottom:10px; }
      .logo { height:86px; }
      .slogan { height:64px; display:block; }
      .legal { font-size:12px; color:#555; }
      h1 { color:#3B0210; font-size:20px; margin:14px 0 8px; }
      table { width:100%; border-collapse:collapse; margin-bottom:12px; }
      .info th, .info td, .items th, .items td { border:1px solid #ccc; padding:6px 8px; text-align:left; }
      .info th { background:#f6eded; width:18%; }
      .items th { background:#3B0210; color:#fff; }
      .num { text-align:right; white-space:nowrap; }
      .total td { font-weight:bold; background:#f3f3f3; }
      .neto td { font-size:16px; font-weight:bold; background:#2E8B46; color:#fff; }
      .dias { font-size:12px; color:#444; }
      .firma { display:flex; justify-content:space-between; margin-top:50px; }
      @media print { body { margin:12mm; } }
    </style>"""
    return f"<!DOCTYPE html><html lang=\"es\"><head><meta charset=\"UTF-8\"><title>Desprendible {h(emp['full_name'])}</title>{estilo}</head><body>{head}{body}{firma}</body></html>"


def parse_body(handler):
    length = int(handler.headers.get("Content-Length", 0))
    raw = handler.rfile.read(length) if length else b""
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError:
        return {}


class ServidorAsistencia(ThreadingHTTPServer):
    """Servidor con cola de conexiones amplia.

    Python usa 5 conexiones en espera por defecto. Al generar varias
    exportaciones (ZIP, XLSX, PDF) al mismo tiempo, algunas peticiones se
    quedaban sin respuesta antes de entrar. Con 128 la cola absorbe esos picos.
    """

    request_queue_size = 128


def main():
    init_db()
    if os.environ.get("ASISTENCIA_FALTAS_AUTO", "1") != "0":
        start_absence_watcher()
    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "127.0.0.1")
    httpd = ServidorAsistencia((host, port), Handler)
    url = f"http://127.0.0.1:{port}"
    print(f"Servidor iniciado en {url}")
    print("Presiona Ctrl+C para detener.")
    try:
        if not os.environ.get("NO_BROWSER"):
            import webbrowser
            webbrowser.open(url)
    except Exception:
        pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
