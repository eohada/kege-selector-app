from concurrent.futures import ThreadPoolExecutor
from threading import Barrier


def test_one_time_token_is_consumed_once_across_parallel_sessions(tmp_path):
    from app import create_app, db
    from app.models import User
    from app.utils.one_time_tokens import consume_one_time_token
    from app.utils.timezone import utc_now

    database_path = tmp_path / 'one-time-token-race.sqlite'
    isolated_app = create_app({
        'TESTING': True,
        'WTF_CSRF_ENABLED': False,
        'SQLALCHEMY_DATABASE_URI': f'sqlite:///{database_path}',
        'SQLALCHEMY_TRACK_MODIFICATIONS': False,
    })
    with isolated_app.app_context():
        db.create_all()
        actor = User(
            username='one-time-token-race',
            email='one-time-token-race@example.test',
            password_hash='test-hash',
            role='creator',
            is_active=True,
        )
        db.session.add(actor)
        db.session.commit()
        actor_id = actor.id

    barrier = Barrier(2)
    expires_at = int(utc_now().timestamp()) + 120

    def consume():
        with isolated_app.app_context():
            barrier.wait(timeout=5)
            return consume_one_time_token(
                'same-signed-token',
                purpose='parallel_test',
                expires_at=expires_at,
                actor_user_id=actor_id,
                actor_role='creator',
            )

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _index: consume(), range(2)))
        assert sorted(results) == [False, True]
    finally:
        with isolated_app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
