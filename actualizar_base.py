r"""Actualiza (migra) una base local al esquema vigente de la aplicacion.

Uso:
    py -3.14 actualizar_base.py                  # migra .\control_horario.db (junto a este script)
    py -3.14 actualizar_base.py <ruta_db>        # migra otra base (p. ej. la copia de P:)
    py -3.14 actualizar_base.py <ruta_db> --sin-respaldo

- Antes de migrar crea un respaldo en ..\respaldos\control_horario_AAAAMMDD-HHMMSS.db
  (se puede omitir con --sin-respaldo).
- Ejecuta app.init_db(): crea tablas y columnas nuevas (payroll_values, holidays,
  employment_periods, loans, loan_installments, loan_payments, history.user_id, ...)
  y migra las vinculaciones de los empleados existentes. No borra datos.
- Verifica PRAGMA integrity_check y compara los conteos de tablas clave antes/despues.
"""
import datetime
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
NO_BACKUP = "--sin-respaldo" in sys.argv
TARGET = os.path.abspath(ARGS[0] if ARGS else os.path.join(HERE, "control_horario.db"))

KEY_TABLES = [
    "employees", "attendance", "users", "history", "payroll_values", "holidays",
    "employment_periods", "loans", "loan_installments", "loan_payments",
]


def snapshot(path):
    conn = sqlite3.connect(path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    snap = {}
    for t in KEY_TABLES:
        snap[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] if t in tables else None
    snap["_integrity"] = conn.execute("PRAGMA integrity_check").fetchone()[0]
    snap["_history_user_id"] = any(r[1] == "user_id" for r in conn.execute("PRAGMA table_info(history)"))
    conn.close()
    return snap


def main():
    if not os.path.isfile(TARGET):
        print("ERROR: no existe la base:", TARGET)
        return 1
    before = snapshot(TARGET)
    print("Base:", TARGET)
    print("Antes:", before)

    if not NO_BACKUP:
        backup_dir = os.path.normpath(os.path.join(HERE, "..", "respaldos"))
        os.makedirs(backup_dir, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = os.path.join(backup_dir, f"control_horario_{stamp}.db")
        src = sqlite3.connect(TARGET)
        dst = sqlite3.connect(backup_path)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        print("Respaldo:", backup_path)

    os.environ["ASISTENCIA_DB"] = TARGET
    sys.path.insert(0, HERE)
    import app  # noqa: E402
    app.init_db()

    after = snapshot(TARGET)
    print("Despues:", after)
    preserved = all(
        before[t] is None or (after[t] is not None and after[t] >= before[t])
        for t in ("employees", "attendance", "users")
    )
    ok = (after["_integrity"] == "ok" and after["_history_user_id"]
          and after["employment_periods"] is not None and after["loans"] is not None
          and after["payroll_values"] is not None and after["holidays"] is not None
          and preserved)
    print("RESULTADO:", "OK - base actualizada al esquema vigente" if ok else "REVISAR - la base no quedo como se esperaba")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
