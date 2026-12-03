"""道聚城聚豆余额查询活动单测（mock HTTP，不触网）。"""

from typing import Any

import pytest

from app.activities.base import ActivityContext
from app.activities.builtin.djc_balance import DjcBalanceActivity
from app.activities.errors import ActivityError, ErrorKind
from app.http.client import HttpError
from app.models import GameAccount


class FakeHttp:
    def __init__(self, response: dict[str, Any] | Exception) -> None:
        self.response = response
        self.urls: list[str] = []

    def get_json(self, url: str, **_: Any) -> dict[str, Any]:
        self.urls.append(url)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def close(self) -> None:
        pass


def _ctx(http: FakeHttp, *, qc: bool = True) -> ActivityContext:
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o10001", platform="qq"),
        uin="o10001",
        skey="@skey",
        openid="OPENID" if qc else "",
        access_token="TOKEN" if qc else "",
        device_id="device-1",
        http=http,  # type: ignore[arg-type]
    )


def test_balance_parsed() -> None:
    http = FakeHttp({"ret": 0, "msg": "ok", "balance": "1234", "allin": "5678"})
    result = DjcBalanceActivity().run(_ctx(http))
    assert result.success is True
    assert not result.skipped
    assert "1234" in result.message
    assert any("1234" in d for d in result.details)
    assert any("5678" in d for d in result.details)
    assert "app.bean.balance" in http.urls[0]


def test_balance_parsed_from_data_envelope() -> None:
    """旧仓实测响应把余额放在 data 里，不能只看顶层字段。"""
    http = FakeHttp({"ret": 0, "msg": "ok", "data": {"balance": 12, "allin": 345}})
    result = DjcBalanceActivity().run(_ctx(http))
    assert result.success is True
    assert "当前余额：12 聚豆" in result.details
    assert "历史累计获取：345 聚豆" in result.details


def test_balance_missing_fields_raises_instead_of_dashes() -> None:
    http = FakeHttp({"ret": 0, "msg": "ok", "data": {}})
    with pytest.raises(ActivityError, match="balance/allin"):
        DjcBalanceActivity().run(_ctx(http))


def test_balance_missing_qc_is_skipped() -> None:
    result = DjcBalanceActivity().run(_ctx(FakeHttp({}), qc=False))
    assert result.skipped is True
    assert "QC" in result.message


def test_balance_expired_raises_login_invalid() -> None:
    http = FakeHttp({"ret": "-990301", "msg": "登录态无效"})
    with pytest.raises(ActivityError) as exc:
        DjcBalanceActivity().run(_ctx(http))
    assert exc.value.kind == ErrorKind.LOGIN_INVALID


def test_balance_network_error_is_network_kind() -> None:
    http = FakeHttp(HttpError("连接超时"))
    with pytest.raises(ActivityError) as exc:
        DjcBalanceActivity().run(_ctx(http))
    assert exc.value.kind == ErrorKind.NETWORK


def test_balance_business_failure() -> None:
    http = FakeHttp({"ret": "-1", "msg": "系统繁忙"})
    with pytest.raises(ActivityError) as exc:
        DjcBalanceActivity().run(_ctx(http))
    assert exc.value.kind == ErrorKind.SERVER
