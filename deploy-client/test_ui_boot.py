"""界面启动时序与分类筛选兜底的静态回归测试（不启动浏览器、不导入 pywebview）。

背景：pywebview 在页面加载完成后才注入 window.pywebview 并派发 pywebviewready 事件，
页面内联脚本执行时 window.pywebview 并不存在。若启动代码直接使用 pywebview，会抛
ReferenceError 让 Store.init / Hub.init 等全部初始化静默中断，表现为：授权登录后能同步到
21 个内置精选，但分类下拉是空的、列表被筛成 0 项（「共 0 个 Docker 项目（内置 21 个）」）。
"""

import re
import unittest
from pathlib import Path

SOURCE = (Path(__file__).with_name("deploy_client.py")).read_text(encoding="utf-8")
_html = SOURCE[SOURCE.index('HTML = r"""') + len('HTML = r"""'):]
HTML = _html[:_html.index('"""')]
JS = re.search(r"<script>(.*?)</script>", HTML, re.S).group(1)


class UiBootTests(unittest.TestCase):
    def test_startup_waits_for_pywebview_bridge(self):
        self.assertIn("window.addEventListener('pywebviewready'", JS)
        self.assertIn("const apiReady = new Promise(", JS)
        self.assertIn("apiReady.then(() => {", JS)
        # 旧的启动写法（页面一解析就调用 pywebview）必须已移除
        self.assertNotIn("(async () => {\n  $('deployCode').value = await pywebview.api.default_code();", JS)

    def test_api_call_waits_for_bridge(self):
        block = JS[JS.index("function apiCall("):JS.index("async function pollLogs()")]
        self.assertIn(".then(() => apiReady)", block)

    def test_startup_modules_isolated_and_all_started(self):
        tail = JS[JS.index("apiReady.then(() => {"):]
        for call in ("Store.init()", "Hub.init()", "GhToken.init()", "GhOauth.refresh()",
                     "Accel.probe(false)", "AiPanel.init()", "setInterval(pollLogs"):
            self.assertIn(call, tail)
        self.assertIn("pywebview.api.default_code()", tail)
        self.assertIn("boot(", tail)

    def test_global_errors_surface(self):
        self.assertIn("window.__uiErrors", JS)
        self.assertIn("function uiError(", JS)
        self.assertIn("unhandledrejection", JS)

    def test_store_category_self_heal(self):
        self.assertIn("if (!sel.options.length) this.setCategoryOptions(CATEGORIES);", JS)
        self.assertIn("const cat = sel.value || '全部';", JS)
        self.assertIn("if (list.length) sel.value = list[0];", JS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
