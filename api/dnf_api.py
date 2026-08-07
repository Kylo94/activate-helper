"""DNF 游戏 API - 获取角色、区服等身份信息

角色数据来源：道聚城 `app.role.bind_list` 接口（参照旧版蚊子腿助手）。
该接口需要 `sDjcSign` 签名 + 道聚城二次登录获得的 openid/access_token，
签名与请求拼装逻辑见 :mod:`api.djc_api`。
"""

import json
import logging
from typing import Any

import httpx

from api.djc_api import (
    DJC_REFERER,
    DJC_USER_AGENT,
    build_bind_role_list_url,
    build_djc_cookie_string,
    build_sdjc_sign,
    ensure_device_id,
)
from config import GameRole, UserSession, AREA_MAP

logger = logging.getLogger(__name__)


class DNFAPIError(Exception):
    """DNF API 相关异常"""
    pass


class TokenExpiredError(DNFAPIError):
    """Token 过期异常"""
    pass


class DNFAPI:
    """DNF 游戏数据接口

    封装了对 DNF 活动页面 API 的调用，用于获取用户角色、区服等信息。
    """

    # 最大重试次数（Token 过期时自动刷新）
    _MAX_RETRIES = 1

    def __init__(self, session: UserSession | None = None, cookie_string: str = ""):
        self._session: UserSession | None = session
        self._cookie_string: str = cookie_string
        self._token_refresh_callback = None
        self._client: httpx.AsyncClient = httpx.AsyncClient(
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Referer": "https://dnf.qq.com/",
                "Cookie": self._cookie_string,
            },
            timeout=30,
            follow_redirects=True,
        )

    # ---------- 封装性：只读属性 + 设置方法 ----------

    @property
    def session(self) -> UserSession | None:
        """当前会话（只读）"""
        return self._session

    @property
    def cookie_string(self) -> str:
        """当前 cookie 字符串（只读）"""
        return self._cookie_string

    def set_session(self, session: UserSession):
        """设置用户会话

        Args:
            session: 用户登录会话对象
        """
        self._session = session

    def set_token_refresh_callback(self, callback):
        """设置 Token 刷新回调

        当 API 返回 Token 过期时，会调用该回调重新登录并刷新 Token。

        Args:
            callback: async callable，返回新的 UserSession 或 None
        """
        self._token_refresh_callback = callback

    def update_cookies(self, cookie_string: str):
        """更新请求使用的cookie

        Args:
            cookie_string: Cookie 字符串，格式为 "key1=val1; key2=val2"
        """
        self._cookie_string = cookie_string
        self._client.headers["Cookie"] = cookie_string

    # ---------- 角色查询 ----------

    async def get_user_game_roles(self) -> list[GameRole]:
        """获取当前用户的所有 DNF 角色列表

        角色数据来自道聚城 `app.role.bind_list` 接口（参照旧版蚊子腿助手）。
        需要会话中包含道聚城二次登录获得的 openid/access_token；
        缺失时返回空列表并提示重新登录。

        内置 Token 过期自动重试机制：道聚城返回登录态无效时触发刷新回调。

        Returns:
            DNF 角色列表
        """
        logger.info("正在获取游戏角色信息...")
        if not self._session or not self._session.qq_number:
            logger.warning("未登录，无法获取角色")
            return []

        openid = self._get_openid()
        access_token = self._get_access_token()
        if not openid or not access_token:
            logger.warning("缺少道聚城登录票据(openid/access_token)，无法查询角色")
            logger.warning(
                "提示: 角色数据来自道聚城接口，请重新执行登录（选项1）以完成道聚城二次登录"
            )
            return []

        roles: list[GameRole] = []
        for attempt in range(self._MAX_RETRIES + 1):
            try:
                device_id = ensure_device_id(self._session)
                sign = build_sdjc_sign(self._session.qq_number, device_id)
                url = build_bind_role_list_url(device_id, sign)
                resp = await self._client.get(
                    url,
                    headers={
                        "User-Agent": DJC_USER_AGENT.format(sDeviceID=device_id),
                        "Referer": DJC_REFERER,
                        "Cookie": build_djc_cookie_string(openid, access_token),
                    },
                )
                data = resp.json()

                # 道聚城登录态无效 -> 触发刷新回调重新登录
                if self._is_djc_auth_invalid(data):
                    if attempt < self._MAX_RETRIES:
                        logger.warning("道聚城登录态无效，尝试刷新...")
                        if not await self._try_refresh_token():
                            break
                        openid = self._get_openid()
                        access_token = self._get_access_token()
                        if not openid or not access_token:
                            break
                        continue
                    raise TokenExpiredError("道聚城登录态无效且刷新失败")

                roles = self._parse_djc_role_list(data)
                if roles:
                    logger.info("获取到 %d 个 DNF 角色", len(roles))
                    return roles
            except (TokenExpiredError, DNFAPIError):
                raise
            except httpx.HTTPStatusError as e:
                logger.warning("道聚城接口 HTTP 错误(%d): %s", e.response.status_code, e)
            except (json.JSONDecodeError, ValueError) as e:
                logger.warning("道聚城接口响应解析失败: %s", e)
            except httpx.RequestError as e:
                logger.warning("道聚城接口网络请求失败: %s", e)
            except Exception as e:
                logger.warning("获取角色失败: %s", e)

        if not roles:
            logger.warning("暂未获取到角色数据")
            logger.warning(
                "提示: 若已登录但无角色，请先在 DNF 游戏内或道聚城 App 绑定大区角色"
            )

        return roles

    # ---------- 角色解析 ----------

    @staticmethod
    def _parse_djc_role_list(data: dict) -> list[GameRole]:
        """从道聚城 bind_list 响应解析 DNF 角色列表

        ``data["data"]`` 形如::

            [{"sBizCode": "dnf", "sOpenId": "...", "dtUpdateTime": "...",
              "sRoleInfo": {"roleCode": "...", "roleName": "...",
                            "serviceID": "...", "serviceName": "浙江一区",
                            "areaID": "30", "areaName": "浙江", ...}}, ...]

        只保留 DNF（sBizCode == "dnf"）的角色。
        """
        roles: list[GameRole] = []
        for item in data.get("data") or []:
            if not isinstance(item, dict):
                continue
            if item.get("sBizCode") not in (None, "", "dnf"):
                # bind_list 返回道聚城绑定的各游戏角色，仅取 DNF
                continue
            role = DNFAPI._parse_djc_role(item)
            if role:
                roles.append(role)
        return roles

    @staticmethod
    def _parse_djc_role(item: dict) -> GameRole | None:
        """解析单个道聚城绑定角色为 GameRole

        DNF 角色详情在 ``item["sRoleInfo"]`` 中；其 serviceName 即大区名
        （如"浙江一区"）。jobName/level 不在此接口返回，保持为空。
        """
        try:
            role = item.get("sRoleInfo")
            if not isinstance(role, dict):
                # 接口异常数据：无角色详情（或非对象）时视为无效项
                return None
            area_id = str(role.get("areaID", ""))
            server_name = str(role.get("serviceName", ""))
            area_name = (
                server_name
                or str(role.get("areaName", ""))
                or AREA_MAP.get(area_id, f"未知大区({area_id})")
            )
            return GameRole(
                area_id=area_id,
                area_name=area_name,
                server_id=str(role.get("serviceID", "")),
                server_name=server_name or area_name,
                role_id=str(role.get("roleCode", "")),
                role_name=str(role.get("roleName", "")),
                job_name="",
                level=0,
            )
        except Exception:
            logger.debug("解析道聚城角色失败", exc_info=True)
            return None

    # ---------- 道聚城票据/鉴权 ----------

    def _get_openid(self) -> str:
        """当前会话的 openid（先取字段，再回退到 cookie）"""
        if not self._session:
            return ""
        return self._session.openid or self._session.cookies.get("openid", "")

    def _get_access_token(self) -> str:
        """当前会话的 access_token（先取字段，再回退到 cookie）"""
        if not self._session:
            return ""
        return self._session.access_token or self._session.cookies.get("access_token", "")

    @staticmethod
    def _is_djc_auth_invalid(data: dict) -> bool:
        """判定道聚城接口是否返回登录态无效

        参照旧版: ``-990301`` 登录态无效 / ``-9908`` 手Q互联登录态校验失败。
        """
        ret = str(data.get("ret", data.get("code", 0)))
        return ret in ("-990301", "-9908")

    # ---------- 服务器列表 ----------

    def get_server_list(self) -> list[dict]:
        """获取DNF服务器列表

        Returns:
            服务器列表 [{"id": "1", "name": "广东1区"}, ...]
        """
        return [
            {"id": area_id, "name": area_name}
            for area_id, area_name in AREA_MAP.items()
        ]

    # ---------- 用户摘要 ----------

    def get_user_summary(self, roles: list[GameRole] | None = None) -> dict[str, Any]:
        """获取用户身份信息摘要

        Args:
            roles: 角色列表，为 None 时使用空列表

        Returns:
            {
                "qq": "QQ号",
                "nickname": "昵称",
                "openid": "OpenID",
                "role_count": 角色数量,
                "roles": 角色列表,
                "main_role": 大号角色信息,
            }
        """
        if roles is None:
            roles = []

        main_role = None
        if roles:
            main_role = max(roles, key=lambda r: r.level)

        return {
            "qq": self._session.qq_number if self._session else "",
            "nickname": self._session.nick_name if self._session else "",
            "openid": self._session.openid if self._session else "",
            "role_count": len(roles),
            "roles": [r.model_dump() for r in roles],
            "main_role": main_role.model_dump() if main_role else None,
        }

    # ---------- Token 管理 ----------

    @staticmethod
    def _check_token_expired(data: dict) -> bool:
        """检测 API 响应是否指示 Token 过期

        Args:
            data: API 响应的 JSON 数据

        Returns:
            True 表示 Token 已过期
        """
        code = data.get("code", data.get("ret", 0))
        msg = str(data.get("msg", data.get("message", ""))).lower()
        # 常见过期标识
        if code in (-10087, -10056, 100001, 100002, 40001, 40014):
            return True
        if any(kw in msg for kw in ("expired", "过期", "token无效", "access_token invalid")):
            return True
        return False

    async def _try_refresh_token(self) -> bool:
        """尝试通过回调刷新 Token

        回调为 async callable，返回新的 UserSession 或 None。
        刷新成功后同步更新会话与 Cookie。

        Returns:
            True 表示刷新成功
        """
        if not self._token_refresh_callback:
            logger.warning("未设置 Token 刷新回调，无法自动刷新")
            return False

        try:
            new_session = await self._token_refresh_callback()
            if new_session and new_session.qq_number:
                self.set_session(new_session)
                # 同步刷新后的 Cookie，否则后续请求仍携带过期凭证
                if new_session.cookies:
                    self.update_cookies(new_session.cookie_string())
                logger.info("Token 刷新成功")
                return True
        except Exception:
            logger.exception("Token 刷新回调执行失败")

        return False

    # ---------- 清理 ----------

    async def close(self):
        """关闭HTTP客户端，释放连接资源"""
        try:
            await self._client.aclose()
        except Exception:
            logger.debug("关闭HTTP客户端时出错", exc_info=True)
