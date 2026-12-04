"""Async code checking task — delegates student code to the isolated runner."""
import logging
import time

from app.python_sandbox_client import PythonSandboxUnavailable, run_python_raw
from celery_app import celery


logger = logging.getLogger(__name__)


def run_code_in_isolated_sandbox(
    code: str,
    *,
    language: str = 'python3',
    test_input: str = '',
    expected_output: str = '',
    time_limit: int = 10,
):
    if language not in {'python3', 'python'}:
        return {
            'success': False,
            'output': '',
            'error': f'Unsupported language: {language}',
            'execution_time': 0.0,
        }

    try:
        timeout_seconds = max(0.5, min(float(time_limit), 5.0))
    except (TypeError, ValueError):
        return {'success': False, 'output': '', 'error': 'Invalid time limit', 'execution_time': 0.0}

    start = time.monotonic()
    try:
        result = run_python_raw(code, stdin=test_input, timeout_seconds=timeout_seconds)
    except PythonSandboxUnavailable as exc:
        logger.warning('Isolated Python code check unavailable (%s)', type(exc).__name__)
        return {
            'success': False,
            'output': '',
            'error': 'Isolated Python runner is unavailable',
            'execution_time': round(time.monotonic() - start, 3),
        }

    output = str(result.get('stdout') or '').strip()
    error = str(result.get('stderr') or '').strip()
    success = bool(result.get('ok'))
    if success and expected_output:
        success = output == expected_output.strip()
    return {
        'success': success,
        'output': output,
        'error': error,
        'execution_time': round(time.monotonic() - start, 3),
    }


@celery.task(bind=True, max_retries=2, default_retry_delay=5)
def check_code_task(
    self,
    code: str,
    language: str = 'python3',
    test_input: str = '',
    expected_output: str = '',
    time_limit: int = 10,
):
    """Execute student code through the isolated Python sandbox service.

    Returns dict with success, output, error, execution_time.
    """
    try:
        return run_code_in_isolated_sandbox(
            code,
            language=language,
            test_input=test_input,
            expected_output=expected_output,
            time_limit=time_limit,
        )
    except Exception as exc:
        logger.warning('Isolated Python code check failed (%s)', type(exc).__name__)
        raise self.retry(exc=exc)
