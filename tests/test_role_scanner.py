"""自选大区 / 默认角色 / ACI 全服扫描测试（纯本地，不触网）。"""

from __future__ import annotations

from typing import Any

import pytest

from app.accounts import clear_default_role, get_default_role, save_default_role
from app.config import Settings
from app.db import Base, create_session, get_engine, init_db
from app.models import GameAccount
from app.services import role_scanner, server_regions
from app.services.role_binding import RoleBindingService
from app.services.role_scanner import build_aci_role_request, parse_aci_roles_response

SERVER_JS = """
var DNFServerSelect = {};
DNFServerSelect.STD_DATA = [
  {t:'西南', v:'1', opt_data_array:[
    {t:'四川一区', v:'11', display:'1', status:'1'},
    {t:'四川二区', v:'12', display:'0', status:'1'}
  ]},
  {t:'华北', v:'2', opt_data_array:[
    {t:'北京一区', v:'21', display:'1', status:'1'}
  ]}
];
"""


def test_parse_server_select_js() -> None:
    regions = server_regions.parse_server_select_js(SERVER_JS)
    assert [(g.id, g.name) for g in regions] == [("1", "西南"), ("2", "华北")]
    assert [(s.id, s.name) for s in regions[0].servers] == [("11", "四川一区")]
    assert len(server_regions.all_servers(regions)) == 2


def test_parse_aci_roles_response_with_leading_count() -> None:
    raw = (
        "cb123({retCode:0,msg:'ok',data:'result=0&msg="
        "2%7C10001%20%E5%8B%87%E5%A3%AB%201252%20100"
        "%7C10002%20%E9%AD%94%E6%B3%95%E5%B8%88%201255%2099',"
        "checkparam:'CP',md5str:'MD5'})"
    )
    ok, roles, message, checkparam, md5str = parse_aci_roles_response(
        raw,
        area_id="1",
        area_name="西南",
        service_id="11",
        service_name="四川一区",
    )
    assert ok
    assert "2 个角色" in message
    assert checkparam == "CP" and md5str == "MD5"
    assert [(r.role_id, r.role_name, r.role_job) for r in roles] == [
        ("10001", "勇士", "1252"),
        ("10002", "魔法师", "1255"),
    ]
    assert roles[0].service_id == "11" and roles[0].area_name == "西南"


def test_parse_aci_roles_response_login_invalid() -> None:
    ok, roles, message, _, _ = parse_aci_roles_response(
        "cb({retCode:-1019,msg:'未登录'})",
        area_id="1",
        area_name="西南",
        service_id="11",
        service_name="四川一区",
    )
    assert not ok and not roles
    assert "登录态已过期" in message


def test_build_aci_role_request_qc_mode() -> None:
    url, headers = build_aci_role_request(
        area_id="1",
        area_name="西南",
        service_id="11",
        service_name="四川一区",
        uin="",
        skey="",
        openid="OPENID",
        access_token="TOKEN",
    )
    assert "sAMSTrusteeship=1" in url
    # QC 托管必须使用发放票据的道聚城 appid（1101958653）；实测官网 101491592 会报未登录
    assert "sAMSSourceAppId=1101958653" in url
    assert "appid=1101958653" in headers["Cookie"]
    assert "Referer" in headers


def test_build_aci_role_request_skey_mode() -> None:
    url, headers = build_aci_role_request(
        area_id="1",
        area_name="西南",
        service_id="11",
        service_name="四川一区",
        uin="o10001",
        skey="@skey",
        openid="",
        access_token="",
    )
    assert "sAMSTrusteeship" not in url
    assert "skey=@skey" in headers["Cookie"]


@pytest.fixture
def settings(tmp_path: Any) -> Settings:
    return Settings(
        _env_file=None,
        secret_key="test-secret",
        database_url=f"sqlite:///{tmp_path / 'roles.db'}",
    )


def test_default_role_roundtrip(settings: Settings) -> None:
    init_db(settings.database_url)
    Base.metadata.create_all(get_engine())
    with create_session() as db:
        account = GameAccount(name="大号", uin="o10001")
        db.add(account)
        db.commit()
        aid = account.id
    assert get_default_role(aid) is None
    role = {
        "role_id": "10001",
        "role_name": "勇士",
        "service_id": "11",
        "service_name": "四川一区",
        "area_id": "1",
        "area_name": "西南",
        "role_job": "1252",
        "role_level": "",
        "checkparam": "CP",
        "md5str": "MD5",
    }
    save_default_role(aid, role)
    assert get_default_role(aid) == {**{k: "" for k in role}, **role}
    clear_default_role(aid)
    assert get_default_role(aid) is None


def test_role_binding_prefers_default_role(settings: Settings) -> None:
    from app.activities.base import ActivityContext

    init_db(settings.database_url)
    Base.metadata.create_all(get_engine())
    with create_session() as db:
        account = GameAccount(name="大号", uin="o10001")
        db.add(account)
        db.commit()
        aid = account.id
    save_default_role(
        aid,
        {
            "role_id": "10001",
            "role_name": "勇士",
            "service_id": "11",
            "service_name": "四川一区",
            "area_id": "1",
            "area_name": "西南",
        },
    )
    with create_session() as db:
        account = db.get(GameAccount, aid)
        ctx = ActivityContext(account=account, uin="o10001", skey="")
        details: list[str] = []
        role = RoleBindingService(ctx).resolve_role(details)
    assert role is not None
    assert role.role_id == "10001" and role.service_name == "四川一区"
    assert any("账号默认角色" in item for item in details)


def test_scan_all_roles_aggregates_concurrent_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    regions = server_regions.parse_server_select_js(SERVER_JS)
    calls: list[str] = []

    def fake_query_one(
        group: server_regions.RegionGroup,
        server: server_regions.ServerItem,
        *_args: Any,
    ) -> tuple[bool, list[role_scanner.ScannedRole], str]:
        calls.append(server.id)
        if server.id == "11":
            return (
                True,
                [
                    role_scanner.ScannedRole(
                        role_id="10001",
                        role_name="勇士",
                        service_id=server.id,
                        service_name=server.name,
                        area_id=group.id,
                        area_name=group.name,
                    )
                ],
                "ok",
            )
        return True, [], "该大区下暂无 DNF 角色"

    monkeypatch.setattr(role_scanner, "_query_one", fake_query_one)
    roles, notes = role_scanner.scan_all_roles(
        uin="o10001",
        skey="@skey",
        openid="",
        access_token="",
        regions=regions,
        max_workers=6,
    )
    assert set(calls) == {"11", "21"}
    assert not notes
    assert len(roles) == 1 and roles[0].role_name == "勇士"
