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
     "SANCION: se descuenta el dia completo segun el grupo MAS 1 dia adicional por bloque/sancion.", 1),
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
     "SANCION: se descuenta el dia completo segun el grupo MAS 1 dia adicional por bloque continuo.", 1),
]

# Sanciones: cada dia registrado cuesta un dia completo y se suma 1 dia por bloque.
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
# Sancion: 1 dia adicional por cada bloque continuo.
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

# Descuentos manuales por motivo (pestaña "Descuentos").
DISCOUNT_REASONS = ["Préstamos", "Rotura", "Compra de huevo", "Vales", "Otro"]
DISCOUNT_REASON_KEYS = {r.lower(): r for r in DISCOUNT_REASONS}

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
    if row is not None:
        source_year = int(row["year"])
        min_monthly = float(row["min_monthly_salary"])
        transport_monthly = float(row["transport_monthly"])
        bonus_monthly = float(row["bonus_monthly"])
        festive = float(row["festive_bonus_plant"])
        probation_aux = float(_row_value(row, "probation_aux_daily", default_prob_aux))
        probation_driver = float(_row_value(row, "probation_driver_daily", default_prob_driver))
    else:
        source_year = 2026
        min_monthly, transport_monthly = MIN_MONTHLY_SALARY, TRANSPORT_MONTHLY
        bonus_monthly, festive = BONUS_MONTHLY, FESTIVE_BONUS_PLANT
        probation_aux, probation_driver = default_prob_aux, default_prob_driver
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
        updated_by INTEGER,
        updated_at TEXT
    )""")
    for ddl in (
        "ALTER TABLE payroll_values ADD COLUMN probation_aux_daily REAL NOT NULL DEFAULT 70000",
        "ALTER TABLE payroll_values ADD COLUMN probation_driver_daily REAL NOT NULL DEFAULT 80000",
    ):
        try:
            c.execute(ddl)
        except sqlite3.OperationalError:
            pass
    default_prob_aux = PROBATION_ROLES["Auxiliar de bodega en periodo de prueba"]["daily"]
    default_prob_driver = PROBATION_ROLES["Conductor en periodo de prueba"]["daily"]
    c.execute("""UPDATE payroll_values SET probation_aux_daily=? WHERE probation_aux_daily IS NULL OR probation_aux_daily<=0""",
              (default_prob_aux,))
    c.execute("""UPDATE payroll_values SET probation_driver_daily=? WHERE probation_driver_daily IS NULL OR probation_driver_daily<=0""",
              (default_prob_driver,))
    c.execute("""INSERT OR IGNORE INTO payroll_values
        (year, min_monthly_salary, transport_monthly, bonus_monthly, festive_bonus_plant,
         probation_aux_daily, probation_driver_daily, updated_at)
        VALUES (2026,?,?,?,?,?,?,?)""",
              (MIN_MONTHLY_SALARY, TRANSPORT_MONTHLY, BONUS_MONTHLY, FESTIVE_BONUS_PLANT,
               default_prob_aux, default_prob_driver, now_iso()))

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
                week_start = qs.get("week_start", [None])[0]
                emp_id = qs.get("employee_id", [None])[0]
                sql = "SELECT p.*, e.full_name FROM weekly_payments p JOIN employees e ON e.id=p.employee_id"
                clauses = []
                params = []
                if week_start:
                    clauses.append("p.week_start=?")
                    params.append(week_start)
                if emp_id:
                    clauses.append("p.employee_id=?")
                    params.append(int(emp_id))
                if clauses:
                    sql += " WHERE " + " AND ".join(clauses)
                sql += " ORDER BY p.week_start DESC, e.full_name"
                conn = get_conn()
                rows = conn.execute(sql, params).fetchall()
                conn.close()
                self.json_response([row_to_dict(r) for r in rows])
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
                limit = int(qs.get("limit", ["100"])[0])
                conn = get_conn()
                rows = conn.execute(
                    """SELECT h.*, u.username AS user_username, u.display_name AS user_name
                       FROM history h LEFT JOIN users u ON u.id=h.user_id
                       ORDER BY h.id DESC LIMIT ?""",
                    (limit,),
                ).fetchall()
                conn.close()
                self.json_response([row_to_dict(r) for r in rows])
            elif path == "/api/discounts":
                self.json_response(self.list_discounts(qs))
            else:
                self.json_response({"error": "Not found"}, 404)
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
            elif path == "/api/probation/pay":
                self.pay_probation_week(body)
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
                self.activate_employee(eid)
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
                    "SELECT employee_id, work_date, absence_type, origin FROM attendance WHERE id=?",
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
                            f"{row['work_date']} | {row['absence_type']} eliminado")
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
            else:
                self.json_response({"error": "Not found"}, 404)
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
            "can_edit": bool(user and user["role"] == "superadmin"),
        })

    def save_payroll_values(self, body):
        actor = self.require_auth(("superadmin",))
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
        conn = get_conn()
        try:
            existed = conn.execute("SELECT 1 FROM payroll_values WHERE year=?", (year,)).fetchone()
            now = now_iso()
            conn.execute("""
                INSERT INTO payroll_values
                    (year, min_monthly_salary, transport_monthly, bonus_monthly, festive_bonus_plant,
                     probation_aux_daily, probation_driver_daily, updated_by, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(year) DO UPDATE SET
                    min_monthly_salary=excluded.min_monthly_salary,
                    transport_monthly=excluded.transport_monthly,
                    bonus_monthly=excluded.bonus_monthly,
                    festive_bonus_plant=excluded.festive_bonus_plant,
                    probation_aux_daily=excluded.probation_aux_daily,
                    probation_driver_daily=excluded.probation_driver_daily,
                    updated_by=excluded.updated_by,
                    updated_at=excluded.updated_at
            """, (year, min_monthly, transport_monthly, bonus_monthly, festive_bonus,
                  probation_aux, probation_driver, actor["id"], now))
            conn.commit()
            result = payroll_values(year, conn)
        finally:
            conn.close()
        log_history("payroll_values", year, "update" if existed else "create",
                    f"Valores de nomina {year}: SMMLV ${min_monthly:,.2f}/mes, auxilio ${transport_monthly:,.2f}/mes, "
                    f"bono ${bonus_monthly:,.2f}/mes, festivo planta ${festive_bonus:,.2f}, "
                    f"auxiliar prueba ${probation_aux:,.2f}/dia, conductor prueba ${probation_driver:,.2f}/dia")
        self.json_response({"ok": True, "created": not existed, "values": result})

    def apply_payroll_values(self, body):
        actor = self.require_auth(("superadmin",))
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
                    f"prueba: auxiliar {pv['probation_aux_daily']}/dia, conductor {pv['probation_driver_daily']}/dia")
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
        conn.commit()
        eid = cur.lastrowid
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
        conn.execute("""
            UPDATE employees SET code=?, full_name=?, position=?, pay_group=?, hire_date=?,
            daily_salary=?, workday_hours=?, rest_day=?, id_number=?, phone=?,
            emergency_contact=?, emergency_phone=?, notes=?, transport_allowance=?,
            promotion_date=?, entry_time=?, exit_time=?, work_days=?, meal_minutes=?, bonus_monthly=?,
            eps=?, pension_fund=?, updated_at=?
            WHERE id=?
        """, (
            body.get("code", existing["code"]),
            body.get("full_name", existing["full_name"]),
            position,
            group_for_position(position),
            body.get("hire_date", existing["hire_date"]),
            daily, hours,
            "Domingo",
            new_id_number,
            body.get("phone", existing["phone"]),
            body.get("emergency_contact", existing["emergency_contact"]),
            body.get("emergency_phone", existing["emergency_phone"]),
            body.get("notes", existing["notes"]),
            transport,
            promo_date, entry_time, exit_time, work_days, meal_minutes, bonus_monthly,
            eps, pension_fund, now_iso(), eid
        ))
        auth.apply_employee_username(conn, username_change)
        conn.commit()
        conn.close()
        log_history("employee", eid, "update", f"Datos de empleado actualizados{salary_note}")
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

    def pay_probation_week(self, body):
        """Genera el reporte de 7 dias (lunes a domingo) y marca la semana pagada."""
        week_start = body.get("week_start")
        if not week_start:
            raise ValueError("Selecciona el lunes de la semana")
        d0 = date.fromisoformat(week_start)
        if d0.weekday() != 0:
            raise ValueError("La semana debe iniciar en lunes")
        d1 = d0 + timedelta(days=6)
        emp_id = body.get("employee_id")
        conn = get_conn()
        sql = """SELECT e.* FROM employees e WHERE e.status='Activo' AND (
            e.pay_group=? OR (e.promotion_date IS NOT NULL
                              AND e.promotion_date > ? AND e.promotion_date <= ?))"""
        sql_params = [GROUP_PROBATION, d0.isoformat(), d1.isoformat()]
        if emp_id:
            sql += " AND e.id=?"
            sql_params.append(int(emp_id))
        emps = conn.execute(sql + " ORDER BY e.full_name", sql_params).fetchall()
        rows = []
        for emp in emps:
            promo = emp["promotion_date"]
            prob_end = d1
            if promo:
                prob_end = min(d1, date.fromisoformat(str(promo)) - timedelta(days=1))
            if prob_end < d0:
                continue
            atts = conn.execute("""SELECT work_date, absence_type, worked_hours, entry_time,
                exit_time, festive_bonus FROM attendance
                WHERE employee_id=? AND work_date BETWEEN ? AND ?""",
                (emp["id"], d0.isoformat(), prob_end.isoformat())).fetchall()
            payable_days = 0
            festive_days = 0
            festive_amount = 0.0
            for a in atts:
                wd = date.fromisoformat(a["work_date"]).weekday()
                worked = (a["entry_time"] or a["exit_time"] or float(a["worked_hours"] or 0) > 0)
                if a["absence_type"] == "Descanso / Festivo" and worked:
                    # Domingo/festivo trabajado: se paga como un dia adicional del cargo.
                    festive_days += 1
                    festive_amount += float(a["festive_bonus"] or festive_pay_for(emp, GROUP_PROBATION))
                elif wd < 5 and worked:
                    payable_days += 1
                elif wd == 5 and worked:
                    payable_days += 1
            daily = probation_employee_daily(emp, d0.isoformat())
            amount = round((payable_days + festive_days) * daily, 2)
            # Descuentos manuales registrados (pestaña Descuentos) se restan del pago semanal.
            manual_discount = 0.0
            for d in conn.execute(
                """SELECT amount FROM discounts
                   WHERE employee_id=? AND work_date BETWEEN ? AND ?""",
                (emp["id"], d0.isoformat(), d1.isoformat()),
            ).fetchall():
                manual_discount += float(d["amount"] or 0)
            manual_discount = round(manual_discount, 2)
            if manual_discount:
                amount = round(amount - manual_discount, 2)
            prev = conn.execute("""SELECT amount FROM weekly_payments
                WHERE employee_id=? AND week_start=?""", (emp["id"], d0.isoformat())).fetchone()
            already_paid = bool(prev)
            if not already_paid:
                conn.execute("""INSERT INTO weekly_payments (employee_id, week_start, amount, details, paid_at)
                    VALUES (?,?,?,?,?)""",
                    (emp["id"], d0.isoformat(), amount,
                     json.dumps({"days": payable_days + festive_days, "daily": daily,
                                 "festive_days": festive_days, "festive_amount": festive_amount,
                                 "manual_discount": manual_discount}),
                     now_iso()))
            rows.append({
                "employee_id": emp["id"], "employee": emp["full_name"],
                "position": emp["promotion_from_position"] or emp["position"],
                "days": payable_days + festive_days, "daily": daily,
                "festive_days": festive_days, "festive_amount": round(festive_amount, 2),
                "amount": amount, "already_paid": already_paid,
                "manual_discount": manual_discount,
            })
        conn.commit()
        conn.close()
        total = round(sum(r["amount"] for r in rows), 2)
        log_history("weekly_payment", None, "pay",
                    f"Pago semanal {d0.isoformat()} a {d1.isoformat()}: {len(rows)} empleados, total {total}")
        self.json_response({"week_start": d0.isoformat(), "week_end": d1.isoformat(),
                            "rows": rows, "total": total,
                            "newly_paid": sum(1 for r in rows if not r["already_paid"])})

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

    def save_festive_work(self, body):
        """Registra un domingo/festivo trabajado y su pago adicional."""
        eid = int(body.get("employee_id") or 0)
        work_date = body.get("date") or body.get("work_date")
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
        group = emp["pay_group"] or group_for_position(emp["position"])
        bonus = festive_pay_for(emp, group, work_date)
        entry = body.get("entry_time") or "07:00"
        exit_t = body.get("exit_time") or "19:00"
        worked = calc_worked(entry, exit_t, 1.0)
        existing = conn.execute("""SELECT id FROM attendance WHERE employee_id=? AND work_date=?""",
                                (eid, work_date)).fetchone()
        obs = (body.get("observation") or "Domingo/festivo trabajado").strip()
        now = now_iso()
        actor_id = current_actor_id()
        if existing:
            conn.execute("""UPDATE attendance SET absence_type='Descanso / Festivo',
                entry_time=?, exit_time=?, worked_hours=?, festive_bonus=?, observation=?,
                discounts='No', discounted_amount=0, updated_by=?, manual_edited_at=?,
                updated_at=? WHERE id=?""",
                (entry, exit_t, worked, bonus, obs, actor_id, now, now, existing["id"]))
        else:
            conn.execute("""INSERT INTO attendance (employee_id, work_date, entry_time, exit_time,
                meal_hours, workday_hours, worked_hours, non_worked_hours, absence_type, discounts,
                festive_bonus, observation, updated_by, manual_edited_at, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (eid, work_date, entry, exit_t, 1.0, WORKDAY_HOURS, worked, 0.0,
                 "Descanso / Festivo", "No", bonus, obs, actor_id, now, now, now))
        conn.commit()
        conn.close()
        log_history("attendance", eid, "festive_work",
                    f"{work_date} trabajado | grupo {group} | pago adicional {bonus}")
        self.json_response({"ok": True, "date": work_date, "bonus": bonus, "group": group})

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
        conn.execute("UPDATE employees SET status='Inactivo', termination_date=?, termination_reason=?, updated_at=? WHERE id=?",
                     (term_date, reason, now_iso(), eid))
        conn.commit()
        conn.close()
        auth.sync_employee_access(eid, False)
        log_history("employee", eid, "deactivate", f"Baja: {reason} ({term_date})")
        self.json_response({"ok": True})

    def activate_employee(self, eid):
        conn = get_conn()
        conn.execute("UPDATE employees SET status='Activo', termination_date=NULL, termination_reason=NULL, updated_at=? WHERE id=?",
                     (now_iso(), eid))
        conn.commit()
        conn.close()
        auth.sync_employee_access(eid, True)
        log_history("employee", eid, "activate", "Empleado reactivado")
        self.json_response({"ok": True})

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
        log_history("attendance", aid, "update",
                    f"{work_date} | {absence} | anexo {'sí' if attachment_path else 'no'}")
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
        conn.commit()
        conn.close()
        for _aid, wd, name, amount in reclassified_dates:
            log_history("permission", None, "close",
                        f"{wd} | {name}: Remunerado sin soporte -> Permiso no remunerado (${amount:,.2f})")
        log_history("period", None, "close", f"Cierre {period} {month}: {count} novedades {NEW_ABSENCE_NAME} sin soporte reclasificadas")
        self.json_response({"ok": True, "reclassified": count})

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
            log_history("discount", did, "delete", f"{row['work_date']} | {row['full_name']} | {row['reason']}")
        self.json_response({"ok": True})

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
            "N", "Empleado", "Grupo", "Cargo", "Estado", "Dias laborados", "Dias a pagar",
            "Horas trabajadas", "Descanso/festivo", "Vacaciones", "Remunerado", "Incapacidad",
            "Permiso NO remunerado dias", "Permiso NO remunerado horas",
            "Falta injustificada dias", "Sancion dias registrados", "Bloques sancion",
            "Dias extra sancion", "Dominical/festivo trabajado", "Horas descontadas",
            "Descuento dia $", "Descuento auxilio $", "Descuento bono $", "Salud 4% $",
            "Pension 4% $", "Descuento bruto $", "Sueldo base $", "Auxilio transporte $",
            "Bono contractual $", "Bono manual $", "Pago dominical $", "Neto $",
        ]
        w.writerow(headers)
        keys = [
            "n", "employee", "group", "position", "status", "days_worked", "payable_days",
            "worked_hours", "rest_days", "vacation_days", "paid_leave_days", "incapacity_days",
            "unpaid_leave_days", "unpaid_leave_hours", "unjustified_absence_days",
            "suspension_days", "suspension_blocks", "sanction_extra_days", "festive_days",
            "discounted_hours", "discount_day", "discount_transport", "discount_bonus",
            "health_discount", "pension_discount", "discount_money", "base_salary",
            "transport_total", "contractual_bonus", "manual_bonus", "festive_bonus", "net",
        ]
        for r in data["rows"]:
            w.writerow([r.get(k) for k in keys])
        w.writerow([])
        t = data["totals"]
        w.writerow(["TOTALES", "", group, "", "", t["days_worked"], "", t["worked_hours"],
                    t["rest_days"], t["vacation_days"], t["paid_leave_days"], t["incapacity_days"],
                    t["unpaid_leave_days"], t["unpaid_leave_hours"], t["unjustified_absence_days"],
                    t["suspension_days"], t["suspension_blocks"], t["sanction_extra_days"],
                    t["festive_days"], t["discounted_hours"], t["discount_day"],
                    t["discount_transport"], t["discount_bonus"], t["health_discount"],
                    t["pension_discount"], t["discount_money"], t["base_salary"],
                    t["transport_total"], t["contractual_bonus"], t["manual_bonus"],
                    t["festive_bonus"], t["net"]])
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
            "N", "Empleado", "Cargo", "Estado", "Dias lab.", "Dias a pagar", "H. trabajadas",
            "Descanso", "Vacaciones", "Remunerado", "Incapacidad", "No remunerado (dias)",
            "No remunerado (h)", "Falta (dias)", "Bloques sancion", "Dias extra sancion",
            "Dom. trabajado", "H. descontar", "Desc. dia $", "Desc. auxilio $", "Desc. bono $",
            "Salud 4% $", "Pension 4% $", "Descuento bruto $", "Sueldo base $",
            "Aux. transp. $", "Bono contrato $", "Bono manual $", "Pago dominical $", "Neto $",
        ]
        keys = [
            "n", "employee", "position", "status", "days_worked", "payable_days", "worked_hours",
            "rest_days", "vacation_days", "paid_leave_days", "incapacity_days",
            "unpaid_leave_days", "unpaid_leave_hours", "unjustified_absence_days",
            "suspension_blocks", "sanction_extra_days", "festive_days", "discounted_hours",
            "discount_day", "discount_transport", "discount_bonus", "health_discount",
            "pension_discount", "discount_money", "base_salary", "transport_total",
            "contractual_bonus", "manual_bonus", "festive_bonus", "net",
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
        total_vals = ["", "TOTALES", "", "", t["days_worked"], "", t["worked_hours"],
                      t["rest_days"], t["vacation_days"], t["paid_leave_days"], t["incapacity_days"],
                      t["unpaid_leave_days"], t["unpaid_leave_hours"], t["unjustified_absence_days"],
                      t["suspension_blocks"], t["sanction_extra_days"], t["festive_days"],
                      t["discounted_hours"], t["discount_day"], t["discount_transport"],
                      t["discount_bonus"], t["health_discount"], t["pension_discount"],
                      t["discount_money"], t["base_salary"], t["transport_total"],
                      t["contractual_bonus"], t["manual_bonus"], t["festive_bonus"], t["net"]]
        for i, val in enumerate(total_vals, start=1):
            cell = ws.cell(row=row_idx, column=i, value=val)
            cell.font = Font(bold=True, color="3B0210")
            cell.fill = PatternFill("solid", fgColor="F4E8D4")

        for row in ws.iter_rows(min_row=header_row + 1, max_row=ws.max_row):
            for c in row:
                if isinstance(c.value, (int, float)):
                    c.number_format = '#,##0.00'

        widths = [5, 32, 26, 11, 10, 11, 13, 10, 11, 12, 11, 14, 14, 11, 13, 13, 13,
                  12, 13, 15, 14, 12, 12, 15, 15, 14, 15, 14, 15, 15]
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
        headers = ["N", "Empleado", "Dias a pagar", "H. trabajadas", "Desc. dia $",
                   "Desc. auxilio $", "Desc. bono $", "Salud $", "Pension $",
                   "Descuento bruto $", "Sueldo base $", "Aux. transp. $", "Bono $",
                   "Pago dom. $", "Neto $"]
        keys = ["n", "employee", "payable_days", "worked_hours", "discount_day",
                "discount_transport", "discount_bonus", "health_discount", "pension_discount",
                "discount_money", "base_salary", "transport_total", "bonus_total",
                "festive_bonus", "net"]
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
        total_vals = ["", "TOTALES", "", t["worked_hours"], t["discount_day"],
                      t["discount_transport"], t["discount_bonus"], t["health_discount"],
                      t["pension_discount"], t["discount_money"], t["base_salary"],
                      t["transport_total"], t["bonus_total"], t["festive_bonus"], t["net"]]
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
    ]
    totals = {k: 0 for k in numeric_keys}
    totals["discount_days_total"] = 0
    rows = []

    for emp in employees:
        eid = emp["id"]
        atts = by_emp.get(eid, [])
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
            # Si el pase ocurre dentro del periodo, se factura solo la parte
            # proporcional; si el pase fue antes del periodo (o no hay pase),
            # se conserva la quincena completa.
            promo_d = date.fromisoformat(str(promo)) if promo else None
            if not promo_d or promo_d <= period_start_d:
                plant_days = period_billed_days
            else:
                plant_days = min(period_billed_days, (period_end_d - eff_start).days + 1)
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
            if (worked > 0 or has_clock_times
                    or (driver_started and atype not in FULL_DAY_ABSENCE_TYPES)):
                days_worked += 1
            worked_hours += worked
            discounted_hours += disc_hours
            discounted_days += disc_days
            if atype in ("Retardo", "Salida anticipada"):
                timed_hours += disc_hours

            is_festive_work = (atype == "Descanso / Festivo" and (worked > 0 or has_times))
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
        prev = None
        for ds in sanction_dates:
            cur = date.fromisoformat(ds)
            if prev is None or (cur - prev).days != 1:
                sanction_blocks += 1
            prev = cur
        sanction_extra_days = sanction_blocks * SANCTION_EXTRA_DAYS
        sanction_total_days = len(sanction_dates) + sanction_extra_days
        unpaid_days = unpaid_leave_days + sanction_total_days
        minimum_only_days = remunerado_days + vacation_days + incapacity_days
        non_bonus_days = unpaid_days + minimum_only_days
        hourly_rate = (base_daily / emp_wh) if emp_wh else 0.0
        hour_discount = round(timed_hours * hourly_rate, 2)

        # Descuentos manuales registrados desde la pestaña "Descuentos".
        manual_discount = 0.0
        for d in conn.execute(
            """SELECT amount FROM discounts
               WHERE employee_id=? AND work_date BETWEEN ? AND ?""",
            (eid, start, end),
        ).fetchall():
            manual_discount += float(d["amount"] or 0)
        manual_discount = round(manual_discount, 2)

        if grp == GROUP_PLANT:
            billed_days = plant_days
            discount_day = round(unpaid_days * min_daily, 2)
            transport_discount = round(non_bonus_days * transport_daily, 2)
            emp_bonus = emp_bonus_monthly(emp, month)
            bonus_discount = round(non_bonus_days * round(emp_bonus / 30.0, 2), 2)
            discount_money = round(discount_day + transport_discount + bonus_discount + hour_discount + manual_discount, 2)
            base_salary = round(plant_days * min_daily, 2)
            # Auxilio y bono se prorratean por los dias efectivamente facturados
            # como planta (30 dias = mes completo; 15 = quincena).
            transport_total = round(
                transport_monthly * (plant_days / 30.0) - transport_discount, 2)
            contractual_bonus = round(
                emp_bonus * (plant_days / 30.0) - bonus_discount, 2)
            manual_bonus = round(float(bonus_map.get(eid, 0) or 0), 2)
            # Salud/pension se descuentan sobre todos los dias facturados de la quincena,
            # incluso los no pagados, para que el neto baje exactamente el dia completo.
            ibc_days = plant_days
            health_discount = round(ibc_days * health_daily, 2)
            pension_discount = round(ibc_days * pension_daily, 2)
            net = round(base_salary - discount_day + transport_total + contractual_bonus +
                        manual_bonus + festive_amount - health_discount - pension_discount -
                        hour_discount - manual_discount, 2)
            payable_days = int(plant_days)
        else:
            billed_days = float(payable_days)
            discount_day = 0.0
            transport_discount = 0.0
            bonus_discount = 0.0
            discount_money = round(hour_discount + manual_discount, 2)
            base_salary = round(payable_days * daily, 2)
            transport_total = 0.0
            contractual_bonus = 0.0
            manual_bonus = round(float(bonus_map.get(eid, 0) or 0), 2)
            health_discount = 0.0
            pension_discount = 0.0
            net = round(base_salary + manual_bonus + festive_amount - hour_discount - manual_discount, 2)

        bonus_total = round(contractual_bonus + manual_bonus, 2)
        suspension_days = len(sanction_dates) + sanction_extra_days
        other_hours = max(0.0, discounted_hours - unpaid_leave_hours - unjustified_hours)

        row = {
            "n": None, "employee_id": eid, "code": emp["code"],
            "employee": emp["full_name"], "status": emp["status"],
            "group": grp, "pay_group": grp, "position": emp["position"],
            "days_worked": days_worked, "payable_days": payable_days,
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
            "transport_total": transport_total, "base_salary": base_salary, "net": net,
            "daily_salary": daily, "manual_discount": manual_discount,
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
            "sancion": "Se descuenta el dia completo segun el grupo del empleado mas 1 dia adicional por bloque/sancion.",
            "bono": "No prestacional: no suma para IBC, salud ni pension.",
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
    conn.close()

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

    # Renuncias y bajas: se muestran como novedad en la quincena de la fecha de retiro.
    for e in emp_rows:
        tdate = e["termination_date"]
        if not tdate or tdate < start or tdate > end:
            continue
        reason = (e["termination_reason"] or "Baja").strip()
        low = reason.lower()
        ttype = "Renuncia" if ("renuncia" in low or "retiro" in low or "voluntari" in low) else "Baja"
        grp = e["pay_group"] or group_for_position(e["position"])
        details.append({
            "id": None, "employee_id": e["id"], "date": tdate,
            "updated_by_name": "", "edited_at": "",
            "full_name": e["full_name"], "code": e["code"], "position": e["position"],
            "pay_group": grp, "festive_bonus": 0.0,
            "employment_status": e["status"], "type": ttype,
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
        s = emp_stats.setdefault(e["id"], {
            "employee_id": e["id"], "code": e["code"],
            "full_name": e["full_name"], "position": e["position"],
            "status": e["status"], "pay_group": grp,
            "novelties": 0, "with_document": 0,
            "missing_document": 0, "discount_money": 0.0,
            "discounted_hours": 0.0, "discounted_days": 0.0,
            "counts": {}, "sanction_dates": [],
        })
        s["novelties"] += 1
        s["counts"][ttype] = s["counts"].get(ttype, 0) + 1

    details.sort(key=lambda r: (r.get("date") or "", r.get("full_name") or "", r.get("type") or ""))

    by_employee = []
    emp_by_id = {e["id"]: e for e in emp_rows}
    for e in emp_rows:
        s = emp_stats.get(e["id"])
        if not s or (s["novelties"] == 0 and e["status"] != "Activo"):
            continue
        dates = sorted(set(s.pop("sanction_dates")))
        blocks = 0
        prev = None
        for ds in dates:
            cur = date.fromisoformat(ds)
            if prev is None or (cur - prev).days != 1:
                blocks += 1
            prev = cur
        s["sanction_days_registered"] = len(dates)
        s["suspension_days_registered"] = len(dates)
        s["sanction_extra_days"] = blocks
        s["suspension_extra_days"] = blocks
        emp_full = emp_by_id.get(e["id"]) or e
        sanction_money = sum(employee_daily_package(emp_full, ds) for ds in dates)
        if blocks:
            sanction_money += blocks * employee_daily_package(
                emp_full, dates[-1] if dates else None
            )
        s["sanction_money"] = round(sanction_money, 2)
        s["suspension_days_total"] = len(dates) + blocks
        s["validation"] = ("Falta anexo" if s["missing_document"] else
                           "Con novedades" if s["novelties"] else "Sin novedad")
        s["discounted_hours"] = round(float(s.get("discounted_hours") or 0), 2)
        s["discounted_days"] = round(float(s.get("discounted_days") or 0), 2)
        by_employee.append(s)
        totals["suspension_extra_days"] += blocks

    totals["suspension_days_total"] = sum(x["suspension_days_total"] for x in by_employee)
    totals["sanction_money"] = round(sum(x["sanction_money"] for x in by_employee), 2)
    for k in list(totals):
        if isinstance(totals[k], float):
            totals[k] = round(totals[k], 2)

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
    text(margin, y[0], f"Periodo: {data['start']} a {data['end']} | Mes: {data['month']} | Periodo: {data['period']}")
    y[0] -= 14
    text(margin, y[0],
         "Desglose: dia + auxilio + bono. Salud y pension 4% sobre el minimo; bono no prestacional.", 8)
    y[0] -= 20

    cols = [
        ("Empleado", 120, "employee"),
        ("Dias", 24, "payable_days"),
        ("Desc.dia$", 48, "discount_day"),
        ("Auxilio$", 48, "discount_transport"),
        ("Bono$", 48, "discount_bonus"),
        ("Salud$", 45, "health_discount"),
        ("Pension$", 48, "pension_discount"),
        ("Dom.$", 48, "festive_bonus"),
        ("Desc.bruto$", 56, "discount_money"),
        ("EPS", 90, "eps"),
        ("Fondo de pensiones", 90, "pension_fund"),
        ("Sueldo$", 48, "base_salary"),
        ("Neto$", 48, "net"),
    ]
    total_w = sum(w for _, w, _ in cols)

    x = margin
    for name, w, _ in cols:
        text(x + 2, y[0], name, 7, True)
        x += w
    y[0] -= 4
    hline(margin, y[0], margin + total_w)
    y[0] -= 12

    for r in data["rows"]:
        eps_lines = pdf_wrap_two_lines(r.get("eps"))
        fund_lines = pdf_wrap_two_lines(r.get("pension_fund"))
        multiline = len(eps_lines) > 1 or len(fund_lines) > 1
        row_h = 18 if multiline else 12
        need(row_h + 2)
        y0 = y[0]
        x = margin
        for name, w, key in cols:
            if key == "employee":
                text(x + 2, y0, r.get("employee") or "-", 7)
            elif key == "payable_days":
                text(x + 2, y0, str(r[key]), 7)
            elif key == "eps":
                text(x + 2, y0, eps_lines[0], 6.2)
                if len(eps_lines) > 1:
                    text(x + 2, y0 - 7.2, eps_lines[1], 6.2)
            elif key == "pension_fund":
                text(x + 2, y0, fund_lines[0], 6.2)
                if len(fund_lines) > 1:
                    text(x + 2, y0 - 7.2, fund_lines[1], 6.2)
            else:
                text(x + 2, y0, money(r[key]), 7)
            x += w
        y[0] -= row_h

    need(16)
    y[0] -= 4
    hline(margin, y[0] + 10, margin + total_w)
    x = margin
    t = data["totals"]
    for name, w, key in cols:
        if key == "employee":
            val = "TOTALES"
        elif key in ("payable_days", "eps", "pension_fund"):
            val = ""
        else:
            val = money(t[key])
        text(x + 2, y[0], val, 7, True)
        x += w
    y[0] -= 20
    text(margin, y[0], "Detalle completo en el archivo Excel adjunto (nomina_*.xlsx).", 8)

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
        body = f"""
    <table class="items">
      <tr><th>Concepto</th><th class="num">Valor</th></tr>
      <tr><td>Días laborados en el periodo</td><td class="num">{days}</td></tr>
    </table>"""
    else:
        r = row
        devengos = [
            ("Sueldo básico", r["base_salary"]),
            ("Auxilio de transporte", r["transport_total"]),
            ("Bono no prestacional", r["contractual_bonus"]),
            ("Bono adicional", r["manual_bonus"]),
            ("Domingos y festivos trabajados", r["festive_bonus"]),
        ]
        hour = r["discount_money"] - r["discount_day"] - r["discount_transport"] - r["discount_bonus"] - r["manual_discount"]
        descuentos = [
            ("Salud (4%)", r["health_discount"]),
            ("Pensión (4%)", r["pension_discount"]),
            ("Días no pagados (faltas, permisos y sanciones)", r["discount_day"]),
            ("Retardos y salidas anticipadas", hour),
            ("Otros descuentos (préstamos, vales u otros)", r["manual_discount"]),
        ]
        total_dev = sum(v for _, v in devengos)
        total_desc = sum(v for _, v in descuentos)
        filas_dev = "".join(f"<tr><td>{h(k)}</td><td class='num'>{money_co(v)}</td></tr>" for k, v in devengos)
        filas_desc = "".join(f"<tr><td>{h(k)}</td><td class='num'>{money_co(v)}</td></tr>" for k, v in descuentos)
        body = f"""
    <p class="dias">Días pagados: <b>{days}</b> · Faltas injustificadas: <b>{r['unjustified_absence_days']}</b> · Días adicionales por sanción: <b>{r['sanction_extra_days']}</b></p>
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
