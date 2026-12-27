"""只读 MCP Server PoC 测试。

默认 `uv run pytest` 未安装 mcp 依赖组时整模块跳过；
完整验证请运行 `uv run --group mcp pytest tests/test_mcp_server.py`。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("mcp")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import mcp_server  # noqa: E402


def _current_version() -> str:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _rpc(proc: subprocess.Popen[str], msg: dict) -> dict:
    proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    while True:
        line = proc.stdout.readline()
        assert line, "MCP server 提前退出: " + proc.stderr.read()[:500]
        data = json.loads(line)
        if data.get("id") == msg.get("id"):
            return data


def test_stdio_protocol_exposes_only_readonly_tools() -> None:
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "mcp_server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        init = _rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            },
        )
        assert init["result"]["serverInfo"]["name"] == "dnf-helper-readonly"
        notify = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        proc.stdin.write(json.dumps(notify) + "\n")
        proc.stdin.flush()

        tools = _rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = {t["name"] for t in tools["result"]["tools"]}
        assert names == {
            "check_version_sync",
            "compare_server_bundle",
            "query_recent_runs",
            "list_activity_definitions",
            "tail_service_log",
        }
        for tool in tools["result"]["tools"]:
            assert tool["annotations"]["readOnlyHint"] is True

        called = _rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "check_version_sync", "arguments": {}},
            },
        )
        payload = json.loads(called["result"]["content"][0]["text"])
        assert payload["mismatch_count"] == 0
        assert payload["current_version"] == _current_version()

        resources = _rpc(
            proc, {"jsonrpc": "2.0", "id": 4, "method": "resources/list", "params": {}}
        )
        assert resources["result"]["resources"][0]["uri"] == "dnf://version-rules"
    finally:
        if proc.stdin:
            proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=5)
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()


def test_check_version_sync_matches_script() -> None:
    result = mcp_server.check_version_sync()
    assert result["rules"] == len(mcp_server._sync_version_module().RULES)
    assert result["mismatch_count"] == 0


def test_compare_server_bundle_uses_fixed_readonly_ssh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}
    current = _current_version()
    payload = (
        f'{{"bundle_version": 47, "client_version": "{current}", "files": 128}}'
    )

    def fake_run(cmd: list[str], **kwargs: object) -> SimpleNamespace:
        captured["cmd"] = cmd
        captured["timeout"] = kwargs.get("timeout")
        stdout = f'version = "{current}"\n' + payload + "\n"
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(mcp_server.subprocess, "run", fake_run)
    result = mcp_server.compare_server_bundle()
    assert result["aligned"] is True
    assert result["latest_bundle"]["bundle_version"] == 47
    cmd = captured["cmd"]
    assert isinstance(cmd, list) and cmd[0] == "ssh"
    assert "root@kylols.top" in cmd
    assert "-o" in cmd and "BatchMode=yes" in cmd


def test_query_recent_runs_readonly_and_redacted() -> None:
    db = mcp_server._local_data_dir() / "dnf_helper_local.db"
    if not db.exists():
        pytest.skip("本地运行记录数据库不存在")
    result = mcp_server.query_recent_runs(limit=3, status="failed")
    assert result["count"] <= 3
    for run in result["runs"]:
        assert run["status"] == "failed"
        assert "skey_enc" not in run and "cookies_enc" not in run
        assert "<redacted>" not in run["message"] or len(run["message"]) <= 240
    with pytest.raises(ValueError):
        mcp_server.query_recent_runs(status="invalid; DROP TABLE run_records")


def test_redact_sensitive_patterns() -> None:
    cleaned = mcp_server._redact(
        "uin=369505787 url=https://example.test/check?ptsigx=abc 123456789"
    )
    assert "369505787" not in cleaned
    assert "123456789" not in cleaned
    assert "<url>" in cleaned and "<redacted>" in cleaned


def test_list_activity_definitions_returns_metadata_only() -> None:
    result = mcp_server.list_activity_definitions()
    assert set(result) == {"builtin", "custom", "paid"}
    assert result["builtin"]["count"] > 0
    for item in result["builtin"]["items"]:
        assert set(item) == {"file", "code", "name"}


def test_version_rules_resource_is_valid_json() -> None:
    payload = json.loads(mcp_server.version_rules())
    assert payload["current_version"] == _current_version()
    assert len(payload["rules"]) == 11
