"""源码 / Docker 启动入口：先挂载热更新覆盖层，再进入 CLI。

打包版由 ``packaging/entrypoint.py`` 做同样的事并额外处理桌面面板与 freeze_support；
Docker 里直接 ``python -m boot_main ui ...``，避免绕过热更新。必须保证本模块在导入
``app`` 之前调用 ``install_overlay()``。
"""

from __future__ import annotations

from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    from app_update_boot import install_overlay

    install_overlay()
    from app.cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
