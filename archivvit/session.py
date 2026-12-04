"""Pass Reddit's JS bot check once in headless Chromium and keep the cookies it sets."""

import json
import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)

# Cookies the check hands out; their presence means it passed.
REQUIRED = {"csrf_token", "loid"}


def browser_cookies(user_agent: str, warmup_url: str) -> list[dict]:
    """Get cookies by visiting the site in headless Chromium. Reddit now serves a hard block
    on direct /r/<sub>/ visits, so we visit the root domain first to establish a session."""
    from playwright.sync_api import sync_playwright

    t = time.monotonic()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(user_agent=user_agent, locale="en-US", viewport={"width": 1280, "height": 900})
            page = ctx.new_page()

            # Reddit's bot check now blocks direct /r/<sub>/ visits. Visit the root domain
            # first to establish a session and get initial cookies, then navigate to the
            # actual warmup URL.
            root = "https://www.reddit.com/"
            page.goto(root, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)

            page.goto(warmup_url, wait_until="domcontentloaded")
            for _ in range(30):
                cookies = ctx.cookies()
                if REQUIRED <= {c["name"] for c in cookies}:
                    break
                page.wait_for_timeout(500)
            else:
                raise RuntimeError(f"bot check did not pass, got cookies {sorted(c['name'] for c in cookies)}")
        finally:
            browser.close()
    log.info("got browser cookies in %.1fs", time.monotonic() - t)
    return cookies


def load(path: Path) -> list[dict] | None:
    try:
        return json.loads(path.read_text())["cookies"]
    except (FileNotFoundError, KeyError, ValueError):
        return None


def save(path: Path, cookies: list[dict]):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"saved_at": time.time(), "cookies": cookies}, indent=1))
    tmp.replace(path)
