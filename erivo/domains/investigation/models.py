from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from erivo.core.db import Base
from erivo.core.types import bigint_pk_type, json_type

_running = text("status = 'running'")


class InvestigationRun(Base):
    __tablename__ = "issue_investigation_runs"
    __table_args__ = (
        Index("issue_investigation_history", "issue_id", "id"),
        Index(
            "issue_investigation_running",
            "issue_id",
            unique=True,
            postgresql_where=_running,
            sqlite_where=_running,
        ),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    issue_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("issues.id", ondelete="CASCADE"))
    trigger: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    report: Mapped[dict[str, Any] | None] = mapped_column(json_type())
