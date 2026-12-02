"""账号级扩展凭证：论坛 Cookie、助手三件套、心悦票据等独立登录态。

与 LoginSession 的 QQ/QC 登录态分开存储，避免独立凭证与游戏账号串号。
敏感值统一用 DNF_SECRET_KEY 加密后落库。
"""

import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ExtraCredential(Base):
    """某账号的一条扩展凭证（key -> 加密 value）。"""

    __tablename__ = "extra_credentials"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    game_account_id: Mapped[int] = mapped_column(
        ForeignKey("game_accounts.id", ondelete="CASCADE"), index=True
    )
    key: Mapped[str] = mapped_column(String(64))
    value_enc: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
