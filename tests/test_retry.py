"""重试与退避测试（不触网：注入假 session / 假活动）。"""

from pathlib import Path

import pytest
import requests

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import _REGISTRY
from app.config import Settings
from app.db import Base, create_session, get_engine, init_db
from app.http.client import HttpClient, HttpError
from app.models import GameAccount, LoginSession
from app.runner import run_activity_for_account
from app.security import encrypt_secret

SECRET_KEY = "test-secret"


class _FakeResponse:
    def __init__(self, status: int = 200, payload: dict | None = None, text: str = "") -> None:
        self.status_code = status
        self._payload = payload if payload is not None else {"ret": 0}
        self.text = text or str(payload)

    def json(self) -> dict:
        return self._payload


class _FakeSession:
    def __init__(self, responses: list[_FakeResponse | Exception]) -> None:
        self.responses = list(responses)
        self.calls = 0

    def post(self, *args, **kwargs) -> _FakeResponse:  # type: ignore[no-untyped-def]
        return self._next()

    def get(self, *args, **kwargs) -> _FakeResponse:  # type: ignore[no-untyped-def]
        return self._next()

    def _next(self) -> _FakeResponse:
        item = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        pass


def test_http_exponential_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """指数退避：第 n 次等待 backoff * 2^n，且最后一次失败不等待。"""
    sleeps: list[float] = []
    client = HttpClient(retries=3, backoff=0.5, sleep=sleeps.append)
    session = _FakeSession([requests.ConnectionError("boom")])
    monkeypatch.setattr(client, "_get_session", lambda: session)
    with pytest.raises(HttpError):
        client.get_json("http://example.com")
    # 3 次尝试：前两次等待 0.5 / 1.0，最后一次不等待
    assert sleeps == [0.5, 1.0]


def test_http_recovers_after_transient_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """前两次失败、第三次成功时返回正常结果。"""
    sleeps: list[float] = []
    client = HttpClient(retries=3, backoff=0.1, sleep=sleeps.append)
    session = _FakeSession(
        [
            requests.ConnectionError("boom"),
            _FakeResponse(504, text="gateway"),
            _FakeResponse(200, {"ret": 0}),
        ]
    )
    monkeypatch.setattr(client, "_get_session", lambda: session)
    assert client.get_json("http://example.com") == {"ret": 0}
    assert sleeps == [0.1, 0.2]


# ---- 活动级重试 ----

CODE_FLAKY = "fake_flaky"
CODE_FATAL = "fake_fatal"


class _FlakyActivity(Activity):
    code = CODE_FLAKY
    name = "网络抖动活动"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        calls = ctx.credentials.setdefault("__calls", "0")
        n = int(calls) + 1
        ctx.credentials["__calls"] = str(n)
        if n < 3:
            raise ActivityError("连接超时", kind=ErrorKind.NETWORK)
        return ActivityResult(True, "领取成功")


class _FatalActivity(Activity):
    code = CODE_FATAL
    name = "业务失败活动"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        raise ActivityError("风控拦截", kind=ErrorKind.RISK_CONTROL)


@pytest.fixture()
def seeded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    init_db(f"sqlite:///{tmp_path / 'r.db'}")
    Base.metadata.create_all(get_engine())
    with create_session() as db:
        acc = GameAccount(name="大号", uin="o10001")
        db.add(acc)
        db.flush()
        db.add(
            LoginSession(
                game_account_id=acc.id,
                skey_enc=encrypt_secret("@skey", SECRET_KEY),
            )
        )
        db.commit()
        aid = acc.id
    for fake in (_FlakyActivity, _FatalActivity):
        monkeypatch.setitem(_REGISTRY, fake.code, fake)
    monkeypatch.setattr("app.runner.time.sleep", lambda _: None)
    return aid


def _settings() -> Settings:
    return Settings(_env_file=None, secret_key=SECRET_KEY, activity_retries=3, retry_backoff=0.01)


def test_activity_retries_on_network_error(seeded: int) -> None:
    """网络错误重跑整个活动，第三次成功落库为 success 并带重试记录。"""
    record = run_activity_for_account(
        account_id=seeded, activity_code=CODE_FLAKY, settings=_settings()
    )
    assert record.status == "success"
    assert "网络异常" in (record.message or "")
    assert "第 1 次" in (record.message or "")
    assert "第 2 次" in (record.message or "")


def test_activity_no_retry_on_business_error(seeded: int) -> None:
    """风控等业务错误不重试，直接落库为 failed。"""
    record = run_activity_for_account(
        account_id=seeded, activity_code=CODE_FATAL, settings=_settings()
    )
    assert record.status == "failed"
    assert record.category == ErrorKind.RISK_CONTROL.value
    assert "重试" not in (record.message or "")
