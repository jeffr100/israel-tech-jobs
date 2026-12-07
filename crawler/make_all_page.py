#!/usr/bin/env python3
"""Write all/index.html (the "All jobs in Israel" page) from index.html.

Both pages share one source: this copies index.html, points it at data/site-all.json and the shared
files one folder up, and swaps the headline and descriptions. Run after editing index.html; the
publish workflow also runs it, so the live pages always match.
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
s = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()

def swap(a, b):
    global s
    if a not in s:
        raise SystemExit(f"make_all_page: can't find {a[:60]!r} in index.html")
    s = s.replace(a, b)

def sync_share_tags(html):
    """Link previews (Slack, WhatsApp …) show the page's own title and description."""
    import re as _re
    t = _re.search(r"<title>(.*?)</title>", html, _re.S)
    d = _re.search(r'<meta name="description" content="(.*?)">', html)
    if t:
        html = _re.sub(r'<meta property="og:title" content=".*?">', lambda m: f'<meta property="og:title" content="{t.group(1)}">', html)
    if d:
        html = _re.sub(r'<meta property="og:description" content=".*?">', lambda m: f'<meta property="og:description" content="{d.group(1)}">', html)
    return html


swap('<script src="site.config.js"></script>',
     '<script src="../site.config.js"></script>\n<script>window.PAGE={all:true,data:"../data/site-all.json"}</script>')
swap('href="data/feed.xml"', 'href="../data/feed.xml"')
swap('<link rel="preload" href="data/site.json" as="fetch"', '<link rel="preload" href="../data/site-all.json" as="fetch"')
swap('<a class="brand" href="./">', '<a class="brand" href="../">')
swap('<a class="nav" href="all/" id="otherpage">All jobs in Israel</a>', '<a class="nav" href="../" id="otherpage">Tech jobs only</a>')
start = s.index("<title>"); end = s.index("</title>") + len("</title>")
s = s[:start] + "<title>All jobs in Israel — openings from company career pages</title>" + s[end:]
start = s.index('<meta name="description"'); end = s.index(">", start) + 1
s = s[:start] + '<meta name="description" content="Every job in Israel we can read straight from company career pages: technology, sales, finance, healthcare, operations, retail and more, checked every day.">' + s[end:]
start = s.index('<h1 id="headline">'); end = s.index("</h1>", start) + len("</h1>")
s = s[:start] + '<h1 id="headline">All jobs in Israel</h1>' + s[end:]
start = s.index('<p class="lede">'); end = s.index("</p>", start) + len("</p>")
s = s[:start] + ('<p class="lede">Every opening in Israel we can read straight from company career pages, technology '
                 'and everything else: sales, finance, healthcare, operations, retail and more. Checked every morning.</p>') + s[end:]
os.makedirs(os.path.join(ROOT, "all"), exist_ok=True)
open(os.path.join(ROOT, "all", "index.html"), "w", encoding="utf-8").write(sync_share_tags(s))
print("wrote all/index.html")
