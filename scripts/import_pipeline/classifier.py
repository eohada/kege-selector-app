"""Unified classifier for official EGE vs practice/unofficial tasks."""
from __future__ import annotations

import re

_OFFICIAL_INF_SOURCE_RE = re.compile(
    r'(фипи|openfipi|основная волна|досрочная|резерв|пересдача|демоверс|апробац|егкр|открытый вариант|крылов)',
    re.I,
)
_TRAINING_INF_SOURCE_RE = re.compile(r'(пробник|статград|\bрт\b|тренировочн)', re.I)
_CLUSTERING_RE = re.compile(r'(кластер|центроид|аномал|евклидов)', re.I)

_OFFICIAL_MATH_RE = re.compile(
    r'(фипи|mathege|мцнмо|открытый банк|основная волна|досрочная волна|резервная волна|демоверс|пересдач|егкр|ященко|егэ\s*20\d\d)',
    re.I,
)
_LARIN_RE = re.compile(r'(ларин|alexlarin)', re.I)
_STATGRAD_RE = re.compile(r'статград', re.I)


def classify_official(
    *,
    course_id: int,
    task_number: int,
    source_name: str | None,
    bank_origin: str | None,
    content_html: str | None,
    source_key: str | None = None,
) -> tuple[bool, str | None]:
    """Return (is_official, official_note)."""
    src = (source_name or '').strip()
    orig = (bank_origin or '').strip().lower()
    html = content_html or ''
    skey = (source_key or '').strip().lower()

    if course_id == 1:
        # #27 old non-clustering sequence/pair/triple tasks -> practice only
        if task_number == 27 and not _CLUSTERING_RE.search(html):
            return False, 'Устаревший прототип №27 (для практики)'

        # Explicit unofficial / author / practice sources
        if 'авторские' in src.lower() and 'кегэ' in src.lower():
            return False, 'Авторская задача КЕГЭ'
        if orig == 'manual' or not src or 'boostudy' in src.lower():
            return False, 'Авторское задание (для практики)'
        if _TRAINING_INF_SOURCE_RE.search(src):
            return False, 'Тренировочный вариант (не ФИПИ)'
        if 'решу егэ' in src.lower() or skey.startswith('sdamgia.'):
            if _OFFICIAL_INF_SOURCE_RE.search(src) or _OFFICIAL_INF_SOURCE_RE.search(html):
                return True, None
            # Check #12 Machine Turing (current EGE spec) vs old Editor
            if task_number == 12 and 'исполнитель редактор' in html.lower():
                return False, 'Старый прототип №12 Редактор (для практики)'
            return False, 'Практическая задача (РЕШУ ЕГЭ)'
        if _OFFICIAL_INF_SOURCE_RE.search(src):
            return True, None
        return False, 'Неофициальный источник (для практики)'

    if course_id == 3:
        if orig == 'manual' or not src:
            return False, 'Авторское задание (для практики)'
        if 'фипи' in src.lower() or 'mathege' in src.lower() or 'мцнмо' in src.lower():
            return True, None
        if 'решу егэ' in src.lower() or skey.startswith('sdamgia.'):
            if _LARIN_RE.search(html) or _LARIN_RE.search(src):
                return False, 'Вариант Ларина (для практики)'
            if _STATGRAD_RE.search(html) or _STATGRAD_RE.search(src):
                return False, 'СтатГрад (для практики)'
            if _OFFICIAL_MATH_RE.search(src) or _OFFICIAL_MATH_RE.search(html):
                return True, None
            return False, 'Тренировочная задача (не ФИПИ)'
        if _OFFICIAL_MATH_RE.search(src):
            return True, None
        return False, 'Тренировочная задача (не ФИПИ)'

    return True, None
