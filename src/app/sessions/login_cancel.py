"""登录等待的协作式取消信号。

有头浏览器登录（扫码 / 账密）的 ``wait_for_*`` 循环原本只靠 deadline 结束，
用户在 Web UI 取消或关闭页面后，后台线程仍会一直轮询到超时（默认 300 秒），
既占着线程池又让 Playwright 浏览器无法及时关闭。

这里提供两样东西：

- :class:`LoginCancel`：线程安全的取消标志。等待循环每轮检查 ``is_cancelled()``，
  UI 在取消 / 页面关闭时调用 ``cancel()``，线程即可在下一轮（最多 2 秒）干净退出，
  并在 ``finally`` 里关闭浏览器。
- :class:`LoginCancelled`：取消时从等待循环抛出的异常，UI 层据此结束并提示原因
  （如「页面已关闭，登录已取消」），不误报「登录失败」。它继承 ``BaseException``，
  确保不被中间的 ``except Exception``（如 ``auto_relogin``）吞掉，能一路传到 UI。
"""

from __future__ import annotations

import threading


class LoginCancelled(BaseException):
    """登录等待被用户取消或页面关闭中断，携带可展示的取消原因。"""

    def __init__(self, reason: str = "登录已取消") -> None:
        self.reason = reason
        super().__init__(reason)


class LoginCancel:
    """一次登录动作的取消标志，可在 UI 线程设置、在工作线程轮询。"""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason = "登录已取消"

    def cancel(self, reason: str = "登录已取消") -> None:
        """触发取消；首次调用的原因会保留，重复调用不覆盖。"""
        self._reason = reason
        self._event.set()

    @property
    def reason(self) -> str:
        return self._reason

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise LoginCancelled(self._reason)

    def wait(self, timeout: float) -> bool:
        """等取消信号；供等待循环替代 time.sleep 以便即时唤醒。"""
        return self._event.wait(timeout)
