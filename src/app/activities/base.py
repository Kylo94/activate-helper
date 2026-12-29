"""Activity 抽象：所有领取活动实现的统一接口。

失败上报契约（新增活动必须遵守，runner 对两种写法都会落库，但语义不同）：

1. **条件不满足的短路** → 返回 ``ActivityResult(success=False, message=..., category=...)``。
   适用于「用户配置/账号状态导致本次无法执行」且**没有发出有效业务请求**的场景，
   例如缺少 openid/access_token、账号未绑定手机。这类结果不算异常，
   message 里应写清用户下一步该做什么。

2. **执行中的业务失败** → ``raise ActivityError(message, kind=..., details=[...])``。
   适用于请求已发出、服务端明确返回失败（风控、登录态失效、活动结束等）的场景。
   由 ``ActivityError.kind`` 决定错误分类，runner 统一写入运行记录；
   可选 ``details`` 用于保留失败前已完成的步骤，会与 message 一起落库。

3. **可预期的跳过** → ``ActivityResult.skip(message, details=...)`` 或
   ``ActivityResult(True, ..., skipped=True)``。适用于「已领取 / 未绑定角色 /
   不在活动时间窗 / 活动维护」等本次没领到、但不是故障的场景。落库为独立的
   ``skipped`` 状态，不计入真实领取成功数；``kind`` 为 ``ALREADY_DONE`` /
   ``NOT_ELIGIBLE`` 的 ``ActivityError`` 也按跳过处理。

除以上三种外的未捕获异常会被 runner 兜底为 ``ErrorKind.INTERNAL``，视为框架缺陷。

判定标准：**只要发出过有效业务请求，失败就走 ``ActivityError``**；
只有「一个业务请求都没发、就不该继续」的配置缺失才用短路返回。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any

from app.core.timeutil import DEFAULT_TIMEZONE
from app.http.client import HttpClient
from app.models import GameAccount


@dataclass
class ActivityContext:
    """一次活动执行的上下文。

    runner 负责构造与销毁：执行结束后在 ``finally`` 中调用 ``close()`` 释放 HTTP 连接。
    测试注入的假客户端（无 ``close()``）也能安全通过。
    """

    account: GameAccount  # 所属游戏账号（元信息）
    uin: str  # cookie 中的 uin（可能带 o 前缀）
    skey: str  # 明文 skey 登录态（ptlogin，Lv1 AMS 用）
    openid: str = ""  # QC 互联登录态 openid（道聚城等用）
    access_token: str = ""  # QC 互联登录态 access_token
    cookies: str = ""  # 完整 cookie 串（论坛等独立登录态用）
    djc_skey: str = ""  # 道聚城域 skey（派生 p_tk；空则回退到 skey）
    credentials: dict[str, str] = field(default_factory=dict)  # 扩展凭证（助手/心悦/论坛）
    device_id: str = ""  # 稳定设备指纹（runner 注入；空则活动自行生成）
    http: HttpClient = field(default_factory=HttpClient)
    platform: str = "qq"
    # 业务时区：活动内凡「今天/本月」类判断按它换算（存储仍是 naive UTC）
    timezone: str = DEFAULT_TIMEZONE
    # 步骤进度回调：(label, status, detail)；status 取 running/success/skipped/failed
    on_step: Callable[[str, str, str], None] | None = None

    def __enter__(self) -> ActivityContext:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """释放活动执行期间占用的网络资源（幂等，可重复调用）。"""
        self.http.close()


@dataclass
class ActivityResult:
    """活动执行结果。"""

    success: bool
    message: str  # 用户可读的结论摘要
    details: list[str] = field(default_factory=list)  # 每步执行详情
    category: str = ""  # 失败分类（ErrorKind.value），空表示不适用
    # 可预期的跳过（已领取 / 条件未达成 / 未绑定角色 / 窗口外等）：
    # 不视为失败，但也不应计入「真实领取成功」的统计。
    skipped: bool = False

    @classmethod
    def skip(
        cls,
        message: str,
        *,
        details: list[str] | None = None,
        category: str = "",
    ) -> ActivityResult:
        """构造一个「可预期跳过」的成功结果。"""
        return cls(
            True,
            message,
            details=details or [],
            category=category,
            skipped=True,
        )


class Activity(ABC):
    """活动基类。子类定义 code/name 并实现 run()。"""

    code: str = ""
    name: str = ""
    description: str = ""
    # 活动层级：free=内置免费活动（1.x 全部）；paid=服务端下发的收费活动。
    # 仅用于 UI 角标与来源区分，不参与可用性判定——已下载的 paid 活动用到活动结束。
    tier: str = "free"
    # 原活动官网页面 URL：看板活动卡片上的外链按钮跳转到它，方便查看规则/奖励
    # 等卡片上放不下的信息。没有独立活动页的常驻入口（签到/余额/编年史等）留空，
    # 界面据此隐藏按钮；JSON 活动回退用配置顶层 url。
    homepage: str = ""
    # 活动官方起止时间（业务时区，形如 "2026-11-27 00:00:00"）。runner 在执行前
    # 统一判定，窗口外记 skipped，不再打服务端；取不到官方日期的活动留空
    # （长期活动/常驻入口），需在文档里说明原因。
    start_time: str = ""
    end_time: str = ""
    # 非空表示该活动当前不可用（服务端已不接受我们的登录态/接口已变），
    # 界面据此置灰并禁止运行，避免每天刷失败记录。修复后清空该字段即可恢复。
    unavailable_reason: str = ""
    # 活动专属设置声明（服务端下发插件可带）：非空时客户端自动显示「设置」入口并按
    # schema 渲染通用弹窗（见 ui/activity_settings_dialog.py），改设置项只发活动包即可，
    # 不用发新版客户端。字段格式：{"key","type"(select|switch|checkboxes|number|text),
    # "label","default","options":[{"value","label"}],"enabled_when":{"key","equals"}}，
    # 值统一存账号凭证 activity_extra.<key>，活动运行时从 ctx.credentials 读取。
    settings_schema: list[dict[str, Any]] = []
    # 设置弹窗文案：{"label","description","hint"}；缺省按活动名自动生成。
    settings_meta: dict[str, str] = {}
    # 历史元数据：奖励只需领一次的活动。工作台卡片已不再展示「一次完成」标签
    # （部分活动难以准确判定），字段保留用于设置表单与后续兼容。
    one_time: bool = False
    # 脚本无法代替用户完成的前置条件：游戏内行为、活动页手动绑定/预约、短信验证、微信内授权等。
    # 只写真正需要用户动手的部分；可扫码导入的凭证要求写在 description 里即可。
    manual_notes: str = ""
    # 卡片是否打「需手动」标签：仅当活动核心领取必须用户先动手（短信绑定/预约、网吧行为等）。
    # manual_notes 只是补充说明时不要置 True；未声明的服务端旧活动由 services 兜底表判定。
    manual_required: bool = False
    # 执行前登录态预检所需的渠道；默认 ("skey",) 表示必须 QQ 主态有效。
    # 元素间为 AND；元素内用 "|" 表示任一渠道有效即可，如 "skey|qc"。
    # 渠道名取 "skey" / "qc" / "helper" / "bbs" / "xinyue" / "start" / "wechat" / "colg"。
    # 只列真正会被该活动用到的渠道：skey 失效时，不依赖它的活动不应被连带拦截。
    required_sessions: tuple[str, ...] = ("skey",)

    @classmethod
    def session_requirements(cls) -> tuple[str, ...]:
        """返回执行前所需的登录渠道声明（配置驱动活动可覆写）。"""
        return cls.required_sessions

    @classmethod
    def is_available(cls) -> bool:
        """当前是否可运行。"""
        return not cls.unavailable_reason

    @classmethod
    def window_status(cls, timezone: str = DEFAULT_TIMEZONE) -> str:
        """按业务时区返回时间窗状态：未开始 / 开放中 / 已结束 / 长期有效。"""
        import datetime

        from app.core.timeutil import now_in_tz, resolve_tz

        if not cls.start_time and not cls.end_time:
            return "长期有效"
        tz = resolve_tz(timezone)
        now = now_in_tz(tz)
        if cls.start_time:
            start = datetime.datetime.fromisoformat(cls.start_time).replace(tzinfo=tz)
            if now < start:
                return "未开始"
        if cls.end_time:
            end = datetime.datetime.fromisoformat(cls.end_time).replace(tzinfo=tz)
            if now > end:
                return "已结束"
        return "开放中"

    @classmethod
    def in_window(cls, timezone: str = DEFAULT_TIMEZONE) -> bool:
        """当前是否处于活动时间窗内。"""
        return cls.window_status(timezone) in ("开放中", "长期有效")

    @abstractmethod
    def run(self, ctx: ActivityContext) -> ActivityResult:
        """执行活动领取流程。

        失败上报方式见模块 docstring：短路返回 ``ActivityResult(False, ...)``，
        业务失败 ``raise ActivityError``。
        """
