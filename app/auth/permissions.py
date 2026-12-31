"""
Реестр прав доступа системы.
Здесь определены все возможные 'рубильники'.
"""

PERMISSION_CATEGORIES = {
    'users': 'Управление пользователями',
    'content': 'Управление контентом',
    'system': 'Системные настройки',
    'finance': 'Финансы и статистика',
    'tools': 'Инструменты',
    'design': 'Дизайн',
    'groups': 'Группы/классы',
    'diagnostics': 'Диагностика',
    'billing': 'Тарифы и подписки',
    'trainer': 'Тренажёр'
}

ALL_PERMISSIONS = {
    'user.view_list': {'name': 'Просмотр списка пользователей', 'category': 'users'},
    'user.create': {'name': 'Создание пользователей', 'category': 'users'},
    'user.edit': {'name': 'Редактирование пользователей', 'category': 'users'},
    'user.delete': {'name': 'Удаление пользователей', 'category': 'users'},
    'user.manage_roles': {'name': 'Изменение ролей', 'category': 'users'},
    'user.view_details': {'name': 'Просмотр чувствительных сведений пользователя', 'category': 'users'},
    'user.admin_directory': {'name': 'Доступ к административному реестру пользователей', 'category': 'users'},
    'user.manage_status': {'name': 'Блокировка и восстановление аккаунтов', 'category': 'users'},
    'user.reset_password': {'name': 'Запуск безопасного сброса пароля', 'category': 'users'},
    'teacher.view_list': {'name': 'Просмотр реестра преподавателей', 'category': 'users'},
    'teacher.manage_access': {'name': 'Приостановка и восстановление доступа преподавателя', 'category': 'users'},
    'onboarding.view': {'name': 'Просмотр приглашений онбординга', 'category': 'users'},
    'onboarding.invite': {'name': 'Создание и отзыв приглашений онбординга', 'category': 'users'},
    
    'lesson.create': {'name': 'Создание уроков', 'category': 'content'},
    'lesson.edit': {'name': 'Редактирование уроков', 'category': 'content'},
    'lesson.delete': {'name': 'Удаление уроков', 'category': 'content'},
    'task.manage': {'name': 'Управление банком заданий', 'category': 'content'},
    'assignment.create': {'name': 'Создание и распределение работ', 'category': 'content'},
    'assignment.grade': {'name': 'Проверка работ', 'category': 'content'},
    'assignment.view': {'name': 'Просмотр работ', 'category': 'content'},

    'gradebook.view': {'name': 'Просмотр журнала оценок', 'category': 'finance'},
    'gradebook.edit': {'name': 'Редактирование журнала оценок', 'category': 'finance'},

    'groups.view': {'name': 'Просмотр групп/классов', 'category': 'groups'},
    'groups.manage': {'name': 'Управление группами/классами', 'category': 'groups'},

    'finance.view_stats': {'name': 'Просмотр общей статистики', 'category': 'finance'},
    'billing.manage': {'name': 'Управление тарифами и подписками', 'category': 'billing'},
    'billing.view': {'name': 'Просмотр тарифов и подписок', 'category': 'billing'},
    
    'tools.testers': {'name': 'Управление тестировщиками', 'category': 'tools'},
    'qa.view_pool': {'name': 'Просмотр тестового пула', 'category': 'tools'},
    'qa.view_assigned': {'name': 'Просмотр назначенных QA-заданий', 'category': 'tools'},
    'qa.view_reports': {'name': 'Просмотр QA-отчётов', 'category': 'tools'},
    'qa.manage_tasks': {'name': 'Управление QA-заданиями', 'category': 'tools'},
    'qa.report': {'name': 'Создание собственных QA-отчётов', 'category': 'tools'},
    'tools.schedule': {'name': 'Управление расписанием', 'category': 'tools'},
    'schedule.view': {'name': 'Просмотр расписания', 'category': 'tools'},

    'diagnostics.view': {'name': 'Просмотр диагностики ученика', 'category': 'diagnostics'},
    'diagnostics.checkpoints': {'name': 'Сохранение контрольных точек диагностики', 'category': 'diagnostics'},

    'trainer.use': {'name': 'Доступ к тренажёру', 'category': 'trainer'},
    'trainer.manage_knowledge': {'name': 'Управление базой примеров тренажёра', 'category': 'trainer'},

    'theory.view': {'name': 'Просмотр теории по заданиям ЕГЭ', 'category': 'content'},
    'theory.manage': {'name': 'Управление теоретическим блоком (создание/редактирование)', 'category': 'content'},

    'system.logs': {'name': 'Просмотр логов', 'category': 'system'},
    'system.settings': {'name': 'Настройки системы', 'category': 'system'},
    'audit.view': {'name': 'Просмотр журнала административных действий', 'category': 'system'},
    'support.view': {'name': 'Просмотр обращений поддержки', 'category': 'system'},
    'support.manage': {'name': 'Управление обращениями поддержки', 'category': 'system'},
    'support.broadcast': {'name': 'Массовая рассылка пользователям', 'category': 'system'},
    'platform.view': {'name': 'Просмотр агрегированного состояния платформы', 'category': 'system'},
    'analytics.view': {'name': 'Просмотр продуктовой аналитики', 'category': 'finance'},
    'maintenance.preview': {'name': 'Предварительный просмотр обслуживания', 'category': 'system'},
    'maintenance.apply': {'name': 'Применение безопасного обслуживания', 'category': 'system'},
}

