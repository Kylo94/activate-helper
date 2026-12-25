"""客户端授权模块：license 存储、离线验签、在线激活。

授权语义（已拍板）：
- license 管「拉取权」，不管「使用权」——过期/吊销只阻止拉新活动，
  已下载且未结束的活动照常可用（活动是否结束由活动自身时间窗判定，见 registry）。
- 一机一号一用：token payload 含 qq + mid，验签时必须同时匹配。
"""

from __future__ import annotations

import base64
import datetime as dt
import json
from dataclasses import dataclass
from typing import Any

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import select

from app.config import Settings
from app.db import create_session
from app.machine_id import get_machine_id
from app.models import LicenseRecord
from app.security import decrypt_secret, encrypt_secret

# 机器码授权的本地存储键：不绑定 QQ，激活时只提交激活码 + 当前机器码。
MACHINE_LICENSE_KEY = ""

# 服务端 Ed25519 公钥（base64url of DER SubjectPublicKeyInfo）。
# 由 license_server.cli public-key 导出；正式发布时按最终服务器密钥替换，测试可覆盖。
DEFAULT_PUBLIC_KEY_B64 = (
    "MCowBQYDK2VwAyEAgyZo68cvmonUjGn9dbugtsA5C74hoN2rKOs9N3lzW28"
)


