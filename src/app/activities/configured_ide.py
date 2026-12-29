"""配置驱动的 IDE 活动引擎：由 JSON 描述活动步骤，Python 只负责通用执行。

支持的步骤类型（``kind``）：

- ``op``（默认）：执行一次 flow；``expect_done=true`` 时把「已领取/已达上限」当跳过。
  ``on_error`` 可把特定错误文案转成软跳过（记 detail 后继续后续步骤），不中断活动。
- ``query``：执行 flow 后按 ``extract`` 从响应里取变量，供后续 ``when`` 使用。
  ``on_error`` 可把特定错误文案转成"账号状态不满足"的友好跳过。
- ``skip``：命中 ``when`` 时以成功状态提前结束（用于分支提示）。
- ``repeat``：按变量次数重复执行 ``steps``；``index_var``（默认 index）为 1-based 序号，
  ``break_codes`` 命中服务端文案时提前跳出循环。

任意步骤可设置 ``delay``（秒）做限频等待；测试通过替换模块级 ``sleeper`` 避免真实等待。
"""

from __future__ import annotations

import datetime
import re
import time
from collections.abc import Callable
from typing import Any

from app.activities import expressions, templating
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.browser_client import BROWSER_READONLY_ACTIONS
from app.activities.config_loader import load_activity_configs
from app.activities.config_settings import setting_variables
from app.activities.errors import ActivityError, ErrorKind
from app.activities.ide import IdeClient, is_stop_message
from app.activities.registry import register
from app.activities.step_client import StepClient
from app.core.timeutil import now_in_tz, resolve_tz
from app.http.tencent import make_device_id
from app.services.role_binding import RoleBindingService

# 测试可替换为 no-op，避免配置里的限频延时拖慢用例
sleeper = time.sleep

_MAX_REPEAT = 100  # 配置错误/服务端返回异常大数时的硬上限


class _BreakLoop(Exception):
    """循环内部收到提前结束信号，由 repeat 步骤吞掉。"""


class _SkipActivity(Exception):
    """skip 步骤命中，以成功状态提前结束整个活动。"""


def _render(value: str, variables: dict[str, Any]) -> str:
    return templating.render_text(value, variables)


def _active_windows(config: dict[str, Any], timezone: str) -> list[dict[str, str]]:
    windows = config.get("time_windows")
    if not windows:
        return [{}]
    tz = resolve_tz(timezone)
    now = now_in_tz(tz)
    active: list[dict[str, str]] = []
    for window in windows:
        start = datetime.datetime.fromisoformat(window["start"]).replace(tzinfo=tz)
        end = datetime.datetime.fromisoformat(window["end"]).replace(tzinfo=tz)
        if start <= now <= end:
            variables = window.get("vars") or {}
            active.append({str(k): str(v) for k, v in variables.items()})
    return active


def _get_path(data: Any, path: str) -> Any:
    """按点号/数组下标路径取值；任一层缺失都按解析失败处理。"""
    return templating.get_path(data, path)


def _coerce(value: Any, type_name: str, path: str) -> Any:
    try:
        if type_name == "int":
            return int(value)
        if type_name == "float":
            return float(value)
        if type_name == "str":
            return str(value)
        if type_name == "bool":
            if isinstance(value, bool):
                return value
            return int(value) != 0
        if type_name == "list":
            if not isinstance(value, list):
                raise TypeError("不是列表")
            return value
        if type_name == "dict":
            if not isinstance(value, dict):
                raise TypeError("不是对象")
            return value
        if type_name == "any":
            return value
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{path}={value!r} 无法转为 {type_name}") from exc
    raise ValueError(f"未知变量类型 {type_name}")


def _extract_vars(
    response: dict[str, Any], spec: dict[str, Any], details: list[str]
) -> dict[str, Any]:
    """从查询响应中抽取变量；缺字段/类型错误统一转成 ActivityError。"""
    extracted: dict[str, Any] = {}
    for name, conf in spec.items():
        if isinstance(conf, str):
            conf = {"path": conf}
        path = conf["path"]
        type_name = conf.get("type", "str")
        root = path.split(".")[0]
        if root not in response:
            if isinstance(conf, dict) and "default" in conf:
                extracted[name] = conf["default"]
                continue
            raise ActivityError(
                f"查询信息响应解析失败: 缺少字段 {root}",
                kind=ErrorKind.SERVER,
                details=details,
            )
        try:
            raw = _get_path(response, path)
        except KeyError as exc:
            if "default" in conf:
                extracted[name] = conf["default"]
                continue
            raise ActivityError(
                f"查询信息响应解析失败: 缺少字段 {path}",
                kind=ErrorKind.SERVER,
                details=details,
            ) from exc
        try:
            extracted[name] = _coerce(raw, type_name, path)
        except ValueError as exc:
            raise ActivityError(
                f"查询信息响应解析失败: {exc}",
                kind=ErrorKind.SERVER,
                details=details,
            ) from exc
    return extracted


def _match_condition(value: Any, expected: Any, op: str) -> bool:
    if op == "eq":
        return bool(value == expected)
    if op == "ne":
        return bool(value != expected)
    if op == "gt":
        return bool(value > expected)
    if op == "gte":
        return bool(value >= expected)
    if op == "lt":
        return bool(value < expected)
    if op == "lte":
        return bool(value <= expected)
    if op == "in":
        return bool(value in expected)
    if op == "exists":
        return bool(value is not None and value != "")
    raise ValueError(f"未知条件操作符 {op}")


