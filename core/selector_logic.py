from .db_models import db, Tasks, UsageHistory, SkippedTasks, BlacklistTasks, moscow_now
from sqlalchemy import text


def _active_seen_params():
    now = moscow_now().replace(tzinfo=None)
    month_index = now.month - 3
    year = now.year + month_index // 12
    month = month_index % 12 + 1
    import calendar
    cutoff_day = min(now.day, calendar.monthrange(year, month)[1])
    return {'seen_now': now, 'legacy_seen_after': now.replace(year=year, month=month, day=cutoff_day)}


ACTIVE_SEEN_SQL = "(STS.expires_at > :seen_now OR (STS.expires_at IS NULL AND STS.normal_use_count > 0 AND STS.last_seen_at >= :legacy_seen_after))"


# NOTE: UsageHistory and SkippedTasks are deprecated legacy tables kept as read-only history.
# Task anti-repeat filtering is strictly per-student via StudentTaskSeen (see app/task_bank/exposure.py).
_EXCLUDED_INGEST_STATUSES_SQL = (
    "('retired_2027', 'duplicate', 'needs_reclass', 'needs_reclassification', "
    "'demo_2027_exp', 'demo_2027_experimental')"
)


def _tasks_active_sql_fragment():
    """Фрагмент AND ... для сырого SQL: только активные и допущенные строки банка (is_active + ingest_status)."""
    try:
        dialect = db.engine.dialect.name
    except Exception:
        dialect = 'sqlite'
    status_sql = f" AND (T.ingest_status IS NULL OR T.ingest_status NOT IN {_EXCLUDED_INGEST_STATUSES_SQL})"
    if dialect == 'postgresql':
        return ' AND (T.is_active IS TRUE)' + status_sql
    return ' AND (IFNULL(T.is_active, 1) != 0)' + status_sql


def _recipient_exclusion_sql(recipient_ids, params_extra: dict) -> str:
    """Формирует SQL-исключение по активным StudentTaskSeen для списка recipient_ids (PG + SQLite)."""
    if not recipient_ids:
        return ''
    try:
        rids = sorted({int(x) for x in recipient_ids if x is not None})
    except (TypeError, ValueError):
        return ''
    if not rids:
        return ''
    params_extra.update(_active_seen_params())
    placeholders = []
    for idx, rid in enumerate(rids):
        key = f'rec_sid_{idx}'
        params_extra[key] = rid
        placeholders.append(f':{key}')
    in_clause = ', '.join(placeholders)
    return (
        ' AND T.task_id NOT IN ('
        'SELECT STS.task_id FROM "StudentTaskSeen" AS STS '
        f'WHERE STS.student_id IN ({in_clause}) AND {ACTIVE_SEEN_SQL})'
    )


# Импорт для подзапроса «уже в работах у учеников» (избегаем циклического импорта через text/SQL)
def get_task_ids_in_assignments_for_students(student_ids):
    """
    Возвращает множество task_id, которые уже встречаются в работах (Assignments),
    назначенных хотя бы одному из переданных учеников.
    Используется для фильтрации генератора и подсказок при ручном/шаблонном выборе.
    """
    if not student_ids:
        return set()
    try:
        ids = [int(x) for x in student_ids if x is not None]
    except (TypeError, ValueError):
        return set()
    if not ids:
        return set()
    q = text("""
        SELECT DISTINCT AT.task_id
        FROM "AssignmentTasks" AS AT
        JOIN "Submissions" AS S ON S.assignment_id = AT.assignment_id
        WHERE S.student_id = ANY(:student_ids)
    """)
    try:
        rows = db.session.execute(q, {'student_ids': ids}).fetchall()
        return {r[0] for r in rows}
    except Exception:
        return set() 

def _looks_like_pg_sequence_problem(error):  # Определяем по тексту ошибки, что это сбитая sequence в PostgreSQL
    msg = str(error)  # Приводим исключение к строке для простого анализа
    return (  # Возвращаем True, если похоже на дубликат PK из-за sequence
        'psycopg2.errors.UniqueViolation' in msg  # Типовая сигнатура psycopg2 для unique violation
        and 'duplicate key value violates unique constraint' in msg  # Текст PostgreSQL про дубликат ключа
        and '_pkey' in msg  # Указывает, что упали на primary key
    )  # Конец условия

