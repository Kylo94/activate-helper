"""IDE 写操作限频退避测试（不触网）。"""

from __future__ import annotations

from typing import Any, cast

import pytest

from app.activities import ide
from app.activities.errors import ActivityError


class FakeHttpClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def post_form(self, url: str, data: dict[str, str], **_: Any) -> dict[str, Any]:
        self.calls += 1
        return self._responses.pop(0)


def _client(
    responses: list[dict[str, Any]], trace: list[dict[str, Any]] | None = None
) -> tuple[ide.IdeClient, FakeHttpClient]:
    http = FakeHttpClient(responses)
    client = ide.IdeClient(
        http=cast("Any", http),
        activity_id="59_25Jkod",
        act_url="https://dnf.qq.com/cp/celebration/",
        uin="o10001",
        skey="@skey",
        device_id="a" * 64,
        trace=trace,
    )
    client._token = lambda _: "TOKEN"  # type: ignore[method-assign]
    return client, http


RATE_LIMIT_1004 = {"iRet": "1004", "sMsg": "请求过于频繁，请稍后再试"}
RATE_LIMIT_NETBAR = {"iRet": "-1", "sMsg": "访问频率过快,请稍候重试!"}
DONE = {"iRet": "0", "sMsg": "已领取过/已结算，跳过"}


def test_is_rate_limit_only_matches_frequency_errors() -> None:
    assert ide.is_rate_limit(RATE_LIMIT_1004) is True
    assert ide.is_rate_limit(RATE_LIMIT_NETBAR) is True
    # 「访问人数过多」是签名参数变更的确定失败，换时间重试无效，不能当限频
    assert ide.is_rate_limit({"iRet": "-1", "sMsg": "目前访问人数过多！请稍后再试！"}) is False
    assert ide.is_rate_limit({"iRet": "301", "sMsg": "非常抱歉，该活动已经结束！"}) is False
    assert ide.is_rate_limit(DONE) is False


def test_op_retries_rate_limit_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(ide, "sleeper", waits.append)
    trace: list[dict[str, Any]] = []
    client, http = _client([RATE_LIMIT_1004, DONE], trace)

    res = client.op("646571", "累计抽奖奖励 6（20 次）")
    assert res == DONE
    assert http.calls == 2
    assert waits == [2.0]
    assert trace[0]["rate_limited"] is True
    assert trace[0]["ok"] is True


def test_op_uses_exponential_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(ide, "sleeper", waits.append)
    client, http = _client([RATE_LIMIT_1004, RATE_LIMIT_1004, RATE_LIMIT_NETBAR, DONE])

    assert client.op("646571", "累计抽奖奖励") == DONE
    assert http.calls == 4
    assert waits == [2.0, 4.0, 8.0]


def test_op_gives_up_after_three_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(ide, "sleeper", waits.append)
    client, http = _client([RATE_LIMIT_1004] * 4)

    with pytest.raises(ActivityError) as exc_info:
        client.op("646571", "累计抽奖奖励 6（20 次）")
    assert "请求过于频繁" in str(exc_info.value)
    assert "[iRet=1004]" in str(exc_info.value)
    assert http.calls == 4
    assert waits == [2.0, 4.0, 8.0]


def test_non_rate_limit_error_does_not_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(ide, "sleeper", waits.append)
    client, http = _client([{"iRet": "301", "sMsg": "该活动已经结束！"}])

    with pytest.raises(ActivityError) as exc_info:
        client.op("646571", "累计抽奖奖励")
    assert "该活动已经结束" in str(exc_info.value)
    assert http.calls == 1
    assert waits == []