def _eval_when(
    when: dict[str, Any] | list[dict[str, Any]] | None, variables: dict[str, Any]
) -> bool:
    """条件全部满足才返回 True；简写 {"var": value} 等价于 eq。"""
    if not when:
        return True
    if isinstance(when, dict):
        if "var" in when:
            conditions: list[dict[str, Any]] = [when]
        else:
            conditions = [
                {"var": key, "op": "eq", "value": value} for key, value in when.items()
            ]
    else:
        conditions = when

    for cond in conditions:
        name = cond["var"]
        if name in variables:
            value = variables[name]
        else:
            # 支持点号/下标路径（如 foreach 里的 item.status、tasks[0].status）
            try:
                value = templating.get_path(variables, str(name))
            except (KeyError, ValueError, TypeError):
                return False
        if not _match_condition(value, cond.get("value"), cond.get("op", "eq")):
            return False
    return True


def _match_skip(rules: dict[str, str], message: str) -> str | None:
    """错误文案命中任一关键词时返回对应的用户提示。"""
    for keyword, user_message in rules.items():
        if keyword in message:
            return user_message
    return None


def _should_break(exc: ActivityError, codes: list[str]) -> bool:
    """循环内是否应提前跳出：自定义关键词优先，其次通用停止码。"""
    text = str(exc)
    return any(code in text for code in codes) or is_stop_message(exc)


def _apply_delay(step: dict[str, Any]) -> None:
    seconds = step.get("delay")
    if seconds:
        sleeper(float(seconds))


def _emit_step(
    on_step: Callable[[str, str, str], None] | None,
    label: str,
    status: str,
    detail: str = "",
) -> None:
    """把步骤状态投递给 UI；没有回调时静默。"""
    if on_step:
        on_step(label, status, detail)


# 动作轨迹（活动结束时判断本次是否真的领到/完成了任务）：
# 只有动作步骤（op / write=true 的 query / 浏览器写动作）的终态会记入轨迹。
_ACTION_TRACE_KEY = "__action_trace__"

# 准备性动作：绑定角色、获取凭证、组队、记录浏览等，做完也不代表「本次有领取到奖励」；
# 步骤可用 ``"reward": true/false`` 显式覆盖。
_AUX_ACTION_WORDS = (
    "绑定",
    "获取",
    "登录",
    "换取",
    "创建队伍",
    "加入队伍",
    "校验队伍",
    "记录浏览",
)
# 明确带领取/任务语义的动词优先算成果动作（避免「领取首次登录礼包」「点亮任务-登录游戏」
# 因含「登录」被误判为准备动作）。
_REWARD_HINT_WORDS = (
    "领取",
    "兑换",
    "抽奖",
    "签到",
    "参悟",
    "投票",
    "预约",
    "订阅",
    "运镖",
    "点亮",
    "任务",
    "奖励",
    "礼包",
)


def _is_action_step(step: dict[str, Any], kind: str) -> bool:
    """步骤是否计入「实际领取」证据。

    隐藏步骤只是内部实现细节（后台写接口成功 ≠ 用户真的领到东西，例如编年史
    所有写接口都隐藏、结果由可见结论行表达），不单独作为成功证据；可见的
    emit 结论行需显式 ``reward: true`` 才计入（状态由配置按真实结果计算）。
    """
    if step.get("hidden") is True:
        return False
    if kind == "emit":
        return step.get("reward") is True
    if kind == "op":
        return True
    if kind == "query":
        return step.get("write") is True
    if kind == "browser":
        action = str(step.get("action") or "").strip()
        return action not in BROWSER_READONLY_ACTIONS
    return False


def _is_reward_action(step: dict[str, Any], label: str) -> bool:
    """动作是否属于「领取/任务成果」，而不是绑定/获取凭证等准备动作。"""
    override = step.get("reward")
    if isinstance(override, bool):
        return override
    text = str(label or "")
    if any(word in text for word in _REWARD_HINT_WORDS):
        return True
    return not any(word in text for word in _AUX_ACTION_WORDS)


def _action_trace(variables: dict[str, Any]) -> list[dict[str, Any]]:
    trace = variables.get(_ACTION_TRACE_KEY)
    if not isinstance(trace, list):
        trace = []
        variables[_ACTION_TRACE_KEY] = trace
    return trace


def _track_action(
    variables: dict[str, Any],
    on_step: Callable[[str, str, str], None] | None,
    step: dict[str, Any],
    kind: str,
    label: str,
) -> Callable[[str, str, str], None] | None:
    """包装 on_step：把动作步骤的终态记入 variables 动作轨迹。

    活动结束时按轨迹判断「本次有没有实际领取到奖励/完成任务」：
    只有准备动作成功（绑定/组队/获取凭证）或所有领取动作都跳过 → 记为跳过。
    """
    if not _is_action_step(step, kind):
        return on_step
    trace = _action_trace(variables)
    reward = _is_reward_action(step, label)
    base = on_step

    def capture(step_label: str, status: str, detail: str = "") -> None:
        if status in ("success", "skipped", "failed"):
            trace.append(
                {
                    "label": step_label,
                    "status": status,
                    "detail": detail,
                    "reward": reward,
                }
            )
        if base:
            base(step_label, status, detail)

    return capture


