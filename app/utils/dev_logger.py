import json
import logging
import os
from datetime import datetime, timezone

from flask import abort, current_app, jsonify, request
from flask_login import current_user
from werkzeug.exceptions import HTTPException

logger = logging.getLogger(__name__)
LOG_FILE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), '..', '..', 'logs', 'dev_debug_safe.jsonl')
)
DIAGNOSTIC_ROLES = {'creator', 'chief_admin', 'admin', 'support'}


def _diagnostics_enabled(app) -> bool:
    environment = (
        app.config.get('ENVIRONMENT')
        or app.config.get('ENV')
        or os.environ.get('ENVIRONMENT')
        or os.environ.get('FLASK_ENV')
        or ''
    ).strip().lower()
    if environment == 'production':
        return False
    return bool(app.config.get('TESTING')) or environment in {'local', 'development', 'dev', 'test'}


def _safe_error_record(error, status_code: int) -> dict:
    user_id = None
    try:
        if current_user.is_authenticated:
            user_id = int(current_user.get_id())
    except (AttributeError, TypeError, ValueError):
        pass
    request_id = str(request.headers.get('X-Request-ID') or '')[:128] or None
    return {
        'timestamp_utc': datetime.now(timezone.utc).isoformat(),
        'request_id': request_id,
        'method': request.method,
        'path': request.path[:512],
        'status_code': int(status_code),
        'exception_type': type(error).__name__,
        'actor_user_id': user_id,
    }


def init_dev_logger(app):
    """Record only sanitized diagnostics and keep the reader local/test-only."""

    @app.errorhandler(Exception)
    def handle_exception(error):
        status_code = int(getattr(error, 'code', None) or 500)
        if _diagnostics_enabled(current_app):
            try:
                os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
                with open(LOG_FILE, 'a', encoding='utf-8') as log_file:
                    log_file.write(json.dumps(_safe_error_record(error, status_code), ensure_ascii=False) + '\n')
            except OSError as write_error:
                logger.warning('Could not write sanitized diagnostics (%s)', type(write_error).__name__)

        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({
                'status': 'error',
                'error_code': status_code,
                'message': 'Request failed',
                'request_id': request.headers.get('X-Request-ID'),
            }), status_code
        if isinstance(error, HTTPException):
            return error
        return 'Internal server error', 500

    @app.route('/api/dev/last_error', methods=['GET'])
    def get_last_error():
        if not _diagnostics_enabled(current_app):
            abort(404)
        roles = {str(getattr(current_user, 'role', '') or '').lower()}
        role_loader = getattr(current_user, 'roles', None)
        if callable(role_loader):
            try:
                roles.update(str(role or '').lower() for role in role_loader())
            except Exception:
                abort(403)
        if not current_user.is_authenticated or not roles.intersection(DIAGNOSTIC_ROLES):
            abort(403)

        records = []
        if os.path.exists(LOG_FILE):
            try:
                with open(LOG_FILE, 'r', encoding='utf-8') as log_file:
                    for line in log_file.readlines()[-100:]:
                        try:
                            value = json.loads(line)
                        except (TypeError, ValueError):
                            continue
                        if isinstance(value, dict):
                            records.append({
                                key: value.get(key)
                                for key in ('timestamp_utc', 'request_id', 'method', 'path', 'status_code', 'exception_type', 'actor_user_id')
                            })
            except OSError:
                abort(503)

        try:
            from core.audit_logger import audit_logger
            audit_logger.log(
                action='read_sanitized_diagnostics',
                entity='DiagnosticLog',
                entity_id=None,
                status='success',
                metadata={'record_count': len(records)},
            )
        except Exception as audit_error:
            logger.warning('Diagnostic read audit failed (%s)', type(audit_error).__name__)
            abort(503)
        return jsonify({'status': 'success', 'records': records})
