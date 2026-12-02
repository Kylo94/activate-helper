"""小酱油活动单测：异常回包不得打穿为 internal 异常。"""

from typing import Any

import pytest

from app.activities.builtin.xiaojiangyou import (
    _CERTIFICATE_DEFAULT,
    _extract_answer_content,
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


@pytest.mark.parametrize(
    ("answer", "index", "expected"),
    [
        # 正常形态
        ({"result": {"answer": [{"content": '{"token":"t"}'}]}}, 0, '{"token":"t"}'),
        ({"result": {"answer": [{"content": "a"}, {"content": "b"}]}}, 1, "b"),
        # 本次线上 TypeError 的真实回包：result 为字符串
        ({"result": "系统繁忙，请稍后再试"}, 0, ""),
        ({"result": "系统繁忙"}, 1, ""),
        # 其它异常形态
        ({"result": None}, 0, ""),
        ({}, 0, ""),
        ({"result": {"answer": None}}, 0, ""),
        ({"result": {"answer": []}}, 0, ""),
        ({"result": {"answer": [{"content": "x"}]}}, 5, ""),
        ({"result": {"answer": ["not-a-dict"]}}, 0, ""),
        ({"result": {"answer": [{}]}}, 0, ""),
        ({"result": {"answer": [{"content": None}]}}, 0, ""),
        ({"result": {"answer": [{"content": 123}]}}, 0, ""),
    ],
)
def test_extract_answer_content_tolerates_all_shapes(
    answer: dict[str, Any], index: int, expected: str
) -> None:
    """ask 接口异常回包（字符串 result 等）不得再抛 TypeError。"""
    assert _extract_answer_content(answer, index) == expected


def test_ask_string_result_from_real_jsonp_response() -> None:
    """真实 JSONP 回包 result 为字符串时，提取 content 全链路返回空串。"""
    raw = 'jQuery123({"result":"系统繁忙，请稍后再试"});'
    answer = _jsonp_to_dict(raw)
    assert _extract_answer_content(answer, 0) == ""
