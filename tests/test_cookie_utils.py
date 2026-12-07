from app.cookie_utils import normalize_cookie_header


def test_normalize_header_keeps_request_header_form() -> None:
    raw = " uin=o123; skey=abc=def ; broken "
    assert normalize_cookie_header(raw) == "uin=o123; skey=abc=def"


def test_normalize_devtools_table_filters_domains_and_ascii() -> None:
    raw = "\n".join(
        [
            "name\tvalue\tdomain\tpath",
            "H_PS_PSSID\t12345\t.bbs.colg.cn\t/",
            "Hm_lvt_x\t111,222\t.bbs.colg.cn\t/",
            "HMACCOUNT\tABC\t.baidu.com\t/",
            "bad\t会话\t.colg.cn\t/",
        ]
    )
    result = normalize_cookie_header(raw, ("colg.cn", "qq.com"))
    assert result == "H_PS_PSSID=12345; Hm_lvt_x=111,222"


def test_normalize_table_allows_qq_cookie_and_dedupes() -> None:
    raw = "\n".join(
        [
            "pt_token\told\t.bbs.colg.cn\t/",
            "pt_token\tnew\t.qq.com\t/",
            "bbs_token\tv\tcolg.cn\t/",
        ]
    )
    assert normalize_cookie_header(raw, ("colg.cn", "qq.com")) == (
        "pt_token=new; bbs_token=v"
    )
