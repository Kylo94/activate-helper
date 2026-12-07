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


def test_parse_role_response_jsonp() -> None:
    text = "jQuery171004811813596127945_{ts}({checkparam:'cp',md5str:'md5',data:'1 a 2 3'});"
    data = _parse_role_response(text)
    assert data["checkparam"] == "cp"
    assert data["md5str"] == "md5"


def test_ensure_bound_without_bind_template(monkeypatch) -> None:
    """活动页无绑定模板时仍查询道聚城角色，查不到则跳过并给出诊断。"""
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

    monkeypatch.setattr(RoleBindingService, "resolve_role", lambda self, details=None: None)
    details: list[str] = []
    result = RoleBindingService(ctx, FakeClient()).ensure_bound(details)  # type: ignore[arg-type]
    assert result is False
    assert any("未提供绑定模板" in d for d in details)
    assert any("未绑定 DNF 角色" in d for d in details)


def test_ensure_bound_without_template_but_role_exists(monkeypatch) -> None:
    """活动页无绑定模板但道聚城已绑定角色时，放行活动。"""
    from app.services.role_binding import DnfRole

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

    role = DnfRole(
        role_id="123", role_name="测试角色", service_id="1", service_name="广东一区",
        area_id="1", area_name="广东",
    )
    monkeypatch.setattr(RoleBindingService, "resolve_role", lambda self, details=None: role)
    details: list[str] = []
    result = RoleBindingService(ctx, FakeClient()).ensure_bound(details)  # type: ignore[arg-type]
    assert result is True
    assert any("已绑定角色" in d for d in details)
