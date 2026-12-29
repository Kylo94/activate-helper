"""心悦战场本地组队服务层测试：状态识别、队友筛选、双方登录态检测与绑定。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import app.ui.escort_team_service as svc
from app import escort_team
from app.activities.base import ActivityContext
from app.config import Settings
from app.models import GameAccount
from app.services.role_binding import DnfRole
from app.session_verify import STATUS_INVALID, STATUS_OK, SessionCheckResult


class FakeHttp:
    def __init__(self, responses: dict[int, Any]) -> None:
        self._responses = responses
        self.calls: list[int] = []

    def post_json(
        self,
        url: str,
        *,
        json: dict[str, Any],
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        flow = int(json["flow_id"])
        self.calls.append(flow)
        value = self._responses.get(flow, {"ret": 0, "msg": "", "data": '{"ret":0}'})
        if isinstance(value, list):
            return value.pop(0) if len(value) > 1 else value[0]
        return value

    def close(self) -> None:
        pass


def _ok(**extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"ret": 0}
    data.update(extra)
    return {"ret": 0, "msg": "", "data": json.dumps(data)}


def _no_team() -> dict[str, Any]:
    return {"ret": 50003, "msg": "网络繁忙", "data": ""}


def _role() -> DnfRole:
    return DnfRole(
        role_id="12345",
        role_name="Kylo",
        service_id="1",
        service_name="东北一区",
        area_id="1",
        area_name="东北",
    )


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """隔离的虚构账号/凭证/HTTP 环境，不碰真实数据库与网络。"""
    cache = tmp_path / "escort_team_cache.json"
    monkeypatch.setattr(escort_team, "cache_path", lambda: cache)
    monkeypatch.setattr(escort_team.time, "sleep", lambda _: None)

    creds: dict[int, dict[str, str]] = {
        1: {"xy_openid": "oid1", "xy_token": "tok1"},
        2: {"xy_openid": "oid2", "xy_token": "tok2"},
        3: {},  # 心悦票据缺失
    }
    urls: dict[int, FakeHttp] = {
        1: FakeHttp({}),
        2: FakeHttp({}),
        3: FakeHttp({}),
    }
    readiness: dict[int, tuple[bool, str]] = {
        1: (True, ""),
        2: (True, ""),
        3: (False, "心悦票据未配置，请先完成心悦扫码登录"),
    }
    accounts = {
        i: GameAccount(id=i, name=f"账号{i}", uin=f"o{i}", platform="qq")
        for i in (1, 2, 3)
    }

    def fake_context(account_id: int, settings: Settings) -> ActivityContext:
        return ActivityContext(
            account=accounts[account_id],
            uin=f"o{account_id}",
            skey="skey",
            openid="qc-openid",
            access_token="qc-token",
            credentials=dict(creds[account_id]),
            http=urls[account_id],  # type: ignore[arg-type]
        )

    monkeypatch.setattr(svc, "_escort_context", fake_context)
    monkeypatch.setattr(svc, "_resolve_role", lambda ctx: _role())
    monkeypatch.setattr(svc, "_readiness", lambda aid, st: readiness[aid])
    monkeypatch.setattr(svc, "list_credentials", lambda aid, st: dict(creds[aid]))
    monkeypatch.setattr(svc, "get_account", lambda aid: accounts.get(aid))
    monkeypatch.setattr(svc, "list_accounts", lambda: list(accounts.values()))
    monkeypatch.setattr(
        svc, "set_credential",
        lambda aid, key, value, st: creds[aid].__setitem__(key, value),
    )
    monkeypatch.setattr(
        svc, "clear_credential",
        lambda aid, key: creds[aid].pop(key, None),
    )
    return {
        "creds": creds,
        "http": urls,
        "readiness": readiness,
        "accounts": accounts,
        "cache": cache,
        "settings": Settings(_env_file=None),  # type: ignore[call-arg]
    }


def test_query_team_status_in_and_out(env: dict[str, Any]) -> None:
    settings = env["settings"]
    env["http"][1]._responses[131104] = _ok(code="DNF123")
    assert svc.query_escort_team_status(1, settings) == svc.EscortTeamStatus(
        True, "DNF123", "已加入队伍 DNF123"
    )

    env["http"][1]._responses[131104] = _no_team()
    assert svc.query_escort_team_status(1, settings) == svc.EscortTeamStatus(
        False, "", "未加入队伍"
    )

    assert svc.query_escort_team_status(3, settings).in_team is False
    assert "心悦票据" in svc.query_escort_team_status(3, settings).detail


def test_candidates_filter_login_tickets_and_team(env: dict[str, Any]) -> None:
    settings = env["settings"]
    env["http"][2]._responses[131104] = _no_team()
    candidates = svc.escort_partner_candidates(1, settings)
    assert len(candidates) == 2
    by_id = {c.account_id: c for c in candidates}
    assert by_id[2].ready is True
    assert by_id[3].ready is False and "心悦票据" in by_id[3].reason

    # 队长无队伍、队友已在其他队伍时排除，文案用「已有队伍」
    env["http"][2]._responses[131104] = _ok(code="DNFOTHER")
    by_id = {c.account_id: c for c in svc.escort_partner_candidates(1, settings)}
    assert by_id[2].ready is False and "已有队伍 DNFOTHER" in by_id[2].reason
    assert by_id[2].same_team is False

    # 登录态失效时排除
    env["readiness"][2] = (False, "QQ 主态登录态已失效，请重新扫码")
    by_id = {c.account_id: c for c in svc.escort_partner_candidates(1, settings)}
    assert by_id[2].ready is False and "登录态已失效" in by_id[2].reason


def test_candidates_same_team_as_leader_uses_joined_wording(
    env: dict[str, Any]
) -> None:
    settings = env["settings"]
    env["http"][1]._responses[131104] = _ok(code="DNFLEADER")
    env["http"][2]._responses[131104] = _ok(code="DNFLEADER")
    by_id = {c.account_id: c for c in svc.escort_partner_candidates(1, settings)}
    assert by_id[2].ready is False
    assert by_id[2].same_team is True
    assert "已加入队伍 DNFLEADER" in by_id[2].reason
    assert "已有队伍" not in by_id[2].reason

    # 与队长队伍不同时仍用「已有队伍」并提示不一致
    env["http"][2]._responses[131104] = _ok(code="DNFOTHER")
    by_id = {c.account_id: c for c in svc.escort_partner_candidates(1, settings)}
    assert by_id[2].same_team is False
    assert "已有队伍 DNFOTHER" in by_id[2].reason
    assert "与当前队长队伍不同" in by_id[2].reason


def test_bind_local_team_creates_and_joins_by_cache(env: dict[str, Any]) -> None:
    settings = env["settings"]
    env["http"][1]._responses[131104] = [
        _no_team(),  # 绑定前查无队伍
        _ok(code="DNFLEADER"),  # 建队后查新 ID
    ]
    env["http"][2]._responses.update(
        {
            131104: _no_team(),
            131114: _ok(teamInfo={"teamCode": "DNFLEADER"}),
            131113: _ok(teamInfo={"teamCode": "DNFLEADER"}),
        }
    )

    team_code = svc.bind_local_escort_team(1, 2, settings)
    assert team_code == "DNFLEADER"
    assert 131103 in env["http"][1].calls
    assert 131114 in env["http"][2].calls and 131113 in env["http"][2].calls
    assert escort_team.read_team_cache(1) == "DNFLEADER"
    assert env["creds"][1]["xy_team_mode"] == "local_leader"
    assert env["creds"][1]["xy_team_partner"] == "2"
    assert env["creds"][2]["xy_team_mode"] == "local_member"
    assert env["creds"][2]["xy_team_partner"] == "1"
    assert "xy_team_code" not in env["creds"][1]
    assert "xy_team_code" not in env["creds"][2]


def test_bind_local_team_with_manual_code_override(env: dict[str, Any]) -> None:
    """队长已在手机端建队：手填队伍 ID 写缓存，不再重复建队。"""
    settings = env["settings"]
    env["http"][1]._responses[131104] = _no_team()
    env["http"][1]._responses[131114] = _ok(teamInfo={"teamCode": "DNFMOBILE"})
    env["http"][2]._responses.update(
        {
            131104: _no_team(),
            131114: _ok(teamInfo={"teamCode": "DNFMOBILE"}),
            131113: _ok(teamInfo={"teamCode": "DNFMOBILE"}),
        }
    )

    team_code = svc.bind_local_escort_team(
        1, 2, settings, team_code_override="DNFMOBILE"
    )
    assert team_code == "DNFMOBILE"
    assert 131103 not in env["http"][1].calls
    assert escort_team.read_team_cache(1) == "DNFMOBILE"
    assert 131113 in env["http"][2].calls


def test_load_dialog_state_deduplicates_probes_and_reports_progress(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """弹窗加载只对每个账号做一轮登录态与队伍状态探测，并回传阶段文案。"""
    settings = env["settings"]
    env["http"][1]._responses[131104] = _no_team()
    env["http"][2]._responses[131104] = _no_team()

    readiness_calls: list[int] = []
    context_calls: list[int] = []
    orig_readiness = svc._readiness
    orig_context = svc._escort_context

    def counting_readiness(aid: int, st: Settings) -> tuple[bool, str]:
        readiness_calls.append(aid)
        return orig_readiness(aid, st)

    def counting_context(aid: int, st: Settings) -> ActivityContext:
        context_calls.append(aid)
        return orig_context(aid, st)

    monkeypatch.setattr(svc, "_readiness", counting_readiness)
    monkeypatch.setattr(svc, "_escort_context", counting_context)
    progress: list[str] = []

    status, candidates = svc.load_escort_dialog_state(
        1, settings, on_progress=progress.append
    )

    assert status.in_team is False
    assert len(candidates) == 2
    assert sorted(readiness_calls) == [1, 2, 3]
    assert sorted(context_calls) == [1, 2]
    assert any("当前账号" in msg for msg in progress)
    assert any("本地其他账号" in msg for msg in progress)


def test_bind_local_team_reports_progress(env: dict[str, Any]) -> None:
    settings = env["settings"]
    env["http"][1]._responses[131104] = [
        _no_team(),
        _ok(code="DNFLEADER"),
    ]
    env["http"][2]._responses.update(
        {
            131104: _no_team(),
            131114: _ok(teamInfo={"teamCode": "DNFLEADER"}),
            131113: _ok(teamInfo={"teamCode": "DNFLEADER"}),
        }
    )
    progress: list[str] = []

    team_code = svc.bind_local_escort_team(1, 2, settings, on_progress=progress.append)

    assert team_code == "DNFLEADER"
    assert any("登录态" in msg for msg in progress)
    assert any("角色" in msg for msg in progress)
    assert any("队伍" in msg for msg in progress)
    assert any("保存" in msg for msg in progress)


def test_bind_local_team_rejects_invalid_login_without_writes(
    env: dict[str, Any],
) -> None:
    settings = env["settings"]
    env["readiness"][2] = (False, "QQ 主态登录态已失效，请重新扫码")
    with pytest.raises(svc.EscortTeamBindError, match="登录态已失效"):
        svc.bind_local_escort_team(1, 2, settings)
    assert 131103 not in env["http"][1].calls
    assert not env["cache"].exists()
    assert "xy_team_mode" not in env["creds"][1]


def test_readiness_requires_qc_and_tickets_but_not_skey(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """心悦战场只依赖心悦票据与道聚城 QC，QQ 主态 skey 失效不拦截。"""
    creds = {"xy_openid": "oid", "xy_token": "tok"}
    monkeypatch.setattr(svc, "list_credentials", lambda aid, st: dict(creds))
    monkeypatch.setattr(
        svc,
        "check_account_session",
        lambda **_: SessionCheckResult(
            qc_status=STATUS_OK, qc_detail="有效",
            skey_status=STATUS_INVALID, skey_detail="失效",
        ),
    )
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert svc._readiness(1, settings) == (True, "")

    monkeypatch.setattr(
        svc,
        "check_account_session",
        lambda **_: SessionCheckResult(
            qc_status=STATUS_INVALID, qc_detail="失效",
            skey_status=STATUS_OK, skey_detail="有效",
        ),
    )
    ok, reason = svc._readiness(1, settings)
    assert ok is False and "道聚城" in reason

    creds.clear()
    ok, reason = svc._readiness(1, settings)
    assert ok is False and "心悦票据" in reason


class _FlowHttp:
    """按 flow_id 返回 WPE 响应的 HTTP 替身，供配置化心悦战场整链测试。"""

    def __init__(self, responses: dict[int, dict[str, Any]]) -> None:
        self.responses = responses
        self.flows: list[int] = []

    def post_json(
        self,
        url: str,
        *,
        json: dict[str, Any],
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        flow = int(json.get("flow_id") or 0)
        self.flows.append(flow)
        value = self.responses.get(flow)
        if isinstance(value, list):
            return value.pop(0) if len(value) > 1 else value[0]
        if value is not None:
            return value
        return {"ret": 0, "msg": "", "data": '{"ret":0,"remain":0}'}

    def close(self) -> None:
        pass


def test_configured_xinyue_escort_no_team_reports_hint_not_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未组队时 my_team 返回 ret=50003 / data=""，应给出可读提示且不报脚本错误。"""
    import json as _json
    from types import SimpleNamespace

    from app.activities import configured_http
    from app.activities.configured_http import ConfiguredHttpActivity

    config = _json.loads(
        Path("src/app/activities/definitions/xinyue_escort.json").read_text(
            encoding="utf-8"
        )
    )
    no_team_inner = _json.dumps({"ret": 40006, "msg": "请先组队再来参与"}, ensure_ascii=False)
    no_team_op = {"ret": 0, "msg": "", "data": no_team_inner}
    http = _FlowHttp(
        {
            131104: {"ret": 50003, "msg": "网络繁忙，请稍后再试", "data": ""},
            131323: no_team_op,
            131322: no_team_op,
            131305: no_team_op,
            131432: no_team_op,
            131051: {"ret": 0, "msg": "", "data": _json.dumps({"ret": 0, "remain": 0})},
        }
    )

    class FakeRole:
        role_id = "R1"
        role_name = "测试角色"
        service_id = "9"
        service_name = "东北一区"
        area_id = "1"
        area_name = "东北"
        md5str = ""
        checkparam = ""
        force_id = ""

    fake_service = SimpleNamespace(resolve_role=lambda: FakeRole())
    monkeypatch.setattr(configured_http, "RoleBindingService", lambda *a, **k: fake_service)

    ctx = SimpleNamespace(
        account=SimpleNamespace(id=2, name="老康"),
        uin="o1223003303",
        skey="",
        djc_skey="",
        openid="openid",
        access_token="token",
        cookies="",
        credentials={"xy_openid": "oid", "xy_token": "tok"},
        device_id="dev",
        http=http,
        platform="qq",
        timezone="Asia/Shanghai",
        on_step=None,
    )
    activity = ConfiguredHttpActivity()
    activity.config = config
    result = activity.run(ctx)  # type: ignore[arg-type]

    assert result.success is True
    # 未组队且没有领到任何奖励：结果应判为「跳过」而不是「成功」
    assert result.skipped is True
    details = "；".join(result.details)
    assert "JSONDecodeError" not in details
    assert "当前未组队" in details
    assert "设置 → 心悦战场设置" in details
    # 未组队的「请先组队」不能被误报成「今日已完成/次数已用完」
    assert "请先组队再来参与" in details
    assert "高级运镖今日已完成" not in details
    assert "中级运镖今日已完成" not in details
    assert "初级运镖今日已完成" not in details


