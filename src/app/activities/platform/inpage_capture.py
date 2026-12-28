"""客户端内置抓包采集器：生成可粘贴到活动页控制台的 HAR 录制脚本。

不依赖浏览器内核或外部抓包工具：用户打开活动页 → F12 控制台粘贴脚本 →
正常操作一遍「查询 + 领取」 → 执行 ``__dnfDumpHar()``（结果自动复制到剪贴板
并打印到控制台）→ 粘回活动生成向导即可走既有的识别 / 只读试跑 / 保存流程。
"""

from __future__ import annotations

import json

CAPTURE_JS = r"""(() => {
  if (window.__DNF_CAPTURE_INSTALLED__) {
    console.log('[dnf-helper] 内置采集器已在运行，直接操作活动页即可。');
    return;
  }
  window.__DNF_CAPTURE_INSTALLED__ = true;
  const entries = [];
  const noise = /\.(png|jpe?g|gif|svg|css|woff2?|ttf|ico|mp4|webp)(\?|$)/i;

  function normalizeHeaders(raw) {
    if (!raw) return {};
    if (typeof raw.entries === 'function') {
      const out = {};
      for (const [k, v] of raw.entries()) out[k] = v;
      return out;
    }
    return raw;
  }

  function push(method, url, headers, body, status, respText, mime) {
    try {
      if (!url || !/^https?:/i.test(url) || noise.test(url)) return;
      const u = new URL(url, location.href);
      const qs = Array.from(u.searchParams.entries()).map(([name, value]) => ({ name, value }));
      const hdrs = Object.entries(normalizeHeaders(headers)).map(([name, value]) => ({
        name, value: String(value)
      }));
      entries.push({
        startedDateTime: new Date().toISOString(),
        _resourceType: 'xhr',
        request: {
          method: String(method || 'GET').toUpperCase(),
          url: u.href,
          queryString: qs,
          headers: hdrs,
          postData: body ? { text: String(body) } : undefined
        },
        response: {
          status: status || 200,
          content: { text: respText || '', mimeType: mime || 'text/plain' }
        }
      });
    } catch (e) {}
  }

  const origFetch = window.fetch;
  if (origFetch) {
    window.fetch = async function (input, init) {
      const url = typeof input === 'string' ? input : (input && input.url) || '';
      const method = (init && init.method) || (input && input.method) || 'GET';
      const headers = Object.assign({}, normalizeHeaders(input && input.headers),
        normalizeHeaders(init && init.headers));
      const body = init && init.body ? String(init.body) : '';
      const resp = await origFetch.apply(this, arguments);
      let text = '';
      try { text = await resp.clone().text(); } catch (e) {}
      push(method, url, headers, body, resp.status, text,
        (resp.headers && resp.headers.get('content-type')) || 'text/plain');
      return resp;
    };
  }

  const OrigXHR = window.XMLHttpRequest;
  if (OrigXHR) {
    function PatchedXHR() {
      const xhr = new OrigXHR();
      let _method = 'GET', _url = '', _body = '', _headers = {};
      const origOpen = xhr.open.bind(xhr);
      xhr.open = function (m, u) { _method = m; _url = u; return origOpen.apply(xhr, arguments); };
      const origSet = xhr.setRequestHeader.bind(xhr);
      xhr.setRequestHeader = function (k, v) {
        _headers[k] = v;
        return origSet.apply(xhr, arguments);
      };
      const origSend = xhr.send.bind(xhr);
      xhr.send = function (b) {
        _body = b ? String(b) : '';
        return origSend.apply(xhr, arguments);
      };
      xhr.addEventListener('loadend', function () {
        push(_method, _url, _headers, _body, xhr.status, xhr.responseText || '',
          xhr.getResponseHeader('content-type') || 'text/plain');
      });
      return xhr;
    }
    PatchedXHR.prototype = OrigXHR.prototype;
    window.XMLHttpRequest = PatchedXHR;
  }

  window.__dnfHar = function () {
    const allEntries = [{
      startedDateTime: new Date().toISOString(),
      _resourceType: 'document',
      request: { method: 'GET', url: location.href, queryString: [], headers: [] },
      response: { status: 200, content: { text: '', mimeType: 'text/html' } }
    }].concat(entries);
    return JSON.stringify({
      log: {
        version: '1.2',
        creator: { name: 'dnf-helper-inpage', version: '1.0' },
        entries: allEntries
      }
    });
  };
  window.__dnfDumpHar = function () {
    const text = window.__dnfHar();
    console.log('__DNF_HAR_BEGIN__\n' + text + '\n__DNF_HAR_END__');
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).catch(() => {});
    }
    return text;
  };
  console.log('[dnf-helper] 内置采集器已启动。操作活动页后执行 ' +
    '__dnfDumpHar() 导出 HAR（自动复制到剪贴板）。');
})();"""

HAR_BEGIN = "__DNF_HAR_BEGIN__"
HAR_END = "__DNF_HAR_END__"

CAPTURE_GUIDE = (
    "1. 用浏览器打开目标活动页，按 F12 打开开发者工具「控制台」；\n"
    "2. 复制下方采集脚本并粘贴执行，看到「内置采集器已启动」提示；\n"
    "3. 在页面上完整操作一遍「查询 + 领取」；\n"
    "4. 在控制台执行 __dnfDumpHar()，HAR 会自动复制到剪贴板；\n"
    "5. 把 HAR 粘贴到下方输入框，点「导入采集结果」即可进入勾选/生成流程"
    "（也可直接导入 .har 文件）。"
)


def build_capture_js() -> str:
    """返回内置采集器 JS 脚本。"""
    return CAPTURE_JS


def extract_har_text(raw: str) -> str:
    """从控制台粘贴内容中提取 HAR JSON（兼容带标记或直接贴 JSON）。"""
    text = (raw or "").strip()
    if HAR_BEGIN in text and HAR_END in text:
        text = text.split(HAR_BEGIN, 1)[1].split(HAR_END, 1)[0].strip()
    return text


def build_empty_har() -> str:
    """返回最小合法 HAR 模板（供离线测试/占位）。"""
    return json.dumps(
        {
            "log": {
                "version": "1.2",
                "creator": {"name": "dnf-helper", "version": "1.0"},
                "entries": [],
            }
        },
        ensure_ascii=False,
    )
