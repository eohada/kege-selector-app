"""Read-only ORM access to task classification columns already present in the database."""

from sqlalchemy import Boolean, String, literal_column
from sqlalchemy.orm import column_property

from app.models import Tasks


def install_task_classification_properties():
    mapper = Tasks.__mapper__
    properties = {
        'is_official': Boolean(),
        'official_note': String(120),
    }
    for name, column_type in properties.items():
        if name not in mapper.attrs:
            mapper.add_property(
                name,
                column_property(literal_column(name, type_=column_type)),
            )
