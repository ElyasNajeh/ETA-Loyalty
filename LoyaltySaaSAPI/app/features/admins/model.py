from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.db import Base

if TYPE_CHECKING:
    from app.features.auth.model import AuthSession

USERNAME_INDEX = "uq_admins_username_ci"
EMAIL_INDEX = "uq_admins_email_ci"
CASE_COLLATION = "und-x-icu"


class Admin(Base):
    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.statement_timestamp(),
    )

    sessions: Mapped[list["AuthSession"]] = relationship(
        back_populates="admin", passive_deletes="all", lazy="raise"
    )

    __table_args__ = (
        Index(
            USERNAME_INDEX,
            text(f'lower(username::text COLLATE "{CASE_COLLATION}")'),
            unique=True,
        ),
        Index(
            EMAIL_INDEX,
            text(f'lower(email::text COLLATE "{CASE_COLLATION}")'),
            unique=True,
        ),
    )
