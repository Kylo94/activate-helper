"""游戏平台登录态模型：每账号一条，敏感字段加密存储。"""

import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class LoginSession(Base):
    """某游戏账号在本地保存的登录态。"""

    __tablename__ = "login_sessions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    game_account_id: Mapped[int] = mapped_column(
        ForeignKey("game_accounts.id"), unique=True, index=True
    )
    skey_enc: Mapped[str] = mapped_column(Text, default="")
    pskey_enc: Mapped[str | None] = mapped_column(Text)
    openid_enc: Mapped[str | None] = mapped_column(Text)
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    cookies_enc: Mapped[str | None] = mapped_column(Text)
    device_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="unknown")
    status_message: Mapped[str | None] = mapped_column(Text)
    last_check_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
