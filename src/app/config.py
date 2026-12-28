"""本地运行配置：Pydantic Settings，环境变量前缀 DNF_，支持 .env 覆盖。"""

import logging
import os
import secrets
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.timeutil import DEFAULT_TIMEZONE, validate_tz
from app.paths import default_database_url, secret_key_path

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

    # 扫码回填：局域网访问地址（留空自动探测）；回填专用监听端口（0=UI 端口+1）
    # 助手 App 唤起链接（留空用 intent 包名唤起）
    share_relay_host: str = ""
    share_relay_port: int = 0
    helper_app_scheme: str = ""
    # 微信票据回填中间页的默认活动 H5 地址（留空用内置签到有礼入口）
    wechat_act_url: str = ""
    # 纯 HTTP 扫码（QQ 主态 + 助手凭证）：默认不走系统代理，代理环境才需开启
    helper_qr_trust_env: bool = False

    # 收费授权与活动热更新（URL 留空则整块功能关闭，免费用户无感）
    # 默认指向正式授权服务（Caddy 反代 + Let's Encrypt 自动 HTTPS）。
    # 本地调试可设 DNF_LICENSE_SERVER_URL=http://127.0.0.1:18090 覆盖。
    license_server_url: str = "https://kylols.top"
    license_sync_on_start: bool = True  # 启动自动同步；UI 另有手动同步按钮

    # 重试与退避（P1-4）：HTTP 请求级由 HttpClient 使用；活动级由 runner 使用
    http_timeout: float = Field(default=15.0, gt=0)
    http_retries: int = Field(default=3, ge=1)
    retry_backoff: float = Field(default=0.5, gt=0)  # 退避基数（秒），按指数增长
    activity_retries: int = Field(default=2, ge=1)  # 网络类错误时重跑整个活动的最多次数

    # Web UI 访问口令：非回环监听（0.0.0.0 / 局域网 / Docker）时强制鉴权；
    # 留空则自动生成随机口令写入数据目录并打印在启动日志中。
    web_auth_password: str = ""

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


def _load_or_create_secret_key(settings: Settings) -> str:
    """读取已持久化的密钥；不存在则生成并写入数据库同目录。

    终端用户（打包版 exe / Docker / 源码）都不该被要求手动生成密钥。
    文件与数据库同目录，确保随数据卷一起备份/迁移，避免"库在密钥丢"导致登录态全失效。
    """
    path = secret_key_path(settings.database_url)
    if path.is_file():
        existing = path.read_text(encoding="utf-8").strip()
        if (
            existing
            and len(existing) >= _MIN_SECRET_LENGTH
            and existing not in _PLACEHOLDER_SECRETS
        ):
            return existing
        logger.warning("密钥文件 %s 内容无效，将重新生成；旧的登录态可能需要重新导入", path)

    key = secrets.token_urlsafe(48)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 0o600：仅当前用户可读写（Windows 上 mode 参数被忽略，属预期）
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(key)
    logger.info("已自动生成登录态加密密钥：%s", path)
    return key


def validate_for_runtime(settings: Settings) -> None:
    """启动时校验：时区合法；密钥缺省时自动生成并持久化，显式弱值仍拒绝。"""
    validate_tz(settings.timezone)

    if settings.secret_key == _MISSING_SECRET:
        # 终端用户零配置：首次运行生成，之后从同目录文件复用
        settings.secret_key = _load_or_create_secret_key(settings)
        return

    if settings.secret_key in _PLACEHOLDER_SECRETS or len(settings.secret_key) < _MIN_SECRET_LENGTH:
        raise RuntimeError(
            "DNF_SECRET_KEY 过短或仍是占位值（至少 16 位）。"
            "若想让程序自动生成并保存密钥，请直接移除该项配置。"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
