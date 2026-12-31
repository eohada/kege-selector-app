"""
API маршруты для удаленной админки
Все запросы идут через удаленные API окружений
"""
import logging
from flask import request, jsonify, flash, redirect, url_for
from flask_login import login_required, current_user

from app.remote_admin import remote_admin_bp
from app.remote_admin.environment_manager import (
    get_current_environment, make_remote_request, 
    get_environment_config, is_environment_configured
)

try:
    from app import csrf
    if csrf:
        pass  # Будем использовать декоратор @csrf.exempt
except ImportError:
    csrf = None

logger = logging.getLogger(__name__)


def _extract_request_data():
    """Получить данные из JSON или form-data безопасно"""  # comment
    data = request.get_json(silent=True)  # comment
    if data is not None:  # comment
        return data  # comment
    if not request.form:  # comment
        return {}  # comment
    raw_form = request.form.to_dict(flat=False)  # comment
    normalized = {}  # comment
    for key, values in raw_form.items():  # comment
        if key in ('parent_ids', 'child_ids'):  # comment
            normalized[key] = values  # comment
        else:  # comment
            normalized[key] = values[0] if values else ''  # comment
    return normalized  # comment


@remote_admin_bp.route('/api/users')
@login_required
def api_users_list():
    """Получить список пользователей из выбранного окружения"""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403
    
    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400
        
        resp = make_remote_request('GET', '/internal/remote-admin/api/users')
        
        if resp.status_code == 200:
            return jsonify(resp.json())
        else:
            return jsonify({'error': f'API returned {resp.status_code}'}), resp.status_code
            
    except Exception as e:
        logger.error(f"Error fetching users: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/users/<int:user_id>', methods=['GET', 'POST', 'DELETE'])
@login_required
def api_user_manage(user_id):
    """Управление пользователем (GET, POST для обновления, DELETE для удаления)"""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403
    
    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400
        
        method = request.method
        
        if method == 'GET':
            resp = make_remote_request('GET', f'/internal/remote-admin/api/users/{user_id}')
        elif method == 'POST':
            data = _extract_request_data()  # comment
            resp = make_remote_request('POST', f'/internal/remote-admin/api/users/{user_id}', payload=data)
        elif method == 'DELETE':
            resp = make_remote_request('DELETE', f'/internal/remote-admin/api/users/{user_id}')
        else:
            return jsonify({'error': 'Method not allowed'}), 405
        
        if resp.status_code == 200:
            return jsonify(resp.json())
        else:
            return jsonify({'error': f'API returned {resp.status_code}'}), resp.status_code
            
    except Exception as e:
        logger.error(f"Error managing user: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/users/graph')
@login_required
def api_users_graph():
    """Proxy: граф связей пользователей из выбранного окружения."""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403

    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400

        qs = request.query_string.decode('utf-8') if request.query_string else ''
        path = '/internal/remote-admin/api/users/graph'
        if qs:
            path = f"{path}?{qs}"

        resp = make_remote_request('GET', path)
        return jsonify(resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {'error': 'Invalid response'}), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying users graph: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/family-ties/<int:tie_id>', methods=['POST', 'DELETE'])
@login_required
def api_family_tie_manage(tie_id: int):
    """Proxy: управление FamilyTie (для графа связей)."""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403

    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400

        if request.method == 'DELETE':
            resp = make_remote_request('DELETE', f'/internal/remote-admin/api/family-ties/{tie_id}')
        else:
            payload = _extract_request_data()
            resp = make_remote_request('POST', f'/internal/remote-admin/api/family-ties/{tie_id}', payload=payload)

        return jsonify(resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {'error': 'Invalid response'}), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying family tie manage: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/enrollments/<int:enrollment_id>', methods=['POST', 'DELETE'])
@login_required
def api_enrollment_manage(enrollment_id: int):
    """Proxy: управление Enrollment (для графа связей)."""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403

    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400

        if request.method == 'DELETE':
            resp = make_remote_request('DELETE', f'/internal/remote-admin/api/enrollments/{enrollment_id}')
        else:
            payload = _extract_request_data()
            resp = make_remote_request('POST', f'/internal/remote-admin/api/enrollments/{enrollment_id}', payload=payload)

        return jsonify(resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {'error': 'Invalid response'}), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying enrollment manage: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/family-ties', methods=['POST'])
@login_required
def api_family_tie_create():
    """Proxy: создать FamilyTie (для графа связей)."""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403

    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400

        payload = _extract_request_data()
        resp = make_remote_request('POST', '/internal/remote-admin/api/family-ties', payload=payload)
        return jsonify(resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {'error': 'Invalid response'}), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying family tie create: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/enrollments', methods=['POST'])
@login_required
def api_enrollment_create():
    """Proxy: создать Enrollment (для графа связей)."""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403

    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400

        payload = _extract_request_data()
        resp = make_remote_request('POST', '/internal/remote-admin/api/enrollments', payload=payload)
        return jsonify(resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {'error': 'Invalid response'}), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying enrollment create: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/stats')
@login_required
def api_stats():
    """Получить статистику из выбранного окружения"""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403
    
    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400
        
        resp = make_remote_request('GET', '/internal/remote-admin/api/stats')
        
        if resp.status_code == 200:
            return jsonify(resp.json())
        else:
            return jsonify({'error': f'API returned {resp.status_code}'}), resp.status_code
            
    except Exception as e:
        logger.error(f"Error fetching stats: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500

if csrf:
    csrf.exempt(api_users_list)
    csrf.exempt(api_user_manage)
    csrf.exempt(api_users_graph)
    csrf.exempt(api_family_tie_manage)
    csrf.exempt(api_enrollment_manage)
    csrf.exempt(api_stats)


@remote_admin_bp.route('/api/task-formator/list')
@login_required
def api_task_formator_list():
    """Proxy: список заданий формироватора из выбранного окружения."""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403

    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400

        qs = request.query_string.decode('utf-8') if request.query_string else ''
        path = '/internal/remote-admin/api/tasks/formator'
        if qs:
            path = f"{path}?{qs}"

        resp = make_remote_request('GET', path)
        return jsonify(resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {'error': 'Invalid response'}), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying task formator list: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/task-formator/task/<int:task_id>')
@login_required
def api_task_formator_task(task_id: int):
    """Proxy: карточка задания формироватора."""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403

    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400

        resp = make_remote_request('GET', f'/internal/remote-admin/api/tasks/formator/{task_id}')
        return jsonify(resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {'error': 'Invalid response'}), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying task formator task: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/task-formator/task/<int:task_id>/review', methods=['POST'])
@login_required
def api_task_formator_save(task_id: int):
    """Proxy: сохранить ревью задания."""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403

    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400

        payload = _extract_request_data()
        resp = make_remote_request('POST', f'/internal/remote-admin/api/tasks/formator/{task_id}/review', payload=payload)
        return jsonify(resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {'error': 'Invalid response'}), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying task formator save: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/task-solutions/<int:task_id>')
@login_required
def api_task_solution_get(task_id: int):
    """Proxy: получить решение задания."""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403

    try:
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400

        resp = make_remote_request('GET', f'/internal/remote-admin/api/task-solutions/{task_id}')
        return jsonify(resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {'error': 'Invalid response'}), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying task solution: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/username-available', methods=['GET'])
@login_required
def api_username_available():
    """Proxy: проверка доступности логина"""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403
    try:
        import urllib.parse
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400
        username = request.args.get('username', '')
        exclude_user_id = request.args.get('exclude_user_id')
        path = f'/internal/remote-admin/api/username-available?username={urllib.parse.quote(username)}'
        if exclude_user_id:
            path += f'&exclude_user_id={exclude_user_id}'
        resp = make_remote_request('GET', path)
        if resp.status_code == 200:
            return jsonify(resp.json())
        return jsonify({'error': f'API returned {resp.status_code}'}), resp.status_code
    except Exception as e:
        logger.error(f"Error checking username availability: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/platform-id-available', methods=['GET'])
@login_required
def api_platform_id_available():
    """Proxy: проверка доступности platform_id"""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403
    try:
        import urllib.parse
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400
        platform_id = request.args.get('platform_id', '')
        exclude_user_id = request.args.get('exclude_user_id')
        path = f'/internal/remote-admin/api/platform-id-available?platform_id={urllib.parse.quote(platform_id)}'
        if exclude_user_id:
            path += f'&exclude_user_id={exclude_user_id}'
        resp = make_remote_request('GET', path)
        if resp.status_code == 200:
            return jsonify(resp.json())
        return jsonify({'error': f'API returned {resp.status_code}'}), resp.status_code
    except Exception as e:
        logger.error(f"Error checking platform_id availability: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


@remote_admin_bp.route('/api/numeric-id-available', methods=['GET'])
@login_required
def api_numeric_id_available():
    """Proxy: проверка доступности numeric_id"""
    if not (current_user.is_creator() or current_user.is_admin()):
        return jsonify({'error': 'Access denied'}), 403
    try:
        import urllib.parse
        env = get_current_environment()
        if not is_environment_configured(env):
            return jsonify({'error': f'Environment {env} is not configured'}), 400
        numeric_id = request.args.get('numeric_id', '')
        exclude_user_id = request.args.get('exclude_user_id')
        path = f'/internal/remote-admin/api/numeric-id-available?numeric_id={urllib.parse.quote(numeric_id)}'
        if exclude_user_id:
            path += f'&exclude_user_id={exclude_user_id}'
        resp = make_remote_request('GET', path)
        if resp.status_code == 200:
            return jsonify(resp.json())
        return jsonify({'error': f'API returned {resp.status_code}'}), resp.status_code
    except Exception as e:
        logger.error(f"Error checking numeric_id availability: {e}", exc_info=True)
        return jsonify({'error': 'Внутренняя ошибка сервера'}), 500


if csrf:
    csrf.exempt(api_task_formator_list)
    csrf.exempt(api_task_formator_task)
    csrf.exempt(api_task_formator_save)
    csrf.exempt(api_task_solution_get)
    csrf.exempt(api_username_available)
    csrf.exempt(api_platform_id_available)
    csrf.exempt(api_numeric_id_available)
