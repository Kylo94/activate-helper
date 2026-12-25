"""更新内容短摘要：单行、去 Markdown、限长。"""

from app.update_notes import notes_line, short_notes


def test_short_notes_flattens_and_truncates() -> None:
    raw = "- **修复** `内核` 下载进度\n- 新增 [井盖杯](https://example.test)活动\n- " + "长" * 90
    text = short_notes(raw, limit=30)
    assert "\n" not in text
    assert "`" not in text and "](" not in text
    assert len(text) == 31 and text.endswith("…")


def test_notes_line_empty_when_missing() -> None:
    assert notes_line(None) == ""
    assert notes_line("   ") == ""
    assert notes_line("新增签到") == "更新内容：新增签到"
