"""临时诊断脚本：复现 START 纯 HTTP 扫码，打印 jump/authorize 阶段的 Cookie 与响应头。"""

from __future__ import annotations

import time
import urllib.parse
from pathlib import Path

from app.sessions import start_login as sl

OUT = Path("/tmp/start_http_debug/out.log")
QR = Path("/tmp/start_http_debug/qr.png")


def log(message: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {message}"
    print(line, flush=True)
    with OUT.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def dump_cookies(tag: str, session) -> None:
    items = [f"{c.name}@{c.domain}{c.path}({len(c.value)})" for c in session.cookies]
    log(f"{tag} cookies={items}")


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("", encoding="utf-8")
    session = sl.build_start_session(trust_env=False)
    state = sl.start_qr(session)
    QR.write_bytes(state.png)
    log(f"QR saved {QR} bytes={len(state.png)}")
    dump_cookies("after start_qr", session)
    deadline = time.monotonic() + 240
    last = ""
    while time.monotonic() < deadline:
        login_sig = sl._cookie_value(session, "pt_login_sig")
        url = sl.PTQR_LOGIN + "?" + urllib.parse.urlencode(
            sl.build_poll_payload(state, login_sig=login_sig)
        )
        resp = session.get(url, timeout=20)
        code, payload = sl.parse_ptui_cb(resp.text)
        if code != last:
            last = code
            log(f"poll code={code} payload={payload}")
            if code == "0":
                log(f"poll raw status={resp.status_code} set-cookie={resp.headers.get('set-cookie', '')}")
                dump_cookies("after poll", session)
                break
        if code in ("65", "1", "2"):
            log(f"scan failed {code} payload={payload}")
            return 2
        time.sleep(1.2)
    else:
        log("timeout")
        return 3

    jump = payload
    log(f"jump full url={jump}")
    r1 = session.get(jump, timeout=20, allow_redirects=False)
    log(
        f"jump noref status={r1.status_code} location={r1.headers.get('Location', '')} "
        f"set-cookie={r1.headers.get('set-cookie', '')}"
    )
    dump_cookies("after jump noref", session)
    r2 = session.get(jump, timeout=20, allow_redirects=True)
    log(
        f"jump ref status={r2.status_code} final={r2.url} history="
        f"{[(h.status_code, h.headers.get('Location', ''), h.headers.get('set-cookie', '')) for h in r2.history]} "
        f"set-cookie={r2.headers.get('set-cookie', '')}"
    )
    dump_cookies("after jump ref", session)

    direct = sl.build_direct_authorize_url()
    r3 = session.get(direct, timeout=20, allow_redirects=True)
    log(
        f"authorize status={r3.status_code} final={r3.url} hist="
        f"{[(h.status_code, h.headers.get('Location', ''), h.headers.get('set-cookie', '')) for h in r3.history]}"
    )
    sent = r3.request.headers.get("Cookie", "")
    log(f"authorize sent cookies={[p.split('=')[0].strip() for p in sent.split(';') if p.strip()]}")
    log(f"authorize url={r3.request.url}")
    log(f"isNeedLogin={sl.re.findall(r'Q\\.isNeedLogin\\s*=\\s*(true|false)', r3.text)}")
    log(f"has authorize form={'oauth2.0/authorize' in r3.text} has 授权并登录={'授权并登录' in r3.text}")
    log(f"body head={r3.text.strip()[:200]!r}")
    try:
        code2 = sl.fetch_oauth_code(session, jump)
        log(f"fetch_oauth_code ok code_len={len(code2)} code={code2[:10]}...")
        token = sl.exchange_start_token(session, code2)
        log(f"exchange ok token_len={len(token.start_token)} uin={token.uin}")
    except Exception as exc:  # noqa: BLE001
        log(f"fetch/exchange failed {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
