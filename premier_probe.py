"""One-off check (28 Nov 2026, second round): where the Premier Sports UK page loads its programmes from. Writes nothing. Delete after use."""
import re
import SPORT_epg as S

H = {"User-Agent": S.HEADERS["User-Agent"], "Accept": "text/html"}
base = "https://www.premiersports.com"
for path in ("/js/custom.js?id=36a717350e29496bbdeacb02bb27f890", "/js/app.js?id=15f4ed3218a10ce84efc48921ec621ef"):
    js = S.fetch(base + path, headers=H, retries=2, label="probe js")
    print(f"\n===== {path}: {len(js) if js else 0} chars")
    if not js:
        continue
    seen = set()
    for m in re.finditer(r"(?i)(tv-?guide|getJSON|\$\.ajax|\$\.get\(|\$\.post\(|fetch\(|axios|XMLHttpRequest|program|schedule|all-channels)", js):
        a = max(0, m.start() - 150)
        chunk = re.sub(r"\s+", " ", js[a:m.start() + 350])
        key = chunk[:60]
        if key in seen:
            continue
        seen.add(key)
        print("  ...", chunk)
        if len(seen) >= 14:
            break
print("\nProbe done.")
