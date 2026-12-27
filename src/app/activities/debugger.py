"""活动配置的单步调试器。

复用正式执行引擎的 ``_execute_one_step`` 与客户端，保证「调试看到的行为」
与「实际运行的行为」一致。差异只有两点：

1. 调试时忽略步骤的 ``delay``（避免单步等待）；
2. ``repeat`` 的子步骤按迭代逐条展开，便于观察每一轮的变量变化。

调试会真实发出 HTTP 请求（可能产生领取副作用），调用方需在界面上明确提示。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.activities import configured_ide as engine
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError
from app.activities.http_client import ConfiguredHttpClient, context_variables
from app.activities.ide import IdeClient
from app.activities.step_client import StepClient

_SENSITIVE_HINTS = ("skey", "token", "cookie", "secret", "password", "authorization", "sign")


def public_variables(variables: dict[str, Any]) -> dict[str, str]:
    """变量快照脱敏，供界面直接展示。"""
    result: dict[str, str] = {}
    for key, value in variables.items():
        if any(hint in key.lower() for hint in _SENSITIVE_HINTS):
            result[str(key)] = "***" if value not in (None, "") else ""
        else:
            result[str(key)] = str(value)[:200]
    return result


def _format_response(response: Any) -> str:
    try:
        text = json.dumps(response, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(response)
    return text[:2000] + ("…" if len(text) > 2000 else "")


@dataclass
class StepTrace:
    index: int
    label: str
    kind: str
    flow_id: str
    status: str  # success / skipped / failed / info
    message: str
    request: dict[str, Any] | None = None
    response: str = ""
    variables: dict[str, str] = field(default_factory=dict)
    details: list[str] = field(default_factory=list)
    elapsed: str = ""


@dataclass
class _Frame:
    steps: list[dict[str, Any]]
    index: int = 0
    repeat_step: dict[str, Any] | None = None
    count: int = 0
    iteration: int = 1
    index_var: str = ""
    had_index: bool = False
    saved_index: Any = None


class ActivityDebugger:
    """逐步执行一份活动配置。

    用法::

        debugger = ActivityDebugger(config, ctx)
        debugger.prepare()
        while (step := debugger.next_step()) is not None:
            show(step)
        ctx.close()
    """

    def __init__(self, config: dict[str, Any], ctx: ActivityContext) -> None:
        self.config = config
        self.ctx = ctx
        self.variables: dict[str, Any] = {}
        self.details: list[str] = []
        self.trace: list[dict[str, Any]] = []
        self.client: StepClient | None = None
        self.finished = False
        self._stack: list[_Frame] = []
        self._prepared = False
        self._count = 0
        # 可选回调：界面据此实时刷新「完整流程」的进行中/完成状态
        self.on_start: Callable[[str, str], None] | None = None
        self.on_trace: Callable[[StepTrace], None] | None = None

    def prepare(self) -> None:
        """初始化变量与客户端；时间窗只取当前命中的第一个（调试用）。"""
        config = self.config
        windows = engine._active_windows(config, self.ctx.timezone)
        self.variables = dict(windows[0]) if windows else {}
        if config.get("engine") == "http":
            device_id = self.ctx.device_id or "http-debug"
            self.variables.update(context_variables(self.ctx, device_id))
            self.client = ConfiguredHttpClient(
                ctx=self.ctx,
                requests=config.get("requests") or {},
                variables=self.variables,
                details=self.details,
                trace=self.trace,
            )
        else:
            self.client = IdeClient(
                http=self.ctx.http,
                activity_id=str(config.get("activity_id", "")),
                act_url=str(config.get("url", "")),
                uin=self.ctx.uin,
                skey=self.ctx.skey,
                device_id=self.ctx.device_id or "http-debug",
                details=self.details,
                trace=self.trace,
            )
        self._stack = [_Frame(steps=list(config.get("steps") or []))]
        self._prepared = True

    def set_variable(self, name: str, value: str) -> None:
        """允许手工补齐变量（如 require_role 的 role_id）后再继续调试。"""
        self.variables[str(name)] = value
        if self.client is not None and isinstance(self.client, ConfiguredHttpClient):
            self.client.set_variables(self.variables)

    def _finish_repeat(self, frame: _Frame) -> None:
        if frame.repeat_step and frame.had_index:
            self.variables[frame.index_var] = frame.saved_index
        elif frame.repeat_step:
            self.variables.pop(frame.index_var, None)

    def _step_trace(
        self,
        *,
        step: dict[str, Any],
        status: str,
        message: str,
        started: float,
        trace_start: int,
    ) -> StepTrace:
        self._count += 1
        request = dict(self.trace[trace_start]) if len(self.trace) > trace_start else None
        response = ""
        if request is not None:
            response = _format_response(request.get("response", request.get("error", "")))
            request = {
                key: value
                for key, value in request.items()
                if key not in ("response", "error")
            }
        return StepTrace(
            index=self._count,
            label=engine._render(str(step.get("label", "")), self.variables),
            kind=str(step.get("kind", "op")),
            flow_id=str(step.get("flow_id", "")),
            status=status,
            message=message,
            request=request,
            response=response,
            variables=public_variables(self.variables),
            details=list(self.details),
            elapsed=f"{time.monotonic() - started:.2f}s",
        )

    def next_step(self) -> StepTrace | None:
        """执行下一步；全部结束时返回 None。"""
        if not self._prepared:
            raise RuntimeError("请先调用 prepare()")
        if self.finished:
            return None

        while self._stack:
            frame = self._stack[-1]
            if frame.index >= len(frame.steps):
                if frame.repeat_step and frame.iteration < frame.count:
                    frame.iteration += 1
                    frame.index = 0
                    continue
                self._stack.pop()
                if frame.repeat_step:
                    self._finish_repeat(frame)
                continue

            step = frame.steps[frame.index]
            frame.index += 1
            started = time.monotonic()
            trace_start = len(self.trace)

            if frame.repeat_step:
                self.variables[frame.index_var] = frame.iteration

            kind = str(step.get("kind", "op"))
            if self.on_start is not None:
                try:
                    self.on_start(
                        engine._render(str(step.get("label", "")), self.variables),
                        kind,
                    )
                except Exception:  # noqa: BLE001  回调异常不能打断调试
                    pass
            if kind == "repeat":
                count = engine._repeat_count(step, self.variables)
                index_var = str(step.get("index_var", "index"))
                self._stack.append(
                    _Frame(
                        steps=list(step.get("steps") or []),
                        repeat_step=step,
                        count=count,
                        index_var=index_var,
                        had_index=index_var in self.variables,
                        saved_index=self.variables.get(index_var),
                    )
                )
                return self._step_trace(
                    step=step,
                    status="info",
                    message=f"进入循环：共 {count} 次，下面按迭代逐条展示子步骤",
                    started=started,
                    trace_start=trace_start,
                )

            # 调试忽略限频等待，避免单步时干等
            runnable = dict(step)
            runnable.pop("delay", None)
            # 先于引擎判断 when，让「条件不满足」在调试面板显示为跳过而非成功
            self.variables.update(
                {str(key): value for key, value in (step.get("vars") or {}).items()}
            )
            if not engine._eval_when(step.get("when"), self.variables):
                status, message = "skipped", "条件不满足，本步骤未执行"
            else:
                try:
                    assert self.client is not None  # prepare() 保证
                    engine._execute_one_step(
                        runnable,
                        self.variables,
                        self.client,
                        self.details,
                        in_loop=frame.repeat_step is not None,
                    )
                    status, message = "success", "执行完成"
                except engine._SkipActivity as exc:
                    status, message = "skipped", str(exc)
                    self._stack.clear()
                    self.finished = True
                except engine._BreakLoop:
                    status, message = "skipped", "收到提前结束信号，跳出循环"
                    self._stack.pop()
                    if frame.repeat_step:
                        detail = engine._render(
                            str(
                                frame.repeat_step.get(
                                    "break_detail",
                                    f"提前结束（第 {frame.iteration} 次）",
                                )
                            ),
                            self.variables,
                        )
                        self.details.append(detail)
                        self._finish_repeat(frame)
                except ActivityError as exc:
                    status, message = "failed", str(exc)
                    self._stack.clear()
                    self.finished = True
                except Exception as exc:  # noqa: BLE001  框架异常也要呈现
                    status, message = "failed", f"{type(exc).__name__}: {exc}"
                    self._stack.clear()
                    self.finished = True

            return self._step_trace(
                step=step,
                status=status,
                message=message,
                started=started,
                trace_start=trace_start,
            )

        self.finished = True
        return None

    def run_all(self, max_steps: int = 200) -> list[StepTrace]:
        """一次性跑完（仍逐条产出结果），上限防止配置失误导致死循环。"""
        results: list[StepTrace] = []
        for _ in range(max_steps):
            step = self.next_step()
            if step is None:
                break
            results.append(step)
            if self.on_trace is not None:
                try:
                    self.on_trace(step)
                except Exception:  # noqa: BLE001  回调异常不能打断调试
                    pass
        return results
