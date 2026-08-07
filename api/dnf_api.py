"""DNF 游戏 API - 获取角色、区服等身份信息"""

import json
import logging
from typing import Any

import httpx

from config import GameRole, UserSession, AREA_MAP

logger = logging.getLogger(__name__)

# DNF 活动页常用API端点
ROLE_LIST_API = "https://dnf.qq.com/cp/a20210730care/api/role"
# 备用角色查询API
ROLE_API_V2 = "https://dnf.qq.com/cp/a20220101role/"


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
        """获取当前用户的所有DNF角色列表

        通过访问DNF活动页面API，获取用户在各个大区下的角色信息。
        内置 Token 过期自动重试机制。

        Returns:
            角色列表
        """
        logger.info("正在获取游戏角色信息...")
        roles: list[GameRole] = []

        for attempt in range(self._MAX_RETRIES + 1):
            try:
                # 方法1: 从DNF活动API获取角色列表
                resp = await self._client.get(
                    ROLE_LIST_API,
                    params={"sKey": self._cookie_string[:50] if self._cookie_string else ""},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    # 检测 Token 过期
                    if self._check_token_expired(data):
                        if attempt < self._MAX_RETRIES:
                            logger.warning("Token 已过期，尝试刷新...")
                            if not await self._try_refresh_token():
                                break
                            continue
                        raise TokenExpiredError("Token 过期且刷新失败")

                    if data.get("code") == 0 or data.get("ret") == 0:
                        role_data = data.get("data") or data.get("roleList", [])
                        for item in role_data:
                            role = self._parse_single_role(item)
                            if role:
                                roles.append(role)
                        if roles:
                            logger.info("从API获取到 %d 个角色", len(roles))
                            return roles
            except (TokenExpiredError, DNFAPIError):
                raise
            except httpx.HTTPStatusError as e:
                logger.warning("方法1 HTTP错误(%d): %s", e.response.status_code, e)
            except httpx.RequestError as e:
                logger.warning("方法1 网络请求失败: %s", e)
            except Exception as e:
                logger.warning("方法1 解析失败: %s", e)

        # 方法2: 备用API
        try:
            if self._session and self._session.qq_number:
                resp = await self._client.post(
                    ROLE_API_V2,
                    data={"userId": self._session.qq_number},
                )
                if resp.status_code == 200:
                    try:
                        data = resp.json()
                        if data.get("code") == 0:
                            role_data = data.get("data", [])
                            for item in role_data:
                                role = self._parse_single_role(item)
                                if role:
                                    roles.append(role)
                    except (json.JSONDecodeError, ValueError):
                        logger.debug("方法2 响应非JSON格式", exc_info=True)
        except httpx.HTTPStatusError as e:
            logger.warning("方法2 HTTP错误(%d): %s", e.response.status_code, e)
        except httpx.RequestError as e:
            logger.warning("方法2 网络请求失败: %s", e)
        except Exception as e:
            logger.warning("方法2 失败: %s", e)

        if not roles:
            logger.warning("暂未获取到角色数据，可能需要在活动页面先绑定大区")
            logger.warning("提示: 请先打开 https://dnf.qq.com/ 手动选择一个活动进入并绑定大区角色")

        return roles

    # ---------- 角色解析 ----------

    def _parse_single_role(self, data: dict) -> GameRole | None:
        """解析单个角色数据

        兼容多种API返回格式，自动尝试多种字段名。

        Args:
            data: 单个角色的原始数据字典

        Returns:
            GameRole 对象，解析失败则返回 None
        """
        try:
            area_id = str(
                data.get("areaId", data.get("area", data.get("zoneId", "")))
            )
            area_name = data.get("areaName", "") or AREA_MAP.get(
                area_id, f"未知大区({area_id})"
            )

            return GameRole(
                area_id=area_id,
                area_name=area_name,
                server_id=str(
                    data.get(
                        "serverId",
                        data.get("server", data.get("serverId", "")),
                    )
                ),
                server_name=data.get("serverName", "") or area_name,
                role_id=str(
                    data.get(
                        "roleId",
                        data.get("role", data.get("characNo", "")),
                    )
                ),
                role_name=data.get(
                    "roleName", data.get("role", data.get("characName", ""))
                ),
                job_name=data.get(
                    "jobName", data.get("job", data.get("growType", ""))
                ),
                level=int(data.get("level", data.get("lv", 0))),
            )
        except Exception:
            logger.debug("解析角色数据失败", exc_info=True)
            return None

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
