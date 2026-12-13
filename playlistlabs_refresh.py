"""Force-refresh the external EPG sources in PlaylistLabs (v4 editor), the same as clicking
"Force refresh" by hand: Main IPTV -> Channels -> Epg editor -> "Add external EPG source" icon ->
pick a source -> Force refresh.

Needs two repository secrets: PLAYLISTLABS_EMAIL and PLAYLISTLABS_PASSWORD (never printed).
Optional environment variables: PLAYLIST_NAME (default "Main IPTV"), SOURCE_FILTER (default
"Clummo202020/epg": only sources whose option text contains this are refreshed; if none match,
every source is refreshed instead and the log says so).

It never clicks Delete, Save or Add. On any failure it saves a screenshot and the page text to
./debug/ (the workflow uploads them) so the selectors can be corrected. NOT yet run against the live
site: the first run is a test.
"""
import os
import sys
import time

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

BASE = "https://cloud.playlistlabs.io/"
EMAIL = os.environ.get("PLAYLISTLABS_EMAIL", "")
PASSWORD = os.environ.get("PLAYLISTLABS_PASSWORD", "")
PLAYLIST = os.environ.get("PLAYLIST_NAME", "Main IPTV")
FILTER = os.environ.get("SOURCE_FILTER", "Clummo202020/epg").lower()
DEBUG_DIR = "debug"


def log(msg):
    print(msg, flush=True)


def snap(page, name):
    os.makedirs(DEBUG_DIR, exist_ok=True)
    try:
        page.screenshot(path=f"{DEBUG_DIR}/{name}.png", full_page=True)
        with open(f"{DEBUG_DIR}/{name}.txt", "w", encoding="utf-8") as f:
            f.write(page.url + "\n\n" + page.inner_text("body")[:20000])
    except Exception as e:                                   # debugging aid only
        log(f"(could not save debug files: {e})")


def sign_in(page):
    page.goto(BASE, wait_until="domcontentloaded")
    try:
        page.locator("input[type=password]").or_(page.get_by_text("Playlist manager")).first.wait_for(timeout=30000)
    except PWTimeout:
        pass
    time.sleep(2)
    if page.locator("input[type=password]").first.is_visible():
        if not EMAIL or not PASSWORD:
            raise RuntimeError("PlaylistLabs asked for a login but PLAYLISTLABS_EMAIL / PLAYLISTLABS_PASSWORD are not set")
        log("Signing in...")
        user = page.locator("input[type=email], input[name=email], input[name=username], input[type=text]").first
        user.fill(EMAIL)
        page.locator("input[type=password]").first.fill(PASSWORD)
        page.locator("input[type=password]").first.press("Enter")
        page.wait_for_selector("text=Playlist manager", timeout=45000)
        # a failed login leaves the password box on screen
        time.sleep(3)
        if page.locator("input[type=password]").first.is_visible():
            raise RuntimeError("Still on the login page after submitting (wrong login, captcha or a login code?)")
    log("Signed in.")


def open_external_epg(page):
    # the playlist cards load after the page; the first button on the card is the Channels (monitor) icon
    page.wait_for_selector(f"text={PLAYLIST}", timeout=45000)
    card = page.get_by_text(PLAYLIST, exact=True).first.locator("xpath=ancestor::*[.//button][1]")
    card.locator("button").first.click()
    page.wait_for_url("**/channel/**", timeout=45000)
    page.wait_for_load_state("domcontentloaded")
    time.sleep(3)
    page.get_by_role("link", name="Channels").first.click()
    time.sleep(1)
    page.get_by_role("link", name="Epg editor").first.click()
    page.wait_for_url("**/channel/epg/**", timeout=45000)
    time.sleep(3)
    page.locator('a[href*="external-epg"]').first.click()
    page.wait_for_selector("text=Manage External EPG sources", timeout=30000)
    log("External EPG window open.")


def option_texts(page):
    """Return (kind, [option texts]) for the source dropdown: a real <select>, or a custom list."""
    sel = page.locator("select").last
    if sel.count() and sel.is_visible():
        texts = sel.locator("option").all_inner_texts()
        return "select", [t.strip() for t in texts if t.strip() and "no epg source" not in t.lower()]
    return "custom", []


def force_refresh_all(page):
    kind, texts = option_texts(page)
    if kind != "select":
        raise RuntimeError("The source dropdown is not a plain <select>; selectors need adjusting (see debug files)")
    log(f"{len(texts)} source(s) in the dropdown.")
    wanted = [t for t in texts if FILTER in t.lower()]
    if not wanted:
        log(f"None of the options contain '{FILTER}' (names may hide the URL); refreshing ALL {len(texts)} sources.")
        wanted = texts
    done, failed = [], []
    for t in wanted:
        try:
            page.locator("select").last.select_option(label=t)
            time.sleep(1)
            page.get_by_role("button", name="Force refresh").click()
            time.sleep(6)                                # the refresh runs in the background
            log(f"Force refresh clicked: {t[:60]}")
            done.append(t)
        except Exception as e:
            log(f"FAILED on {t[:60]}: {e}")
            failed.append(t)
    return done, failed


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(viewport={"width": 1400, "height": 900}).new_page()
        try:
            sign_in(page)
            open_external_epg(page)
            done, failed = force_refresh_all(page)
            snap(page, "after")
            log(f"Done: {len(done)} refreshed, {len(failed)} failed.")
            if failed or not done:
                sys.exit(1)
        except Exception as e:
            log(f"ERROR: {e}")
            snap(page, "error")
            sys.exit(1)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
