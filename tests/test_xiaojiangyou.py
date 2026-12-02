"""小酱油活动单测：异常回包不得打穿为 internal 异常。"""

from typing import Any

import pytest

from app.activities.builtin.xiaojiangyou import (
    _CERTIFICATE_DEFAULT,
    _extract_certificate,
    _jsonp_to_dict,
)


@pytest.mark.parametrize(
    ("info", "expected"),
    [
        ({"result": {"certificate": "real-cert"}}, "real-cert"),
        ({"result": {}}, _CERTIFICATE_DEFAULT),
        ({"result": "系统繁忙，请稍后再试"}, _CERTIFICATE_DEFAULT),
        ({"result": None}, _CERTIFICATE_DEFAULT),
        ({}, _CERTIFICATE_DEFAULT),
        ({"result": ["unexpected"]}, _CERTIFICATE_DEFAULT),
    ],
)
def test_extract_certificate_tolerates_all_result_shapes(
    info: dict[str, Any], expected: str
) -> None:
    assert _extract_certificate(info) == expected


def test_string_result_from_real_jsonp_response() -> None:
    """服务端 result 字段为字符串时，解析+提取全链路不抛异常。"""
    raw = 'jQuery123({"result":"系统繁忙，请稍后再试"});'
    info = _jsonp_to_dict(raw)
    assert _extract_certificate(info) == _CERTIFICATE_DEFAULT
