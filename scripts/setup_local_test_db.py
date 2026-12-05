"""
Создаёт локальную тестовую БД (SQLite) и заполняет её паком для визуального аудита.
Файл БД: data/boostudy_visual_test.sqlite

После запуска приложение будет обращаться к этой БД, если переменная DATABASE_URL
не задана (не задавайте её в .env для локальной разработки/тестов).

Запуск:
  BOOSTUDY_ALLOW_MUTATING_SCRIPTS=1 \
  BOOSTUDY_MUTATING_DATABASE_ALLOWLIST='sqlite:/absolute/path/data/boostudy_visual_test.sqlite' \
  BOOSTUDY_CONFIRM_MUTATING_DATABASE='sqlite:/absolute/path/data/boostudy_visual_test.sqlite' \
  python scripts/setup_local_test_db.py
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
test_db_path = Path(root_dir) / "data" / "boostudy_visual_test.sqlite"
test_db_uri = f"sqlite:///{test_db_path}"

from app import create_app
from scripts.safety_gate import require_configured_mutation_target
import importlib.util
_spec = importlib.util.spec_from_file_location(
    "seed_visual_audit_pack",
    os.path.join(root_dir, "scripts", "seed_visual_audit_pack.py"),
)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
run_seed = _mod.run_seed

def main():
    require_configured_mutation_target(test_db_uri, script_name="setup_local_test_db.py")
    test_db_path.parent.mkdir(parents=True, exist_ok=True)
    app = create_app({"SQLALCHEMY_DATABASE_URI": test_db_uri, "TESTING": True})
    with app.app_context():
        code = run_seed(app, root_dir=root_dir, write_ids_file=True)
    if code == 0:
        print()
        print(f"Тестовая БД: {test_db_path}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
