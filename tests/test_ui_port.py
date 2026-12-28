"""Web UI 启动时的端口避让：端口占用自动改用可用端口。"""

from __future__ import annotations

from types import SimpleNamespace

import app.ui.app as ui_app

_SETTINGS = SimpleNamespace(secret_key="test-secret")


def test_run_uses_preferred_port_when_free(monkeypatch) -> None:
    monkeypatch.setattr(ui_app, "get_settings", lambda: _SETTINGS)
    monkeypatch.setattr(ui_app.services, "bootstrap", lambda settings: None)
    monkeypatch.setattr(ui_app, "build", lambda settings: None)

    configured: list[tuple[str, int]] = []

    def fake_configure(host: str, port: int) -> None:
        configured.append((host, port))

    monkeypatch.setattr(ui_app.share_relay, "configure", fake_configure)
    relay_calls: list[tuple[str, int]] = []
    monkeypatch.setattr(
        ui_app.share_relay,
        "start_lan_relay",
        lambda _settings, host, port: relay_calls.append((host, port)) or None,
    )
    monkeypatch.setattr(
        ui_app.web_auth, "install_auth_middleware", lambda _settings, _host: "session-secret"
    )

    started: dict[str, object] = {}

    def fake_ui_run(**kwargs) -> None:
        started.update(kwargs)

    monkeypatch.setattr(ui_app.ui, "run", fake_ui_run)
    monkeypatch.setattr(
        "app.desktop.environment.find_available_port", lambda port, host: 8080
    )

    assert ui_app.run(host="0.0.0.0", port=8080) == 8080
    assert configured == [("0.0.0.0", 8080)]
    assert relay_calls == [("0.0.0.0", 8080)]
    assert started["port"] == 8080
    assert started["storage_secret"] == "session-secret"


def test_run_falls_back_to_available_port(monkeypatch) -> None:
    """8080 被占用时 run() 改用 find_available_port 给出的端口。"""
    monkeypatch.setattr(ui_app, "get_settings", lambda: _SETTINGS)
    monkeypatch.setattr(ui_app.services, "bootstrap", lambda settings: None)
    monkeypatch.setattr(ui_app, "build", lambda settings: None)

    configured: list[int] = []
    monkeypatch.setattr(
        ui_app.share_relay, "configure", lambda host, port: configured.append(port)
    )
    monkeypatch.setattr(ui_app.share_relay, "start_lan_relay", lambda *_args: None)
    monkeypatch.setattr(
        ui_app.web_auth, "install_auth_middleware", lambda _settings, _host: "session-secret"
    )

    started: dict[str, object] = {}
    monkeypatch.setattr(ui_app.ui, "run", lambda **kwargs: started.update(kwargs))
    monkeypatch.setattr(
        "app.desktop.environment.find_available_port", lambda port, host: 8090
    )

    assert ui_app.run(host="0.0.0.0", port=8080) == 8090
    assert configured == [8090]
    assert started["port"] == 8090
