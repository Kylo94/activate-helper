# DNF 活动助手（蚊子腿助手 · 重构版）

对旧版 [蚊子腿助手](蚊子腿助手/) 的重构项目。当前处于**登录阶段**：QQ 扫码登录 → 获取 DNF 角色列表。

## 技术栈

- Python 3.12+
- [Playwright](https://playwright.dev/python/)（异步）— 打开 QQ 登录页、扫码后自动提取 Cookie/Token
- [httpx](https://www.python-httpx.org/)（异步）— 调用 DNF 活动 API 获取角色信息
- [pydantic](https://docs.pydantic.dev/) v2 — 数据模型与会话持久化
- [pytest](https://docs.pytest.org/) + pytest-asyncio / pytest-cov — 测试

## 目录结构

```
├── main.py          # CLI 入口（交互菜单）
├── config.py        # 全局配置、数据模型、会话持久化
├── api/dnf_api.py   # DNF 活动 API：角色列表、Token 过期自动刷新
├── auth/qq_login.py # QQ 扫码登录：Playwright 浏览器 + 身份信息提取
└── tests/           # pytest 单元测试
```

## 快速开始

```bash
# 创建并激活虚拟环境（Python 3.12+）
python -m venv .venv
.venv/Scripts/activate          # Windows

# 安装依赖（含测试依赖）
pip install -e ".[test]"
# 首次使用 Playwright 需安装 Chromium
playwright install chromium

# 运行
python main.py
```

主菜单功能：`1` QQ 扫码登录、`2` 强制重登、`3` 查看身份信息、`4` 刷新角色列表、`5` 清除登录状态、`0` 退出。

登录成功后会话（含 Cookie）保存在 `data/session.json`，重启后会自动加载，可直接刷新角色列表。

## 测试

```bash
# 全部测试
pytest tests/ -v

# 带覆盖率
pytest tests/ --cov=. --cov-report=term-missing

# 仅跑单个模块
pytest tests/test_dnf_api.py -v
```

当前覆盖：`config.py` 100%、`api/dnf_api.py` ≈89%；`auth/qq_login.py`（浏览器自动化）与 `main.py`（交互主循环）仍待补充测试。

## 计划

- [x] 登录阶段：扫码登录 + 角色查询 + Token 过期自动刷新
- [ ] 活动列表 / 奖励自动领取
- [ ] 配置界面与多账号支持
