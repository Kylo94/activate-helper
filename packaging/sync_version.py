"""版本号单一真源同步与校验工具。

唯一真源：pyproject.toml 的 [project].version。
- scope="full"：同步为当前完整版本（如 6.0.16），用于「当前版本」声明。
- scope="release"：同步为当前整包基线版本（X.Y.0，补丁位为 0，如 6.1.0），
  用于整包 / Docker 镜像示例；因为只有 vX.Y.0 才触发 Release 打包与镜像推送，
  补丁版本（X.Y.Z，Z 非 0）只走客户端热更新，没有对应产物标签。

用法：
    uv run python packaging/sync_version.py --check   # 校验，不一致返回 1
    uv run python packaging/sync_version.py --fix     # 自动同步所有可修复位置

新增「当前版本」或「版本示例」声明时，必须同步在 RULES 中登记对应规则；
tests/test_version_sync.py 会在每次 pytest 时自动执行 --check。
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VER = r"\d+\.\d+\.\d+"


@dataclass(frozen=True)
class VersionRule:
    path: str
    pattern: str
    scope: str  # "full" | "release"
    description: str
    fixable: bool = True
    first_only: bool = False  # 只校验第一处匹配（如 CHANGELOG 最新条目）


# 所有需要随版本同步的声明位置。历史归档、测试 mock 版本不在其中，不得纳入。
RULES: tuple[VersionRule, ...] = (
    VersionRule(
        "README.md",
        rf"当前版本：`(?P<version>{VER})`",
        "full",
        "README 当前版本声明",
    ),
    VersionRule(
        "docker-compose.yml",
        rf"# 需要固定版本时把 latest 改成对应版本号，例如 (?P<version>{VER})",
        "release",
        "Compose 固定版本示例",
    ),
    VersionRule(
        "docs/packaging.md",
        rf"固定版本，回滚或复现时改用此标签（如 `(?P<version>{VER})`）",
        "release",
        "Docker 镜像固定版本示例",
    ),
    VersionRule(
        "docs/packaging.md",
        rf"dnf-helper-(?P<version>{VER})-(?:linux-x64|windows-x64\.exe)",
        "release",
        "Release 产物与命令示例文件名",
    ),
    VersionRule(
        "docs/packaging.md",
        rf"# 以下以 (?P<version>{VER}) 为例",
        "release",
        "打包版命令示例版本注释",
    ),
    VersionRule(
        "docs/web-ui.md",
        rf"需要固定版本时把 `latest` 改为对应版本标签（如 `(?P<version>{VER})`）",
        "release",
        "Web UI 文档镜像标签示例",
    ),
    VersionRule(
        "docs/packaging.md",
        rf"如 `v(?P<version>{VER})`）触发",
        "release",
        "打包文档整包 tag 示例",
    ),
    VersionRule(
        ".github/workflows/docker.yml",
        rf"# 只匹配 v<主版本>\.<次版本>\.0，如 v(?P<version>{VER})",
        "release",
        "Docker workflow 注释示例",
    ),
    VersionRule(
        ".github/workflows/release.yml",
        rf"# 只匹配 v<主版本>\.<次版本>\.0，如 v(?P<version>{VER})",
        "release",
        "Release workflow 注释示例",
    ),
    VersionRule(
        "CHANGELOG.md",
        rf"^## \[(?P<version>{VER})\]",
        "full",
        "CHANGELOG 最新条目（发布时人工维护）",
        fixable=False,
        first_only=True,
    ),
    VersionRule(
        "uv.lock",
        rf'name = "dnf-helper"\nversion = "(?P<version>{VER})"',
        "full",
        "uv.lock 项目版本（由 uv lock 维护）",
        fixable=False,
    ),
)


@dataclass(frozen=True)
class Mismatch:
    path: str
    line: int
    actual: str
    expected: str
    description: str
    fixable: bool

    def __str__(self) -> str:
        flag = "" if self.fixable else " [需人工/uv lock 处理]"
        return (
            f"{self.path}:{self.line} {self.description}："
            f"实际 {self.actual}，应为 {self.expected}{flag}"
        )


def current_versions(root: Path = ROOT) -> tuple[str, str]:
    """返回 (当前完整版本, 当前整包基线版本 X.Y.0)。"""
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    full: str = data["project"]["version"]
    parts = full.split(".")
    baseline = f"{parts[0]}.{parts[1]}.0"
    return full, baseline


def _expected(scope: str, versions: tuple[str, str]) -> str:
    return versions[0] if scope == "full" else versions[1]


def check(root: Path = ROOT) -> list[Mismatch]:
    """校验所有登记的版本声明，返回不一致项列表。"""
    versions = current_versions(root)
    mismatches: list[Mismatch] = []
    seen: set[tuple[str, int, str]] = set()
    for rule in RULES:
        path = root / rule.path
        if not path.exists():
            mismatches.append(
                Mismatch(
                    rule.path,
                    0,
                    "<文件缺失>",
                    _expected(rule.scope, versions),
                    rule.description,
                    rule.fixable,
                )
            )
            continue
        text = path.read_bytes().decode("utf-8")  # 保留原始行尾，避免整文件换行符被改写
        expected = _expected(rule.scope, versions)
        matches = list(re.finditer(rule.pattern, text, re.MULTILINE))
        if rule.first_only:
            matches = matches[:1]
        for match in matches:
            actual = match.group("version")
            if actual == expected:
                continue
            line = text.count("\n", 0, match.start("version")) + 1
            key = (rule.path, line, actual)
            if key in seen:
                continue
            seen.add(key)
            mismatches.append(
                Mismatch(rule.path, line, actual, expected, rule.description, rule.fixable)
            )
    return mismatches


def sync(root: Path = ROOT) -> list[str]:
    """自动修复所有 fixable 规则，返回被修改的相对路径列表。"""
    versions = current_versions(root)
    by_path: dict[str, list[VersionRule]] = {}
    for rule in RULES:
        if rule.fixable:
            by_path.setdefault(rule.path, []).append(rule)

    changed: list[str] = []
    for rel_path, rules in by_path.items():
        path = root / rel_path
        if not path.exists():
            continue
        original = path.read_bytes().decode("utf-8")
        text = original
        for rule in rules:
            expected = _expected(rule.scope, versions)

            def replace(match: re.Match[str], expected: str = expected) -> str:
                actual = match.group("version")
                if actual == expected:
                    return match.group(0)
                return match.group(0).replace(actual, expected, 1)

            text = re.sub(rule.pattern, replace, text, flags=re.MULTILINE)
        if text != original:
            path.write_bytes(text.encode("utf-8"))
            changed.append(rel_path)
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验/同步项目版本号声明")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="仅校验，不一致返回 1")
    group.add_argument("--fix", action="store_true", help="自动同步所有可修复位置")
    args = parser.parse_args(argv)

    full, baseline = current_versions()
    if args.check:
        mismatches = check()
        if mismatches:
            for item in mismatches:
                print(item, file=sys.stderr)
            print(f"版本号校验失败：{len(mismatches)} 处不一致（真源 {full}）", file=sys.stderr)
            return 1
        print(f"版本号一致：{full}（整包基线 {baseline}），共校验 {len(RULES)} 条规则")
        return 0

    changed = sync()
    for rel_path in changed:
        print(f"已同步：{rel_path}")
    mismatches = check()
    for item in mismatches:
        print(item, file=sys.stderr)
    if mismatches:
        print(f"仍有 {len(mismatches)} 处需人工处理", file=sys.stderr)
        return 1
    print(f"同步完成，全部一致：{full}（整包基线 {baseline}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
