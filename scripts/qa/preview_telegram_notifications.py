#!/usr/bin/env python3
"""Safe local preview generator & sender for BooStudy Telegram notification templates.

- Never connects to or modifies any database.
- Never starts a Telegram Poller.
- Reads TELEGRAM_DEV_BOT_TOKEN strictly from environment (or optional --env-file)
  and never prints the token.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Ensure no DB bootstrap or ecosystem DB queries fire during preview rendering
os.environ.setdefault("BOOSTUDY_SKIP_DATABASE_BOOTSTRAP", "1")
os.environ.setdefault("BOOSTUDY_BACKGROUND_WORKERS_ENABLED", "0")
os.environ.setdefault("TELEGRAM_ECOSYSTEM_V1_ENABLED", "0")

from app.telegram import notification_templates as nt  # noqa: E402
from app.telegram.registry import NotificationTypeRegistry  # noqa: E402

ROLE_LABELS = {
    "student": "Ученик",
    "teacher": "Преподаватель",
    "parent": "Родитель",
    "admin": "Администратор",
    "creator": "Создатель",
}

ROLE_ORDER = ("student", "teacher", "parent", "admin", "creator")

# Human event descriptions shown next to the technical key in the review catalog
EVENT_DESCRIPTIONS = {
    "lesson_scheduled": "Назначен новый урок в расписании",
    "lesson_batch_scheduled": "Добавлена серия уроков сразу",
    "lesson_rescheduled": "Урок перенесён на другое время",
    "lesson_cancelled": "Урок отменён",
    "lesson_reminder": "Напоминание незадолго до урока",
    "lesson_reminder_30": "Напоминание за 30 минут до урока",
    "lesson_reminder_60": "Напоминание за 60 минут до урока",
    "lesson_started": "Время начинать занятие (преподавателю)",
    "lesson_started_student": "Преподаватель уже в классе (ученику)",
    "lesson_material_added": "К уроку добавлены новые файлы",
    "lesson_finished": "Урок завершился — пора оставить заметку или ДЗ",
    "assignment_assigned": "Выдано новое домашнее задание",
    "teacher_homework_submitted": "Ученик отправил работу на проверку",
    "homework_submitted": "Ребёнок отправил работу на проверку",
    "homework_checked": "Домашнее задание проверено",
    "homework_returned": "Работа возвращена на доработку",
    "assignment_deadline": "Скоро истекает срок сдачи ДЗ",
    "assignment_deadline_24h": "До сдачи ДЗ остался день",
    "assignment_deadline_1h": "До сдачи ДЗ остался час",
    "assignment_overdue": "Срок сдачи ДЗ прошёл",
    "review_queue": "Сводка работ, ожидающих проверки",
    "teacher_hw_note_reminder": "Напоминание добавить заметку или ДЗ после урока",
    "lesson_comment": "Новый комментарий к заданию",
    "lesson_balance_changed": "Изменился баланс занятий",
    "low_lessons": "Осталось мало оплаченных занятий",
    "package_exhausted": "Оплаченные занятия закончились",
    "family_link_created": "Новый запрос на семейную привязку",
    "family_link_confirmed": "Семейная связь подтверждена",
    "family_link_revoked": "Семейная связь отключена",
    "family_learning_comment": "Комментарий преподавателя для родителя",
    "child_digest": "Еженедельная сводка успехов ребёнка",
    "workspace_digest": "Регулярная сводка рабочего кабинета",
    "daily_digest": "Утренний план на сегодня",
    "personal_task_due": "Наступил срок личной задачи",
    "achievement": "Получено новое учебное достижение",
    "news": "Новость платформы",
    "announcement": "Важное объявление платформы",
    "broadcast": "Сообщение от преподавателя",
    "bug_report_reply": "Ответ поддержки на обращение",
    "system_critical_error": "Критический сбой платформы",
    "operational_alert": "Операционное предупреждение по сервису",
    "system_errors": "Сбой фонового сервиса",
    "lesson_reminder_response": "Отклик ученика на напоминание об уроке",
}


def build_realistic_payload(kind: str, role: str) -> tuple[str, str | None, str | None, dict[str, Any]]:
    """Return realistic human Russian (title, body, link_url, meta) for each notification."""
    base_url = "https://boostudy.ru"
    common: dict[str, Any] = {
        "recipient_role": role,
        "student_name": "Артём Соколов",
        "teacher_name": "Михаил Викторович",
        "parent_name": "Ольга Соколова",
        "subject": "Информатика ЕГЭ: Рекурсия и динамическое программирование",
        "assignment_title": "Задание №24: Обработка текстовых файлов",
        "start_time": "2026-12-22T15:00:00Z",
        "old_start_time": "2026-12-21T14:00:00Z",
        "deadline": "2026-12-24T20:59:00Z",
        "submitted_at": "2026-12-22T17:20:00Z",
        "lesson_id": 42,
        "assignment_id": 55,
        "submission_id": 101,
    }

    if kind == "lesson_scheduled":
        return "Новый урок", None, f"{base_url}/schedule", common
    if kind == "lesson_batch_scheduled":
        return "Серия уроков", None, f"{base_url}/schedule", {
            **common,
            "subject": "Информатика ЕГЭ",
            "lessons_count": 5,
            "items_preview": [
                "22 декабря (вт) в 18:00 МСК — Рекурсивные алгоритмы",
                "24 декабря (чт) в 18:00 МСК — Деревья поиска",
                "29 декабря (вт) в 18:00 МСК — Динамическое программирование",
                "5 января (вт) в 18:00 МСК — Теория игр (19–21)",
                "7 января (чт) в 18:00 МСК — Разбор сложных задач",
            ],
        }
    if kind == "lesson_rescheduled":
        return "Урок перенесён", None, f"{base_url}/schedule", {**common, "subject": "Информатика ЕГЭ"}
    if kind == "lesson_cancelled":
        return "Урок отменён", None, f"{base_url}/schedule", {
            **common,
            "subject": "Информатика ЕГЭ",
            "reason": "Перенесли занятие по согласованию с семьёй",
        }
    if kind in {"lesson_reminder", "lesson_reminder_30", "lesson_reminder_60"}:
        mins = 15 if kind == "lesson_reminder" else (30 if kind == "lesson_reminder_30" else 60)
        return "Напоминание об уроке", None, f"{base_url}/room/lesson-42", {
            **common,
            "minutes_left": mins,
            "room_url": f"{base_url}/room/lesson-42",
        }
    if kind in {"lesson_started", "lesson_started_student"}:
        return "Начало урока", None, f"{base_url}/room/lesson-42", {
            **common,
            "room_url": f"{base_url}/room/lesson-42",
        }
    if kind == "lesson_material_added":
        return "Файлы к уроку", None, f"{base_url}/schedule", {
            **common,
            "subject": "Информатика ЕГЭ: Задание 26",
            "material_title": "Конспект и разбор задач с пробника",
        }
    if kind == "lesson_finished":
        return "Урок завершён", None, None, {**common, "subject": "Информатика ЕГЭ"}
    if kind == "assignment_assigned":
        return "Новое ДЗ", None, f"{base_url}/homework/55", common
    if kind in {"teacher_homework_submitted", "homework_submitted"}:
        return "Сдана работа", None, f"{base_url}/homework/55", common
    if kind == "homework_checked":
        return "Работа проверена", None, f"{base_url}/homework/55", {
            **common,
            "score": 9,
            "max_score": 10,
            "teacher_comment": "Отличное решение! Потерян 1 балл только из-за граничного случая при N = 1.",
        }
    if kind == "homework_returned":
        return "На доработку", None, f"{base_url}/homework/55", {
            **common,
            "assignment_title": "Задание №27: Анализ последовательностей",
            "comment": "Для файла Б решение работает слишком долго — попробуйте оптимизировать перебор через префиксные суммы.",
        }
    if kind in {"assignment_deadline", "assignment_deadline_24h", "assignment_deadline_1h", "assignment_overdue"}:
        return "Срок сдачи ДЗ", None, f"{base_url}/homework/55", {
            **common,
            "assignment_title": "Пробный вариант ЕГЭ №3",
        }
    if kind == "review_queue":
        return "Очередь проверки", None, f"{base_url}/teacher/review", {
            **common,
            "pending_count": 3,
        }
    if kind == "teacher_hw_note_reminder":
        return "Заметка к уроку", None, None, common
    if kind == "lesson_comment":
        comment_body = (
            "Посмотрите, пожалуйста, третий шаг в решении — правильно ли я выбрал условие выхода?"
            if role == "teacher"
            else "Обратите внимание на краевой случай при N = 1 — тогда ответ совпадёт с тестом."
        )
        return "Комментарий к заданию", comment_body, f"{base_url}/homework/55", common
    if kind == "lesson_balance_changed":
        return "Баланс занятий", None, f"{base_url}/billing", {
            **common,
            "delta": 8,
            "lessons_remaining": 10,
            "reason": "Оплата абонемента на 8 занятий",
        }
    if kind == "low_lessons":
        return "Осталось мало занятий", None, f"{base_url}/billing", {
            **common,
            "lessons_remaining": 2,
        }
    if kind == "package_exhausted":
        return "Занятия закончились", None, f"{base_url}/billing", {
            **common,
            "lessons_remaining": 0,
        }
    if kind == "family_link_created":
        return "Запрос на привязку", None, f"{base_url}/family", common
    if kind == "family_link_confirmed":
        return "Семейная связь подтверждена", None, f"{base_url}/family", common
    if kind == "family_link_revoked":
        return "Семейная связь отключена", None, f"{base_url}/family", common
    if kind == "family_learning_comment":
        return (
            "Комментарий о ребёнке",
            "Артём отлично разобрался с рекурсией на этой неделе. Следующий шаг — ускорить решение задач 26–27.",
            f"{base_url}/family",
            common,
        )
    if kind == "child_digest":
        return "Итоги недели", None, f"{base_url}/family", {
            **common,
            "attended_lessons": 2,
            "completed_hw": 3,
            "avg_score": "92%",
        }
    if kind == "workspace_digest":
        by_role = {
            "student": "Сегодня 1 урок в 18:00 МСК. Активных заданий: 2, ближайшее — до 24 декабря.",
            "teacher": "Сегодня 3 урока, свободное окно: 16:00–17:00 МСК. Работ на проверке: 3.",
            "parent": "На этой неделе Артём посетил 2 урока и сдал 3 домашних задания. Средний результат — 92%.",
            "admin": "За последние 7 дней: 14 регистраций, 68 проведённых уроков. Открытых обращений: 2.",
            "creator": "За последние 7 дней: 14 регистраций, 68 проведённых уроков. На модерации: 4 задачи.",
        }
        return "Сводка кабинета", by_role.get(role, by_role["student"]), f"{base_url}/schedule", {
            **common,
            "digest_period": "weekly" if role in {"parent", "admin", "creator"} else "morning",
        }
    if kind == "daily_digest":
        return "План на сегодня", None, f"{base_url}/schedule", {
            **common,
            "lessons_count": 2,
            "hw_pending_count": 1 if role == "student" else 3,
            "summary_text": "Сегодня 2 урока: в 16:00 и 18:00 МСК.",
        }
    if kind == "personal_task_due":
        task_title = (
            "Повторить формулы для задания №13"
            if role == "student"
            else "Подготовить разбор пробного варианта №4"
        )
        return "Личная задача", None, f"{base_url}/tasks", {**common, "task_title": task_title}
    if kind == "achievement":
        return "Новое достижение", "Вы решили 5 вариантов ЕГЭ подряд без единой ошибки.", f"{base_url}/achievements", {
            **common,
            "achievement_title": "Марафонец кода",
        }
    if kind == "news":
        return (
            "Новые разборы по информатике ЕГЭ",
            "Добавили свежие демонстрационные варианты и подробные разборы заданий 26 и 27.",
            f"{base_url}/blog/kege-2026",
            common,
        )
    if kind == "announcement":
        return (
            "Плановые работы на платформе",
            "Во вторник с 03:00 до 04:30 МСК сайт и видеоклассы будут временно недоступны — мы обновляем серверы.",
            base_url,
            common,
        )
    if kind == "broadcast":
        return (
            "Подготовка к субботнему интенсиву",
            "Проверьте, пожалуйста, что у вас открывается среда разработки и установлены нужные библиотеки перед занятием.",
            f"{base_url}/homework",
            common,
        )
    if kind == "bug_report_reply":
        return (
            "Ответ поддержки",
            "Мы исправили ошибку при загрузке файлов в домашнем задании. Попробуйте отправить файл ещё раз — всё должно сработать.",
            f"{base_url}/support/tickets/104",
            {
                **common,
                "ticket_id": "104",
                "category": "Домашнее задание",
            },
        )
    if kind == "system_critical_error":
        return (
            "Сбой видеосвязи",
            "Сервер видеосвязи не отвечает более 2 минут. Новые подключения к урокам могут не запускаться.",
            f"{base_url}/admin/status",
            {**common, "service": "Видеосвязь (LiveKit)"},
        )
    if kind == "operational_alert":
        return (
            "Задержка отправки уведомлений",
            "В очереди накопилось 28 сообщений — задержка отправки выше обычной.",
            f"{base_url}/admin/status",
            {**common, "component": "Очередь отправки уведомлений"},
        )
    if kind == "system_errors":
        return (
            "Сбой фоновой задачи",
            "Фоновый обработчик остановился с ошибкой. Проверьте журнал и перезапустите сервис.",
            f"{base_url}/admin/status",
            {**common, "service": "Фоновые задачи"},
        )
    if kind == "lesson_reminder_response":
        return (
            "Ответ на напоминание",
            None,
            None,
            {
                **common,
                "subject": "Информатика ЕГЭ",
                "response": "Подтвердил, что придёт вовремя.",
            },
        )
    return kind, "Пример уведомления.", base_url, common


def collect_catalog() -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    # Stub DB lookup so rendering is 100% database-free and deterministic (Europe/Moscow)
    with patch.object(nt, "_get_user_role_and_tz", side_effect=lambda _uid: ("student", "Europe/Moscow")):
        for role in ROLE_ORDER:
            role_label = ROLE_LABELS[role]
            defs = [d for d in NotificationTypeRegistry.list_active() if role in d.supported_roles]
            for defn in defs:
                title, body, link_url, meta = build_realistic_payload(defn.kind, role)
                rendered_text, _ = nt.render_telegram_notification(
                    user_id=0,
                    kind=defn.kind,
                    title=title,
                    body=body,
                    link_url=link_url,
                    meta=meta,
                )
                desc = EVENT_DESCRIPTIONS.get(defn.kind, defn.title)
                message = (
                    f"Роль: {role_label}\n"
                    f"Событие: {desc} ({defn.kind})\n"
                    f"————————————\n"
                    f"{rendered_text}"
                )
                items.append({
                    "role": role,
                    "role_label": role_label,
                    "kind": defn.kind,
                    "event": desc,
                    "rendered_html": rendered_text,
                    "message": message,
                })
    return items


def check_quality(items: list[dict[str, str]]) -> list[str]:
    problems: list[str] = []
    forbidden = (
        (r"\(\s*[+-]?0\s*\)", "содержит (+0)"),
        (r"\bmaterials\b", "содержит raw 'materials'"),
        (r"\boutbox\b", "содержит raw 'outbox'"),
        (r"\bQA\b", "содержит raw 'QA'"),
    )
    for item in items:
        text = item["rendered_html"]
        for pattern, label in forbidden:
            if re.search(pattern, text, flags=re.IGNORECASE):
                problems.append(f"{item['role']}:{item['kind']} — {label}")
    return problems


def load_token_from_env_file(env_path: Path) -> str | None:
    if not env_path.is_file():
        return None
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == "TELEGRAM_DEV_BOT_TOKEN":
            return v.strip().strip('"').strip("'") or None
    return None


def tg_send_html(token: str, chat_id: int, text: str) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="ignore")
        try:
            return json.loads(raw)
        except Exception:
            return {"ok": False, "error_code": exc.code, "description": raw[:300]}
    except Exception as exc:
        return {"ok": False, "error_code": 0, "description": str(exc)[:300]}


def write_markdown_catalog(items: list[dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    out: list[str] = [
        "# Каталог уведомлений Telegram (BooStudy / ORISTERA)",
        "",
        f"Всего карточек в каталоге: **{len(items)}** (по всем 5 ролям).",
        "",
        "Формат предпросмотра совпадает с живой рассылкой владельцу (`854161398`).",
        "",
    ]
    current_role = None
    for item in items:
        if item["role"] != current_role:
            current_role = item["role"]
            role_count = sum(1 for x in items if x["role"] == current_role)
            out.append(f"## {item['role_label']} ({role_count})")
            out.append("")
        out.append("```text")
        out.append(item["message"])
        out.append("```")
        out.append("")
    path.write_text("\n".join(out), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Preview and optionally send Telegram notification catalog.")
    parser.add_argument("--write-catalog", type=Path, help="Write full catalog markdown to path.")
    parser.add_argument("--send-to", type=int, help="Send all preview messages to this Telegram chat_id.")
    parser.add_argument("--env-file", type=Path, help="Optional .env file to read TELEGRAM_DEV_BOT_TOKEN from.")
    parser.add_argument("--pause", type=float, default=0.4, help="Pause in seconds between Telegram API calls.")
    args = parser.parse_args()

    items = collect_catalog()
    problems = check_quality(items)
    if problems:
        print("QUALITY_ISSUES:")
        for p in problems:
            print(" -", p)
        return 1

    by_role: dict[str, int] = {}
    for item in items:
        by_role[item["role_label"]] = by_role.get(item["role_label"], 0) + 1
    print(f"RENDER_OK total={len(items)} roles={by_role}")

    if args.write_catalog:
        write_markdown_catalog(items, args.write_catalog)
        print(f"CATALOG_WRITTEN path={args.write_catalog}")

    if args.send_to:
        token = os.environ.get("TELEGRAM_DEV_BOT_TOKEN", "").strip()
        if not token and args.env_file:
            token = load_token_from_env_file(args.env_file) or ""
        if not token:
            print("ERROR: TELEGRAM_DEV_BOT_TOKEN is not set.")
            return 2

        sent = 0
        failed: list[str] = []
        current_role = None
        for item in items:
            if item["role"] != current_role:
                current_role = item["role"]
                role_count = by_role[item["role_label"]]
                header = f"<b>——— {html.escape(item['role_label'])} ({role_count}) ———</b>"
                res = tg_send_html(token, args.send_to, header)
                if not res.get("ok"):
                    retry_after = (res.get("parameters") or {}).get("retry_after")
                    if retry_after:
                        time.sleep(float(retry_after) + 1.0)
                        tg_send_html(token, args.send_to, header)
                time.sleep(args.pause)

            res = tg_send_html(token, args.send_to, item["message"])
            if not res.get("ok") and res.get("error_code") == 429:
                retry_after = (res.get("parameters") or {}).get("retry_after") or 2
                time.sleep(float(retry_after) + 1.0)
                res = tg_send_html(token, args.send_to, item["message"])

            if res.get("ok"):
                sent += 1
            else:
                failed.append(f"{item['role']}:{item['kind']} code={res.get('error_code')} desc={res.get('description')}")
            time.sleep(args.pause)

        print(f"SEND_DONE target={args.send_to} sent={sent} failed={len(failed)}")
        for f in failed:
            print("FAIL:", f)
        return 0 if not failed else 3

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
