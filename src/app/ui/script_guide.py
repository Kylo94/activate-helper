# ruff: noqa: E501 —— 指南 HTML 为整段模板字符串，长行保留原文便于阅读
"""「活动脚本」页的编写指南弹窗：把 JSON 结构、字段语义与调试流程一次讲清楚。"""

from __future__ import annotations

from collections.abc import Callable

from nicegui import ui

from app.ui.dialogs import root_dialog

_SAMPLE = """{
  "code": "my_daily_claim",
  "name": "我的每日领取",
  "description": "示例：先查活动状态，再领取奖励",
  "engine": "http",
  "time_windows": [
    {"start": "2026-01-01T00:00:00", "end": "2099-12-31T23:59:59", "vars": {}}
  ],
  "required_credentials": [],
  "requests": {
    "query": {
      "url": "https://example.com/api/status",
      "method": "GET",
      "auth": "skey",
      "params": {}
    },
    "claim": {
      "url": "https://example.com/api/claim",
      "method": "POST_FORM",
      "auth": "skey",
      "params": {"token": "{activity_token}"}
    }
  },
  "steps": [
    {
      "kind": "query",
      "label": "查询活动状态",
      "flow_id": "query",
      "extract": {"activity_token": {"path": "data.token", "type": "str"}},
      "detail": "已拿到活动凭证"
    },
    {
      "kind": "branch",
      "label": "活动是否开放",
      "when": [{"var": "activity_token", "op": "exists"}],
      "then": [
        {
          "kind": "op",
          "label": "领取奖励",
          "flow_id": "claim",
          "expect_done": true,
          "done_detail": "奖励已领取",
          "already_detail": "今天已经领过，跳过"
        }
      ],
      "else": [
        {"kind": "skip", "label": "活动未开放", "message": "活动未开放或未登录，跳过"}
      ]
    }
  ]
}"""