def _declares_reward_action(steps: list[dict[str, Any]] | None) -> bool:
    """配置里是否声明了领取/任务成果型动作；纯查询活动不受跳过判定影响。"""
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        kind = str(step.get("kind", "op"))
        if _is_action_step(step, kind) and _is_reward_action(
            step, str(step.get("label") or "")
        ):
            return True
        for key in ("then", "else", "steps"):
            nested = step.get(key)
            if isinstance(nested, list) and _declares_reward_action(nested):
                return True
    return False


def finish_activity_result(
    name: str,
    details: list[str],
    trace: list[dict[str, Any]],
    *,
    declared_reward_action: bool,
) -> ActivityResult:
    """按动作轨迹给出最终结果：本次没领到/没完成任务 → 跳过而非成功。"""
    if not declared_reward_action:
        return ActivityResult(True, f"{name}执行完成", details=details)
    if any(
        str(item.get("status")) == "success" and item.get("reward")
        for item in trace
    ):
        return ActivityResult(True, f"{name}执行完成", details=details)
    return ActivityResult.skip(
        f"{name}：本次没有可领取的奖励（已领取或条件未满足）", details=details
    )


# 纯内部步骤不占 UI 行：用户只关心「领到了什么 / 为什么没领到」。
# 这些文案仍写进 details 摘要（RunRecord 用），只是不刷执行日志。
_UI_NOISE_WORDS = ("条件成立", "条件不成立", "变量已更新")


def _user_visible(step: dict[str, Any]) -> bool:
    """是否给 UI 发步骤行：计算/判断/循环容器静默，动作与显式说明可见。"""
    kind = step.get("kind", "op")
    if kind == "set":
        return False
    if kind == "branch":
        return bool(step.get("detail"))
    if kind == "emit":
        return not step.get("details_only")
    if kind in ("foreach", "repeat", "while"):
        # 容器在子步骤跑完后按聚合结果决定是否发一行，开头不预发 running
        return False
    return True


def _has_action(steps: list[dict[str, Any]] | None) -> bool:
    """子树里是否含真正发请求的 op/query，用于区分「领取任务」与「内部判断」。

    v1.32.2 去噪时把无 detail 的分支/空结果循环一律静默，导致「礼包已领完」
    时用户只看到查询行、看不到领取任务的跳过结论。含动作的步骤必须留一行结果。
    """
    for step in steps or []:
        if step.get("kind", "op") in ("op", "query", "browser"):
            return True
        for key in ("then", "else", "steps"):
            nested = step.get(key)
            if isinstance(nested, list) and _has_action(nested):
                return True
    return False


def _condense_ui_detail(items: list[str], exclude: set[str] | None = None) -> str:
    """聚合循环子步骤文案：过滤内部判断与已冒泡行、去重，避免刷屏。"""
    seen: set[str] = set(exclude or ())
    kept: list[str] = []
    for item in items:
        text = str(item).strip()
        if not text or any(word in text for word in _UI_NOISE_WORDS):
            continue
        if text in seen:
            continue
        seen.add(text)
        kept.append(text)
    return "；".join(kept)


def _child_step_forwarder(
    on_step: Callable[[str, str, str], None] | None,
    forwarded: set[str] | None = None,
) -> Callable[[str, str, str], None]:
    """循环子步骤只把 skipped/failed 冒泡到 UI，success 留给父步骤聚合。

    foreach/repeat 里逐项 success 会产生几十行噪音；但跳过与失败必须可见，
    否则用户完全看不出是哪一个 flow 出了问题（见 xinyue_carnival 40006）。
    冒泡过的文案记入 ``forwarded``，供父步骤聚合时剔除，避免同一失败显示两遍。
    """
    if not on_step:
        return lambda *_args: None

    def forward(label: str, status: str, detail: str) -> None:
        if status in ("skipped", "failed"):
            if forwarded is not None and detail:
                forwarded.add(detail)
            on_step(label, status, detail)

    return forward


def _execute_steps(
    steps: list[dict[str, Any]],
    variables: dict[str, Any],
    client: StepClient,
    details: list[str],
    *,
    in_loop: bool = False,
    on_step: Callable[[str, str, str], None] | None = None,
    readonly_only: bool = False,
) -> None:
    """执行一组步骤；循环内的 op 收到停止码时抛出 _BreakLoop。

    ``readonly_only=True`` 时只执行查询类步骤（query 或声明了 readonly 的 op），
    写操作记为跳过，用于「只读试跑」。
    """
    for step in steps:
        _execute_one_step(
            step,
            variables,
            client,
            details,
            in_loop=in_loop,
            on_step=on_step,
            readonly_only=readonly_only,
        )


def _set_value(spec: Any, variables: dict[str, Any]) -> Any:
    if isinstance(spec, dict) and "func" in spec:
        args = [_set_value(arg, variables) for arg in (spec.get("args") or [])]
        return expressions.call(str(spec["func"]), args)
    if isinstance(spec, dict):
        # 嵌套对象/数组里也允许写字面量与 {"func": ...}，并按类型保留变量
        return {str(key): _set_value(item, variables) for key, item in spec.items()}
    if isinstance(spec, list):
        return [_set_value(item, variables) for item in spec]
    if isinstance(spec, str):
        # 整串就是单个占位符时保留原始类型（dict/list/bool/int），
        # 供 len/json_get 等表达式接收真实对象，而不是字符串化后的值。
        match = re.fullmatch(r"\{([^{}]+)\}", spec)
        if match:
            key = match.group(1)
            if key in variables:
                return variables[key]
            try:
                return templating.get_path(variables, key)
            except (KeyError, ValueError, TypeError):
                return spec
        return templating.render_text(spec, variables)
    return spec


