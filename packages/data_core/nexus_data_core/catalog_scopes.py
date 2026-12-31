from enum import StrEnum


class CatalogScope(StrEnum):
    INITIAL = "worlds-lec-2026-v1"
    EXPANDED = "worlds-lec-2026-v2"
    HISTORICAL = "worlds-lec-2024-v1"


CATALOG_ORDER = (CatalogScope.INITIAL, CatalogScope.EXPANDED, CatalogScope.HISTORICAL)
