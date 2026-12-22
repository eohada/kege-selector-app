"""Unit tests for unified KEGE Informatics 19-21 triple tasks."""
from types import SimpleNamespace

from app.utils.kege_triple import (
    format_triple_answer,
    grade_triple_answer,
    is_kege_triple_task,
    parse_triple_answer,
)


def test_is_kege_triple_task_strict_scope():
    triple = SimpleNamespace(course_id=1, task_number=19, official_note='triple_19_21 (task_ids: 1, 2, 3)', answer='19: 10\n20: 20 30\n21: 40')
    assert is_kege_triple_task(triple) is True

    legacy_single_19 = SimpleNamespace(course_id=1, task_number=19, official_note=None, answer='49')
    assert is_kege_triple_task(legacy_single_19) is False

    math_19 = SimpleNamespace(course_id=3, task_number=19, official_note='triple_19_21', answer='19: 1\n20: 2\n21: 3')
    assert is_kege_triple_task(math_19) is False


def test_grade_triple_answer_partial_scores():
    expected = format_triple_answer('124', '127 128', '132')
    assert parse_triple_answer(expected) == {'19': '124', '20': '127 128', '21': '132'}

    r3 = grade_triple_answer(expected, {'19': '124', '20': '127  128', '21': '132'})
    assert r3['score'] == 3 and r3['max_score'] == 3 and r3['is_correct'] is True

    r2 = grade_triple_answer(expected, '19: 124\n20: 127 128\n21: 999')
    assert r2['score'] == 2 and r2['is_correct'] is False
    assert r2['details']['19']['is_correct'] is True
    assert r2['details']['20']['is_correct'] is True
    assert r2['details']['21']['is_correct'] is False

    r1 = grade_triple_answer(expected, {'19': '124', '20': '0', '21': '0'})
    assert r1['score'] == 1 and r1['is_correct'] is False

    r0 = grade_triple_answer(expected, {'19': '0', '20': '0', '21': '0'})
    assert r0['score'] == 0 and r0['is_correct'] is False


def test_legacy_single_answer_not_parsed_as_triple():
    assert parse_triple_answer('49') is None
    assert parse_triple_answer('12 15') is None
