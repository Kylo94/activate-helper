# 微信游戏圈「签到有礼」领奖通道逆向记录

> 活动：微信游戏圈 DNF 频道「签到有礼」，`aid=658894`，`bid=acs_page`，
> `kid=A1Obt...`，前端 bundle `index_8a38c592.js`（`build_version=2026102916`）。
> 本记录来自 2026-12-15 真机（Android 微信 8.0.80）+ CDP 抓包验证，只写实测结论。

## 结论：签到可 HTTP 自动化，领奖不可

- **签到**（`action_sign_in`，组件 `222112`）：普通 HTTP `POST acsactionexec` 带
  `uin/key/pass_ticket/exportkey` 即可成功，服务端不校验客户端原生签名。
- **领奖**（`action_send_reward`，组件 `222111`）：同一套 HTTP 请求会被服务端拒绝，
  稳定返回 `errcode=197033706 / 无法领取奖励`。已排除：`ck`（前端运行时实测就是
  `qq`）、`cvid`、`ptid`、`key`、票据新旧——都不是原因。
- 因此活动实现改为：自动签到 + 列出待领档位提醒用户去微信手动点击。

## 根因：领奖走微信原生 webTransfer 通道

前端所有 ACS 请求都经 `wg.network.request` 发出，其封装（module 559）为：

```js
async function l(e){
  return await wg.network.request({
    url: e.url, method: e.method||"POST",
    fetchType: c ? "xhr" : "webTransfer",   // c = isNetTestEnv()
    data: e.data
  })
}
// c = (wg.env.getServerInfo().env === 1)；正式环境 env!=1 -> webTransfer
```

`webTransfer` 由微信客户端（JSBridge）发出并在请求上追加原生签名，普通 HTTP
客户端复现不了该签名。证据：真机点击领奖时，CDP `Network` 域抓不到任何
`acsactionexec`（请求不走 WebView 网络栈），但服务端 `received_count` 确实 +1。

## 已验证可行的自动领奖路径（未固化为产品功能）

在**开启了 WebView 调试的微信活动页**里，可通过 CDP 直接调用前端原生通道函数，
让微信客户端自己签名并发请求：

```js
// Runtime.evaluate（awaitPromise=true）
(async()=>{
  const req={bid:'acs_page',aid:'658894',pid:0,kid:'<KID>',ptid:2};
  // 拉状态（只读，已验证 errcode=0）
  const r=await wg.network.request({
    url:'/cgi-bin/gameacsplatformwap/getacsactinfo',
    method:'POST', data:{req,build_version:2026102916}
  });
  // 领奖（有可领档位时）：与前端 reqSendReward 参数一致
  const actions={action_send_reward:{key:'222111',
    param:JSON.stringify({reward_id:'<reward_id>',ck:'qq',serial:'',amount:0})}};
  const req2={...req,pver:1,params_map:{},comm_action_params_map:actions};
  return await wg.network.request({
    url:'/cgi-bin/gameacsplatformwap/acsactionexec',
    method:'POST', data:{req:req2,build_version:2026102916}
  });
})()
```

实测：`wg` 全局可访问，`wg.network.request` 在 CDP 上下文里发 `getacsactinfo`
成功（`errcode=0`），证明原生通道可被脚本驱动。**领奖分支因验证时账号所有档位
已领完（`sign_in_conf_list` 无 `status==2`），未做「领到到账」的完整复验**，
下次遇到可领档位时应按上例补验一次。

限制：需要微信 WebView 开启 DevTools 调试（普通用户环境通常不开），故此路径
仅作技术储备，不纳入常规自动领取。

## 判重码说明

`197033706 / 无法领取奖励` **不是**判重码：它对未到账档位和已到账档位复领都
返回，与到账状态无关。绝不能归类为 ALREADY_DONE，否则会出现「报告已领取、
实际未到账」的假阳性（`tests/test_wechat_acs_common.py` 已锁定此行为）。

## 微信票据体系逆向（2026-12-15 补充，回答「票据能否算出来」）

