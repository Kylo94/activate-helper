"""账号级 DNF 角色绑定：从道聚城绑定角色读取目标角色，自动绑定到 IDE 活动。"""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, replace
from typing import Any

from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.activities.ide import IdeClient
from app.activities.sign_errors import SIGNATURE_HINT, is_signature_error
from app.crypto import make_djc_sign_v2
from app.http.tencent import (
    DNF_QQ_CONNECT_APPID,
    app_version,
    build_aci_trusteeship_url,
    build_djc_headers,
    build_djc_role_list_url,
    build_game_role_list_url,
    build_headers,
    build_qc_headers,
    calc_g_tk,
    triple_quote,
)


@dataclass(frozen=True)
class DnfRole:
    role_id: str
    role_name: str
    service_id: str
    service_name: str
    area_id: str
    area_name: str
    force_id: str = ""
    checkparam: str = ""
    md5str: str = ""


def _parse_role_response(text: str) -> dict[str, Any]:
    """兼容 JSON / JSONP / `var xxx={field:'value'}` 三种返回格式。"""
    match = re.search(r"^[^(]+\((.*)\);?\s*$", text, re.DOTALL)
    payload = match.group(1) if match else text
    try:
        data = json.loads(payload)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    result: dict[str, Any] = {}
    for name in ("checkparam", "md5str", "data", "retCode"):
        field_match = re.search(rf"{name}\s*:\s*'((?:\\.|[^'])*)'", text)
        if field_match:
            result[name] = field_match.group(1).replace("\\'", "'").replace("\\\\", "\\")
            continue
        plain_match = re.search(rf"{name}\s*:\s*([^,}}]+)", text)
        if plain_match:
            result[name] = plain_match.group(1).strip()
    if not result:
        raise ActivityError("角色查询响应格式无法识别")
    return result


