#!/usr/bin/env python3
"""Idempotently sync qa/test_cases/*.yaml into the active database."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import create_app
from app.qa.catalog_sync import sync_qa_catalog


def main() -> int:
    app = create_app()
    with app.app_context():
        res = sync_qa_catalog(archive_legacy=True)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
