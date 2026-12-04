"""
Менеджер окружений для удаленной админки
Управляет выбором и переключением между production и sandbox
"""
import ipaddress
import os
import requests
import logging
from typing import Dict, Optional, Tuple
from flask import session, current_app
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

def _load_environments() -> Dict:
    """Загрузить конфигурацию окружений из переменных окружения"""
    envs = {}
    
    prod_url = os.environ.get('PRODUCTION_URL', '').strip()
    prod_token = os.environ.get('PRODUCTION_ADMIN_TOKEN', '').strip()
    if prod_url or prod_token:
        envs['production'] = {
            'name': 'Production',
            'url': prod_url,
            'token': prod_token,
            'description': 'Основное рабочее окружение'
        }
    
    sandbox_url = os.environ.get('SANDBOX_URL', '').strip()
    sandbox_token = os.environ.get('SANDBOX_ADMIN_TOKEN', '').strip()
    if sandbox_url or sandbox_token:
        envs['sandbox'] = {
            'name': 'Sandbox',
            'url': sandbox_url,
            'token': sandbox_token,
            'description': 'Тестовое окружение'
        }
    
    admin_url = os.environ.get('ADMIN_URL', '').strip()
    admin_token = os.environ.get('ADMIN_ADMIN_TOKEN', '').strip()
    if admin_url or admin_token:
        envs['admin'] = {
            'name': 'Admin',
            'url': admin_url,
            'token': admin_token,
            'description': 'Окружение удаленной админки'
        }
    
    env_vars = {}
    for key, value in os.environ.items():
        if key.startswith('ENV_') and key.endswith('_URL'):
            env_name = key[4:-4].lower()  # ENV_STAGING_URL -> staging
            if env_name not in envs:
                env_vars[env_name] = {'url': value.strip()}
        elif key.startswith('ENV_') and key.endswith('_TOKEN'):
            env_name = key[4:-6].lower()  # ENV_STAGING_TOKEN -> staging
            if env_name not in env_vars:
                env_vars[env_name] = {}
            env_vars[env_name]['token'] = value.strip()
    
    for env_name, config in env_vars.items():
        if config.get('url') or config.get('token'):
            envs[env_name] = {
                'name': env_name.capitalize(),
                'url': config.get('url', ''),
                'token': config.get('token', ''),
                'description': f'Окружение {env_name}'
            }
    
    return envs


def get_environments() -> Dict:
    """Получить актуальный список окружений"""
    return _load_environments()


def get_current_environment() -> str:
    """Получить текущее выбранное окружение из сессии"""
    envs = get_environments()
    
    # 1. Проверяем, настроено ли окружение из сессии
    session_env = session.get('remote_admin_environment')
    if session_env and session_env in envs:
        conf = envs[session_env]
        if conf.get('url') and conf.get('token'):
            return session_env
            
    # 2. Если в сессии нет или оно не настроено, ищем первое настроенное
    for env_name, conf in envs.items():
        if conf.get('url') and conf.get('token'):
            try:
                session['remote_admin_environment'] = env_name
                session.permanent = True
            except Exception:
                pass
            return env_name
            
    # 3. Резервный дефолтный вариант
    default_env = 'admin' if 'admin' in envs else (list(envs.keys())[0] if envs else 'production')
    return session.get('remote_admin_environment', default_env)


def set_current_environment(env: str) -> bool:
    """Установить текущее окружение в сессию"""
    envs = get_environments()
    if env in envs:
        session['remote_admin_environment'] = env
        session.permanent = True
        return True
    return False


def get_environment_config(env: Optional[str] = None) -> Dict:
    """Получить конфигурацию окружения"""
    if env is None:
        env = get_current_environment()
    
    envs = get_environments()
    return envs.get(env, {})


def is_environment_configured(env: Optional[str] = None) -> bool:
    """Проверить, настроено ли окружение"""
    config = get_environment_config(env)
    return bool(config.get('url') and config.get('token'))


