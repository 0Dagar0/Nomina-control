# -*- coding: utf-8 -*-
"""Actualiza masivamente el sueldo (y jornada/auxilio) de empleados por cargo.

Ejemplos:
  python actualizar_sueldo_por_cargo.py --cargo "Auxiliar de Bodega" --sueldo-diario 90000
  python actualizar_sueldo_por_cargo.py --cargo "Conductor" --sueldo-diario 120000 --jornada 12 --auxilio 0
  python actualizar_sueldo_por_cargo.py --cargo "Auxiliar de Bodega" --sueldo-diario 58363.50 --jornada 8 --auxilio 249095 --solo-activos
"""
import argparse
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import app


def main():
    parser = argparse.ArgumentParser(description="Actualizacion masiva de sueldo por cargo")
    parser.add_argument("--cargo", required=True, help="Nombre exacto del cargo")
    parser.add_argument("--sueldo-diario", type=float, required=True, help="Sueldo diario a asignar")
    parser.add_argument("--jornada", type=float, default=None, help="Jornada en horas/dia (opcional)")
    parser.add_argument("--auxilio", type=float, default=None, help="Auxilio de transporte mensual (opcional)")
    parser.add_argument("--solo-activos", action="store_true", help="Solo empleados con estado Activo")
    args = parser.parse_args()

    app.init_db()
    conn = app.get_conn()
    sql = "SELECT id, full_name, status FROM employees WHERE position=?"
    params = [args.cargo]
    if args.solo_activos:
        sql += " AND status='Activo'"
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        print(f"No se encontraron empleados con cargo '{args.cargo}'.")
        conn.close()
        return

    updated = 0
    for r in rows:
        sets = ["daily_salary=?", "updated_at=?"]
        vals = [args.sueldo_diario, app.now_iso()]
        if args.jornada is not None:
            sets.append("workday_hours=?")
            vals.append(args.jornada)
        if args.auxilio is not None:
            sets.append("transport_allowance=?")
            vals.append(args.auxilio)
        vals.append(r["id"])
        conn.execute(f"UPDATE employees SET {', '.join(sets)} WHERE id=?", vals)
        conn.execute("INSERT INTO history (entity_type, entity_id, action, details, created_at) VALUES (?,?,?,?,?)",
                     ("employee", r["id"], "bulk_update",
                      f"Actualizacion masiva por cargo '{args.cargo}': sueldo diario {args.sueldo_diario}", app.now_iso()))
        updated += 1
        print(f"  actualizado: {r['full_name']} (id {r['id']}, estado {r['status']})")

    conn.commit()
    conn.close()
    print(f"\nTotal actualizados: {updated}")


if __name__ == "__main__":
    main()
