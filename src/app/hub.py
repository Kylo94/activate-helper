"""活动定义热更新：以 GitHub 仓库作为"服务器"，无需自建后端。

设计要点：
- 远端仓库只需放一个 ``manifest.json`` 和若干 ``*.json`` 定义文件（可用 GitHub raw 访问）。
- manifest 声明 ``min_client_version``：远端活动若要求更高客户端版本，客户端拒绝应用并提示升级，
  避免"新 JSON 用了旧引擎不认识的字段"造成静默错误。
- 本地维护 ``.hub-state`` 记录每个托管文件的来源 sha256。若用户用编辑器改过托管文件，
  视为冲突并跳过（不会静默覆盖用户的修改）。
- 所有写操作经 ``definition_store`` 校验 + 原子替换；覆盖前先备份到 ``.hub-backup/``。
- 网络层用可注入的 fetch 函数，测试时完全离线。

仓库布局示例（GitHub）：
    definitions/
        manifest.json
        dnf_bbs_signin.json
        ...
"""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.activities import config_loader, definition_store
from app.core.constants import APP_VERSION

MANIFEST_NAME = "manifest.json"
# 注意：不能有 .json 后缀，否则会被 definition_store.reload_activities() 的 *.json 扫到
STATE_NAME = ".hub-state"
BACKUP_DIR_NAME = ".hub-backup"


def sha256_text(text: str) -> str:
    """统一按 \n 归一化后再算 sha256。

    关键：Windows 上 Path.write_text 会把 \n 写成 \r\n，若直接用 read_bytes 算哈希，
    同一个文件在 Windows / Linux 会得到不同 sha，导致"本地改动"误判。
    归一化后发布端与客户端得到一致结果。"""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 版本比较：只比较数字段，形如 0.22.0 / 0.9.1
# ---------------------------------------------------------------------------


