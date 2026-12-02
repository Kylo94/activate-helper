"""角色绑定服务测试：响应解析与无绑定配置时的短路行为。"""

import json

from app.activities.base import ActivityContext
from app.models import GameAccount
from app.services.role_binding import RoleBindingService, _parse_role_response


def test_parse_role_response_json() -> None:
    data = _parse_role_response('{"checkparam":"cp","md5str":"md5","data":"1 a 2 3"}')
    assert data["checkparam"] == "cp"
    assert data["md5str"] == "md5"


def test_parse_role_response_js_object() -> None:
    text = "var query_role_result={retCode:0,checkparam:'cp',md5str:'md5',data:'1 a 2 3'};"
    data = _parse_role_response(text)
    assert data["retCode"] == "0"
    assert data["checkparam"] == "cp"
    assert json.dumps(data, ensure_ascii=False)


def test_ensure_bound_without_bind_template() -> None:
    ctx = ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o10001"),
        uin="o10001",
        skey="skey",
        openid="openid",
        access_token="token",
    )

    class FakeClient:
        def bind_config(self) -> None:
            return None

    details: list[str] = []
    result = RoleBindingService(ctx, FakeClient()).ensure_bound(details)  # type: ignore[arg-type]
    assert result is False
    assert details == []
