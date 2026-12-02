"""活动链接转草稿测试（离线，不联网）。"""

from __future__ import annotations

import pytest

from app.activities.config_loader import validate_config_data
from app.activities.scaffold import (
    ScaffoldResult,
    scaffold_from_url,
    scaffold_http,
    scaffold_ide,
)


def test_ide_draft_uses_flows() -> None:
    desc = {
        "flows": {
            "1001": {"sName": "每日签到"},
            "1002": {"sName": "累计奖励"},
        }
    }
    result = scaffold_ide("https://comm.ams.game.qq.com/ide/page/12345", "12345", desc)
    assert result.source == "ide"
    assert result.config["engine"] == "ide"
    assert result.config["activity_id"] == "12345"
    assert len(result.config["steps"]) == 2
    assert result.config["steps"][0]["flow_id"] == "1001"
    assert "每日签到" in result.config["steps"][0]["label"]
    validate_config_data(result.config, "ide-draft")  # 草稿必须能直接进编辑器


def test_ide_draft_without_flows_has_todo() -> None:
    result = scaffold_ide("https://comm.ams.game.qq.com/ide/page/999", "999", {})
    assert result.config["steps"][0]["flow_id"] == "REPLACE_ME"
    assert any("flow_id" in w for w in result.warnings)
    validate_config_data(result.config, "ide-empty")


def test_http_draft_extracts_candidate_urls() -> None:
    html = """
    <html><script>
      var q = "https://api.example.com/dnf/act/query";
      fetch("https://api.example.com/dnf/act/claim");
    </script></html>
    """
    result = scaffold_http("https://act.example.com/dnf/sign?activity_id=88", "88", html)
    assert result.source == "http"
    assert result.config["engine"] == "http"
    assert "api.example.com" in result.config["requests"]["query"]["url"]
    assert any("抓包" in w for w in result.warnings)
    validate_config_data(result.config, "http-draft")


def test_http_draft_without_candidates_uses_todo() -> None:
    result = scaffold_http("https://act.example.com/dnf/sign", "", "<html></html>")
    assert any("手动填入" in w for w in result.warnings)
    assert "待人工确认" in result.config["requests"]["query"]["url"]
    validate_config_data(result.config, "http-empty")


def test_scaffold_from_url_dispatches() -> None:
    ide = scaffold_from_url(
        "https://comm.ams.game.qq.com/ide/page/777",
        fetch_json=lambda url: {"flows": {"7": {}}},
        fetch_text=lambda url: pytest.fail("IDE 不应抓 HTML"),
    )
    assert ide.source == "ide"

    http = scaffold_from_url(
        "https://act.qq.com/dnf/sign?activity_id=5",
        fetch_json=lambda url: pytest.fail("HTTP 不应拉 desc"),
        fetch_text=lambda url: "https://api.example.com/dnf/act/x",
    )
    assert http.source == "http"
    assert http.config["code"] == "auto_http_5"


def test_scaffold_rejects_bad_url() -> None:
    with pytest.raises(ValueError, match="完整的 http"):
        scaffold_from_url(
            "not-a-url",
            fetch_json=lambda url: {},
            fetch_text=lambda url: "",
        )


def test_report_lists_warnings() -> None:
    result = ScaffoldResult(config={"code": "x"}, warnings=["第一项", "第二项"], source="ide")
    report = result.report()
    assert "第一项" in report and "第二项" in report
    assert "来源识别：ide" in report
