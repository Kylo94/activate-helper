"""单次领取运行记录模型（账号 × 活动 × 一次执行）。"""

import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class RunRecord(Base):
    __tablename__ = "run_records"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    game_account_id: Mapped[int] = mapped_column(
        ForeignKey("game_accounts.id"), index=True
    )
    activity_code: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="running")
    category: Mapped[str] = mapped_column(String(32), default="")
    message: Mapped[str | None] = mapped_column(Text)
    # 步骤明细 JSON：[{"label","status","detail"}]，供运行记录页查看任务明细
    details_json: Mapped[str | None] = mapped_column(Text, default=None)
    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
