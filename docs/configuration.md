# 配置与安全

返回 [README](../README.md)。

## 环境变量

所有配置通过 `DNF_` 前缀的环境变量读取；环境变量优先级高于 `.env` 文件。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DNF_SECRET_KEY` | 无（必填） | 登录态加密密钥，至少 16 位，不能是占位值 |
| `DNF_TIMEZONE` | `Asia/Shanghai` | 业务时区，用于「今天/本月」判定与时间窗口 |
| `DNF_DATABASE_URL` | 源码：项目根 `data/dnf_helper_local.db`；打包版：`~/.dnf-helper/dnf_helper_local.db` | SQLite 路径 |
| `DNF_USER_DATA_DIR` | 空（源码用项目 `data/`，打包版用 `~/.dnf-helper/`） | 打包版的数据根目录（数据库、自定义活动定义） |
| `DNF_DEFINITIONS_DIR` | 空（用内置定义） | 自定义活动定义目录；容器/打包版建议指向持久卷 |
| `DNF_SHARE_RELAY_HOST` | 空（自动探测本机网卡 IP） | 扫码回填的中间页访问地址，如 `192.168.1.9:8080` |
| `DNF_HELPER_APP_SCHEME` | 空（用官方三国活动页 scheme） | 扫码回填页唤起助手 App 的自定义链接 |
| `DNF_HELPER_QR_TRUST_ENV` | `false` | 助手与 QQ 主态两条纯 HTTP 扫码是否走系统代理；默认关闭避免代理干扰腾讯直连，仅代理环境需要开启 |
| `DNF_APP_NAME` | `dnf-helper` | 应用名（内部使用） |
| `DNF_IN_DOCKER` | 空 | 由 `docker-compose.yml` 设为 `1`，UI 据此切换容器模式（二维码投屏、禁用账密登录） |
| `DNF_LOG_LEVEL` | `INFO` | 日志级别 |
| `DNF_DEBUG` | `false` | 为 `true` 时打印 SQL |
| `DNF_HTTP_TIMEOUT` | `15` | 单请求超时秒数 |
| `DNF_HTTP_RETRIES` | `3` | 请求级重试次数（腾讯接口 401/504 与网络异常时重试） |
| `DNF_RETRY_BACKOFF` | `0.5` | 退避基数秒，按指数增长（0.5 → 1 → 2…） |
| `DNF_ACTIVITY_RETRIES` | `2` | 整轮活动遇网络错误时的最多执行次数（含首次） |
| `DNF_WEBHOOK_ENABLED` | `false` | 是否推送执行汇总通知 |
| `DNF_WEBHOOK_URL` | 空 | Webhook 地址（企业微信/钉钉/Telegram/自定义） |
| `DNF_WEBHOOK_TYPE` | `auto` | `auto`/`wecom`/`dingtalk`/`telegram`/`generic`，auto 按 URL 推断 |
| `DNF_WEBHOOK_SECRET` | 空 | 钉钉加签密钥（可选） |
| `DNF_WEBHOOK_TIMEOUT` | `10` | 通知请求超时秒数 |

时间存储统一为 naive UTC，业务判定按 `DNF_TIMEZONE` 换算。改动时区后，活动 JSON 里的时间窗口会按新时区重新判定。

**执行结果通知**：开启 `.env` 里的 `DNF_WEBHOOK_ENABLED=true` 并填入 `DNF_WEBHOOK_URL` 后，每次 `run` 结束会推送一条汇总（成功/跳过/失败数 + 每项明细）。支持企业微信群机器人、钉钉群机器人（加签填 `DNF_WEBHOOK_SECRET`）、Telegram Bot 和自建服务（通用 JSON `{"title","text"}`）；`auto` 会按 URL 自动识别平台。通知失败不会影响领取结果。配合定时执行（见 [定时执行指南](scheduling.md)）可在每天领取后自动收到汇报。

## 安全说明

- 工具默认只在本机运行；Web UI 默认监听 `0.0.0.0:8080`（便于 Docker / 局域网访问），**请不要直接暴露到公网**。只在本机使用时建议 `uv run python -m app.cli ui --host 127.0.0.1` 把监听限制在回环地址，或用防火墙/反代加访问控制。CLI 命令本身不开放任何端口。
- `skey`、`openid`、`access_token` 和完整 Cookie 经 `DNF_SECRET_KEY` 派生密钥加密后入库。
- 不要把 `.env`、`data/` 或数据库文件提交到版本库（已配置 gitignore）。
- 不要在公共电脑上保存他人账号登录态。
- 登录态失效后重新扫码或导入，不要复用过期 Cookie。
