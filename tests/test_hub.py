"""热更新核心逻辑测试（离线：全部用内存 fetch 函数，不联网）。"""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path

import pytest

from app.activities import config_loader
from app.activities.registry import all_activities
from app.hub import (
    HubError,
    LocalState,
    apply_update,
    build_manifest,
    parse_manifest,
    parse_version,
    plan_update,
    publish_definitions,
    raw_base_url,
    sha256_text,
    version_ge,
)

MINIMAL = {
    "code": "hub_demo",
    "name": "热更新演示",
    "engine": "http",
    "url": "https://example.com",
    "requests": {"ping": {"url": "https://example.com/ping", "method": "GET"}},
    "steps": [{"flow_id": "ping", "label": "探测", "detail": "探测完成"}],
}


@pytest.fixture
def defs_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path, None, None]:
    all_activities()  # 先在真实目录完成内置注册
    directory = tmp_path / "definitions"
    directory.mkdir()
    monkeypatch.setattr(config_loader, "DEFINITIONS_DIR", directory)
    yield directory
    # 恢复注册状态，避免污染其它测试（与 test_definition_store 一致）
    config_loader.DEFINITIONS_DIR = config_loader.BUILTIN_DEFINITIONS_DIR
    from app.activities import definition_store as store

    store.reload_activities()


def _write(path: Path, data: dict, version: str = "1") -> str:
    payload = {**data, "version": version}
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def _manifest_text(entries: list[tuple[str, str, str]], *, min_client: str = "0.0.0") -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "published_at": "2026-12-03T00:00:00+00:00",
            "min_client_version": min_client,
            "entries": [
                {
                    "filename": name,
                    "sha256": sha256_text(text),
                    "version": version,
                    "code": name.replace(".json", ""),
                    "name": name,
                }
                for name, text, version in entries
            ],
        },
        ensure_ascii=False,
    )


# ---------------- 版本闸门 ----------------


def test_version_compare() -> None:
    assert parse_version("v0.22.0") == (0, 22, 0)
    assert parse_version("0.9") == (0, 9, 0)
    assert version_ge("0.22.0", "0.21.9")
    assert version_ge("0.22.0", "0.22.0")
    assert not version_ge("0.21.0", "0.22.0")


def test_bad_manifest_rejected() -> None:
    with pytest.raises(HubError):
        parse_manifest("not json")
    with pytest.raises(HubError):
        parse_manifest(json.dumps({"schema_version": 2, "entries": []}))
    with pytest.raises(HubError):
        parse_manifest(
            json.dumps(
                {
                    "schema_version": 1,
                    "entries": [
                        {"filename": "../evil.json", "sha256": "0" * 64, "code": "x"}
                    ],
                }
            )
        )


def test_manifest_min_client_blocks_plan(defs_dir: Path) -> None:
    manifest = parse_manifest(_manifest_text([], min_client="99.0.0"))
    with pytest.raises(HubError, match="需要先更新客户端|需要客户端"):
        plan_update(manifest, defs_dir, LocalState.load(defs_dir), current_version="0.22.0")


# ---------------- 差异规划 ----------------


def test_plan_add_update_conflict(defs_dir: Path) -> None:
    existing = _write(defs_dir / "hub_demo.json", MINIMAL, "1")
    new_text = json.dumps({**MINIMAL, "name": "新版"}, ensure_ascii=False) + "\n"
    unmanaged_text = json.dumps(
        {**MINIMAL, "code": "another"}, ensure_ascii=False
    ) + "\n"
    _write(defs_dir / "another.json", {**MINIMAL, "code": "another"}, "1")
    manifest = parse_manifest(
        _manifest_text(
            [
                ("hub_demo.json", new_text, "2"),
                ("fresh.json", unmanaged_text, "1"),
            ]
        )
    )
    state = LocalState.load(defs_dir)
    state.entries["hub_demo.json"] = sha256_text(existing)
    plan = plan_update(manifest, defs_dir, state, current_version="0.22.0")
    by_name = {item.filename: item.action for item in plan}
    assert by_name["hub_demo.json"] == "update"
    assert by_name["fresh.json"] == "add"
    assert "another.json" not in by_name  # 本地独有文件不进入计划，更不会被删

    # 本地改过托管文件 → conflict，绝不覆盖
    (defs_dir / "hub_demo.json").write_text("{}", encoding="utf-8")
    plan = plan_update(manifest, defs_dir, state, current_version="0.22.0")
    assert next(i for i in plan if i.filename == "hub_demo.json").action == "conflict"


