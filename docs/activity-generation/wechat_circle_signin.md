# 微信游戏圈「签到有礼」活动生成记录

> 原始输入是一张二维码图片：`https://game.gtimg.cn/images/dnf/act/a20250116index/pc/activity/qrcode2.png`。
> 这是本项目第一个微信生态活动，结论是：**可以做，但不能用 QQ 侧凭证，必须从微信客户端导一份带票据的 URL**。

## 1. 二维码与落地页

用 macOS Vision / zbar 解出二维码内容：

```text
https://game.weixin.qq.com/cgi-bin/h5/lite/circlecenter/index.html?ssid=203&appid=wx59d0befe3cd8bedb&tab_id=110433&wxag_act_id=618853&wxag_act_type=3&act_query_str={"bid":"acs_page","aid":"618853","pid":0,"kid":"0D2MCAqK3uhpSQZNcNld_cnQeX_Adcdpeq_XfcLgwLk-v2"}&wechat_pkgid=lite_circlecenter&liteapp=liteapp://wxalited17d79803d8c228a7eac78129f40484c?path=pages%2Findex%2Findex#wechat_redirect
```

页面在 PC DNF 活动页 `https://dnf.qq.com/act/a20250116index/` 中位于「微信重力之泉补给 / 每日抽补给」条目下。

关键参数：

| 参数 | 值 | 说明 |
| --- | --- | --- |
| `appid` | `wx59d0befe3cd8bedb` | 微信游戏 DNF 小程序 AppID |
| `tab_id` | `110433` | 圈子页签 |
| `wxag_act_id` / `aid` | `618853` | 二维码对应的「每日抽补给」活动 |
| `wxag_act_type` | `3` | ACS 活动页类型 |
| `bid` | `acs_page` | ACS 业务 ID |
| `kid` | `0D2MCAqK3uhpSQZNcNld_cnQeX_Adcdpeq_XfcLgwLk-v2` | 活动密钥 ID |

## 2. 静态资源清单

| 资源 | 大小 | 用途 |
| --- | --- | --- |
| `circlecenter/index.html` | 18 KB | `goLiteCircle()` 会把微信内访问重定向到 LiteApp |
| `circlecenter/js/2026102916/index_8a38c592.js` | 4.6 MB | 圈子页签、ACS 活动加载与分享逻辑 |
| `activity/static/lib/acs.js` | 1.5 MB | ACS 组件框架、`$D` 请求封装、签到/领奖组件实现 |
| `lite_acs_act/js/2025112710/index_9de5f1f3.js` | 87 KB | LiteApp 入口 |
| `h5/static/web/eevee.js` | 861 KB | 微信游戏基础库，注入登录票据与 `x-wxgame-session` |

## 3. 鉴权：为什么普通 HTTP 拿不到数据

裸调 `getacsactinfo` / `acsactionexec` 一律 `401 / errcode=40001 API_Invalid_Credential`。

`eevee.js` 表明微信客户端会在每个 CGI URL 上追加：

- `uin`：base64 微信 uin
- `key`：A8Key 风格票据
- `pass_ticket`
- `exportkey`，可经 `gamecenterauthwap/getsessionfromexportkey` 换 `auth_session_id`
- `abtest_cookie`、`wx_header`
- PC 微信额外注入 `x-wxgame-session`

QQ 的 `skey/openid` 无法替代。二维码 URL 本身只有活动参数，没有票据，所以**静态逆向只能恢复接口形态，不能完成实调**。

### 本次采用的抓取方式

1. Android 手机开 USB 调试，微信内打开 `http://debugxweb.qq.com/?inspector=true` 开启 XWeb Inspector。
2. 当前页面是 `WxaLiteAppLiteUI` 时 DevTools 看不到目标；用 `realnameversion=1` 让页面留在普通 H5 WebView：
   `...&realnameversion=1`。
3. `adb forward tcp:9226 localabstract:webview_devtools_remote_<pid>`，从 `http://127.0.0.1:9226/json/list` 拿到目标页。
4. 通过 CDP `Network.enable` + `Page.reload` 抓请求，用 `Network.getResponseBody` 取响应体。

