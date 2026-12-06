"""Owner-only TimeSpace personal-domain integration coverage."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app import db
from app.models import Assignment, Student, Submission, User
from app.timespace.recurrence import expand_series, validate_recurrence
from app.utils.timezone import parse_local_to_utc

from .conftest import login_as


def _enable(app):
    app.config["TIMESPACE_PERSONAL_ENABLED"] = True


def test_personal_calendar_events_recurrence_tasks_and_trash(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    calendar_response = client.post("/api/timespace/calendars", json={"name": "Подготовка к ЕГЭ", "color_token": "indigo"})
    assert calendar_response.status_code == 201
    calendar = calendar_response.get_json()["item"]
    assert calendar["is_default"] is True

    event_response = client.post("/api/timespace/events", json={
        "calendar_id": calendar["id"], "title": "Решить варианты", "timezone": "Asia/Tomsk",
        "temporal_kind": "interval", "start_local": "2030-01-02T17:00", "end_local": "2030-01-02T17:45",
    })
    assert event_response.status_code == 201, event_response.get_json()
    event = event_response.get_json()["item"]
    assert event["temporal"]["start_at"] == "2030-01-02T10:00:00Z"

    all_day = client.post("/api/timespace/events", json={
        "calendar_id": calendar["id"], "title": "Пробный экзамен", "timezone": "Asia/Tomsk",
        "temporal_kind": "all_day", "start_date": "2030-01-03", "end_date": "2030-01-04",
    })
    assert all_day.status_code == 201
    assert all_day.get_json()["item"]["temporal"] == {
        "kind": "all_day", "timezone": "Asia/Tomsk", "start_date": "2030-01-03", "end_date": "2030-01-04",
    }

    series = client.post("/api/timespace/series", json={
        "calendar_id": calendar["id"], "title": "Тренировка", "timezone": "Europe/Berlin",
        "start_date": "2030-01-01", "local_time": "18:00", "duration_minutes": 60,
        "recurrence": {"frequency": "weekly", "weekdays": [1, 3], "until": "2030-01-10"},
    })
    assert series.status_code == 201, series.get_json()
    series_id = series.get_json()["series_id"]
    projection = client.get("/api/schedule/calendar-items?start=2030-01-01&end=2030-01-11&timezone=Asia%2FTomsk&limit=500")
    assert projection.status_code == 200
    items = projection.get_json()["items"]
    instances = [item for item in items if item["type"] == "personal_event" and item["relations"].get("series_id") == series_id]
    assert len(instances) == 4
    assert all(item["temporal"]["timezone"] == "Asia/Tomsk" for item in instances)
    assert all(item["capabilities"]["duplicate"] is False for item in instances)
    cancel = client.post(f"/api/timespace/series/{series_id}/exceptions", json={
        "action": "cancel", "scope": "this", "occurrence_key": instances[1]["occurrence_key"],
    })
    assert cancel.status_code == 200, cancel.get_json()
    after_cancel = client.get("/api/schedule/calendar-items?start=2030-01-01&end=2030-01-11&timezone=Asia%2FTomsk&limit=500").get_json()["items"]
    assert len([item for item in after_cancel if item.get("relations", {}).get("series_id") == series_id]) == 3

    task_response = client.post("/api/timespace/tasks", json={"title": "Повторить формулы", "timezone": "Asia/Tomsk", "checklist": ["Формулы", "Примеры"]})
    assert task_response.status_code == 201, task_response.get_json()
    task = task_response.get_json()["item"]
    assert client.get("/api/timespace/tasks?inbox=1").get_json()["items"][0]["id"] == task["id"]
    for start, end in (("2030-01-04T17:00", "2030-01-04T17:30"), ("2030-01-06T15:00", "2030-01-06T16:00")):
        response = client.post(f"/api/timespace/tasks/{task['id']}/blocks", json={"start_local": start, "end_local": end, "timezone": "Asia/Tomsk"})
        assert response.status_code == 201, response.get_json()
    combined = client.get("/api/schedule/calendar-items?start=2030-01-01&end=2030-01-11&timezone=Asia%2FTomsk&limit=500").get_json()["items"]
    blocks = [item for item in combined if item["type"] == "planned_task_block"]
    assert len(blocks) == 2
    assert all(item["capabilities"]["duplicate"] is False for item in blocks)

    stale = client.patch(f"/api/timespace/events/{event['id']}", json={"title": "Старое изменение", "revision": 0})
    assert stale.status_code == 409
    assert client.delete(f"/api/timespace/events/{event['id']}").status_code == 200
    assert all(item["id"] != f"personal_event:{event['id']}" for item in client.get("/api/schedule/calendar-items?start=2030-01-01&end=2030-01-11&timezone=Asia%2FTomsk").get_json()["items"])
    trash = client.get("/api/timespace/trash").get_json()["items"]
    assert any(item["kind"] == "event" and item["id"] == event["id"] for item in trash)
    assert client.post(f"/api/timespace/event/{event['id']}/restore", json={}).status_code == 200


def test_create_idempotency_key_prevents_duplicate_personal_event(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    payload = {
        "title": "Один запрос, одно событие", "timezone": "UTC", "temporal_kind": "interval",
        "start_local": "2030-04-02T10:00", "end_local": "2030-04-02T11:00",
    }
    headers = {"Idempotency-Key": "phase2-event-submit-001"}
    first = client.post("/api/timespace/events", json=payload, headers=headers)
    replay = client.post("/api/timespace/events", json=payload, headers=headers)
    assert first.status_code == 201, first.get_json()
    assert replay.status_code == 200, replay.get_json()
    assert replay.get_json()["idempotent_replay"] is True
    assert replay.get_json()["item"]["id"] == first.get_json()["item"]["id"]
    assert len(client.get("/api/schedule/calendar-items?start=2030-04-02&end=2030-04-02&timezone=UTC").get_json()["items"]) == 1


def test_calendar_items_pagination_exposes_every_personal_event(app, client, role_users, monkeypatch):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    for index in range(5):
        response = client.post("/api/timespace/events", json={
            "title": f"Страничное событие {index}", "timezone": "UTC", "temporal_kind": "interval",
            "start_local": f"2034-03-02T{10 + index:02d}:00", "end_local": f"2034-03-02T{10 + index:02d}:30",
        })
        assert response.status_code == 201, response.get_json()

    query = "/api/schedule/calendar-items?start=2034-03-02&end=2034-03-02&timezone=UTC&limit=2"
    first = client.get(query).get_json()
    assert first["pagination"]["truncated"] is True
    assert first["pagination"]["next_offset"] == 2
    second = client.get(f"{query}&offset={first['pagination']['next_offset']}").get_json()
    third = client.get(f"{query}&offset={second['pagination']['next_offset']}").get_json()
    collected = first["items"] + second["items"] + third["items"]
    event_ids = [item["id"] for item in collected if item["type"] == "personal_event"]
    assert len(event_ids) == 5
    assert len(set(event_ids)) == 5
    assert third["pagination"]["truncated"] is False
    assert client.get(f"{query}&offset=not-a-number").status_code == 400
    beyond_cap = client.get(f"{query}&offset=5001")
    assert beyond_cap.status_code == 400
    from app.schedule import calendar_read_model
    monkeypatch.setattr(calendar_read_model, "MAX_OFFSET", 0)
    capped = client.get(query).get_json()["pagination"]
    assert capped["truncated"] is True
    assert capped["next_offset"] is None
    assert capped["cap_reached"] is True


def test_inbox_task_pagination_returns_all_unplanned_tasks(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    for index in range(5):
        response = client.post("/api/timespace/tasks", json={"title": f"Inbox QA {index}", "timezone": "UTC"})
        assert response.status_code == 201, response.get_json()
    query = "/api/timespace/tasks?inbox=1&limit=2"
    first = client.get(query).get_json()
    second = client.get(f"{query}&offset={first['pagination']['next_offset']}").get_json()
    third = client.get(f"{query}&offset={second['pagination']['next_offset']}").get_json()
    tasks = first["items"] + second["items"] + third["items"]
    assert len(tasks) == 5
    assert len({task["id"] for task in tasks}) == 5
    assert third["pagination"]["truncated"] is False
    assert client.get(f"{query}&offset=invalid").status_code == 400


def test_private_objects_are_owner_only_and_impersonation_fails_closed(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    created = client.post("/api/timespace/events", json={
        "title": "Частный план", "timezone": "UTC", "temporal_kind": "interval",
        "start_local": "2030-02-01T10:00", "end_local": "2030-02-01T11:00",
    })
    assert created.status_code == 201
    event_id = created.get_json()["item"]["id"]

    with app.app_context():
        outsider = User(username="timespace_private_outsider", email="timespace_private_outsider@example.test", role="tutor", is_active=True)
        role_outsiders = [
            User(username=f"timespace_private_{role}", email=f"timespace_private_{role}@example.test", role=role, is_active=True)
            for role in ("student", "parent", "creator", "admin")
        ]
        db.session.add_all([outsider, *role_outsiders])
        db.session.commit()
        outsider_id = outsider.id
        other_roles = [(user.id, user.role) for user in role_outsiders]
    for user_id, role in [(outsider_id, "tutor"), *other_roles]:
        login_as(client, user_id, role)
        assert client.get("/api/timespace/calendars").get_json()["items"] == []
        assert client.patch(f"/api/timespace/events/{event_id}", json={"title": "IDOR", "revision": 1}).status_code == 404
        page = client.get("/api/schedule/calendar-items?start=2030-02-01&end=2030-02-01&timezone=UTC").get_json()["items"]
        assert all(item["title"] != "Частный план" for item in page)

    with client.session_transaction() as session:
        session["impersonator_id"] = role_users["creator_id"]
    assert client.get("/api/timespace/calendars").status_code == 403
    page = client.get("/api/schedule/calendar-items?start=2030-02-01&end=2030-02-01&timezone=UTC").get_json()["items"]
    assert all(item["title"] != "Частный план" for item in page)


def test_personal_study_session_links_only_owned_submission(app, client, role_users):
    _enable(app)
    with app.app_context():
        student = db.session.query(Student).filter_by(user_id=role_users["student_user_id"]).first()
        assignment = Assignment(title="TimeSpace synthetic assignment", assignment_type="homework", created_by_id=role_users["tutor_id"], is_active=True, deadline=datetime(2030, 3, 1, 12, tzinfo=timezone.utc))
        db.session.add(assignment)
        db.session.flush()
        submission = Submission(assignment_id=assignment.assignment_id, student_id=student.student_id, status="ASSIGNED")
        db.session.add(submission)
        foreign_user = User(username="timespace_study_foreign_student", email="timespace_study_foreign_student@example.test", role="student", is_active=True)
        db.session.add(foreign_user)
        db.session.flush()
        foreign_student = Student(name="Foreign TimeSpace Student", user_id=foreign_user.id, is_active=True)
        db.session.add(foreign_student)
        db.session.flush()
        foreign_assignment = Assignment(title="Foreign TimeSpace assignment", assignment_type="homework", created_by_id=role_users["tutor_id"], is_active=True, deadline=datetime(2030, 3, 2, 12, tzinfo=timezone.utc))
        db.session.add(foreign_assignment)
        db.session.flush()
        foreign_submission = Submission(assignment_id=foreign_assignment.assignment_id, student_id=foreign_student.student_id, status="ASSIGNED")
        db.session.add(foreign_submission)
        db.session.commit()
        submission_id = submission.submission_id
        foreign_submission_id = foreign_submission.submission_id
    login_as(client, role_users["student_user_id"], "student")
    session = client.post("/api/timespace/study-sessions", json={
        "title": "Решить первую часть", "source_type": "submission", "source_id": submission_id,
        "timezone": "Europe/Berlin", "start_local": "2030-02-25T17:00", "end_local": "2030-02-25T18:00",
    })
    assert session.status_code == 201, session.get_json()
    projected = client.get("/api/schedule/calendar-items?start=2030-02-25&end=2030-02-25&timezone=Europe%2FBerlin").get_json()["items"]
    study_item = next(item for item in projected if item["type"] == "study_session")
    assert study_item["relations"]["source_type"] == "submission"
    assert study_item["relations"]["source_id"] == submission_id
    assert study_item["metadata"]["goal"] is None
    assert study_item["capabilities"]["duplicate"] is False
    rejected = client.post("/api/timespace/study-sessions", json={
        "title": "Foreign source", "source_type": "submission", "source_id": foreign_submission_id,
        "timezone": "UTC", "start_local": "2030-02-25T10:00", "end_local": "2030-02-25T11:00",
    })
    assert rejected.status_code == 404


def test_series_split_preserves_occurrence_identity_and_count(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    calendar = client.post("/api/timespace/calendars", json={"name": "Серия"}).get_json()["item"]
    created = client.post("/api/timespace/series", json={
        "calendar_id": calendar["id"], "title": "Повторение", "timezone": "Europe/Berlin",
        "start_date": "2026-11-01", "local_time": "18:00", "duration_minutes": 45,
        "recurrence": {"frequency": "daily", "count": 5},
    })
    assert created.status_code == 201, created.get_json()
    series_id = created.get_json()["series_id"]
    query = "/api/schedule/calendar-items?start=2026-11-01&end=2026-11-05&timezone=Europe%2FBerlin&limit=500"
    before = client.get(query).get_json()["items"]
    occurrences = [item for item in before if item["relations"].get("series_id") == series_id]
    assert len(occurrences) == 5
    split_key = next(item["occurrence_key"] for item in occurrences if item["occurrence_key"].startswith("2026-11-03"))
    split = client.post(f"/api/timespace/series/{series_id}/exceptions", json={
        "action": "update", "scope": "future", "occurrence_key": split_key,
        "series_revision": occurrences[0]["source"]["revision"], "title": "Новое правило",
        "local_time": "19:00", "duration_minutes": 90,
    })
    assert split.status_code == 200, split.get_json()
    after = client.get(query).get_json()["items"]
    rows = [item for item in after if item["type"] == "personal_event" and item["relations"].get("series_id")]
    assert len(rows) == 5
    assert sum(item["title"] == "Повторение" for item in rows) == 2
    updated = [item for item in rows if item["title"] == "Новое правило"]
    assert len(updated) == 3
    assert updated[0]["occurrence_key"] == split_key
    assert updated[0]["temporal"]["start_at"] == "2026-11-03T18:00:00Z"
    assert all(item["temporal"]["timezone"] == "Europe/Berlin" for item in updated)


def test_personal_timezone_projection_and_dst_gap_series_diagnostic(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    created = client.post("/api/timespace/events", json={
        "title": "Абсолютный момент", "timezone": "Europe/Berlin", "temporal_kind": "interval",
        "start_local": "2026-03-28T18:00", "end_local": "2026-03-28T19:00",
    })
    assert created.status_code == 201
    berlin = client.get("/api/schedule/calendar-items?start=2026-03-28&end=2026-03-28&timezone=Europe%2FBerlin").get_json()["items"]
    tomsk = client.get("/api/schedule/calendar-items?start=2026-03-29&end=2026-03-29&timezone=Asia%2FTomsk").get_json()["items"]
    first = next(item for item in berlin if item["title"] == "Абсолютный момент")
    second = next(item for item in tomsk if item["title"] == "Абсолютный момент")
    assert first["temporal"]["start_at"] == second["temporal"]["start_at"] == "2026-03-28T17:00:00Z"
    assert first["temporal"]["timezone"] == "Europe/Berlin"
    assert second["temporal"]["timezone"] == "Asia/Tomsk"

    calendar = client.post("/api/timespace/calendars", json={"name": "DST"}).get_json()["item"]
    series = client.post("/api/timespace/series", json={
        "calendar_id": calendar["id"], "title": "Поздняя серия", "timezone": "Europe/Berlin",
        "start_date": "2026-03-22", "local_time": "02:30", "duration_minutes": 30,
        "recurrence": {"frequency": "weekly", "weekdays": [6]},
    })
    assert series.status_code == 201, series.get_json()
    gap_range = client.get("/api/schedule/calendar-items?start=2026-03-22&end=2026-04-05&timezone=Europe%2FBerlin&limit=500").get_json()["items"]
    late_series = [item for item in gap_range if item["type"] == "personal_event" and item["title"] == "Поздняя серия"]
    assert [item["occurrence_key"][:10] for item in late_series] == ["2026-03-22", "2026-04-05"]
    assert late_series[0]["metadata"]["dst_gap_skips_in_range"] == ["2026-03-29T02:30:00"]

    first_fold = client.post("/api/timespace/events", json={
        "title": "Первый fold", "timezone": "Europe/Berlin", "temporal_kind": "interval",
        "start_local": "2026-10-25T02:30", "end_local": "2026-10-25T03:00", "start_fold": 0, "end_fold": 0,
    })
    second_fold = client.post("/api/timespace/events", json={
        "title": "Второй fold", "timezone": "Europe/Berlin", "temporal_kind": "interval",
        "start_local": "2026-10-25T02:30", "end_local": "2026-10-25T03:00", "start_fold": 1, "end_fold": 1,
    })
    assert first_fold.status_code == second_fold.status_code == 201
    assert first_fold.get_json()["item"]["temporal"]["start_at"] == "2026-10-25T00:30:00Z"
    assert second_fold.get_json()["item"]["temporal"]["start_at"] == "2026-10-25T01:30:00Z"


def test_moved_series_exception_projects_in_new_range(app, client, role_users):
    _enable(app)
    login_as(client, role_users["student_user_id"], "student")
    calendar = client.post("/api/timespace/calendars", json={"name": "Переносы"}).get_json()["item"]
    series = client.post("/api/timespace/series", json={
        "calendar_id": calendar["id"], "title": "Сдвигаемое событие", "timezone": "Europe/Berlin",
        "start_date": "2026-11-01", "local_time": "10:00", "duration_minutes": 60,
        "recurrence": {"frequency": "daily", "count": 8},
    }).get_json()
    original_key = "2026-11-04T10:00:00"
    moved = client.post(f"/api/timespace/series/{series['series_id']}/exceptions", json={
        "action": "move", "scope": "this", "occurrence_key": original_key,
        "start_local": "2026-11-20T12:00",
    })
    assert moved.status_code == 200, moved.get_json()
    old_range = client.get("/api/schedule/calendar-items?start=2026-11-04&end=2026-11-04&timezone=Europe%2FBerlin").get_json()["items"]
    assert all(item.get("occurrence_key") != original_key for item in old_range)
    new_range = client.get("/api/schedule/calendar-items?start=2026-11-20&end=2026-11-20&timezone=Europe%2FBerlin").get_json()["items"]
    moved_item = next(item for item in new_range if item.get("occurrence_key") == original_key)
    assert moved_item["temporal"]["start_at"] == "2026-11-20T11:00:00Z"


def test_recurrence_dst_fold_gap_and_monthly_last_day(app):
    with app.app_context():
        from app.models import PersonalEventSeries
        weekly = PersonalEventSeries(
            owner_user_id=1, calendar_id=1, title="DST series", timezone_name="Europe/Berlin",
            starts_on=datetime(2026, 3, 25).date(), starts_local_time=datetime.strptime("02:30", "%H:%M").time(),
            duration_minutes=60, recurrence={"frequency": "daily", "interval": 1},
        )
        rows = expand_series(weekly, datetime(2026, 3, 29).date(), datetime(2026, 3, 31).date())
        assert [row["date"].isoformat() for row in rows] == ["2026-03-30"]
        monthly_rule = validate_recurrence({"frequency": "monthly", "month_day": "last"}, datetime(2028, 2, 1).date())
        weekly.recurrence = monthly_rule
        weekly.starts_on = datetime(2028, 2, 1).date()
        rows = expand_series(weekly, datetime(2028, 2, 1).date(), datetime(2028, 4, 1).date())
        rows += expand_series(weekly, datetime(2028, 4, 1).date(), datetime(2028, 5, 1).date())
        assert [row["date"].isoformat() for row in rows] == ["2028-02-29", "2028-03-31", "2028-04-30"]
    early = parse_local_to_utc("2026-10-25", "02:30", "Europe/Berlin")
    late = datetime(2026, 10, 25, 2, 30, tzinfo=ZoneInfo("Europe/Berlin")).replace(fold=1).astimezone(timezone.utc)
    assert early != late