_GUIDE_HTML = f"""
<div class="ah-gd-p">一份脚本就是一份 JSON：<b>requests</b> 描述能调用的接口，<b>steps</b> 描述按顺序做什么。
步骤可以把响应里的字段抽成变量，后面的请求和文案再用 <b>{{变量名}}</b> 引用它。</div>

<div class="ah-gd-flow">
  <div class="ah-gd-step"><b>1 · 从副本开始</b><span>左侧选一个最接近的现成脚本，点「另存为副本」，改接口和步骤最省事。</span></div>
  <div class="ah-gd-step"><b>2 · 写请求与步骤</b><span>requests 填 url / method / auth / params，steps 写查询、领取、判断。</span></div>
  <div class="ah-gd-step"><b>3 · 校验 + 调试</b><span>先点「校验」，再选调试账号点「开始调试」，用「下一步」看每步的请求、响应和变量。</span></div>
  <div class="ah-gd-step"><b>4 · 保存并生效</b><span>「保存并生效」后立即注册；回工作台在活动列表里勾选即可运行。</span></div>
</div>

<div class="ah-gd-section">
  <div class="ah-gd-h">顶层字段</div>
  <table class="ah-gd-table">
    <tr><th>字段</th><th>说明</th></tr>
    <tr><td>code</td><td>唯一标识，小写字母 / 数字 / 下划线 / 连字符；文件名与它一致（<code>code.json</code>）。</td></tr>
    <tr><td>name</td><td>工作台卡片与列表显示的名称。</td></tr>
    <tr><td>description</td><td>卡片详情里的活动说明。</td></tr>
    <tr><td>engine</td><td><code>http</code> = 通用 HTTP 请求（推荐）；<code>ide</code> = 腾讯 IDE 网关。</td></tr>
    <tr><td>url</td><td>活动页面地址；IDE 引擎必填，HTTP 引擎仅作展示与参考。</td></tr>
    <tr><td>time_windows</td><td>开放时间窗数组（start / end / vars）；省略表示长期有效，窗口外自动跳过。</td></tr>
    <tr><td>required_credentials</td><td>需要的额外凭证键，如 <code>["bbs_cookie"]</code>；缺任意一个会直接跳过并提示。</td></tr>
    <tr><td>require_role / optional_role</td><td>是否读取道聚城绑定角色；开启后自动提供 role_id、role_name、service_name 等变量。</td></tr>
  </table>
</div>

<div class="ah-gd-section">
  <div class="ah-gd-h">requests：接口定义</div>
  <div class="ah-gd-p">键是请求名（<code>flow_id</code>），值是这次请求怎么发。</div>
  <table class="ah-gd-table">
    <tr><th>字段</th><th>说明</th></tr>
    <tr><td>url</td><td>必填，支持 <code>{{变量}}</code> 占位。</td></tr>
    <tr><td>method</td><td><code>GET</code> / <code>GET_TEXT</code> / <code>POST_FORM</code> / <code>POST_FORM_TEXT</code> / <code>POST_JSON</code>。</td></tr>
    <tr><td>auth</td><td>登录态注入：<code>none</code>（默认）/ <code>skey</code>（QQ 主态）/ <code>qc</code> / <code>djc_sign</code> / <code>xinyue</code> / <code>wpe</code> / <code>start</code> / <code>helper_hmac</code> 等，按活动接口要求选。</td></tr>
    <tr><td>params / headers / body</td><td>查询参数或表单字段 / 请求头 / POST_JSON 请求体；值里都可写 <code>{{变量}}</code>。</td></tr>
    <tr><td>text_mode</td><td>文本响应解析：<code>json</code>（默认）/ <code>jsonp</code> / <code>regex</code> / <code>raw</code>。</td></tr>
    <tr><td>regex</td><td><code>text_mode=regex</code> 时的命名正则：<code>{{"formhash": "formhash=([0-9a-f]+)"}}</code>，取第 1 个分组。</td></tr>
    <tr><td>ok_field / ok_values</td><td>判定成功，如 <code>ok_field="iRet", ok_values=[0]</code>；<code>["__nonempty__"]</code> 表示非空即成功。</td></tr>
    <tr><td>bad_field / bad_values</td><td>先判失败：命中任一值即失败（权限不足、已下架等）；优先级高于 ok_field。</td></tr>
    <tr><td>done_tokens</td><td>配合 <code>expect_done</code>：把「已领取 / 已达上限」等文案识别成跳过而不是失败。</td></tr>
  </table>
</div>

<div class="ah-gd-section">
  <div class="ah-gd-h">steps：步骤（按顺序执行）</div>
  <table class="ah-gd-table">
    <tr><th>kind</th><th>作用</th><th>关键字段</th></tr>
    <tr><td>op</td><td>执行一次请求（默认类型）</td><td>flow_id；expect_done、done_detail、already_detail</td></tr>
    <tr><td>query</td><td>执行请求并抽取变量给后面用</td><td>flow_id、extract、detail</td></tr>
    <tr><td>skip</td><td>命中 when 时成功结束整个活动</td><td>when、message</td></tr>
    <tr><td>set</td><td>写入变量（常量或 <code>{{var}}</code> 模板）</td><td>set</td></tr>
    <tr><td>branch</td><td>条件分支，成立走 then，否则走 else</td><td>when、then、else、detail、else_detail</td></tr>
    <tr><td>repeat</td><td>固定次数循环</td><td>count / count_var、steps、break_detail</td></tr>
    <tr><td>foreach</td><td>遍历列表变量</td><td>list_var、item_var、index_var、steps、empty_detail</td></tr>
  </table>
  <table class="ah-gd-table" style="margin-top:8px">
    <tr><th>通用字段</th><th>说明</th></tr>
    <tr><td>label</td><td>必填，步骤在执行结果里显示的名字。</td></tr>
    <tr><td>when</td><td>条件列表，如 <code>[{{"var": "status", "op": "eq", "value": 1}}]</code>；op 支持 eq/ne/gt/gte/lt/lte/in/exists，多个条件为「且」；不满足则跳过该步。</td></tr>
    <tr><td>extract</td><td><code>{{"变量名": {{"path": "data.ret", "type": "int", "default": 0}}}}</code>；path 支持点号与 [0]，type 支持 str/int/float/bool/list/dict。</td></tr>
    <tr><td>delay / vars / on_error</td><td>完成后等待秒数 / 本步临时常量 / 把特定失败文案转成跳过继续（如已领取）。</td></tr>
  </table>
</div>

<div class="ah-gd-section">
  <div class="ah-gd-h">变量从哪来</div>
  <div class="ah-gd-p">
    内置变量自动可用：<code>uin</code>、<code>skey</code>、<code>openid</code>、<code>access_token</code>、<code>cookies</code>、<code>device_id</code>、<code>qq</code>、<code>qq_plain</code>；
    <code>required_credentials</code> 声明的凭证会以同名变量出现（如论坛脚本里的 <code>{{bbs_cookie}}</code>）；
    query 步骤的 extract 抽到的变量，在后续步骤里直接写 <code>{{变量名}}</code> 或 <code>{{变量名.字段}}</code> 就能用。
  </div>
</div>

<div class="ah-gd-section">
  <div class="ah-gd-h">一个能直接参考的最小示例</div>
  <pre class="ah-gd-code">{_SAMPLE}</pre>
</div>

<div class="ah-gd-section">
  <div class="ah-gd-h">调试与上线</div>
  <div class="ah-gd-p">
    调试使用编辑器里<b>当前内容</b>（未保存也能调试），会真实调用接口并可能领取奖励，建议先用「下一步」逐步确认请求与响应；
    调试通过后点「保存并生效」，再回到工作台勾选该活动即可运行。写坏了可以随时改回，或从左侧选别的脚本。
  </div>
</div>
"""


def open_guide_dialog(on_create: Callable[[], None] | None = None) -> None:
    """打开编写指南弹窗；on_create 非空时提供「新建脚本」入口。"""
    with root_dialog() as dlg:
        with ui.card().classes("ah-card ah-guide-dialog q-pa-lg"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.icon("menu_book", size="22px").classes("text-primary")
                ui.label("怎么写一个活动脚本").classes("ah-title flex-1")
                ui.button(icon="close", on_click=dlg.close).props(
                    "flat dense round size=sm"
                ).tooltip("关闭")
            ui.html(_GUIDE_HTML, sanitize=False).classes("w-full")
            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                if on_create is not None:
                    ui.button(
                        "新建脚本",
                        icon="add",
                        on_click=lambda: (dlg.close(), on_create()),
                    ).classes("ah-btn").props("outline size=sm")
                ui.button("知道了", on_click=dlg.close).classes("ah-btn").props("size=sm")
    dlg.open()
