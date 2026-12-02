"""本地账号的活动开关模型。"""

import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ActivitySetting(Base):
    """无记录表示未启用；enabled=false 表示用户显式关闭。"""

    __tablename__ = "activity_settings"
    __table_args__ = (
        UniqueConstraint("game_account_id", "activity_code", name="uq_account_activity"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    game_account_id: Mapped[int] = mapped_column(
        ForeignKey("game_accounts.id", ondelete="CASCADE"), index=True
    )
    activity_code: Mapped[str] = mapped_column(String(64), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    extra_json: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
