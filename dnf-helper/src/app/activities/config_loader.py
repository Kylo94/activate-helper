"""JSON 活动配置加载与校验。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFINITIONS_DIR = Path(__file__).resolve().parent / "definitions"


def load_activity_configs() -> list[dict[str, Any]]:
    configs: list[dict[str, Any]] = []
    for path in sorted(DEFINITIONS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in ("code", "name", "engine", "activity_id", "url"):
            if not data.get(key):
                raise ValueError(f"活动配置 {path.name} 缺少字段: {key}")
        if data["engine"] != "ide":
            raise ValueError(f"活动配置 {path.name} 暂不支持 engine={data['engine']}")
        configs.append(data)
    return configs