结论：**票据不是非对称加密、也不是单点私钥签名；它由微信客户端注入，再经
「申请接口」用凭据换凭据得到。** 源码依据（`eevee.js` 的 Login 模块）：

- `uin/key/pass_ticket/abtest_cookie/exportkey` 由微信客户端加载活动页时注入 URL，
  前端从 `location` 读取（不是前端算的，也不是后端凭空下发）。
- `exportkey` 是**根票据**：前端 `transformExportKeySession(exportkey)` 调用
  `GET /cgi-bin/gamecenterauthwap/getsessionfromexportkey?exportkey=...`
  （`skipAuth:true`, `fetchType:XHR`）换取 `data.auth_session_id`。
- `refreshAuthSessionId` 把 `n.uin/n.key/n.pass_ticket` 直接赋值进 loginParams，
  再用 exportkey 换到的 `auth_session_id` 替换 exportkey。全程无前端私钥运算。

实测：
- 两次不同时间抓到的票据 **6 个字段逐字节完全相同**（`key`/`pass_ticket`/
  `exportkey` 均未变），说明是长期登录态凭据，非一次性票据。
- HTTP 直接请求 `getsessionfromexportkey` 返回 `errcode=11`；在页面原生通道
  重放同样参数也是 `11`。即：换 session 接口绑定了「页面加载时刻的原生上下文」，
  事后再现会失败——属时效/通道绑定，不是密码学不可解。
- 因此用户设想的「给一个固定根票据就能申请全套凭据」方向**部分成立**：原理上
  exportkey 就是根票据且有专门申请接口；但实操受时效/上下文限制，无法脱离微信
  客户端稳定复现。可稳定复用的仍是「在已打开的微信 WebView 里用原生通道」。

## 抽奖有礼活动（aid=658830，同频道另一活动）

- 与签到有礼（aid=658894）是**同一页面不同活动**：签到 aid=658894/kid=A1Obt...，
  抽奖 aid=658830/kid=`9dkACiwCBY8WW...-v2`。
- 组件 key：lottery=221872、task=221876、post_wall=221875、open_game=221874、
  game_role=221873。
- 抽奖接口 `action_draw_lottery`(221872)，参数
  `{sub_key:"",token:btoa(code),ck:"qq",trace_id:""}`；`code` 来自
  `action_get_lottery_info.user_lottery_info.code`（会随状态更新而变）。
- 实测：用原生通道发 `action_draw_lottery`，服务端返回
  `197033625 领取次数已达到上限`——因账号 `act_surplus_draw_num=0`，说明接口
  与参数正确，**只要账号有抽奖次数即可真实抽奖**。
- 5 个任务（访问游戏圈/浏览3帖/浏览30秒/发2帖）的按钮逻辑仅是 `openUrl(跳转)+
  上报点击`，完成与否由**服务端行为埋点**判定，`action_notice_task_finish`
  上报后 `chance_count` 不变。任务次数**无法靠脚本伪造**，需真实行为。

### 任务完成抓包实测（2026-12-15，用户真人操作 4 项任务）

真人操作「访问/浏览3帖/浏览30秒/发帖」后：`chance_count 0→4`，
`act_surplus_draw_num 0→4`，4 项任务 `is_finished=true`（第 5 项已结束仍 false）。
全量抓包（26 条请求）结论：

- 每次点「去访问/去浏览」会发一条 `comm/datareport`（`Acskey=task`,
  `Componentkey=TaskBox`, `Actionid=40=JUMP_LINK`, `Positionid=1`,
  `ExternInfo={condition_name,task_id}`）——**这只是点击跳转埋点，不是完成信号**。
- 抓包中**没有任何「任务完成」上报请求**：`is_finished`/`chance_count` 的变化
  不来自前端显式接口，而是服务端根据跳转后的真实行为（访问了活动页、浏览了帖子、
  停留时长、发帖成功）自行判定，前端下次 `action_get_task_result` 才读到结果。
- 浏览/发帖发生在跳转后的其它 WebView/页面（帖子页、群首页），完成判定完全在
  服务端。因此**这 4 类任务不能靠重放 HTTP 请求伪造完成**——与最初判断一致。

