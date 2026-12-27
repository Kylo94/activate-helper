"""实验：活动通用化架构（连接器 / 模板继承 / 生成向导 / 离线回放）。

本包是调研文档 ``docs/activity-architecture-research.md`` P0/P1 的可运行原型。
所有能力均为**显式启用**：只有活动定义写了 ``extends``、用到 ``assert`` / ``while``
步骤或显式只读试跑时才生效，未改动的既有定义行为完全一致。
"""

from __future__ import annotations