def _fix_pg_serial_sequence(table_name, pk_column):  # Поднимаем sequence для SERIAL/IDENTITY, чтобы nextval не выдавал занятый id
    try:  # Пытаемся починить sequence без падения всего запроса
        db.session.execute(  # Выполняем SQL в рамках текущей транзакции
            text(  # Используем text() для корректного выполнения сырого SQL
                f"SELECT setval(pg_get_serial_sequence('{table_name}', '{pk_column}'), "  # Находим sequence по таблице+колонке
                f"COALESCE((SELECT MAX(\"{pk_column}\") FROM {table_name}), 0), "  # Ставим текущий max(pk) или 0
                f"true)"  # is_called=true => следующий nextval вернёт max+1
            )  # Конец SQL
        )  # Конец execute
        db.session.commit()  # Коммитим фиксацию sequence
        return True  # Сообщаем, что починили
    except Exception:  # Если не удалось (например, не Postgres), не ломаем логику
        db.session.rollback()  # Откатываем возможные изменения
        return False  # Сообщаем, что починить не удалось

def _official_filter_sql(official_filter: str | None) -> str:
    """SQL-условие по флагу is_official (all | official | unofficial)."""
    val = str(official_filter or 'all').strip().lower()
    try:
        dialect = db.engine.dialect.name
    except Exception:
        dialect = 'sqlite'
    if val == 'official':
        return ' AND (T.is_official IS TRUE)' if dialect == 'postgresql' else ' AND (IFNULL(T.is_official, 1) != 0)'
    if val == 'unofficial':
        return ' AND (T.is_official IS FALSE)' if dialect == 'postgresql' else ' AND (IFNULL(T.is_official, 1) = 0)'
    return ''


def get_unique_tasks(task_type, limit_count, use_skipped=False, student_id=None, recipient_ids=None, course_id=None, official_filter='all'):
    """Per-student unique task selection via StudentTaskSeen (global UsageHistory/SkippedTasks removed).
    recipient_ids: исключать задания с активной блокировкой у этих учеников.
    course_id: фильтр по программе подготовки (ExamCourse).
    official_filter: 'all' | 'official' | 'unofficial'.
    use_skipped: сохранён для обратной совместимости сигнатуры."""
    del use_skipped
    course_filter = ""
    params_extra = {}
    assign_excl = _recipient_exclusion_sql(recipient_ids, params_extra)
    if course_id:
        course_filter = ' AND T.course_id = :course_id'
        params_extra['course_id'] = course_id

    active_sql = _tasks_active_sql_fragment()
    official_sql = _official_filter_sql(official_filter)
    student_excl = ""
    if student_id:
        params_extra.update(_active_seen_params())
        params_extra['student_id'] = int(student_id)
        student_excl = (
            ' AND T.task_id NOT IN ('
            'SELECT STS.task_id FROM "StudentTaskSeen" AS STS '
            f'WHERE STS.student_id = :student_id AND {ACTIVE_SEEN_SQL})'
        )

    params = {'task_type': task_type, 'limit_count': limit_count, **params_extra}
    sql_query = text(f"""
        SELECT T.task_id
        FROM "Tasks" AS T
        WHERE T.task_number = :task_type
            {active_sql}
            {official_sql}
            AND T.task_id NOT IN (SELECT task_fk FROM "BlacklistTasks")
            {student_excl}
            {assign_excl}
            {course_filter}
        ORDER BY RANDOM()
        LIMIT :limit_count
    """)
    result = db.session.execute(sql_query, params)

    result_rows = list(result)
    if not result_rows:
        return []

    task_ids = [row.task_id for row in result_rows]
    tasks_dict = {task.task_id: task for task in Tasks.query.filter(Tasks.task_id.in_(task_ids)).all()}
    tasks = [tasks_dict[tid] for tid in task_ids if tid in tasks_dict]
    return tasks

