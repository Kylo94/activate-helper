"""心悦战场本地组队：队伍缓存与官方 WPE 队伍接口。

本地固定队不依赖任何第三方匹配服务：两个账号各自使用自己的心悦票据与
道聚城绑定角色调用官方 WPE flow，通过「队伍缓存」交接远程 teamCode——
队长建队/复用队伍后把 teamCode 按队长账号 ID 写入本地缓存，队友按
``xy_team_partner`` 找到队长并读取同一份缓存，再用该 ID 加入队伍。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.activities.xinyue_wpe_common import (
    WPE_ACT_ID,
    WPE_BIZ_ID,
    WPE_URL,
    parse_wpe_data,
    post_wpe,
)
from app.http.tencent import qq_plain
from app.paths import user_data_dir
from app.services.role_binding import DnfRole

MODE_OFF = "off"
MODE_LOCAL_LEADER = "local_leader"
MODE_LOCAL_MEMBER = "local_member"
MODE_MANUAL = "manual"
VALID_MODES = frozenset({MODE_OFF, MODE_LOCAL_LEADER, MODE_LOCAL_MEMBER, MODE_MANUAL})

KEY_MODE = "xy_team_mode"
KEY_PARTNER = "xy_team_partner"
KEY_TEAM_CODE = "xy_team_code"

FLOW_MY_TEAM_ID = 131104
FLOW_TEAM_INFO = 131111
FLOW_TEAM_BY_ID = 131114
FLOW_JOIN_TEAM = 131113
FLOW_CREATE_TEAM = 131103
SLOW_FLOWS = frozenset({FLOW_MY_TEAM_ID, FLOW_TEAM_BY_ID})

CACHE_FILENAME = "escort_team_cache.json"


def _b64(text: str) -> str:
    import base64

    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def cache_path() -> Path:
    """本地队伍缓存文件：与数据库同目录，跟着用户数据走。"""
    return user_data_dir() / CACHE_FILENAME


def _load_cache() -> dict[str, dict[str, str]]:
    path = cache_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        str(k): v
        for k, v in raw.items()
        if isinstance(v, dict) and str(v.get("team_code") or "").strip()
    }


def _save_cache(cache: dict[str, dict[str, str]]) -> None:
    path = cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_team_cache(leader_account_id: int) -> str:
    """读取队长账号保存的队伍 ID（本地队伍缓存）。"""
    entry = _load_cache().get(str(leader_account_id)) or {}
    return str(entry.get("team_code") or "").strip()


def write_team_cache(
    leader_account_id: int, team_code: str, *, member_account_id: int | None = None
) -> None:
    """把队长建好的队伍 ID 写入队伍缓存；同时记录队友账号便于识别。"""
    team_code = team_code.strip()
    if not team_code:
        return
    cache = _load_cache()
    entry = cache.get(str(leader_account_id)) or {}
    entry["team_code"] = team_code
    if member_account_id is not None:
        entry["member_id"] = str(member_account_id)
    cache[str(leader_account_id)] = entry
    _save_cache(cache)


def clear_team_cache(leader_account_id: int) -> None:
    """清除某队长的队伍缓存。"""
    cache = _load_cache()
    if cache.pop(str(leader_account_id), None) is not None:
        _save_cache(cache)




def build_role_dict(role: DnfRole, uin: str) -> dict[str, Any]:
    """构造 WPE 请求里的 role 结构（账号比较统一去字母前缀与前导 0）。"""
    return {
        # 与心悦战场绑定角色 / xinyue_wpe 统一用去前导 0 的纯 QQ 号
        "game_open_id": qq_plain(uin),
        "game_app_id": "",
        "area_id": int(role.service_id or 0),
        "plat_id": 2,
        "partition_id": int(role.service_id or 0),
        "partition_name": _b64(role.service_name),
        "role_id": role.role_id,
        "role_name": _b64(role.role_name),
        "device": "pc",
        "flag": 0,
    }


class EscortTeamClient:
    """用单个账号自己的登录态执行官方 WPE 队伍查询/建队/加入。"""

    def __init__(self, ctx: ActivityContext, role: DnfRole) -> None:
        self.ctx = ctx
        self.role = role
        self.role_dict = build_role_dict(role, ctx.uin)
        self.openid = ctx.credentials.get("xy_openid", "").strip()
        self.token = ctx.credentials.get("xy_token", "").strip()

    def _wpe(
        self,
        flow_id: int,
        label: str,
        *,
        extra: dict[str, Any] | None = None,
        check_business: bool = True,
    ) -> dict[str, Any]:
        if flow_id in SLOW_FLOWS:
            time.sleep(2)
        data: dict[str, Any] = {
            "pNum": 1,
            "ceiba_plat_id": "ios",
            "user_attach": json.dumps(
                {"nickName": quote(self.role.role_name)}, ensure_ascii=False
            ),
            "cExtData": {},
        }
        if extra:
            data.update(extra)
        payload = {
            "biz_id": WPE_BIZ_ID,
            "act_id": WPE_ACT_ID,
            "flow_id": flow_id,
            "role": self.role_dict,
            "data": json.dumps(data, ensure_ascii=False),
        }
        res = post_wpe(
            self.ctx.http, WPE_URL, payload, openid=self.openid, token=self.token
        )
        outer_msg = str(res.get("msg", ""))
        if str(res.get("ret", "-1")) != "0":
            raise ActivityError(f"{label}失败: {outer_msg}", kind=ErrorKind.SERVER)
        inner = parse_wpe_data(res.get("data"))
        if "正在维护" in outer_msg or "正在维护" in str(inner.get("msg") or ""):
            raise ActivityError(
                f"{label}失败: {outer_msg or inner.get('msg')}",
                kind=ErrorKind.SERVER,
            )
        if not check_business:
            return res
        inner_ret = inner.get("ret")
        if inner_ret is not None and str(inner_ret) != "0":
            text = str(inner.get("msg") or outer_msg or f"ret={inner_ret}")
            raise ActivityError(f"{label}失败: {text}", kind=ErrorKind.SERVER)
        return res

    def my_team_id(self) -> str:
        """查询自己当前所在队伍 ID；无队伍返回空串。"""
        try:
            res = self._wpe(FLOW_MY_TEAM_ID, "查询我的队伍ID", check_business=False)
            return str(parse_wpe_data(res.get("data")).get("code") or "").strip()
        except ActivityError:
            return ""

    def query_team_by_id(self, team_code: str) -> str:
        """验证队伍 ID 仍有效，返回远端 teamCode；失效返回空串。"""
        code, _ = self.query_team_or_error(team_code)
        return code

    def query_team_or_error(self, team_code: str) -> tuple[str, str]:
        """校验队伍 ID，返回 (teamCode, 失败原因)；失效时 teamCode 为空。"""
        try:
            res = self._wpe(
                FLOW_TEAM_BY_ID, "查询目标队伍", extra={"teamCode": team_code}
            )
        except ActivityError as exc:
            return "", str(exc)
        data = parse_wpe_data(res.get("data"))
        team = data.get("teamInfo") or {}
        code = str(team.get("teamCode") or "").strip()
        if not code:
            return "", str(data.get("msg") or "").strip() or "队伍不存在或已解散"
        return code, ""

    def join_team(self, team_code: str) -> bool:
        """用本账号登录态加入指定队伍。"""
        ok, _ = self.try_join_team(team_code)
        return ok

    def try_join_team(self, team_code: str) -> tuple[bool, str]:
        """尝试加入队伍，返回 (是否成功, 失败原因)。"""
        try:
            res = self._wpe(
                FLOW_JOIN_TEAM, "加入队伍", extra={"invitationCode": team_code}
            )
        except ActivityError as exc:
            return False, str(exc)
        data = parse_wpe_data(res.get("data"))
        if data.get("teamInfo"):
            return True, ""
        return False, str(data.get("msg") or "").strip() or "加入队伍失败（可能队伍已满或已解散）"

    def create_team(self, team_name: str = "DNF") -> None:
        """用本账号绑定角色名创建队伍。"""
        self._wpe(FLOW_CREATE_TEAM, "创建队伍", extra={"team_name": team_name})
