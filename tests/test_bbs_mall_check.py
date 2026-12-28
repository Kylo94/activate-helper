"""论坛签到联动积分商城检测：到期与可兑换两种状态。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.activities.registry import get_activity
from app.models import GameAccount

_HOME = '<html><a href="?formhash=abc123">积分</a></html>'
_SIGNIN_DONE = '<div class="messagetext"><p>plugin_jryq 您今日已签到</p></div>'

_MALL_EXPIRED = """
<div class="at_tp"><a href="thread-1468017-1-1.html">黑钻30天</a></div>
<a href="thread-1468017-1-1.html" target="_blank" class="subm">已结束</a>
"""
_MALL_ACTIVE = """
<div class="at_tp"><a href="thread-999999-1-1.html">+10增幅券</a></div>
<a href="thread-999999-1-1.html" target="_blank" class="subm">立即兑换</a>
"""


class FakeHttp:
    def __init__(self, mall_html: str) -> None:
        self.mall_html = mall_html
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get_text(self, url: str, **kwargs: Any) -> str:
        self.calls.append((url, kwargs))
        if url.endswith("home.php"):
            return _HOME
        return self.mall_html

    def get_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append((url, kwargs))
        return {"ret": 0}

    def post_form(self, url: str, data: dict[str, str], **kwargs: Any) -> dict[str, Any]:
        self.calls.append((url, {"data": data, **kwargs}))
        return {"ret": 0}

    def post_form_text(self, url: str, data: dict[str, str], **kwargs: Any) -> str:
        self.calls.append((url, {"data": data, **kwargs}))
        return _SIGNIN_DONE

    def close(self) -> None:
        pass


def _run(mall_html: str) -> tuple[Any, FakeHttp]:
    fake = FakeHttp(mall_html)
    ctx = SimpleNamespace(  # type: ignore[arg-type]
        account=GameAccount(id=1, name="测试", uin="o1", platform="qq"),
        uin="o1",
        skey="skey",
        djc_skey="",
        openid="",
        access_token="",
        cookies="",
        credentials={"bbs_cookie": "bbs_auth=1"},
        device_id="device",
        http=fake,
        platform="qq",
        timezone="Asia/Shanghai",
    )
    return get_activity("dnf_bbs_signin").run(ctx), fake  # type: ignore[arg-type]


def test_mall_expired_is_reported() -> None:
    result, fake = _run(_MALL_EXPIRED)
    assert result.success, result.message
    details = "\n".join(result.details)  # type: ignore[union-attr,arg-type]
    assert "积分商城状态：已结束" in details
    assert "黑钻30天" in details
    urls = [url for url, _ in fake.calls]
    assert any("plugin.php" in url for url in urls)
    assert any(
        kwargs.get("params", {}).get("id") == "auction" for _, kwargs in fake.calls
    )


def test_mall_active_item_is_reported() -> None:
    result, _ = _run(_MALL_ACTIVE)
    assert result.success, result.message
    details = "\n".join(result.details)  # type: ignore[union-attr,arg-type]
    assert "有可兑换商品" in details
    assert "+10增幅券" in details
    assert "全部到期" not in details
