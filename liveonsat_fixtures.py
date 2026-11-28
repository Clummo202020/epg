#!/usr/bin/env python3
"""liveonsat_fixtures.py - real start times for sports our other sources don't cover (6 Nov 2026).

Reads a few of liveonsat.com's sport pages (rugby union, rugby league, Aussie rules, boxing / fighting) a few times a day and writes
liveonsat_fixtures.json: [{sport, comp, a, b, start (UTC), stan}].
A second set of pages - ALL football, one request per day of liveonsat.com's "2day.php" - goes into the SAME file under the key
"football": {fetched, pages, fixtures} with each match's list of channels, for the reference page fixtures.html (6 Nov 2026). It travels in
liveonsat_fixtures.json so the existing workflow commits it; event_epg.py reads only "fixtures" and ignores "football". event_epg.py reads that file as the last place to look for a match's
real kick-off (Stan, Peacock, Paramount+, Soccer PPV streams carry the time the STREAM opens, which is 10-55 minutes before it).

* The page shows its times in a time zone of its own choosing (the runner got America/Chicago; a browser in New York got New York) and
  marks the selected one in a list - read every run and converted to UTC; no marker = that page is skipped.
* One request per page, 4 seconds apart, a browser-like User-Agent; a small hobby site, so nothing more.
* A page that fails (or suddenly yields nothing where it had data) keeps its previous fixtures. Nothing found at all = the file is not touched.
* Fixtures older than 12 hours are dropped.

    python3 liveonsat_fixtures.py            # -> liveonsat_fixtures.json (fixed name)
"""
import html, json, re, sys, time, urllib.request, urllib.error
from html.parser import HTMLParser
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

OUT = "liveonsat_fixtures.json"
BASE = "https://liveonsat.com/"
PAGES = {"Rugby Union": "x-rugby-union.php", "Rugby League": "x-rugby-league.php", "Aussie Rules": "x-aussie-rules.php",
         "Boxing / Fighting": "x-boxing-mma.php",
         # 28 Nov 2026 (user: every live event): LiveOnSat's other sport pages that exist (the probe found these; cricket, tennis, golf,
         # American football, baseball and a plain basketball / ice hockey page 404). Same layout as the rugby page. Some are empty out of season.
         "International Basketball": "x-international-basketball.php", "International Ice Hockey": "x-international-icehockey.php",
         "Handball": "x-olympic-handball.php", "Volleyball": "x-volleyball.php", "GAA": "x-gaa.php"}
FOOTBALL_DAYS_BACK, FOOTBALL_DAYS_AHEAD = 0, 6      # football reference: one request per day of liveonsat.com's all-football "2day.php"


def football_pages(now):
    """{label: path}: 2day.php for each day from yesterday to 6 days ahead (the page's own time zone cuts the days a few hours
    from UK ones; yesterday's page comes back empty, so it starts with today). All football - every competition."""
    base = now.astimezone(ZoneInfo("America/Chicago")).date()
    out = {}
    for n in range(-FOOTBALL_DAYS_BACK, FOOTBALL_DAYS_AHEAD + 1):
        d = base + timedelta(days=n)
        out[f"Football {d.isoformat()}"] = (f"2day.php?start_dd={d:%d}&start_mm={d:%m}&start_yyyy={d:%Y}"
                                            f"&end_dd={d:%d}&end_mm={d:%m}&end_yyyy={d:%Y}")
    return out


UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15 Version/17.0 Safari/605.1.15",
      "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-GB,en;q=0.9"}
DAY = re.compile(r"^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\d{1,2})(?:st|nd|rd|th) (\w+)$")
MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September",
                                      "October", "November", "December"], 1)}
FIXTURE = re.compile(r"^(.{2,70}?) v (.{2,70})$")
ST = re.compile(r"^ST:\s*(\d{1,2}):(\d{2})$")


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:
        print(f"  {url}: {e}")
        return 0, ""


