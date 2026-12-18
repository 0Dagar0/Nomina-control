# -*- coding: utf-8 -*-
"""Importa empleados desde listado_personal.xlsx a la base de datos del programa."""
import os
import sqlite3
import sys
from datetime import datetime

import openpyxl

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import app

EXCEL = os.path.join(os.path.dirname(BASE), "listado_personal.xlsx")

DATE_FORMATS = ["%d/%m/%Y", "%Y-%m-%d", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"]


def parse_date(v):
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    s = str(v).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    # try excel serial? no
    return None


def clean_phone(v):
    if v is None:
        return None
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
    return str(v).strip()


def clean_text(v):
    if v is None:
        return None
    s = str(v).strip()
    return s if s else None


def import_sheet(conn, ws, status, term_reason=None):
    inserted = 0
    skipped = 0
    for r in range(2, ws.max_row + 1):
        nombres = clean_text(ws.cell(row=r, column=2).value)
        apellidos = clean_text(ws.cell(row=r, column=3).value)
        if not nombres and not apellidos:
            continue
        full_name = " ".join([x for x in [nombres, apellidos] if x])
        doc = clean_text(ws.cell(row=r, column=5).value)
        code = doc if doc else str(ws.cell(row=r, column=1).value or "")
        cargo = clean_text(ws.cell(row=r, column=7).value)
        hire = parse_date(ws.cell(row=r, column=8).value)
        phone = clean_phone(ws.cell(row=r, column=9).value)
        doc_type = clean_text(ws.cell(row=r, column=4).value)
        lugar = clean_text(ws.cell(row=r, column=6).value)

        # avoid duplicates by document number
        if doc:
            exists = conn.execute("SELECT id FROM employees WHERE id_number=?", (doc,)).fetchone()
            if exists:
                skipped += 1
                continue

        notes = f"Importado desde listado_personal.xlsx ({ws.title})."
        if lugar:
            notes += f" Lugar expedicion: {lugar}."
        if doc_type:
            notes += f" Tipo doc: {doc_type}."

        term_date = datetime.now().date().isoformat() if status == "Inactivo" else None
        reason = term_reason if status == "Inactivo" else None

        cur = conn.execute("""
            INSERT INTO employees (code, full_name, position, hire_date, daily_salary, workday_hours,
            rest_day, status, termination_date, termination_reason, id_number, phone,
            emergency_contact, emergency_phone, notes, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            code, full_name, cargo, hire, 0.0, 12.0, None, status, term_date, reason, doc, phone,
            None, None, notes, app.now_iso(), app.now_iso()
        ))
        eid = cur.lastrowid
        conn.execute("INSERT INTO history (entity_type, entity_id, action, details, created_at) VALUES (?,?,?,?,?)",
                     ("employee", eid, "import", f"Importado ({status}) desde {ws.title}: {full_name}", app.now_iso()))
        inserted += 1
    return inserted, skipped


def main():
    if not os.path.isfile(EXCEL):
        print("No se encontró", EXCEL)
        sys.exit(1)
    app.init_db()
    conn = app.get_conn()
    wb = openpyxl.load_workbook(EXCEL, data_only=True)
    total_ins = 0
    total_skip = 0
    if "listado_personal" in wb.sheetnames:
        ws = wb["listado_personal"]
        ins, skip = import_sheet(conn, ws, "Activo")
        print(f"listado_personal (activos): insertados={ins}, omitidos por duplicado={skip}")
        total_ins += ins; total_skip += skip
    if "Retirados" in wb.sheetnames:
        ws = wb["Retirados"]
        ins, skip = import_sheet(conn, ws, "Inactivo", "Retirado (importado)")
        print(f"Retirados (inactivos): insertados={ins}, omitidos por duplicado={skip}")
        total_ins += ins; total_skip += skip
    conn.commit()
    conn.close()
    print(f"TOTAL: insertados={total_ins}, omitidos={total_skip}")


if __name__ == "__main__":
    main()
