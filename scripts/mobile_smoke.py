#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["playwright==1.62.0"]
# ///
"""Capture and check the byElie header and carousel at mobile viewports."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from itertools import combinations, product
from pathlib import Path

try:
    from playwright.sync_api import Browser, Error, Route, sync_playwright
except ModuleNotFoundError as exc:
    sys.exit(f"Missing browser tooling ({exc}). Run with uv run scripts/mobile_smoke.py.")

ROOT = Path(__file__).resolve().parents[1]
ALL_PAGES = (
    "index.html", "plans.html", "prints.html", "gallery.html", "cad-design.html",
    "web-design.html",
)
DEFAULT_PAGES = ("index.html", "cad-design.html", "web-design.html")
DEFAULT_WIDTHS = ("375x812", "390x844")

LAYOUT_PROBE = r"""() => {
    const box = (element) => element.getBoundingClientRect().toJSON();
    const visible = (element) => element?.checkVisibility({opacityProperty: true,
        visibilityProperty: true}) && box(element).width > 0 && box(element).height > 0;
    const header = document.querySelector("header.topbar");
    const carousel = document.querySelector("section.carousel");
    const wrap = carousel?.querySelector("[data-offers-wrap]");
    const activeCards = [...(wrap?.querySelectorAll("[data-offer-item].is-active") ?? [])];
    const items = wrap?.querySelectorAll("[data-offer-item]") ?? [];
    const pagination = carousel?.querySelector("[data-offers-dots]");
    const dots = [...(pagination?.querySelectorAll(".carousel-dot") ?? [])];
    const card = activeCards[0];
    const brand = header?.querySelector(".brand");
    const nav = header?.querySelector("nav.version-switch");
    const navToggle = header?.querySelector("[data-nav-toggle]");
    const themeToggle = header?.querySelector("[data-theme-toggle]");
    const sections = [...document.querySelectorAll("main > section")].filter(visible);
    const carouselIndex = sections.indexOf(carousel);
    const neighbors = carouselIndex < 0 ? [] :
        [sections[carouselIndex - 1], sections[carouselIndex + 1]].filter(Boolean);

    return {
        layoutWidth: document.documentElement.clientWidth,
        scrollWidth: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth),
        theme: document.documentElement.dataset.theme,
        header: visible(header) ? box(header) : null,
        headerChildren: [...(header?.children ?? [])].filter(visible).map(box),
        brandVisible: Boolean(visible(brand)),
        brandClipped: brand?.scrollWidth > brand?.clientWidth + 1,
        navVisible: Boolean(visible(nav) || visible(navToggle)),
        themeToggleVisible: Boolean(visible(themeToggle)),
        firstSection: sections.length ? box(sections[0]) : null,
        carousel: visible(carousel) ? box(carousel) : null,
        carouselNeighbors: neighbors.map(box),
        wrap: visible(wrap) ? box(wrap) : null,
        enhanced: Boolean(wrap?.classList.contains("is-enhanced")),
        activeCard: activeCards.length === 1 && visible(card) ? box(card) : null,
        cardHeight: card ? [card.clientHeight, card.scrollHeight] : null,
        itemCount: items.length,
        pagination: visible(pagination) ? box(pagination) : null,
        dots: dots.filter(visible).map(box),
        activeDotIndexes: dots.flatMap((dot, index) => dot.classList.contains("is-active")
            ? [index] : []),
        activeCardIndex: [...items].indexOf(card),
    };
}"""


class QuietHandler(SimpleHTTPRequestHandler):
    """Serve the local site without access logs on stdout."""

    def log_message(self, format: str, *args: object) -> None:
        pass


@contextmanager
def serve_site() -> Iterator[str]:
    """Serve the checkout on an ephemeral loopback port for one run."""
    handler = partial(QuietHandler, directory=str(ROOT))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def layout_issues(metrics: dict, width: int, theme: str) -> tuple[list[str], list[str]]:
    """Detect mobile layout regressions and report the existing card-height warning."""
    failures = []
    warnings = []
    tolerance = 1.5

    def inside(inner: dict, outer: dict, edges: tuple[str, str]) -> bool:
        start, end = edges
        return inner[start] >= outer[start] - tolerance and inner[end] <= outer[end] + tolerance

    def overlap(first: dict, second: dict) -> bool:
        return (
            min(first["right"], second["right"]) - max(first["left"], second["left"]) > tolerance
            and min(first["bottom"], second["bottom"]) - max(first["top"], second["top"]) > tolerance
        )

    header, carousel = metrics["header"], metrics["carousel"]
    wrap, card, pagination = metrics["wrap"], metrics["activeCard"], metrics["pagination"]
    viewport = {"left": 0, "right": width}

    if metrics["layoutWidth"] != width:
        failures.append(f"expected a {width}px layout viewport, got {metrics['layoutWidth']}px")
    if metrics["scrollWidth"] > width + 1:
        failures.append(f"horizontal page overflow: {metrics['scrollWidth']}px at {width}px")
    if metrics["theme"] != theme:
        failures.append(f"expected {theme} theme, got {metrics['theme']!r}")

    for label, bounds in (("header", header), ("carousel", carousel),
                          ("carousel wrapper", wrap), ("carousel pagination", pagination)):
        if not bounds:
            failures.append(f"{label} is missing or hidden")
        elif not inside(bounds, viewport, ("left", "right")):
            failures.append(f"{label} extends beyond the viewport")

    if not all(metrics[key] for key in ("brandVisible", "navVisible", "themeToggleVisible")):
        failures.append("header brand, navigation, or theme toggle is missing or hidden")
    if metrics["brandClipped"]:
        failures.append("header brand or version text is clipped")
    if header and any(
        not inside(child, header, ("left", "right")) or not inside(child, header, ("top", "bottom"))
        for child in metrics["headerChildren"]
    ):
        failures.append("a header child extends beyond the header")
    if any(overlap(a, b) for a, b in combinations(metrics["headerChildren"], 2)):
        failures.append("header children overlap")
    if header and metrics["firstSection"] and overlap(header, metrics["firstSection"]):
        failures.append("header overlaps the first main section")

    if carousel and any(overlap(carousel, section) for section in metrics["carouselNeighbors"]):
        failures.append("carousel overlaps an adjacent main section")
    if carousel and header and overlap(carousel, header):
        failures.append("carousel overlaps the header")
    if not metrics["enhanced"] or not card:
        failures.append("carousel must initialize with exactly one visible active card")
    if wrap and card and (
        not inside(card, wrap, ("left", "right")) or not inside(card, wrap, ("top", "bottom"))
    ):
        failures.append("active carousel card extends beyond its wrapper")
    if metrics["cardHeight"]:
        available, content = metrics["cardHeight"]
        if content > available + 2:
            warnings.append(f"active carousel card content overflows ({content}px in {available}px)")
    dots = metrics["dots"]
    if not dots or len(dots) != metrics["itemCount"]:
        failures.append("expected one visible carousel dot per card")
    if metrics["activeDotIndexes"] != [metrics["activeCardIndex"]]:
        failures.append("the active carousel dot does not match the active card")
    if pagination and any(not inside(dot, pagination, ("left", "right")) for dot in dots):
        failures.append("carousel dots extend beyond their pagination row")
    if wrap and pagination and overlap(wrap, pagination):
        failures.append("carousel pagination overlaps the card wrapper")

    return failures, warnings


def capture(browser: Browser, origin: str, page_name: str, viewport: tuple[int, int],
            theme: str, output: Path, args: argparse.Namespace) -> dict:
    """Render one isolated page, evaluate its layout, and save both screenshot views."""
    width, height = viewport
    prefix = output / f"{Path(page_name).stem}-{width}x{height}-{theme}"
    blocked: set[str] = set()
    runtime_errors: list[str] = []
    context = browser.new_context(
        viewport={"width": width, "height": height},
        device_scale_factor=args.dpr, is_mobile=True, has_touch=True,
        color_scheme=theme, reduced_motion="reduce", service_workers="block",
    )

    def route_request(route: Route) -> None:
        request = route.request
        if request.url.startswith(f"{origin}/"):
            route.continue_()
        else:
            blocked.add(request.url)
            if request.resource_type == "stylesheet":
                route.fulfill(status=200, content_type="text/css", body="")
            else:
                route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*"})

    try:
        context.set_default_timeout(args.timeout * 1000)
        context.route("**/*", route_request)
        context.route_web_socket("**/*", lambda ws: ws.close())
        context.add_init_script(f"localStorage.setItem('byelie-theme', {json.dumps(theme)})")
        page = context.new_page()
        page.on("pageerror", lambda error: runtime_errors.append(f"page error: {error}"))
        page.on("console", lambda msg: runtime_errors.append(f"console.{msg.type}: {msg.text}")
                if msg.type in ("error", "assert") else None)
        page.on("requestfailed", lambda req: runtime_errors.append(f"{req.failure}: {req.url}")
                if req.url.startswith(f"{origin}/") and req.failure != "net::ERR_ABORTED" else None)
        page.on("response", lambda resp: runtime_errors.append(f"HTTP {resp.status}: {resp.url}")
                if resp.url.startswith(f"{origin}/") and resp.status >= 400 else None)
        page.goto(f"{origin}/{page_name}", wait_until="load")
        page.wait_for_function("document.fonts.status === 'loaded'")
        # Measure the settled layout, including the carousel's first ResizeObserver update.
        page.add_style_tag(content="*, *::before, *::after { transition: none !important; }")
        page.wait_for_function(
            "() => new Promise(resolve => requestAnimationFrame("
            "() => requestAnimationFrame(() => resolve(true))))"
        )
        metrics = page.evaluate(LAYOUT_PROBE)
        failures, warnings = layout_issues(metrics, width, theme)
        screenshot = prefix.with_suffix(".png")
        page.screenshot(path=screenshot, animations="disabled", full_page=args.full_page)
        screenshots = [str(screenshot)]
        if metrics["carousel"]:
            carousel_shot = prefix.with_name(f"{prefix.name}-carousel.png")
            page.locator("section.carousel").first.screenshot(path=carousel_shot, animations="disabled")
            screenshots.append(str(carousel_shot))
    finally:
        context.close()

    failures.extend(dict.fromkeys(runtime_errors))
    if args.strict_card_height:
        failures.extend(warnings)
        warnings = []
    return {
        "page": page_name, "viewport": f"{width}x{height}", "theme": theme,
        "status": "FAIL" if failures else "PASS", "screenshots": screenshots,
        "blocked_external": sorted(blocked), "failures": failures, "warnings": warnings,
    }


def parse_args() -> argparse.Namespace:
    """Validate CLI input before starting the server or browser."""
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--pages", nargs="+", help="site HTML files, space- or comma-separated")
    selection.add_argument("--all-pages", action="store_true", help="check all six site pages")
    parser.add_argument("--widths", nargs="+", default=DEFAULT_WIDTHS, metavar="WIDTHxHEIGHT",
                        help="mobile viewports, space- or comma-separated (375x812 390x844)")
    parser.add_argument("--theme", choices=("light", "dark", "both"), default="light")
    parser.add_argument("--output-dir", type=Path, help="PNG directory (default: fresh temp directory)")
    parser.add_argument("--browser", help="Chrome/Chromium executable (default: Playwright Chromium)")
    parser.add_argument("--dpr", type=float, default=2.0, help="device scale factor (default: 2)")
    parser.add_argument("--full-page", action="store_true", help="capture the full page before the carousel")
    parser.add_argument("--strict-card-height", action="store_true", help="fail on card content overflow")
    parser.add_argument("--timeout", type=float, default=15.0, help="browser step timeout in seconds")
    parser.add_argument("--json", action="store_true", help="write the report as JSON")
    args = parser.parse_args()

    def split(values: list[str] | tuple[str, ...]) -> list[str]:
        return list(dict.fromkeys(item for raw in values for item in map(str.strip, raw.split(","))
                                  if item))

    args.pages = ALL_PAGES if args.all_pages else split(args.pages or DEFAULT_PAGES)
    if not args.pages:
        parser.error("provide at least one site page")
    for page in args.pages:
        if page not in ALL_PAGES or not (ROOT / page).is_file():
            parser.error(f"unknown or missing site page: {page!r} (choose from {', '.join(ALL_PAGES)})")
    viewports = []
    for spec in split(args.widths):
        match = re.fullmatch(r"([0-9]{1,4})(?:x([0-9]{1,4}))?", spec.lower())
        if not match:
            parser.error(f"invalid viewport {spec!r}; expected WIDTHxHEIGHT")
        width, height = int(match[1]), int(match[2] or "844")
        if width < 280 or height < 320:
            parser.error(f"viewport {spec} is too small; minimum is 280x320")
        viewports.append((width, height))
    args.viewports = list(dict.fromkeys(viewports))
    if not args.viewports:
        parser.error("provide at least one mobile viewport")
    for option in ("dpr", "timeout"):
        value = getattr(args, option)
        if not math.isfinite(value) or value <= 0:
            parser.error(f"--{option} must be positive and finite")
    return args


def main() -> int:
    """Run the matrix and report its layout and screenshot results."""
    args = parse_args()
    themes = ("light", "dark") if args.theme == "both" else (args.theme,)
    executable = args.browser or os.environ.get("BYELIE_CHROME_BIN") or os.environ.get("CHROME_BIN")
    if executable:
        executable = str(Path(executable).expanduser().resolve())

    try:
        output = args.output_dir or Path(tempfile.mkdtemp(prefix="byelie-mobile-smoke-"))
        output = output.resolve()
        output.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as playwright, serve_site() as origin:
            browser = playwright.chromium.launch(
                executable_path=executable, timeout=args.timeout * 1000,
                args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
            )
            try:
                browser_version = browser.version
                results = [
                    capture(browser, origin, name, viewport, theme, output, args)
                    for name, viewport, theme in product(args.pages, args.viewports, themes)
                ]
            finally:
                browser.close()
    except (Error, OSError) as exc:
        print(f"Mobile smoke setup or capture failed: {exc}", file=sys.stderr)
        if isinstance(exc, Error) and "Executable doesn't exist" in str(exc) and not executable:
            print("Install Chromium with uv run --with playwright==1.62.0 playwright install chromium.",
                  file=sys.stderr)
        return 2

    passed = sum(item["status"] == "PASS" for item in results)
    if args.json:
        print(json.dumps({"passed": passed == len(results), "browser": browser_version,
                          "results": results}, indent=2))
    else:
        print(f"Chromium {browser_version} · Screenshots: {output}")
        for item in results:
            print(f"[{item['status']}] {item['page']} at {item['viewport']} ({item['theme']})")
            for failure in item["failures"]:
                print(f"  FAIL: {failure}")
            for warning in item["warnings"]:
                print(f"  WARN: {warning}")
        print(f"Mobile smoke summary: {passed}/{len(results)} passed.")
    return int(passed != len(results))


if __name__ == "__main__":
    sys.exit(main())