**重要**：DevTools 里复制到的当前页面 URL 已含全部票据；把这份 URL 存到账号扩展凭证 `wechat_game_url` 即可让脚本复用。票据有时效，失效后需重新抓取导入。

**更简单的获取方式（无需 ADB / DevTools）**：微信客户端打开活动 H5 后，右上角「… → 复制链接」得到的**当前页 URL 本身就带全套票据**，直接粘到 `wechat_game_url` 即可（v1.14.1 起）。「发送给好友 / 文件传输助手」产出的 `cgi-bin/comm/openlink?...&url=<编码后的真实地址>` 包装链接同样支持——解析器会自动解开内层 `url=` 参数。前提是页面确实在微信客户端内打开、且票据未过期（链接里能看到 `uin=` `key=` `pass_ticket=`）；PC 浏览器直接打开活动页没有这些参数。

**扫码回填（v1.16.0，推荐）**：带票据的链接只能从手机微信复制、手动传回电脑很麻烦。复用助手凭证的扫码回填框架（`app/ui/share_relay.py`，同一套 HMAC token + 二维码 + 手机中间页），账号页「微信游戏 → 扫码回填」弹出二维码，手机微信扫码打开中间页，第 1 步点「打开活动页」进入签到有礼复制链接，第 2 步粘贴提交即直接写入 `wechat_game_url`，PC 端自动刷新。中间页内置 `realnameversion=1` 的签到有礼 H5 入口（可用 `DNF_WECHAT_ACT_URL` 覆盖，页面可改），提交时用 `parse_wechat_game_url` 强校验票据。服务器部署时把 `DNF_SHARE_RELAY_HOST` 设为公网地址即可让手机访问。手动粘贴入口保留在「其他登录/导入方式 → 微信链接回填」。

## 4. 活动识别：二维码活动已结束，真正可做的是「签到有礼」

用 `realnameversion=1` 打开二维码 URL 后，`getacsactinfo` 返回：

```json
{"errcode":197033606,"errmsg":"活动已结束","data":{}}
```

同一响应里的 `getgamegroupindexhead` 列出了圈子页签，当前「签到有礼」实际是：

| 字段 | 值 |
| --- | --- |
| `tab_id` | `162375` |
| `wxag_act_id` / `aid` | `658894` |
| `act_query_str.kid` | `A1Obt6ah6RdLSO8M1TOMAhr8yX04iwB5qC8iJ_1WiKYIdu0tRq7LUr79GZL8Ws46wNgG5x2Sj3Jm1ofhYzkipw-v2` |
| `act_title` | 签到有礼 |
| 活动窗口 | `begin_time=1795622400`，`end_time=1798041599`（北京时间 2026-11-24 ~ 2026-12-23 左右） |

所以适配器以 `aid=658894` 为准；二维码里的 `618853` 仅作为入口记录，不再实现。

## 5. 接口表

公共前缀：`https://game.weixin.qq.com/cgi-bin/gameacsplatformwap`

### 5.1 查询活动配置与状态

```http
POST /getacsactinfo?build_version=2026102916&<微信票据 query>
Content-Type: application/json; charset=utf-8
```

```json
{"req":{"bid":"acs_page","aid":"658894","pid":0,"kid":"...","ptid":2},"build_version":2026102916}
```

`ptid=2` 对应 Android（IOS=1 / ANDROID=2 / MAC=3 / WIN=4）。响应 `errcode=0` 时，
`data.component_results_map` 是真正的组件数据，`data.front_comp_page` 是同样的 JSON 字符串，
适配器会合并两者。

主要组件：

| 组件 | action | 关键字段 |
| --- | --- | --- |
| `acs_act_base` | `action_get_act_info` | `act_title`、`act_time`、`support_comp_version` |
| `sign_in` | `action_get_sign_in_init_info` | `sign_in_total_count`、`is_today_sign_in`、`sign_in_conf_list` |
| `sign_in` | `action_get_subscribe_info` | `is_subscribed`、`subscribe_template_id` |
| `game_role` | `action_get_init_info` | `user_partition_info.is_reg/ck/openid`、`app_info` |
| `reward_send` | `action_get_reward_detail` | `reward_list[].reward_id/received_count/source_conf` |
| `task` | `action_get_task_result` | 加入游戏圈任务（本次未实现） |