def make_remote_request(method: str, path: str, payload: Optional[Dict] = None, env: Optional[str] = None, timeout: Optional[int] = None) -> requests.Response:
    """
    Выполнить запрос к удаленному API окружения.
    timeout: в секундах; по умолчанию 5. Для долгих операций (например, синхронизация эталонов) передайте 30 и больше.
    """
    if env is None:
        env = get_current_environment()
        
    config = get_environment_config(env)
    base_url = config.get('url', '').rstrip('/')
    token = config.get('token', '')
    
    if not base_url or not token:
        logger.warning(f"Environment {env} is not configured correctly")
        mock_resp = requests.Response()
        mock_resp.status_code = 503
        mock_resp._content = b'{"error": "Environment not configured"}'
        return mock_resp
    
    parsed_base = urlsplit(base_url)
    try:
        base_port = parsed_base.port
    except ValueError:
        base_port = -1
    allowed_hosts = {
        value.strip().lower()
        for value in (os.environ.get('REMOTE_ADMIN_ALLOWED_HOSTS') or '').split(',')
        if value.strip()
    }
    host = (parsed_base.hostname or '').lower()
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == 'localhost'
    local_environment = (os.environ.get('ENVIRONMENT') or '').strip().lower() in {'local', 'development', 'dev', 'testing'}
    if (
        parsed_base.username or parsed_base.password or parsed_base.query or parsed_base.fragment
        or parsed_base.path not in {'', '/'} or not host
        or (parsed_base.scheme == 'https' and base_port not in {None, 443})
        or (parsed_base.scheme == 'http' and not (local_environment and loopback) and base_port not in {None, 80})
        or base_port == -1
        or (parsed_base.scheme != 'https' and not (local_environment and loopback and parsed_base.scheme == 'http'))
        or (not loopback and host not in allowed_hosts)
        or not path.startswith('/') or path.startswith('//')
    ):
        logger.error('Remote-admin target rejected by HTTPS/host policy for environment %s', env)
        mock_resp = requests.Response()
        mock_resp.status_code = 403
        mock_resp._content = b'{"error": "Remote target is not approved"}'
        return mock_resp

    url = f"{base_url}{path}"
    headers = {
        'X-Admin-Token': token,
        'User-Agent': 'Remote-Admin/1.0',
        'Content-Type': 'application/json',
        'Accept': 'application/json'  # Явно указываем, что ожидаем JSON
    }
    if timeout is None:
        timeout = 5
    
    logger.debug("Making %s request to remote-admin environment %s at %s", method, env, path)
    
    try:
        if method.upper() == 'GET':
            resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=False)
        elif method.upper() == 'POST':
            resp = requests.post(url, headers=headers, json=(payload or {}), timeout=timeout, allow_redirects=False)
        elif method.upper() == 'PUT':
            resp = requests.put(url, headers=headers, json=(payload or {}), timeout=timeout, allow_redirects=False)
        elif method.upper() == 'DELETE':
            resp = requests.delete(url, headers=headers, timeout=timeout, allow_redirects=False)
        else:
            raise ValueError(f'Unsupported HTTP method: {method}')
        
        logger.debug("Remote-admin response from %s: status=%s", env, resp.status_code)
        
        if resp.status_code != 200:
            logger.warning("Remote-admin request to %s returned status %s", env, resp.status_code)
        
        return resp
    except requests.exceptions.RequestException as e:
        logger.error("Remote-admin request failed for %s (%s)", env, type(e).__name__)
        mock_resp = requests.Response()
        mock_resp.status_code = 502
        mock_resp._content = b'{"error": "Connection failed"}'
        return mock_resp


def get_environment_status(env: str) -> Dict:
    """Получить статус окружения (доступность, статистика)"""
    config = get_environment_config(env)
    
    if not is_environment_configured(env):
        return {
            'configured': False,
            'available': False,
            'error': 'Environment not configured'
        }
    
    try:
        resp = make_remote_request('GET', '/internal/remote-admin/status', env=env)
        if resp.status_code == 200:
            try:
                data = resp.json()
                return {
                    'configured': True,
                    'available': True,
                    'status': data.get('status', 'unknown'),
                    'stats': data.get('stats', {})
                }
            except ValueError as json_error:
                error_msg = str(json_error)
                response_preview = resp.text[:500] if resp.text else "(empty response)"
                logger.error(f"Failed to parse JSON from {env} status endpoint: {error_msg}")
                logger.error(f"Response status: {resp.status_code}, Content-Type: {resp.headers.get('Content-Type', 'unknown')}")
                logger.error(f"Response preview: {response_preview}")
                
                if resp.text and ('<html' in resp.text.lower() or '<!doctype' in resp.text.lower()):
                    logger.error(f"Received HTML page instead of JSON - likely redirected to login page")
                    return {
                        'configured': True,
                        'available': False,
                        'error': 'Received HTML instead of JSON (likely login redirect). Check if code is deployed and tokens match.'
                    }
                
                return {
                    'configured': True,
                    'available': False,
                    'error': f'Invalid response format: {error_msg[:100]}'
                }
        else:
            error_text = resp.text[:100] if resp.text else f'HTTP {resp.status_code}'
            return {
                'configured': True,
                'available': False,
                'error': error_text
            }
    except Exception as e:
        logger.error(f"Error checking environment {env} status: {e}", exc_info=True)
        return {
            'configured': True,
            'available': False,
            'error': str(e)[:100]  # Ограничиваем длину ошибки
        }


def get_all_environments_status() -> Dict[str, Dict]:
    """Получить статус всех окружений"""
    envs = get_environments()
    return {
        env: get_environment_status(env)
        for env in envs.keys()
    }
