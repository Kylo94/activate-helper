"""Cookie 输入规范化：把浏览器导出的表格或请求头统一成可发送的 Cookie 头。"""

from __future__ import annotations

COLG_COOKIE_DOMAINS = ("colg.cn", "qq.com")

_HEADER_NAMES = {"name", "cookie name", "名称", "cookie名"}


def _ascii_only(value: str) -> str:
    """HTTP 头只能是 latin-1；丢弃粘贴时夹进来的中文列与符号。"""
    return value.encode("latin-1", "ignore").decode("latin-1")


def _domain_matches(domain: str, allowed: tuple[str, ...] | None) -> bool:
    if not allowed or not domain:
        return True
    domain = domain.lower().lstrip(".")
    return any(domain == item or domain.endswith("." + item) for item in allowed)


def normalize_cookie_header(
    raw: str, allowed_domains: tuple[str, ...] | None = None
) -> str:
    """把 `k=v; k2=v2` 或 DevTools Cookie 表格文本转成请求头字符串。

    DevTools「Application/Storage → Cookies」复制出来的是制表符分隔的多列表格，
    前两列是 name/value，第三列是 domain。这里只保留域名匹配的项，去掉中文列，
    并按 name 去重（后出现的值覆盖前面的）。
    """
    text = (raw or "").strip()
    if not text:
        return ""

    pairs: dict[str, str] = {}
    if "\t" in text or "\n" in text:
        for line in text.splitlines():
            parts = [part.strip() for part in line.split("\t")]
            if len(parts) < 2:
                continue
            name, value = parts[0], parts[1]
            domain = parts[2] if len(parts) > 2 else ""
            if not name or not value or name.lower() in _HEADER_NAMES:
                continue
            if not _domain_matches(domain, allowed_domains):
                continue
            pairs[name] = value
    else:
        for part in text.split(";"):
            if "=" not in part:
                continue
            name, value = part.split("=", 1)
            name, value = name.strip(), value.strip()
            if name:
                pairs[name] = value

    items = [
        f"{_ascii_only(name)}={_ascii_only(value)}"
        for name, value in pairs.items()
        if _ascii_only(name) and _ascii_only(value)
    ]
    return "; ".join(items)
