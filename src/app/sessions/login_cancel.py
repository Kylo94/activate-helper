"""登录等待的协作式取消信号。

有头浏览器登录（扫码 / 账密）的 ``wait_for_*`` 循环原本只靠 deadline 结束，
用户在 Web UI 取消或关闭页面后，后台线程仍会一直轮询到超时（默认 300 秒），
既占着线程池又让 Playwright 浏览器无法及时关闭。

这里提供两样东西：

- :class:`LoginCancel`：线程安全的取消标志。等待循环每轮检查 ``is_cancelled()``，
  UI 在取消 / 页面关闭时调用 ``cancel()``，线程即可在下一轮（最多 2 秒）干净退出，
  并在 ``finally`` 里关闭浏览器。
- :class:`LoginCancelled`：取消时从等待循环抛出的异常，UI 层据此静默结束，
  不误报「登录失败」。它继承 ``BaseException``，确保不被中间的
  ``except Exception``（如 ``auto_relogin``）吞掉，能一路传到 UI 的取消处理。
"""

from __future__ import annotations

import threading


class LoginCancelled(BaseException):
    """登录等待被用户取消或页面关闭中断。UI 层应捕获并静默返回。"""


class LoginCancel:
    """一次登录动作的取消标志，可在 UI 线程设置、在工作线程轮询。"""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise LoginCancelled()

    def wait(self, timeout: float) -> bool:
        """等取消信号；供等待循环替代 time.sleep 以便即时唤醒。"""
        return self._event.wait(timeout)
