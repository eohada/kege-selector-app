"""Helpers for unified KEGE Informatics 19-21 triple tasks and independent 0-3 grading."""
from __future__ import annotations

import re

_TRIPLE_LINE_RE = re.compile(r"^\s*(19|20|21)\s*[:=]\s*(.*)$")


def is_kege_triple_task(task) -> bool:
    """Strict check: only KEGE Informatics (course_id=1) task_number=19 merged triples."""
    if getattr(task, "course_id", None) != 1 or getattr(task, "task_number", None) != 19:
        return False
    note = str(getattr(task, "official_note", "") or "")
    ans = str(getattr(task, "answer", "") or "")
    return "triple_19_21" in note or bool(parse_triple_answer(ans))


def is_triple_19_21_task(task) -> bool:
    return is_kege_triple_task(task)


def format_triple_answer(ans19: str, ans20: str, ans21: str) -> str:
    return f"19: {(ans19 or '').strip()}\n20: {(ans20 or '').strip()}\n21: {(ans21 or '').strip()}"


def parse_triple_answer(raw: str | None) -> dict[str, str] | None:
    if not raw:
        return None
    parts: dict[str, str] = {}
    for line in str(raw).splitlines():
        m = _TRIPLE_LINE_RE.match(line)
        if m:
            parts[m.group(1)] = m.group(2).strip()
    if {"19", "20", "21"}.issubset(parts.keys()):
        return parts
    return None


def _normalize_single_answer(value: str | None) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).lower().replace(",", ".")


def grade_triple_answer(expected_raw: str, user_raw: str | dict[str, str]) -> dict:
    """Independently grade each of 19, 20, 21 (0-3 points, 1 point each)."""
    expected = parse_triple_answer(expected_raw) or {}
    if isinstance(user_raw, dict):
        submitted = {k: str(user_raw.get(k, "") or "") for k in ("19", "20", "21")}
    else:
        parsed = parse_triple_answer(user_raw)
        submitted = parsed if parsed else {"19": "", "20": "", "21": ""}
    details: dict[str, dict] = {}
    score = 0
    for key in ("19", "20", "21"):
        exp_norm = _normalize_single_answer(expected.get(key))
        sub_norm = _normalize_single_answer(submitted.get(key))
        ok = bool(exp_norm) and sub_norm == exp_norm
        if ok:
            score += 1
        details[key] = {
            "expected": expected.get(key, ""),
            "submitted": submitted.get(key, "").strip(),
            "is_correct": ok,
        }
    return {"score": score, "max_score": 3, "is_correct": score == 3, "details": details}
