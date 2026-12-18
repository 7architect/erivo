from sqlalchemy import BigInteger, Boolean, ForeignKeyConstraint, String, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from erivo.core.db import Base
from erivo.domains.sso.schemas import Protocol


class SsoBinding(Base):
    __tablename__ = "sso_bindings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("protocol", "issuer", "subject"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    organization_id: Mapped[int] = mapped_column(BigInteger, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    protocol: Mapped[Protocol] = mapped_column(String(4))
    issuer: Mapped[str] = mapped_column(String(512))
    subject: Mapped[str] = mapped_column(String(255))
    approved: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
