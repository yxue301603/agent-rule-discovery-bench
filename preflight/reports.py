"""Render local Chinese reports from the Markdown sources, using the repository's project CSS."""

import argparse
from html import escape
from pathlib import Path
import re
import subprocess
from transfer_review.checks.common import REPO, require

REPORTS = ("开始前核对", "复现核查记录")


def report_names(home):
    """Keep the companion page linked by an existing local report pair."""
    index = home / (REPORTS[0] + ".md")
    if index.is_file():
        names = set(re.findall(r"\]\(([\w-]+核查记录)\.html\)", index.read_text()))
        if len(names) == 1:
            return REPORTS[0], names.pop()
    return REPORTS


STYLE = """
:root{--ink:#172842;--sub:#425574;--dim:#536682;--accent:#046b75;--bg:#f3f6fa;--border:#d4dfe9;
font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',system-ui,sans-serif;
line-height:1.78;color:var(--ink);background:var(--bg)}
body{max-width:1160px;padding:24px 40px 66px;margin:0 auto}
.topline{color:var(--sub);font-size:13px;letter-spacing:.04em;padding:0 0 9px}
.topline a{font-weight:550;text-decoration:none}.topline span:first-child{font-weight:700;color:var(--accent)}
h1{font-size:clamp(25px,3.1vw,36px);letter-spacing:.005em;margin:14px 0 16px}
h2{font-size:23px;margin-top:38px;scroll-margin-top:16px}h3{font-size:18px}
main>p{line-height:1.87}main>p:first-of-type{font-size:16px}
strong{font-weight:650}a{color:#066772;text-decoration-thickness:1px;overflow-wrap:anywhere}
a:hover{color:#023345}p a,td a{font-weight:540}blockquote{margin:20px 0;padding:16px 20px;border-radius:0 10px 10px 0;
background:#e3f4f0;border-left:4px solid #0a8177;color:#143e3b}blockquote p:last-child{margin:0}
.metrics{grid-template-columns:repeat(4,minmax(0,1fr));margin:22px 0 20px;box-shadow:0 4px 14px #29416c05}
.metric{padding:16px 19px}.metric-label{font-size:13px;font-weight:600}.metric-note{font-size:12px;color:var(--sub);line-height:1.58}
.metric-value{font-size:29px;font-variant-numeric:tabular-nums}.metric:last-child{border-right:0}
nav.toc{margin:22px 0 30px;padding:12px 17px;display:flex;gap:7px 16px;align-items:center;flex-wrap:wrap}
nav a{font-size:13px;text-decoration:none;font-weight:550}nav a span{color:var(--dim);margin-right:4px}
.steps{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:18px 0;padding:0;list-style:none;counter-reset:r}
.steps li{display:block;background:white;border:1px solid var(--border);border-radius:9px;counter-increment:r;margin:0;
padding:14px 17px;line-height:1.75;font-size:14px}
.steps li:before{content:counter(r,decimal-leading-zero);color:var(--accent);font-size:14px;font-weight:700;margin-right:8px}
.steps li strong{color:var(--accent);font-size:15px}
.steps li:nth-child(3),.steps li:nth-child(4){background:#edf8f5;border-color:#bfded7}
.table-wrap{border-radius:9px}table{font-size:14px;font-variant-numeric:tabular-nums;line-height:1.74;table-layout:auto}
th{background:#e5ecf4;color:#243957;white-space:normal}td,th{padding:12px 15px}
td:first-child{font-weight:550;min-width:128px;line-height:1.65}
td{overflow-wrap:anywhere}tr:nth-child(even){background:#f8fbfd}
td a{text-decoration-thickness:.7px;white-space:normal}code{font-size:.88em}
.foot{border-top:1px solid var(--border);padding-top:18px;display:flex;justify-content:space-between;color:var(--dim);
font-size:13px;gap:12px;align-items:center}.foot a{white-space:nowrap}
@media screen and (max-width:860px){
 body{padding:20px 21px 48px}.steps{grid-template-columns:repeat(2,minmax(0,1fr))}
 .metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.metric:nth-child(2n){border-right:0}
 .metric:nth-child(-n+2){border-bottom:1px solid var(--border)}
 h2{font-size:20px}
}
@media screen and (max-width:660px){
 .topline{font-size:11px;letter-spacing:0;gap:4px}body{padding:14px 15px 38px}
 .metric,.metric:nth-child(3){padding:12px}.metric:nth-child(n+3){border-bottom:none}
 .metric-value{font-size:24px}.metric-note{font-size:12px}
 .steps{grid-template-columns:1fr}.steps li{padding:12px 15px}
 .table-wrap{overflow:visible;background:transparent;border:none}
 thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
 table,tbody,tr,td{display:block;width:100%;min-width:0}tbody tr,
 tbody tr:nth-child(even),tbody tr:hover{background:white;border:1px solid var(--border);border-radius:9px;
 margin:0 0 12px;overflow:hidden}
 td{padding:10px 14px;border-top:1px solid #e6edf3;text-align:left!important}
 td:before{content:attr(data-heading);display:block;font-size:12px;color:var(--dim);font-weight:600;margin-bottom:3px}
 td:first-child{border:0;background:#e9f0f5;color:#143f54;font-size:16px;min-width:0}td:first-child:before{display:none}
 h2{margin:32px 0 12px}h3{font-size:17px}.download{padding:4px 7px}
 nav.toc{display:grid;grid-template-columns:1fr;gap:5px 9px}
 blockquote{padding:12px 14px}.foot{font-size:12px}
}
@media print{
 body{padding:0;background:white}h1{font-size:22pt}h2{font-size:15pt}h3{font-size:13pt}
 .foot,.topline{display:none}.steps{grid-template-columns:repeat(2,minmax(0,1fr))}
 .steps li{break-inside:avoid}table,td,th{font-size:10pt;padding:6px}td:first-child{min-width:85px}
 a{text-decoration:none;color:inherit}.table-wrap{overflow:visible}tr{break-inside:avoid}thead{display:table-header-group}
}
"""


