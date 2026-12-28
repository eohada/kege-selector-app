"""Git-versioned QA Test Case catalog loader & idempotent DB synchronizer (v3.34.0).

Source of truth: qa/test_cases/*.yaml
- Creates/updates TestCase & TestStep rows by stable unique `code`
- Preserves existing BugReport and QATestRunResult foreign keys (NEVER deletes rows)
- Safely marks legacy stub test cases (without `code`) as is_archived=True
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

try:
    import yaml as _yaml  # type: ignore
except ImportError:
    _yaml = None

from core.db_models import TestCase, TestStep, db, moscow_now
from app.qa.schema import ensure_qa_v333_schema

logger = logging.getLogger(__name__)

_ROOT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_CATALOG_DIR = _ROOT_DIR / "qa" / "test_cases"
VALID_PRIORITIES = frozenset({"P0", "P1", "P2", "P3"})


def _unquote_yaml_scalar(val: str) -> Any:
    s = val.strip()
    if s == "" or s in ("null", "~"):
        return ""
    if s.startswith("[") and s.endswith("]"):
        try:
            return json.loads(s)
        except Exception:
            inner = s[1:-1].strip()
            if not inner:
                return []
            return [p.strip().strip('"').strip("'") for p in inner.split(",") if p.strip()]
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        if s.startswith('"'):
            try:
                return json.loads(s)
            except Exception:
                return s[1:-1].replace('\\"', '"').replace("\\n", "\n")
        return s[1:-1].replace("''", "'")
    return s


def _parse_catalog_yaml_stdlib(text: str) -> list[dict[str, Any]]:
    """Minimal stdlib YAML parser for qa/test_cases/*.yaml when PyYAML is unavailable."""
    items: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    in_steps = False
    cur_step: dict[str, str] | None = None

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if indent == 0 and stripped.startswith("- "):
            cur = {"steps": []}
            items.append(cur)
            in_steps = False
            cur_step = None
            rest = stripped[2:].strip()
            if ":" in rest:
                k, _, v = rest.partition(":")
                cur[k.strip()] = _unquote_yaml_scalar(v)
        elif cur is not None and indent == 2:
            in_steps = False
            cur_step = None
            if ":" in stripped:
                k, _, v = stripped.partition(":")
                key = k.strip()
                if key == "steps":
                    in_steps = True
                    cur["steps"] = []
                else:
                    cur[key] = _unquote_yaml_scalar(v)
        elif cur is not None and in_steps and stripped.startswith("- "):
            cur_step = {}
            cur["steps"].append(cur_step)
            rest = stripped[2:].strip()
            if ":" in rest:
                k, _, v = rest.partition(":")
                cur_step[k.strip()] = str(_unquote_yaml_scalar(v))
        elif cur is not None and in_steps and cur_step is not None and ":" in stripped:
            k, _, v = stripped.partition(":")
            cur_step[k.strip()] = str(_unquote_yaml_scalar(v))
    return items


def load_catalog_yaml(catalog_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """Read all sorted YAML files in qa/test_cases/ and return normalized case dicts."""
    cdir = Path(catalog_dir) if catalog_dir else DEFAULT_CATALOG_DIR
    if not cdir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(cdir.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        raw = _yaml.safe_load(text) if _yaml is not None else _parse_catalog_yaml_stdlib(text)
        if not raw:
            continue
        if not isinstance(raw, list):
            raise ValueError(f"{path.name}: expected top-level YAML list of test cases")
        for idx, entry in enumerate(raw, 1):
            if not isinstance(entry, dict):
                raise ValueError(f"{path.name} item #{idx}: expected mapping")
            code = str(entry.get("code") or "").strip().upper()
            title = str(entry.get("title") or "").strip()
            module = str(entry.get("module") or "Общее").strip()
            priority = str(entry.get("priority") or "P2").strip().upper()
            if priority not in VALID_PRIORITIES:
                priority = "P2"
            role = str(entry.get("role") or "").strip().lower()
            start_url = str(entry.get("start_url") or entry.get("target_url") or "/dashboard").strip()
            sandbox_profile = str(entry.get("sandbox_profile") or "").strip()
            sandbox_preset = str(entry.get("sandbox_preset") or "").strip()
            preconditions = str(entry.get("preconditions") or "").strip()
            how_to_mark = str(entry.get("how_to_mark") or "").strip()
            affected = entry.get("affected_areas") or []
            if isinstance(affected, str):
                affected = [affected]
            steps_out: list[dict[str, str]] = []
            for s in (entry.get("steps") or []):
                if isinstance(s, dict):
                    steps_out.append({
                        "action": str(s.get("action") or s.get("action_text") or "").strip(),
                        "expected": str(s.get("expected") or s.get("expected_result") or "").strip(),
                        "watch_for": str(s.get("watch_for") or "").strip(),
                    })
            items.append({
                "code": code,
                "title": title,
                "module": module,
                "priority": priority,
                "role": role,
                "sandbox_profile": sandbox_profile,
                "sandbox_preset": sandbox_preset,
                "start_url": start_url,
                "preconditions": preconditions,
                "how_to_mark": how_to_mark,
                "affected_areas": [str(a).strip() for a in affected if str(a).strip()],
                "steps": steps_out,
                "source_file": path.name,
            })
    return items


def sync_qa_catalog(
    catalog_dir: Path | str | None = None,
    *,
    archive_legacy: bool = True,
) -> dict[str, Any]:
    """Idempotently sync qa/test_cases/*.yaml into test_cases + test_steps."""
    ensure_qa_v333_schema()
    items = load_catalog_yaml(catalog_dir)
    if not items:
        return {"created": 0, "updated": 0, "archived": 0, "total_yaml": 0, "active_total": 0}

    existing_by_code: dict[str, TestCase] = {}
    legacy_rows: list[TestCase] = []
    for row in TestCase.query.all():
        rc = (getattr(row, "code", None) or "").strip().upper()
        if rc:
            existing_by_code[rc] = row
        else:
            legacy_rows.append(row)

    seen_codes: set[str] = set()
    created = 0
    updated = 0
    now = moscow_now()

    for item in items:
        code = item["code"]
        if not code:
            raise ValueError(f"Missing `code` in {item['source_file']}: {item['title']}")
        if code in seen_codes:
            raise ValueError(f"Duplicate test case code `{code}` in catalog")
        seen_codes.add(code)

        tc = existing_by_code.get(code)
        affected_json = json.dumps(item["affected_areas"], ensure_ascii=False)
        if tc is None:
            tc = TestCase(
                code=code,
                title=item["title"][:300],
                description=item["preconditions"],
                area=item["module"][:100],
                priority=item["priority"],
                target_url=item["start_url"][:500],
                start_url=item["start_url"][:500],
                required_role=item["role"][:32] or None,
                sandbox_profile=item["sandbox_profile"][:64] or None,
                sandbox_preset=item["sandbox_preset"][:64] or None,
                preconditions=item["preconditions"],
                how_to_mark=item["how_to_mark"],
                affected_areas_json=affected_json,
                is_archived=False,
                source_file=item["source_file"][:255],
                status="ACTIVE",
                created_at=now,
                updated_at=now,
            )
            db.session.add(tc)
            db.session.flush()
            for idx, st in enumerate(item["steps"], 1):
                db.session.add(TestStep(
                    test_case_id=tc.id,
                    step_number=idx,
                    action_text=st["action"],
                    expected_result=st["expected"],
                    watch_for=st["watch_for"] or None,
                    is_completed=False,
                ))
            created += 1
        else:
            tc.title = item["title"][:300]
            tc.description = item["preconditions"]
            tc.area = item["module"][:100]
            tc.priority = item["priority"]
            tc.target_url = item["start_url"][:500]
            tc.start_url = item["start_url"][:500]
            tc.required_role = item["role"][:32] or None
            tc.sandbox_profile = item["sandbox_profile"][:64] or None
            tc.sandbox_preset = item["sandbox_preset"][:64] or None
            tc.preconditions = item["preconditions"]
            tc.how_to_mark = item["how_to_mark"]
            tc.affected_areas_json = affected_json
            tc.is_archived = False
            tc.source_file = item["source_file"][:255]
            if (tc.status or "").upper() == "ARCHIVED":
                tc.status = "ACTIVE"
            tc.updated_at = now

            # Update existing TestStep rows in place by step_number to preserve BugReport.test_step_id FKs
            cur_steps = {s.step_number: s for s in TestStep.query.filter_by(test_case_id=tc.id).all()}
            for idx, st in enumerate(item["steps"], 1):
                existing_step = cur_steps.pop(idx, None)
                if existing_step:
                    existing_step.action_text = st["action"]
                    existing_step.expected_result = st["expected"]
                    existing_step.watch_for = st["watch_for"] or None
                else:
                    db.session.add(TestStep(
                        test_case_id=tc.id,
                        step_number=idx,
                        action_text=st["action"],
                        expected_result=st["expected"],
                        watch_for=st["watch_for"] or None,
                        is_completed=False,
                    ))
            # Only delete orphaned trailing steps if no BugReport points to them
            if cur_steps:
                from core.db_models import BugReport
                for s_obj in cur_steps.values():
                    in_use = BugReport.query.filter_by(test_step_id=s_obj.id).first() is not None
                    if not in_use:
                        db.session.delete(s_obj)
            updated += 1

    archived = 0
    if archive_legacy:
        for row in legacy_rows:
            if not getattr(row, "is_archived", False):
                row.is_archived = True
                row.updated_at = now
                archived += 1
        for code, row in existing_by_code.items():
            if code not in seen_codes and not getattr(row, "is_archived", False):
                row.is_archived = True
                row.updated_at = now
                archived += 1

    db.session.commit()
    active_total = TestCase.query.filter(
        (TestCase.is_archived.is_(False)) | (TestCase.is_archived.is_(None))
    ).count()
    return {
        "created": created,
        "updated": updated,
        "archived": archived,
        "total_yaml": len(items),
        "active_total": active_total,
    }
