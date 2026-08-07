"""api/djc_api.py 单元测试（道聚城签名与请求拼装）"""

import uuid

from Crypto.Cipher import AES

from api.djc_api import (
    DJC_APP_VERSION,
    DJC_SVERSION_NAME,
    DJC_AES_KEY,
    DJC_APPID,
    DJC_REFERER,
    build_bind_role_list_url,
    build_djc_cookie_string,
    build_sdjc_sign,
    compute_g_tk,
    ensure_device_id,
    get_mill_seconds,
    _aes_encrypt,
    _rsa_encrypt,
    PUBLIC_KEY_FILE,
)
from config import UserSession


class TestMillSeconds:
    def test_returns_int(self):
        assert isinstance(get_mill_seconds(), int)

    def test_is_millisecond_granularity(self):
        import time

        # get_mill_seconds() 是 int(time.time()*1000)，截断可能导致
        # 与未截断的 float 边界差 1ms，按 int 截断后比较
        before = int(time.time() * 1000)
        val = get_mill_seconds()
        after = int(time.time() * 1000)
        assert before <= val <= after


class TestComputeGTk:
    def test_empty_skey(self):
        assert compute_g_tk("") == 5381

    def test_single_char(self):
        # 参照旧版 getACSRFTokenForAMS 的迭代算法计算出的参考值
        assert compute_g_tk("a") == 177670

    def test_returns_int(self):
        assert isinstance(compute_g_tk("@abc"), int)


class TestAESEncrypt:
    def test_roundtrip(self):
        """AES/ECB 加密后可正确解密还原"""
        key = DJC_AES_KEY
        raw = "123456+abcdef+1234567890123+149"
        encrypted = _aes_encrypt(key, raw)
        cipher = AES.new(key.encode(), AES.MODE_ECB)
        decrypted = cipher.decrypt(encrypted)
        # PKCS7 去填充
        pad_len = decrypted[-1]
        plain = decrypted[:-pad_len].decode()
        assert plain == raw

    def test_deterministic(self):
        """AES/ECB 是确定性的：同一输入两次加密结果一致"""
        key = "0123456789abcdef"  # AES-128 要求 16 字节 key
        assert _aes_encrypt(key, "hello") == _aes_encrypt(key, "hello")

    def test_pkcs7_padding_for_block_aligned(self):
        """块对齐输入也补一整块填充（PKCS7 规范）"""
        key = "0123456789abcdef"
        encrypted = _aes_encrypt(key, "A" * 16)
        assert len(encrypted) == 32


class TestBuildSdjcSign:
    def test_returns_hex_string(self):
        sign = build_sdjc_sign("123456", "aabbccdd-0000-0000-0000-000000000000")
        assert isinstance(sign, str)
        int(sign, 16)  # 是合法 hex

    def test_rsa_2048_hex_length(self):
        """RSA-2048 加密得到 256 字节，hex 为 512 位"""
        sign = build_sdjc_sign("123456", "aabbccdd-0000-0000-0000-000000000000")
        assert len(sign) == 512

    def test_random_padding_different_outputs(self):
        """RSA PKCS1_v1_5 使用随机填充：同输入两次输出不同"""
        s1 = build_sdjc_sign(
            "123456", "aabbccdd-0000-0000-0000-000000000000", now_milliseconds=1700000000000
        )
        s2 = build_sdjc_sign(
            "123456", "aabbccdd-0000-0000-0000-000000000000", now_milliseconds=1700000000000
        )
        assert s1 != s2

    def test_uses_provided_timestamp(self):
        """时间戳参与签名原文，不同时间戳输出不同"""
        s1 = build_sdjc_sign(
            "123456", "aabbccdd-0000-0000-0000-000000000000", now_milliseconds=1000
        )
        s2 = build_sdjc_sign(
            "123456", "aabbccdd-0000-0000-0000-000000000000", now_milliseconds=2000
        )
        assert s1 != s2


class TestRSAEncrypt:
    def test_public_key_file_exists(self):
        """public_key.der 已随包提供"""
        assert PUBLIC_KEY_FILE.exists()

    def test_encrypts_and_is_reversible_by_known_key_length(self):
        """RSA 加密输出长度等于公钥模长"""
        data = b"\x01\x02\x03"
        out = _rsa_encrypt(PUBLIC_KEY_FILE, data)
        assert len(out) == 256  # 2048-bit RSA


class TestBuildBindRoleListUrl:
    def test_contains_required_params(self):
        url = build_bind_role_list_url(
            "aabbccdd-0000-0000-0000-000000000000", "deadbeef"
        )
        assert "_service=app.role.bind_list" in url
        assert "appVersion=149" in url
        assert "sDeviceID=aabbccdd-0000-0000-0000-000000000000" in url
        assert "sDjcSign=deadbeef" in url
        assert "sVersionName=v4.7.3.0" in url
        assert "platform=android" in url

    def test_starts_with_https(self):
        assert build_bind_role_list_url("dev", "sign").startswith("https://")


class TestBuildDjcCookieString:
    def test_format(self):
        cookie = build_djc_cookie_string("oid", "tok")
        assert f"appid={DJC_APPID}" in cookie
        assert f"appVersion={DJC_APP_VERSION}" in cookie
        assert "openid=oid" in cookie
        assert "access_token=tok" in cookie
        assert "acctype=qc" in cookie

    def test_referer_constant(self):
        assert DJC_REFERER == "https://daoju.qq.com/index.shtml"


class TestEnsureDeviceId:
    def test_generates_36_char_uuid(self):
        session = UserSession(qq_number="123456")
        dev = ensure_device_id(session)
        assert len(dev) == 36
        uuid.UUID(dev)  # 合法 UUID

    def test_stable_across_calls(self):
        session = UserSession(qq_number="123456")
        assert ensure_device_id(session) == ensure_device_id(session)

    def test_deterministic_per_qq(self):
        """同一 QQ 号生成的设备ID固定"""
        s1 = UserSession(qq_number="123456")
        s2 = UserSession(qq_number="123456")
        assert ensure_device_id(s1) == ensure_device_id(s2)

    def test_different_qq_different_device(self):
        s1 = UserSession(qq_number="111")
        s2 = UserSession(qq_number="222")
        assert ensure_device_id(s1) != ensure_device_id(s2)

    def test_writes_back_to_session(self):
        session = UserSession(qq_number="123456")
        ensure_device_id(session)
        assert session.device_id


class TestConstants:
    def test_version_constants(self):
        assert DJC_APP_VERSION == 149
        assert DJC_SVERSION_NAME == "v4.7.3.0"
        assert DJC_AES_KEY == "se35d32s63r7m23m"
        assert DJC_APPID == "1101958653"
