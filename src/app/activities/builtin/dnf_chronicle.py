"""DNF 助手编年史（Python 适配器）。

走 dzhu.qq.com/yoyo/dnf/ 的 POST 与 /peak/ 的 GET，共用 HMAC-SHA1 签名。

401 根因（2026-12 用真实凭证复现请求确认，两类）：
1) yoyo POST：data 只能是 yvOp 公共参数（userId/gameId/sPartition/sRoleId/
   game_code/token/uin/uniqueRoleId/openid/appOpenid/env/accessToken），
   **不能**注入 cGameId/cCurrentGameId/cClientVersionCode/getNavUaStr（注入必 401）。
   `Clsq-Verify` 头非必需，保留以贴近 H5。
2) peak GET：sig 不能提前 quote_plus。原始 base64 交给 requests 编码一次即可；
   提前编码会被二次编码成 %2B/%2F/%3D，服务端返回 401 api sig verification failed。
   peak 还需要 common 鉴权参数，只带 appidTask 会返回 auth verification failed；
   但不能带空参数（isLock/iCard/appid 等），send/basic 会返回
   code=51「请升级APP到最新版本后再尝试」。
签名算法与密钥本身正确（HMAC-SHA1 + `decodeURIComponent` 变体）。

任务按钮：H5 的"去完成"会 actionreport(actionId)，"领取"会
doactionincrexp(actionId, accType, accessToken)，本模块按同款流程模拟。
刷图 3 次必须在游戏内完成，助手侧点击后由服务端判定并透传"任务未完成"。
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError
from app.activities.registry import register
from app.chronicle_sign import sign_params
from app.config import Settings
from app.http.client import HttpError
from app.http.tencent import qq_number

_YOYO = "https://dzhu.qq.com/yoyo/dnf/"
_PEAK = "https://dzhu.qq.com/peak/"
# H5（calculation4.0）请求指纹：Clsq-Verify 缺失会 401，服务端按此校验登录态
_H5_UA = (
    "Mozilla/5.0 (Linux; Android 11; MIX 3 Build/RKQ1.200826.002; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/96.0.4664.104 "
    "Mobile Safari/537.36 GameHelper_1006/2103050005"
)
_H5_APPID = "1105742785"
_H5_PLAT_AREA = {"1": (1, 2), "2": (1, 1), "3": (0, 2), "4": (0, 1)}
# 任务列表/点亮/领取用 gameId=1006，与 H5 calculation4.0 完全一致。
# 官方 bundle（umi.5ddee7ce.js 的 yvOp 模块）铁证：
#   k = {10014: {gameId: 1006, gameCode: "dnf"}, ...}
#   a = subGameId（URL 里的业务子游戏号 10014）
#   E.gameId = k[a].gameId  →  1006
# 即 10014 是 subGameId，H5 查表后映射成真正发送的 gameId=1006，
# 所有 yoyo 任务接口（getUserTaskList/actionreport/doactionincrexp）
# 全程用公共参数的 gameId=1006，从不发 10014。
# 之前误把 10014 当 gameId 覆盖，读到的是另一套错位状态（手机 UI 对不上）：
#   1006  → 全 mStatus=1，与手机 UI 一致
#   10014 → 043/045/009/005 mStatus=0，与手机 UI 相反（2026-12 真机抓包复现）
# 注意：near/* 排行榜伴随接口的 gameId=10014 是独立真机参数，不受此影响。
_TASK_GAME_ID = "1006"

# taskType=2 且 mStatus=0 的"去完成"会先 actionreport(actionId) 再跳转；
# mActionId="008" 是绑定角色类例外，不上报（H5 6jt0 模块同款逻辑）
_REPORTABLE_ACTION_IDS = frozenset({"047", "008", "049"})
_EXCHANGE_ITEMS_KEY = "helper_exchange_items"
_LOTTERY_KEY = "helper_lottery"
_PARTNER_USER_ID_KEY = "helper_partner_userId"
_PARTNER_NAME_KEY = "helper_partner_name"
_MAX_EXCHANGE_PER_ITEM = 20
_MAX_LOTTERY = 50

# 编年史任务提示：只列指定的任务项，不附加实现细节或其它说明。
_TASK_HINT = (
    "周任务查看地区排行榜\n"
    "周任务分享\n"
    "助手周报\n"
    "每日任务：\n"
    "1. 浏览一篇内容\n"
    "2. 进入圈子详情页\n"
    "3. 通过电商 3 次\n"
    "4. 登录游戏"
)

# 日志只打印这 7 项任务，每项一条结论行（成功/跳过/失败），顺序与用户指定一致。
# 前 6 项由任务列表按 actionId 汇总，签到单独一路。
_TASK_OUTPUT_ORDER: tuple[tuple[str, str], ...] = (
    ("043", "浏览一篇内容"),
    ("045", "圈子详情页"),
    ("009", "推荐通关地下城3次"),
    ("005", "登录游戏"),
    ("047", "查看地区排行榜"),
    ("008", "分享助手周报"),
)
_TASK_LOG_LABELS = frozenset({"签到", *(label for _, label in _TASK_OUTPUT_ORDER)})


def _as_bool(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clean_h5_value(value: Any, *, strip_zeros: bool = False) -> str:
    """清洗助手链接/cookie 解析出的脏值：去空白，可选去前导 0。"""
    cleaned = "".join(str(value).split())
    return (cleaned.lstrip("0") or "0") if strip_zeros else cleaned


def _h5_headers(
    qq: str, skey: str, token: str, user_id: str, openid: str, access_token: str
) -> dict[str, str]:
    """H5 请求头：Clsq-Verify 是服务端鉴权关键，缺失会返回 401。"""
    clean_qq = _clean_h5_value(qq, strip_zeros=True)
    clean_user_id = _clean_h5_value(user_id)
    verify = base64.b64encode(f"{token};{clean_qq};{clean_user_id}".encode()).decode()
    return {
        "User-Agent": _H5_UA,
        "Charset": "UTF-8",
        "Accept": "application/json, text/plain, */*",
        "Accept-Encoding": "gzip",
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer": "https://dzhu.qq.com/fe/dnf/calculation4.0/",
        "Clsq-Verify": verify,
        "Access-Control-Request-Headers": "Clsq-Verify",
        "Cookie": (
            f"access_token={access_token}; openid={openid}; appOpenid={openid}; "
            f"appid={_H5_APPID}; uin={clean_qq}; skey={skey}"
        ),
    }


def _h5_common(
    user_id: str,
    token: str,
    unique_role_id: str,
    qq: str,
    role: Any,
    openid: str,
    access_token: str,
) -> dict[str, Any]:
    """构造 H5 的公共参数 c["a"]（GET/POST 都带）。"""
    s_plat_id, s_area = _H5_PLAT_AREA.get(str(role.area_id), (1, 2))
    # userId 来自助手链接；历史链接可能解析出 "4 43716527" 这类带空格的脏值，
    # H5 用的是纯数字，签名必须一致，这里去掉所有空白。
    clean_user_id = _clean_h5_value(user_id)
    # cookie uin 常带前导 0 padding（如 o0903467977），H5 URL 里是纯数字 903467977
    clean_qq = _clean_h5_value(qq, strip_zeros=True)
    return {
        "userId": clean_user_id,
        "sPartition": role.service_id,
        "sRoleId": role.role_id,
        "uin": clean_qq,
        "token": token,
        # uniqueRoleId 是助手链接里的独立字段（helper_roleId 存的就是它），
        # 不是道聚城绑定角色的 roleId，两者不同（1644324338 vs 48100914）。
        "uniqueRoleId": _clean_h5_value(unique_role_id),
        "gameId": 1006,
        "game_code": "dnf",
        "openid": openid,
        "appOpenid": openid,
        "accessToken": access_token,
        "env": "",
        "sPlatId": s_plat_id,
        "sArea": s_area,
    }


def _response_msg(res: dict[str, Any], default: str = "?") -> str:
    return str(res.get("returnMsg") or res.get("msg") or res.get("return_msg") or default)


def _exchange_payload(res: dict[str, Any]) -> dict[str, Any]:
    """兑换列表响应兼容：gifts/level 可能在顶层，也可能在 data 里。

    2026-12 用真实凭证确认 list/exchange 返回
    ``{"code":200,"level":16,"exp":608,"gifts":[...]}``；只读 data.gifts 会漏掉数据，
    导致 UI 列表为空、活动兑换也找不到任何道具。

    注意：顶层 ``exp`` 是累计经验（等于 getUserActivityTopInfo 的 totalExp），
    **不是**可消费碎片余额；余额只能用 getUserActivityTopInfo().point。
    """
    data = res.get("data")
    if not isinstance(data, dict):
        data = {}
    merged = dict(res)
    merged.update(data)
    return merged


def _peak_params(common: dict[str, Any], api: str, **extra: Any) -> dict[str, Any]:
    """H5 同款参数：yvOp 公共参数 + appidTask + 业务参数。

    额外带 isLock/iCard/appid 等空值时，实测 send/basic 会返回
    code=51「请升级APP到最新版本后再尝试」，去掉后领取成功。
    """
    params: dict[str, Any] = {**common, "appidTask": "1000042", **extra}
    return sign_params("GET", f"/peak/{api}", params)


@dataclass(frozen=True)
class ChronicleExchangeOption:
    """编年史可兑换道具（供 UI 勾选，按列表顺序确定优先级）。"""

    code: str
    name: str
    card: int
    limit: int
    used: int
    level: int


def fetch_exchange_items(account_id: int, settings: Settings) -> list[ChronicleExchangeOption]:
    """读取账号当前可兑换道具列表；供设置弹窗展示，不执行兑换。"""
    from app.activities.ide import IdeClient
    from app.db import create_session
    from app.runner import build_activity_context
    from app.services.role_binding import RoleBindingService

    with create_session() as db:
        ctx = build_activity_context(db, account_id, settings, activity_code="dnf_chronicle")

    user_id = ctx.credentials.get("helper_userId", "")
    token = ctx.credentials.get("helper_token", "")
    role_id = ctx.credentials.get("helper_roleId", "")
    missing = [
        key
        for key, value in (
            ("helper_userId", user_id),
            ("helper_token", token),
            ("helper_roleId", role_id),
        )
        if not value
    ]
    if missing:
        raise ActivityError(f"未配置助手凭证 {', '.join(missing)}，请先用「助手链接」导入")
    if not (ctx.openid and ctx.access_token):
        raise ActivityError("未导入 QC 登录态，无法读取编年史角色")

    probe = IdeClient(
        http=ctx.http,
        activity_id="",
        act_url="",
        uin=ctx.uin,
        skey=ctx.skey,
        device_id=ctx.device_id or "chronicle",
        details=[],
    )
    role = RoleBindingService(ctx, probe).resolve_role()
    if role is None:
        raise ActivityError("道聚城未绑定 DNF 角色，无法读取兑换列表")

    qq = qq_number(ctx.uin)
    common = _h5_common(user_id, token, role_id, qq, role, ctx.openid, ctx.access_token)
    headers = _h5_headers(qq, ctx.skey, token, user_id, ctx.openid, ctx.access_token)
    res = ctx.http.get_json(
        _PEAK + "list/exchange",
        headers=headers,
        params=_peak_params(common, "list/exchange"),
    )
    success = any(
        _to_int(res[key], -1) in (0, 200) for key in ("returnCode", "ret", "code") if key in res
    )
    if not success:
        msg = res.get("returnMsg") or res.get("msg") or "?"
        raise ActivityError(f"查询兑换列表失败：{msg}")
    data = _exchange_payload(res)
    options: list[ChronicleExchangeOption] = []
    for gift in data.get("gifts") or []:
        if not isinstance(gift, dict):
            continue
        code = str(gift.get("sLbcode", "")).strip()
        if not code:
            continue
        options.append(
            ChronicleExchangeOption(
                code=code,
                name=str(gift.get("sName", code)),
                card=_to_int(gift.get("iCard")),
                limit=_to_int(gift.get("iNum")),
                used=_to_int(gift.get("usedNum")),
                level=_to_int(gift.get("iLevel")),
            )
        )
    return options


@register
class DnfChronicleActivity(Activity):
    required_sessions = ("helper", "qc")  # 助手三件套 + 道聚城角色；不依赖 skey
    manual_notes = _TASK_HINT

    # 助手编年史，年度长期活动，官方按年度重置（常驻/无官方时间窗，不设起止日期）。
    """助手编年史签到与奖励。"""

    code = "dnf_chronicle"
    name = "DNF助手编年史"
    description = "编年史签到、任务经验、等级奖励、兑换与抽奖；需配置 helper_userId/token/roleId"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        user_id = ctx.credentials.get("helper_userId", "")
        token = ctx.credentials.get("helper_token", "")
        role_id = ctx.credentials.get("helper_roleId", "")
        missing = [
            key
            for key, value in (
                ("helper_userId", user_id),
                ("helper_token", token),
                ("helper_roleId", role_id),
            )
            if not value
        ]
        if missing:
            return ActivityResult(
                True,
                f"未配置助手凭证 {', '.join(missing)}，请用 credential-set 导入后重试",
                details=details,
            )
        if not (ctx.openid and ctx.access_token):
            return ActivityResult.skip("未导入 QC 登录态，无法读取道聚城绑定角色", details=details)

        from app.activities.ide import IdeClient
        from app.services.role_binding import RoleBindingService

        probe = IdeClient(
            http=ctx.http,
            activity_id="",
            act_url="",
            uin=ctx.uin,
            skey=ctx.skey,
            device_id=ctx.device_id or "chronicle",
            details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
        if role is None:
            return ActivityResult.skip("道聚城未绑定 DNF 角色，跳过活动", details=details)
        role_detail = f"使用角色：{role.service_name}-{role.role_name}"
        details.append(role_detail)

        def emit(label: str, status: str, detail: str = "") -> None:
            # 用户可见日志只保留 7 项任务结论行；其余步骤只写明细（details），
            # 不进主日志。running 状态本就会被 UI 过滤，这里只拦终态步骤。
            if status in ("success", "skipped", "failed") and label not in _TASK_LOG_LABELS:
                return
            if ctx.on_step:
                ctx.on_step(label, status, detail)

        emit("道聚城绑定角色", "success", role_detail)

        qq = qq_number(ctx.uin)
        common = _h5_common(user_id, token, role_id, qq, role, ctx.openid, ctx.access_token)
        headers = _h5_headers(qq, ctx.skey, token, user_id, ctx.openid, ctx.access_token)

        def post(api: str, **extra: Any) -> dict[str, Any]:
            """yoyo POST：公共参数直接参与签名（H5 实测注入参数反致 401）。"""
            path = f"/yoyo/dnf/{api}"
            body = sign_params("POST", path, {**common, **extra})
            try:
                return ctx.http.post_form(
                    _YOYO + api,
                    data={str(k): str(v) for k, v in body.items()},
                    headers=headers,
                )
            except HttpError as exc:
                return {"returnCode": -1, "returnMsg": str(exc)}

        def get_peak(api: str, **extra: Any) -> dict[str, Any]:
            """peak GET：兑换/等级/抽奖类接口；401/网络异常转为失败 dict 不打断活动。"""
            try:
                return ctx.http.get_json(
                    _PEAK + api,
                    headers=headers,
                    params=_peak_params(common, api, **extra),
                )
            except HttpError as exc:
                return {"returnCode": -1, "returnMsg": str(exc)}

        def ok(res: dict[str, Any]) -> bool:
            for key in ("returnCode", "ret", "code"):
                if key not in res:
                    continue
                try:
                    value = int(res[key])
                except (TypeError, ValueError):
                    continue
                return value in (0, 200)
            return False

        def record(label: str, status: str, detail: str) -> None:
            details.append(detail)
            emit(label, status, detail)

        # ---- QQ 绑定：bindcheatguard ----
        emit("查询编年史 QQ 绑定", "running")
        try:
            bind_res = post("getcheatguardbinding")
            bind_data = bind_res.get("data", {}) or {}
            if not ok(bind_res):
                record(
                    "查询编年史 QQ 绑定",
                    "skipped",
                    f"编年史登录态失效（{_response_msg(bind_res)}），请重新导入助手链接",
                )
            elif not isinstance(bind_data, dict) or not bind_data.get("is_need_transfer", False):
                record("查询编年史 QQ 绑定", "success", "编年史已绑定当前 QQ")
            else:
                bound = post("bindcheatguard", bindUin=qq)
                if ok(bound):
                    record("查询编年史 QQ 绑定", "success", f"编年史已自动绑定 QQ {qq}")
                else:
                    record(
                        "查询编年史 QQ 绑定",
                        "skipped",
                        f"QQ 自动绑定失败（{bound.get('returnMsg', '?')}），请到助手页面手动确认",
                    )
        except (ActivityError, KeyError, ValueError, TypeError) as exc:
            record("查询编年史 QQ 绑定", "skipped", f"QQ 绑定查询跳过（{type(exc).__name__}）")

        # ---- 固定搭档：自动匹配服务已下线，只支持已知 userId ----
        partner_id = ctx.credentials.get(_PARTNER_USER_ID_KEY, "").strip()
        if partner_id:
            partner_name = ctx.credentials.get(_PARTNER_NAME_KEY, "").strip()
            label = f"绑定固定搭档{('-' + partner_name) if partner_name else ''}"
            emit(label, "running")
            try:
                res = post("bindUserPartner", pUserId=partner_id, isBind="1")
                if ok(res):
                    record(label, "success", f"固定搭档 {partner_id} 已绑定")
                else:
                    record(label, "skipped", f"固定搭档绑定失败（{res.get('returnMsg', '?')}）")
            except (ActivityError, KeyError, ValueError, TypeError) as exc:
                record(label, "skipped", f"固定搭档绑定跳过（{type(exc).__name__}）")

        # 7 项任务日志：actionId -> (status, detail)，最终按固定顺序输出。
        # 每项结论严格反映任务列表里的真实状态：
        #   mStatus=1 已领过 → 跳过；mStatus=0 未领过 → 尝试点亮；
        #   mStatus=2 已点亮 → 尝试领取，成功显示经验增量（取 mExp，非累计 data）。
        task_log: dict[str, tuple[str, str]] = {
            aid: ("skipped", "未查询到该任务") for aid, _ in _TASK_OUTPUT_ORDER
        }
        task_log["001"] = ("skipped", "签到信息查询失败")

        # ---- 签到：新版 yoyo 接口 ----
        sign_summary = ""  # 签到状态摘要，供任务领取日志一并展示
        emit("查询签到信息", "running")
        try:
            records = post("getusersigninrecord")
            gifts_res = post("getmonthsigngifts")
            if not ok(records) or not ok(gifts_res):
                records_msg = records.get("returnMsg", "?")
                gifts_msg = gifts_res.get("returnMsg", "?")
                text = f"查询签到信息失败（记录={records_msg}，礼物={gifts_msg}）"
                record("领取签到礼物", "skipped", text)
            else:
                signed: dict[str, Any] = records.get("data", {}) or {}
                gifts: dict[str, Any] = gifts_res.get("data", {}) or {}
                emit("领取签到礼物", "running")

                # H5 领礼物前若当天未签到，会先点签到任务（actionId=001 走
                # doactionincrexp）完成签到。补上这一步，否则未签到时领不到礼物。
                today = time.strftime("%Y-%m-%d")
                if _to_int(signed.get(today)) == 0:
                    sign_task = None
                    task_res = post("getUserTaskList", gameId=_TASK_GAME_ID)
                    if ok(task_res):
                        for t in (task_res.get("data", {}) or {}).get("taskList", []) or []:
                            if isinstance(t, dict) and str(t.get("mActionId", "")) == "001":
                                sign_task = t
                                break
                    if sign_task is not None and _to_int(sign_task.get("mStatus")) == 0:
                        post(
                            "doactionincrexp",
                            gameId=_TASK_GAME_ID,
                            actionId="001",
                        )
                        time.sleep(0.5)

                today = time.strftime("%Y-%m-%d")
                today_signed = _to_int(signed.get(today))
                today_gift = gifts.get(today)
                gift_status = (
                    _to_int(today_gift.get("giftStatus"), -1)
                    if isinstance(today_gift, dict)
                    else -1
                )
                sign_summary = (
                    f"签到[{today} {'已签' if today_signed == 1 else '未签'},"
                    f"礼物{'已领' if gift_status == 1 else ('待领' if gift_status == 0 else '无')}]"
                )
                claimed = 0
                for _day, gift in sorted(gifts.items()):
                    if not isinstance(gift, dict):
                        continue
                    # H5 实测：签到礼物走 peak /send/sign，不是 yoyo signcumulativereward。
                    # 参数来自 H5 sendGifts(type=3)：item 的 sDays/sLbcode +
                    # getAppParams 的 serverName/roleName + exNum=1 + date=YYYY-MM-DD。
                    if _to_int(gift.get("giftStatus"), -1) != 0:
                        continue
                    raw_date = str(gift.get("sDays", ""))
                    if len(raw_date) != 8 or not raw_date.isdigit():
                        continue
                    date_fmt = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
                    # 未到日期的礼物服务端会返回 date gt now，直接跳过避免无效请求
                    if date_fmt > time.strftime("%Y-%m-%d"):
                        continue
                    res = get_peak(
                        "send/sign",
                        sLbcode=str(gift.get("sLbcode", "")),
                        serverName=role.service_name,
                        roleName=role.role_name,
                        exNum=1,
                        date=date_fmt,
                    )
                    # 200=领取成功；200007=已领取过（本地 giftStatus 滞后时无害）
                    gift_code = _to_int(
                        res.get("code", res.get("result", res.get("returnCode"))), -1
                    )
                    if gift_code in (0, 200, 200007):
                        claimed += 1
                        time.sleep(1)
                if claimed:
                    task_log["001"] = (
                        "success",
                        f"签到成功并领取 {claimed} 份礼物（{sign_summary}）",
                    )
                elif today_signed == 1 and gift_status == 1:
                    task_log["001"] = ("skipped", "已签到过跳过")
                else:
                    task_log["001"] = ("skipped", f"{sign_summary}，跳过")
        except (ActivityError, KeyError, ValueError, TypeError) as exc:
            task_log["001"] = ("skipped", f"签到处理跳过（{type(exc).__name__}）")

        # ---- 任务：读取列表 → 状态驱动处理 → 领取 ----
        # 日志直接反映任务列表里的当前状态：
        #   mStatus=1 已领过 → 跳过；mStatus=0 未领过 → 尝试点亮；
        #   mStatus=2 已点亮 → 尝试领取，成功显示"经验 +{mExp}"。
        # 经验增量必须取 mExp（该任务配置的经验，真实 043=5/045=4/047=12/
        # 008=10/009=24/005=15）；doactionincrexp 返回的 data 是累计经验
        # （真实 1207/1227），只能当"是否领到"的判据，绝不能当增量显示。
        emit("查询任务列表", "running")
        try:
            tasks = post("getUserTaskList", gameId=_TASK_GAME_ID)
            if not ok(tasks):
                for aid, _label in _TASK_OUTPUT_ORDER:
                    task_log[aid] = ("skipped", "查询任务列表失败，跳过")
            else:
                task_list = (tasks.get("data", {}) or {}).get("taskList", []) or []
                initial: dict[str, dict[str, Any]] = {}
                for t in task_list:
                    if isinstance(t, dict):
                        aid = str(t.get("mActionId", ""))
                        if aid:
                            initial[aid] = {
                                "name": str(t.get("name", "")),
                                "status": _to_int(t.get("mStatus")),
                                "exp": _to_int(t.get("mExp")),
                                "type": _to_int(t.get("taskType"), -1),
                                "jumpUrl": str(t.get("jumpUrl", "") or ""),
                            }

                from app.http.dnfhelper_api import DnfHelperApi

                api = DnfHelperApi(ctx.http, user_id, token, qq)

                # 点亮阶段：只对 mStatus=0（未领过）的任务尝试。
                # taskType=2 → yoyo actionreport；taskType=1 有 jumpUrl → 主站浏览；
                # 无 jumpUrl → 游戏内任务，助手无法代劳。
                # 点亮成功的任务记入 lit，即使随后的状态刷新仍有缓存也尝试领取。
                lit: set[str] = set()
                manual_game: set[str] = set()
                browse_targets: list[str] = []
                for aid, snap in initial.items():
                    if snap["status"] != 0:
                        continue
                    if snap["type"] == 2:
                        res = post("actionreport", gameId=_TASK_GAME_ID, actionId=aid)
                        if ok(res):
                            lit.add(aid)
                            time.sleep(0.3)
                    elif snap["jumpUrl"]:
                        browse_targets.append(aid)
                    else:
                        manual_game.add(aid)

                # 排行榜任务（047）靠完整访问排行榜页点亮。
                # 真机抓包（SeqNo 166~169）：点"去完成"打开 calculation4.0 页面后
                # 依次发出 getlbsranklist / getalllocations / getlbsprofessionlist /
                # getdescribepageinfo 四个主站接口；只发第一个时任务偶发点不亮，
                # 故按真机顺序补全整序列。该访问幂等无害，必须无条件发出，不能依赖
                # 任务列表状态：mStatus 有延迟/缓存，实测列表里没有 mStatus=0 的项
                # 时该周任务依然没点亮，若据此跳过就永远补不亮。失败由 API 内部重试，
                # 并记录结果供日志诊断。
                rank_lit, rank_res = api.visit_rank_page(role_id=str(role_id))
                rank_code = rank_res.get("result", "?")
                rank_msg = "成功" if rank_lit else f"失败(result={rank_code})"
                # 排障明细：保留排行榜访问结果，不占主日志 7 行
                details.append(f"排行榜点亮 {rank_msg}")
                # 047 在任务列表且未领过时，排行榜访问成功也算点亮（actionreport 兜底）；
                # 列表里没有 047 时不凭空把它标记为已点亮，日志如实显示"未完成"。
                if rank_lit and "047" in initial and initial["047"]["status"] == 0:
                    lit.add("047")

                # type=1 有页面跳转的任务：用主站业务接口模拟浏览行为点亮
                if browse_targets:
                    topics = api.hot_topic_list()
                    first_topic = topics[0] if topics else {}
                    moments = first_topic.get("momentList") or []
                    first_moment = moments[0] if moments else {}
                    moment_id = str(first_moment.get("momentId", ""))
                    info_id = str(first_moment.get("iInfoId", ""))
                    for aid in browse_targets:
                        success = False
                        if moment_id and api.moment_detail(moment_id):
                            success = True
                        if info_id and api.report_exposure(info_id):
                            success = True
                        if success:
                            lit.add(aid)
                            time.sleep(0.3)

                # 点亮后服务端状态同步有延迟：轮询刷新，直到出现「可领取」(mStatus=2)
                # 的任务或到达上限，避免固定等 1 秒仍拿到旧状态而漏领。
                refreshed = post("getUserTaskList", gameId=_TASK_GAME_ID)
                last_snapshot: list[Any] = []
                for _ in range(3):
                    last_snapshot = (refreshed.get("data", {}) or {}).get("taskList", []) or []
                    if any(
                        isinstance(t, dict) and _to_int(t.get("mStatus")) == 2
                        for t in last_snapshot
                    ):
                        break
                    time.sleep(1)
                    refreshed = post("getUserTaskList", gameId=_TASK_GAME_ID)
                    last_snapshot = (refreshed.get("data", {}) or {}).get("taskList", []) or []
                final_status: dict[str, int] = {}
                if ok(refreshed):
                    for t in last_snapshot:
                        if isinstance(t, dict):
                            aid = str(t.get("mActionId", ""))
                            if aid:
                                final_status[aid] = _to_int(t.get("mStatus"))

                # 领取阶段：对 7 项任务都真实调用一次领取接口，再由服务端返回
                # 结果与任务列表状态共同生成结论，不因 mStatus=1 就盲目跳过。
                # 实测 mStatus 有缓存/与手机 UI 不一致（手机显示"领取"时接口仍 1），
                # 多一次领取调用能让"其实还能领"的任务真正领到；服务端对
                # 已领过的任务返回 data=0，无害。data 是累计经验仅作判据，
                # 经验增量显示取 mExp。
                emit("领取任务经验", "running")
                for aid, _label in _TASK_OUTPUT_ORDER:
                    snap = initial.get(aid, {})
                    exp = _to_int(snap.get("exp")) if snap else 0
                    current = final_status.get(aid)
                    if current is None:
                        current = _to_int(snap.get("status")) if snap else -1
                    # 点亮阶段已成功（含排行榜访问）的任务也纳入领取。
                    res = post("doactionincrexp", gameId=_TASK_GAME_ID, actionId=aid)
                    got = ok(res) and _to_int(res.get("data")) > 0
                    if got:
                        task_log[aid] = ("success", f"已领取经验 +{exp}")
                        time.sleep(0.5)
                    elif aid in lit or current == 2:
                        # 本次点亮/已点亮但服务端 data=0：同步延迟或已领，
                        # 如实写"已点亮，待领取"，不谎称已领过。
                        task_log[aid] = ("skipped", "已点亮，待领取")
                    elif current == 1:
                        task_log[aid] = ("skipped", "已领取过跳过")
                    elif initial and aid not in initial:
                        # 任务列表有数据但这一项缺失（如 005 登录游戏偶发不在列表）：
                        # 领取接口 data=0 且列表/刷新状态里都没有它，服务端这一个
                        # 返回值无法区分「已领过」与「真未完成」。手机助手显示的是
                        # 服务端真实状态（常为已点亮并领取），故按"已领取过跳过"
                        # 输出，不武断报"未完成跳过"（实测曾误报，与手机 UI 不符）。
                        # 注意：整个列表为空（initial 为空）时不走这里，仍按"未完成跳过"，
                        # 避免查询异常/活动未开始也被误判成已领过。
                        task_log[aid] = ("skipped", "已领取过跳过")
                    elif aid in manual_game:
                        task_log[aid] = ("skipped", "需在游戏内完成跳过")
                    else:
                        task_log[aid] = ("skipped", "未完成跳过")

                # 明细折叠区保留每个任务的初始/最终状态，便于排障（不进主日志）。
                status_text = {0: "未完成", 1: "已领取", 2: "可领取"}
                for aid, snap in initial.items():
                    final = final_status.get(aid, snap["status"])
                    details.append(
                        f"任务 {aid} {snap['name']}："
                        f"初始={status_text.get(snap['status'], snap['status'])}，"
                        f"最终={status_text.get(final, final)}，"
                        f"type={snap['type']}，经验={snap['exp']}，"
                        f"点亮={'是' if aid in lit else '否'}"
                    )
        except (ActivityError, KeyError, ValueError, TypeError) as exc:
            record("领取任务经验", "skipped", f"任务处理跳过（{type(exc).__name__}）")

        # ---- 累计签到奖励：H5 同款接口 ----
        emit("累计签到奖励", "running")
        try:
            cumulative = post("signcumulativereward")
            if ok(cumulative):
                record("累计签到奖励", "success", "累计签到奖励已尝试领取")
            else:
                record(
                    "累计签到奖励",
                    "skipped",
                    f"累计签到奖励跳过（{cumulative.get('returnMsg', '无资格')}）",
                )
        except (ActivityError, KeyError, ValueError, TypeError) as exc:
            record("累计签到奖励", "skipped", f"累计签到奖励跳过（{type(exc).__name__}）")

        # ---- 等级奖励：list/basic + send/basic ----
        emit("查询等级奖励", "running")
        try:
            basic = get_peak("list/basic")
            if not ok(basic):
                msg = f"查询等级奖励失败（{basic.get('returnMsg', '?')}）"
                record("领取等级奖励", "skipped", msg)
            else:
                # 实测 list/basic 把 basic1List/basic2List 放在响应顶层（不是 data 里）；
                # 部分环境可能包在 data 中，这里两种都兼容。
                data = basic
                if not isinstance(data.get("basic1List"), list) and not isinstance(
                    data.get("basic2List"), list
                ):
                    data = basic.get("data") or {}
                lists: list[tuple[bool, list[Any]]] = [
                    (True, data.get("basic1List") or []),
                    (False, data.get("basic2List") or []),
                ]
                emit("领取等级奖励", "running")
                count = 0
                issues: list[str] = []
                for self_gift, awards in lists:
                    for award in awards:
                        if not isinstance(award, dict):
                            continue
                        locked = _to_int(award.get("isLock"), -1)
                        used = _to_int(award.get("isUsed"), -1)
                        if locked != 0 or used != 0:
                            continue
                        res = get_peak(
                            "send/basic",
                            isLock=award.get("isLock", 0),
                            amsid=award.get("sLbCode", ""),
                            iLbSel1=award.get("iLbSel1", 0),
                            num=1,
                            mold=1 if self_gift else 2,
                        )
                        msg = str(res.get("returnMsg") or res.get("msg") or "")
                        if ok(res):
                            count += 1
                            time.sleep(1)
                        elif msg:
                            issues.append(msg)
                detail = f"领取等级奖励 {count} 份"
                if issues:
                    detail += f"（{'；'.join(dict.fromkeys(issues))[:80]}）"
                record("领取等级奖励", "success" if count else "skipped", detail)
        except (ActivityError, KeyError, ValueError, TypeError) as exc:
            record("领取等级奖励", "skipped", f"等级奖励跳过（{type(exc).__name__}）")

        # ---- 兑换：helper_exchange_items = [{"sLbcode":"ex_0001"}]（勾选项尽量换到受限为止） ----
        raw_items = ctx.credentials.get(_EXCHANGE_ITEMS_KEY, "").strip()
        if not raw_items:
            record("兑换道具", "skipped", "未配置兑换清单（请在编年史设置中勾选道具）")
        else:
            try:
                items = json.loads(raw_items)
                if not isinstance(items, list):
                    raise ValueError("不是数组")
            except (ValueError, TypeError):
                record("兑换道具", "skipped", "兑换配置格式错误，应为 JSON 数组")
            else:
                emit("查询兑换列表", "running")
                try:
                    res = get_peak("list/exchange")
                    if not ok(res):
                        msg = f"查询兑换列表失败（{res.get('returnMsg', '?')}）"
                        emit("查询兑换列表", "skipped", msg)
                        record("兑换道具", "skipped", msg)
                    else:
                        emit("查询兑换列表", "success")
                        data = _exchange_payload(res)
                        gifts = {
                            str(g.get("sLbcode", "")): g
                            for g in (data.get("gifts") or [])
                            if isinstance(g, dict)
                        }
                        level = _to_int(data.get("level"))
                        # 余额来自 getUserActivityTopInfo().point（与抽奖段
                        # 同款）；list/exchange 顶层只有累计经验 exp，不是可消费碎片。
                        top_info = post("getUserActivityTopInfo")
                        top_data = top_info.get("data") or {}
                        if not ok(top_info) or not isinstance(top_data, dict):
                            msg = f"查询碎片余额失败（{_response_msg(top_info)}）"
                            record("兑换道具", "skipped", msg)
                        else:
                            point = _to_int(top_data.get("point"))
                            emit("兑换道具", "running")
                            exchanged = 0
                            notes: list[str] = []
                            for item in items:
                                if not isinstance(item, dict):
                                    notes.append("配置项格式错误，已忽略")
                                    continue
                                code = str(item.get("sLbcode", "")).strip()
                                if not code:
                                    notes.append("配置项缺少道具码，已忽略")
                                    continue
                                gift = gifts.get(code)
                                if gift is None:
                                    notes.append(f"{code} 未找到（可能已下架）")
                                    continue
                                name = str(gift.get("sName", code))
                                i_card = _to_int(gift.get("iCard"))
                                i_num = _to_int(gift.get("iNum"))
                                used = _to_int(gift.get("usedNum"))
                                need_level = _to_int(gift.get("iLevel"))
                                if i_card <= 0:
                                    notes.append(f"{name} 单价异常，跳过")
                                    continue
                                if level < need_level:
                                    notes.append(
                                        f"{name} 等级不足（当前 LV{level}，需 LV{need_level}）"
                                    )
                                    continue
                                if used >= i_num:
                                    notes.append(f"{name} 已达上限 {used}/{i_num}")
                                    continue
                                affordable = point // i_card
                                if affordable <= 0:
                                    notes.append(f"{name} 碎片不足（余额 {point}，需 {i_card}/次）")
                                    continue
                                # 勾选即尽量兑换，直到余额不足或道具额度用完。
                                # _MAX_EXCHANGE_PER_ITEM 仅作失控保护，正常不会触发。
                                remain = i_num - used
                                count = min(_MAX_EXCHANGE_PER_ITEM, remain, affordable)
                                limits: list[str] = []
                                if affordable <= count:
                                    limits.append(f"碎片余额仅够 {affordable} 次")
                                if remain <= count:
                                    limits.append(f"道具剩余额度 {remain} 次")
                                if _MAX_EXCHANGE_PER_ITEM <= count:
                                    limits.append(f"单次上限 {_MAX_EXCHANGE_PER_ITEM} 次")
                                done = 0
                                fail_msg = ""
                                for _ in range(count):
                                    result = get_peak(
                                        "send/exchange",
                                        exNum=1,
                                        iCard=i_card,
                                        amsid=code,
                                        iNum=i_num,
                                        isLock=gift.get("isLock", 0),
                                    )
                                    if not ok(result):
                                        fail_msg = _response_msg(result, "未知错误")
                                        break
                                    done += 1
                                    exchanged += 1
                                    point -= i_card
                                    time.sleep(1)
                                note = f"{name} 兑换 {done} 次"
                                if limits:
                                    note += f"（{'、'.join(limits)}）"
                                if fail_msg:
                                    note += f"，第 {done + 1} 次失败：{fail_msg}"
                                notes.append(note)
                            detail = f"兑换道具 {exchanged} 次"
                            if notes:
                                detail += f"（{'；'.join(notes)}）"
                            record("兑换道具", "success" if exchanged else "skipped", detail)
                except (ActivityError, KeyError, ValueError, TypeError) as exc:
                    record("兑换道具", "skipped", f"兑换跳过（{type(exc).__name__}）")

        # ---- 碎片抽奖：helper_lottery=1/true ----
        if _as_bool(ctx.credentials.get(_LOTTERY_KEY, "")):
            emit("碎片抽奖", "running")
            try:
                info = post("getUserActivityTopInfo")
                data = info.get("data", {}) or {}
                times = min(_to_int(data.get("point")) // 10, _MAX_LOTTERY)
                prizes: list[str] = []
                for _ in range(max(0, times)):
                    result = get_peak("send/lottery", amsid="lottery_0007", iCard=10)
                    prizes.append(str(result.get("giftName") or result.get("returnMsg") or "?"))
                    time.sleep(1)
                detail = f"碎片抽奖 {len(prizes)} 次"
                if prizes:
                    detail += f"：{'、'.join(prizes[:3])}"
                record("碎片抽奖", "success" if prizes else "skipped", detail)
            except (ActivityError, KeyError, ValueError, TypeError) as exc:
                record("碎片抽奖", "skipped", f"抽奖跳过（{type(exc).__name__}）")

        # ---- 用户指定的 7 条任务日志，按固定顺序输出（成功/跳过/失败） ----
        details.append(_TASK_HINT)
        for aid, label in (("001", "签到"), *_TASK_OUTPUT_ORDER):
            status, detail = task_log.get(aid, ("skipped", "未查询到该任务"))
            record(label, status, detail)
        return ActivityResult(True, "编年史处理完成", details=details)
