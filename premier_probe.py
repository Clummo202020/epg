"""One-off check (28 Nov 2026): why the Premier Sports UK / Ireland pages give 0 programmes on the runner.
Prints what the runner is actually served. Reads nothing else, writes nothing. Delete after use."""
import re
import SPORT_epg as S

flat = lambda t, n: re.sub(r"\s+", " ", t[:n]).strip()


def show(label, page):
    print(f"\n===== {label}")
    if not page:
        print("  no page returned")
        return
    print(f"  length {len(page)}; <title>: {flat((re.search(r'<title[^>]*>(.*?)</title>', page, re.S) or [0, ''])[1], 120)!r}")
    for key in ("all-channels-container", '<div class="channel"', "program-box", "data-program", "inline-block text-black",
                "__NEXT_DATA__", "application/json", "schedule_list_wrap", "schedule_list_item", "schedule_time", "schedule_ttl",
                "schedule_team", "cf-browser", "captcha", "consent", "<script"):
        print(f"  {key!r}: {page.count(key)}")
    return page


H = {"User-Agent": S.HEADERS["User-Agent"], "Accept": "text/html"}
uk = show("UK " + S.PREMIER_URL, S.fetch(S.PREMIER_URL, headers=H, retries=2, label="probe UK"))
if uk:
    days = S.PREMIER_DAY_RE.findall(uk)
    print(f"  PREMIER_DAY_RE day blocks: {len(days)}; ids: {[d[0] + '_' + d[1] + '_' + d[2] for d in days][:14]}")
    if days:
        body = days[0][3]
        rows = re.split(r'<div class="channel"[^>]*>', body)[1:]
        print(f"  first day: {len(body)} chars, channel rows {len(rows)}, row lengths {[len(r) for r in rows][:6]}")
        for i, r in enumerate(rows[:2]):
            print(f"  row {i}: PREMIER_ITEM_RE matches {len(S.PREMIER_ITEM_RE.findall(r))}; start: {flat(r, 900)!r}")
    i = uk.find("all-channels-container")
    print(f"  around the first container: {flat(uk[max(0, i - 200):i + 1400], 1600)!r}" if i >= 0 else "  no container")
    j = uk.find("program-box")
    print(f"  around the first program-box: {flat(uk[max(0, j - 300):j + 1200], 1500)!r}" if j >= 0 else "  no program-box")

ie = show("IE " + S.PREMIER_IE_URL, S.fetch(S.PREMIER_IE_URL, headers=H, retries=2, label="probe IE"))
if ie:
    wraps = re.split(r'<div class="schedule_list_wrap"[^>]*>', ie)[1:]
    print(f"  day wraps {len(wraps)}")
    if wraps:
        items = re.split(r'<div class="schedule_list_item\b[^"]*"[^>]*>', wraps[0])[1:]
        alts = re.findall(r'alt="([^"]{1,30})"', wraps[0])[:6]
        print(f"  first wrap: {len(wraps[0])} chars, items {len(items)}; alt values: {alts}")
        print(f"  first item: {flat(items[0], 1200)!r}" if items else "  no items")
    k = ie.find("schedule")
    print(f"  around the first 'schedule': {flat(ie[max(0, k - 200):k + 1200], 1400)!r}" if k >= 0 else "  no 'schedule' text")
if ie:
    for key in ("schedule_list_wrap", "schedule_list_item", "schedule_time", "schedule_ttl", "schedule_team", "alt="):
        k = ie.find(key)
        print(f"  [{key}] first at {k}: {flat(ie[max(0, k - 150):k + 700], 850)!r}" if k >= 0 else f"  [{key}] none")
    print("  alt values:", sorted(set(re.findall(r"alt=.{0,3}?([A-Za-z0-9 ]{2,30})", ie)))[:25])
    print("  current_date:", re.findall(r"current_date[^<]{0,40}", ie)[:4])
    print("  script json:", [flat(m, 200) for m in re.findall(r"<script[^>]*application/json[^>]*>(.*?)</script>", ie, re.S)][:2])
if uk:
    print("  UK script src:", re.findall(r"<script[^>]+src=.([^'\" ]+)", uk)[:20])
    print("  UK urls:", sorted(set(re.findall(r"[\"'(](/?[^\"'\s()]*(?:guide|schedule|api|epg|program)[^\"'\s()]*)", uk)))[:25])
    print("  UK inline script heads:", [flat(m, 260) for m in re.findall(r"<script(?![^>]*src)[^>]*>(.*?)</script>", uk, re.S)][:6])
print("\nProbe done.")
