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

    async def login(
        self,
        headless: bool = False,
        force: bool = False,
        auto_djc: bool = False,
    ) -> UserSession | None:
        """执行QQ扫码登录

        登录与道聚城授权拆分为两步（默认）：
        本方法只完成 QQ 扫码登录（扫码后立即完成），道聚城授权由
        :meth:`login_djc` 单独执行（查询角色前按需触发），避免登录时
        长时间等待第二次扫码。

        Args:
            headless: 是否无头模式（默认显示浏览器窗口供扫码）
            force: 是否强制重新登录（忽略已有会话）
            auto_djc: 登录后是否立即执行道聚城二次授权
                （旧行为，两步流程已不推荐，保留兼容）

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
                await self.close()
                return None

            qq_number = self._extract_qq_from_cookies(
                await self._page.context.cookies()
            )
            if not qq_number:
                logger.warning("未能提取到QQ号，视为登录失败")
                await self.close()
                return None

            # 道聚城二次登录（可选，默认两步模式不做）：跳转道聚城触发 OAuth 授权，
            # 捕获 openid/access_token。扫码登录只拿得到 uin/skey/p_skey，
            # 角色查询所需的票据要从这里来；道聚城授权需再次扫码（ptlogin v4
            # 不认网页登录态，无法复用）。两步模式下由 login_djc() 单独执行。
            openid = ""
            access_token = ""
            if auto_djc:
                openid, access_token = await self._login_djc_secondary()
            nick_name = await self._extract_nickname()

            # 重新拉取全部 Cookie（两步模式下不含道聚城票据）
            cookies = await self._page.context.cookies()
            self._cookies = cookies
            logger.info("获取到 %d 个Cookie", len(cookies))

            logger.info(
                "登录信息: QQ=%s, openid=%s, access_token=%s",
                qq_number,
                openid or "(未获取)",
                "[已获取]" if access_token else "(未获取)",
            )

            if auto_djc and (not openid or not access_token):
                logger.warning(
                    "未捕获到道聚城登录票据，角色查询将不可用；"
                    "可重新执行登录（选项1）完成道聚城扫码授权"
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

            # 登录已完成，自动关闭扫码窗口
            await self.close()
            logger.info("扫码窗口已自动关闭")

            return session

        except QQLoginError:
            await self.close()
            raise
        except Exception as e:
            logger.exception("登录过程出错")
            await self.close()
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

    # ---------- 道聚城二次登录 ----------

    # 道聚城登录页（参照旧版 djc 登录模式）
    DJC_MALL_URL = "https://daoju.qq.com/mall/"

    async def login_djc(self, timeout: int = 120) -> UserSession | None:
        """独立执行道聚城授权，捕获 openid/access_token 并更新会话

        两步登录流程的第二步：QQ 扫码登录（:meth:`login`）只拿到
        uin/skey/p_skey，角色查询所需的 openid/access_token 需要跳转
        道聚城触发 OAuth 授权（需再次扫码，腾讯侧限制）。

        复用已保存会话中的 QQ 登录态 cookie 打开浏览器，完成授权后
        更新会话（openid/access_token/cookies）并持久化保存。

        Returns:
            更新后的 UserSession；未登录或无票据时返回 None

        Raises:
            QQLoginError: 浏览器初始化等严重错误
        """
        saved = load_session()
        if not saved or not saved.qq_number:
            logger.warning("无已保存的 QQ 登录会话，请先执行主登录（选项1）")
            return None

        logger.info("正在打开道聚城授权页面，请扫码完成授权...")
        try:
            await self._init_browser(headless=False)
        except Exception as e:
            raise QQLoginError(f"浏览器初始化失败: {e}") from e

        if not self._page:
            raise QQLoginError("浏览器页面未初始化")

        try:
            # 注入已保存的 QQ 登录态 cookie
            await self._inject_session_cookies(saved)

            openid, access_token = await self._login_djc_secondary(timeout=timeout)

            # 拉取全部 Cookie（含 .daoju.qq.com 域的票据）
            cookies = await self._page.context.cookies()
            if not openid or not access_token:
                logger.warning("道聚城授权未完成（未捕获票据），会话未更新")
                return None

            # 更新会话并保存
            saved.openid = openid
            saved.access_token = access_token
            saved.cookies = {c["name"]: c["value"] for c in cookies}
            self._session = saved
            save_session(saved)
            logger.info(
                "道聚城授权完成，会话已更新(openid=%s)", openid[:12]
            )
            return saved
        finally:
            await self.close()

    async def _inject_session_cookies(self, session: UserSession):
        """把已保存会话的 cookie 注入当前浏览器 context

        用于道聚城授权时恢复 QQ 登录态（uin/skey 等均写入 .qq.com 域）。
        ptlogin 是否据此显示快速登录头像不影响扫码授权流程。
        """
        if not self._page:
            return
        for name, value in session.cookies.items():
            try:
                await self._page.context.add_cookies([
                    {"name": name, "value": value, "domain": ".qq.com", "path": "/"},
                ])
            except Exception:
                logger.debug("注入 cookie 失败: %s", name, exc_info=True)

    async def _login_djc_secondary(self, timeout: int = 120) -> tuple[str, str]:
        """道聚城二次登录，捕获 openid/access_token

        扫码登录只拿得到 uin/skey/p_skey，拿不到道聚城角色接口所需的
        openid/access_token。这里跳转道聚城页面触发 OAuth 授权
        （参照旧版 djc 登录模式），随后从 Cookie 中捕获票据。

        注意：道聚城 OAuth 使用 QQ 互联 appid(1101958653) 的 ptlogin 登录框，
        实测 ptlogin v4 不识别网页 cookie 登录态（快速登录头像列表为空），
        因此需要用户**再次扫码**完成授权——这是腾讯侧限制，无法复用首次扫码。

        该步骤"尽力而为"：失败不影响主登录流程，只是后续角色查询会拿不到数据。

        Returns:
            (openid, access_token)，未获取到时为空字符串
        """
        if not self._page:
            return "", ""

        openid = ""
        access_token = ""
        try:
            logger.info("跳转道聚城页面进行二次登录，以获取角色查询票据...")
            await self._page.goto(
                self.DJC_MALL_URL,
                wait_until="domcontentloaded",
                timeout=30000,
            )

            # 触发页面登录入口。实测点击 #unlogin > a 不会弹出登录框
            # （只提示"请先登录"），需直接调用 LoginManager.login()，
            # 实测二维码约 1.5 秒即渲染完成（而点击+重试会白等几十秒）。
            login_frame_shown = False
            try:
                await self._page.wait_for_selector("#unlogin", timeout=30000)
                # 等待登录脚本就绪（避免调用发生在 LoginManager 加载前）
                try:
                    await self._page.wait_for_function(
                        "() => typeof window.LoginManager !== 'undefined' "
                        "&& typeof window.LoginManager.login === 'function'",
                        timeout=15000,
                    )
                except Exception:
                    logger.debug("未检测到 LoginManager，仍尝试调用", exc_info=True)

                for attempt in (1, 2):
                    try:
                        await self._page.evaluate(
                            "() => window.LoginManager.login()"
                        )
                        await self._page.wait_for_selector(
                            ".loginframe", state="visible", timeout=15000
                        )
                        logger.info(
                            "已触发道聚城登录，授权登录框已弹出(第%d次尝试)", attempt
                        )
                        login_frame_shown = True
                        break
                    except Exception:
                        logger.info(
                            "第%d次触发后授权登录框未弹出，重试...", attempt
                        )
            except Exception:
                logger.info("未找到道聚城登录入口（可能已登录），直接尝试读取票据")

            if not login_frame_shown:
                logger.info("授权登录框未能自动弹出，请手动点击页面上的【登录】链接完成授权")

            # 登录框置顶放大：实测弹窗默认 752px 宽且居中定位，窄视口下会
            # 超出屏幕/被页面元素遮挡，强制 fixed + 最大 z-index 保证可见。
            await self._pin_login_frame()

            # 等登录 iframe 内二维码渲染完成，再提示扫码
            # （ptlogin 不识别网页 cookie 登录态，无快速登录头像可点，直接出二维码）
            login_frame = await self._wait_for_login_frame(timeout=5000)
            if login_frame:
                await self._pin_login_frame()
                try:
                    await login_frame.wait_for_selector(
                        "#qlogin img, img[id*=qr], .qr img", timeout=10000
                    )
                    logger.info("道聚城登录二维码已就绪")
                except Exception:
                    logger.info("登录框已弹出，二维码待渲染，请稍候扫码")

            logger.info("请在道聚城授权窗口再次扫码登录（与首次登录不同，需再次扫码授权）...")

            # 轮询等待 openid/access_token cookie 出现（domain 为 .daoju.qq.com/.qq.com）
            start = asyncio.get_running_loop().time()
            while asyncio.get_running_loop().time() - start < timeout:
                cookie_map = {
                    c["name"]: c["value"]
                    for c in await self._page.context.cookies()
                }
                openid = cookie_map.get("openid", "") or cookie_map.get("uopenid", "")
                access_token = cookie_map.get("access_token", "")
                if openid and access_token:
                    logger.info("成功获取道聚城登录票据(openid=%s)", openid)
                    return openid, access_token
                await asyncio.sleep(2)

            logger.warning("等待道聚城 openid/access_token 超时(%ds)", timeout)
            return openid, access_token
        except Exception:
            logger.warning("道聚城二次登录失败", exc_info=True)
            return "", ""

    async def _pin_login_frame(self):
        """把道聚城登录框置顶放大，避免被页面元素遮挡或超出视口

        实测登录框默认 752x400 且居中定位，浏览器视口较窄时左右会
        超出屏幕，部分区域还可能被页面头部/菜单覆盖导致扫码困难。
        这里强制 fixed 定位 + 最大 z-index，并限制在视口内。
        """
        if not self._page:
            return
        try:
            await self._page.evaluate(
                """() => {
                    const el = document.querySelector('.loginframe');
                    if (!el) return;
                    el.style.position = 'fixed';
                    el.style.top = '10px';
                    el.style.left = '50%';
                    el.style.transform = 'translateX(-50%)';
                    el.style.zIndex = '2147483647';
                    el.style.width = '560px';
                    el.style.height = '560px';
                    el.style.maxWidth = '98vw';
                    el.style.maxHeight = '96vh';
                    el.style.background = '#fff';
                    el.style.boxShadow = '0 8px 40px rgba(0,0,0,.45)';
                    el.style.borderRadius = '8px';
                }"""
            )
        except Exception:
            logger.debug("道聚城登录框置顶失败", exc_info=True)

    async def _wait_for_login_frame(self, timeout: int = 10000):
        """等待道聚城登录 iframe 出现

        道聚城登录框结构（参照旧版）：外层 ``.loginframe``，内层 ``#ptlogin_iframe``。
        找不到时返回 None。

        Returns:
            登录 iframe 对象，或 None
        """
        if not self._page:
            return None

        try:
            # 优先直接匹配 ptlogin iframe
            for frame in self._page.frames:
                if frame.name == "ptlogin_iframe" or "ptlogin" in (frame.url or ""):
                    return frame

            # 通过 .loginframe 元素找到内嵌的 #ptlogin_iframe
            loginframe_el = await self._page.wait_for_selector(
                ".loginframe", timeout=timeout
            )
            loginframe = await loginframe_el.content_frame()
            if loginframe:
                ptlogin_el = await loginframe.wait_for_selector(
                    "#ptlogin_iframe", timeout=timeout
                )
                pf = await ptlogin_el.content_frame()
                if pf:
                    return pf
        except Exception:
            logger.debug("未找到道聚城登录 iframe", exc_info=True)

        return None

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
