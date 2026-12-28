"""内置控制台抓包采集器测试：JS 实际执行 + HAR 导入链路。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from app.activities.platform import har as har_mod
from app.activities.platform import inpage_capture

_NODE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const js = fs.readFileSync(0, 'utf8');

const logs = [];
const sandbox = {
  URL, Date, JSON, Object, Array, String, Promise,
  console: { log: (...args) => logs.push(args.join(' ')) },
  navigator: { clipboard: { writeText: async () => {} } },
  location: { href: 'https://dzhu.qq.com/act/index.html?a=1' },
};
sandbox.window = sandbox;
sandbox.fetch = async (input, init) => ({
  status: 200,
  headers: { get: () => 'application/json' },
  clone: () => ({ text: async () => '{"ret":0,"data":{"left":1}}' }),
});

function OrigXHR() {
  this.listeners = {};
  this.status = 200;
  this.responseText = '{"ret":0,"msg":"ok"}';
}
OrigXHR.prototype.open = function () {};
OrigXHR.prototype.setRequestHeader = function () {};
OrigXHR.prototype.send = function () {
  if (this.listeners.loadend) this.listeners.loadend();
};
OrigXHR.prototype.addEventListener = function (name, fn) { this.listeners[name] = fn; };
OrigXHR.prototype.getResponseHeader = function () { return 'application/json'; };
sandbox.XMLHttpRequest = OrigXHR;

vm.createContext(sandbox);
vm.runInContext(js, sandbox);

(async () => {
  await sandbox.fetch('https://dzhu.qq.com/act/act?r=treasure/getInfo',
    { headers: { 'X-Token': 'abc' } });
  const xhr = new sandbox.XMLHttpRequest();
  xhr.open('POST', 'https://dzhu.qq.com/act/act?r=treasure/lottery');
  xhr.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded');
  xhr.send('area=1&type=2');
  const text = sandbox.__dnfDumpHar();
  process.stdout.write(JSON.stringify({ text, logs }));
})();
"""


def test_capture_js_records_fetch_and_xhr_into_importable_har() -> None:
    if shutil.which("node") is None:
        return
    proc = subprocess.run(
        ["node", "-e", _NODE_HARNESS],
        input=inpage_capture.build_capture_js(),
        text=True,
        capture_output=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert any("内置采集器已启动" in line for line in payload["logs"])
    assert inpage_capture.HAR_BEGIN in "\n".join(payload["logs"])
    assert inpage_capture.HAR_END in "\n".join(payload["logs"])

    raw = inpage_capture.extract_har_text(
        "控制台输出\n" + "\n".join(payload["logs"]) + "\n结尾"
    )
    imported = har_mod.parse_har(raw)
    assert imported.page_url == "https://dzhu.qq.com/act/index.html?a=1"
    assert imported.total == 3  # document + fetch + xhr
    assert len(imported.calls) == 2
    urls = [call.url for call in imported.calls]
    assert "https://dzhu.qq.com/act/act" in urls
    assert any(
        call.method == "POST_FORM"
        and call.params == {"area": "1", "type": "2"}
        for call in imported.calls
    )
    assert any(
        call.headers.get("X-Token") == "abc" for call in imported.calls
    )


def test_extract_har_text_accepts_marked_and_plain_json() -> None:
    template = inpage_capture.build_empty_har()
    marked = (
        f"[dnf-helper] 导出\n{inpage_capture.HAR_BEGIN}\n"
        f"{template}\n{inpage_capture.HAR_END}\n"
    )
    assert inpage_capture.extract_har_text(marked) == template
    assert inpage_capture.extract_har_text(f"  {template}  ") == template
    assert inpage_capture.extract_har_text("   ") == ""
    assert json.loads(inpage_capture.build_empty_har())["log"]["entries"] == []


def test_wizard_dialog_wires_inpage_capture() -> None:
    src = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "app"
        / "ui"
        / "activity_wizard_dialog.py"
    ).read_text(encoding="utf-8")
    assert "inpage_capture.build_capture_js()" in src
    assert "inpage_capture.extract_har_text(text)" in src
    assert "inpage_capture.CAPTURE_GUIDE" in src
    assert "复制控制台采集脚本" in src
