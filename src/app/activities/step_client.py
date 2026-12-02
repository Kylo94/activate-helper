"""步骤执行器协议：配置引擎只依赖此接口，不绑定具体传输方式。

``IdeClient``（AMS IDE flow）与 ``ConfiguredHttpClient``（通用 HTTP 请求）
都实现这个协议，因此同一套 ``op/query/repeat/when`` 步骤语义可以同时驱动
两类活动，新增活动只需写配置，不必改引擎。
"""

from __future__ import annotations

from typing import Any, Protocol


class StepClient(Protocol):
    """执行 ``flow_id`` 对应的一次业务请求，并保留步骤详情。"""

    details: list[str]

    def op(
        self, flow_id: str, label: str, extra: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """执行一次操作，返回响应字典；业务失败抛 ``ActivityError``。"""
        ...

    def op_expect_done(
        self,
        flow_id: str,
        label: str,
        done_detail: str,
        already_detail: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        """执行操作并把「已达成」类错误转成跳过详情。"""
        ...
