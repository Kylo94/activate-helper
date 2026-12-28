"""本地游戏账号模型。"""

import datetime

from sqlalchemy import DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class GameAccount(Base):
    __tablename__ = "game_accounts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    uin: Mapped[str] = mapped_column(String(32), index=True)
    platform: Mapped[str] = mapped_column(String(16), default="qq")
    note: Mapped[str | None] = mapped_column(String(255))
    # 账号级默认 DNF 角色（自选大区/全服扫描结果），优先于道聚城绑定角色
    default_role_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
