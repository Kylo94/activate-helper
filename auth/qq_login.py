"""QQ 扫码登录模块

通过 Playwright 模拟浏览器，打开 QQ 登录页面，
用户扫码后自动获取登录凭证（cookie/token/QQ号/openid等）。
"""

import asyncio
import json
import logging
import re
from urllib.parse import parse_qs, urlparse, urljoin

from playwright.async_api import async_playwright, Browser, Page

from config import load_session, save_session, UserSession

logger = logging.getLogger(__name__)

# QQ扫码登录页（普通游戏活动 appid，参照旧版 normal 登录参数）
# 注意：不能使用心悦/安全管家的 appid=716027609&daid=383 —— 实测该组合的
# 二维码生成接口 ptqrshow 会被服务器拒绝(HTTP 403)，页面只显示"二维码失效"。
QQ_LOGIN_URL = (
    "https://xui.ptlogin2.qq.com/cgi-bin/xlogin?"
    "appid=21000127&daid=8&style=20&theme=2&target=self"
    "&s_url=https%3A%2F%2Fdnf.qq.com%2F"
)

# 也可通过DNF活动页触发登录
DNF_LOGIN_URL = "https://dnf.qq.com/main.shtml"

# QQ互联 - 获取登录用户信息的接口
QQ_OPENID_API = "https://graph.qq.com/oauth2.0/me"
QQ_NICKNAME_API = "https://graph.qq.com/user/get_user_info"

# Access Token 在 cookie 中可能使用的键名
_ACCESS_TOKEN_COOKIE_KEYS = (
    "access_token", "token", "accesstoken",
    "qq_access_token", "o2_token",
)

# OpenID 在 cookie 中可能使用的键名
_OPENID_COOKIE_KEYS = (
    "openid", "qq_openid", "uopenid",
)


class QQLoginError(Exception):
    """QQ 登录相关异常"""
    pass