签到档位 `sign_in_conf_list[]`：

| 字段 | 含义 |
| --- | --- |
| `sign_in_status=1` | 未达成（还没签到到该天） |
| `sign_in_status=2` | 已签到、奖励待领取 |
| `sign_in_status=3` | 已领取（推断，未在本次账号出现） |
| `is_sign_in` | 是否已签到该天 |
| `reward_id` | 档位对应的奖励 ID |

### 5.2 执行动作

```http
POST /acsactionexec?build_version=2026102916&<微信票据 query>
Content-Type: application/json; charset=utf-8
```

请求体必须带 `pver:1`，否则返回 `errcode=197033711 协议版本错误`。

```json
{
  "req": {
    "bid": "acs_page",
    "aid": "658894",
    "pid": 0,
    "kid": "...",
    "ptid": 2,
    "pver": 1,
    "params_map": {},
    "comm_action_params_map": {
      "action_sign_in": {"key": "222112", "param": "{}"}
    }
  },
  "build_version": 2026102916
}
```

| 动作 | 组件 key | `param` | 用途 |
| --- | --- | --- | --- |
| `action_sign_in` | `222112` | `{}` | 每日签到 |
| `action_get_sign_in_init_info` | `222112` | `{}` | 刷新签到状态 |
| `action_send_reward` | `222111` | `{"reward_id":"730001","ck":"weixin","serial":"","amount":0}` | 领取签到档位奖励 |

`ck` 来自 `game_role.action_get_init_info.user_partition_info.ck`，缺失时默认为 `weixin`。

## 6. 实调结果与错误语义

| 场景 | 结果 |
| --- | --- |
| 二维码活动 `618853` | `197033606 活动已结束` |
| 查询 `658894` | `errcode=0`，返回签到/角色/奖励组件 |
| `action_sign_in` 当日已签到 | `197034088 当日已签到，无法再次签到` |
| `action_get_sign_in_init_info` | `errcode=0`，可正常刷新状态 |
| `action_send_reward`（未绑定角色） | `197034002 System Error` |
| 点击页面「领取」按钮 | 跳转到 `dnf.qq.com` 绑定页，未产生真实领取 |

**账号绑定是硬门槛**：当前测试微信号 `user_partition_info.is_reg=false`，页面提示「登录 QQ/微信账号即可与当前微信号绑定……活动奖励在对应活动周期内仅限领取 1 次」。未绑定时脚本先做签到，再尝试用道聚城绑定角色自动绑定（见下）。

### 自动绑定角色的尝试（v1.14.0）

微信侧绑定协议本身是纯 HTTP，可在 `acsactionexec` 里直接调用，实测用同一份票据把只读接口全部调通：

| 动作 | 组件 key | 参数 | 结果 |
| --- | --- | --- | --- |
| `action_get_init_info` | `222114` | `appid/ck/role_plat_id` | `errcode=0`，返回 `is_reg/is_auth/is_grant` |
| `action_get_partition_list` | `222114` | `appid/ck/role_plat_id` | `errcode=0`，返回 120 个大区，`partition_id` 与道聚城 `service_id` 同构（1=广东一区、13=东北一区） |
| `action_get_user_save_partition_info` | `222114` | `appid/ck/role_plat_id` | `errcode=0`，未绑定时返回空列表 |
| `action_save_partition_info` | `222114` | `appid/area/partition_id/partition_name/role_id/role_name/ck/role_plat_id` | 缺 QQ 互联授权 ticket 时返回 `16103103 角色失效，请重新选择` |

脚本实现：未绑定（`is_reg=false`）时用 `RoleBindingService.resolve_role()` 取道聚城绑定角色（如东北一区/`48100914`），自动提交 `action_save_partition_info`，复查 `action_get_init_info` 的 `is_reg` 确认生效后才继续领奖；道聚城无角色、绑定失败或状态未生效都按跳过处理，不阻断签到。

