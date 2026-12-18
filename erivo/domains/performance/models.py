from datetime import datetime
from typing import Literal

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, LargeBinary, Text
from sqlalchemy.orm import Mapped, mapped_column

from erivo.core.db import Base
from erivo.core.types import bigint_pk_type

RegressionStatus = Literal["detected", "confirmed", "recovered"]


class PerformanceCheck(Base):
    __tablename__ = "performance_checks"

    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    regression_window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PerformanceRegression(Base):
    __tablename__ = "performance_regressions"
    __table_args__ = (
        Index("performance_regressions_project_window", "project_id", "window_end", "id"),
        Index("performance_regressions_project_recovered", "project_id", "recovered_at"),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE")
    )
    issue_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("issues.id", ondelete="SET NULL")
    )
    fingerprint: Mapped[bytes] = mapped_column(LargeBinary)
    transaction: Mapped[str] = mapped_column(Text)
    environment: Mapped[str | None] = mapped_column(Text)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    baseline_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    current_p95_ms: Mapped[int] = mapped_column(BigInteger)
    baseline_p95_ms: Mapped[int] = mapped_column(BigInteger)
    current_count: Mapped[int] = mapped_column(BigInteger)
    baseline_count: Mapped[int] = mapped_column(BigInteger)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def status(self) -> RegressionStatus:
        if self.recovered_at is not None:
            return "recovered"
        return "confirmed" if self.confirmed_at is not None else "detected"
