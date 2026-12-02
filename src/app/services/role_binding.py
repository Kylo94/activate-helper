"""账号级 DNF 角色绑定：从道聚城绑定角色读取目标角色，自动绑定到 IDE 活动。"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, replace
from typing import Any

from app.activities.base import ActivityContext
from app.activities.errors import ActivityError
from app.activities.ide import IdeClient
from app.crypto import make_djc_sign
from app.http.tencent import (
    app_version,
    build_djc_headers,
    build_djc_role_list_url,
    build_game_role_list_url,
    build_headers,
    qq_number,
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

    def __init__(self, ctx: ActivityContext, client: IdeClient) -> None:
        self.ctx = ctx
        self.client = client
        self.device_id = ctx.device_id or "role-binding"

    def resolve_role(self) -> DnfRole | None:
        if not (self.ctx.openid and self.ctx.access_token):
            return None
        sign = make_djc_sign(qq_number(self.ctx.uin), self.device_id, app_version())
        url = build_djc_role_list_url(self.device_id, sign)
        headers = build_djc_headers(self.ctx.openid, self.ctx.access_token, self.device_id)
        result = self.ctx.http.get_json(url, headers=headers)
        items = result.get("data")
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
        callback = f"cb{int(time.time() * 1000)}"
        url = build_game_role_list_url(
            area_id=role.area_id,
            area_name=role.area_name,
            service_id=role.service_id,
            service_name=role.service_name,
            callback=callback,
        )
        headers = build_headers(self.ctx.uin, self.ctx.skey, self.device_id)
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

    def ensure_bound(self, details: list[str]) -> bool:
        """确保活动已绑定到道聚城角色；返回是否完成了绑定检查。"""
        config = self.client.bind_config()
        if config is None:
            return False

        role = self.resolve_role()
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