class QQLogin:
    """QQ 扫码登录管理器"""

    def __init__(self):
        self._browser: Browser | None = None
        self._page: Page | None = None
        self._session: UserSession | None = None
        self._cookies: list[dict] = []
        self._playwright = None

    # ---------- 只读属性（封装性） ----------

    @property
    def page(self) -> Page | None:
        """浏览器页面对象（只读）"""
        return self._page

    @property
    def session(self) -> UserSession | None:
        """当前登录会话（只读）"""
        return self._session

    @property
    def is_logged_in(self) -> bool:
        """是否已登录"""
        return self._session is not None and bool(self._session.qq_number)

    # ---------- 浏览器管理 ----------

    async def _init_browser(self, headless: bool = False):
        """初始化浏览器"""
        # 若已有浏览器（如强制重登时），先释放旧实例，避免资源泄漏
        if self._browser or self._playwright:
            await self.close()
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=headless,
            args=[
                "--disable-blink-features=AutomationControlled",
            ],
        )
        context = await self._browser.new_context(
            viewport={"width": 400, "height": 600},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            locale="zh-CN",
        )
        self._page = await context.new_page()
        # 隐藏自动化特征
        await self._page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
        """)

    # ---------- 登录流程 ----------

    async def login(self, headless: bool = False, force: bool = False) -> UserSession | None:
        """执行QQ扫码登录

        Args:
            headless: 是否无头模式（默认显示浏览器窗口供扫码）
            force: 是否强制重新登录（忽略已有会话）

        Returns:
            UserSession 或 None（登录失败）

        Raises:
            QQLoginError: 浏览器初始化或登录流程中的严重错误
        """
        # 先检查是否有已保存的会话
        if not force:
            saved = load_session()
            if saved and saved.qq_number:
                logger.info("发现已保存的登录会话，QQ: %s", saved.qq_number)
                self._session = saved
                return saved

        logger.info("正在打开QQ登录页面，请扫码...")
        try:
            await self._init_browser(headless=headless)
        except Exception as e:
            raise QQLoginError(f"浏览器初始化失败: {e}") from e

        if not self._page:
            raise QQLoginError("浏览器页面未初始化")

        try:
            # 打开QQ登录页
            await self._page.goto(
                QQ_LOGIN_URL, wait_until="networkidle", timeout=30000
            )

            logger.info("请在浏览器窗口中使用QQ手机版扫描二维码登录...")
            logger.info("等待登录完成（最多等待120秒）...")

            # 监听登录成功
            login_success = await self._wait_for_login(timeout=120)

            if not login_success:
                logger.warning("登录超时或失败")
                return None

            # 获取当前页面的cookies
            cookies = await self._page.context.cookies()
            self._cookies = cookies
            logger.info("获取到 %d 个Cookie", len(cookies))

            # 提取身份信息
            qq_number = self._extract_qq_from_cookies(cookies)
            access_token = await self._extract_access_token(cookies)
            openid = await self._extract_openid(access_token, cookies)
            nick_name = await self._extract_nickname()

            logger.info(
                "登录信息: QQ=%s, openid=%s, access_token=%s",
                qq_number,
                openid or "(未获取)",
                "[已获取]" if access_token else "(未获取)",
            )

            # 创建会话
            session = UserSession(
                qq_number=qq_number,
                openid=openid,
                access_token=access_token,
                nick_name=nick_name or f"QQ用户{qq_number}",
                cookies={c["name"]: c["value"] for c in cookies},
            )
            self._session = session

            # 持久化保存
            save_session(session)
            logger.info("登录成功！欢迎 %s", session.nick_name)

            return session

        except QQLoginError:
            raise
        except Exception as e:
            logger.exception("登录过程出错")
            return None

    # ---------- 登录检测 ----------

    async def _wait_for_login(self, timeout: int = 120) -> bool:
        """等待登录完成的检测逻辑"""
        if not self._page:
            return False

        start_time = asyncio.get_running_loop().time()

        while True:
            try:
                url = self._page.url

                # 检测1: 页面已跳转离开QQ登录页
                if "ptlogin2.qq.com" not in url and "xui.ptlogin2" not in url:
                    await asyncio.sleep(3)
                    return True

                # 检测2: cookie中出现登录相关字段
                cookies = await self._page.context.cookies()
                for c in cookies:
                    name = c.get("name", "")
                    if name in ("uin", "p_uin", "pt2gguin", "skey", "p_skey"):
                        val = c.get("value", "")
                        if val and val not in ("", "0", "undefined"):
                            await asyncio.sleep(3)
                            return True

                # 检测3: 页面中出现已登录的用户信息元素
                try:
                    has_user = await self._page.evaluate("""
                        () => {
                            return !!(
                                document.querySelector('.qq_show') ||
                                document.querySelector('.user-info') ||
                                document.querySelector('[data-uin]') ||
                                document.querySelector('.login-qq')
                            );
                        }
                    """)
                    if has_user:
                        await asyncio.sleep(2)
                        return True
                except Exception:
                    pass

            except Exception:
                pass

            await asyncio.sleep(2)

            if asyncio.get_running_loop().time() - start_time > timeout:
                return False

    # ---------- 信息提取 ----------

    def _extract_qq_from_cookies(self, cookies: list[dict]) -> str:
        """从Cookie中提取QQ号"""
        for c in cookies:
            name = c.get("name", "")
            value = c.get("value", "")

            if name in ("uin", "p_uin"):
                qq = value.lstrip("o0")
                if qq.isdigit() and len(qq) >= 5:
                    return qq

            if name == "pt2gguin":
                qq = value.lstrip("o0")
                if qq.isdigit() and len(qq) >= 5:
                    return qq

        logger.warning("未能从Cookie中提取到QQ号")
        return ""

    async def _extract_access_token(self, cookies: list[dict]) -> str:
        """提取 access_token

        尝试顺序：
        1. 从当前页面 URL 参数中提取
        2. 从 Cookie 中提取
        3. 从页面 localStorage / sessionStorage 中提取
        """
        # 方法1: URL 参数
        if self._page:
            try:
                current_url = self._page.url
                parsed = urlparse(current_url)

                # 从 query string 提取
                for key in ("access_token", "token", "accesstoken"):
                    token = parse_qs(parsed.query).get(key)
                    if token and token[0]:
                        logger.debug("从URL query提取到 access_token")
                        return token[0]

                # 从 fragment 提取（部分OAuth回调用 # 传参）
                if parsed.fragment:
                    frag_qs = parse_qs(parsed.fragment)
                    for key in ("access_token", "token", "accesstoken"):
                        token = frag_qs.get(key)
                        if token and token[0]:
                            logger.debug("从URL fragment提取到 access_token")
                            return token[0]
            except Exception:
                logger.debug("从URL提取access_token失败", exc_info=True)

        # 方法2: Cookie
        for c in cookies:
            if c.get("name", "").lower() in _ACCESS_TOKEN_COOKIE_KEYS:
                val = c.get("value", "")
                if val:
                    logger.debug("从Cookie提取到 access_token")
                    return val

        # 方法3: 从页面 Storage 提取
        if self._page:
            try:
                token = await self._page.evaluate("""
                    () => {
                        const ls = localStorage.getItem('access_token') ||
                                   sessionStorage.getItem('access_token');
                        return ls || '';
                    }
                """)
                if token:
                    logger.debug("从页面Storage提取到 access_token")
                    return token.strip()
            except Exception:
                logger.debug("从页面Storage提取access_token失败", exc_info=True)

        logger.warning("未能提取到 access_token")
        return ""

    async def _extract_openid(
        self, access_token: str, cookies: list[dict]
    ) -> str:
        """提取 openid

        尝试顺序：
        1. 通过 QQ 互联 API (graph.qq.com) 用 access_token 换取
        2. 从 Cookie 中提取
        3. 从当前页面 URL 中提取
        4. 从页面脚本变量中提取
        """
        # 方法1: 通过 QQ 互联 API 获取
        if access_token:
            try:
                import httpx

                async with httpx.AsyncClient(timeout=15) as client:
                    resp = await client.get(
                        QQ_OPENID_API,
                        params={"access_token": access_token},
                    )
                    if resp.status_code == 200:
                        text = resp.text
                        # 返回格式: callback( {"client_id":"...","openid":"..."} );
                        match = re.search(r'"openid"\s*:\s*"([^"]+)"', text)
                        if match:
                            openid = match.group(1)
                            logger.debug("通过graph.qq.com API获取到 openid")
                            return openid
            except Exception:
                logger.debug("通过graph.qq.com获取openid失败", exc_info=True)

        # 方法2: Cookie
        for c in cookies:
            if c.get("name", "").lower() in _OPENID_COOKIE_KEYS:
                val = c.get("value", "")
                if val:
                    logger.debug("从Cookie提取到 openid")
                    return val

        # 方法3: URL 参数
        if self._page:
            try:
                parsed = urlparse(self._page.url)
                openid = parse_qs(parsed.query).get("openid")
                if openid and openid[0]:
                    logger.debug("从URL query提取到 openid")
                    return openid[0]
                if parsed.fragment:
                    frag_qs = parse_qs(parsed.fragment)
                    openid = frag_qs.get("openid")
                    if openid and openid[0]:
                        logger.debug("从URL fragment提取到 openid")
                        return openid[0]
            except Exception:
                logger.debug("从URL提取openid失败", exc_info=True)

        # 方法4: 页面 JS 变量
        if self._page:
            try:
                openid = await self._page.evaluate("""
                    () => {
                        const vars = ['openid', 'openId', 'g_openid', 'userOpenid'];
                        for (const v of vars) {
                            if (typeof window[v] !== 'undefined' && window[v]) {
                                return String(window[v]);
                            }
                        }
                        // 尝试 localStorage
                        const ls = localStorage.getItem('openid') ||
                                   sessionStorage.getItem('openid');
                        return ls || '';
                    }
                """)
                if openid:
                    logger.debug("从页面JS变量提取到 openid")
                    return openid.strip()
            except Exception:
                logger.debug("从页面JS提取openid失败", exc_info=True)

        logger.warning("未能提取到 openid")
        return ""

    async def _extract_nickname(self) -> str:
        """从页面提取QQ昵称"""
        if not self._page:
            return ""

        try:
            nick = await self._page.evaluate("""
                () => {
                    const selectors = [
                        '.nick', '.qq_nick', '.user-name', '.nickname',
                        '.user-nick', '[data-nick]', '.login-info .name',
                    ];
                    for (const sel of selectors) {
                        const el = document.querySelector(sel);
                        if (el) return el.textContent.trim();
                    }
                    if (typeof userName !== 'undefined') return userName;
                    if (typeof nickName !== 'undefined') return nickName;
                    return '';
                }
            """)
            return nick or ""
        except Exception:
            return ""

    # ---------- Cookie / Token 导出 ----------

    async def get_cookies_dict(self) -> dict[str, str]:
        """获取cookie字典格式（用于后续API请求）"""
        if not self._cookies and self._page:
            try:
                self._cookies = await self._page.context.cookies()
            except Exception:
                logger.warning("获取cookies失败", exc_info=True)
                self._cookies = []
        return {c["name"]: c["value"] for c in self._cookies}

    async def get_cookie_string(self) -> str:
        """获取cookie字符串（用于HTTP请求头）"""
        cookies = await self.get_cookies_dict()
        return "; ".join(f"{k}={v}" for k, v in cookies.items())

    # ---------- 清理 ----------

    async def close(self):
        """关闭浏览器并释放资源"""
        if self._browser:
            try:
                await self._browser.close()
            except Exception:
                logger.warning("关闭浏览器时出错", exc_info=True)
            finally:
                self._browser = None
                self._page = None
        if self._playwright:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            finally:
                self._playwright = None
