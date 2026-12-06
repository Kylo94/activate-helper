"""助手 WebView DevTools 自动抓取：URL 解析与账号校验测试。"""

from __future__ import annotations

import pytest

from app.sessions.helper_cdp import (
    HelperTickets,
    check_uin_matches,
    parse_h5_url,
)

_H5_URL = (
    "https://dzhu.qq.com/fe/dnf/calculation4.0/?userId=504051073&token=6C6bNrA4"
    "&uniqueRoleId=3482436497&uin=o903467977&toUin=903467977&nickname=Kylo"
)


def test_parse_h5_url_extracts_three_credentials() -> None:
    tickets = parse_h5_url(_H5_URL)
    assert tickets.credentials == {
        "helper_userId": "504051073",
        "helper_token": "6C6bNrA4",
        "helper_roleId": "3482436497",
    }
    assert tickets.uin == "o903467977"
    assert tickets.nickname == "Kylo"


def test_parse_h5_url_ignores_other_pages() -> None:
    assert parse_h5_url("https://dzhu.qq.com/fe/dnf/other/?userId=1&token=2").credentials == {}
    assert parse_h5_url("https://dnf.txmmp.cn/?userId=1&token=2").credentials == {}
    assert parse_h5_url("").credentials == {}


def test_parse_h5_url_requires_all_three() -> None:
    assert parse_h5_url(
        "https://dzhu.qq.com/fe/dnf/calculation4.0?userId=1&token=2"
    ).credentials == {}


def test_discover_sockets_only_helper_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """只认助手进程的 WebView socket，忽略系统浏览器等其他进程。"""
    import app.sessions.helper_cdp as cdp

    unix = (
        "000000 @browser_webview_devtools_remote_12996\n"
        "000000 @webview_devtools_remote_24156\n"
        "000000 @webview_devtools_remote_99999\n"
    )
    ps = (
        "USER PID CMD\n"
        "u0_a69 12996 com.android.browser\n"
        "u0_a218 24156 com.tencent.gamehelper.dnf\n"
        "u0_a1 99999 com.other.app\n"
    )
    monkeypatch.setattr(
        cdp,
        "_run_adb",
        lambda *a, **k: unix if any("unix" in str(x) for x in a) else ps,
    )
    assert cdp.discover_webview_sockets() == ["webview_devtools_remote_24156"]


def test_find_adb_falls_back_to_sdk_path(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """PATH 里没有 adb 时，从默认 SDK 路径兜底找到。"""
    import app.sessions.helper_cdp as cdp

    fake_sdk = tmp_path / "Library/Android/sdk/platform-tools"
    fake_sdk.mkdir(parents=True)
    fake_adb = fake_sdk / "adb"
    fake_adb.write_text("")
    fake_adb.chmod(0o755)

    monkeypatch.setattr(cdp.shutil, "which", lambda _: None)
    monkeypatch.setattr(cdp.Path, "home", lambda: tmp_path)
    assert cdp.find_adb() == str(fake_adb)


def test_device_status_reports_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    """adb 不可用时给出可诊断信息，而不是笼统报「无设备」。"""
    import app.sessions.helper_cdp as cdp

    monkeypatch.setattr(cdp.shutil, "which", lambda _: "/fake/adb")
    monkeypatch.setattr(cdp, "_run_adb", lambda *a, **k: "List of devices attached\n")
    online, diag = cdp.device_status()
    assert online is False
    assert "/fake/adb" in diag
    assert "devices 无输出" in diag

    monkeypatch.setattr(
        cdp,
        "_run_adb",
        lambda *a, **k: "List of devices attached\nxyz\tdevice\n",
    )
    online, diag = cdp.device_status()
    assert online is True
    assert "xyz\tdevice" in diag


def test_check_uin_matches() -> None:
    tickets = HelperTickets(credentials={}, uin="o903467977", nickname="Kylo")
    check_uin_matches(tickets, "o903467977")
    check_uin_matches(tickets, "903467977")
    with pytest.raises(ValueError, match="不一致"):
        check_uin_matches(tickets, "o123456")