### 抽奖动作实测（有次数时脚本可真抽到账）

用户真人做完任务拿到 4 次后，用原生通道 `wg.network.request` 调
`action_draw_lottery`（参数见上），连抽 4 次全部 `errcode=0`：
`act_draw_num 0→4`、`act_surplus_draw_num 4→0`、`lottery_status=3`。
每次返回 `source_id` 即所中奖励（本次：复活币礼盒×3、工商协会硬币礼盒×50）。
**结论：抽奖动作本身可脚本化并真实到账；唯一人工前置是「做任务拿次数」。**
（历史落地形态曾为「自动检测次数 + 有次数时脚本抽奖 + 无次数时提醒做任务」；
最终按用户决策改为纯提醒，见下方「最终落地决策」。）

### 落地补验（2026-12-15，产品化时的关键修正）
- **抽奖走普通 HTTP 即可，与领奖不同**：A/B 对照实验——同一个失效 code、同一参数分别走
  普通 HTTP `ctx.http.post_json` 与 CDP 原生 `wg.network.request`，两者返回码完全一致
  （均 `197033621 参数异常`，因次数=0 时 code 已失效）。证明抽奖动作的服务端校验不依赖
  webTransfer 原生签名，只有发货类 `action_send_reward` 才隔离。因此付费活动
  `wechat_circle_lottery.py` 用普通 HTTP 实现，不依赖 WebView 调试。
- **每抽一次必须重拉状态取新 code**：`user_lottery_info.code` 随每次抽奖后状态更新而变，
  活动循环内每次抽完都重新 `getacsactinfo` 拿新 code，直到 `act_surplus_draw_num=0`。
- **所中道具名**从 `source_list`（`source_id -> material_list[].name`）动态映射，无需硬编码。
- **真机自动化做不出任务次数**（三条路实测均失败）：
  ① CDP 驱动 JS 滚动/点击页面 40 秒 → `cltstat/datareport` 埋点数 0，`cur` 不变；
  ② 页面 `visible+focus` 下连续交互 → 仍 0 埋点；
  ③ JS 层 `navigator.sendBeacon` 手动发 `ActionID=40021` → 返回 `true` 但请求未真正发出，
  被微信客户端拦截。根因：`ActionID=40021` 心跳由微信原生层在真实手势时注入
  （抓包 4 条心跳的 `client_timestamp` 间隔 35/54/44 秒，服务端据此算 `cur=32` 浏览时长），
  WebView JS 无手势注入权限。故 5 类任务只能真人完成，脚本不伪造。

## 最终落地决策（2026-12-16）：两个游戏圈活动改为纯提醒

用户拍板：签到有礼、抽奖有礼**都改为纯提醒**，脚本不再执行任何自动任务。
落地形态为**完全静态提醒**——`run()` 只输出固定文案并返回 skip，**不调用任何
网络函数**：不读 `wechat_game_url` 凭证、不查 `getacsactinfo`、不发 `acsactionexec`
动作（不签到、不绑定角色、不领奖、不抽奖），连状态查询都不做。

理由：领奖（`action_send_reward`）走微信原生 webTransfer 通道，普通 HTTP 必被
197033706 拒绝；抽奖虽可脚本到账，但其前置的任务次数由微信原生层手势埋点判定，
脚本做不出（三条真机自动化路径实测碰壁）。关键环节无法可靠脚本化，保留"半自动"
只会产生"脚本在工作"的错觉与假阳性，故全部退化为手动提醒。

- 两个活动文件 `wechat_circle_signin.py` / `wechat_circle_lottery.py` 删去所有协议
  常量与网络调用，仅保留 Activity 元数据（code/tier/name/时间窗/homepage）与固定提醒。
- 测试以「把 acs 网络入口全部替换为抛错」验证零触网，且不提供微信凭证也不报错。
- 该改动经 publish.sh 发布到线上活动包（同 code 覆盖旧包，无需客户端发版）。