def tokens(page):
    page = re.sub(r"(?is)<(script|style).*?</\1>", " ", page)
    page = re.sub(r"(?i)</?(td|tr|p|br|div|li|h\d|table|a|span|b|strong)[^>]*>", "\n", page)
    page = re.sub(r"<[^>]+>", " ", page)
    out = []
    for line in html.unescape(page).split("\n"):
        t = re.sub(r"\s+", " ", line).strip()
        if t:
            out.append(t)
    return out


def zone_of(page):
    c = re.findall(r"selected[^>]*>\s*\(GMT\s*[+-]\d\d:\d\d\)\s*([A-Za-z_]+/[A-Za-z_/]+)", page)
    c += re.findall(r"\*\s*\(GMT\s*[+-]\d\d:\d\d\)\s*([A-Za-z_]+/[A-Za-z_/]+)", html.unescape(re.sub(r"<[^>]+>", " ", page)))
    for name in c:
        try:
            return ZoneInfo(name), name
        except Exception:
            continue
    return None, None


def clean_channel(t):
    """"Premier Sports 2 Ireland HD [$/geo/R] 📺" -> "Premier Sports 2 Ireland HD" (the flags in brackets and the TV emoji go)"""
    t = re.sub(r"\s*\[[^\]]*\]|\s*\([^)]*geo/R[^)]*\)|📺", "", t)
    return re.sub(r"\s+", " ", t).strip(" |")


_JUNK = re.compile(
    r"^(?:encryption|freq|pos|satellite|symbol|LiveOnSat\.com|Download APP|0|0\.000|0\.0°|-|\d+(?:\.\d+)?\s?[HV]|\d+(?:\.\d+)?°-?[ew]?|"
    r"\d{4,5}\s*-?\s*\d/\d+|\d+(?:\.\d+)?\s*[LR]|\d+(?:\.\d+)?\s*-|Satellite Feeds)$|^\*|"
    r"(?i:\b(?:Astra|Eutelsat|Hotbird|Intelsat|Hispasat|Hellas Sat|Turksat|Measat|Koreasat|KazSat|Eshail|AzerSpace|Telstar|Thor [567]|"
    r"Express (?:AMU|AT|AM)\d*|ABS \d+[A-Z]?|BulgariaSat|Exset|Bulcrypt|Seca|Nilesat|Yamal|Arabsat|Badr|Thaicom|AsiaSat|Optus|Insat|Amos|"
    r"MonacoSat|Express AMU|Dror 1|VideoGuard|Irdeto|Conax|NagraVision|Nagra|Viaccess|Cryptoworks|Mediaguard|Verimatrix|Biss|"
    r"TrophyAccess|Tongfang|MPEG-4|Free To Air|FTA)\b)")
POSTPONED = re.compile(r"(?i)p-?o-?s-?t-?p-?o-?n-?e-?d|\bcancel+ed\b|\babandoned\b")