def get_next_unique_task(task_type, use_skipped=False, student_id=None, lesson_tag=None, recipient_ids=None, course_id=None, official_filter='all'):
    """
    Возвращает одно следующее уникальное задание по условиям (или None).
    Анти-повторы работают строго per-student через StudentTaskSeen (глобальные UsageHistory/SkippedTasks убраны).
    recipient_ids: список student_id — исключать задания с активной блокировкой у этих учеников.
    course_id: фильтр по программе подготовки (ExamCourse).
    official_filter: 'all' | 'official' | 'unofficial'.
    use_skipped, lesson_tag: сохранены для обратной совместимости сигнатуры.
    """
    del use_skipped, lesson_tag
    params = {'task_type': task_type}
    assign_excl = _recipient_exclusion_sql(recipient_ids, params)

    course_filter = ""
    if course_id:
        course_filter = " AND T.course_id = :course_id"
        params['course_id'] = course_id

    active_sql = _tasks_active_sql_fragment()
    official_sql = _official_filter_sql(official_filter)
    student_excl = ""
    if student_id:
        params['student_id'] = int(student_id)
        params.update(_active_seen_params())
        student_excl = (
            ' AND T.task_id NOT IN ('
            'SELECT STS.task_id FROM "StudentTaskSeen" AS STS '
            f'WHERE STS.student_id = :student_id AND {ACTIVE_SEEN_SQL})'
        )

    sql_query = text(f"""
        SELECT T.task_id
        FROM "Tasks" AS T
        WHERE T.task_number = :task_type
            {active_sql}
            {official_sql}
            AND T.task_id NOT IN (SELECT task_fk FROM "BlacklistTasks")
            {student_excl}
            {assign_excl}
            {course_filter}
        ORDER BY RANDOM()
        LIMIT 1
    """)

    row = db.session.execute(sql_query, params).fetchone()
    if not row:
        return None

    return Tasks.query.filter_by(task_id=row.task_id).first()

def record_usage(task_ids, session_tag=None, _retry=False):  # _retry нужен для одного безопасного повтора после фикса sequence
    if not task_ids:
        return
    try:
        existing_ids = {row.task_fk for row in UsageHistory.query.filter(UsageHistory.task_fk.in_(task_ids)).all()}
        new_records = [UsageHistory(task_fk=task_id, date_issued=moscow_now(), session_tag=session_tag) for task_id in task_ids if task_id not in existing_ids]
        if new_records:
            db.session.add_all(new_records)
            db.session.commit()
    except Exception as e:
        db.session.rollback()
        if (not _retry) and _looks_like_pg_sequence_problem(e):  # Если это похоже на сбитую sequence и мы ещё не ретраили
            fixed = _fix_pg_serial_sequence('"UsageHistory"', 'usage_id')  # Чиним sequence для UsageHistory.usage_id
            if fixed:  # Если успешно починили
                return record_usage(task_ids, session_tag=session_tag, _retry=True)  # Повторяем вставку ровно один раз
        raise

def record_skipped(task_ids, session_tag=None):
    if not task_ids:
        return
    try:
        existing_ids = {row.task_fk for row in SkippedTasks.query.filter(SkippedTasks.task_fk.in_(task_ids)).all()}
        new_records = [SkippedTasks(task_fk=task_id, date_skipped=moscow_now(), session_tag=session_tag) for task_id in task_ids if task_id not in existing_ids]
        if new_records:
            db.session.add_all(new_records)
            db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise

def record_blacklist(task_ids, reason=None):
    if not task_ids:
        return
    try:
        existing_ids = {row.task_fk for row in BlacklistTasks.query.filter(BlacklistTasks.task_fk.in_(task_ids)).all()}
        new_records = [BlacklistTasks(task_fk=task_id, date_added=moscow_now(), reason=reason) for task_id in task_ids if task_id not in existing_ids]
        if new_records:
            db.session.add_all(new_records)
            db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise

def reset_history(task_type=None):
    query = UsageHistory.query

    if task_type:
        query = query.join(Tasks).filter(Tasks.task_number == task_type)

    query.delete(synchronize_session=False)
    db.session.commit()

def reset_skipped(task_type=None):
    query = SkippedTasks.query

    if task_type:
        query = query.join(Tasks).filter(Tasks.task_number == task_type)

    query.delete(synchronize_session=False)
    db.session.commit()

def reset_blacklist(task_type=None):
    query = BlacklistTasks.query

    if task_type:
        query = query.join(Tasks).filter(Tasks.task_number == task_type)

    query.delete(synchronize_session=False)
    db.session.commit()

def get_accepted_tasks(task_type=None):
    query = db.session.query(Tasks).join(UsageHistory)

    if task_type:
        query = query.filter(Tasks.task_number == task_type)

    return query.order_by(UsageHistory.date_issued.desc()).all()

def get_skipped_tasks(task_type=None):
    query = db.session.query(Tasks).join(SkippedTasks).filter(SkippedTasks.session_tag.is_(None))

    if task_type:
        query = query.filter(Tasks.task_number == task_type)

    return query.order_by(SkippedTasks.date_skipped.desc()).all()
