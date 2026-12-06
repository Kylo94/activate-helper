"""DNF 助手编年史（Python 适配器）。

走 dzhu.qq.com/yoyo/dnf/ 的 POST 接口，共用 HMAC-SHA1 签名。
需要用户手工配置助手三件套（userId/token/uniqueRoleId，抓包获取，
与旧版 djc_helper 相同的配置方式）。

接口迁移说明（2026-12）：旧版签到走的 peak GET 接口（/peak/list/sign、
/peak/send/sign）已废弃，恒返回 401 `api sig verification failed`。
2025-06 版助手 H5 已把签到改为 yoyo POST 接口，签名算法与密钥均未变更。

可脚本化：签到/礼物、任务经验领取、等级奖励、兑换、碎片抽奖、QQ 绑定、
固定搭档绑定。不可脚本化：助手签到/浏览类任务与游戏内行为任务（需手动或
auto.js），以及作者匹配服务已下线的自动匹配搭档。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError
from app.activities.registry import register
from app.chronicle_sign import sign_params
from app.config import Settings
from app.http.tencent import qq_number

_YOYO = "https://dzhu.qq.com/yoyo/dnf/"
_PEAK = "https://dzhu.qq.com/peak/"
# 原工程 peak GET 模板里的空参数，签名时必须带上
_PEAK_TEMPLATE_KEYS = (
    "openid", "isLock", "amsid", "iLbSel1", "num", "mold", "exNum", "iCard", "iNum",
    "date_chronicle_sign_in", "accessToken", "appOpenid", "appid",
)

# 原工程实测：只有周任务能靠 actionreport 点亮；其余上报返回假成功但状态不变
_REPORTABLE_ACTION_IDS = frozenset({"047", "008", "049"})
_EXCHANGE_ITEMS_KEY = "helper_exchange_items"
_LOTTERY_KEY = "helper_lottery"
_PARTNER_USER_ID_KEY = "helper_partner_userId"
_PARTNER_NAME_KEY = "helper_partner_name"
_MAX_EXCHANGE_PER_ITEM = 20
_MAX_LOTTERY = 50


def _as_bool(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _peak_params(common: dict[str, Any], api: str, **extra: Any) -> dict[str, Any]:
    params: dict[str, Any] = {
        **common,
        "appidTask": "1000042",
        **{key: "" for key in _PEAK_TEMPLATE_KEYS},
        **extra,
    }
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
    from app.http.tencent import build_headers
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
        http=ctx.http, activity_id="", act_url="", uin=ctx.uin,
        skey=ctx.skey, device_id=ctx.device_id or "chronicle", details=[],
    )
    role = RoleBindingService(ctx, probe).resolve_role()
    if role is None:
        raise ActivityError("道聚城未绑定 DNF 角色，无法读取兑换列表")

    qq = qq_number(ctx.uin)
    common: dict[str, Any] = {
        "userId": user_id,
        "sPartition": role.service_id,
        "sRoleId": role.role_id,
        "uin": qq,
        "toUin": qq,
        "token": token,
        "uniqueRoleId": role_id,
        "gameId": 1006,
        "game_code": "dnf",
        "cGameId": 1006,
    }
    headers = build_headers(ctx.uin, ctx.skey, ctx.device_id or "chronicle")
    res = ctx.http.get_json(
        _PEAK + "list/exchange",
        headers=headers,
        params=_peak_params(common, "list/exchange"),
    )
    success = any(
        _to_int(res[key], -1) in (0, 200)
        for key in ("returnCode", "ret", "code")
        if key in res
    )
    if not success:
        msg = res.get("returnMsg") or res.get("msg") or "?"
        raise ActivityError(f"查询兑换列表失败：{msg}")
    data = res.get("data", {}) or {}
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
    """助手编年史签到与奖励。"""

    code = "dnf_chronicle"
    name = "DNF助手编年史"
    description = (
        "编年史签到、任务经验、等级奖励、兑换与抽奖；"
        "需配置 helper_userId/token/roleId"
    )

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
        from app.http.tencent import build_headers
        from app.services.role_binding import RoleBindingService

        probe = IdeClient(
            http=ctx.http, activity_id="", act_url="", uin=ctx.uin,
            skey=ctx.skey, device_id=ctx.device_id or "chronicle", details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
        if role is None:
            return ActivityResult.skip("道聚城未绑定 DNF 角色，跳过活动", details=details)
        role_detail = f"使用角色：{role.service_name}-{role.role_name}"
        details.append(role_detail)

        def emit(label: str, status: str, detail: str = "") -> None:
            if ctx.on_step:
                ctx.on_step(label, status, detail)

        emit("道聚城绑定角色", "success", role_detail)

        qq = qq_number(ctx.uin)
        common: dict[str, Any] = {
            "userId": user_id,
            "sPartition": role.service_id,
            "sRoleId": role.role_id,
            "uin": qq,
            "toUin": qq,
            "token": token,
            "uniqueRoleId": role_id,
            "gameId": 1006,
            "game_code": "dnf",
            "cGameId": 1006,
        }
        headers = build_headers(ctx.uin, ctx.skey, ctx.device_id or "chronicle")

        def post(api: str, **extra: Any) -> dict[str, Any]:
            """新版 yoyo POST 接口：签名后以表单提交。"""
            path = f"/yoyo/dnf/{api}"
            body = sign_params("POST", path, {**common, **extra})
            return ctx.http.post_form(
                _YOYO + api,
                data={str(k): str(v) for k, v in body.items()},
                headers=headers,
            )

        def get_peak(api: str, **extra: Any) -> dict[str, Any]:
            """原工程 peak GET：兑换/等级/抽奖类接口仍走这条签名链路。"""
            return ctx.http.get_json(
                _PEAK + api,
                headers=headers,
                params=_peak_params(common, api, **extra),
            )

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

        # ---- QQ 绑定：原工程 bindcheatguard ----
        emit("查询编年史 QQ 绑定", "running")
        try:
            bind_res = post("getcheatguardbinding")
            bind_data = bind_res.get("data", {}) or {}
            if not isinstance(bind_data, dict) or not bind_data.get("is_need_transfer", False):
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

        # ---- 签到：新版 yoyo 接口 ----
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
                claimed = 0
                for day, gift in sorted(gifts.items()):
                    if not isinstance(gift, dict):
                        continue
                    # signStatus=1 表示当天已签到；giftStatus=0 表示礼物未领取
                    if _to_int(signed.get(day)) != 1:
                        continue
                    if _to_int(gift.get("giftStatus"), -1) != 0:
                        continue
                    res = post(
                        "signcumulativereward",
                        sDays=str(gift.get("sDays", "")),
                        sLbcode=str(gift.get("sLbcode", "")),
                        num=1,
                    )
                    if ok(res):
                        claimed += 1
                        time.sleep(1)
                record(
                    "领取签到礼物",
                    "success" if claimed else "skipped",
                    f"领取签到礼物 {claimed} 份",
                )
        except (ActivityError, KeyError, ValueError, TypeError) as exc:
            record("领取签到礼物", "skipped", f"签到处理跳过（{type(exc).__name__}）")

        # ---- 任务经验：只上报真正有效的周任务，所有可领任务都尝试领取 ----
        emit("查询任务列表", "running")
        try:
            tasks = post("getUserTaskList")
            if not ok(tasks):
                record("领取任务经验", "skipped", "查询任务列表失败，跳过任务经验")
            else:
                task_list = (tasks.get("data", {}) or {}).get("taskList", []) or []
                reported = 0
                for task in task_list:
                    if not isinstance(task, dict) or _to_int(task.get("mStatus")) != 0:
                        continue
                    action_id = str(task.get("mActionId", ""))
                    if action_id in _REPORTABLE_ACTION_IDS:
                        post("actionreport", actionId=action_id)
                        reported += 1
                emit("领取任务经验", "running")
                gained = 0
                for task in task_list:
                    if not isinstance(task, dict) or _to_int(task.get("mStatus")) not in (0, 2):
                        continue
                    action_id = str(task.get("mActionId", ""))
                    if not action_id:
                        continue
                    res = post("doactionincrexp", actionId=action_id)
                    exp_value = res.get("data")
                    exp_gained = _to_int(exp_value) if isinstance(exp_value, (int, str)) else 0
                    if ok(res) or exp_gained > 0:
                        gained += 1
                        time.sleep(1)
                record(
                    "领取任务经验",
                    "success" if gained else "skipped",
                    f"领取任务经验 {gained} 项；上报有效周任务 {reported} 项",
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
                data = basic.get("data", {}) or {}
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

        # ---- 兑换：helper_exchange_items = [{"sLbcode":"ex_0001","count":2}] ----
        raw_items = ctx.credentials.get(_EXCHANGE_ITEMS_KEY, "").strip()
        if raw_items:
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
                        record("兑换道具", "skipped", msg)
                    else:
                        data = res.get("data", {}) or {}
                        gifts = {
                            str(g.get("sLbcode", "")): g
                            for g in (data.get("gifts") or [])
                            if isinstance(g, dict)
                        }
                        level = _to_int(data.get("level"))
                        point = _to_int(data.get("point"))
                        emit("兑换道具", "running")
                        exchanged = 0
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            code = str(item.get("sLbcode", ""))
                            gift = gifts.get(code)
                            if gift is None:
                                details.append(f"未找到兑换项 {code}")
                                continue
                            i_card = _to_int(gift.get("iCard"))
                            i_num = _to_int(gift.get("iNum"))
                            used = _to_int(gift.get("usedNum"))
                            if i_card <= 0 or level < _to_int(gift.get("iLevel")) or used >= i_num:
                                continue
                            wanted = min(
                                _to_int(item.get("count"), 1),
                                _MAX_EXCHANGE_PER_ITEM,
                                i_num - used,
                                point // i_card,
                            )
                            for _ in range(max(0, wanted)):
                                result = get_peak(
                                    "send/exchange",
                                    exNum=1,
                                    iCard=i_card,
                                    amsid=code,
                                    iNum=i_num,
                                    isLock=gift.get("isLock", 0),
                                )
                                if not ok(result):
                                    break
                                exchanged += 1
                                point -= i_card
                                time.sleep(1)
                        status = "success" if exchanged else "skipped"
                        record("兑换道具", status, f"兑换道具 {exchanged} 次")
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

        record(
            "手动任务提示",
            "skipped",
            "助手签到/浏览类任务与游戏内行为任务需手动完成（可用 auto.js）",
        )
        return ActivityResult(True, "编年史处理完成", details=details)