def test_join_escort_team_by_id_saves_manual_config(env: dict[str, Any]) -> None:
    settings = env["settings"]
    env["http"][1]._responses.update(
        {
            131104: [_no_team(), _ok(code="DNFJOIN")],
            131114: _ok(teamInfo={"teamCode": "DNFJOIN"}),
            131113: _ok(teamInfo={"teamCode": "DNFJOIN"}),
        }
    )
    code = svc.join_escort_team(1, " DNFJOIN ", settings)
    assert code == "DNFJOIN"
    assert env["creds"][1]["xy_team_mode"] == "manual"
    assert env["creds"][1]["xy_team_code"] == "DNFJOIN"
    assert "xy_team_partner" not in env["creds"][1]


def test_join_escort_team_reports_full_team(env: dict[str, Any]) -> None:
    settings = env["settings"]
    env["http"][1]._responses.update(
        {
            131104: _no_team(),
            131114: _ok(teamInfo={"teamCode": "DNFJOIN"}),
            131113: {"ret": 0, "msg": "", "data": json.dumps({"ret": 1, "msg": "队伍已满"})},
        }
    )
    with pytest.raises(svc.EscortTeamActionError, match="队伍已满"):
        svc.join_escort_team(1, "DNFJOIN", settings)
    assert "xy_team_mode" not in env["creds"][1]


def test_create_escort_team_returns_new_id_and_clears_fixed_code(
    env: dict[str, Any],
) -> None:
    settings = env["settings"]
    env["http"][1]._responses[131104] = [_no_team(), _ok(code="DNFCREATE")]
    result = svc.create_escort_team(1, settings)
    assert result.created is True
    assert result.team_code == "DNFCREATE"
    assert 131103 in env["http"][1].calls
    assert env["creds"][1]["xy_team_mode"] == "manual"
    assert "xy_team_code" not in env["creds"][1]


def test_create_escort_team_returns_existing_without_overwriting_config(
    env: dict[str, Any],
) -> None:
    settings = env["settings"]
    env["http"][1]._responses[131104] = _ok(code="DNFEXIST")
    result = svc.create_escort_team(1, settings)
    assert result.created is False
    assert result.team_code == "DNFEXIST"
    assert 131103 not in env["http"][1].calls
    assert "xy_team_mode" not in env["creds"][1]
