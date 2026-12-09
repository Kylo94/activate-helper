"""机器码采集测试：确定性、缓存复用、可重置。"""

from __future__ import annotations

from app import machine_id


def test_hash_is_deterministic_and_32_hex() -> None:
    a = machine_id._hash(["uuid-1", "mac-2"])
    b = machine_id._hash(["uuid-1", "mac-2"])
    assert a == b
    assert len(a) == 32
    int(a, 16)  # 合法十六进制


def test_hash_differs_by_parts() -> None:
    assert machine_id._hash(["a"]) != machine_id._hash(["b"])


def test_cache_reuse_and_reset(monkeypatch, tmp_path) -> None:
    calls = []

    def fake_compute() -> str:
        calls.append(1)
        return "abc123"

    monkeypatch.setattr(machine_id, "cache_path", lambda: tmp_path / "mid")
    monkeypatch.setattr(machine_id, "compute_machine_id", fake_compute)

    assert machine_id.get_machine_id() == "abc123"
    assert machine_id.get_machine_id() == "abc123"
    assert len(calls) == 1  # 第二次走缓存

    assert machine_id.reset_machine_id() == "abc123"
    assert len(calls) == 2