def _execute_set(step: dict[str, Any], variables: dict[str, Any]) -> None:
    for name, spec in (step.get("set") or {}).items():
        variables[str(name)] = _set_value(spec, variables)


def _apply_set_map(spec: Any, variables: dict[str, Any]) -> None:
    """按 set 映射写变量（供 op 的 success_set / error_set 等复用）。"""
    if isinstance(spec, dict):
        _execute_set({"set": spec}, variables)


def _soft_error_allowed(
    exc: ActivityError, step: dict[str, Any]
) -> bool:
    """soft_error=true 时，除面向用户的硬错误（登录失效/网络异常等）外都软跳过。"""
    if step.get("soft_error") is not True:
        return False
    kind_name = str(getattr(exc.kind, "value", exc.kind))
    allowed = step.get("soft_error_kinds")
    if isinstance(allowed, (list, tuple)) and allowed:
        return kind_name in {str(item) for item in allowed}
    excluded = step.get("soft_error_exclude")
    if isinstance(excluded, (list, tuple)):
        names = {str(item) for item in excluded}
    else:
        names = {"login_invalid", "network"}
    return kind_name not in names


def _execute_assert(
    step: dict[str, Any],
    label: str,
    variables: dict[str, Any],
    details: list[str],
    on_step: Callable[[str, str, str], None] | None,
) -> None:
    """断言步骤：条件成立则通过；不成立按 category 分类抛 ActivityError。"""
    if _eval_when(step.get("when"), variables):
        detail = _render(step.get("detail") or "", variables)
        if detail:
            details.append(detail)
        _emit_step(on_step, label, "success", detail)
        return
    text = _render(step.get("message") or f"{label}：校验未通过", variables)
    details.append(text)
    _emit_step(on_step, label, "failed", text)
    try:
        category = ErrorKind(str(step.get("category") or ErrorKind.SERVER.value))
    except ValueError:
        category = ErrorKind.SERVER
    raise ActivityError(text, kind=category, details=details)


def _step_is_readonly(step: dict[str, Any], client: StepClient) -> bool:
    """判断一个 op 步骤在只读试跑中是否允许执行。"""
    if step.get("readonly") is True:
        return True
    checker = getattr(client, "is_readonly", None)
    flow_id = step.get("flow_id")
    if callable(checker) and flow_id:
        try:
            return bool(checker(str(flow_id)))
        except Exception:  # noqa: BLE001  客户端未实现判定时按写操作处理
            return False
    return False


def _steps_runnable_readonly(steps: list[dict[str, Any]] | None, client: StepClient) -> bool:
    """子树在只读试跑下是否有可执行步骤（query 或声明了 readonly 的 op）。"""
    for step in steps or []:
        kind = step.get("kind", "op")
        if kind == "query" and step.get("write") is not True:
            return True
        if kind == "op" and _step_is_readonly(step, client):
            return True
        if kind == "browser" and str(step.get("action") or "") in BROWSER_READONLY_ACTIONS:
            return True
        for key in ("then", "else", "steps"):
            nested = step.get(key)
            if isinstance(nested, list) and _steps_runnable_readonly(nested, client):
                return True
    return False


def _steps_have_write_op(steps: list[dict[str, Any]] | None, client: StepClient) -> bool:
    """子树里是否含写操作 op（只读试跑下需要被跳过）。"""
    for step in steps or []:
        kind = step.get("kind", "op")
        if kind == "op" and not _step_is_readonly(step, client):
            return True
        if kind == "query" and step.get("write") is True:
            return True
        if kind == "browser" and str(step.get("action") or "") not in BROWSER_READONLY_ACTIONS:
            return True
        for key in ("then", "else", "steps"):
            nested = step.get(key)
            if isinstance(nested, list) and _steps_have_write_op(nested, client):
                return True
    return False


def _skip_loop_in_readonly(
    nested: list[dict[str, Any]], client: StepClient
) -> bool:
    """整段循环是否只剩写操作：是则只读试跑直接跳过，避免逐项刷「跳过写操作」。"""
    return (
        bool(nested)
        and not _steps_runnable_readonly(nested, client)
        and _steps_have_write_op(nested, client)
    )


_BROWSER_STEP_META = frozenset(
    {
        "kind",
        "label",
        "action",
        "when",
        "silent",
        "else_detail",
        "soft_error",
        "soft_error_kinds",
        "soft_error_exclude",
        "soft_error_detail",
        "success_set",
        "error_set",
        "extract",
        "var",
        "detail",
        "delay",
        "replay_detail",
        "vars",
        "readonly",
    }
)