def parse_version(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in str(value).strip().lstrip("v").split("."):
        digits = ""
        for char in chunk:
            if char.isdigit():
                digits += char
            else:
                break
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def version_ge(current: str, required: str) -> bool:
    return parse_version(current) >= parse_version(required)


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass
class ManifestEntry:
    filename: str
    sha256: str
    version: str
    code: str
    name: str = ""
    min_client_version: str = "0.0.0"


@dataclass
class Manifest:
    schema_version: int
    published_at: str
    min_client_version: str
    entries: list[ManifestEntry] = field(default_factory=list)

    def by_filename(self) -> dict[str, ManifestEntry]:
        return {entry.filename: entry for entry in self.entries}


@dataclass
class LocalState:
    """本地记录的托管文件来源，用于识别本地改动。"""

    entries: dict[str, str] = field(default_factory=dict)  # filename -> 拉取时的 sha256

    @classmethod
    def load(cls, directory: Path) -> LocalState:
        path = directory / STATE_NAME
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        entries = data.get("entries") if isinstance(data, dict) else None
        if not isinstance(entries, dict):
            return cls()
        return cls(entries={str(k): str(v) for k, v in entries.items()})

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / STATE_NAME
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps({"entries": self.entries}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)


# ---------------------------------------------------------------------------
# manifest 解析与拉取
# ---------------------------------------------------------------------------


class HubError(RuntimeError):
    """远端 manifest 不合法或更新过程失败。"""


def parse_manifest(text: str) -> Manifest:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HubError(f"manifest.json 不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise HubError("manifest.json 根节点必须是对象")
    schema = data.get("schema_version")
    if schema != 1:
        raise HubError(f"不支持的 manifest schema_version：{schema!r}（需要 1）")
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise HubError("manifest.json 缺少 entries 数组")
    entries: list[ManifestEntry] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            raise HubError(f"entries[{index}] 必须是对象")
        filename = str(item.get("filename") or "")
        if not definition_store._FILENAME_RE.fullmatch(filename):
            raise HubError(f"entries[{index}].filename 非法：{filename!r}")
        if filename in seen:
            raise HubError(f"manifest 中文件名重复：{filename}")
        seen.add(filename)
        sha = str(item.get("sha256") or "")
        if len(sha) != 64 or any(c not in "0123456789abcdefABCDEF" for c in sha):
            raise HubError(f"entries[{index}].sha256 非法：{sha!r}")
        code = str(item.get("code") or "")
        if not code:
            raise HubError(f"entries[{index}].code 不能为空")
        entries.append(
            ManifestEntry(
                filename=filename,
                sha256=sha.lower(),
                version=str(item.get("version") or "0"),
                code=code,
                name=str(item.get("name") or ""),
                min_client_version=str(item.get("min_client_version") or "0.0.0"),
            )
        )
    return Manifest(
        schema_version=1,
        published_at=str(data.get("published_at") or ""),
        min_client_version=str(data.get("min_client_version") or "0.0.0"),
        entries=entries,
    )


def build_manifest(directory: Path, *, min_client_version: str = "0.0.0") -> Manifest:
    """从本地定义目录生成 manifest（发布端使用）。"""
    entries: list[ManifestEntry] = []
    if directory.exists():
        for path in sorted(directory.glob("*.json")):
            text = path.read_text(encoding="utf-8")
            data = config_loader.parse_config_text(text, path.name)
            entries.append(
                ManifestEntry(
                    filename=path.name,
                    sha256=sha256_text(text),
                    version=str(data.get("version") or "1"),
                    code=str(data["code"]),
                    name=str(data.get("name") or ""),
                    min_client_version=str(data.get("min_client_version") or "0.0.0"),
                )
            )
    return Manifest(
        schema_version=1,
        published_at=datetime.now(UTC).isoformat(timespec="seconds"),
        min_client_version=min_client_version,
        entries=entries,
    )


def manifest_to_text(manifest: Manifest) -> str:
    data = {
        "schema_version": manifest.schema_version,
        "published_at": manifest.published_at,
        "min_client_version": manifest.min_client_version,
        "entries": [
            {
                "filename": e.filename,
                "sha256": e.sha256,
                "version": e.version,
                "code": e.code,
                "name": e.name,
                "min_client_version": e.min_client_version,
            }
            for e in manifest.entries
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------------------
# 差异规划
# ---------------------------------------------------------------------------


@dataclass
class PlanItem:
    filename: str
    action: str  # add / update / unchanged / conflict / missing
    entry: ManifestEntry
    detail: str = ""


def plan_update(
    manifest: Manifest,
    directory: Path,
    state: LocalState,
    *,
    current_version: str = APP_VERSION,
) -> list[PlanItem]:
    """比较远端与本地，产出逐文件动作；不产生任何写操作。"""
    if not version_ge(current_version, manifest.min_client_version):
        raise HubError(
            f"活动包需要客户端 >= {manifest.min_client_version}，当前 {current_version}。"
            "请先更新客户端再同步活动。"
        )
    plan: list[PlanItem] = []
    for entry in manifest.entries:
        if not version_ge(current_version, entry.min_client_version):
            plan.append(
                PlanItem(
                    entry.filename,
                    "conflict",
                    entry,
                    f"需要客户端 >= {entry.min_client_version}，当前 {current_version}",
                )
            )
            continue
        path = directory / entry.filename
        if not path.exists():
            plan.append(PlanItem(entry.filename, "add", entry, "本地不存在，将新增"))
            continue
        local_sha = sha256_text(path.read_text(encoding="utf-8"))
        if local_sha == entry.sha256:
            plan.append(PlanItem(entry.filename, "unchanged", entry, "内容一致"))
            continue
        recorded = state.entries.get(entry.filename)
        if recorded and recorded != local_sha:
            plan.append(
                PlanItem(
                    entry.filename,
                    "conflict",
                    entry,
                    "本地已被修改（与上次同步记录不符），跳过以避免覆盖你的编辑",
                )
            )
        else:
            plan.append(
                PlanItem(entry.filename, "update", entry, "远端有更新，将备份后覆盖")
            )
    return plan


# ---------------------------------------------------------------------------
# 应用更新
# ---------------------------------------------------------------------------


@dataclass
class ApplyResult:
    applied: list[str]
    skipped: list[str]
    reloaded: list[str] = field(default_factory=list)
    backup_dir: Path | None = None


def apply_update(
    manifest_url: str,
    manifest: Manifest,
    plan: list[PlanItem],
    directory: Path,
    fetch_text: Callable[[str], str],
    *,
    dry_run: bool = False,
    current_version: str = APP_VERSION,
) -> ApplyResult:
    """按 plan 下载、校验、备份、写入并热重载。dry_run 只做规划不落盘。"""
    # 防御：即使调用方忘记先 plan，这里也再校验一次版本闸门
    if not version_ge(current_version, manifest.min_client_version):
        raise HubError(
            f"活动包需要客户端 >= {manifest.min_client_version}，当前 {current_version}"
        )
    directory.mkdir(parents=True, exist_ok=True)
    result = ApplyResult(applied=[], skipped=[])
    state = LocalState.load(directory)
    backup_dir = directory / BACKUP_DIR_NAME
    changes: list[tuple[str, str, ManifestEntry]] = []

    for item in plan:
        if item.action not in ("add", "update"):
            result.skipped.append(f"{item.filename}: {item.detail or item.action}")
            continue
        if dry_run:
            result.applied.append(f"{item.filename} (dry-run)")
            continue
        url = f"{manifest_url.rstrip('/')}/{item.filename}"
        text = fetch_text(url).replace("\r\n", "\n")
        actual = sha256_text(text)
        if actual != item.entry.sha256:
            result.skipped.append(
                f"{item.filename}: sha256 不匹配（期望 {item.entry.sha256[:12]}…，"
                f"实际 {actual[:12]}…），已跳过"
            )
            continue
        invalid = definition_store.validate_text(text, item.filename)
        if invalid:
            result.skipped.append(f"{item.filename}: 配置校验失败：{invalid}")
            continue
        path = directory / item.filename
        if path.exists():
            backup_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup_dir / f"{path.name}.{item.entry.version}.bak")
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(path)
        state.entries[item.filename] = actual
        changes.append((item.filename, text, item.entry))
        result.applied.append(item.filename)

    if changes and not dry_run:
        state.save(directory)
        # 用与 UI 保存一致的校验 + 注册链路，确保 code 冲突时能给出清晰错误
        try:
            result.reloaded = definition_store.reload_activities()
        except ValueError as exc:
            raise HubError(f"写入完成但热重载失败：{exc}") from exc
    result.backup_dir = backup_dir if backup_dir.exists() else None
    return result


# ---------------------------------------------------------------------------
# 发布端：生成 manifest + 推送到 GitHub Contents API
# ---------------------------------------------------------------------------


def github_contents_url(owner: str, repo: str, path: str, branch: str = "main") -> str:
    return (
        f"https://api.github.com/repos/{owner}/{repo}/contents/"
        f"{path.lstrip('/')}?ref={branch}"
    )


def raw_base_url(owner: str, repo: str, branch: str = "main", path: str = "definitions") -> str:
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path.strip('/')}"


def publish_definitions(
    directory: Path,
    *,
    owner: str,
    repo: str,
    branch: str,
    path: str,
    token: str,
    fetch_json: Callable[[str], Any],
    put_json: Callable[[str, dict[str, Any]], Any],
    min_client_version: str = "0.0.0",
) -> list[str]:
    """把本地定义目录发布到 GitHub（Contents API）。需 fine-grained PAT 与 contents:write。

    ``fetch_json`` / ``put_json`` 可注入以便测试；
    生产由 ``app.hub_github`` 提供基于 requests 的实现。
    """
    if not token:
        raise HubError("缺少 GitHub token，请在 .env 设置 DNF_HUB_TOKEN")
    manifest = build_manifest(directory, min_client_version=min_client_version)
    changed: list[str] = []
    files: list[tuple[str, str]] = [(MANIFEST_NAME, manifest_to_text(manifest))]
    for entry in manifest.entries:
        files.append((entry.filename, (directory / entry.filename).read_text(encoding="utf-8")))
    for filename, content in files:
        api_path = f"{path.strip('/')}/{filename}".lstrip("/")
        url = github_contents_url(owner, repo, api_path, branch)
        sha = ""
        try:
            existing = fetch_json(url)
            if isinstance(existing, dict) and existing.get("sha"):
                sha = str(existing["sha"])
        except Exception:
            sha = ""  # 文件不存在时 API 返回 404；这里容忍
        body: dict[str, Any] = {
            "message": f"chore(hub): sync {filename}",
            "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
            "branch": branch,
        }
        if sha:
            body["sha"] = sha
        put_json(url, body)
        changed.append(filename)
    return changed
