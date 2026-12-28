#!/usr/bin/env python3
"""Strict validator for git-versioned QA catalog (qa/test_cases/*.yaml).

Checks:
- >= 530 unique active test cases (Modules 1-20)
- 0 duplicate `code` and 0 duplicate `title`
- non-empty `preconditions`, `how_to_mark`, `role`, `priority` in {P0,P1,P2,P3}
- len(steps) >= 3, every step has `action` and `expected` (>= 12 chars)
- every `start_url` matches a real route in Flask app.url_map
- 01_auth_onboarding.yaml does not use vague password prompts without the real sandbox password
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.qa.catalog_sync import VALID_PRIORITIES, load_catalog_yaml

MIN_CASES = 530
MIN_MODULES = 20
MIN_STEP_LEN = 12
SANDBOX_PW_MARKER = os.environ.get("SANDBOX_DEFAULT_PASSWORD") or "SandboxQA!2026"


def _url_exists(adapter, raw_url: str) -> bool:
    path = urlsplit(raw_url).path or "/"
    try:
        adapter.match(path, method="GET")
        return True
    except Exception:
        pass
    # Also accept POST-only/any-method routes (e.g. internal endpoints verified via GET-less match)
    try:
        adapter.match(path)
        return True
    except Exception:
        return False


def validate_catalog(catalog_dir: Path | None = None, *, app: Any | None = None, min_cases: int = MIN_CASES) -> dict[str, Any]:
    items = load_catalog_yaml(catalog_dir)
    errors: list[str] = []
    seen_codes: set[str] = set()
    seen_titles: set[str] = set()
    modules: dict[str, int] = {}

    if app is None:
        os.environ.setdefault("FLASK_ENV", "testing")
        os.environ.setdefault("TESTING", "1")
        from app import create_app
        app = create_app()
    adapter = app.url_map.bind("sandbox.boostudy.ru")

    for item in items:
        code = item["code"]
        title = item["title"]
        src = item["source_file"]
        ref = f"{src}:{code or title[:30]}"

        if not code:
            errors.append(f"{ref}: missing code")
        elif code in seen_codes:
            errors.append(f"{ref}: duplicate code '{code}'")
        seen_codes.add(code)

        norm_title = " ".join(title.lower().split())
        if not norm_title:
            errors.append(f"{ref}: missing title")
        elif norm_title in seen_titles:
            errors.append(f"{ref}: duplicate title '{title}'")
        seen_titles.add(norm_title)

        if item["priority"] not in VALID_PRIORITIES:
            errors.append(f"{ref}: invalid priority '{item['priority']}'")
        if not item["role"]:
            errors.append(f"{ref}: missing role")
        if not item["preconditions"]:
            errors.append(f"{ref}: empty preconditions")
        if not item["how_to_mark"]:
            errors.append(f"{ref}: empty how_to_mark")

        start_url = item["start_url"]
        if not start_url or not start_url.startswith("/"):
            errors.append(f"{ref}: invalid start_url '{start_url}'")
        elif not _url_exists(adapter, start_url):
            errors.append(f"{ref}: start_url '{start_url}' not found in app.url_map")

        steps = item["steps"]
        if len(steps) < 3:
            errors.append(f"{ref}: fewer than 3 steps ({len(steps)})")
        for idx, st in enumerate(steps, 1):
            if len(st["action"]) < MIN_STEP_LEN:
                errors.append(f"{ref} step {idx}: action too short ({len(st['action'])} chars)")
            if len(st["expected"]) < MIN_STEP_LEN:
                errors.append(f"{ref} step {idx}: expected too short ({len(st['expected'])} chars)")
            if src == "01_auth_onboarding.yaml":
                act_low = st["action"].lower()
                if ("пароль от песочницы" in act_low or "корректный пароль" in act_low) and SANDBOX_PW_MARKER not in st["action"]:
                    errors.append(f"{ref} step {idx}: vague password prompt without explicit '{SANDBOX_PW_MARKER}'")

        modules[item["module"]] = modules.get(item["module"], 0) + 1

    if len(items) < min_cases:
        errors.append(f"Total catalog size {len(items)} < required {min_cases}")
    if len(modules) < MIN_MODULES:
        errors.append(f"Total modules {len(modules)} < required {MIN_MODULES}")

    return {
        "ok": len(errors) == 0,
        "total": len(items),
        "modules": modules,
        "errors": errors,
    }


def main() -> int:
    res = validate_catalog()
    print(f"QA Catalog Validation: total={res['total']}, modules={len(res['modules'])}, ok={res['ok']}")
    for m, cnt in sorted(res["modules"].items()):
        print(f"  - {m}: {cnt}")
    if res["errors"]:
        print(f"\nERRORS ({len(res['errors'])}):")
        for e in res["errors"][:50]:
            print(f"  ! {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