def _execute_browser_step(
    step: dict[str, Any],
    label: str,
    variables: dict[str, Any],
    client: StepClient,
    details: list[str],
    on_step: Callable[[str, str, str], None] | None,
    readonly_only: bool,
) -> None:
    """执行浏览器页面动作（kind=browser）；回放模式与只读试跑按语义跳过。"""
    action = str(step.get("action") or "").strip()
    if readonly_only and action not in BROWSER_READONLY_ACTIONS:
        text = "只读试跑：跳过浏览器操作"
        details.append(f"{label}：{text}")
        _emit_step(on_step, label, "skipped", text)
        return
    if getattr(client, "replay_mode", False):
        text = _render(str(step.get("replay_detail") or "回放环境跳过浏览器页面操作"), variables)
        details.append(f"{label}：{text}")
        _emit_step(on_step, label, "skipped", text)
        return
    handler = getattr(client, "browser_action", None)
    if not callable(handler):
        raise ActivityError(
            f"{label}：当前活动未启用浏览器页面能力（缺少 browser 配置）",
            kind=ErrorKind.INTERNAL,
            details=details,
        )
    if not action:
        raise ActivityError(f"{label} 缺少 action", details=details)
    params: dict[str, Any] = {}
    for key, value in step.items():
        if key in _BROWSER_STEP_META:
            continue
        params[key] = _render(str(value), variables) if isinstance(value, str) else value
    try:
        result = handler(action, params)
    except ActivityError as exc:
        if _soft_error_allowed(exc, step):
            text = _render(
                str(step.get("soft_error_detail") or "{error}"),
                {**variables, "error": str(exc)},
            )
            details.append(text)
            _emit_step(on_step, label, "skipped", text)
            _apply_set_map(step.get("error_set"), variables)
            return
        _emit_step(on_step, label, "failed", str(exc))
        raise
    if isinstance(step.get("extract"), dict) and step["extract"]:
        payload = result if isinstance(result, dict) else {"value": result}
        variables.update(_extract_vars(payload, step["extract"], details))
    if step.get("var"):
        variables[str(step["var"])] = result
    _apply_set_map(step.get("success_set"), variables)
    text = _render(str(step.get("detail") or ""), variables) if step.get("detail") else ""
    if text:
        details.append(text)
    _emit_step(on_step, label, "success", text)
    _apply_delay(step)


