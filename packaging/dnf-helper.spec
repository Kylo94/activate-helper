# PyInstaller spec：把 dnf-helper 打成三平台单文件可执行文件。
# 用法：pyinstaller --noconfirm --distpath dist packaging/dnf-helper.spec
# 资源：活动定义 JSON 与 RSA 公钥必须打进包，否则 frozen 版启动即失败。
# 可写数据：SQLite / 自定义 definitions / 浏览器 profile 由 app.paths 落到 ~/.dnf-helper/。

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

a = Analysis(
    ["entrypoint.py"],
    pathex=["../src"],
    binaries=[],
    datas=[
        ("../src/app/activities/definitions", "app/activities/definitions"),
        ("../src/app/assets/public_key.der", "app/assets"),
        ("../src/app/assets/icon.png", "app/assets"),
    ]
    + collect_data_files("nicegui")
    + collect_data_files("segno"),
    hiddenimports=collect_submodules("nicegui") + [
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
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "mypy", "ruff", "playwright"],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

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
