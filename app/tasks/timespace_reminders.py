"""Scheduled dispatcher for owner-private TimeSpace in-app reminders."""
from celery_app import celery


@celery.task(bind=True, max_retries=0, name="app.tasks.timespace_reminders.process_reminders_task")
def process_reminders_task(self, limit: int = 100):
    from app.timespace.flags import reminders_enabled
    from app.timespace.reminder_engine import process_reminders
    from app.sandbox.workspace_reminders import process_sandbox_workspace_reminders

    workspace_reminders = process_sandbox_workspace_reminders(limit=limit)
    if not reminders_enabled():
        return {"enabled": False, "workspace_reminders": workspace_reminders}
    result = process_reminders(limit=limit)
    if isinstance(result, dict):
        result["workspace_reminders"] = workspace_reminders
    try:
        delivery = result.get("delivery") if isinstance(result, dict) else None
        if isinstance(delivery, dict):
            sent = int(delivery.get("sent") or 0)
            failed = int(delivery.get("failed") or 0)
            if failed > 0 or sent > 0:
                from app.telemetry.product_events import emit_telegram_event
                emit_telegram_event(
                    action="Обработка напоминаний TimeSpace",
                    actor_role="system",
                    actor_id="celery",
                    actor_name="TimeSpace Reminders",
                    section="ТГ-бот / Напоминания",
                    target=f"Отправлено: {sent} · Ошибок: {failed}",
                    status=("error" if failed > 0 else "ok"),
                    error_code=("TIMESPACE_REMINDER_FAIL" if failed > 0 else ""),
                    error_summary=(f"Не удалось доставить {failed} напоминаний" if failed > 0 else ""),
                    technical={"delivery": delivery},
                )
    except Exception:
        pass
    return {"enabled": True, **result}