def _execute_one_step(
    step: dict[str, Any],
    variables: dict[str, Any],
    client: StepClient,
    details: list[str],
    *,
    in_loop: bool = False,
    on_step: Callable[[str, str, str], None] | None = None,
    readonly_only: bool = False,
) -> None:
    """执行单个步骤（与批量执行共用同一套语义，供单步调试逐条调用）。

    ``repeat`` 仍在这里整体执行；调试器会把它的子步骤展开后逐条调用本函数，
    因此两条路径的业务判定不会出现分叉。
    """
    # 步骤自带的常量变量先合入，供 label/params/when 渲染
    variables.update(
        {str(key): value for key, value in (step.get("vars") or {}).items()}
    )
    if step.get("hidden") is True:
        # 后台辅助步骤只写 details，不向 UI 播报（与原生活动「只展示核心结论行」一致）
        on_step = None
    label = _render(step["label"], variables)
    kind = step.get("kind", "op")
    detail_start = len(details)
    on_step = _track_action(variables, on_step, step, kind, label)
    if _user_visible(step) and kind != "emit":
        _emit_step(on_step, label, "running")

    if kind == "assert":
        _execute_assert(step, label, variables, details, on_step)
        return

    if kind != "branch" and not _eval_when(step.get("when"), variables):
        # skip 步骤只在条件命中时提前结束；条件不满足是正常继续，不产生日志。
        if kind == "skip" or step.get("silent") is True:
            return
        else_detail = _render(step.get("else_detail") or "条件不满足，跳过", variables)
        if step.get("else_detail"):
            details.append(else_detail)
        if _user_visible(step):
            _emit_step(on_step, label, "skipped", else_detail)
        return

    if kind == "set":
        _execute_set(step, variables)
        return

    if kind == "emit":
        text = _render(str(step.get("detail") or ""), variables)
        status = _render(str(step.get("status") or "success"), variables) or "success"
        if text:
            details.append(text)
        if not step.get("details_only"):
            _emit_step(on_step, label, status, text)
        _apply_delay(step)
        return

    if kind == "branch":
        matched = _eval_when(step.get("when"), variables)
        branch = step.get("then") if matched else step.get("else")
        explicit = _render(step.get("detail", ""), variables)
        # 无显式 detail 的分支只用于流程控制：不再把「条件不成立」写进 details
        # 刷屏（循环里每条判断都记一行，会把真正的领取结果淹没）。
        if explicit:
            details.append(explicit)
        if branch:
            _execute_steps(
                branch,
                variables,
                client,
                details,
                in_loop=in_loop,
                on_step=on_step,
                readonly_only=readonly_only,
            )
        # 分支结果用「自己的 detail」而非 details[-1]：后者是子步骤最后一条，
        # 会把子步骤的失败文案错位挂到父分支上（40006 曾挂在「检查登录态」下）。
        if explicit:
            _emit_step(on_step, label, "success", explicit)
        elif (
            (not in_loop or step.get("else_detail"))
            and not matched
            and step.get("silent") is not True
            and _has_action(branch or step.get("then"))
        ):
            # 领取型分支未命中：给用户一行「跳过」结论。
            # 纯判断分支（子树无 op）仍静默；循环内只有显式写了 else_detail 的分支
            # 才逐项播报原因（如逐档积分兑换/逐档里程碑），其余由父 foreach 聚合，
            # 避免每个资格项都冒一行「条件不成立」。
            text = _render(step.get("else_detail") or "已领取或条件不满足，跳过", variables)
            details.append(text)
            _emit_step(on_step, label, "skipped", text)
        return

    if kind == "browser":
        _execute_browser_step(
            step, label, variables, client, details, on_step, readonly_only
        )
        return

    if kind == "op" and readonly_only and not _step_is_readonly(step, client):
        text = "只读试跑：跳过写操作"
        details.append(f"{label}：{text}")
        _emit_step(on_step, label, "skipped", text)
        return

    params = {
        str(key): _render(str(value), variables)
        for key, value in (step.get("params") or {}).items()
    }
    flow_id = _render(str(step["flow_id"]), variables) if step.get("flow_id") else ""

    if kind == "skip":
        text = _render(step.get("message", "条件不满足，跳过"), variables)
        _emit_step(on_step, label, "skipped", text)
        raise _SkipActivity(text)

    if kind == "query":
        if readonly_only and step.get("write") is True:
            text = "只读试跑：跳过写操作"
            details.append(f"{label}：{text}")
            _emit_step(on_step, label, "skipped", text)
            return
        try:
            response = client.op(flow_id, label, extra=params or None)
        except ActivityError as exc:
            skip_message = _match_skip(step.get("on_error") or {}, str(exc))
            if skip_message:
                text = _render(skip_message, variables)
                _emit_step(on_step, label, "skipped", text)
                raise _SkipActivity(text) from exc
            if in_loop and _should_break(exc, step.get("break_codes") or []):
                _emit_step(on_step, label, "skipped", str(exc))
                raise _BreakLoop from exc
            if _soft_error_allowed(exc, step):
                variables["error"] = str(exc)
                text = _render(
                    step.get("soft_error_detail") or "{error}",
                    {**variables, "error": str(exc)},
                )
                details.append(text)
                _emit_step(on_step, label, "skipped", text)
                _apply_set_map(step.get("error_set"), variables)
                return
            _emit_step(on_step, label, "failed", str(exc))
            raise
        variables.update(_extract_vars(response, step.get("extract") or {}, details))
        _apply_set_map(step.get("success_set"), variables)
        step_detail = step.get("detail")
        text = _render(step_detail, variables) if step_detail else ""
        if text:
            details.append(text)
        _emit_step(on_step, label, "success", text)
        _apply_delay(step)
        return

    if kind == "op":
        on_error = step.get("on_error") or {}
        if step.get("expect_done"):
            try:
                client.op_expect_done(
                    flow_id,
                    label,
                    _render(step.get("done_detail", f"{label} 已完成"), variables),
                    _render(
                        step.get("already_detail", f"{label} 已领取过/已结算，跳过"),
                        variables,
                    ),
                    extra=params or None,
                )
            except ActivityError as exc:
                if in_loop and _should_break(exc, step.get("break_codes") or []):
                    _emit_step(on_step, label, "skipped", str(exc))
                    raise _BreakLoop from exc
                soft = _match_skip(on_error, str(exc))
                if soft:
                    variables["error"] = str(exc)
                    text = _render(soft, variables)
                    details.append(text)
                    _emit_step(on_step, label, "skipped", text)
                    _apply_set_map(step.get("error_set"), variables)
                elif _soft_error_allowed(exc, step):
                    variables["error"] = str(exc)
                    text = _render(
                        step.get("soft_error_detail") or str(exc),
                        {**variables, "error": str(exc)},
                    )
                    details.append(text)
                    _emit_step(on_step, label, "skipped", text)
                    _apply_set_map(step.get("error_set"), variables)
                else:
                    _emit_step(on_step, label, "failed", str(exc))
                    raise
            else:
                _apply_set_map(step.get("success_set"), variables)
                added = details[detail_start:]
                text = added[-1] if added else ""
                done_words = ("已领取", "已结算", "已发放", "上限", "跳过", "已参与", "已签到")
                status = "skipped" if any(word in text for word in done_words) else "success"
                _emit_step(on_step, label, status, text)
        else:
            try:
                client.op(flow_id, label, extra=params or None)
            except ActivityError as exc:
                if in_loop and _should_break(exc, step.get("break_codes") or []):
                    _emit_step(on_step, label, "skipped", str(exc))
                    raise _BreakLoop from exc
                soft = _match_skip(on_error, str(exc))
                if soft:
                    variables["error"] = str(exc)
                    text = _render(soft, variables)
                    details.append(text)
                    _emit_step(on_step, label, "skipped", text)
                    _apply_set_map(step.get("error_set"), variables)
                elif _soft_error_allowed(exc, step):
                    variables["error"] = str(exc)
                    text = _render(
                        step.get("soft_error_detail") or str(exc),
                        {**variables, "error": str(exc)},
                    )
                    details.append(text)
                    _emit_step(on_step, label, "skipped", text)
                    _apply_set_map(step.get("error_set"), variables)
                else:
                    _emit_step(on_step, label, "failed", str(exc))
                    raise
            else:
                _apply_set_map(step.get("success_set"), variables)
                text = f"{label} 已完成"
                details.append(text)
                _emit_step(on_step, label, "success", text)
        _apply_delay(step)
        return

    if kind == "foreach":
        list_name = str(step.get("list_var") or "")
        items = variables.get(list_name, [])
        if not isinstance(items, list):
            raise ValueError(f"foreach 变量 {list_name} 不是列表")
        item_name = str(step.get("item_var", "item"))
        index_name = str(step.get("index_var", "index"))
        nested = step.get("steps") or []
        if items and readonly_only and _skip_loop_in_readonly(nested, client):
            text = "只读试跑：跳过写操作"
            details.append(f"{label}：{text}")
            _emit_step(on_step, label, "skipped", text)
            return
        broke = False
        forwarded: set[str] = set()
        child_on_step = _child_step_forwarder(on_step, forwarded)
        for index, item in enumerate(items[:_MAX_REPEAT], 1):
            variables[item_name] = item
            variables[index_name] = index
            try:
                _execute_steps(
                    nested,
                    variables,
                    client,
                    details,
                    in_loop=True,
                    on_step=child_on_step,
                    readonly_only=readonly_only,
                )
            except _BreakLoop:
                broke = True
                details.append(
                    _render(
                        step.get("break_detail", f"{label} 提前结束（第 {index} 项）"),
                        variables,
                    )
                )
                break
        variables.pop(item_name, None)
        variables.pop(index_name, None)
        # 循环父步骤只聚合「实质结果」：判断噪音由 _condense_ui_detail 过滤，
        # skipped/failed 已由 _child_step_forwarder 冒成独立行，这里不重复。
        text = _condense_ui_detail(details[detail_start:], forwarded)
        if not text and not broke and not forwarded and _has_action(nested):
            # 领取型循环本次没有任何动作（礼包全已领/无资格）：仍给用户一行结论，
            # 否则「遍历专属礼资格」整行消失，用户以为活动没跑（v1.32.2 回归）。
            # 已经冒过 skipped/failed 行时不再追加「无可领取项」，避免重复误导。
            text = _render(
                step.get("empty_detail") or "无可领取项（已领取或条件不满足）", variables
            )
            details.append(text)
            _emit_step(on_step, label, "skipped", text)
        elif text or broke:
            _emit_step(on_step, label, "skipped" if broke else "success", text)
        return

    if kind == "repeat":
        count = _repeat_count(step, variables)
        index_var = str(step.get("index_var", "index"))
        nested = step.get("steps") or []
        if count > 0 and readonly_only and _skip_loop_in_readonly(nested, client):
            text = "只读试跑：跳过写操作"
            details.append(f"{label}：{text}")
            _emit_step(on_step, label, "skipped", text)
            return
        broke = False
        # 循环子步骤的 success 不单独刷列表（几十行噪音）；skipped/failed 冒泡可见
        forwarded_repeat: set[str] = set()
        child_on_step = _child_step_forwarder(on_step, forwarded_repeat)
        for index in range(1, count + 1):
            variables[index_var] = index
            try:
                _execute_steps(
                    nested,
                    variables,
                    client,
                    details,
                    in_loop=True,
                    on_step=child_on_step,
                    readonly_only=readonly_only,
                )
            except _BreakLoop:
                broke = True
                details.append(
                    _render(
                        step.get("break_detail", f"{label} 提前结束（第 {index} 次）"),
                        variables,
                    )
                )
                break
            _apply_delay(step)
        variables.pop(index_var, None)
        text = _condense_ui_detail(details[detail_start:], forwarded_repeat)
        if not text and not broke and not forwarded_repeat and _has_action(nested):
            text = _render(
                step.get("empty_detail") or "无可领取项（已领取或条件不满足）", variables
            )
            details.append(text)
            _emit_step(on_step, label, "skipped", text)
        elif text or broke:
            _emit_step(on_step, label, "skipped" if broke else "success", text)
        return

    if kind == "while":
        limit = max(1, min(int(step.get("max_iterations", 10)), _MAX_REPEAT))
        index_var = str(step.get("index_var", "index"))
        nested = step.get("steps") or []
        if (
            readonly_only
            and _skip_loop_in_readonly(nested, client)
            and _eval_when(step.get("when"), variables)
        ):
            text = "只读试跑：跳过写操作"
            details.append(f"{label}：{text}")
            _emit_step(on_step, label, "skipped", text)
            return
        broke = False
        forwarded_while: set[str] = set()
        child_on_step = _child_step_forwarder(on_step, forwarded_while)
        for index in range(1, limit + 1):
            if not _eval_when(step.get("when"), variables):
                break
            variables[index_var] = index
            try:
                _execute_steps(
                    nested,
                    variables,
                    client,
                    details,
                    in_loop=True,
                    on_step=child_on_step,
                    readonly_only=readonly_only,
                )
            except _BreakLoop:
                broke = True
                details.append(
                    _render(
                        step.get("break_detail", f"{label} 提前结束（第 {index} 次）"),
                        variables,
                    )
                )
                break
            _apply_delay(step)
        variables.pop(index_var, None)
        text = _condense_ui_detail(details[detail_start:], forwarded_while)
        if not text and not broke and not forwarded_while and _has_action(nested):
            text = _render(
                step.get("empty_detail") or "循环条件不满足或无可执行项", variables
            )
            details.append(text)
            _emit_step(on_step, label, "skipped", text)
        elif text or broke:
            _emit_step(on_step, label, "skipped" if broke else "success", text)
        return

    raise ValueError(f"不支持的步骤类型 {kind}")


