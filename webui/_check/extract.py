#!/usr/bin/env python3
"""从 app.py 抽出 HTML/JS，供 node --check 做语法校验。"""
import re, sys, os
src = open(sys.argv[1] if len(sys.argv) > 1 else "app.py", encoding="utf-8").read()
m = re.search(r'HTML = r"""(.*?)"""', src, re.S)
if not m:
    print("FAIL: 没找到 HTML 常量"); sys.exit(1)
html = m.group(1)
out = os.path.dirname(os.path.abspath(__file__))
open(os.path.join(out, "mh.html"), "w", encoding="utf-8").write(html)
i = html.rfind("<script>"); j = html.rfind("</script>")
open(os.path.join(out, "mh.js"), "w", encoding="utf-8").write(html[i+8:j])
print(f"OK html={len(html)} js={len(html[i+8:j])}")
