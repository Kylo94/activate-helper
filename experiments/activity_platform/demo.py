"""实验向导演示：录制样本 → 平台识别 → 生成定义 → 只读试跑 → 完整回放。

运行方式（仓库根目录）：

    uv run python experiments/activity_platform/demo.py

脚本不会发出任何真实网络请求：回放完全基于 ``sample_activity.json`` 里的
录制响应。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from app.activities.config_loader import validate_config_data  # noqa: E402
from app.activities.platform import har as har_mod  # noqa: E402
from app.activities.platform import wizard  # noqa: E402
from app.activities.platform.connectors import detect  # noqa: E402
from app.activities.platform.replay import replay_activity  # noqa: E402


def main() -> None:
    fixture_path = Path(__file__).with_name("sample_activity.json")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    first_url = fixture["calls"][0]["url"]
    connector = detect(first_url)
    print(f"识别平台: {connector.name}（{connector.label}）")
    print(f"所需凭证: {', '.join(connector.credentials) or '无'}")

    draft = wizard.draft_from_fixture(fixture, "demo_wizard", "向导演示活动")
    print("\n生成的活动定义草稿:")
    print(json.dumps(draft, ensure_ascii=False, indent=2))

    resolved = validate_config_data(draft)
    print("\n模板展开后（模板自动补全）:")
    print(json.dumps(resolved, ensure_ascii=False, indent=2))

    readonly = replay_activity(draft, fixture, readonly_only=True)
    print(f"\n只读试跑: ok={readonly.ok}  {readonly.message}")
    for line in readonly.details:
        print(f"  - {line}")
    print(f"  实际执行请求: {[item['flow_id'] for item in readonly.trace]}")

    full = replay_activity(draft, fixture)
    print(f"\n完整回放: ok={full.ok}  {full.message}")
    for line in full.details:
        print(f"  - {line}")
    print(f"  实际执行请求: {[item['flow_id'] for item in full.trace]}")

    har_text = Path(__file__).with_name("sample_har.json").read_text(encoding="utf-8")
    imported = har_mod.parse_har(har_text)
    print("\nHAR 导入（浏览器「另存为 HAR」）:")
    print(
        f"  页面: {imported.page_url}；候选接口 {len(imported.calls)} 条，"
        f"过滤 {imported.skipped} 条静态/失败/重复请求"
    )
    for call in imported.calls:
        print(f"  - {call.method} {call.url}  角色={wizard.classify_role(call)}")
    har_draft = wizard.draft_from_har(har_text, "demo_har", "HAR 演示活动")
    har_readonly = replay_activity(har_draft, imported.to_fixture(), readonly_only=True)
    print(
        f"  生成草稿请求: {list(har_draft['requests'])}；"
        f"只读试跑 ok={har_readonly.ok}（{har_readonly.message}）"
    )


if __name__ == "__main__":
    main()