def _repeat_count(step: dict[str, Any], variables: dict[str, Any]) -> int:
    """循环次数：count_var 从变量取，count 为固定值；上限 100 防配置失控。"""
    raw: Any = 0
    if step.get("count_var"):
        name = str(step["count_var"])
        raw = variables.get(name, 0)
    elif "count" in step:
        raw = step["count"]
    try:
        count = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"repeat 次数 {raw!r} 不是整数") from exc
    return max(0, min(count, _MAX_REPEAT))


class ConfiguredIdeActivity(Activity):
    """由 JSON 配置定义的 IDE 活动；具体实例由 register_configured_activities 生成。"""

    config: dict[str, Any] = {}

    @classmethod
    def session_requirements(cls) -> tuple[str, ...]:
        """IDE 引擎支持 skey 优先 / QC 托管降级；未显式声明时默认为 skey|qc。

        服务端下发的收费 IDE 活动（如 dnf_luodiye）由 remote 动态生成类、
        不经过 register_configured_activities，之前落到基类默认的 ("skey",)，
        导致 skey 失效时被预检直接拦截、永远走不到 QC 降级。
        """
        configured = cls.config.get("required_sessions")
        if isinstance(configured, (list, tuple)) and configured:
            return tuple(str(item) for item in configured)
        return ("skey|qc",)

    def run(self, ctx: ActivityContext) -> ActivityResult:
        config = self.config
        details: list[str] = []
        client = IdeClient(
            http=ctx.http,
            activity_id=config["activity_id"],
            act_url=config["url"],
            uin=ctx.uin,
            skey=ctx.skey,
            openid=ctx.openid,
            access_token=ctx.access_token,
            device_id=ctx.device_id or make_device_id(),
            details=details,
        )

        # role_binding=true 是硬性前置：无 QC/未绑定直接跳过活动。
        # optional_role=true 是软模式：尽力自动绑定（含提交绑定 flow），
        # 失败只记详情并继续后续步骤，让活动页自己的「绑定大区」提示生效；
        # 两者同时出现时软模式优先，避免长期活动因缺 QC 被整体跳过。
        if config.get("role_binding") or config.get("optional_role"):
            optional = bool(config.get("optional_role"))
            if not (ctx.openid and ctx.access_token):
                if optional:
                    details.append("未导入 QC 登录态，跳过自动绑定检查，继续活动")
                else:
                    return ActivityResult.skip(
                        "未导入 QC 登录态，无法自动绑定活动角色", details=details
                    )
            else:
                try:
                    bound = RoleBindingService(ctx, client).ensure_bound(details)
                except ActivityError as exc:
                    soft = any(
                        word in str(exc)
                        for word in (
                            "绑定大区",
                            "绑定角色",
                            "未绑定 DNF 角色",
                            "无法获取角色校验信息",
                        )
                    )
                    if soft and optional:
                        details.append(f"自动绑定活动角色未完成，继续活动（{exc}）")
                    elif soft:
                        return ActivityResult.skip(
                            "道聚城未绑定 DNF 角色，跳过活动", details=details
                        )
                    else:
                        raise
                else:
                    if not bound:
                        if optional:
                            details.append("道聚城未绑定 DNF 角色，按活动页绑定状态继续")
                        else:
                            return ActivityResult.skip(
                                "道聚城未绑定 DNF 角色，跳过活动", details=details
                            )

        windows = _active_windows(config, ctx.timezone)
        if not windows:
            return ActivityResult.skip("当前不在活动开放时间，跳过", details=details)

        trace: list[dict[str, Any]] = []
        for window_vars in windows:
            variables: dict[str, Any] = dict(window_vars)
            variables[_ACTION_TRACE_KEY] = trace
            # 活动专属参数（activity-extra 写入）以 activity_extra.<key> 存凭证，
            # 注入变量表后 JSON 步骤可用 {activity_extra.xxx} 读取；缺省键保留字面量，
            # 由 safe_int/json_get_default 等函数按默认值兜底，避免误启用功能。
            for key, value in ctx.credentials.items():
                if key.startswith("activity_extra."):
                    variables.setdefault(key, value)
            # 配置 settings_schema 声明的默认值：已保存值优先，缺省回落默认。
            for key, value in setting_variables(
                config.get("settings_schema") or [], ctx.credentials
            ).items():
                variables.setdefault(key, value)
            try:
                _execute_steps(
                    config["steps"],
                    variables,
                    client,
                    details,
                    on_step=getattr(ctx, "on_step", None),
                    readonly_only=bool(config.get("readonly_only")),
                )
            except _SkipActivity as exc:
                return ActivityResult.skip(str(exc), details=details)

        return finish_activity_result(
            self.name,
            details,
            trace,
            declared_reward_action=_declares_reward_action(config.get("steps")),
        )


