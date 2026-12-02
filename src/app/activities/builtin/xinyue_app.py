"""心悦 app 兑换（抓包密文回放适配器）。

旧版 djc_helper 的做法是把 Fiddler/HttpCanary 抓到的加密 HTTP body
（以 58 59 01 00 开头）存成字节数组，原样 POST 到 a.xinyue.qq.com。
加密在 App 端完成，仓库没有算法/密钥，只能回放用户抓到的密文。

新版沿用同一模式：用户把抓到的十六进制串用 credential-set 存入
xyapp_body_<操作名> 凭证，适配器按字节回放。密文是否与账号/时间绑定
无法从代码判断，失败时给出明确提示（可能需重新抓包）。

抓包要点（与旧版一致）：
- 抓 a.xinyue.qq.com 的 POST 请求 body
- 从 58 59 01 00 开始到末尾，转成连续十六进制字符串
- Content-Type: application/x-www-form-urlencoded
"""

from __future__ import annotations

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError
from app.activities.registry import register

_URL = "https://a.xinyue.qq.com/"
_APPID = "101484782"
_UA = "tgclub/5.7.6.81(Xiaomi MIX 2;android 9;Scale/440;android;865737030437124)"


def _hex_to_bytes(value: str) -> bytes:
    cleaned = value.replace(" ", "").replace("\n", "").replace("0x", "")
    if len(cleaned) % 2:
        raise ValueError("密文十六进制长度必须为偶数")
    try:
        return bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ValueError(f"密文不是合法十六进制: {exc}") from exc


@register
class XinyueAppActivity(Activity):
    """心悦 app 密文回放兑换。"""

    code = "xinyue_app"
    name = "心悦app兑换"
    description = "回放抓包密文兑换；需配置 xy_openid/xy_token 与 xyapp_body_* 密文"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        openid = ctx.credentials.get("xy_openid", "")
        token = ctx.credentials.get("xy_token", "")
        if not (openid and token):
            return ActivityResult(
                True,
                "未配置心悦票据 xy_openid/xy_token，请用 credential-set 导入",
                details=details,
            )

        bodies = {
            key: value
            for key, value in ctx.credentials.items()
            if key.startswith("xyapp_body_") and value
        }
        if not bodies:
            return ActivityResult(
                True,
                "未配置抓包密文 xyapp_body_*（如 xyapp_body_复活币），"
                "请抓 a.xinyue.qq.com 的 POST body 并转十六进制后导入",
                details=details,
            )

        headers = {
            "Cookie": f"xyapp_login_type=qc;access_token={token};openid={openid};appid={_APPID}",
            "Accept": "application/json",
            "Referer": "http://apps.game.qq.com/php/tgclub/v2/",
            "User-Agent": _UA,
            "Charset": "UTF-8",
            "Accept-Language": "zh-Hans-US;q=1,en-US;q=0.9",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        }

        for key, value in sorted(bodies.items()):
            label = key.removeprefix("xyapp_body_")
            try:
                payload = _hex_to_bytes(value)
            except ValueError as exc:
                details.append(f"{label}：密文格式错误（{exc}）")
                continue
            try:
                response = ctx.http.post_bytes(_URL, payload, headers=headers)
                details.append(f"{label}：已回放（响应 {response[:60]}）")
            except (ActivityError, Exception) as exc:  # noqa: BLE001
                details.append(f"{label}：回放失败（{type(exc).__name__}）")

        return ActivityResult(True, "心悦 app 密文回放完成", details=details)