class RoleBindingService:
    """复用账号 QC 凭证与 skey，为 IDE 活动绑定 DNF 角色。"""

    def __init__(self, ctx: ActivityContext, client: IdeClient | None = None) -> None:
        self.ctx = ctx
        self.client = client
        self.device_id = ctx.device_id or "role-binding"

    def resolve_role(self, details: list[str] | None = None) -> DnfRole | None:
        # 自选大区/全服扫描保存的账号默认角色优先；未设置才回落道聚城绑定角色。
        account_id = getattr(self.ctx.account, "id", None)
        if account_id is not None:
            from app.accounts import get_default_role

            default_role = get_default_role(account_id)
            if default_role and default_role.get("role_id") and default_role.get("service_id"):
                if details is not None:
                    details.append(
                        f"使用账号默认角色：{default_role['service_name']}-{default_role['role_name']}"
                    )
                return DnfRole(
                    role_id=default_role["role_id"],
                    role_name=default_role["role_name"],
                    service_id=default_role["service_id"],
                    service_name=default_role["service_name"],
                    area_id=default_role["area_id"],
                    area_name=default_role["area_name"],
                    force_id=default_role["role_job"],
                    checkparam=default_role["checkparam"],
                    md5str=default_role["md5str"],
                )
        if not (self.ctx.openid and self.ctx.access_token):
            if details is not None:
                details.append("道聚城 QC 登录态缺失，无法查询绑定角色")
            return None
        # 新版 IGW 签名：毫秒时间戳；djcRequestId 用毫秒（与 app.sign.* 的微秒不同）
        now_ms = int(time.time() * 1000)
        request_id = f"{self.device_id}-{now_ms}-{random.randint(0, 999)}"
        p_tk = (
            str(calc_g_tk(self.ctx.djc_skey or self.ctx.skey))
            if (self.ctx.djc_skey or self.ctx.skey)
            else ""
        )
        sign = make_djc_sign_v2(self.ctx.openid, self.device_id, app_version(), now_ms)
        # 抓包第一条不带 _biz_code（返回全部业务），第二条才带 _biz_code=lol。
        # 这里不传 biz_code，拿到全部后在代码里筛选 dnf。
        url = build_djc_role_list_url(self.device_id, sign, request_id, p_tk)
        headers = build_djc_headers(self.ctx.openid, self.ctx.access_token, self.device_id)
        result = self.ctx.http.get_json(url, headers=headers)

        # 诊断：把响应摘要写入 details，方便定位是鉴权失败还是解析格式变化
        if details is not None:
            ret = result.get("ret", result.get("code", "?"))
            data = result.get("data")
            data_desc = (
                f"list[{len(data)}]"
                if isinstance(data, list)
                else type(data).__name__ if data is not None else "空"
            )
            msg = result.get("msg", "")
            details.append(f"道聚城角色查询: ret={ret} data={data_desc} msg={msg}")
            if is_signature_error(msg):
                details.append(SIGNATURE_HINT)

        # 兼容 data 直接是列表、或包在 data.jData 里的情况
        items = result.get("data")
        if not isinstance(items, list):
            jdata = result.get("jData") or result.get("data")
            if isinstance(jdata, dict):
                items = jdata.get("data") or jdata.get("roleList") or jdata.get("list")
        if not isinstance(items, list):
            return None
        for item in items:
            if not isinstance(item, dict) or item.get("sBizCode") != "dnf":
                continue
            info = item.get("sRoleInfo")
            if not isinstance(info, dict):
                continue
            return DnfRole(
                role_id=str(info.get("roleCode") or ""),
                role_name=str(info.get("roleName") or ""),
                service_id=str(info.get("serviceID") or ""),
                service_name=str(info.get("serviceName") or ""),
                area_id=str(info.get("areaID") or ""),
                area_name=str(info.get("areaName") or ""),
            )
        return None

    def _fetch_proof(self, role: DnfRole) -> DnfRole:
        if role.checkparam and role.md5str and role.force_id:
            return role
        callback = f"cb{int(time.time() * 1000)}"
        common = {
            "area_id": role.area_id,
            "area_name": role.area_name,
            "service_id": role.service_id,
            "service_name": role.service_name,
            "callback": callback,
        }
        # skey 优先；skey 失效时用 QC/AMS 托管通道（sAMSTrusteeship=1）查角，
        # 不再依赖 QQ 主态登录态。
        if self.ctx.uin and self.ctx.skey:
            url = build_game_role_list_url(**common)
            headers = build_headers(self.ctx.uin, self.ctx.skey, self.device_id)
        elif self.ctx.openid and self.ctx.access_token:
            url = build_aci_trusteeship_url(
                **common,
                openid=self.ctx.openid,
                access_token=self.ctx.access_token,
                source_appid=DNF_QQ_CONNECT_APPID,
            )
            headers = build_qc_headers(
                self.ctx.openid,
                self.ctx.access_token,
                self.device_id,
                appid=DNF_QQ_CONNECT_APPID,
            )
        else:
            raise ActivityError(
                "缺少 QQ 主态 skey 或 QC 互联登录态，无法查询角色校验信息",
                kind=ErrorKind.LOGIN_INVALID,
            )
        text = self.ctx.http.get_text(url, headers=headers)
        data = _parse_role_response(text)
        checkparam = str(data.get("checkparam") or "")
        md5str = str(data.get("md5str") or "")
        force_id = ""
        raw_roles = data.get("data")
        if isinstance(raw_roles, str):
            for part in raw_roles.split("|"):
                fields = part.strip().split(" ")
                if len(fields) >= 4 and fields[0] == role.role_id:
                    force_id = fields[2]
                    break
        if not (checkparam and md5str and force_id):
            raise ActivityError(
                "无法获取角色校验信息（checkparam/md5str/forceId）",
                details=[f"role={role.role_id}", f"area={role.service_id}"],
            )
        return replace(role, checkparam=checkparam, md5str=md5str, force_id=force_id)

    def resolve_role_with_proof(
        self, details: list[str] | None = None
    ) -> DnfRole | None:
        """解析道聚城角色并附带 AMS 托管校验串（checkparam/md5str/forceId）。

        Milo 白模板绑定弹层提交时使用的 ``ams_checkparam``/``ams_md5str``
        就来自这里；该链路只依赖 QQ 主态 skey 与道聚城 QC 凭证，纯 HTTP 可完成。
        """
        role = self.resolve_role(details)
        if role is None:
            return None
        return self._fetch_proof(role)

    def ensure_bound(self, details: list[str]) -> bool:
        """确保活动已绑定到道聚城角色；返回是否完成了绑定检查。"""
        if self.client is None:
            raise ActivityError("缺少 IDE 活动客户端，无法查询活动绑定模板")
        config = self.client.bind_config()
        if config is None:
            # 活动页 desc 没返回 bind_area 模板（活动页改版/模板下线）：
            # 仍查一次道聚城绑定角色，查到就放行活动，避免误判为「未绑定」。
            details.append("活动页未提供绑定模板，按道聚城绑定角色继续")
            role = self.resolve_role(details)
            if role is None:
                details.append("道聚城未绑定 DNF 角色，跳过活动角色绑定")
                return False
            details.append(f"道聚城已绑定角色（活动页无需绑定）：{role.service_name}-{role.role_name}")
            return True

        role = self.resolve_role(details)
        if role is None:
            details.append("道聚城未绑定 DNF 角色，跳过活动角色绑定")
            return False

        query = self.client.op(config["query_flow"], "查询活动绑定角色")
        bound = query.get("jData", {}).get("bindarea")
        if isinstance(bound, dict):
            if (
                str(bound.get("Farea")) == role.service_id
                and str(bound.get("FroleId")) == role.role_id
            ):
                details.append(f"活动角色已绑定：{role.service_name}-{role.role_name}")
                return True

        role = self._fetch_proof(role)
        self.client.op(
            config["bind_flow"],
            "自动绑定活动角色",
            extra={
                "sRoleId": role.role_id,
                "sRoleName": triple_quote(role.role_name),
                "sArea": role.service_id,
                "sMd5str": role.md5str,
                "sCheckparam": role.checkparam,
                "roleJob": role.force_id,
                "sAreaName": triple_quote(role.service_name),
            },
        )
        details.append(f"已自动绑定活动角色：{role.service_name}-{role.role_name}")
        return True
