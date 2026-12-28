"""按账号 × 本地日期记录每日领取是否已执行（用于当天补跑与去重）。"""

import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class DailyRunMark(Base):
    __tablename__ = "daily_run_marks"
    __table_args__ = (
        UniqueConstraint("game_account_id", "day", "kind", name="uq_daily_run_mark"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    game_account_id: Mapped[int] = mapped_column(
        ForeignKey("game_accounts.id"), index=True
    )
    day: Mapped[str] = mapped_column(String(10), index=True)
    kind: Mapped[str] = mapped_column(String(32), default="daily")
    finished_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
