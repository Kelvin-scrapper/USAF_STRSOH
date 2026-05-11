"""
USAF_STRSOH scraper — State Teachers Retirement System of Ohio

Responsibility: DOWNLOAD ONLY.
  Downloads the current monthly "Overall Asset Mix" PDF and returns the
  local file path. All data extraction and transformation is in mapper.py.

Source: https://www.strsoh.org/_pdfs/overall-asset-mix-year-to-date-return-and-portfolio-performance-report.pdf
Referrer page: https://www.strsoh.org/about/reports.html
The PDF URL is static — it always serves the current month's report.
Site requires a Playwright session (Cloudflare); the PDF is fetched via XHR
using session cookies established by first visiting the referrer page.

Usage:
  cd USAF_STRSOH
  python -c "import scraper; print(scraper.fetch_data())"
"""

import base64
import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PDF_URL  = ("https://www.strsoh.org/_pdfs/"
            "overall-asset-mix-year-to-date-return-and-portfolio-performance-report.pdf")
PAGE_URL = "https://www.strsoh.org/about/reports.html"
PDF_NAME = "overall-asset-mix.pdf"


def _download_pdf(downloads_dir: str) -> str:
    """
    Download the PDF using a Playwright Chrome session to bypass Cloudflare.
    Returns the local file path.
    """
    from playwright.sync_api import sync_playwright
    import time

    local_path = os.path.join(downloads_dir, PDF_NAME)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="chrome",
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        ctx = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        )
        ctx.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        page = ctx.new_page()

        print("[scraper] Loading referrer page to establish session...")
        page.goto(PAGE_URL, wait_until="networkidle", timeout=60000)
        time.sleep(2)

        print("[scraper] Fetching PDF via XHR with session cookies...")
        b64 = page.evaluate(f"""async () => {{
            const resp = await fetch("{PDF_URL}", {{
                credentials: "include",
                headers: {{"Referer": "{PAGE_URL}"}}
            }});
            const buf = await resp.arrayBuffer();
            const bytes = new Uint8Array(buf);
            let bin = "";
            for (let i = 0; i < bytes.byteLength; i++) bin += String.fromCharCode(bytes[i]);
            return btoa(bin);
        }}""")

        browser.close()

    data = base64.b64decode(b64)
    if not data.startswith(b"%PDF"):
        raise RuntimeError(f"Downloaded content is not a PDF (got {data[:20]!r})")

    with open(local_path, "wb") as f:
        f.write(data)
    print(f"[scraper] Saved {len(data):,} bytes → {local_path}")
    return local_path


def fetch_data(downloads_dir: str = "downloads") -> str:
    """
    Download the current Overall Asset Mix PDF.
    Returns the local file path for mapper.py to open and parse.
    """
    os.makedirs(downloads_dir, exist_ok=True)
    return _download_pdf(downloads_dir)


def fetch_all_data(downloads_dir: str = "downloads", start_year: int = 2022) -> str:
    """The STRSOH report URL always serves the current month — no archive available."""
    return fetch_data(downloads_dir=downloads_dir)
