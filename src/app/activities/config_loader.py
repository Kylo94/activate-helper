"""JSON 活动配置加载与校验（支持 engine=ide 与 engine=http）。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from app.paths import default_definitions_dir, is_frozen, user_data_dir

BUILTIN_DEFINITIONS_DIR = default_definitions_dir()

# DNF_DEFINITIONS_DIR 可指向挂载卷，让 UI 里编辑的活动定义在容器重建后仍保留。
# 打包版默认落到用户可写目录（_MEIPASS 只读，不能直接保存）；源码版默认就地编辑。
# 模块常量在导入时求值（与 database_url 一致），测试可直接 monkeypatch 替换。
_DEFINITIONS_OVERRIDE = os.environ.get("DNF_DEFINITIONS_DIR", "").strip()
DEFINITIONS_DIR = Path(
    _DEFINITIONS_OVERRIDE
    or (user_data_dir() / "definitions" if is_frozen() else BUILTIN_DEFINITIONS_DIR)
).resolve()

_STEP_KINDS = {
    "op",
    "query",
    "skip",
    "repeat",
    "foreach",
    "branch",
    "set",
    "assert",
    "while",
    "browser",
    "emit",
}
_BROWSER_STEP_ACTIONS = {
    "goto",
    "wait",
    "wait_selector",
    "click",
    "click_text",
    "fill",
    "press",
    "eval",
    "text",
    "title",
    "url",
    "expect_response_click",
    "screenshot",
}
_REQUEST_TRANSPORTS = {"http", "browser"}
_ERROR_CATEGORIES = {
    "already_done",
    "login_invalid",
    "risk_control",
    "not_eligible",
    "server",
    "network",
    "internal",
}

# 用户目录里记录「由客户端复制来的内置定义种子」的清单（非 .json，避免被当作定义加载）。
_SEED_MANIFEST = ".builtin_seed"

# 历史版本内置定义文件的 sha256（git 历史中所有曾位于 definitions/ 的 JSON）。
# 旧版客户端把内置定义复制到用户目录后从不清理，升级后这些旧副本会变成
# 「已下架 / 已过期 / 已不可用」的幽灵活动；只有当用户文件与历史副本逐字节
# 一致（说明用户没改过）时才清理，用户改过的定义绝不动。
_LEGACY_SEED_HASHES = frozenset(
    {
        "bf4ee4a20aca3538a6c263860bbfe58e81f78945d90d7bb269a881fe0cec9322",
        "3f38d6dbac370779a2b737aad646ea918af645ed89f4aade5f8704376319b150",
        "44cb52c88f965901642b1b518d41f54b9d861b3af0834c63d6456ec01e8766e8",
        "dfe2af98f329a9856acd1f4ed5fa4e201012913ed2c2e72a15628c76bd289fba",
        "dbf2f6aa9ba786cfe96011429e4526ce7d00156ae28240436e0d9e95f72916bc",
        "066961f5d7c34e2c1af40316feac151c3282dfa4505e2d8f767814dfe20a9f1c",
        "f5f19acea0aa5ef2875024a3520eaffe2304edd7e38e296b799050d8810ab5cd",
        "50d787594adf81f81b3cf0b03ac8c754492fb057a5cd5f8ac0739c58dbe8c810",
        "9f82e18d927265dcb7ad43e1bb18bffc606414611faf5ad84e1a9a8a9dc814a0",
        "25481c66bff0b39c12ddaf4ee96bfdbab125845710cb6cb954996e7a0c38899c",
        "778b86152311bf4b4cc25c3bf370b7e7baaa0a460dec8172366d8ea8774cb691",
        "945702e19a992d948e868c4b9fc30a3654e649bf6679b664bcad54e3e53f6686",
        "22ef17a3bbec63f6f8fddf78fd27c64e22841892b370a76ec58f7124fe748a7d",
        "7129457c4d0e53004b8c401f872e3fe82630ff79f486ddb39eb812f45fb72253",
        "a55bcb3a54f91a3699bf801f26c6a5fde14b200641f607bb333946185e487fcb",
        "d9cb819fdf6f43ffbb0500ddf0f7a3d93fa3f242f8db7749cacce92edce9c11c",
        "617fc159de246e71b835406894d4ab5050409de9b4af734dd2533871ea090f84",
        "b87dea577c23d390daaa424cb636615b93d1c9a279e96f91aa346b33cbe9edce",
        "7619ce7576b0148c26bb32cd52c456ac45655ea5093e5a80476c96136e87323b",
        "465aa0a2d790a44d65b2c0913b6316de319513b95ec5fcb6056d6ef09a405aa0",
        "90259f5f7b396e7b17236742da13682f4e88e9a239f09b78ba4bd6396a538ccf",
        "e0edb4016e7c0c52bd0f016e9518885134a377c03ac878abe1824c8c3e808f9a",
        "bb74ad0de95de62d3ac7ccc4f99be46650203bba2c69ca8c85f566a91165d455",
        "4ce8e714d287fd6782cdaffa906d07ce1a7e74bc38c26e284d3831cf1211e725",
        "2a8b7a938d3c1b85f8a217e57736358587e13e411af0b2b51a67071b37dc02f5",
        "33adb2ada948ee96f8ee181ee03fa5f4137e1c80b5bea83933e521839fb96876",
        "6e1c1f0601504568eb7bcbd1d0649c32ed9bdbf9576d7481ae29017f75a1c7bf",
        "fd8f920ed8c943d65e6da128a3dcdc8eac3d09a915081d0bec642aea0c6c5241",
        "a378ea8d463bd2c10be30243ac7c030b27419dd00f03bc6de83456b3e6818f1b",
        "04fbf6490eb118140d3fa5daaf1489df016fcfddeec842ae174055ebe7e9659c",
        "8d6596edef57d159d0a6344d0143d66087d7ac3c64407b09706a87e7a254455e",
    }
)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_seed_manifest(target: Path) -> tuple[dict[str, str], set[str]]:
    try:
        raw = (target / _SEED_MANIFEST).read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return {}, set()
    if not isinstance(data, dict):
        return {}, set()
    raw_files = data.get("files")
    files: dict[str, str] = {}
    if isinstance(raw_files, dict):
        files = {
            str(name): str(digest)
            for name, digest in raw_files.items()
            if isinstance(name, str) and isinstance(digest, str)
        }
    raw_removed = data.get("removed")
    removed = (
        {str(item) for item in raw_removed if isinstance(item, str)}
        if isinstance(raw_removed, list)
        else set()
    )
    return files, removed


def _write_seed_manifest(
    target: Path, files: dict[str, str], removed: set[str]
) -> None:
    payload = {"files": files, "removed": sorted(removed)}
    temporary = target / f"{_SEED_MANIFEST}.tmp"
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
    temporary.replace(target / _SEED_MANIFEST)


def ensure_definitions_dir() -> Path:
    """准备用户可写的定义目录，并让客户端复制的内置种子跟随版本更新。

    - 首次使用自定义目录时复制内置定义作为可编辑基线；
    - 客户端复制过的种子登记在清单里：用户没改过的随新内置更新或清理
      （内置删除即删掉旧种子，内置更新即覆盖为新内容）；用户改过的永久保留、
      不再受管；用户主动删掉的不会被重建；
    - 旧版客户端没有清单，按历史内置定义哈希识别未改动的旧种子副本并清理；
    - 用户自建的定义文件不受影响。内置目录（默认）不做任何复制。
    """
    target = DEFINITIONS_DIR
    builtin_dir = BUILTIN_DEFINITIONS_DIR
    if target == builtin_dir:
        return target
    target.mkdir(parents=True, exist_ok=True)
    builtin = {p.name: p for p in sorted(builtin_dir.glob("*.json"))}
    builtin_hashes = {name: _file_sha256(path) for name, path in builtin.items()}
    manifest, removed = _read_seed_manifest(target)

    # 1) 受管种子：未改动的跟随内置更新/移除；改动过的脱离管理、保留用户文件
    for name in sorted(manifest):
        destination = target / name
        if not destination.is_file():
            manifest.pop(name, None)
            if name in builtin:
                removed.add(name)
            continue
        current = _file_sha256(destination)
        if current != manifest[name]:
            manifest.pop(name, None)
            removed.discard(name)
            continue
        if name in builtin:
            target_hash = builtin_hashes[name]
            if current != target_hash:
                shutil.copy2(builtin[name], destination)
                manifest[name] = target_hash
        else:
            destination.unlink()
            manifest.pop(name, None)

    # 2) 旧版残留：按历史内置哈希识别未改动的旧种子副本并清理
    for path in sorted(target.glob("*.json")):
        name = path.name
        if name in manifest:
            continue
        current = _file_sha256(path)
        if current not in _LEGACY_SEED_HASHES:
            continue
        if name in builtin and current == builtin_hashes[name]:
            manifest[name] = current
            removed.discard(name)
            continue
        path.unlink()
        manifest.pop(name, None)

    # 3) 补齐缺失的内置定义；用户删掉过的种子不重建
    for name, source in builtin.items():
        destination = target / name
        if not destination.exists():
            if name in removed:
                continue
            shutil.copy2(source, destination)
            manifest[name] = builtin_hashes[name]
        elif name not in manifest and _file_sha256(destination) == builtin_hashes[name]:
            manifest[name] = builtin_hashes[name]
            removed.discard(name)

    _write_seed_manifest(target, manifest, removed)
    return target


def _validate_steps(steps: Any, label: str) -> None:
    if not isinstance(steps, list) or not steps:
        raise ValueError(f"活动配置 {label} 缺少有效的 steps")
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError(f"活动配置 {label} 的步骤不是对象")
        kind = step.get("kind", "op")
        if kind not in _STEP_KINDS:
            raise ValueError(f"活动配置 {label} 含不支持的 kind: {kind}")
        if not step.get("label"):
            raise ValueError(f"活动配置 {label} 的步骤缺少 label")
        if kind == "repeat":
            if not (step.get("count_var") or "count" in step):
                raise ValueError(f"活动配置 {label} 的 repeat 步骤缺少 count/count_var")
            _validate_steps(step.get("steps"), label)
            continue
        if kind == "foreach":
            if not step.get("list_var"):
                raise ValueError(f"活动配置 {label} 的 foreach 步骤缺少 list_var")
            _validate_steps(step.get("steps"), label)
            continue
        if kind == "branch":
            if not (step.get("then") or step.get("else")):
                raise ValueError(f"活动配置 {label} 的 branch 步骤缺少 then/else")
            if step.get("then"):
                _validate_steps(step["then"], label)
            if step.get("else"):
                _validate_steps(step["else"], label)
            continue
        if kind == "while":
            if not step.get("when"):
                raise ValueError(f"活动配置 {label} 的 while 步骤缺少 when 条件")
            if not step.get("steps"):
                raise ValueError(f"活动配置 {label} 的 while 步骤缺少 steps")
            _validate_steps(step.get("steps"), label)
            limit = step.get("max_iterations", 10)
            if not isinstance(limit, int) or not 1 <= limit <= 100:
                raise ValueError(
                    f"活动配置 {label} 的 while max_iterations 必须是 1~100 的整数"
                )
            continue
        if kind == "assert":
            if not step.get("when"):
                raise ValueError(f"活动配置 {label} 的 assert 步骤缺少 when 条件")
            category = step.get("category")
            if category and category not in _ERROR_CATEGORIES:
                raise ValueError(
                    f"活动配置 {label} 的 assert category 不支持: {category}"
                )
            continue
        if kind == "set" and not isinstance(step.get("set"), dict):
            raise ValueError(f"活动配置 {label} 的 set 步骤缺少 set 映射")
        if kind == "browser":
            action = str(step.get("action") or "")
            if action not in _BROWSER_STEP_ACTIONS:
                raise ValueError(
                    f"活动配置 {label} 的 browser 步骤 action 不支持: {action or '(空)'}"
                )
            continue
        # op/query 凭 flow_id 定位（HTTP 步骤用它引用 requests 里的请求定义）；
        # skip 只做条件判断，不需要 flow_id
        if kind in {"op", "query"} and not step.get("flow_id"):
            raise ValueError(f"活动配置 {label} 的 {kind} 步骤缺少 flow_id")
        if kind == "query" and not step.get("extract"):
            raise ValueError(f"活动配置 {label} 的 query 步骤缺少 extract")
        delay = step.get("delay", 0)
        if not isinstance(delay, (int, float)) or delay < 0:
            raise ValueError(f"活动配置 {label} 的 delay 必须是非负数字")


def _validate_requests(requests: Any, label: str) -> None:
    if not isinstance(requests, dict) or not requests:
        raise ValueError(f"活动配置 {label} 缺少有效的 requests")
    for name, spec in requests.items():
        if not isinstance(spec, dict) or not spec.get("url"):
            raise ValueError(f"活动配置 {label} 的请求 {name} 缺少 url")
        method = str(spec.get("method", "GET")).upper()
        if method not in {
            "GET",
            "GET_TEXT",
            "POST_FORM",
            "POST_FORM_TEXT",
            "POST_JSON",
            "GET_COOKIES",
        }:
            raise ValueError(f"活动配置 {label} 的请求 {name} method 不支持: {method}")
        transport = spec.get("transport")
        if transport is not None and str(transport).lower() not in _REQUEST_TRANSPORTS:
            raise ValueError(
                f"活动配置 {label} 的请求 {name} transport 不支持: {transport}"
            )


def _validate_browser(spec: Any, label: str) -> None:
    """校验顶层 browser 块（真实浏览器传输与页面动作的启动参数）。"""
    if not isinstance(spec, dict):
        raise ValueError(f"活动配置 {label} 的 browser 必须是对象")
    for key in ("page_url", "cookie_domain", "user_agent"):
        if key in spec and not isinstance(spec[key], str):
            raise ValueError(f"活动配置 {label} 的 browser.{key} 必须是字符串")
    keys = spec.get("cookie_credentials")
    if keys is not None and (
        not isinstance(keys, list) or any(not isinstance(item, str) for item in keys)
    ):
        raise ValueError(f"活动配置 {label} 的 browser.cookie_credentials 必须是字符串数组")
    for key in (
        "wait_after_load_ms",
        "blocked_retries",
        "blocked_wait_ms",
        "timeout_ms",
        "page_load_timeout_ms",
    ):
        if key in spec and (
            not isinstance(spec[key], (int, float)) or isinstance(spec[key], bool)
            or spec[key] < 0
        ):
            raise ValueError(f"活动配置 {label} 的 browser.{key} 必须是非负数字")
    viewport = spec.get("viewport")
    if viewport is not None and (
        not isinstance(viewport, dict)
        or not all(isinstance(viewport.get(k), int) for k in ("width", "height"))
    ):
        raise ValueError(
            f"活动配置 {label} 的 browser.viewport 必须包含整数 width/height"
        )


def validate_config_data(data: Any, label: str = "配置") -> dict[str, Any]:
    """校验一份已解析的活动配置（UI 保存前与加载时共用同一套规则）。

    含 ``extends`` 的定义先按实验模板库展开（见 ``platform/templates.py``），
    展开后的配置不再带模板字段；不含 ``extends`` 的定义行为与之前一致。
    """
    if isinstance(data, dict) and "extends" in data:
        from app.activities.platform.templates import resolve_config

        data = resolve_config(data)
    if not isinstance(data, dict):
        raise ValueError(f"活动配置 {label} 必须是 JSON 对象")
    for key in ("code", "name", "engine"):
        if not data.get(key):
            raise ValueError(f"活动配置 {label} 缺少字段: {key}")
    if data["engine"] not in {"ide", "http"}:
        raise ValueError(f"活动配置 {label} 暂不支持 engine={data['engine']}")
    if re.search(r"ai\s*(自动)?生成", str(data["name"]), re.IGNORECASE):
        raise ValueError(
            f"活动配置 {label} 的名称不要带「AI生成」字样：name 请用活动官方原名，"
            "AI 生成说明写到 description / manual_notes"
        )
    if data["engine"] == "ide" and not (data.get("activity_id") and data.get("url")):
        raise ValueError(f"IDE 活动配置 {label} 缺少 activity_id/url")
    if data["engine"] == "http":
        if "browser" in data:
            _validate_browser(data.get("browser"), label)
        _validate_requests(data.get("requests"), label)
        requests = data.get("requests")
        if isinstance(requests, dict):
            for name, spec in requests.items():
                if (
                    isinstance(spec, dict)
                    and str(spec.get("transport") or "").lower() == "browser"
                    and not isinstance(data.get("browser"), dict)
                ):
                    raise ValueError(
                        f"活动配置 {label} 的请求 {name} 使用 transport=browser，"
                        "但缺少顶层 browser 配置块"
                    )
    from app.activities.config_settings import validate_settings_config

    validate_settings_config(data, label)
    _validate_steps(data.get("steps"), label)
    return data


def parse_config_text(text: str, label: str = "配置") -> dict[str, Any]:
    """解析 JSON 文本并按配置规则校验；错误统一为可读的 ValueError。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"JSON 语法错误（第 {exc.lineno} 行第 {exc.colno} 列）: {exc.msg}"
        ) from exc
    return validate_config_data(data, label)


def load_activity_configs() -> list[dict[str, Any]]:
    configs: list[dict[str, Any]] = []
    for path in sorted(DEFINITIONS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        configs.append(validate_config_data(data, path.name))
    return configs
