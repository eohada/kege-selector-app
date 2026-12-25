"""Unit tests for Redis-backed theory HTML caching and invalidation."""
from __future__ import annotations

import fnmatch

from markupsafe import Markup

from app.theory import routes as theory_routes


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str):
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value: str):
        self.store[key] = value
        self.ttls[key] = ttl

    def scan_iter(self, match: str = '*', count: int = 50):
        for k in list(self.store.keys()):
            if fnmatch.fnmatch(k, match):
                yield k

    def delete(self, *keys: str) -> int:
        deleted = 0
        for k in keys:
            if k in self.store:
                del self.store[k]
                self.ttls.pop(k, None)
                deleted += 1
        return deleted


def test_theory_html_cache_hit_and_invalidation(monkeypatch):
    fake = _FakeRedis()
    calls = {'count': 0}

    def fake_render(content):
        calls['count'] += 1
        return Markup(f'<p>{content}</p>')

    monkeypatch.setattr(theory_routes, '_get_theory_redis_client', lambda: fake)
    monkeypatch.setattr(theory_routes, '_render_theory_content_html', fake_render)

    html1 = theory_routes.get_rendered_theory_block_html(42, 'Привет мир')
    assert str(html1) == '<p>Привет мир</p>'
    assert isinstance(html1, Markup)
    assert calls['count'] == 1
    assert len(fake.store) == 1
    cached_key = next(iter(fake.store))
    assert cached_key.startswith('theory:html:v1:42:')
    assert fake.ttls[cached_key] == 86400

    # Cache hit: must not re-render
    html2 = theory_routes.get_rendered_theory_block_html(42, 'Привет мир')
    assert str(html2) == '<p>Привет мир</p>'
    assert calls['count'] == 1

    # Different content hash: must re-render even before explicit invalidation
    html3 = theory_routes.get_rendered_theory_block_html(42, 'Обновлённый текст')
    assert str(html3) == '<p>Обновлённый текст</p>'
    assert calls['count'] == 2
    assert len(fake.store) == 2

    # Unrelated block stays untouched on invalidation
    theory_routes.get_rendered_theory_block_html(99, 'Другой блок')
    assert calls['count'] == 3

    deleted = theory_routes.invalidate_theory_block_html(42)
    assert deleted == 2
    assert all(not k.startswith('theory:html:v1:42:') for k in fake.store)
    assert any(k.startswith('theory:html:v1:99:') for k in fake.store)


def test_theory_html_cache_graceful_fallback_without_redis(monkeypatch):
    monkeypatch.setattr(theory_routes, '_get_theory_redis_client', lambda: None)
    rendered = theory_routes.get_rendered_theory_block_html(7, '**жирный**')
    assert isinstance(rendered, Markup)
    assert 'жирный' in str(rendered)
    assert theory_routes.invalidate_theory_block_html(7) == 0


def test_lesson_room_does_not_eager_render_all_theory_blocks():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    src = (root / 'app' / 'lessons' / 'routes.py').read_text(encoding='utf-8')
    # Ensure _theory_os_sections uses cached helper and lesson_interactive_room
    # no longer eagerly calls _render_theory_content_html(item.content) in a loop.
    assert 'get_rendered_theory_block_html(block.id' in src
    assert "'content_html': _render_theory_content_html(item.content)" not in src
