# dnf-helper

`dnf-helper` 是一个本地运行的 DNF 活动领取命令行工具。它把多个账号、登录态、活动执行和运行记录收拢到一个轻量 CLI 中，适合在个人电脑上长期使用。

主要能力：

- 本地扫码登录，也支持手动导入浏览器 cookie。
- 多账号管理，每个账号独立保存登录态。
- 活动以插件形式注册，命令层不感知具体活动实现。
- 每个账号可按活动独立开关。
- 所有执行结果写入本地 SQLite，可随时查看。
- 登录态和完整 cookie 加密保存在本地。

---

## 环境要求

- Python 3.12+
- `uv`
- 桌面环境：扫码登录需要本机浏览器
- macOS / Linux / Windows

---

## 快速开始

```bash
cd dnf-helper
uv sync
```

生成并写入登录态加密密钥：

```bash
python -c "import secrets; print('DNF_SECRET_KEY=' + secrets.token_urlsafe(48))" > .env
```

初始化本地数据库：

```bash
uv run python -m app.cli init
```

查看可用命令：

```bash
uv run python -m app.cli --help
```

---

## 登录态

### 扫码登录

扫码登录使用可选依赖 `playwright`：

```bash
uv sync --group qr
uv run python -m app.cli qr-login --name 大号
```

程序会打开本机浏览器。请在页面中完成 QQ 扫码登录。登录成功后，工具会等待并保存浏览器上下文中的 `uin/skey`；如果同时存在 `openid/access_token`，也会一并保存。

扫码入口使用 QQ 登录专用页面。程序会严格等待真正的 `skey`，不会用 `p_skey` 代替。

可以调整等待时间：

```bash
uv run python -m app.cli qr-login --name 大号 --timeout 180
```

### 手动导入 cookie

如果扫码不可用，可以从浏览器复制 cookie 后导入：

```bash
uv run python -m app.cli import-cookie \
  --name 大号 \
  --cookie 'uin=o123456; skey=xxx; openid=yyy; access_token=zzz'
```

如果 cookie 字符串中没有 `uin`：

```bash
uv run python -m app.cli import-cookie \
  --name 大号 \
  --uin o123456 \
  --cookie 'skey=xxx; openid=yyy; access_token=zzz'
```

### 补充道聚城 QC 登录态

道聚城凭证（`openid/access_token`）可以单独补充，不会覆盖已有的 `uin/skey`。

浏览器登录：

```bash
uv run python -m app.cli qc-login --account 1
```

手动合并：

```bash
uv run python -m app.cli qc-import \
  --account 1 \
  --cookie 'openid=xxx; access_token=yyy'
```

补充后再执行 `verify`，即可看到 QC 凭证状态。QC 登录会校验浏览器中的 QQ 标识，必须与目标账号一致；不一致会拒绝保存，避免串号。

清除错误 QC 凭证：

```bash
uv run python -m app.cli qc-clear --account 1
```

注意：`道聚城每日签到` 当前仍受服务端 App 登录态限制，补充网页 QC 凭证不保证该活动可执行。

---

## 账号管理

列出账号：

```bash
uv run python -m app.cli accounts
```

删除账号：

```bash
uv run python -m app.cli account-remove 1
```

验证账号登录态：

```bash
uv run python -m app.cli verify --account 1
```

验证结果会显示 `uin/skey` 与道聚城 QC 凭证各自的探测结论。登录态变更后，建议重新验证一次。

---

## 活动管理

列出当前注册的活动：

```bash
uv run python -m app.cli activities
```

当前内置：

- `dnf_bind_phone`：绑定手机活动（Python 特殊逻辑）
- `dnf_jinggai_pk_gift`：井盖杯决斗场见面礼（JSON 配置驱动，仅当前周次）

新增普通活动优先写 JSON 配置，放在 `src/app/activities/definitions/`。配置描述活动 ID、URL、flow、参数、时间窗口和是否需要角色绑定；Python 只维护通用引擎和少数特殊活动。

启用账号的活动：

```bash
uv run python -m app.cli activity-enable \
  --account 1 \
  --activity dnf_bind_phone
```

关闭账号的活动：

