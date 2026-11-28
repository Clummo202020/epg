"""One-off check (28 Nov 2026, third round): Premier Sports UK page comes back with empty day containers. Writes nothing. Delete after use."""
import re
import SPORT_epg as S

flat = lambda t, n: re.sub(r"\s+", " ", t[:n]).strip()
URL = S.PREMIER_URL
UA = S.HEADERS["User-Agent"]
variants = {
    "plain": {"User-Agent": UA, "Accept": "text/html"},
    "en-GB": {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-GB,en;q=0.9"},
    "en-GB + UK address": {"User-Agent": UA, "Accept": "text/html", "Accept-Language": "en-GB,en;q=0.9",
                           "X-Forwarded-For": "81.2.69.142", "CF-IPCountry": "GB", "Cookie": "region=gb"},
}
pages = {}
for name, h in variants.items():
    p = S.fetch(URL, headers=h, retries=1, label="probe " + name)
    pages[name] = p
    if not p:
        print(f"\n== {name}: no page")
        continue
    days = S.PREMIER_DAY_RE.findall(p)
    print(f"\n== {name}: {len(p)} chars; day blocks {len(days)}; first day body {len(days[0][3]) if days else 0} chars; program-box {p.count('program-box')}; channel {p.count('class=\"channel\"')}")

p = pages["plain"]
if p:
    i = p.find("all-channels-container")
    j = p.rfind("all-channels-container")
    print("\n== after the last day container:", flat(p[j:j + 3500], 3500))
    print("\n== all inline scripts (first 700 chars each):")
    for m in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", p, re.S):
        print("  -", flat(m, 700))
    print("\n== lines mentioning region / regionId / geo:")
    for m in re.finditer(r"(?i)region|geo|country|channel_id|channels?\s*=", p):
        print("  ", flat(p[max(0, m.start() - 80):m.start() + 160], 240))
        break
    print("\n== the channel tabs / headings near the top of the guide:", flat(p[max(0, i - 3500):i], 3500))
print("\nProbe done.")
