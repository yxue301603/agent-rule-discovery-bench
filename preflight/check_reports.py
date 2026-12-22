"""Check the offline report pair in Chromium, including narrow screens and local links."""

import argparse
from pathlib import Path
import subprocess
from urllib.parse import unquote, urlsplit
from transfer_review.checks.common import REPO, require, publish, digest
from .reports import report_names
from .choices import DOCUMENT, options


def verify_choices(page, home, area, screenshots):
    file = home / DOCUMENT
    issues = []
    page.on("pageerror", lambda e: issues.append(str(e)))
    page.goto(file.as_uri(), wait_until="load")
    links = page.locator("a").evaluate_all("xs=>xs.map(x=>x.getAttribute('href'))")
    require(all((home / unquote(urlsplit(x).path)).exists() for x in links), "Worksheet links")
    require(
        page.evaluate("JSON.parse(document.getElementById('data').textContent)") == options(),
        "Outdated workload",
    )
    require(
        page.evaluate("Array.from(document.querySelectorAll('select')).every(x=>!x.value)"),
        "Worksheet must have no selected protocol",
    )
    checks = 0
    for plan, n in (("two", 36), ("ten", 180), ("all", 414)):
        for pair in ("ac", "hp", "ah", "ar"):
            for key, value in (
                ("scope", plan),
                ("pair", pair),
                ("interaction", "program"),
                ("feedback", "shown"),
            ):
                page.locator("#" + key).select_option(value)
            require(
                page.locator("#programs").text_content() == str(n)
                and page.locator("#items tr").count() == (2 if plan == "two" else 10),
                "Worksheet items",
            )
            require(
                str(n) in page.locator("#text").input_value()
                and "暂不启动" in page.locator("#text").input_value(),
                "Worksheet consent state",
            )
            for w in (320, 390, 768, 1024, 1440):
                page.set_viewport_size({"width": w, "height": 1020})
                require(
                    page.evaluate("document.documentElement.scrollWidth===window.innerWidth"),
                    f"Overflow in {plan}/{pair}/{w}",
                )
                if screenshots and plan == "two" and pair == "ac" and w in (390, 1440):
                    raster(page, area / f"comparison-{w}", w, 1020)
            checks += 1
    page.locator("#resource").fill("核对输入清空")
    require("核对输入清空" in page.locator("#text").input_value(), "Feedback not displayed")
    page.locator("#select").evaluate("(x)=>x.click()")
    require(page.locator("#text").evaluate("x=>x.selectionEnd===x.value.length"), "Text selection")
    page.locator("#clear").evaluate("(x)=>x.click()")
    require(
        page.locator("#numbers").is_hidden()
        and "核对输入清空" not in page.locator("#text").input_value()
        and not issues,
        "Worksheet reset or browser exception",
    )
    return dict(
        html=digest(file),
        combinations=checks,
        local_links=len(links),
        widths=[320, 390, 768, 1024, 1440],
        no_default=True,
    )


def verify_traces(page, home, area, screenshots):
    from .trace_page import DOCUMENT as page_name, dataset

    file = home / page_name
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(file.as_uri(), wait_until="load")
    links = page.locator("a").evaluate_all("xs=>xs.map(x=>x.getAttribute('href'))")
    require(all((home / unquote(urlsplit(x).path)).exists() for x in links), "Trajectory links")
    wanted = dataset(home)
    require(
        page.evaluate("JSON.parse(document.getElementById('trace').textContent)") == wanted,
        "Trajectory data changed",
    )

    def press(id):
        page.locator("#" + id).evaluate("x=>x.click()")

    press("next")
    require(page.locator("#move").input_value() == "0", "Rewind")
    for step in (151, 171):
        press("next")
        require(page.locator("#move").input_value() == str(step), "Missed a record")
    widths = (320, 390, 700, 710, 711, 768, 1024, 1440)
    for width in widths:
        page.set_viewport_size({"width": width, "height": 1600})
        page.evaluate("plot()")
        for step in (3, 4, 5):
            press("b" + str(step))
            require(
                page.locator("#points tr").count() == step
                and page.locator("#plane circle").count() == step
                and page.locator("#points tr:last-child td:last-child").text_content()
                == f"{wanted['bbob'][step - 1]['y']:.8f}"
                and page.evaluate("document.documentElement.scrollWidth===innerWidth"),
                f"Step or layout problem {width}/{step}",
            )
        if screenshots and width in (390, 1440):
            raster(page, area / f"trace-{width}", width, 2260 if width == 390 else 1610)
    for name, case in wanted["macro"].items():
        page.locator("#run").select_option(name)
        for step in (0, 1, 100, 151, 171, 200):
            best = min([case["start"], *case["observations"][:step]])
            page.locator("#move").evaluate("(x,n)=>{x.value=n;x.dispatchEvent(new Event('input'))}", step)
            require(
                page.evaluate(
                    "v=>document.getElementById('best').textContent.includes(new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2}).format(v))",
                    best,
                ),
                "Displayed value differs",
            )
    require(not errors, "Trajectory page errors")
    return dict(
        html=digest(file),
        widths=widths,
        circuits_and_starts=len(wanted["macro"]),
        bbob_steps=5,
        local_links=len(links),
    )


