"""COLG QQ 扫码登录的离线测试。"""

from app.sessions.colg_login import COLG_LOGIN_URL, _allowed_cookie, _has_auth


def test_colg_login_url_uses_pc_login_page() -> None:
    assert COLG_LOGIN_URL == "https://bbs.colg.cn/member.php?mod=logging&action=login"


def test_allowed_cookie_filters_colg_and_qq_domains() -> None:
    assert _allowed_cookie("bbs.colg.cn") is True
    assert _allowed_cookie(".bbs.colg.cn") is True
    assert _allowed_cookie("pt.qq.com") is True
    assert _allowed_cookie("example.com") is False
    assert _allowed_cookie("notcolg.cn") is False
    assert _allowed_cookie("colg.cn.example.com") is False


def test_has_auth_requires_nonempty_auth_cookie() -> None:
    assert _has_auth({"6KaR_be18_auth": "f2c***"}) is True
    assert _has_auth({"6KaR_be18_auth": ""}) is False
    assert _has_auth({"Hm_lvt_38d78842": "179***"}) is False