# ---------------- 应用更新 ----------------


def test_apply_update_verifies_and_backs_up(defs_dir: Path) -> None:
    old = _write(defs_dir / "hub_demo.json", MINIMAL, "1")
    new = json.dumps({**MINIMAL, "name": "新版名称"}, ensure_ascii=False) + "\n"
    manifest = parse_manifest(_manifest_text([("hub_demo.json", new, "2")]))
    state = LocalState.load(defs_dir)
    state.entries["hub_demo.json"] = sha256_text(old)
    plan = plan_update(manifest, defs_dir, state, current_version="0.22.0")
    fetched: list[str] = []

    def fetch(url: str) -> str:
        fetched.append(url)
        return new

    result = apply_update(
        "https://raw.example/definitions", manifest, plan, defs_dir, fetch
    )
    assert result.applied == ["hub_demo.json"]
    assert fetched == ["https://raw.example/definitions/hub_demo.json"]
    saved = json.loads((defs_dir / "hub_demo.json").read_text(encoding="utf-8"))
    assert saved["name"] == "新版名称"
    assert (defs_dir / ".hub-state").exists()
    assert (defs_dir / ".hub-backup" / "hub_demo.json.2.bak").read_text(
        encoding="utf-8"
    ) == old
    assert "hub_demo" in result.reloaded or result.reloaded  # 热重载发生


def test_apply_skips_sha_mismatch(defs_dir: Path) -> None:
    new = json.dumps({**MINIMAL, "name": "新版名称"}, ensure_ascii=False) + "\n"
    manifest = parse_manifest(_manifest_text([("fresh.json", new, "1")]))
    plan = plan_update(manifest, defs_dir, LocalState.load(defs_dir))
    result = apply_update(
        "https://raw.example", manifest, plan, defs_dir, lambda url: "被篡改的内容"
    )
    assert not result.applied
    assert any("sha256" in s for s in result.skipped)
    assert not (defs_dir / "fresh.json").exists()


def test_apply_skips_invalid_config(defs_dir: Path) -> None:
    text = json.dumps({"code": "x"}, ensure_ascii=False)
    manifest = parse_manifest(_manifest_text([("broken.json", text, "1")]))
    plan = plan_update(manifest, defs_dir, LocalState.load(defs_dir))
    result = apply_update("https://raw.example", manifest, plan, defs_dir, lambda url: text)
    assert not result.applied
    assert any("校验失败" in s for s in result.skipped)
    assert not (defs_dir / "broken.json").exists()


def test_dry_run_writes_nothing(defs_dir: Path) -> None:
    new = json.dumps({**MINIMAL, "code": "dry_run_act"}, ensure_ascii=False) + "\n"
    manifest = parse_manifest(_manifest_text([("dry.json", new, "1")]))
    plan = plan_update(manifest, defs_dir, LocalState.load(defs_dir))
    result = apply_update(
        "https://raw.example",
        manifest,
        plan,
        defs_dir,
        lambda url: pytest.fail("dry-run 不应下载"),
        dry_run=True,
    )
    assert result.applied == ["dry.json (dry-run)"]
    assert not (defs_dir / "dry.json").exists()


# ---------------- 发布端 ----------------


def test_build_and_publish_manifest(defs_dir: Path) -> None:
    _write(defs_dir / "hub_demo.json", MINIMAL, "3")
    manifest = build_manifest(defs_dir, min_client_version="0.23.0")
    assert manifest.min_client_version == "0.23.0"
    assert len(manifest.entries) == 1
    assert manifest.entries[0].version == "3"
    assert raw_base_url("a", "b", "main", "definitions").endswith("/main/definitions")

    puts: list[tuple[str, dict]] = []
    def fetch(url: str) -> dict:
        raise RuntimeError("404")
    def put(url: str, body: dict) -> None:
        puts.append((url, body))

    changed = publish_definitions(
        defs_dir,
        owner="owner",
        repo="repo",
        branch="main",
        path="definitions",
        token="token",
        fetch_json=fetch,
        put_json=put,
        min_client_version="0.23.0",
    )
    assert set(changed) == {"manifest.json", "hub_demo.json"}
    assert len(puts) == 2
    for _, body in puts:
        assert body["content"]  # base64 编码过
        assert body["message"].startswith("chore(hub)")