def raster(page, path, w, h):
    # macOS DarkWake may not provide display frames. Render one page using
    # the browser's screen CSS and rasterize the result without a display.
    page.emulate_media(media="screen")
    sheet = page.pdf(
        width=f"{w}px",
        height=f"{h}px",
        print_background=True,
        page_ranges="1",
        margin=dict(top="0", left="0", right="0", bottom="0"),
    )
    subprocess.run(["pdftoppm", "-png", "-singlefile", "-r", "96", "-", path], input=sheet, check=True)


def verify(home, area, *, screenshots=False):
    from playwright.sync_api import sync_playwright

    area.mkdir(parents=True, exist_ok=True)
    reports = {}
    with sync_playwright() as app:
        browser = app.chromium.launch(
            args=[
                "--disable-gpu",
                "--disable-gpu-compositing",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                "--disable-background-timer-throttling",
            ]
        )
        context = browser.new_context(offline=True)
        page = context.new_page()
        external = []
        page.on(
            "request",
            lambda req: external.append(req.url) if req.url.startswith(("http:", "https:")) else None,
        )
        for i, stem in enumerate(report_names(home)):
            file = home / (stem + ".html")
            page.goto(file.as_uri(), wait_until="load")
            require(
                page.locator("h1").count() == 1 and page.locator(".metric").count() == 4, "Header missing"
            )
            require(
                page.locator("h2").count() == page.locator("nav a").count() == [7, 5][i],
                "Wrong section index",
            )
            require(page.locator(".steps li").count() == [6, 0][i], "Wrong flow")
            require(page.locator("table td:not([data-heading])").count() == 0, "Missing mobile column name")
            ids = page.locator("[id]").evaluate_all("xs=>xs.map(x=>x.id)")
            require(len(ids) == len(set(ids)), "Duplicate HTML id")
            local = []
            for href in page.locator("a").evaluate_all("xs=>xs.map(x=>x.getAttribute('href'))"):
                url = urlsplit(href)
                if url.scheme:
                    require(url.scheme == "https" and url.hostname, "Invalid web link")
                    continue
                if url.path:
                    target = home / unquote(url.path)
                    require(
                        target.exists() and (target.is_dir() or target.stat().st_size > 0),
                        "Missing link: " + href,
                    )
                    local.append(href)
                else:
                    require(unquote(url.fragment) in ids, "Missing section: " + href)
            screens = {}
            for w in (1440, 1024, 768, 661, 660, 390, 320):
                page.set_viewport_size({"width": w, "height": 940})
                page.evaluate("document.fonts.ready")
                widths = page.evaluate("""() => ({
                    viewport:document.documentElement.clientWidth, content:document.documentElement.scrollWidth,
                    hidden:[...document.querySelectorAll('.metrics, .metric, .table-wrap, .steps li, td, main, nav, .topline')]
                      .filter(el=>el.scrollWidth>el.clientWidth+1).map(el=>el.tagName+' '+el.className+' '+el.scrollWidth+' / '+el.clientWidth),
                    boxes:[...document.querySelectorAll('td')].filter(el=>el.getBoundingClientRect().width===0).length,
                    mobile: getComputedStyle(document.querySelector('td:nth-child(2)'), '::before').display
                    })""")
                require(
                    widths["viewport"] == widths["content"]
                    and not widths["hidden"]
                    and not widths["boxes"],
                    f"{stem} at {w}: {widths}",
                )
                if w <= 660:
                    require(widths["mobile"] == "block", "Table not stacked")
                screens[str(w)] = widths["content"]
                if screenshots and w in (1440, 390):
                    raster(page, area / f"report-{i + 1}-{w}", w, 940)
            reports[stem] = dict(
                source=digest(home / (stem + ".md")),
                html=digest(file),
                local_links=len(local),
                widths=screens,
            )
        reports[DOCUMENT] = verify_choices(page, home, area, screenshots)
        reports["traces"] = verify_traces(page, home, area, screenshots)
        browser.close()
        require(not external, "Page made a remote request")
    return reports


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, default=REPO.parent)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--screenshots", action="store_true")
    a = p.parse_args()
    summary = verify(a.home.resolve(), a.out.resolve(), screenshots=a.screenshots)
    publish(summary, a.out / "reports.json")
    for key, rec in summary.items():
        print(key, rec["local_links"], "local links checked", len(rec["widths"]), "widths")
