"""时间统一处理：存储用 naive UTC，业务判定/展示用可配置业务时区。

约定（详见 README「配置」章节与 docs/activity-config.md 的时间窗口说明）：

- **存储**：所有入库时间均为 naive UTC，与 SQLite 的 DateTime 列一致，避免时区歧义。
- **业务判定**：凡「今天 / 本月 / 跨天」类判断，一律先转成业务时区再取日期。
- **展示**：Web 页面按业务时区渲染，页面需标注时区。
"""

import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# 与配置默认值保持一致；活动上下文等无配置场景下的兜底时区
DEFAULT_TIMEZONE = "Asia/Shanghai"

UTC_TZ = datetime.UTC


def utcnow() -> datetime.datetime:
    """当前时间（naive UTC），入库统一用它。"""
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def resolve_tz(tz: ZoneInfo | str) -> ZoneInfo:
    """解析时区：接受 ZoneInfo 或时区名；非法时区名抛 ValueError。

    异常时区名在 dev 会直接被启动校验拦下，prod 更早，因此运行时基本不会失败。
    """
    if isinstance(tz, ZoneInfo):
        return tz
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"未知时区: {tz!r}") from exc


def validate_tz(tz_name: str) -> str:
    """校验时区名合法并原样返回，供启动时快速失败。"""
    resolve_tz(tz_name)
    return tz_name


def to_local(dt_utc_naive: datetime.datetime, tz: ZoneInfo | str) -> datetime.datetime:
    """把 naive UTC 时间转为业务时区的 aware 时间。"""
    return dt_utc_naive.replace(tzinfo=datetime.UTC).astimezone(resolve_tz(tz))


def now_in_tz(tz: ZoneInfo | str) -> datetime.datetime:
    """业务时区的当前 aware 时间。"""
    return datetime.datetime.now(resolve_tz(tz))


def local_today(tz: ZoneInfo | str) -> datetime.date:
    """业务时区下的「今天」——跨天判定（每日一次等）用它。"""
    return now_in_tz(tz).date()


def local_month(tz: ZoneInfo | str) -> str:
    """业务时区下的当前年月，形如 ``202609``（活动按本月查询时用）。"""
    return now_in_tz(tz).strftime("%Y%m")


def format_local(
    dt_utc_naive: datetime.datetime | None,
    tz: ZoneInfo | str,
    fmt: str = "%m-%d %H:%M:%S",
) -> str:
    """把库里的 naive UTC 时间按业务时区格式化（模板展示用）。"""
    if dt_utc_naive is None:
        return "-"
    return to_local(dt_utc_naive, tz).strftime(fmt)