```bash
uv run python -m app.cli activity-disable \
  --account 1 \
  --activity dnf_bind_phone
```

没有启用记录的活动默认不执行。

---

## 执行任务

执行指定账号的指定活动：

```bash
uv run python -m app.cli run \
  --account 1 \
  --activity dnf_bind_phone
```

执行指定账号所有已启用活动：

```bash
uv run python -m app.cli run --account 1
```

执行所有账号所有已启用活动：

```bash
uv run python -m app.cli run --all
```

查看最近运行记录：

```bash
uv run python -m app.cli records
uv run python -m app.cli records --limit 50
```

清理运行记录：

```bash
# 清理全部记录
uv run python -m app.cli records-clear

# 只清理指定账号的记录
uv run python -m app.cli records-clear --account 1
```

---

## 配置

所有配置都通过环境变量读取，前缀为 `DNF_`。也可以写入项目根目录的 `.env` 文件。环境变量优先级高于 `.env`。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DNF_SECRET_KEY` | 无（必填） | 登录态加密密钥，至少 16 位 |
| `DNF_TIMEZONE` | `Asia/Shanghai` | 业务时区，用于“今天/本月”等判断 |
| `DNF_DATABASE_URL` | `data/dnf_helper_local.db` | SQLite 数据库路径 |
| `DNF_LOG_LEVEL` | `INFO` | 日志级别 |
| `DNF_DEBUG` | `false` | 是否打印 SQL |

示例：

```dotenv
DNF_SECRET_KEY=replace-with-a-long-random-secret
DNF_TIMEZONE=Asia/Shanghai
DNF_DATABASE_URL=sqlite:///./data/dnf_helper_local.db
DNF_LOG_LEVEL=INFO
DNF_DEBUG=false
```

`DNF_SECRET_KEY` 非常重要：

- 它用于加密 `skey`、`openid`、`access_token` 和完整 cookie。
- 请妥善备份。
- 一旦更换密钥，已保存的登录态无法解密，需要重新导入。

---

## 项目结构

```text
src/app/
├── cli.py                # 命令行入口
├── config.py             # 配置加载与启动校验
├── db.py                 # SQLite engine / session
├── accounts.py           # 账号、登录态、活动开关
├── sessions/             # 本地扫码登录
├── activities/           # Activity 抽象、注册表、内置活动
├── runner.py             # 执行引擎
├── session_verify.py     # 登录态探测
├── http/                 # HTTP 客户端与接口封装
├── crypto.py             # 签名算法
├── models/               # ORM 模型
└── core/                 # 日志、常量、时间工具
```

数据保存在本地 SQLite 文件中，默认路径为 `data/dnf_helper_local.db`。

---

## 开发

安装开发依赖：

```bash
uv sync
```

常用检查：

```bash
make lint
make type
make test
```

也可以直接执行：

```bash
uv run ruff check .
uv run mypy src
uv run pytest
```

---

## 安全说明

- 工具只在本地运行，不提供公网服务。
- 登录态使用 `DNF_SECRET_KEY` 派生密钥加密后存储。
- 请不要把 `.env`、`data/` 目录或数据库文件提交到版本库。
- 不要在公共电脑上保存他人账号登录态。
- 登录态失效后，请重新扫码或重新导入 cookie。

---

## 常见问题

### 启动时提示 `DNF_SECRET_KEY`

说明密钥缺失、过短或仍是占位值。重新生成一个随机长字符串写入 `.env`。

### 扫码后没有保存账号

确认浏览器中已经完成登录，并且 cookie 中存在 `uin`。如果页面只生成了 QC 凭证而没有 `uin/skey`，请改用 `import-cookie` 手动导入。

### 活动提示“请先绑定大区”

这是账号状态问题，不是登录态失效。请打开对应活动页，用同一个 QQ 登录并绑定 DNF 大区/角色，再重新执行活动。

### 执行时提示登录态失效

执行：

```bash
uv run python -m app.cli verify --account <账号ID>
```

根据提示重新扫码或重新导入 cookie。

### 想换数据库位置

设置 `DNF_DATABASE_URL`：

```bash
export DNF_DATABASE_URL=sqlite:///./data/another.db
uv run python -m app.cli init
```