class PageParser(HTMLParser):
    """liveonsat.com's own markup (seen in the raw HTML on 7 Nov 2026):
      <span class=comp_head>English Premier League - Week 10</span>
      <div class=fLeft style="width:270px..">Arsenal v Hull City</div>
      <div class="fLeft_time_live dynamic-time" data-timestamp="1794063600"> ST: 09:00 </div>     (UNIX time, UTC - no zone guessing)
      <a class=chan_live_not_free onmouseover="return overlib('<table>..satellite details..</table>',CAPTION,'..')">Arena M1 HD </a>
    The satellite table sits inside the link's onmouseover ATTRIBUTE, so a text-only reading mistook it for channels; this reads the
    link text. Channels are kept only for the group whose ST is the match's first start (delayed / repeat groups are ignored)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.fixtures, self.comp, self.cur = [], "", None
        self.cap, self.buf, self.ts, self.group_ts = None, "", None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        style = a.get("style") or ""
        if tag == "span" and "comp_head" in cls:
            self.cap, self.buf = "comp", ""
        elif tag == "div" and "fLeft" in cls and "width:270px" in style.replace(" ", ""):
            self.cap, self.buf = "teams", ""
        elif tag == "div" and "dynamic-time" in cls:
            self.cap, self.buf, self.ts = "st", "", a.get("data-timestamp")
        elif tag == "a" and any(c.startswith("chan_") for c in cls):
            self.cap, self.buf = "chan", ""

    def handle_data(self, data):
        if self.cap:
            self.buf += data
        if self.cur is not None:
            self.cur["_text"] += " " + data

    def handle_endtag(self, tag):
        want = {"comp": "span", "teams": "div", "st": "div", "chan": "a"}.get(self.cap)
        if not want or tag != want:
            return
        text = re.sub(r"\s+", " ", self.buf).strip()
        cap, self.cap = self.cap, None
        if cap == "comp":
            self.comp = text
        elif cap == "teams":
            m = re.match(r"^(.+?)\s+v\s+(.+)$", text)
            if m:
                self.cur = {"comp": self.comp, "a": m.group(1).strip(), "b": m.group(2).strip(), "start": None, "stan": False,
                            "ch": [], "_ts": None, "_text": ""}
                self.fixtures.append(self.cur)
            else:
                self.cur = None
        elif cap == "st":
            self.group_ts = None
            if self.cur is not None and text.startswith("ST:") and (self.ts or "").isdigit():
                self.group_ts = int(self.ts)
                if self.cur["_ts"] is None:
                    self.cur["_ts"] = self.group_ts
                    self.cur["start"] = datetime.fromtimestamp(self.group_ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        elif cap == "chan" and self.cur is not None and self.group_ts is not None and self.group_ts == self.cur["_ts"]:
            name = clean_channel(text)
            if name and "Stan Sport" in name:
                self.cur["stan"] = True
            if name and name not in self.cur["ch"]:
                self.cur["ch"].append(name)


def parse_html(page, with_channels):
    """fixtures from the page's own markup; [] if it isn't in that shape"""
    pp = PageParser()
    try:
        pp.feed(page)
        pp.close()
    except Exception as e:                                    # a malformed page must not stop the run
        print(f"  HTML parse problem: {e}")
    out = []
    for f in pp.fixtures:
        if not f["start"] or POSTPONED.search(f["_text"]):
            continue
        g = {"comp": f["comp"], "a": f["a"], "b": f["b"], "start": f["start"], "stan": f["stan"]}
        if with_channels:
            g["ch"] = f["ch"]
        out.append(g)
    return out


def parse(page, tz, now, with_channels=False):
    toks = tokens(page)
    date, out, cur = None, [], None
    for i, t in enumerate(toks):
        m = DAY.match(t)
        if m and m.group(2) in MONTHS:
            mo = MONTHS[m.group(2)]
            year = now.year + (1 if mo < now.month - 6 else 0)           # a January date read in December
            date = (year, mo, int(m.group(1)))
            cur = None
            continue
        m = ST.match(t)
        if m and date:
            a = b = comp = ""
            for back in range(1, 7):
                f = FIXTURE.match(toks[i - back]) if i - back >= 0 else None
                if f:
                    a, b = f.group(1).strip(), f.group(2).strip()
                    comp = toks[i - back - 1] if i - back - 1 >= 0 else ""
                    break
            try:
                start = datetime(*date, int(m.group(1)), int(m.group(2)), tzinfo=tz).astimezone(timezone.utc)
            except ValueError:
                cur = None
                continue
            cur = {"comp": comp, "a": a, "b": b, "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "stan": False}
            if with_channels:
                cur["ch"] = []
            out.append(cur)
            continue
        if cur is None:
            continue
        if "Stan Sport" in t:
            cur["stan"] = True
        if with_channels:
            # a fixture's channel list ends where the next fixture begins: its competition line is followed at once by its "A v B" line
            nxt = toks[i + 1] if i + 1 < len(toks) else ""
            if FIXTURE.match(t) or FIXTURE.match(nxt):
                cur = None
                continue
            if POSTPONED.search(t):
                cur["postponed"] = True
                continue
            name = clean_channel(t)
            if (name and 2 < len(name) < 60 and name not in cur["ch"] and not name.startswith("(GMT")
                    and name not in ("|", "---") and not _JUNK.search(name) and not DAY.match(name)):
                cur["ch"].append(name)
    return [f for f in out if f["a"] and f["b"] and not f.get("postponed")]


def read_pages(pages, old_fixtures, with_channels, now):
    """fetch `pages` once each (4 s apart); a failing page keeps its earlier fixtures (old_fixtures). Returns (fixtures, info)."""
    old_by_sport = {}
    for f in old_fixtures:
        old_by_sport.setdefault(f["sport"], []).append(f)
    info, fixtures = {}, []
    for sport, path in pages.items():
        status, body = fetch(BASE + path)
        tz, zname = zone_of(body) if status == 200 else (None, None)
        got = parse_html(body, with_channels) if status == 200 else []
        how = "timestamps"
        if not got and tz:                                    # the old text reading, only if the page's markup ever changes
            got, how = parse(body, tz, now, with_channels), f"text, zone {zname}"
        for f in got:
            f["sport"] = sport
        prev = old_by_sport.get(sport, [])
        if status != 200 or (not got and len(prev) > 5):
            why = f"HTTP {status}" if status != 200 else "found nothing (had data) - parser change?"
            print(f"  {sport}: {why} - keeping {len(prev)} earlier fixture(s)")
            fixtures += prev
            info[sport] = {"status": status, "kept": len(prev)}
        else:
            extra = "" if with_channels else f" ({sum(1 for g in got if g['stan'])} on Stan Sport)"
            print(f"  {sport}: HTTP 200, {how}, {len(got)} fixtures{extra}")
            if not got and body:
                print("    no fixtures parsed - first text pieces:", [t for t in tokens(body) if len(t) < 90][:40])
            fixtures += got
            info[sport] = {"status": 200, "read": how, "count": len(got)}
        time.sleep(4)
    cutoff = (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fixtures = [f for f in fixtures if f["start"] >= cutoff]
    if with_channels:                       # the same match is on several pages: one entry, all channels
        merged = {}
        for f in fixtures:
            key = (re.sub(r"\W+", "", f["a"].lower()), re.sub(r"\W+", "", f["b"].lower()), f["start"])
            if key in merged:
                for c in f.get("ch", []):
                    if c not in merged[key]["ch"]:
                        merged[key]["ch"].append(c)
            else:
                merged[key] = dict(f)
        fixtures = list(merged.values())
        for f in fixtures:
            f["ch"].sort(key=str.lower)
    fixtures.sort(key=lambda f: f["start"])
    return fixtures, info


# ESPN US team sports (28 Nov 2026, user: every live event on every channel): SPORT_epg.py and USA_epg.py mark a listing live when it kicks off
# with a real fixture. LiveOnSat has no page for American football, baseball, ice hockey or US basketball, so they come from ESPN's scoreboard (key-free,
# one request per day and league - the same feed event_epg.py reads; a date RANGE gives HTTP 400 for these). Stored under "espn": {fetched, fixtures: [{comp,
# a, b, start, alt: [[a short name, b short name], [a nickname, b nickname]]}]} - listings write "Duke vs UNC", "Cowboys at Packers" or the full names.
ESPN_US = [("football/nfl", "NFL", ""), ("basketball/nba", "NBA", ""), ("hockey/nhl", "NHL", ""), ("baseball/mlb", "MLB", ""),
           ("football/college-football", "NCAA Football", "&groups=80&limit=300"),
           ("basketball/mens-college-basketball", "NCAA Men's Basketball", "&groups=50&limit=400"),
           ("basketball/womens-college-basketball", "NCAA Women's Basketball", "&groups=50&limit=400"),
           ("basketball/wnba", "WNBA", ""), ("hockey/mens-college-hockey", "NCAA Men's Hockey", "&limit=200")]
ESPN_URL = "https://site.api.espn.com/apis/site/v2/sports/{}/scoreboard?dates={}"


def espn_events_to_fixtures(events, comp):
    out = []
    for ev in events or []:
        try:
            ko = datetime.strptime(ev["date"][:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
            sides = [(c.get("team") or {}) for c in ev["competitions"][0]["competitors"]]
            if len(sides) != 2:
                continue
            full = [t.get("displayName") or "" for t in sides]
            short = [t.get("shortDisplayName") or "" for t in sides]
            nick = [t.get("name") or "" for t in sides]
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if not all(full) or "TBD" in full[0] + full[1]:
            continue
        out.append({"comp": comp, "a": full[0], "b": full[1], "start": ko.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "alt": [x for x in (short, nick) if all(x) and x != full]})
    return out


def read_espn(old, now):
    from concurrent.futures import ThreadPoolExecutor
    base = now.astimezone(ZoneInfo("America/New_York")).date()
    days = [base + timedelta(days=n) for n in range(-1, 7)]
    jobs = [(lg, label, extra, d) for lg, label, extra in ESPN_US for d in days]

    def grab(job):
        lg, label, extra, d = job
        url = ESPN_URL.format(lg, d.strftime("%Y%m%d")) + extra
        for attempt in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                    return espn_events_to_fixtures(json.loads(r.read().decode("utf-8")).get("events"), label)
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(grab, jobs))
    ok = [r for r in results if r is not None]
    rows, seen = [], set()
    for r in ok:
        for f in r:
            k = (f["a"], f["b"], f["start"])
            if k not in seen:
                seen.add(k)
                rows.append(f)
    cutoff = (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = [f for f in rows if f["start"] >= cutoff]
    print(f"  ESPN US sports: {len(ok)} of {len(jobs)} requests read, {len(rows)} fixtures")
    if not ok:
        return old if old.get("fixtures") else {"fetched": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "fixtures": []}
    rows.sort(key=lambda f: f["start"])
    return {"fetched": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "fixtures": rows}


# Cricket (28 Nov 2026, user: a multi-day match restarts at the SAME time each day): ESPN's cricket header lists every match with its real start. A Test /
# first-class match is stored with `days` = how many days it can run, and SPORT_epg.py / USA_epg.py expand it to one kick-off per day at that clock time.
CRICKET_URL = "https://site.api.espn.com/apis/personalized/v2/scoreboard/header?sport=cricket&region=gb&tz=Europe/London"
CRICKET_MULTI = re.compile(r"(?i)\b(test|first[- ]class|championship|shield|ranji|quaid|four[- ]day|4[- ]?day|3[- ]?day|2[- ]?day|sheffield|plunket|tour of|ashes)\b")   # a bilateral tour may be Tests: the same two teams at the same clock time on a later day is the next match or the next day


def cricket_days(text):
    m = re.search(r"(?i)\b(\d)[- ]?day\b", text)
    if m:
        return max(1, min(5, int(m.group(1))))
    return 5 if CRICKET_MULTI.search(text) else 1


def cricket_from_header(data):
    out = []
    for sp in (data or {}).get("sports") or []:
        for lg in sp.get("leagues") or []:
            comp = lg.get("name") or ""
            for e in lg.get("events") or []:
                name = e.get("name") or ""
                m = re.match(r"^(.{2,70}?) v (.{2,70})$", name)
                try:
                    ko = datetime.strptime((e.get("date") or "")[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
                if m:
                    out.append({"comp": comp, "a": m.group(1).strip(), "b": m.group(2).strip(), "start": ko.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "days": cricket_days(f"{comp} {name}")})
    return out


def read_cricket(old, now):
    try:
        with urllib.request.urlopen(urllib.request.Request(CRICKET_URL, headers=UA), timeout=60) as r:
            rows = cricket_from_header(json.loads(r.read().decode("utf-8")))
    except Exception as e:
        print(f"  ESPN cricket: not read ({type(e).__name__}: {e}) - previous list kept")
        return old if old.get("fixtures") else {"fixtures": []}
    merged = {(f["a"], f["b"], f["start"]): f for f in (old.get("fixtures") or [])}      # a match leaves the header when it ends: keep it for its days
    merged.update({(f["a"], f["b"], f["start"]): f for f in rows})
    cutoff = (now - timedelta(days=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = sorted((f for f in merged.values() if f["start"] >= cutoff), key=lambda f: f["start"])
    print(f"  ESPN cricket: {len(rows)} matches read, {len(out)} kept ({sum(1 for f in out if f.get('days', 1) > 1)} multi-day)")
    return {"fetched": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "fixtures": out}


# MMA (28 Nov 2026, user: espn.co.uk/mma/schedule): ESPN's UFC and PFL events with one start time per EVENT ("UFC 335: Oliveira vs. Lopes", 12 Dec 22:00 UK).
# Channels list the whole show (early prelims to the main event), so SPORT_epg.py / USA_epg.py match these on a wider window around the start.
ESPN_MMA = [("mma/ufc", "UFC"), ("mma/pfl", "PFL")]


def mma_from_events(events, comp):
    out = []
    for ev in events or []:
        name = ev.get("name") or ""
        m = re.match(r"^(?:.*:\s*)?(.{2,40}?)\s+vs\.?\s+(.{2,40})$", name)
        try:
            ko = datetime.strptime((ev.get("date") or "")[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if m:
            out.append({"comp": comp, "name": name, "a": m.group(1).strip(), "b": m.group(2).strip(), "start": ko.strftime("%Y-%m-%dT%H:%M:%SZ")})
    return out


def read_mma(old, now):
    rng = f"{now:%Y%m%d}-{(now + timedelta(days=21)):%Y%m%d}"
    rows, ok = [], 0
    for slug, label in ESPN_MMA:
        try:
            with urllib.request.urlopen(urllib.request.Request(f"https://site.api.espn.com/apis/site/v2/sports/{slug}/scoreboard?dates={rng}", headers=UA), timeout=60) as r:
                evs = json.loads(r.read().decode("utf-8")).get("events")
            rows += mma_from_events(evs, label)
            ok += 1
        except Exception as e:
            print(f"  ESPN {slug}: not read ({type(e).__name__}: {e})")
    cutoff = (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    kept = {(f["a"], f["b"], f["start"]): f for f in (old.get("fixtures") or []) if f["start"] >= cutoff}
    kept.update({(f["a"], f["b"], f["start"]): f for f in rows})
    out = sorted(kept.values(), key=lambda f: f["start"])
    print(f"  ESPN MMA: {len(rows)} events read ({ok} of {len(ESPN_MMA)} feeds), {len(out)} kept")
    return {"fetched": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "fixtures": out}


# WheresTheMatch (28 Nov 2026, user: darts and everything else - the probe showed per-session start times with channels for 20+ sports). One page per sport,
# "live-<sport>-on-tv/". Every row: <span class="fixture"><strong>NAME</strong>, <span class="event-text">STAGE - VENUE</span>, <time class="sr-only"
# datetime="2026-11-28T18:00:00Z"> (the page's own clock: GMT in winter, BST in summer - read as London time, so both are right), the competition and the channels.
# Rows with two sides ("A v B", "A vs B": football-style games, fights, cricket, NBA ...) are stored with a / b; rows without ("Snooker UK Championship",
# "MotoGP Grand Prix of Valencia") as an event name. Football is left to LiveOnSat; horse racing is skipped (generic names).
WTM_BASE = "https://www.wheresthematch.com/live-{}-on-tv/"
WTM_SPORTS = ["darts", "snooker", "tennis", "golf", "motogp", "motorsport", "boxing", "ufc", "cricket", "rugby-union", "cycling", "athletics", "basketball",
              "american-football", "ice-hockey", "pool", "badminton", "winter-sports", "gaa", "wwe", "swimming", "squash", "bowls"]
WTM_WIDE = {"boxing", "ufc"}                       # the channel's block starts hours before the main card
_WTM_SIDES = re.compile(r"([^-]{2,45}?)\s+(?:v|vs\.?)\s+([^-]{2,45}?)(?:\s+-\s+|$)")


def _wtm_text(x):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x or ""))).strip()


def wtm_rows(body, sport):
    out = []
    for row in re.findall(r"<tr\b.*?</tr>", body, re.S | re.I):
        dt = re.search(r'<time class="sr-only" datetime="([^"]+)"', row)
        nm = re.search(r'<span class="fixture">.*?<strong[^>]*>(.*?)</strong>', row, re.S)
        if not dt or not nm:
            continue
        ch = re.search(r'<td class="channel-details">(.*?)</td>', row, re.S)
        if ch and re.search(r"(?i)not televised", ch.group(1)):
            continue
        try:
            local = datetime.strptime(dt.group(1)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=ZoneInfo("Europe/London"))   # the clock, not the Z
        except ValueError:
            continue
        name = _wtm_text(nm.group(1))
        st = re.search(r'<span class="event-text">(.*?)</span>', row, re.S)
        stage = _wtm_text(st.group(1)) if st else ""
        comp = re.search(r'<td class="competition-name">.*?<span>(.*?)</span>', row, re.S)
        rec = {"sport": sport, "name": name, "stage": stage, "comp": _wtm_text(comp.group(1)) if comp else "",
               "start": local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        side = _WTM_SIDES.search(name) or _WTM_SIDES.search(stage)
        if side:
            rec["a"], rec["b"] = side.group(1).strip(), side.group(2).strip()
            if sport in WTM_WIDE:
                rec["wide"] = True
        out.append(rec)
    return out


def read_wtm(old, now):
    rows, ok = [], 0
    for sport in WTM_SPORTS:
        time.sleep(3)
        try:
            with urllib.request.urlopen(urllib.request.Request(WTM_BASE.format(sport), headers=UA), timeout=60) as r:
                got = wtm_rows(r.read().decode("utf-8", "replace"), sport)
            rows += got
            ok += 1
        except Exception as e:
            print(f"  WheresTheMatch {sport}: not read ({type(e).__name__}: {e})")
    cutoff = (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    kept = {(f["sport"], f["name"], f["stage"], f["start"]): f for f in (old.get("fixtures") or []) if f["start"] >= cutoff}
    kept.update({(f["sport"], f["name"], f["stage"], f["start"]): f for f in rows})
    out = sorted(kept.values(), key=lambda f: f["start"])
    print(f"  WheresTheMatch: {ok} of {len(WTM_SPORTS)} sport pages read, {len(rows)} rows ({sum(1 for f in rows if 'a' in f)} with two sides), {len(out)} kept")
    return {"fetched": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "fixtures": out}


# Prime Video and BBC / ITV fixtures (13 Nov 2026, user): event_epg.py adds "This match is also live on Amazon Prime Video / ITV1 ..." to event
# streams. It runs every 30 minutes, so it must not fetch the listing sites itself - this job (4 runs a day) fetches them once and stores
# the rows under the "tv" key of liveonsat_fixtures.json: "prime" = the Champions League / Nations League fixtures on Amazon Prime Video (UK,
# wheresthematch.com), "fta" = every fixture on the live-footballontv BBC / ITV pages with its MAIN channels and players (the England-only
# rule of football_epg.py). Parsing and the rule come from football_epg.py (same folder). Anything that cannot be read keeps the previous rows.
def read_tv(old, stamp):
    out = {"fetched": stamp, "prime": list(old.get("prime", [])), "fta": list(old.get("fta", []))}
    try:
        import football_epg as fe
    except Exception as e:
        print(f"  TV fixtures: football_epg.py not available ({e}) - previous lists kept")
        return out
    iso = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        rows = fe.parse_wtm_prime(fe.fetch_text(fe.WTM_PRIME_URL))
        prime = [{"start": iso(s), "home": h, "away": a, "comp": c} for s, h, a, c in rows
                 if any(k.lower() in (c or "").lower() for k in fe.PRIME_COMPS.values())]
        if prime:
            out["prime"] = prime
        print(f"  Prime Video (wheresthematch.com): {len(rows)} fixtures read, {len(prime)} Champions League / Nations League")
    except Exception as e:
        print(f"  Prime Video (wheresthematch.com): not read ({e}) - previous list kept")
    fta, ok = [], True
    for url in fe.FTA_PAGES:
        time.sleep(4)
        try:
            for L in fe.parse_tv_page(fe.fetch_text(url)):
                main = [c for c in L["channels"] if fe.FTA_MAIN_RE.match(c)]
                players = [c for c in L["channels"] if c in fe.FTA_PLAYERS]
                if main or players:
                    fta.append({"start": iso(L["start"]), "home": L["home"], "away": L["away"], "main": main, "players": players})
        except Exception as e:
            ok = False
            print(f"  BBC / ITV ({url.rsplit('/', 1)[-1]}): not read ({e})")
    if ok and fta:
        out["fta"] = fta
    print(f"  BBC / ITV: {len(fta)} fixtures with a main channel or player" + ("" if ok else " (a page failed - previous list kept)"))
    return out


def main():
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    old = {}
    try:
        with open(OUT, encoding="utf-8") as fh:
            old = json.load(fh)
    except (OSError, ValueError):
        pass
    fixtures, pages = read_pages(PAGES, old.get("fixtures", []), False, now)
    football, fpages = read_pages(football_pages(now), [f for f in (old.get("football") or {}).get("fixtures", []) if f.get("src") != "lstv"], True, now)
    # LiveSoccerTV (25 Nov 2026): channels by country for each fixture, shown first on fixtures.html. Nothing here can stop the file being written.
    lstv_cache = old.get("lstv_cache") or {}
    lstv_status = dict(old.get("lstv_status") or {})
    try:
        import livesoccertv
        lstv_cache = livesoccertv.run(football, lstv_cache, now)
        football.sort(key=lambda f: f["start"])
        lstv_status = dict(livesoccertv.STATUS)
        worked = lstv_status.get("rows", 0) > 0 and not lstv_status.get("blocked") and (lstv_status.get("read", 0) > 0 or lstv_status.get("with_cc", 0) > 0)
        lstv_status["ok_at"] = stamp if worked else (old.get("lstv_status") or {}).get("ok_at")
    except Exception as e:
        print(f"  LiveSoccerTV step failed ({type(e).__name__}: {e}) - LiveOnSat's channels only")
        lstv_status = {"ran": stamp, "error": f"{type(e).__name__}: {e}", "ok_at": (old.get("lstv_status") or {}).get("ok_at")}
    if not fixtures and not football and not old:
        print("  nothing found - file not written")
        return 0
    data = {"fetched": stamp, "pages": pages, "fixtures": fixtures,
            "football": {"fetched": stamp, "pages": fpages, "fixtures": football},
            "lstv_cache": lstv_cache, "lstv_status": lstv_status,
            "tv": read_tv(old.get("tv") or {}, stamp)}
    try:
        data["wtm"] = read_wtm(old.get("wtm") or {}, now)
    except Exception as e:
        print(f"  WheresTheMatch step failed ({type(e).__name__}: {e}) - previous list kept")
        data["wtm"] = old.get("wtm") or {"fixtures": []}
    try:
        data["mma"] = read_mma(old.get("mma") or {}, now)
    except Exception as e:
        print(f"  ESPN MMA step failed ({type(e).__name__}: {e}) - previous list kept")
        data["mma"] = old.get("mma") or {"fixtures": []}
    try:
        data["cricket"] = read_cricket(old.get("cricket") or {}, now)
    except Exception as e:
        print(f"  ESPN cricket step failed ({type(e).__name__}: {e}) - previous list kept")
        data["cricket"] = old.get("cricket") or {"fixtures": []}
    try:
        data["espn"] = read_espn(old.get("espn") or {}, now)
    except Exception as e:                  # never lose the file over this
        print(f"  ESPN US sports step failed ({type(e).__name__}: {e}) - previous list kept")
        data["espn"] = old.get("espn") or {"fixtures": []}
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"  wrote {OUT}: {len(fixtures)} rugby / fighting fixtures and {len(football)} football fixtures")
    return 0


if __name__ == "__main__":
    sys.exit(main())
