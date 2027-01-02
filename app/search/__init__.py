"""Universal RBAC Search & BooLinks service package (v3.51.0)."""
from app.search.universal_search import (
    universal_search,
    resolve_entity_preview,
    get_available_categories,
    get_role_pages,
)
from app.search.boolinks_service import (
    parse_boolinks,
    sync_entity_links,
    delete_entity_links,
    resolve_links_for_viewer,
    get_backlinks,
    ENTITY_META,
)

__all__ = [
    'universal_search',
    'resolve_entity_preview',
    'get_available_categories',
    'get_role_pages',
    'parse_boolinks',
    'sync_entity_links',
    'delete_entity_links',
    'resolve_links_for_viewer',
    'get_backlinks',
    'ENTITY_META',
]
