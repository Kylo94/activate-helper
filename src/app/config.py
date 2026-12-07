"""本地运行配置：Pydantic Settings，环境变量前缀 DNF_，支持 .env 覆盖。"""

import logging
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.timeutil import DEFAULT_TIMEZONE, validate_tz
from app.paths import default_database_url

logger = logging.getLogger(__name__)

_PLACEHOLDER_SECRETS = frozenset({"dev-secret-change-me", "change-me-in-production"})
_MIN_SECRET_LENGTH = 16
_MISSING_SECRET = "missing-secret-key"


class Settings(BaseSettings):
    """本地 CLI 运行配置。"""

    model_config = SettingsConfigDict(
        env_prefix="DNF_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "dnf-helper"
    secret_key: str = _MISSING_SECRET
    timezone: str = DEFAULT_TIMEZONE
    log_level: str = "INFO"
    database_url: str = Field(default_factory=default_database_url)
    debug: bool = False

    # 扫码回填：局域网访问地址（留空自动探测）；助手 App 唤起链接（留空用 intent 包名唤起）
    share_relay_host: str = ""
    helper_app_scheme: str = ""
    # 微信票据回填中间页的默认活动 H5 地址（留空用内置签到有礼入口）
    wechat_act_url: str = ""
    # 纯 HTTP 扫码（QQ 主态 + 助手凭证）：默认不走系统代理，代理环境才需开启
    helper_qr_trust_env: bool = False

    # 重试与退避（P1-4）：HTTP 请求级由 HttpClient 使用；活动级由 runner 使用
    http_timeout: float = Field(default=15.0, gt=0)
    http_retries: int = Field(default=3, ge=1)
    retry_backoff: float = Field(default=0.5, gt=0)  # 退避基数（秒），按指数增长
    activity_retries: int = Field(default=2, ge=1)  # 网络类错误时重跑整个活动的最多次数

    # Webhook 通知（P1-5）：默认关闭
    webhook_enabled: bool = False
    webhook_url: str = ""
    webhook_type: str = "auto"  # auto / wecom / dingtalk / telegram / generic
    webhook_secret: str = ""  # 钉钉加签密钥（可选）
    webhook_timeout: float = Field(default=10.0, gt=0)

    @field_validator("secret_key", mode="after")
    @classmethod
    def _normalize_secret_key(cls, value: str) -> str:
        return value.strip() or _MISSING_SECRET


def validate_for_runtime(settings: Settings) -> None:
    """启动时校验：时区必须合法，登录态加密密钥必须足够强。"""
    validate_tz(settings.timezone)

    if (
        settings.secret_key == _MISSING_SECRET
        or settings.secret_key in _PLACEHOLDER_SECRETS
        or len(settings.secret_key) < _MIN_SECRET_LENGTH
    ):
        raise RuntimeError(
            "请设置足够强的 DNF_SECRET_KEY（至少 16 位，且不能使用占位值）。"
            "该密钥用于加密本地保存的 skey/openid/access_token；"
            "生成示例：python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
