#!/usr/bin/env python3
"""One-off probe (28 Nov 2026): what do ESPN's scoreboard feeds and LiveOnSat's other sport pages give for fights, motor racing, golf, tennis,
cricket and the US team sports? Prints a short summary of each. Delete sports_probe.py and sports_probe.yml afterwards."""
import json, re, sys, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15 Version/17.0 Safari/605.1.15",
      "Accept": "application/json,text/html;q=0.9,*/*;q=0.8", "Accept-Language": "en-GB,en;q=0.9"}


def get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=45) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:
        return 0, str(e)[:120]


now = datetime.now(timezone.utc)
rng = f"{now:%Y%m%d}-{(now + timedelta(days=4)):%Y%m%d}"
print(f"=== ESPN scoreboards, dates {rng}")
LEAGUES = [("football/nfl", ""), ("basketball/nba", ""), ("hockey/nhl", ""), ("baseball/mlb", ""),
           ("football/college-football", "&groups=80&limit=300"), ("basketball/mens-college-basketball", "&groups=50&limit=400"),
           ("mma/ufc", ""), ("racing/f1", ""), ("racing/nascar-premier", ""), ("golf/pga", ""), ("golf/lpga", ""), ("golf/eur", ""),
           ("tennis/atp", ""), ("tennis/wta", ""), ("rugby/267979", ""), ("cricket/8039", "")]
for lg, extra in LEAGUES:
    st, body = get(f"https://site.api.espn.com/apis/site/v2/sports/{lg}/scoreboard?dates={rng}{extra}")
    if st != 200:
        print(f"\n{lg}: HTTP {st} {body[:80]}")
        continue
    try:
        data = json.loads(body)
    except ValueError:
        print(f"\n{lg}: not JSON")
        continue
    evs = data.get("events") or []
    print(f"\n{lg}: {len(evs)} events")
    for ev in evs[:3]:
        comps = ev.get("competitions") or []
        print(f"  EVENT {ev.get('name')!r} date={ev.get('date')} end={ev.get('endDate')} status={((ev.get('status') or {}).get('type') or {}).get('state')} competitions={len(comps)}")
        for c in comps[:4]:
            who = [((x.get('team') or x.get('athlete') or {}).get('displayName') or x.get('displayName') or '?') for x in (c.get('competitors') or [])]
            print(f"     comp date={c.get('date')} type={(c.get('type') or {}).get('text')} round={c.get('round') or c.get('description') or ''} {who[:2]}")
        if len(comps) > 4:
            print(f"     ... {len(comps)} competitions in all; last date={comps[-1].get('date')}")
        if not comps and ev.get("groupings"):
            g = ev["groupings"][0]
            cs = g.get("competitions") or []
            print(f"     groupings={len(ev['groupings'])} first={((g.get('grouping') or {}).get('displayName'))} matches={len(cs)}")
            for c in cs[:3]:
                who = [((x.get('athlete') or {}).get('displayName') or '?') for x in (c.get('competitors') or [])]
                print(f"        match date={c.get('date') or c.get('startDate')} {who}")

print("\n=== ESPN cricket header")
st, body = get("https://site.api.espn.com/apis/personalized/v2/scoreboard/header?sport=cricket&region=gb&tz=Europe/London")
print("HTTP", st, body[:100] if st != 200 else "")
if st == 200:
    try:
        d = json.loads(body)
        for sp in d.get("sports") or []:
            for lg in sp.get("leagues") or []:
                evs = lg.get("events") or []
                print(f"  {lg.get('name')} (id {lg.get('id')}): {len(evs)} events")
                for e in evs[:2]:
                    print(f"     {e.get('name') or e.get('shortName')} {e.get('date')} {e.get('status')}")
    except ValueError:
        print("  not JSON")

print("\n=== LiveOnSat")
st, html_ = get("https://liveonsat.com/")
print("index HTTP", st, "bytes", len(html_))
links = sorted(set(re.findall(r'href="(x-[a-z0-9\-]+\.php)"', html_)))
print("sport pages linked from the index:", links)
for page in sorted(set(links + ["x-cricket.php", "x-tennis.php", "x-golf.php", "x-motorsport.php", "x-motor-racing.php", "x-formula-1.php",
                                "x-basketball.php", "x-american-football.php", "x-ice-hockey.php", "x-baseball.php", "x-mma.php"])):
    st, body = get("https://liveonsat.com/" + page)
    text = re.sub(r"<[^>]+>", "\n", body)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    fx = [l for l in lines if re.match(r"^.{2,70}? v .{2,70}$", l)]
    sts = [l for l in lines if re.match(r"^ST:\s*\d", l)]
    print(f"\n{page}: HTTP {st}, {len(body)} bytes, {len(fx)} 'A v B' lines, {len(sts)} 'ST:' times")
    for l in lines[:0]:
        pass
    shown = 0
    for i, l in enumerate(lines):
        if re.match(r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), \d", l) or l in fx[:6] or re.match(r"^ST:\s*\d", l):
            print("   ", l[:90])
            shown += 1
            if shown >= 14:
                break
