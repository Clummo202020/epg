"""One-off check (28 Nov 2026): is there a Cytavision Premier League channel in Cyta's own guide, and what is on it today? Writes nothing. Delete after use."""
import re
from datetime import datetime, timedelta
import SPORT_epg as S

data = S.cyta_json("fetchChannels", {"language": 0})
chans = (data.get("channels") if isinstance(data, dict) else None) or []
print(f"Cyta channel list: {len(chans)} channels")
hit = {}
for c in chans:
    if not isinstance(c, dict):
        continue
    name = re.sub(r"\s+", " ", str(c.get("name") or c.get("title") or "")).strip()
    cid = c.get("id") or c.get("channelId")
    if re.search(r"(?i)sport|premier|league|goal|pl\b|football|soccer", name):
        print(f"  id {cid}: {name!r}")
    if re.search(r"(?i)premier|league|goal|\bpl\b", name):
        hit[str(cid)] = name
print("matching premier/league/goal:", hit)
day = datetime.now(S.NICOSIA)
frm = datetime(day.year, day.month, day.day, tzinfo=S.NICOSIA)
for cid, name in list(hit.items())[:4]:
    got = S.cyta_json("fetchEpg", {"startTimeEpoch": int(frm.timestamp() * 1000), "endTimeEpoch": int((frm + timedelta(days=1)).timestamp() * 1000),
                                   "language": 0, "channelIds": cid}) or {}
    n = 0
    print(f"\n== {name} (today)")
    for ch in (got.get("channelEpgs") if isinstance(got, dict) else None) or []:
        for pr in ch.get("epgPlayables") or []:
            n += 1
            if n <= 40:
                print("  ", S.tataplay_time(pr.get("startTime") or pr.get("start")).astimezone(S.LONDON).strftime("%H:%M"), "|", pr.get("name") or pr.get("title"))
    print(f"  {n} programmes")
print("\nProbe done.")
