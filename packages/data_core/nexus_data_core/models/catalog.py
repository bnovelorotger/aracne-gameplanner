from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from nexus_data_core.models.entities import Base


class CatalogSeries(Base):
    __tablename__ = "catalog_series"

    series_id: Mapped[str] = mapped_column(ForeignKey("series.id"), primary_key=True)
    competition: Mapped[str] = mapped_column(String(32))
    content_hash: Mapped[str] = mapped_column(String(64))


class CatalogSuppression(Base):
    __tablename__ = "catalog_suppressions"

    player_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
