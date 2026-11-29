"""ONE-OFF PROBE (29 Nov 2026): can GitHub's runners read an Indian TV guide? Tries Airtel Xstream, JioTV and Dish TV.
Prints status codes, the sports channels each one lists and a few programmes. Changes nothing, writes nothing. Delete afterwards."""
import json, re, ssl, sys, time, urllib.request, urllib.error, uuid
from datetime import datetime, timezone

SPORT = re.compile(r"star\s*sports|sony\s*(sports|ten|six)|sports\s*18|sports18|dd\s*sports|eurosport|sony\s*sports\s*ten", re.I)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
CTX = ssl.create_default_context()


def call(url, headers=None, data=None, method=None, timeout=30):
    h = {"User-Agent": UA}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, (e.read() or b"").decode("utf-8", "replace")[:300]
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}"


def show(label, status, body, n=160):
    print(f"  {label}: HTTP {status}, {len(body)} chars" + ("" if status == 200 else f" - {body[:n]!r}"))


def when(ms):
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).strftime("%a %d %H:%M")
    except Exception:
        return str(ms)


def airtel():
    print("== AIRTEL XSTREAM")
    hd = {"Referer": "https://www.airtelxstream.in/"}
    st, body = call("https://livetv.airtel.tv/v1/livechannel", hd)
    show("channel list", st, body)
    if st != 200:
        return
    rows = json.loads(body).get("data") or []
    print(f"  {len(rows)} channels; first channel keys: {sorted(rows[0].keys())[:25] if rows else '-'}")
    sports, seen = [], set()
    for c in rows:
        sid = c.get("epgChannelId") or c.get("id")
        name = c.get("title") or ""
        if SPORT.search(name) and sid not in seen:
            seen.add(sid)
            sports.append((sid, name))
    print(f"  {len(sports)} sports channels: " + "; ".join(f"{n} [{i}]" for i, n in sports[:40]))
    now = int(time.time() * 1000)
    for sid, name in sports[:2]:
        st, body = call(f"https://epg.airtel.tv/app/v2/content/channel/epg?channelId={sid}&startTime={now}&endTime={now + 86400000}", hd)
        show(f"EPG {name}", st, body)
        if st == 200:
            try:
                pg = json.loads(body).get("programGuide") or {}
                items = list(pg.values())[0] if pg else []
                print(f"    {len(items)} programmes, {sum(1 for i in items if i.get('desc'))} with a description")
                for i in items[:4]:
                    print(f"    {when(i.get('startTime'))} - {when(i.get('endTime'))}  {i.get('title')}  | {(i.get('desc') or '')[:70]}")
            except Exception as e:
                print("    parse problem:", e)


def jio():
    print("== JIOTV")
    st, body = call("https://jiotvapi.cdn.jio.com/apis/v3.0/getMobileChannelList/get/?langId=6&devicetype=phone&os=android&usertype=JIO&version=343")
    show("channel list", st, body)
    if st != 200:
        return
    rows = json.loads(body).get("result") or []
    sports = [(c.get("channel_id"), c.get("channel_name") or "") for c in rows if SPORT.search(c.get("channel_name") or "")]
    print(f"  {len(rows)} channels; {len(sports)} sports channels: " + "; ".join(f"{n} [{i}]" for i, n in sports[:40]))
    for cid, name in sports[:2]:
        st, body = call(f"https://jiotvapi.cdn.jio.com/apis/v1.3/getepg/get?channel_id={cid}&offset=0")
        show(f"EPG {name}", st, body)
        if st == 200:
            try:
                items = json.loads(body).get("epg") or []
                print(f"    {len(items)} programmes, {sum(1 for i in items if i.get('episode_desc') or i.get('description'))} with a description")
                for i in items[:4]:
                    print(f"    {when(i.get('startEpoch'))} - {when(i.get('endEpoch'))}  {i.get('showname')}  | {(i.get('episode_desc') or i.get('description') or '')[:70]}")
            except Exception as e:
                print("    parse problem:", e)


def dish():
    print("== DISH TV")
    st, body = call("https://www.dishtv.in/services/epg/signin", {
        "x-requested-with": "XMLHttpRequest", "Referer": "https://www.dishtv.in/channel-guide.html"}, data=b"", method="POST")
    show("sign-in", st, body)
    if st != 200:
        return
    try:
        token = json.loads(body).get("token")
    except Exception:
        token = None
    print("  token received:", bool(token))
    if not token:
        return
    day = datetime.now(timezone.utc).astimezone().strftime("%d/%m/%Y")
    b = "----probe" + uuid.uuid4().hex
    form = "".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in (("pageNum", 1), ("date", day))) + f"--{b}--\r\n"
    st, body = call("https://www.dishtv.in/services/epg/channels", {"authorization-token": token, "Content-Type": f"multipart/form-data; boundary={b}"},
                    data=form.encode(), method="POST")
    show("channel page 1", st, body)
    if st != 200:
        return
    d = json.loads(body)
    pages = int(d.get("totalPages") or 0)
    print(f"  total pages: {pages}")
    chans = list(d.get("programDetailsByChannel") or [])
    for p in range(2, min(pages, 12) + 1):
        f2 = form.replace('name="pageNum"\r\n\r\n1', f'name="pageNum"\r\n\r\n{p}')
        s2, b2 = call("https://www.dishtv.in/services/epg/channels", {"authorization-token": token, "Content-Type": f"multipart/form-data; boundary={b}"}, data=f2.encode(), method="POST")
        if s2 == 200:
            chans += json.loads(b2).get("programDetailsByChannel") or []
    sports = [(c.get("channelid"), c.get("channelname") or "") for c in chans if SPORT.search(c.get("channelname") or "")]
    print(f"  {len(chans)} channels read; {len(sports)} sports channels: " + "; ".join(f"{n} [{i}]" for i, n in sports[:40]))
    for cid, name in sports[:2]:
        st, body = call("https://epg.mysmartstick.com/dishtv/api/v1/epg/entities/programs",
                        {"Authorization": token, "Content-Type": "application/json"},
                        data=json.dumps({"allowPastEvents": True, "channelid": cid, "date": day}).encode(), method="POST")
        show(f"EPG {name}", st, body)
        if st == 200:
            try:
                items = json.loads(body)
                print(f"    {len(items)} programmes")
                for i in items[:4]:
                    r = list((i.get("regional") or {}).values())
                    t = r[0].get("title") if r else ""
                    ds = r[0].get("desc") if r else ""
                    print(f"    {i.get('start')} - {i.get('stop')}  {t}  | {(ds or '')[:70]}")
            except Exception as e:
                print("    parse problem:", e)


for fn in (airtel, jio, dish):
    try:
        fn()
    except Exception as e:
        print(f"  {fn.__name__} crashed: {type(e).__name__}: {e}")
print("probe finished")
