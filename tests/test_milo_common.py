"""Milo 白模板公共层回归测试。

重点：bindQuery 的「已绑定」判定必须认真实角色信息，不能只看 jData 非空。
真实未绑定返回 ``{"iRet":"0","sMsg":"ok","bindarea":null}`` 恒非空，
旧实现据此误判登仙录已绑定、跳过 commit，领奖全报「先绑定大区」。
"""

from __future__ import annotations

from app.activities.milo_common import _bind_query_has_role, jdata


def _response(jd: dict) -> dict:
    return {"flowRet": {"iRet": "0"}, "modRet": {"ret": 0, "jData": jd}}


def test_unbound_real_shape_is_not_bound() -> None:
    """根因回归：真实未绑定 jData 带 iRet/sMsg 但 bindarea=null → 未绑定。"""
    resp = _response({"iRet": "0", "sMsg": "ok", "bindarea": None})
    assert jdata(resp)
    assert _bind_query_has_role(jdata(resp)) is False


def test_empty_jdata_is_not_bound() -> None:
    assert _bind_query_has_role({}) is False
    assert _bind_query_has_role(jdata(_response({}))) is False


def test_bindarea_dict_is_bound() -> None:
    """封面挑战/wegame 狂欢真实形态：bindarea 含 FroleId/Farea。"""
    assert _bind_query_has_role(
        {"iRet": "0", "sMsg": "ok", "bindarea": {"FroleId": "48100914", "Farea": "13"}}
    ) is True


def test_bindarea_empty_dict_is_not_bound() -> None:
    assert _bind_query_has_role({"bindarea": {}}) is False


def test_role_name_shapes_are_bound() -> None:
    """前端 applyRole 兼容的形态：顶层 / role / data 子对象里的 roleName。"""
    assert _bind_query_has_role({"areaName": "浙江一区", "roleName": "测试角色"}) is True
    assert _bind_query_has_role({"role": {"roleName": "测试角色"}}) is True
    assert _bind_query_has_role({"data": {"sRoleName": "测试角色"}}) is True
    assert _bind_query_has_role({"FroleName": "测试角色"}) is True


def test_status_only_fields_are_not_bound() -> None:
    """只有状态字段、没有角色信息 → 未绑定。"""
    assert _bind_query_has_role({"iRet": "0", "sMsg": "ok"}) is False
    assert _bind_query_has_role({"ret": 0}) is False
