# PyInstaller spec：三平台打包。
#   Windows / Linux：单文件可执行文件（沿用既有形态）。
#   macOS：onedir + BUNDLE 生成 .app（可双击、可拖进 Applications）；
#          PyInstaller 明确不推荐 onefile + .app（启动慢、与 macOS 安全机制冲突）。
# 用法：pyinstaller --noconfirm --distpath dist packaging/dnf-helper.spec
# 资源：活动定义 JSON 与 RSA 公钥必须打进包，否则 frozen 版启动即失败。
# 可写数据：SQLite / 自定义 definitions / 浏览器 profile 由 app.paths 落到 ~/.dnf-helper/。

import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# 版本号从 pyproject.toml 读，避免与发布版本脱节（.app 的 Info.plist 需要）。
_SPEC_DIR = Path(SPEC).resolve().parent
with (_SPEC_DIR.parent / "pyproject.toml").open("rb") as _f:
    APP_VERSION = tomllib.load(_f)["project"]["version"]

IS_MACOS = sys.platform == "darwin"

a = Analysis(
    ["entrypoint.py"],
    pathex=["../src"],
    binaries=[],
    datas=[
        ("../src/app/activities/definitions", "app/activities/definitions"),
        ("../src/app/assets/public_key.der", "app/assets"),
        ("../src/app/assets/icon.png", "app/assets"),
        # 版本单一来源：打包版读不到 importlib.metadata，运行时从这份 pyproject 取版本。
        ("../pyproject.toml", "app"),
    ]
    + collect_data_files("nicegui")
    + collect_data_files("segno"),
    # 授权服务端下发的 .py 插件在运行时才 import app.activities.plugin_api /
    # milo_common / kazan_common 等公共层，静态分析看不到这些 import；
    # 收集整个 app 包，避免打包版加载插件时静默失败（源码版不受影响）。
    hiddenimports=collect_submodules("nicegui")
    + collect_submodules("app")
    # cryptography 50.x 的 Rust 扩展是动态加载，第三方 hook 可能覆盖官方
    # hook-cryptography 导致 Windows 缺 _rust.pyd（启动报 No module named
    # cryptography.hazmat.bindings._rust）；显式收集全部子模块兜底。
    + collect_submodules("cryptography")
    + [
        "cryptography.hazmat.bindings._rust",
        "uvicorn",
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets.auto",
        "starlette",
        "sqlalchemy.dialects.sqlite",
        "tzdata",
        "tkinter",
        "tkinter.ttk",
        "tkinter.messagebox",
        "tkinter.font",
        # 启动引导器：在任何 app 模块导入前挂载客户端热更新覆盖层。
        "app_update_boot",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # playwright 及其 ~140MB node 驱动不随精简包打进 exe（体积与启动速度）；
    # 首次点「下载浏览器」时由 app.playwright_runtime 从授权服务器免费拉取对应平台
    # 的运行时到用户目录并注入 sys.path（见 docs/packaging.md）。
    excludes=["pytest", "mypy", "ruff", "playwright"],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

if IS_MACOS:
    # exclude_binaries=True：依赖由 COLLECT 收进 .app/Contents/Frameworks，
    # 而不是打进单文件 exe，这才是 macOS 认可的 bundle 结构。
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="dnf-helper",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        icon="../src/app/assets/app.icns",
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=False,
        name="dnf-helper",
    )
    app = BUNDLE(
        coll,
        name="dnf-helper.app",
        icon="../src/app/assets/app.icns",
        bundle_identifier="com.kylo.dnf-helper",
        version=APP_VERSION,
        info_plist={
            "CFBundleName": "DNF 蚊子腿助手",
            "CFBundleDisplayName": "DNF 蚊子腿助手",
            "CFBundleShortVersionString": APP_VERSION,
            "NSHighResolutionCapable": True,
        },
    )
else:
    # Windows / Linux 保持单文件 EXE（已验证形态，不改动）。
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        name="dnf-helper",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        icon="../src/app/assets/app.ico",
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
