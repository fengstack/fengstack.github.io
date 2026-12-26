#!/usr/bin/env python3
"""
Automated Visual & Responsive Layout Audit Script
Renders built static pages (or a target URL) across Desktop, Tablet, and Mobile viewports
in both Light and Dark themes, checks layout invariants via DOM geometry, and saves
screenshots for visual inspection.

Usage:
  python3 scripts/visual-audit.py
  python3 scripts/visual-audit.py --out /tmp/visual-audit --routes /,/post/,/topic/
"""

import argparse
import functools
import http.server
import json
import os
import socketserver
import sys
import threading
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DIST = ROOT_DIR / "dist"

DEFAULT_ROUTES = [
    "/",
    "/post/",
    "/topic/",
    "/topic/ai-agent-engineering/",
    "/post/credit-fund-loan-routing-settlement-architecture/",
    "/about/",
    "/404.html",
]

VIEWPORTS = [
    {"name": "desktop", "width": 1440, "height": 900, "is_touch": False},
    {"name": "tablet", "width": 768, "height": 1024, "is_touch": True},
    {"name": "mobile", "width": 375, "height": 812, "is_touch": True},
]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def start_static_server(dist_dir: Path):
    handler = functools.partial(QuietHandler, directory=str(dist_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def find_chrome_executable():
    for candidate in [
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]:
        if os.path.exists(candidate):
            return candidate
    return None


AUDIT_JS = """
({ isTouch, route }) => {
  const issues = [];
  const warnings = [];
  const vw = document.documentElement.clientWidth;
  const sw = document.documentElement.scrollWidth;

  // 1. Horizontal overflow check
  if (sw > vw + 1) {
    // Identify offending elements
    const offenders = [];
    for (const el of document.querySelectorAll('body *')) {
      const style = getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden') continue;
      if (el.closest('.table-wrapper, pre, .mermaid-svg-wrap')) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) continue;
      if (rect.right > vw + 2 || rect.left < -2) {
        offenders.push({
          tag: el.tagName.toLowerCase(),
          cls: String(el.className || '').slice(0, 60),
          left: Math.round(rect.left),
          right: Math.round(rect.right),
          vw
        });
      }
      if (offenders.length >= 5) break;
    }
    issues.push({
      type: 'horizontal-overflow',
      detail: `scrollWidth (${sw}px) > clientWidth (${vw}px)`,
      offenders
    });
  }

  // 2. Broken images check
  for (const img of document.querySelectorAll('img')) {
    const style = getComputedStyle(img);
    if (style.display === 'none') continue;
    if (!img.complete || img.naturalWidth === 0) {
      issues.push({
        type: 'broken-image',
        detail: `Broken image: ${img.getAttribute('src')}`
      });
    }
  }

  // 3. Header navigation wrapping / clipping check
  const header = document.getElementById('siteHeader');
  if (header) {
    const hRect = header.getBoundingClientRect();
    if (hRect.height > 76) {
      warnings.push({
        type: 'header-tall',
        detail: `Header height ${Math.round(hRect.height)}px exceeds expected 64px`
      });
    }
    const navLinks = header.querySelectorAll('nav a');
    for (const a of navLinks) {
      const rect = a.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) continue;
      if (a.closest('#mobileMenu')) continue;
      if (a.getClientRects().length > 1) {
        issues.push({
          type: 'nav-wrap',
          detail: `Desktop nav item "${a.textContent.trim()}" wrapped onto multiple lines`
        });
      }
    }
  }

  // 4. Touch target ergonomics check (WCAG 2.5.8 24px min, Apple HIG 44px recommended for primary controls)
  const controls = document.querySelectorAll('header button, header a, .btn-pill-primary, .btn-pill-ghost, #backToTopBtn, #toggleExtraTagsBtn, .tag-pill, .ui-pill-control');
  for (const el of controls) {
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) continue;
    if (rect.width < 24 || rect.height < 24) {
      issues.push({
        type: 'tiny-control',
        detail: `Control "${(el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 30)}" is ${Math.round(rect.width)}x${Math.round(rect.height)}px (<24px)`
      });
    } else if (isTouch && (rect.height < 40 || rect.width < 40)) {
      // Tag pills and chips are allowed >= 34-36px, flag only primary icon/nav controls < 40px on touch
      const isPrimaryControl = el.matches('header button, .btn-pill-primary, .btn-pill-ghost, #backToTopBtn, .ui-pill-control');
      if (isPrimaryControl && (rect.height < 40 || rect.width < 40)) {
        warnings.push({
          type: 'touch-target-sub40',
          detail: `Touch control "${(el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 30)}" is ${Math.round(rect.width)}x${Math.round(rect.height)}px (target >=40-44px)`
        });
      }
    }
  }

  // 5. Code block / Mermaid error check
  const mermaidErrors = document.querySelectorAll('pre[data-mermaid-error="true"]');
  if (mermaidErrors.length > 0) {
    warnings.push({
      type: 'mermaid-fallback',
      detail: `${mermaidErrors.length} mermaid block(s) rendered in fallback mode (offline CDN or syntax)`
    });
  }

  // 6. Check visible text clipping inside fixed-height or flex elements in header/cards
  const breadcrumbs = document.querySelectorAll('nav[aria-label="面包屑导航"]');
  for (const bc of breadcrumbs) {
    const rect = bc.getBoundingClientRect();
    if (rect.right > vw + 1) {
      issues.push({
        type: 'breadcrumb-overflow',
        detail: `Breadcrumb right (${Math.round(rect.right)}px) > viewport (${vw}px)`
      });
    }
  }

  return {
    vw,
    sw,
    scrollHeight: document.documentElement.scrollHeight,
    issues,
    warnings
  };
}
"""


def sanitize_name(route: str) -> str:
    if route == "/":
        return "home"
    return route.strip("/").replace("/", "__").replace(".html", "")


def main():
    parser = argparse.ArgumentParser(description="Visual & responsive DOM audit for fengstack-blog")
    parser.add_argument("--dist", default=str(DEFAULT_DIST), help="Path to built dist directory")
    parser.add_argument("--out", default="/tmp/visual-audit", help="Output directory for screenshots and report")
    parser.add_argument("--routes", default=",".join(DEFAULT_ROUTES), help="Comma-separated routes to audit")
    parser.add_argument("--base-url", default="", help="Optional running base URL instead of serving dist/")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    routes = [r.strip() for r in args.routes.split(",") if r.strip()]

    server = None
    if args.base_url:
        base_url = args.base_url.rstrip("/")
    else:
        dist_dir = Path(args.dist)
        if not dist_dir.exists():
            print(f"Error: dist directory not found at {dist_dir}. Run 'npm run build' first.", file=sys.stderr)
            sys.exit(1)
        server, port = start_static_server(dist_dir)
        base_url = f"http://127.0.0.1:{port}"

    chrome_path = find_chrome_executable()
    report = {
        "base_url": base_url,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "results": [],
        "summary": {"total_checks": 0, "issues": 0, "warnings": 0},
    }

    try:
        with sync_playwright() as p:
            launch_kwargs = {"headless": True}
            if chrome_path:
                launch_kwargs["executable_path"] = chrome_path
            browser = p.chromium.launch(**launch_kwargs)

            for vp in VIEWPORTS:
                for theme in ("light", "dark"):
                    # Render dark theme on desktop and mobile (and light on all 3) to keep run fast & thorough
                    if vp["name"] == "tablet" and theme == "dark":
                        continue

                    context = browser.new_context(
                        viewport={"width": vp["width"], "height": vp["height"]},
                        device_scale_factor=2 if vp["name"] == "mobile" else 1,
                        has_touch=vp["is_touch"],
                        color_scheme=theme,
                    )
                    page = context.new_page()

                    for route in routes:
                        url = f"{base_url}{route}"
                        console_errors = []
                        page_errors = []

                        def on_console(msg):
                            if msg.type == "error":
                                txt = msg.text
                                # Ignore CDN offline error if sandbox blocks external cdn.jsdelivr.net
                                console_errors.append(txt)

                        page.on("console", on_console)
                        page.on("pageerror", lambda err: page_errors.append(str(err)))

                        page.goto(url, wait_until="domcontentloaded", timeout=20000)
                        page.evaluate(
                            f"""() => {{
                              document.documentElement.setAttribute('data-theme', '{theme}');
                              localStorage.setItem('gw-theme', '{theme}');
                            }}"""
                        )
                        page.wait_for_timeout(400)
                        # Wait for fonts
                        page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")

                        metrics = page.evaluate(AUDIT_JS, {"isTouch": vp["is_touch"], "route": route})

                        slug = sanitize_name(route)
                        # Capture top viewport screenshot
                        vp_shot = out_dir / f"{slug}_{vp['name']}_{theme}_top.png"
                        page.screenshot(path=str(vp_shot), full_page=False)

                        # Capture full page screenshot for key pages in light mode
                        full_shot = None
                        if theme == "light" and route in ("/", "/post/", "/topic/", "/about/", "/404.html"):
                            full_shot = out_dir / f"{slug}_{vp['name']}_{theme}_full.png"
                            page.screenshot(path=str(full_shot), full_page=True)

                        # Also test SearchModal on home desktop & mobile light
                        modal_issues = []
                        if route == "/" and theme == "light" and vp["name"] in ("desktop", "mobile"):
                            page.click("#searchTriggerBtn")
                            page.wait_for_timeout(250)
                            page.fill("#modalSearchInput", "Netty")
                            page.wait_for_timeout(350)
                            modal_shot = out_dir / f"search_modal_{vp['name']}_{theme}.png"
                            page.screenshot(path=str(modal_shot), full_page=False)
                            modal_overflow = page.evaluate(
                                "() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"
                            )
                            if modal_overflow:
                                modal_issues.append({"type": "modal-overflow", "detail": "SearchModal caused horizontal overflow"})
                            page.keyboard.press("Escape")
                            page.wait_for_timeout(150)

                        # Test Mobile Menu drawer on mobile home light
                        if route == "/" and theme == "light" and vp["name"] == "mobile":
                            page.click("#mobileMenuBtn")
                            page.wait_for_timeout(250)
                            menu_shot = out_dir / "mobile_menu_light.png"
                            page.screenshot(path=str(menu_shot), full_page=False)
                            page.click("#mobileMenuBtn")
                            page.wait_for_timeout(150)

                        all_issues = metrics["issues"] + modal_issues
                        if page_errors:
                            all_issues.append({"type": "pageerror", "detail": "; ".join(page_errors)})

                        entry = {
                            "route": route,
                            "viewport": vp["name"],
                            "width": vp["width"],
                            "height": vp["height"],
                            "theme": theme,
                            "scrollWidth": metrics["sw"],
                            "clientWidth": metrics["vw"],
                            "scrollHeight": metrics["scrollHeight"],
                            "issues": all_issues,
                            "warnings": metrics["warnings"],
                            "console_errors": console_errors,
                            "screenshot_top": str(vp_shot),
                            "screenshot_full": str(full_shot) if full_shot else None,
                        }
                        report["results"].append(entry)
                        report["summary"]["total_checks"] += 1
                        report["summary"]["issues"] += len(all_issues)
                        report["summary"]["warnings"] += len(metrics["warnings"])

                        page.remove_listener("console", on_console)

                    context.close()
            browser.close()
    finally:
        if server:
            server.shutdown()

    report_path = out_dir / "audit-report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"Visual Audit Complete: {report['summary']['total_checks']} viewport/route checks")
    print(f"Issues: {report['summary']['issues']}, Warnings: {report['summary']['warnings']}")
    for r in report["results"]:
        if r["issues"] or r["warnings"]:
            print(f"\n[{r['viewport']} | {r['theme']} | {r['route']}]")
            for iss in r["issues"]:
                print(f"  ❌ {iss['type']}: {iss['detail']}")
                if iss.get("offenders"):
                    print(f"     offenders: {iss['offenders']}")
            for warn in r["warnings"]:
                print(f"  ⚠️  {warn['type']}: {warn['detail']}")
    print(f"\nReport & screenshots saved to: {out_dir}")

    if report["summary"]["issues"] > 0:
        sys.exit(2)


if __name__ == "__main__":
    main()