def register_configured_activities() -> None:
    """把 engine=ide 的 definitions/*.json 注册为运行期活动类。"""
    for config in load_activity_configs():
        if config.get("engine") != "ide":
            continue
        class_name = f"Configured{config['code']}"
        # disabled=true 与 unavailable_reason 任一生效即不可用（runner 执行前拦截）。
        reason = str(config.get("unavailable_reason") or "")
        if config.get("disabled") is True and not reason:
            reason = "已手动禁用（disabled=true）"
        activity_class = type(
            class_name,
            (ConfiguredIdeActivity,),
            {
                "code": config["code"],
                "name": config["name"],
                "description": config.get("description", ""),
                "one_time": bool(config.get("one_time")),
                "manual_notes": str(config.get("manual_notes") or ""),
                "manual_required": bool(config.get("manual_required")),
                "settings_schema": list(config.get("settings_schema") or []),
                "settings_meta": (
                    config.get("settings_meta")
                    if isinstance(config.get("settings_meta"), dict)
                    else {}
                ),
                # 仍然注册但标记为不可用：看板能显示「不可用：原因」，
                # runner 的 is_available() 检查会在执行前拦截。
                "unavailable_reason": reason,
                "config": config,
                # IDE 引擎已支持 skey 优先 / QC 托管降级；skey 失效不再连带拦截。
                "required_sessions": tuple(
                    str(item) for item in (config.get("required_sessions") or ("skey|qc",))
                ),
            },
        )
        register(activity_class, configured=True)