**但 QQ 互联授权这一步无法纯 HTTP 脚本完成**：活动配置 `is_auth=true` 只代表网页版 QQ 登录；角色绑定真正需要的是微信侧 QQ 互联授权 ticket，而 `action_get_user_auth` 返回空、`action_check_qq_user_auth` 报 `197034050`。前端补授权走 `openQQLogin()` → 微信内嵌小程序 `weapp://wxda09e5b08eb5f65a` 的 `pages/qq-login/index.html?common_auth=1`，依赖微信客户端 JSBridge 与小程序登录上下文，不走标准 HTTP，也不暴露可调试 WebView。因此需在微信内手动完成一次 QQ 授权（长期有效），之后脚本即可自动绑定+领奖。

返回码分级：

| 返回码/文案 | 项目分类 |
| --- | --- |
| `40001`、`40048 invalid url domain` | `LOGIN_INVALID`（票据失效，需重新导入 URL） |
| `197033606 活动已结束` | `NOT_ELIGIBLE` → 跳过 |
| `197034088 当日已签到` | `ALREADY_DONE` → 跳过 |
| `197034002 System Error`（未绑定） | `NOT_ELIGIBLE` → 跳过 |
| 含「频繁/风控/环境异常/操作过快」 | `RISK_CONTROL` |
| 其它 | `SERVER` |

## 7. 实现形态与文件

选 Python 适配器：腾讯 ACS 组件协议、动态签到档位、微信票据导入都不是固定 JSON 能覆盖的。

| 文件 | 说明 |
| --- | --- |
| `src/app/activities/wechat_acs_common.py` | URL 票据解析、ACS 请求封装、错误码分级、组件合并；后续微信 ACS 活动复用 |
| `src/app/activities/builtin/wechat_circle_signin.py` | 签到有礼活动：每日签到 + 已达成档位领奖 + 复用道聚城角色自动绑定 |
| `tests/test_wechat_circle_signin.py` | 票据缺失/无效、活动结束、签到、领奖、已领取、未绑定、登录失效、服务端失败、自动绑定成功/无角色/未生效、URL/openlink 解析共 14 项 |
| `docs/credentials.md` | 新增 `wechat_game_url` 凭证说明 |

凭证写入（推荐 Web UI）：账号页「登录渠道」卡片里新增了「微信游戏 → 导入链接」一行，点开弹窗粘贴链接即可，**保存前会自动校验 `uin/key/pass_ticket` 是否齐全**，避免把分享链接当成凭证存进去。

命令行等价写法：

```bash
uv run python -m app.cli credential-set --account 1 \
  --key wechat_game_url \
  --value '从微信复制的含 uin/key/pass_ticket 的完整页面 URL'
```

启用活动：

```bash
uv run python -m app.cli activity-enable --account 1 --activity wechat_circle_signin
uv run python -m app.cli run --account 1 --activity wechat_circle_signin
```

票据过期、活动结束、未绑定角色都按跳过处理并在运行记录里给出下一步提示。

## 8. 限制与下一步

- **未验证真实领取**：测试账号微信侧 QQ 互联授权未建立，`action_save_partition_info` 返回 `16103103 角色失效`；需在微信内完成一次 QQ 授权后，再跑一次确认自动绑定与 `action_send_reward` 成功响应。
- **QQ 授权无法脚本化**：补授权走微信内嵌小程序 `weapp://wxda09e5b08eb5f65a`，依赖客户端 JSBridge，纯 HTTP 脚本无法签发；脚本已把该步之前的角色复用和绑定提交做完，只差这一个前置动作。
- **票据有效期未知**：`key/pass_ticket/exportkey` 属于微信客户端会话票据，可能几小时或几天失效；失效后需重新从 DevTools 导入。
- **iOS / PC 微信**：本次只在 Android XWeb Inspector 下验证；iOS 可用 Safari 网页检查器，PC 微信没有 ADB，需要另做抓包方案。
- **未实现**：加入游戏圈任务（`task` 组件）、订阅提醒、`抽奖有礼` 页签（aid 可能不同）。
- 若后续做其它微信 ACS 活动，直接复用 `wechat_acs_common.py`，只新写活动号/组件 key/动作参数。
