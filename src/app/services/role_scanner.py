"""通过腾讯 ACI 网关扫描 DNF 全区角色（skey 优先，QC 托管降级）。

响应格式来自官方 ``milo.min.js`` 的 ``Pn.DNF``：
``cb({retCode:0,msg:'ok',data:'result=0&msg=角色ID%20角色名%20职业...|...',
checkparam:'...',md5str:'...'})``。
"""

from __future__ import annotations

import json
import random
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote

from app.http.client import HttpClient
from app.http.qc_ams import resolve_ams_auth
from app.http.tencent import (
    build_aci_trusteeship_url,
    build_game_role_list_url,
    build_headers,
    build_qc_headers,
)
from app.services.server_regions import RegionGroup, ServerItem, load_regions

_LOGIN_INVALID_WORDS = ("未登录", "登录态", "重新登录")


@dataclass(frozen=True)
class ScannedRole:
    role_id: str
    role_name: str
    service_id: str
    service_name: str
    area_id: str
    area_name: str
    role_job: str = ""
    role_level: str = ""
    checkparam: str = ""
    md5str: str = ""


def _parse_js_object(raw_text: str) -> dict[str, object]:
    """从 JSONP / JS 对象字面量里安全提取 dict，不执行 JS。"""
    from app.services.server_regions import _json_candidate

    start = raw_text.find("{")
    end = raw_text.rfind("}")
    if start < 0 or end <= start:
        return {}
    body = raw_text[start : end + 1]
    for candidate in (body, _json_candidate(body)):
        try:
            parsed = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return {}


def _safe_decode(value: str) -> str:
    try:
        return unquote(value)
    except (ValueError, TypeError):
        return value


def parse_aci_roles_response(
    raw_text: str, *, area_id: str, area_name: str, service_id: str, service_name: str
) -> tuple[bool, list[ScannedRole], str, str, str]:
    """解析 ACI 响应，返回 ``(ok, roles, message, checkparam, md5str)``。"""
    obj = _parse_js_object(raw_text)
    if not obj:
        return False, [], "解析腾讯角色接口响应失败", "", ""
    ret_raw = obj.get("retCode")
    ret_code = "-1" if ret_raw is None else str(ret_raw).strip()
    msg = str(obj.get("msg") or "").strip()
    if ret_code == "-1019" or any(word in msg for word in _LOGIN_INVALID_WORDS):
        return False, [], "未登录或登录态已过期，请刷新登录态", "", ""
    if ret_code != "0":
        return False, [], msg or f"查询角色失败（retCode={ret_code}）", "", ""

    data_str = str(obj.get("data") or "")
    params = parse_qs(data_str, keep_blank_values=True)
    result_flag = (params.get("result") or [""])[0]
    if result_flag and result_flag != "0":
        return False, [], "该区暂不可查询或查询人数较多，请稍后重试", "", ""
    role_msg = (params.get("msg") or params.get("_webplat_msg") or [""])[0]
    if not role_msg:
        return True, [], "该大区下暂无 DNF 角色", "", ""

    segments = [s.strip() for s in role_msg.split("|") if s.strip()]
    start_idx = 0
    if segments:
        first = segments[0].split()
        if len(first) >= 2 and re.fullmatch(r"\d{4,}", first[0]):
            start_idx = 0
        else:
            start_idx = 1
    roles: list[ScannedRole] = []
    for segment in segments[start_idx:]:
        parts = segment.split()
        if len(parts) < 2:
            continue
        roles.append(
            ScannedRole(
                role_id=parts[0],
                role_name=_safe_decode(parts[1]),
                role_job=parts[2] if len(parts) > 2 else "",
                role_level=parts[3] if len(parts) > 3 else "",
                service_id=service_id,
                service_name=service_name,
                area_id=area_id,
                area_name=area_name,
                checkparam=str(obj.get("checkparam") or ""),
                md5str=str(obj.get("md5str") or ""),
            )
        )
    return (
        True,
        roles,
        f"成功获取 {len(roles)} 个角色" if roles else "该大区下暂无 DNF 角色",
        str(obj.get("checkparam") or ""),
        str(obj.get("md5str") or ""),
    )


