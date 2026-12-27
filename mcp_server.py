"""只读 MCP Server PoC：把项目的排查能力暴露成标准 AI 工具。

启动（stdio，由 AI 客户端按需拉起，无需常驻服务）：
    uv run --group mcp python mcp_server.py

安全边界：
- 只暴露只读工具，不提供任意命令执行、不写文件、不发更新包；
- 只查 run_records，绝不触碰 credentials / secret.key / 登录态表；
- 服务端 SSH 命令为固定常量，不接受用户传入主机或命令。
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

ROOT = Path(__file__).resolve().parent
SERVER_HOST = "kylols.top"
SERVER_PROJECT = "/opt/dnf-license-server"
ALLOWED_STATUS = frozenset({"success", "failed", "skipped", "running"})

# 固定只读查询：服务端包版本 + 数据库最新 ClientBundleRecord 记录
REMOTE_CHECK_CMD = (
    f"cd {SERVER_PROJECT} && "
    "grep -m1 '^version' data/client_app/app/pyproject.toml && "
    ".venv/bin/python -c '"
    "import json;"
    "from sqlalchemy import select;"
    "from license_server.db import create_session, init_db;"
    "from license_server.models import ClientBundleRecord;"
    "from license_server.config import Settings;"
    "from license_server.paths import database_url;"
    "s=Settings();init_db(s.data_dir,database_url(s.data_dir));"
    "db=create_session();"
    "r=db.execute(select(ClientBundleRecord).order_by(ClientBundleRecord.version.desc()).limit(1)).scalars().first();"
    "m=json.loads(r.manifest_json);"
    "print(json.dumps({\"bundle_version\":r.version,\"client_version\":m.get(\"client_version\"),"
    "\"files\":len(m.get(\"files\",{})),\"notes\":m.get(\"notes\")}, ensure_ascii=False))'"
)

server = MCPServer(
    name="dnf-helper-readonly",
    version="0.1.0",
    instructions="dnf-helper 只读排查工具：版本同步、服务端更新包对比、运行记录、活动定义与日志。",
)


def _sync_version_module() -> Any:
    sys.path.insert(0, str(ROOT / "packaging"))
    import sync_version

    return sync_version


def _local_data_dir() -> Path:
    sys.path.insert(0, str(ROOT / "src"))
    from app.paths import user_data_dir

    return user_data_dir()


def _redact(text: str) -> str:
    """脱敏日志中的 URL 与长数字串（QQ 号 / token 片段）。"""
    text = re.sub(r"https?://\S+", "<url>", text)
    return re.sub(r"\d{8,}", "<redacted>", text)


@server.tool(annotations={"readOnlyHint": True, "destructiveHint": False})
def check_version_sync() -> dict[str, Any]:
    """校验项目版本声明是否与 pyproject.toml 单一真源一致。"""
    mod = _sync_version_module()
    full, baseline = mod.current_versions(ROOT)
    mismatches = [asdict(item) for item in mod.check(ROOT)]
    return {
        "current_version": full,
        "release_baseline": baseline,
        "rules": len(mod.RULES),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }


@server.tool(annotations={"readOnlyHint": True, "destructiveHint": False})
def compare_server_bundle() -> dict[str, Any]:
    """对比本地版本号与服务端 kylols.top 最新客户端热更新包（只读 SSH 查询）。"""
    local = _sync_version_module().current_versions(ROOT)[0]
    try:
        proc = subprocess.run(
            [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                "-p",
                "22",
                f"root@{SERVER_HOST}",
                REMOTE_CHECK_CMD,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"aligned": None, "local_version": local, "error": str(exc)}
    if proc.returncode != 0:
        return {
            "aligned": None,
            "local_version": local,
            "error": (proc.stderr or proc.stdout).strip()[:500],
        }

    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    server_version = ""
    bundle: dict[str, Any] = {}
    for line in lines:
        if line.startswith("version ="):
            server_version = line.split("=", 1)[1].strip().strip('"')
        elif line.startswith("{"):
            try:
                bundle = json.loads(line)
            except json.JSONDecodeError:
                pass
    return {
        "aligned": local == server_version == bundle.get("client_version"),
        "local_version": local,
        "server_pyproject_version": server_version,
        "latest_bundle": bundle,
        "server": SERVER_HOST,
    }


@server.tool(annotations={"readOnlyHint": True, "destructiveHint": False})
def query_recent_runs(limit: int = 10, status: str | None = None) -> dict[str, Any]:
    """查询本地最近运行记录，仅含 run_records（不含账号凭证与加密字段）。"""
    limit = max(1, min(50, limit))
    if status is not None and status not in ALLOWED_STATUS:
        raise ValueError(f"status 必须是 {sorted(ALLOWED_STATUS)} 之一")
    db_path = _local_data_dir() / "dnf_helper_local.db"
    if not db_path.exists():
        return {"count": 0, "runs": []}
    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        sql = (
            "SELECT r.id, g.name AS account, r.activity_code, r.status, "
            "r.started_at, r.message FROM run_records r "
            "LEFT JOIN game_accounts g ON g.id = r.game_account_id"
        )
        params: list[Any] = []
        if status is not None:
            sql += " WHERE r.status = ?"
            params.append(status)
        sql += " ORDER BY r.id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    runs = [
        {
            "id": row["id"],
            "account": row["account"],
            "activity_code": row["activity_code"],
            "status": row["status"],
            "started_at": row["started_at"],
            "message": _redact((row["message"] or "")[:240]),
        }
        for row in rows
    ]
    return {"count": len(runs), "runs": runs}


@server.tool(annotations={"readOnlyHint": True, "destructiveHint": False})
def list_activity_definitions() -> dict[str, Any]:
    """列出内置、自定义与收费活动定义文件的元信息（不返回完整内容）。"""
    data_dir = _local_data_dir()
    sources = {
        "builtin": ROOT / "src" / "app" / "activities" / "definitions",
        "custom": data_dir / "definitions",
        "paid": data_dir / "paid_activities",
    }
    result: dict[str, Any] = {}
    for label, directory in sources.items():
        items: list[dict[str, str]] = []
        if directory.is_dir():
            for path in sorted(directory.glob("*.json")):
                code, name = "", ""
                try:
                    payload = json.loads(path.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(payload, dict):
                        code = str(payload.get("code", ""))
                        name = str(payload.get("name") or payload.get("title") or "")
                except (OSError, json.JSONDecodeError):
                    pass
                items.append({"file": path.name, "code": code, "name": name})
        result[label] = {"count": len(items), "items": items}
    return result


@server.tool(annotations={"readOnlyHint": True, "destructiveHint": False})
def tail_service_log(lines: int = 30, keyword: str | None = None) -> dict[str, Any]:
    """读取桌面服务日志末尾若干行，可做关键词过滤，自动脱敏 URL 与长数字。"""
    lines = max(1, min(200, lines))
    log_path = Path.home() / ".dnf-helper" / "desktop-service.log"
    if not log_path.exists():
        return {"count": 0, "lines": []}
    content = log_path.read_bytes().decode("utf-8", errors="replace").splitlines()
    selected = content[-lines:]
    if keyword:
        selected = [line for line in selected if keyword in line]
    cleaned = [_redact(line)[:400] for line in selected]
    return {"count": len(cleaned), "lines": cleaned}


@server.resource("dnf://version-rules")
def version_rules() -> str:
    """版本同步规则的声明式清单（唯一真源来自 pyproject.toml）。"""
    mod = _sync_version_module()
    full, baseline = mod.current_versions(ROOT)
    return json.dumps(
        {
            "current_version": full,
            "release_baseline": baseline,
            "rules": [asdict(r) for r in mod.RULES],
        },
        ensure_ascii=False,
        indent=2,
    )


def main() -> None:
    asyncio.run(server.run_stdio_async())


if __name__ == "__main__":
    main()
