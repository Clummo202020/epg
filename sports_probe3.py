#!/usr/bin/env python3
"""One-off probe 3 (28 Nov 2026): wheresthematch.com's "live <sport> on TV" pages - per-session start times with channels (darts, snooker, tennis, golf,
motor sport ...). Prints, per page: HTTP status, the time-zone label of the time column, how many rows, the first rows as text, and the raw HTML of the first row so
a reader can be written. Delete sports_probe3.py and sports_probe3.yml afterwards."""
import html as H, re, time, urllib.request, urllib.error

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15 Version/17.0 Safari/605.1.15",
      "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-GB,en;q=0.9"}
BASE = "https://www.wheresthematch.com/"
SPORTS = ["darts", "snooker", "tennis", "golf", "formula-1", "motogp", "motorsport", "boxing", "ufc", "cricket", "rugby-union", "rugby-league",
          "cycling", "athletics", "basketball", "american-football", "nfl", "ice-hockey", "baseball", "netball", "pool", "table-tennis", "badminton",
          "speedway", "winter-sports", "gaa", "aussie-rules", "horse-racing", "wwe", "swimming", "gymnastics", "squash", "bowls", "football"]


def get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=45) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:
        return 0, str(e)[:100]


def text(s):
    return re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


shown_html = 0
for sp in SPORTS:
    time.sleep(2)
    st, body = get(f"{BASE}live-{sp}-on-tv/")
    print(f"\n=== live-{sp}-on-tv/: HTTP {st}, {len(body)} bytes")
    if st != 200:
        continue
    zone = re.findall(r"(?i)\bTime\s*\(?\s*(GMT|BST|UTC|CET|[A-Z]{3,4})\b", text(body))
    print("  time-zone label(s):", sorted(set(zone))[:5])
    rows = re.findall(r"<tr\b.*?</tr>", body, re.S | re.I)
    print("  <tr> rows:", len(rows))
    good = [text(r) for r in rows if re.search(r"\b\d{1,2}:\d{2}\b", r)]
    print("  rows with a time:", len(good))
    for g in good[:6]:
        print("    ", g[:170])
    if good and shown_html < 2:
        first = next(r for r in rows if re.search(r"\b\d{1,2}:\d{2}\b", r))
        print("  RAW first row:", re.sub(r"\s+", " ", first)[:1400])
        shown_html += 1
    elif not good:
        t = text(body)
        i = t.find("Start")
        print("  no <tr> times; text near 'Start':", t[max(0, i - 100): i + 400] if i >= 0 else t[:300])
