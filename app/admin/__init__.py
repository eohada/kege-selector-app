"""
Блюпринт администрирования
"""
from flask import Blueprint

admin_bp = Blueprint('admin', __name__)

from app.admin import routes
from app.admin import routes_permissions  # Импортируем новый файл с роутами
from app.admin import diagnostics
from app.admin import user_management  # API endpoints для управления пользователями
from app.admin import family_management  # API endpoints для управления семейными связями
from app.admin import enrollment_management  # API endpoints для управления учебными контрактами
from app.admin import remote_admin_api  # Внутренние API для удаленной админки
from app.admin import task_formator  # Формироватор банка заданий (фундамент)
from app.admin import teacher_control  # Центр управления преподавателями (/admin/teachers)
from app.admin.qa_management import qa_bp  # QA Control Room
from app.admin.impersonate import admin_impersonate_bp  # Имперсонация