def build_aci_role_request(
    *,
    area_id: str,
    area_name: str,
    service_id: str,
    service_name: str,
    uin: str,
    skey: str,
    openid: str,
    access_token: str,
    device_id: str = "role-scanner",
) -> tuple[str, dict[str, str]]:
    """构造 ACI 查角 URL 与请求头（skey 优先，QC 托管降级）。"""
    callback = f"cb{int(time.time() * 1000)}{random.randint(0, 9999)}"
    common = {
        "area_id": area_id,
        "area_name": area_name,
        "service_id": service_id,
        "service_name": service_name,
        "callback": callback,
    }
    auth = resolve_ams_auth(
        uin=uin,
        skey=skey,
        device_id=device_id,
        openid=openid,
        access_token=access_token,
    )
    headers = {"Referer": "https://dnf.qq.com/"}
    if auth.mode == "skey":
        url = build_game_role_list_url(**common)
        headers.update(build_headers(uin, skey, device_id))
    elif auth.mode == "qc" and auth.qc is not None:
        url = build_aci_trusteeship_url(
            **common,
            openid=auth.qc.openid,
            access_token=auth.qc.access_token,
            source_appid=auth.qc.appid,
        )
        headers.update(
            build_qc_headers(
                auth.qc.openid, auth.qc.access_token, device_id, appid=auth.qc.appid
            )
        )
    else:
        raise ValueError("缺少 QQ 主态 skey 或 QC 互联登录态，无法扫描角色")
    return url, headers


def query_area_roles(
    http: HttpClient,
    *,
    group: RegionGroup,
    server: ServerItem,
    uin: str,
    skey: str,
    openid: str,
    access_token: str,
    device_id: str = "role-scanner",
) -> tuple[bool, list[ScannedRole], str]:
    """查询单个服务器下的角色；异常转为 (False, [], 原因)。"""
    try:
        url, headers = build_aci_role_request(
            area_id=group.id,
            area_name=group.name,
            service_id=server.id,
            service_name=server.name,
            uin=uin,
            skey=skey,
            openid=openid,
            access_token=access_token,
            device_id=device_id,
        )
        text = http.get_text(url, headers=headers)
        ok, roles, message, _checkparam, _md5str = parse_aci_roles_response(
            text,
            area_id=group.id,
            area_name=group.name,
            service_id=server.id,
            service_name=server.name,
        )
        return ok, roles, message
    except Exception as exc:  # noqa: BLE001  单区失败不影响全区扫描
        return False, [], f"{type(exc).__name__}: {exc}"


def scan_all_roles(
    *,
    uin: str,
    skey: str,
    openid: str,
    access_token: str,
    device_id: str = "role-scanner",
    regions: list[RegionGroup] | None = None,
    region_id: str = "",
    max_workers: int = 6,
    timeout: float = 10.0,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> tuple[list[ScannedRole], list[str]]:
    """并发扫描全区（或指定大区组），返回 ``(角色列表, 诊断提示)``。"""
    from app.services.server_regions import all_servers

    source = regions if regions is not None else load_regions(HttpClient(timeout=timeout))
    targets = all_servers(source)
    if region_id:
        targets = [
            (group, server)
            for group, server in targets
            if region_id in (group.id, group.name)
        ]
    if not targets:
        return [], ["未获取到官方区服列表，或指定大区不存在"]
    roles: list[ScannedRole] = []
    notes: list[str] = []
    total = len(targets)
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, total))) as pool:
        futures = {
            pool.submit(
                _query_one,
                group,
                server,
                uin,
                skey,
                openid,
                access_token,
                device_id,
                timeout,
            ): (group, server)
            for group, server in targets
        }
        for idx, future in enumerate(as_completed(futures), 1):
            group, server = futures[future]
            ok, found, message = future.result()
            if not ok:
                notes.append(f"{group.name}-{server.name}: {message}")
            roles.extend(found)
            if on_progress:
                on_progress(idx, total, f"{group.name}-{server.name}: {message}")
    return roles, notes


def _query_one(
    group: RegionGroup,
    server: ServerItem,
    uin: str,
    skey: str,
    openid: str,
    access_token: str,
    device_id: str,
    timeout: float,
) -> tuple[bool, list[ScannedRole], str]:
    http = HttpClient(timeout=timeout, retries=1, backoff=0.0)
    try:
        return query_area_roles(
            http,
            group=group,
            server=server,
            uin=uin,
            skey=skey,
            openid=openid,
            access_token=access_token,
            device_id=device_id,
        )
    finally:
        http.close()