@dataclass(frozen=True)
class LicenseStatus:
    """license 校验结果。valid=False 时 reason 给出可展示的原因。"""

    valid: bool
    qq: str = ""
    tier: str = ""
    expires_at: str = ""
    reason: str = ""

    @property
    def days_left(self) -> int:
        if not self.expires_at:
            return 0
        try:
            exp = dt.datetime.fromisoformat(self.expires_at.replace("Z", "+00:00"))
        except ValueError:
            return 0
        now = dt.datetime.now(dt.UTC)
        return max(0, (exp - now).days)

    @property
    def remaining_text(self) -> str:
        """人类可读剩余时长；不足 1 天时按小时/分钟显示，避免 1 天码显示「0 天」。"""
        if not self.expires_at:
            return "已到期"
        try:
            exp = dt.datetime.fromisoformat(self.expires_at.replace("Z", "+00:00"))
        except ValueError:
            return "已到期"
        delta = exp - dt.datetime.now(dt.UTC)
        if delta <= dt.timedelta(0):
            return "已到期"
        total_minutes = int(delta.total_seconds() // 60)
        days, rem = divmod(total_minutes, 1440)
        hours, minutes = divmod(rem, 60)
        if days:
            return f"{days} 天 {hours} 小时"
        if hours:
            return f"{hours} 小时 {minutes} 分"
        return f"{max(1, minutes)} 分钟"


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _canonical_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _load_public_key(b64: str) -> Ed25519PublicKey:
    try:
        der = _b64url_decode(b64)
        key = serialization.load_der_public_key(der)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("内置授权公钥格式错误") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("内置授权公钥不是 Ed25519")
    return key


def verify_token_local(token: str, *, qq: str, machine_id: str,
                       public_key_b64: str | None = None) -> dict[str, Any]:
    """离线验签：签名有效 + 未过期 + qq/mid 匹配。失败抛 ValueError。"""
    parts = token.split(".")
    if len(parts) != 2:
        raise ValueError("license 格式错误")
    try:
        body = _b64url_decode(parts[0])
        signature = _b64url_decode(parts[1])
    except Exception as exc:  # noqa: BLE001
        raise ValueError("license 编码错误") from exc
    key = _load_public_key(public_key_b64 or DEFAULT_PUBLIC_KEY_B64)
    try:
        key.verify(signature, body)
    except InvalidSignature as exc:
        raise ValueError("license 签名无效") from exc
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("license 内容损坏") from exc
    if not isinstance(payload, dict):
        raise ValueError("license 内容损坏")
    if payload.get("v") != 2 or payload.get("tier") != "pro":
        raise ValueError("license 版本或等级无效")
    if str(payload.get("qq", "") or "") != str(qq or ""):
        raise ValueError("license 绑定的 QQ 与当前账号不一致")
    if payload.get("mid") != machine_id:
        raise ValueError("license 与本机机器码不一致")
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp < int(dt.datetime.now(dt.UTC).timestamp()):
        raise ValueError("license 已过期")
    return payload


def verify_manifest_signature(
    manifest: dict[str, Any],
    signature: str,
    *,
    public_key_b64: str | None = None,
) -> None:
    """校验活动包 manifest 的 Ed25519 签名（与服务端 crypto.sign_dict 对应）。

    签名对 manifest 的 canonical bytes（排序键 + 紧凑分隔符）生成，签名串为
    base64url。验签失败抛 ValueError；调用方据此拒绝更新、不动本地缓存。
    """
    key = _load_public_key(public_key_b64 or DEFAULT_PUBLIC_KEY_B64)
    try:
        sig = _b64url_decode(signature)
        body = _canonical_bytes(manifest)
    except Exception as exc:  # noqa: BLE001 - 解码失败统一转 ValueError
        raise ValueError("活动包签名或内容编码错误") from exc
    try:
        key.verify(sig, body)
    except InvalidSignature as exc:
        raise ValueError("活动包签名校验失败，已拒绝更新") from exc


def _exp_datetime(ts: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(ts, tz=dt.UTC).replace(tzinfo=None)


def save_license(qq: str, token: str, machine_id: str, expires_at: dt.datetime,
                 settings: Settings) -> None:
    """保存/覆盖某 QQ 的 license（Fernet 加密 token）。"""
    encrypted = encrypt_secret(token, settings.secret_key)
    with create_session() as db:
        row = db.execute(
            select(LicenseRecord).where(LicenseRecord.qq == qq)
        ).scalar_one_or_none()
        if row is None:
            row = LicenseRecord(qq=qq, token_enc=encrypted, machine_id=machine_id,
                                expires_at=expires_at)
            db.add(row)
        else:
            row.token_enc = encrypted
            row.machine_id = machine_id
            row.expires_at = expires_at
        db.commit()


def load_license(qq: str, settings: Settings) -> LicenseRecord | None:
    with create_session() as db:
        return db.execute(
            select(LicenseRecord).where(LicenseRecord.qq == qq)
        ).scalar_one_or_none()


def delete_license(qq: str) -> None:
    with create_session() as db:
        row = db.execute(
            select(LicenseRecord).where(LicenseRecord.qq == qq)
        ).scalar_one_or_none()
        if row is not None:
            db.delete(row)
            db.commit()


def license_status(qq: str, settings: Settings, *, machine_id: str | None = None,
                   public_key_b64: str | None = None) -> LicenseStatus:
    """检查某 QQ 是否有有效拉取权（离线验签 + 本地过期判断）。"""
    key = public_key_b64 or DEFAULT_PUBLIC_KEY_B64
    row = load_license(qq, settings)
    if row is None:
        return LicenseStatus(valid=False, qq=qq, reason="未激活")
    try:
        token = decrypt_secret(row.token_enc, settings.secret_key)
        mid = machine_id or row.machine_id
        payload = verify_token_local(token, qq=qq, machine_id=mid, public_key_b64=key)
    except ValueError as exc:
        return LicenseStatus(valid=False, qq=qq, reason=str(exc))
    exp = payload["exp"]
    return LicenseStatus(
        valid=True,
        qq=qq,
        tier=str(payload.get("tier", "")),
        expires_at=dt.datetime.fromtimestamp(exp, tz=dt.UTC).isoformat(),
    )


def machine_license_status(
    settings: Settings,
    *,
    machine_id: str | None = None,
    public_key_b64: str | None = None,
) -> LicenseStatus:
    """查询本机机器码授权的状态（不绑定 QQ）。"""
    return license_status(
        MACHINE_LICENSE_KEY,
        settings,
        machine_id=machine_id,
        public_key_b64=public_key_b64,
    )


def candidate_license_keys() -> list[str]:
    """本机可能持有 license 的本地键：优先机器级授权，其次兼容旧版按 QQ 保存的授权。"""
    keys: list[str] = [MACHINE_LICENSE_KEY]
    try:
        from app.accounts import list_accounts
        from app.http.tencent import qq_plain

        for account in list_accounts():
            if not (account.uin or "").strip():
                continue
            qq = qq_plain(account.uin)
            if qq and qq != "0" and qq not in keys:
                keys.append(qq)
    except Exception:  # noqa: BLE001 - DB 未初始化/测试环境视为无账号
        pass
    return keys


def resolve_active_license(
    settings: Settings,
    *,
    machine_id: str | None = None,
    public_key_b64: str | None = None,
) -> tuple[str, str, LicenseStatus] | None:
    """查找当前机器可用的授权，返回 ``(qq, token, status)``。

    优先使用不绑 QQ 的机器级授权（``qq=""``）；没有时兼容旧版按账号 QQ 保存的
    授权，保证升级前已激活的用户仍可拉取活动。无有效授权返回 ``None``。
    """
    mid = machine_id or get_machine_id()
    for qq in candidate_license_keys():
        status = license_status(
            qq,
            settings,
            machine_id=mid,
            public_key_b64=public_key_b64,
        )
        if not status.valid:
            continue
        row = load_license(qq, settings)
        if row is None:
            continue
        try:
            token = decrypt_secret(row.token_enc, settings.secret_key)
        except Exception:  # noqa: BLE001 - 解密失败视为该记录不可用，继续找下一条
            continue
        return qq, token, status
    return None


def _server_url(settings: Settings) -> str:
    url = settings.license_server_url.strip().rstrip("/")
    if not url:
        raise ValueError("未配置授权服务器地址（DNF_LICENSE_SERVER_URL）")
    return url


def activate(code: str, qq: str, settings: Settings, *, machine_id: str,
             timeout: float | None = None) -> LicenseStatus:
    """在线激活：POST /api/v1/activate，成功后加密落库。

    ``qq`` 可传 ``""``（机器码授权）：只提交激活码与当前机器码，服务端按机器码
    记录授权，无需本地 QQ。旧版按 QQ 激活的调用仍兼容。
    失败返回 valid=False + reason（服务端 detail 或网络错误），不抛异常，便于 UI/CLI 展示。
    """
    try:
        url = _server_url(settings)
    except ValueError as exc:
        return LicenseStatus(valid=False, qq=qq, reason=str(exc))
    try:
        resp = requests.post(
            f"{url}/api/v1/activate",
            json={"code": code.strip(), "qq": qq, "machine_id": machine_id},
            timeout=timeout or settings.http_timeout,
        )
    except requests.RequestException as exc:
        return LicenseStatus(valid=False, qq=qq, reason=f"连接授权服务器失败：{exc}")

    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        return LicenseStatus(valid=False, qq=qq, reason=f"激活失败（{resp.status_code}）：{detail}")

    data = resp.json()
    token = data.get("license", "")
    if not token:
        return LicenseStatus(valid=False, qq=qq, reason="激活响应缺少 license")
    try:
        payload = verify_token_local(token, qq=qq, machine_id=machine_id)
    except ValueError as exc:
        return LicenseStatus(valid=False, qq=qq, reason=f"服务端返回的 license 无效：{exc}")

    exp = int(payload["exp"])
    save_license(qq, token, machine_id, _exp_datetime(exp), settings)
    return LicenseStatus(
        valid=True,
        qq=qq,
        tier=str(payload.get("tier", "")),
        expires_at=dt.datetime.fromtimestamp(exp, tz=dt.UTC).isoformat(),
    )
