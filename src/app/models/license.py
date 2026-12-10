"""客户端 license 记录：按 QQ 保存一份授权 token（Fernet 加密）。"""

import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class LicenseRecord(Base):
    """某 QQ 的服务端授权 token；一个账号一份，重新激活覆盖。"""

    __tablename__ = "licenses"

    qq: Mapped[str] = mapped_column(String(32), primary_key=True)
    token_enc: Mapped[str] = mapped_column(String(2048))
    machine_id: Mapped[str] = mapped_column(String(64), default="")
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
