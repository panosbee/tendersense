"""CPV category reports and unified case aggregation."""

from backend.core.reports.cases import aggregate_category
from backend.core.reports.docx import build_category_docx
from backend.core.reports.service import (
    create_profile,
    delete_profile,
    get_profile,
    list_profiles,
    update_profile,
)

__all__ = [
    "aggregate_category",
    "build_category_docx",
    "create_profile",
    "delete_profile",
    "get_profile",
    "list_profiles",
    "update_profile",
]