DEFAULT_ROLE_PERMISSIONS = {
    'creator': list(ALL_PERMISSIONS.keys()),
    'chief_admin': [key for key in ALL_PERMISSIONS if key not in {'user.delete', 'system.settings', 'support.broadcast'}],
    'admin': [key for key in ALL_PERMISSIONS if key not in {
        'user.delete', 'user.manage_roles', 'system.settings', 'billing.manage', 'maintenance.apply', 'support.broadcast'
    }],
    'chief_tester': ['tools.testers', 'task.manage', 'qa.view_pool', 'qa.view_reports', 'qa.manage_tasks'],
    'content_maker': [
        'lesson.create', 'lesson.edit', 'lesson.delete',
        'task.manage', 'assignment.create', 'assignment.grade', 'assignment.view',
        'gradebook.view', 'gradebook.edit', 'groups.view', 'groups.manage',
        'tools.schedule', 'schedule.view', 'diagnostics.view', 'diagnostics.checkpoints',
        'trainer.use', 'trainer.manage_knowledge',
        'theory.view', 'theory.manage',
    ],
    'designer': [],
    'tutor': ['lesson.create', 'lesson.edit', 'gradebook.view', 'gradebook.edit', 'groups.view', 'groups.manage', 'user.view_list', 'tools.schedule', 'schedule.view', 'task.manage', 'assignment.create', 'assignment.grade', 'assignment.view', 'diagnostics.view', 'diagnostics.checkpoints', 'trainer.use', 'theory.view'],
    'teacher': ['lesson.create', 'lesson.edit', 'gradebook.view', 'gradebook.edit', 'groups.view', 'groups.manage', 'user.view_list', 'tools.schedule', 'schedule.view', 'task.manage', 'assignment.create', 'assignment.grade', 'assignment.view', 'diagnostics.view', 'diagnostics.checkpoints', 'trainer.use', 'theory.view'],
    'student': ['gradebook.view', 'assignment.view', 'schedule.view', 'diagnostics.view', 'trainer.use', 'theory.view'],
    'parent': ['gradebook.view', 'assignment.view', 'schedule.view', 'diagnostics.view', 'trainer.use', 'theory.view'],
    'tester': ['qa.view_assigned', 'qa.report'],
    'support': ['user.view_list', 'user.admin_directory', 'support.view', 'support.manage', 'diagnostics.view'],
}
