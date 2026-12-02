"""时间工具测试：naive UTC 存储 ↔ 业务时区判定/展示。"""

import datetime
from typing import Any

import pytest

from app.core.timeutil import (
    format_local,
    local_month,
    local_today,
    now_in_tz,
    resolve_tz,
    to_local,
    utcnow,
    validate_tz,
)

SHANGHAI = "Asia/Shanghai"


def test_utcnow_is_naive_utc() -> None:
    now = utcnow()
    assert now.tzinfo is None
    delta = abs((datetime.datetime.now(datetime.UTC).replace(tzinfo=None) - now).total_seconds())
    assert delta < 5


def test_validate_tz_returns_name() -> None:
    assert validate_tz(SHANGHAI) == SHANGHAI


def test_validate_tz_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="未知时区"):
        validate_tz("Mars/Olympus")
    with pytest.raises(ValueError, match="未知时区"):
        resolve_tz("")


def test_to_local_uses_business_timezone() -> None:
    # 2026-09-07 16:30 UTC == 2026-09-08 00:30 北京时间（跨天）
    utc_dt = datetime.datetime(2026, 9, 7, 16, 30)
    local = to_local(utc_dt, SHANGHAI)
    assert (local.year, local.month, local.day, local.hour) == (2026, 9, 8, 0)
    assert local.tzinfo is not None


def test_to_local_is_not_naive() -> None:
    assert to_local(datetime.datetime(2026, 1, 1), "UTC").utcoffset() == datetime.timedelta(0)


def test_resolve_tz_passthrough_zoneinfo() -> None:
    """内部函数既收时区名也收 ZoneInfo，避免调用方反复解析。"""
    tz = resolve_tz(SHANGHAI)
    assert resolve_tz(tz) is tz


def test_local_today_accepts_zoneinfo_or_name() -> None:
    assert local_today(SHANGHAI) == local_today(resolve_tz(SHANGHAI))


def test_local_today_differs_across_timezones_at_midnight() -> None:
    """同一时刻在 UTC 与北京时间可能属于不同日期——正是本次改造要修的偏差。"""
    utc_dt = datetime.datetime(2026, 9, 7, 16, 30)
    assert utc_dt.date() == datetime.date(2026, 9, 7)
    assert to_local(utc_dt, SHANGHAI).date() == datetime.date(2026, 9, 8)


def test_now_in_tz_is_aware() -> None:
    now = now_in_tz(SHANGHAI)
    assert now.tzinfo is not None
    assert now.utcoffset() == datetime.timedelta(hours=8)


def test_format_local_converts_to_business_tz() -> None:
    utc_dt = datetime.datetime(2026, 9, 7, 16, 30, 5)
    assert format_local(utc_dt, SHANGHAI) == "09-08 00:30:05"
    assert format_local(utc_dt, "UTC") == "09-07 16:30:05"


def test_format_local_handles_none() -> None:
    assert format_local(None, SHANGHAI) == "-"


def test_local_month_uses_business_tz_boundary() -> None:
    """北京时间 9/1 00:30（= UTC 8/31 16:30）必须算 9 月，而非 UTC 的 8 月。"""
    shanghai = resolve_tz(SHANGHAI)
    same_instant_utc = (
        datetime.datetime(2026, 9, 1, 0, 30, tzinfo=shanghai).astimezone(datetime.UTC)
    )
    assert same_instant_utc.strftime("%Y%m") == "202608"

    class _FrozenDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz: Any = None) -> "_FrozenDatetime":
            return same_instant_utc.astimezone(tz)  # type: ignore[return-value]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.core.timeutil.datetime.datetime", _FrozenDatetime)
        assert local_month("UTC") == "202608"
        assert local_month(SHANGHAI) == "202609"
