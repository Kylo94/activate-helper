"""荣耀镖局（心悦战场 WPE 通道）。

与 ``xinyue_app`` 的抓包密文回放是两条完全不同的链路：本活动走
``agw.xinyue.qq.com`` 的 WPE 明文接口，只需要心悦票据 ``xy_openid``/``xy_token``
和道聚城绑定角色，**不需要任何抓包密文**。

流程对齐旧版 djc_helper：维护检测 → 组队（可选）→ 三档运镖 → 队伍幸运加成
→ 抽奖券抽奖 → 任务状态查询。

组队模式由扩展凭证 ``xy_team_mode`` 控制：
- 未设置 / ``off``：只做个人运镖，不碰队伍（默认）；
- ``manual``：用 ``xy_team_code`` 里保存的队伍 ID 互组（推荐，纯官方接口）；
- ``auto``：旧版作者的第三方匹配服务器（默认不启用，需显式确认风险）。

频率控制：组队查询 flow 有约 1.8 秒的服务端限频，抽奖每轮间隔 3 秒。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.core.timeutil import now_in_tz

_WPE_URL = "https://agw.xinyue.qq.com/amp2.WPESrv/WPEIndex"
_GET_BIND_ROLE_URL = "https://agw.xinyue.qq.com/amp2.RoleSrv/GetBindRole"
_BIND_ROLE_URL = "https://agw.xinyue.qq.com/amp2.RoleSrv/BindRole"
_GIFT_RECORD_URL = "https://agw.xinyue.qq.com/amp2.MrmsSrv/GetGiftRecord"
_APPID = "101478665"

_FLOW_MAINTENANCE = 131143
_FLOW_LEVEL = 131053
_FLOW_SCORE = 131049
_FLOW_TICKET = 131051
_FLOW_ESCORT_HIGH = 131323
_FLOW_ESCORT_MID = 131322
_FLOW_ESCORT_LOW = 131305
_FLOW_TEAM_BONUS = 131432
_FLOW_LOTTERY = 131324
_FLOW_MY_TASKS = ((131664, "初"), (131665, "中"), (131666, "高"))
_FLOW_TEAM_TASKS = ((131667, "初"), (131669, "中"), (131670, "高"))

_FLOW_MY_TEAM_ID = 131104
_FLOW_TEAM_INFO = 131111
_FLOW_TEAM_BY_ID = 131114
_FLOW_JOIN_TEAM = 131113
_FLOW_CREATE_TEAM = 131103
_SLOW_FLOWS = {_FLOW_MY_TEAM_ID, _FLOW_TEAM_BY_ID}

_ESCORTS = (
    (_FLOW_ESCORT_HIGH, "高级运镖", "消耗疲劳100点"),
    (_FLOW_ESCORT_MID, "中级运镖", "消耗疲劳50点"),
    (_FLOW_ESCORT_LOW, "初级运镖", "在线30分钟"),
)

_ALREADY_DONE_WORDS = (
    "已领取", "已发放", "已结算", "已达上限", "上限",
    "已经取过", "取过一次", "已经领过", "已完成", "今日已",
)
_SPEED_LIMIT_WORDS = ("操作过于频繁", "请求过快")
_NO_TEAM_WORDS = ("请先组队", "没有队伍", "未加入队伍", "队伍不存在")
_ESCORT_AWARD_IDS = {"4748214", "4748279", "4748280"}

# 旧版作者的第三方匹配服务；仅 xy_team_mode=auto 时使用
_DEFAULT_MATCH_SERVER = "http://101.43.54.94:8439"


def _parse_data(data: Any) -> dict[str, Any]:
    if isinstance(data, dict):
        return data
    if isinstance(data, str):
        try:
            parsed = json.loads(data)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _b64(text: str) -> str:
    import base64

    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _emit(ctx: ActivityContext, label: str, status: str, detail: str = "") -> None:
    if ctx.on_step:
        ctx.on_step(label, status, detail)


def count_recent_escort_awards(
    records: list[dict[str, Any]], now: datetime
) -> int:
    """统计最近两周（不含本周）的运镖令奖励数量，用于旧版自动匹配的满勤门槛。"""
    monday = now - timedelta(days=now.weekday())
    start = monday - timedelta(days=14)
    count = 0
    for record in records:
        gift_time = str(record.get("gift_time") or "")
        if not gift_time:
            continue
        try:
            taken = datetime.strptime(gift_time[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if start <= taken < monday:
            gift_id = str(record.get("gift_id") or "")
            gift_name = str(record.get("gift_name") or "")
            if gift_id in _ESCORT_AWARD_IDS or "运镖令" in gift_name:
                count += 1
    return count


@register
class XinyueEscortActivity(Activity):
    """荣耀镖局：三档运镖、队伍加成、抽奖与组队。"""

    code = "xinyue_escort"
    name = "荣耀镖局"
    description = (
        "心悦战场 WPE 通道：运镖/加成/抽奖/组队；"
        "需 xy_openid/xy_token + 道聚城绑定角色，无需抓包密文"
    )

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        openid = ctx.credentials.get("xy_openid", "")
        token = ctx.credentials.get("xy_token", "")
        if not (openid and token):
            return ActivityResult(
                False,
                "未配置心悦票据 xy_openid/xy_token，请先完成心悦扫码登录",
                details=details,
                category=ErrorKind.LOGIN_INVALID.value,
            )
        if not (ctx.openid and ctx.access_token):
            return ActivityResult(
                False,
                "未导入 QC 登录态，无法读取道聚城绑定角色",
                details=details,
                category=ErrorKind.LOGIN_INVALID.value,
            )

        from app.activities.ide import IdeClient
        from app.services.role_binding import RoleBindingService

        probe = IdeClient(
            http=ctx.http, activity_id="", act_url="", uin=ctx.uin,
            skey=ctx.skey, device_id=ctx.device_id or "xinyue", details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
        if role is None:
            return ActivityResult.skip("道聚城未绑定 DNF 角色，跳过荣耀镖局", details=details)

        role_dict: dict[str, Any] = {
            "game_open_id": ctx.uin.lstrip("oOdD"),
            "game_app_id": "",
            "area_id": int(role.service_id or 0),
            "plat_id": 2,
            "partition_id": int(role.service_id or 0),
            "partition_name": _b64(role.service_name),
            "role_id": role.role_id,
            "role_name": _b64(role.role_name),
            "device": "pc",
            "flag": 0,
        }
        details.append(f"使用角色：{role.service_name}-{role.role_name}")
        _emit(ctx, "道聚城绑定角色", "success", f"{role.service_name}-{role.role_name}")

        headers = {
            "t-account-type": "qc",
            "t-mode": "true",
            "t-appid": _APPID,
            "t-openid": openid,
            "t-access-token": token,
            "Content-Type": "application/json",
        }

        def wpe(
            flow_id: int,
            label: str,
            p_num: int = 1,
            *,
            extra: dict[str, Any] | None = None,
            check_business: bool = True,
        ) -> dict[str, Any]:
            if flow_id in _SLOW_FLOWS:
                time.sleep(2)
            data: dict[str, Any] = {
                "pNum": p_num,
                "ceiba_plat_id": "ios",
                "user_attach": json.dumps(
                    {"nickName": quote(role.role_name)}, ensure_ascii=False
                ),
                "cExtData": {},
            }
            if extra:
                data.update(extra)
            payload = {
                "biz_id": "tgclub",
                "act_id": "15488",
                "flow_id": flow_id,
                "role": role_dict,
                "data": json.dumps(data, ensure_ascii=False),
            }
            res = ctx.http.post_json(_WPE_URL, json=payload, headers=headers)
            outer_msg = str(res.get("msg", ""))
            if str(res.get("ret", "-1")) != "0":
                raise ActivityError(
                    f"{label}失败: {outer_msg}", kind=ErrorKind.SERVER, details=details
                )
            inner = _parse_data(res.get("data"))
            if "正在维护" in outer_msg or "正在维护" in str(inner.get("msg") or ""):
                raise ActivityError(
                    f"{label}失败: {outer_msg or inner.get('msg')}",
                    kind=ErrorKind.SERVER,
                    details=details,
                )
            if not check_business:
                return res
            if any(word in outer_msg for word in _SPEED_LIMIT_WORDS) or any(
                word in str(inner.get("msg") or "") for word in _SPEED_LIMIT_WORDS
            ):
                raise ActivityError(
                    f"{label}失败: {outer_msg or inner.get('msg')}",
                    kind=ErrorKind.SERVER,
                    details=details,
                )
            inner_ret = inner.get("ret")
            if inner_ret is not None and str(inner_ret) != "0":
                text = str(inner.get("msg") or outer_msg or f"ret={inner_ret}")
                raise ActivityError(
                    f"{label}失败: {text}", kind=ErrorKind.SERVER, details=details
                )
            return res

        def query_int(flow_id: int, label: str, key: str = "value") -> int:
            try:
                res = wpe(flow_id, f"查询 {label}")
                inner = _parse_data(res.get("data"))
                return int(inner.get(key, inner.get("remain", 0)) or 0)
            except (ActivityError, ValueError, TypeError, KeyError):
                return 0

        # 维护检测：131143 同时承担维护检测与返利，暂无返利不算异常
        try:
            wpe(_FLOW_MAINTENANCE, "维护检测", check_business=False)
            _emit(ctx, "维护检测", "success", "活动正常")
        except ActivityError as exc:
            if "正在维护" in str(exc):
                _emit(ctx, "维护检测", "skipped", "活动维护中")
                return ActivityResult.skip("心悦战场正在维护，跳过", details=details)
            details.append(f"维护检测异常（{str(exc)[:60]}）")
            _emit(ctx, "维护检测", "skipped", str(exc)[:60])

        # 组队（可选）
        self._try_team(ctx, wpe, details)

        # 三档运镖
        for flow_id, label, condition in _ESCORTS:
            _emit(ctx, label, "running")
            try:
                wpe(flow_id, label)
                detail = f"{label}已发起（{condition}）"
                status = "success"
            except ActivityError as exc:
                text = str(exc)
                if any(word in text for word in _ALREADY_DONE_WORDS):
                    detail = f"{label}今日已完成，跳过"
                    status = "skipped"
                elif any(word in text for word in _NO_TEAM_WORDS):
                    detail = f"{label}未满足组队条件，跳过（{text[:60]}）"
                    status = "skipped"
                else:
                    detail = f"{label}未成功（{text[:60]}）"
                    status = "failed"
            details.append(detail)
            _emit(ctx, label, status, detail)

        # 队伍三次运镖幸运加成
        _emit(ctx, "队伍幸运加成", "running")
        try:
            wpe(_FLOW_TEAM_BONUS, "队伍幸运加成")
            bonus_detail = "队伍幸运加成已领取"
            bonus_status = "success"
        except ActivityError as exc:
            text = str(exc)
            if any(word in text for word in _ALREADY_DONE_WORDS + _NO_TEAM_WORDS):
                bonus_detail = f"队伍幸运加成跳过（{text[:60]}）"
                bonus_status = "skipped"
            else:
                bonus_detail = f"队伍幸运加成未成功（{text[:60]}）"
                bonus_status = "failed"
        details.append(bonus_detail)
        _emit(ctx, "队伍幸运加成", bonus_status, bonus_detail)

        # 抽奖券抽奖
        ticket = query_int(_FLOW_TICKET, "抽奖次数", "remain")
        details.append(f"剩余抽奖次数：{ticket}")
        _emit(ctx, "抽奖次数", "success" if ticket else "skipped", f"剩余 {ticket} 次")
        for idx in range(min(ticket, 100)):
            _emit(ctx, f"第{idx + 1}次抽奖", "running")
            try:
                wpe(_FLOW_LOTTERY, f"第{idx + 1}次抽奖")
                detail = f"第{idx + 1}次抽奖已执行"
                status = "success"
            except ActivityError as exc:
                text = str(exc)
                if any(word in text for word in _NO_TEAM_WORDS):
                    detail = f"抽奖中止：{text[:60]}"
                    status = "skipped"
                    details.append(detail)
                    _emit(ctx, f"第{idx + 1}次抽奖", status, detail)
                    break
                detail = f"第{idx + 1}次抽奖未成功（{text[:60]}）"
                status = "failed"
            details.append(detail)
            _emit(ctx, f"第{idx + 1}次抽奖", status, detail)
            time.sleep(3)

        # 任务状态：自己 + 队友
        mine = self._task_summary(wpe, _FLOW_MY_TASKS)
        teammate = self._task_summary(wpe, _FLOW_TEAM_TASKS)
        summary = f"任务状态：{mine}(自己)|{teammate}(队友)"
        details.append(summary)
        _emit(ctx, "任务状态", "success", summary)

        return ActivityResult(True, "荣耀镖局处理完成", details=details)

    def _task_summary(
        self,
        wpe: Callable[..., dict[str, Any]],
        tasks: tuple[tuple[int, str], ...],
    ) -> str:
        done: list[str] = []
        for flow_id, label in tasks:
            try:
                res = wpe(flow_id, f"查询任务 {label}", check_business=False)
                inner = _parse_data(res.get("data"))
                if str(inner.get("ret")) == "0" and int(inner.get("remain", 0) or 0) > 0:
                    done.append(label)
            except (ActivityError, ValueError, TypeError):
                continue
        return "".join(done) or "无"

    def _try_team(
        self,
        ctx: ActivityContext,
        wpe: Callable[..., dict[str, Any]],
        details: list[str],
    ) -> None:
        mode = ctx.credentials.get("xy_team_mode", "off").strip().lower()
        if mode not in {"manual", "auto"}:
            return

        if mode == "auto":
            if not self._auto_match_eligible(ctx, details):
                return
            self._join_via_match_server(ctx, wpe, details)
            return

        # manual：已有队伍则复用；否则按配置的队伍 ID 加入，失败则自己建队
        team_id = ""
        try:
            res = wpe(_FLOW_MY_TEAM_ID, "查询我的队伍ID", check_business=False)
            inner = _parse_data(res.get("data"))
            team_id = str(inner.get("code") or "")
        except ActivityError:
            team_id = ""
        if team_id:
            detail = f"当前已有队伍 {team_id}，跳过组队"
            details.append(detail)
            _emit(ctx, "组队", "skipped", detail)
            return

        wanted = ctx.credentials.get("xy_team_code", "").strip()
        if wanted:
            try:
                info = _parse_data(
                    wpe(_FLOW_TEAM_BY_ID, "查询目标队伍", extra={"teamCode": wanted}).get("data")
                )
                team = info.get("teamInfo") or {}
                if str(team.get("teamCode") or "") == wanted:
                    joined = _parse_data(
                        wpe(
                            _FLOW_JOIN_TEAM,
                            "加入队伍",
                            extra={"invitationCode": wanted},
                        ).get("data")
                    )
                    if joined.get("teamInfo"):
                        detail = f"已加入队伍 {wanted}"
                        details.append(detail)
                        _emit(ctx, "组队", "success", detail)
                        return
            except ActivityError as exc:
                details.append(f"加入队伍 {wanted} 失败（{str(exc)[:60]}）")
        else:
            details.append("未配置 xy_team_code，将尝试创建队伍")

        try:
            wpe(_FLOW_CREATE_TEAM, "创建队伍", extra={"team_name": "DNF"})
        except ActivityError as exc:
            detail = f"创建队伍失败（{str(exc)[:60]}）"
            details.append(detail)
            _emit(ctx, "组队", "failed", detail)
            return
        # 创建后查询 ID 有独立限频（约 1.8s），查询失败不代表队伍没建成
        new_id = ""
        try:
            res = wpe(_FLOW_MY_TEAM_ID, "查询新建队伍ID", check_business=False)
            new_id = str(_parse_data(res.get("data")).get("code") or "")
        except ActivityError as exc:
            details.append(f"新建队伍 ID 查询延迟（{str(exc)[:40]}），稍后重试")
        detail = (
            f"已创建队伍 {new_id}"
            if new_id
            else "已发起创建队伍，ID 查询受限于服务端频率，请稍后在心悦页面确认"
        )
        detail += "，可把该 ID 填入队友的 xy_team_code"
        details.append(detail)
        _emit(ctx, "组队", "success", detail)

    def _auto_match_eligible(self, ctx: ActivityContext, details: list[str]) -> bool:
        """旧版自动匹配门槛：最近两周运镖令奖励不少于 6 次。"""
        headers = {
            "t-account-type": "qc",
            "t-mode": "true",
            "t-appid": _APPID,
            "t-openid": ctx.credentials.get("xy_openid", ""),
            "t-access-token": ctx.credentials.get("xy_token", ""),
            "Content-Type": "application/json",
        }
        payload = {
            "game_code": "dnf",
            "page_size": 40,
            "page_index": 1,
            "activity_id": "15488",
            "business_id": "tgclub",
        }
        try:
            res = ctx.http.post_json(_GIFT_RECORD_URL, json=payload, headers=headers)
        except Exception as exc:  # noqa: BLE001
            details.append(f"自动匹配满勤校验失败（{type(exc).__name__}），跳过")
            return False
        records = res.get("records", []) if isinstance(res, dict) else []
        if not isinstance(records, list):
            records = []
        count = count_recent_escort_awards(records, now_in_tz(ctx.timezone))
        if count < 6:
            detail = f"最近两周运镖令奖励 {count}/6 次，不满足自动匹配门槛，跳过"
            details.append(detail)
            _emit(ctx, "自动匹配", "skipped", detail)
            return False
        details.append(f"最近两周运镖令奖励 {count} 次，满足自动匹配门槛")
        return True

    def _join_via_match_server(
        self,
        ctx: ActivityContext,
        wpe: Callable[..., dict[str, Any]],
        details: list[str],
    ) -> None:
        """调用旧版作者的第三方匹配服务器（需显式开启 xy_team_mode=auto）。"""
        import requests

        server = ctx.credentials.get("xy_match_server", "").strip() or _DEFAULT_MATCH_SERVER
        uin = ctx.uin.lstrip("oOdD")
        try:
            resp = requests.post(
                f"{server.rstrip('/')}/req_team",
                json={"request_qq": uin},
                timeout=8,
            )
            team_id = str((resp.json().get("data") or {}).get("team_id") or "")
        except Exception as exc:  # noqa: BLE001
            details.append(f"第三方匹配服务不可用（{type(exc).__name__}），跳过自动组队")
            return
        if not team_id:
            details.append("第三方匹配服务暂无可加入的队伍，跳过自动组队")
            return
        try:
            info = _parse_data(
                wpe(_FLOW_TEAM_BY_ID, "查询匹配队伍", extra={"teamCode": team_id}).get("data")
            )
            team = info.get("teamInfo") or {}
            if str(team.get("teamCode") or "") != team_id:
                details.append(f"匹配到的队伍 {team_id} 已失效，跳过")
                return
            wpe(_FLOW_JOIN_TEAM, "加入匹配队伍", extra={"invitationCode": team_id})
            detail = f"已通过匹配服务加入队伍 {team_id}"
            details.append(detail)
            _emit(ctx, "自动匹配", "success", detail)
        except ActivityError as exc:
            detail = f"加入匹配队伍 {team_id} 失败（{str(exc)[:60]}）"
            details.append(detail)
            _emit(ctx, "自动匹配", "failed", detail)
