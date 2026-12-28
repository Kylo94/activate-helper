"""当天补跑与按账号×日期去重测试。"""

from __future__ import annotations

import datetime
from pathlib import Path

from app.accounts import upsert_account_with_cookies
from app.config import Settings
from app.db import ensure_schema, init_db
from app.desktop import system_tasks
from app.services import daily_scheduler

NOW = datetime.datetime(2026, 12, 28, 10, 30)
TODAY = "2026-12-28"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        secret_key="test-secret-key-123",
        database_url=f"sqlite:///{tmp_path / 'daily.db'}",
    )


def _account(tmp_path: Path) -> tuple[int, Settings]:
    settings = _settings(tmp_path)
    init_db(settings.database_url)
    ensure_schema()
    account_id = upsert_account_with_cookies(
        name="大号",
        uin="o10001",
        cookies={"uin": "o10001", "skey": "raw-skey"},
        settings=settings,
    )
    return account_id, settings


def test_pending_checks_only_today(tmp_path: Path) -> None:
    account_id, _ = _account(tmp_path)
    assert daily_scheduler.candidate_days(days=3, now=NOW) == [
        "2026-12-26",
        "2026-12-27",
        "2026-12-28",
    ]
    # 历史日期漏跑不进入补跑队列：过去的活动状态无法补领
    assert daily_scheduler.pending_days(account_id, now=NOW) == [TODAY]
    daily_scheduler.mark_day(account_id, TODAY)
    daily_scheduler.mark_day(account_id, TODAY)  # 幂等
    assert daily_scheduler.marked_days(account_id) == {TODAY}
    assert daily_scheduler.pending_days(account_id, now=NOW) == []
    assert daily_scheduler.daily_status(account_id, now=NOW) == {
        "account_id": account_id,
        "days": ["2026-12-26", "2026-12-27", TODAY],
        "done": [TODAY],
        "pending": [],
    }


def test_catchup_runs_today_once(tmp_path: Path) -> None:
    account_id, settings = _account(tmp_path)
    calls: list[int] = []

    def executor(
        acc_id: int, _settings: Settings, _code: str | None
    ) -> tuple[int, list[str], list[object]]:
        calls.append(acc_id)
        return 1, [], []

    report = daily_scheduler.run_daily_catchup(
        account_id, settings, now=NOW, executor=executor
    )
    assert report.days_run == [TODAY]
    assert report.days_checked == [TODAY]
    assert report.executed == 1
    assert calls == [account_id]

    again = daily_scheduler.run_daily_catchup(
        account_id, settings, now=NOW, executor=executor
    )
    assert again.days_run == []
    assert again.executed == 0
    assert calls == [account_id]


def test_catchup_does_not_replay_past_days(tmp_path: Path) -> None:
    """即使过去几天都没有执行标记，补跑也只执行今天一次。"""
    account_id, settings = _account(tmp_path)
    calls: list[int] = []

    def executor(
        acc_id: int, _settings: Settings, _code: str | None
    ) -> tuple[int, list[str], list[object]]:
        calls.append(acc_id)
        return 2, [], []

    report = daily_scheduler.run_daily_catchup(
        account_id, settings, now=NOW, executor=executor
    )
    assert report.days_run == [TODAY]
    assert calls == [account_id]


def test_catchup_retries_day_when_no_activity_executed(tmp_path: Path) -> None:
    account_id, settings = _account(tmp_path)
    zero = lambda *_args: (0, [], [])  # noqa: E731
    first = daily_scheduler.run_daily_catchup(
        account_id, settings, now=NOW, executor=zero
    )
    assert first.days_run == []
    assert "保留补跑标记待重试" in "\n".join(first.lines)
    assert daily_scheduler.pending_days(account_id, now=NOW) == [TODAY]


def test_cli_catch_up_and_daily_status(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    from app import cli

    account_id, settings = _account(tmp_path)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "list_accounts", lambda: [type("A", (), {"id": account_id})()])
    monkeypatch.setattr(
        daily_scheduler,
        "run_daily_catchup",
        lambda acc_id, cfg: daily_scheduler.CatchupReport(
            account_id=acc_id, days_run=[TODAY], executed=2
        ),
    )
    assert cli.main(["run", "--all", "--catch-up"]) == 0
    log_text = (tmp_path / "cli-run.log").read_text(encoding="utf-8")
    assert "开始执行" in log_text and "执行结束" in log_text
    assert cli.main(["daily-status"]) == 0


def test_system_schedule_command_enables_catchup() -> None:
    assert "run --all --catch-up" in system_tasks.schedule_command()
    assert "run --all --catch-up" in system_tasks.SCHEDULE_HELP