def cards(m):
    trs = re.findall(r"<tr>(.*?)</tr>", m[1], re.S)[1:]
    data = [re.findall(r"<td[^>]*>(.*?)</td>", x, re.S) for x in trs]
    require(len(data) == 4 and all(len(x) == 3 for x in data), "Expected four metric rows")
    return (
        '<div class="metrics">'
        + "".join(
            '<section class="metric"><div class="metric-label">'
            + a
            + '</div><div class="metric-value">'
            + b
            + '</div><div class="metric-note">'
            + c
            + "</div></section>"
            for a, b, c in data
        )
        + "</div>"
    )


def table(m):
    block = m[0]
    heads = [re.sub(r"<[^>]+>", "", s) for s in re.findall(r"<th(?: [^>]*)?>(.*?)</th>", block, re.S)]
    require(heads, "Empty table")

    def row(match):
        seq = iter(heads)

        def cell(q):
            title = escape(next(seq), quote=True)
            return f'<td data-heading="{title}"' + q[1] + ">"

        return re.sub(r"<td([^>]*)>", cell, match[0])

    block = re.sub(r"<tr>.*?</tr>", row, block, flags=re.S)
    return '<div class="table-wrap">' + block + "</div>"


def render(home, base):
    style = re.search(r"<style>(.*?)</style>", (REPO / "transfer_review/protocol.html").read_text(), re.S)[
        1
    ]
    source = (home / (base + ".md")).read_text()
    title = source.splitlines()[0].removeprefix("# ")
    fragment = subprocess.run(
        ["pandoc", "-f", "gfm", "-t", "html5", "--wrap=none"],
        input=source,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    fragment = re.sub(r"<!-- report:metrics -->\s*(<table>.*?</table>)", cards, fragment, flags=re.S)
    fragment = re.sub(r"<!-- report:flow -->\s*<ol[^>]*>", '<ol class="steps">', fragment)
    if base == REPORTS[0]:
        require('<ol class="steps">' in fragment, "Missing flow")
    fragment = re.sub(r"<table>.*?</table>", table, fragment, flags=re.S)
    links = []

    def section(m):
        i = len(links) + 1
        label = re.sub(r"^\d+\.\s*", "", m[1])
        links.append(f'<a href="#part-{i}"><span>{i:02}</span>{label}</a>')
        return f'<h2 id="part-{i}">{m[1]}</h2>'

    fragment = re.sub(r"<h2[^>]*>(.*?)</h2>", section, fragment)
    toc = '<nav class="toc" aria-label="章节导航">' + "".join(links) + "</nav>"
    fragment = fragment.replace('<h2 id="part-1">', toc + '<h2 id="part-1">')
    require(len(links) >= 4 and '<div class="metrics">' in fragment, "Render failure")
    primary, companion = report_names(home)
    alt = companion if base == primary else primary
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>
<style>{style}{STYLE}</style></head><body id="start">
<header class="topline"><span>黑盒规律发现研究　/　测前核对</span>
<a href="{alt}.html">{alt}</a><a class="download" download href="{base}.md">下载原文</a></header>
<main>{fragment}</main>
<div class="foot"><span>仅供测前确认 · 本页不发起网络请求或运行实验</span><a href="#start">回到顶部 ↑</a></div>
</body></html>"""
    (home / (base + ".html")).write_text(html, encoding="utf8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    a = p.parse_args()
    for report in report_names(a.home):
        render(a.home, report)
        print("Rendered", report)
